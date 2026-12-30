"""Rewind desk lane: sealed snapshots, historical questions, diffs, purge.

Pure-behaviour tests over the handle(rc, body, records, space) contract. The
parent owns authentication, account scoping and persistence; here we drive the
handler directly with a duck-typed rc, real corpus.Record objects and a plain
dict as the parent-provided sealed space.
"""
from __future__ import annotations

import datetime as dt
import copy
from types import SimpleNamespace

import pytest

from balm.lanes.ask import corpus, rewind
from balm.core.web import ApiError


# ------------------------------------------------------------------ helpers
def rc_as(user_id):
    return SimpleNamespace(user=SimpleNamespace(id=user_id))


def rec(ref, date, text, *, card="visit", kind="Visit", title="Visit note"):
    return corpus.Record(ref=ref, card=card, kind=kind, title=title,
                         date=date, text=text)


FREEZE = {}


def _fixed(now):
    rewind._utc_now = lambda: now


_DEFAULT_NOW = rewind._utc_now


@pytest.fixture(autouse=True)
def real_clock():
    saved = rewind._utc_now
    rewind._utc_now = _DEFAULT_NOW
    yield
    rewind._utc_now = saved


def capture(space, rc, records, at, *, rev=None):
    _fixed(at)
    body = {"op": "capture"}
    if rev is not None:
        body["rev"] = rev
    try:
        return rewind.handle(rc, body, records, space)
    finally:
        rewind._utc_now = _DEFAULT_NOW


def day(s, hour=12):
    return dt.datetime.strptime(s, "%Y-%m-%d").replace(hour=hour, tzinfo=dt.timezone.utc)


VIEW = {"op": "view"}


# ------------------------------------------------------------------- capture
def test_capture_seals_with_real_timestamp_and_view_lists_it():
    space, rc = {}, rc_as(7)
    records = [rec("visit:v:1", "2024-03-01", "Chest pain at rest")]
    out = capture(space, rc, records, day("2026-01-05"))
    assert out["ok"] is True
    assert out["captured_at"].startswith("2026-01-05T12")
    assert out["counts"]["records"] == 1
    view = rewind.handle(rc, VIEW, records, space)
    assert view["op"] == "view"
    assert len(view["snapshots"]) == 1
    snap = view["snapshots"][0]
    assert snap["captured_at"].startswith("2026-01-05")
    assert snap["records"] == 1
    # event date is NOT the record time: the snapshot keeps both distinct
    assert snap["earliest_event_date"] == "2024-03-01"
    assert view["limitations"]


def test_capture_is_idempotent_for_identical_state():
    space, rc = {}, rc_as(7)
    records = [rec("visit:v:1", "2024-03-01", "Chest pain")]
    a = capture(space, rc, records, day("2026-01-05"))
    b = capture(space, rc, records, day("2026-01-06"), rev=space.get("rev"))
    assert b["snapshot_id"] == a["snapshot_id"]
    assert len(space["snapshots"]) == 1


def test_capture_never_silently_trims_when_full():
    space, rc = {}, rc_as(7)
    for i in range(rewind.MAX_SNAPSHOTS):
        capture(space, rc, [rec("visit:v:%d" % i, "2024-01-01", "note %d" % i)],
                day("2026-01-01", hour=8).replace(day=1 + (i % 26), minute=i),
                rev=space.get("rev"))
    before = copy.deepcopy(space["snapshots"])
    with pytest.raises(ApiError) as exc:
        capture(space, rc, [rec("visit:v:x", "2024-01-01", "new")],
                day("2026-02-01"), rev=space.get("rev"))
    assert exc.value.status == 400
    assert "delete" in exc.value.message.lower()
    assert space["snapshots"] == before  # nothing trimmed


# ---------------------------------------------------------------------- diff
def test_diff_shows_added_corrected_removed_with_links():
    space, rc = {}, rc_as(7)
    base = rec("visit:v:1", "2024-01-01", "Chest pain at rest")
    keep = rec("labs:l:1", "2024-02-01", "A1c 7.1", card="labs", kind="Lab results",
               title="A1c")
    s1 = capture(space, rc, [base, keep], day("2026-01-01"))
    edited = rec("labs:l:1", "2024-02-01", "A1c 8.9 corrected", card="labs",
                 kind="Lab results", title="A1c")
    added = rec("meds:m:1", "2024-03-03", "Metformin started", card="meds",
                kind="Medication", title="Metformin")
    s2 = capture(space, rc_as(7), [edited, added], day("2026-01-10"),
                 rev=space.get("rev"))
    out = rewind.handle(rc, {"op": "diff", "a": s1["snapshot_id"],
                             "b": s2["snapshot_id"]}, [keep, added], space)
    assert out["counts"] == {"added": 1, "corrected": 1, "removed": 1}
    assert out["added"][0]["ref"] == "meds:m:1"
    assert out["added"][0]["href"] == "/app/meds#open:med:1" or "meds" in out["added"][0]["href"]
    assert out["corrected"][0]["ref"] == "labs:l:1"
    assert out["removed"][0]["ref"] == "visit:v:1"
    # A deleted record must still count, but must not re-expose its title or link.
    assert out["removed"][0]["title"] == "Source unavailable" and not out["removed"][0]["href"]


def test_diff_missing_snapshot_is_404():
    space, rc = {}, rc_as(7)
    s = capture(space, rc, [rec("visit:v:1", "2024-01-01", "x")], day("2026-01-01"))
    with pytest.raises(ApiError) as exc:
        rewind.handle(rc, {"op": "diff", "a": s["snapshot_id"], "b": "nope"}, [], space)
    assert exc.value.status == 404


# ----------------------------------------------------------------------- ask
def _space_with(records, at):
    space = {}
    capture(space, rc_as(7), records, at)
    return space


def test_known_by_cutoff_is_returned_with_why_and_link():
    r = rec("visit:v:1", "2024-03-01", "Chest pain at rest on March first")
    space = _space_with([r], day("2026-01-01"))
    out = rewind.handle(rc_as(7), {"op": "ask", "q": "chest pain",
                                   "as_of": "2026-06-01"}, [r], space)
    assert out["sources"], out
    src = out["sources"][0]
    assert src["ref"] == "visit:v:1"
    assert src["href"].startswith("/app/visit")
    assert "chest pain" in src["why"].lower()
    assert "2026-01-01" in src["why"]  # first known to BALM, not the event date
    assert src["first_known"].startswith("2026-01-01")
    assert out["expires_in_seconds"] > 0


def test_late_arrival_never_invented_as_earlier_knowledge():
    late = rec("visit:v:9", "2019-05-05", "Old fracture noted in 2019 records")
    space = _space_with([late], day("2026-01-10"))  # first captured in 2026
    out = rewind.handle(rc_as(7), {"op": "ask", "q": "fracture",
                                   "as_of": "2025-12-31"}, [late], space)
    assert out["sources"] == []           # even though event date 2019 <= as_of
    assert out["not_yet_known"] == 1


def test_edited_versions_never_show_superseded_text():
    v1 = rec("labs:l:1", "2024-02-01", "A1c 7.1 stable", card="labs",
             kind="Lab results", title="A1c")
    space = _space_with([v1], day("2026-01-01"))
    v2 = rec("labs:l:1", "2024-02-01", "A1c 8.9 rising value", card="labs",
             kind="Lab results", title="A1c")
    capture(space, rc_as(7), [v2], day("2026-02-01"), rev=space.get("rev"))
    out = rewind.handle(rc_as(7), {"op": "ask", "q": "A1c rising",
                                   "as_of": "2025-01-01"}, [v2], space)
    assert out["sources"] == []            # not yet known at cutoff
    out2 = rewind.handle(rc_as(7), {"op": "ask", "q": "A1c rising",
                                    "as_of": "2026-03-01"}, [v2], space)
    assert out2["sources"][0]["excerpt"].count("8.9") == 1
    assert "7.1" not in out2["sources"][0]["excerpt"]  # superseded text not served


def test_deleted_record_is_never_resurrected():
    gone = rec("visit:v:2", "2024-01-01", "Discharge summary with hospice plan")
    space = _space_with([gone], day("2026-01-01"))
    # the record is gone from the current record set (deleted / permission lost)
    out = rewind.handle(rc_as(7), {"op": "ask", "q": "hospice",
                                   "as_of": "2026-06-01"}, [], space)
    assert out["sources"] == []
    assert out["hidden_unavailable"] == 1  # the hiding is explicit, not silent


def test_undated_items_are_excluded_and_counted():
    undated = rec("records:u:1", "", "mystery loose note about dizziness")
    space = _space_with([undated], day("2026-01-01"))
    out = rewind.handle(rc_as(7), {"op": "ask", "q": "dizziness",
                                   "as_of": "2026-06-01"}, [undated], space)
    assert out["sources"] == []
    assert out["undated_excluded"] == 1


def test_ask_excludes_records_not_in_current_membership():
    mine = rec("visit:v:1", "2024-01-01", "palpitations after coffee")
    stranger = rec("visit:v:66", "2024-01-02", "palpitations in another chart")
    space = _space_with([mine], day("2026-01-01"))
    # parent only ever passes this account's records; anything else in the
    # query path is refused against the snapshot's sealed ref set
    out = rewind.handle(rc_as(7), {"op": "ask", "q": "palpitations",
                                   "as_of": "2026-06-01"},
                        [mine, stranger], space)
    refs = {s["ref"] for s in out["sources"]}
    assert refs == {"visit:v:1"}


# ------------------------------------------------------------ wrong account
def test_foreign_space_is_a_404_never_a_leak():
    space, rc = {}, rc_as(7)
    capture(space, rc, [rec("visit:v:1", "2024-01-01", "private detail")],
            day("2026-01-01"))
    for op in (VIEW, {"op": "capture"}, {"op": "purge", "confirm": True},
               {"op": "ask", "q": "private", "as_of": "2026-06-01"}):
        with pytest.raises(ApiError) as exc:
            rewind.handle(rc_as(8), dict(op if isinstance(op, dict) else {"op": op}),
                          [], space)
        assert exc.value.status == 404
        assert "private" not in exc.value.message


# -------------------------------------------------------------------- purge
def test_purge_clears_history_and_stops_answers():
    space, rc = {}, rc_as(7)
    r = rec("visit:v:1", "2024-01-01", "chest pain")
    capture(space, rc, [r], day("2026-01-01"))
    rev = space["rev"]
    out = rewind.handle(rc, {"op": "purge", "confirm": True, "rev": rev}, [r], space)
    assert out["ok"] is True
    view = rewind.handle(rc, VIEW, [r], space)
    assert view["snapshots"] == []
    ask = rewind.handle(rc, {"op": "ask", "q": "chest pain",
                             "as_of": "2026-06-01"}, [r], space)
    assert ask["sources"] == []


def test_purge_requires_confirmation():
    space, rc = {}, rc_as(7)
    capture(space, rc, [rec("visit:v:1", "2024-01-01", "x")], day("2026-01-01"))
    with pytest.raises(ApiError):
        rewind.handle(rc, {"op": "purge", "rev": space["rev"]}, [], space)
    assert len(space["snapshots"]) == 1


def test_stale_rev_is_refused_on_mutations():
    space, rc = {}, rc_as(7)
    capture(space, rc, [rec("visit:v:1", "2024-01-01", "x")], day("2026-01-01"))
    with pytest.raises(ApiError) as exc:
        capture(space, rc, [rec("visit:v:2", "2024-01-02", "y")],
                day("2026-01-02"), rev="r-older")
    assert exc.value.status == 400
    assert len(space["snapshots"]) == 1


def test_delete_one_snapshot_keeps_the_rest():
    space, rc = {}, rc_as(7)
    a = capture(space, rc, [rec("visit:v:1", "2024-01-01", "x")], day("2026-01-01"))
    b = capture(space, rc_as(7), [rec("visit:v:2", "2024-01-02", "yy")],
                day("2026-01-02"), rev=space.get("rev"))
    out = rewind.handle(rc, {"op": "delete", "snapshot_id": a["snapshot_id"],
                             "rev": space["rev"]}, [], space)
    assert out["ok"] is True
    assert [s["id"] for s in space["snapshots"]] == [b["snapshot_id"]]
    with pytest.raises(ApiError) as exc:
        rewind.handle(rc, {"op": "delete", "snapshot_id": "s-999",
                           "rev": space["rev"]}, [], space)
    assert exc.value.status == 404


# ------------------------------------------------------------- input hygiene
def test_bad_inputs_are_rejected():
    space, rc = {}, rc_as(7)
    capture(space, rc, [rec("visit:v:1", "2024-01-01", "x")], day("2026-01-01"))
    rev = space["rev"]
    bad = [
        {"op": "nope"},                                     # unknown op
        {},                                                 # missing op
        {"op": "ask"},                                      # missing q
        {"op": "ask", "q": "   "},                          # blank q
        {"op": "ask", "q": "z" * 400},                      # q too long
        {"op": "ask", "q": "x", "as_of": "not-a-date"},     # bad as_of
        {"op": "ask", "q": "x", "as_of": "2999-01-01"},     # as_of in future
        {"op": "capture", "rev": 12345},                    # rev must be a str
        {"op": "diff", "a": "s-1"},                         # missing b
    ]
    for body in bad:
        with pytest.raises(ApiError) as exc:
            rewind.handle(rc, dict(body), [], space)
        assert exc.value.status == 400, body


def test_view_never_mutates():
    space, rc = {}, rc_as(7)
    capture(space, rc, [rec("visit:v:1", "2024-01-01", "x")], day("2026-01-01"))
    frozen = copy.deepcopy(space)
    rewind.handle(rc, VIEW, [], space)
    rewind.handle(rc, {"op": "ask", "q": "x", "as_of": "2026-06-01"}, [], space)
    assert space == frozen


def test_no_ai_text_is_served_in_historical_answers():
    ai = corpus.Record(ref="imaging:a:1", card="imaging", kind="AI image read",
                       title="Read", date="2024-01-01",
                       text="AI written impression mentions pain", ai=True)
    space = _space_with([ai], day("2026-01-01"))
    out = rewind.handle(rc_as(7), {"op": "ask", "q": "pain",
                                   "as_of": "2026-06-01"}, [ai], space)
    assert all(not s["ai"] for s in out["sources"])