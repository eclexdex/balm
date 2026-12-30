"""Guardian desk handler tests on synthetic records (no database, no clock).

handle() is pure: rc supplies only the calendar day, records are the corpus
Record objects the parent builds, space is the mutable per-owner dict the
parent persists after every non-view op.
"""
from __future__ import annotations

import pytest

from balm.core.web import ApiError, BadRequest, NotFoundE
from balm.lanes.ask import guardian
from balm.lanes.ask.corpus import Record

TODAY = "2026-11-10"
RECS = [
    Record(ref="visit:visit:v1", card="visit", kind="Visit",
           title="Visit at Example Valley Clinic", date="2026-03-03",
           text="Referred to a heart specialist.", open_type="visit", open_id="v1"),
    Record(ref="records:document:d1", card="records", kind="Document",
           title="Cardiology letter", date="2026-04-02", text="synthetic",
           open_type="document", open_id="d1"),
]


class RC:
    def local_today(self):
        return TODAY


def call(op, space, body=None, records=None):
    payload = {"op": op}
    payload.update(body or {})
    return guardian.handle(RC(), payload, list(RECS if records is None else records), space)


def add(space, title="Heart specialist referral", kind="referral", due=""):
    return call("add", space, {"kind": kind, "title": title, "due": due})["loop"]


# ------------------------------------------------------------------ view
def test_view_is_read_only_and_reports_the_calendar_day():
    space = {}
    out = call("view", space)
    assert space == {}, "view must never mutate space"
    assert out["today"] == TODAY
    assert out["loops"] == []
    assert out["counts"] == {"open": 0, "acknowledged": 0, "closed": 0, "overdue": 0}


def test_every_care_loop_kind_has_a_label_and_stages():
    out = call("view", {})
    for kind in ("referral", "ordered_test", "missing_test", "repeat_imaging",
                 "pathology_addendum", "results_review", "follow_up",
                 "record_request", "medication_monitoring"):
        assert kind in out["kinds"], kind
        assert out["kinds"][kind]["label"]
        assert out["kinds"][kind]["stages"]


def test_view_sorts_overdue_first_and_includes_candidates():
    space = {}
    add(space, "Overdue item", due="2026-10-01")
    add(space, "No due item")
    many = [Record(ref=f"visit:visit:v{i}", card="visit", kind="Visit",
                   title=f"Visit {i}", date=f"2026-{(i % 12) + 1:02d}-01",
                   text="", open_type="visit", open_id=f"v{i}")
            for i in range(guardian.MAX_CANDIDATES + 10)]
    out = call("view", space, records=many)
    titles = [l["title"] for l in out["loops"]]
    assert titles == ["Overdue item", "No due item"]
    assert len(out["candidates"]) == guardian.MAX_CANDIDATES
    assert all(c["href"].startswith("/app/") for c in out["candidates"])


def test_candidates_are_deduped_by_ref():
    out = call("view", {}, records=RECS * 5)
    refs = [c["ref"] for c in out["candidates"]]
    assert len(refs) == len(set(refs)) == 2


# ------------------------------------------------------------------- add
def test_add_creates_an_open_loop_at_the_first_stage():
    space = {}
    out = call("add", space, {"kind": "referral", "title": "Heart referral",
                              "due": "2026-12-01"})
    loop = out["loop"]
    assert out["created"] is True
    assert loop["status"] == "open" and loop["stage"] == 0 and loop["origin"] == "manual"
    assert loop["due"] == "2026-12-01" and loop["title"] == "Heart referral"
    assert loop["created_at"] and loop["updated_at"]
    shown = call("view", space)["loops"]
    assert [l["id"] for l in shown] == [loop["id"]]


@pytest.mark.parametrize("body", [
    {},                                        # no op
    {"op": ""},
    {"op": "nonsense"},
    {"op": "add"},                             # missing kind/title
    {"op": "add", "kind": "nope", "title": "x"},
    {"op": "add", "kind": "referral", "title": "   "},
    {"op": "add", "kind": "referral", "title": "x", "due": "not-a-date"},
    {"op": "add", "kind": "referral", "title": "x", "due": "2026-13-45"},
    {"op": "view", "rev": 5},                  # rev must be a string
])
def test_bad_input_is_rejected(body):
    with pytest.raises(ApiError):
        guardian.handle(RC(), body, list(RECS), {})


def test_add_stops_at_the_loop_cap():
    space = {}
    for i in range(guardian.MAX_LOOPS):
        add(space, f"item {i}")
    with pytest.raises(ApiError):
        add(space, "one too many")


# ------------------------------------------------------- acknowledge/link
def test_acknowledge_marks_reviewed_but_never_closes():
    space = {}
    loop = add(space)
    out = call("acknowledge", space, {"id": loop["id"]})
    assert out["loop"]["status"] == "acknowledged"
    assert call("view", space)["loops"][0]["status"] == "acknowledged"
    # acknowledging again is harmless, acknowledging a closed loop is not
    call("acknowledge", space, {"id": loop["id"]})
    call("complete", space, {"id": loop["id"], "reason": "seen and resolved"})
    with pytest.raises(ApiError):
        call("acknowledge", space, {"id": loop["id"]})


def test_link_attaches_a_record_from_this_person_and_advances_the_stage():
    space = {}
    loop = add(space)
    out = call("link", space, {"id": loop["id"], "ref": "visit:visit:v1"})
    ev = out["loop"]["evidence"][0]
    assert ev["ref"] == "visit:visit:v1" and ev["title"] == RECS[0].title
    assert ev["href"] == "/app/visit#open=visit:v1"
    assert out["loop"]["stage"] == 1
    # linking the same record again does not duplicate it
    out2 = call("link", space, {"id": loop["id"], "ref": "visit:visit:v1"})
    assert len(out2["loop"]["evidence"]) == 1


def test_link_rejects_records_outside_the_given_set():
    space = {}
    loop = add(space)
    with pytest.raises(BadRequest):
        call("link", space, {"id": loop["id"], "ref": "visit:visit:zzz"})
    with pytest.raises(ApiError):
        call("link", space, {"id": loop["id"]})


def test_evidence_href_comes_only_from_the_record_itself():
    space = {}
    loop = add(space)
    plain = Record(ref="visit:visit:v9", card="visit", kind="Visit", title="Bad",
                   date="", text="", open_type="", open_id="")
    out = call("link", space, {"id": loop["id"], "ref": "visit:visit:v9"},
               records=[plain])
    # the href is the record's own link, never anything from the request body
    assert out["loop"]["evidence"][0]["href"] == plain.href == "/app/visit"
    with pytest.raises(BadRequest):
        call("link", space, {"id": loop["id"], "ref": "records:document:d1",
                             "href": "https://evil.example/"})


# ----------------------------------------------------- complete / reopen
def test_complete_requires_an_explicit_patient_reason():
    space = {}
    loop = add(space)
    with pytest.raises(BadRequest):
        call("complete", space, {"id": loop["id"]})
    with pytest.raises(BadRequest):
        call("complete", space, {"id": loop["id"], "reason": "  "})
    out = call("complete", space, {"id": loop["id"], "reason": "Seen and resolved."})
    assert out["loop"]["status"] == "completed"
    assert out["loop"]["completed_reason"] == "Seen and resolved."
    assert call("view", space)["loops"][0]["state"] == "closed"
    # completing twice is refused until it is reopened
    with pytest.raises(ApiError):
        call("complete", space, {"id": loop["id"], "reason": "again"})


def test_no_op_short_of_complete_ever_closes_a_loop():
    space = {}
    loop = add(space)
    call("link", space, {"id": loop["id"], "ref": "records:document:d1"})
    call("acknowledge", space, {"id": loop["id"]})
    assert call("view", space)["loops"][0]["status"] != "completed"


def test_reopen_returns_a_completed_loop_to_open():
    space = {}
    loop = add(space)
    call("complete", space, {"id": loop["id"], "reason": "done"})
    out = call("reopen", space, {"id": loop["id"]})
    assert out["loop"]["status"] == "open"
    assert any("Reopened" in n["text"] for n in out["loop"]["notes"])
    with pytest.raises(ApiError):
        call("reopen", space, {"id": loop["id"]})


def test_reopen_clears_the_completed_reason_so_the_loop_cannot_read_as_closed():
    space = {}
    loop = add(space)
    call("complete", space, {"id": loop["id"], "reason": "Seen and resolved."})
    out = call("reopen", space, {"id": loop["id"]})
    assert out["loop"]["completed_reason"] == "", \
        "a reopened loop must not still carry the reason it was closed with"
    shown = call("view", space)["loops"][0]
    assert shown["status"] == "open" and shown["completed_reason"] == ""


def test_titles_and_reasons_must_actually_say_something():
    # punctuation-only text is not a written reason or a title
    space = {}
    loop = add(space)
    with pytest.raises(BadRequest):
        call("complete", space, {"id": loop["id"], "reason": "…"})
    with pytest.raises(BadRequest):
        call("complete", space, {"id": loop["id"], "reason": "---"})
    with pytest.raises(BadRequest):
        call("add", space, {"kind": "referral", "title": "!!!"})
    with pytest.raises(BadRequest):
        call("propose", space, {"title": "??", "due": ""})


def test_unknown_and_missing_ids_are_404():
    space = {}
    with pytest.raises(NotFoundE):
        call("acknowledge", space, {"id": "g99"})
    with pytest.raises(ApiError):
        call("acknowledge", space, {})


# --------------------------------------------------------------- propose
def test_propose_creates_a_roundtable_task_and_is_idempotent():
    space = {}
    p1 = call("propose", space, {"title": "Ask about the addendum", "due": "2026-12-15"})
    assert p1["created"] is True
    loop = p1["loop"]
    assert loop["kind"] == "follow_up" and loop["origin"] == "roundtable"
    assert loop["title"] == "Ask about the addendum" and loop["due"] == "2026-12-15"
    p2 = call("propose", space, {"title": "Ask about the addendum", "due": "2026-12-15"})
    assert p2["created"] is False and p2["loop"]["id"] == loop["id"]
    # a different due date is a different task
    p3 = call("propose", space, {"title": "Ask about the addendum", "due": ""})
    assert p3["created"] is True and p3["loop"]["id"] != loop["id"]
    # once closed, the same proposal starts a new loop
    call("complete", space, {"id": loop["id"], "reason": "asked"})
    p4 = call("propose", space, {"title": "Ask about the addendum", "due": "2026-12-15"})
    assert p4["created"] is True and p4["loop"]["id"] != loop["id"]


def test_propose_validates_title_and_due():
    space = {}
    with pytest.raises(BadRequest):
        call("propose", space, {"title": "", "due": ""})
    with pytest.raises(BadRequest):
        call("propose", space, {"title": "x", "due": "tomorrow"})
    out = call("propose", space, {"title": "No due date", "due": ""})
    assert out["loop"]["due"] == ""


# ------------------------------------------------------------- time-aware
def test_states_track_the_due_date_against_today():
    space = {}
    add(space, "Overdue", due="2026-10-01")
    add(space, "Due soon", due="2026-11-20")     # within 14 days
    add(space, "Later", due="2027-06-01")
    add(space, "No due")
    loops = {l["title"]: l for l in call("view", space)["loops"]}
    assert loops["Overdue"]["state"] == "overdue"
    assert loops["Due soon"]["state"] == "due_soon"
    assert loops["Later"]["state"] == "upcoming"
    assert loops["No due"]["state"] == "no_due"
    assert call("view", space)["counts"]["overdue"] == 1


def test_a_closed_loop_is_never_overdue():
    space = {}
    loop = add(space, due="2026-01-01")
    call("complete", space, {"id": loop["id"], "reason": "resolved"})
    assert call("view", space)["loops"][0]["state"] == "closed"
