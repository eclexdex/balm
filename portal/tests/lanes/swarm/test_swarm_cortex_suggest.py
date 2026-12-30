"""Swarm picker: opt-in Cortex source suggestions (consumers lane, W12).

POST /api/swarm/records/suggest {q, card?} asks the parent's Cortex what it
would rank for the person's question and matches the hits against what the
picker itself offers. A Cortex ref is card:type:id, and it names the record a
timeline entry points at — the entry's ref_id, which is a different thing
from the entry's own id. A ref that matches no offered entry is dropped,
never substituted by a similar title or date: titles and days are display,
not keys, and two records can share both. A suggestion is only ever a
suggestion: nothing is chosen, written or run by it, AI-draft sources are
never suggested. The question travels in the POST body, never in a URL.
Synthetic data only.
"""
from __future__ import annotations

import sys
import types
from contextlib import contextmanager

import pytest

from balm.core import audit as audit_mod
from balm.core import audit_fields
from balm.core import timeline as tl
from balm.lanes.swarm import LANE
from balm.testing import make_harness

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from swarmhelpers import content_lanes  # noqa: E402

VISIT = {"visit": {"visit.json": {"visits": [
    {"id": "v1", "reason": "nodule", "summary": "Synthetic record. Nodule 7 mm, stable."},
    {"id": "v2", "reason": "nodule", "summary": "Synthetic record. Nodule 8 mm."},
    {"id": "v3a", "reason": "nodule", "summary": "Synthetic record. Same title, same day, first."},
    {"id": "v3b", "reason": "nodule", "summary": "Synthetic record. Same title, same day, second."}]}}}
Q = "What changed between my two synthetic nodule visits?"


@pytest.fixture(autouse=True)
def parent_registered_audit_actions():
    """The parent's shared-files pass registers swarm.suggest; emulate that
    registration (its shape is exactly the two count-only fields) so strict
    tests write the line instead of raising on an unregistered action.
    """
    action = "swarm.suggest"
    added = action not in audit_fields.REGISTRY
    if added:
        audit_fields.REGISTRY[action] = {"targets": {},
                                         "fields": {"count": audit_fields.COUNT,
                                                    "unavailable": audit_fields.YESNO},
                                         "numbered": None}
    yield
    if added:
        audit_fields.REGISTRY.pop(action, None)


@contextmanager
def fake_cortex(payload=None, error=None, calls=None):
    def search(rc, q, *, card=None):
        if error is not None:
            raise error
        if calls is not None:
            calls.append({"q": q, "card": card})
        return payload

    mod = types.SimpleNamespace(search=search)
    old = sys.modules.get("balm.lanes.ask.cortex")
    sys.modules["balm.lanes.ask.cortex"] = mod
    try:
        yield mod
    finally:
        if old is None:
            sys.modules.pop("balm.lanes.ask.cortex", None)
        else:
            sys.modules["balm.lanes.ask.cortex"] = old


def emit(uid, card, kind, title, ref_type, ref_id, when="2026-10-06"):
    return str(tl.emit(uid, card=card, kind=kind, occurred_at=when, title=title,
                       ref_type=ref_type, ref_id=ref_id))


def src(ref=None, card="visit", title="", date="2026-10-06", excerpt="nodule grew by 1 mm", ai=False):
    return {"key": "C", "ref": ref, "card": card, "kind": "note", "title": title, "date": date,
            "href": f"/app/{card}", "excerpt": excerpt, "ai": ai, "part": 1, "parts": 1}


def suggest(ac, body):
    return ac.post("/api/swarm/records/suggest", json=body)


def suggest_audit(ac):
    rows = [r for r in audit_mod.for_subject(ac.user["id"], limit=50) if r["action"] == "swarm.suggest"]
    assert len(rows) == 1, rows
    return rows[0]["meta"]


@pytest.fixture
def seeded():
    # the stand-in visit lane gives the emitted entries something to read,
    # as in the picker tests: only what the picker would offer can be suggested
    h = make_harness(lanes=[LANE, *content_lanes(VISIT)])
    try:
        ac = h.login(consents=("store", "ai_processing", "swarm"))
        rid1 = emit(ac.user["id"], "visit", "visit", "Synthetic clinic: nodule check", "visit", "v1")
        rid2 = emit(ac.user["id"], "visit", "visit", "Synthetic clinic: nodule recheck", "visit", "v2")
        acct = emit(ac.user["id"], "account", "account.created", "Account created", "user", ac.user["id"])
        yield h, ac, rid1, rid2, acct
    finally:
        h.close()


def test_suggestions_follow_the_cortex_ref_to_the_timelines_ref_id_and_never_run_anything(seeded):
    _h, ac, rid1, rid2, acct = seeded
    calls = []
    payload = {"mode": "ranked", "sources": [
        # the ref names visit v2's own record id: the timeline entry that
        # points at it is matched by ref_id — its own id is a different thing
        src(ref="visit:visit:v2", title="Synthetic clinic: nodule recheck", excerpt="8 mm at the recheck"),
        # a ref naming a record no offered entry points at is dropped even
        # when its title and date match an offered entry: no substitution
        src(ref="visit:visit:v7", title="Synthetic clinic: nodule check", excerpt="7 mm at the first"),
        # the first visit by its own ref: matched
        src(ref="visit:visit:v1", title="Synthetic clinic: nodule check", excerpt="7 mm at the first"),
        # never suggested: an AI draft, a ref that is not card:type:id, and a
        # ref whose card contradicts the source's own card
        src(ref="visit:visit:v1", title="Earlier AI review", excerpt="an AI draft", ai=True),
        src(ref="record:not-a-card-type-id", title="Synthetic clinic: nodule recheck", excerpt="malformed"),
        src(ref="labs:report:41", card="visit", title="Synthetic clinic: nodule check", excerpt="contradicting"),
    ]}
    with fake_cortex(payload=payload, calls=calls):
        r = suggest(ac, {"q": Q, "card": "visit"})
        assert r.status_code == 200, r.text
        got = r.json()["data"]
    assert calls == [{"q": Q, "card": "visit"}]
    assert got["unavailable"] is False and got["mode"] == "ranked"
    assert [s["id"] for s in got["suggestions"]] == [rid2, rid1], "Cortex's rank is kept, unmatched hits dropped"
    assert got["suggestions"][0]["title"] == "Synthetic clinic: nodule recheck"
    assert got["suggestions"][0]["why"] == "8 mm at the recheck"
    assert got["skipped"] == 4
    assert acct not in [s["id"] for s in got["suggestions"]]
    # nothing ran and no model was asked: the person still chooses everything
    assert not _h.fake_ai.calls
    from balm.lanes.swarm.engine import store
    assert store.list_runs(ac.user["id"], 10) == []


def test_an_ambiguous_title_and_day_matches_only_the_record_the_ref_names(seeded):
    _h, ac, _rid1, _rid2, _acct = seeded
    # two offered entries with one title and one day: only the ref decides
    rid_a = emit(ac.user["id"], "visit", "visit", "Synthetic clinic: twin check", "visit", "v3a")
    rid_b = emit(ac.user["id"], "visit", "visit", "Synthetic clinic: twin check", "visit", "v3b")
    assert rid_a != rid_b
    payload = {"mode": "ranked", "sources": [
        src(ref="visit:visit:v3b", title="Synthetic clinic: twin check", excerpt="the second one")]}
    with fake_cortex(payload=payload):
        got = suggest(ac, {"q": Q}).json()["data"]
    assert [s["id"] for s in got["suggestions"]] == [rid_b], "the entry the ref names, never either lookalike"
    assert got["skipped"] == 0


def test_a_ref_is_matched_against_ref_id_never_the_entrys_own_id(seeded):
    _h, ac, rid1, _rid2, _acct = seeded
    # the old bug: a ref carrying a timeline entry id matched it; a Cortex ref
    # names a record id, and an entry id is not one
    payload = {"mode": "ranked", "sources": [src(ref=f"visit:visit:{rid1}", title="whatever",
                                                 excerpt="entry id is not a record id")]}
    with fake_cortex(payload=payload):
        got = suggest(ac, {"q": Q}).json()["data"]
    assert got["suggestions"] == [] and got["skipped"] == 1


def test_the_ref_parser_names_the_record_a_cortex_ref_points_at():
    from balm.lanes.swarm.routes import _ref_ident
    assert _ref_ident("visit:visit:v1", "visit") == "v1"
    assert _ref_ident("swarm:run:abc", "swarm") == "abc"
    assert _ref_ident("records:note:n1", "records") == "n1"
    # a dated lab report ref names its report, not its day
    assert _ref_ident("labs:report:41:2026-10-01", "labs") == "41"
    assert _ref_ident("labs:report:41:undated", "labs") == "41"
    # nothing else names a record
    for ref, card in (("record:1", "visit"), ("visit:visit:", "visit"), ("visit::v1", "visit"),
                      ("labs:report:41", "visit"), ("visit:visit:v1:2026-10-01", "visit"),
                      ("labs:report:41:2026-13", "labs"), ("", "visit"), (None, "visit"),
                      ("labs:item:7 extra", "labs")):
        assert _ref_ident(ref, card) == "", (ref, card)


def test_suggestions_survive_without_a_card_and_cap_at_the_bound(seeded):
    _h, ac, rid1, _rid2, _acct = seeded
    payload = {"mode": "ranked", "sources": [src(ref="visit:visit:v1") for _ in range(20)]}
    with fake_cortex(payload=payload):
        got = suggest(ac, {"q": Q}).json()["data"]
    assert len(got["suggestions"]) <= 8 and got["suggestions"][0]["id"] == rid1
    seen = {s["id"] for s in got["suggestions"]}
    assert seen == {rid1}, "the same entry suggested once, however many times Cortex named it"


def test_an_unavailable_cortex_says_so_and_still_offers_the_manual_picker(seeded, monkeypatch):
    _h, ac, _rid1, _rid2, _acct = seeded
    monkeypatch.setitem(sys.modules, 'balm.lanes.ask.cortex', None)
    r = suggest(ac, {"q": Q})
    assert r.status_code == 200, r.text
    assert r.json()["data"] == {"suggestions": [], "mode": None, "unavailable": True, "skipped": 0}
    assert suggest_audit(ac) == {"count": 0, "unavailable": True}
    with fake_cortex(error=RuntimeError("down")):
        r = suggest(ac, {"q": Q})
        assert r.status_code == 200 and r.json()["data"]["unavailable"] is True


def test_suggesting_needs_the_cross_card_consent(harness):
    ac = harness.login(consents=("store", "ai_processing"))
    r = suggest(ac, {"q": Q})
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"


def test_the_body_is_checked_before_anything_is_searched(seeded):
    _h, ac, _rid1, _rid2, _acct = seeded
    calls = []
    with fake_cortex(payload={"mode": "ranked", "sources": []}, calls=calls):
        for bad in ({}, {"q": ""}, {"q": "hi"}, {"q": "x" * 301}, {"q": 5},
                    {"q": Q, "card": "pharmacy"}, {"q": Q, "card": 7}, {"q": Q, "extra": 1}):
            r = suggest(ac, bad)
            assert r.status_code == 400, bad
    assert calls == [], "a refused body never reaches Cortex"


def test_only_the_persons_own_timeline_is_considered(seeded):
    _h, ac, rid1, _rid2, _acct = seeded
    other = _h.login(consents=("store", "ai_processing", "swarm"))
    emit(other.user["id"], "visit", "visit", "Someone else's visit", "visit", "v9")
    with fake_cortex(payload={"mode": "ranked", "sources": [src(ref="visit:visit:v9",
                                                                title="Someone else's visit"),
                                                             src(ref="visit:visit:v1")]}):
        got = suggest(ac, {"q": Q}).json()["data"]
    assert [s["id"] for s in got["suggestions"]] == [rid1], "another account's entry is never matched or named"


def test_the_audit_carries_only_the_two_registered_counts_and_never_the_question(seeded):
    _h, ac, rid1, _rid2, _acct = seeded
    with fake_cortex(payload={"mode": "ranked", "sources": [src(ref="visit:visit:v1")]}, calls=[]):
        assert suggest(ac, {"q": Q, "card": "visit"}).status_code == 200
    rows = audit_mod.for_subject(ac.user["id"], limit=50)
    assert all(Q not in str(r) for r in rows)
    # the parent registers swarm.suggest with exactly these two count-only fields
    assert suggest_audit(ac) == {"count": 1, "unavailable": False}
