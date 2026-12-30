"""Helper's opt-in Cortex integration (consumers lane, W12).

POST /api/helper/chat may carry `cortex: true` (and an optional `card`) when
the person explicitly asks the Helper to use evidence from an area. Nothing
here searches Cortex without that flag: never on a plain prompt, never when
the person has not allowed the cross-card (swarm) consent, and never with a
made-up answer when Cortex is absent or fails. The citation checker stays in
force over the attached evidence: a key the model invents still costs the
sentence. An attached source is the person's own record: it names a real
Cortex identifier (card:type:id, the card matching the source itself), it is
never an AI-written draft, and with a card it stays inside that one card.
Evidence whose consent is revoked while the turn is in flight is never sent
to a model and never published as a source. Cortex itself is the parent's
module, imported at call time only. All data here is invented.
"""
from __future__ import annotations

import json
import sys
import types
from contextlib import contextmanager

import pytest

from balm import lanes
from balm.core import audit as audit_mod
from balm.core import audit_fields
from balm.lanes.helper import engine
from balm.testing import make_harness


@pytest.fixture()
def h():
    harness = make_harness(lanes=load_all_lanes())
    yield harness
    harness.close()


def load_all_lanes():
    return lanes.load_lanes()


@pytest.fixture(autouse=True)
def parent_registered_audit_actions():
    """The parent's shared-files pass registers helper.cortex; emulate that
    registration here (its shape is exactly the two count-only fields) so
    strict tests write the line instead of raising on an unregistered action.
    """
    action = "helper.cortex"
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
def fake_cortex(search):
    """Put a stand-in balm.lanes.ask.cortex in place (the parent's real module
    is not in this tree; tests never reach the network)."""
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


def recorder(payload, calls):
    def search(rc, q, *, card=None):
        calls.append({"q": q, "card": card, "user": rc.user.id})
        return payload
    return search


def sources_payload(n=2, excerpt="Ferritin 12 ng/mL, low (synthetic)."):
    # a real Cortex ref is card:type:id — here a labs report's own id
    return {"mode": "ranked", "sources": [
        {"key": f"C{i + 1}", "ref": f"labs:report:r{i}", "card": "labs", "kind": "result",
         "title": f"Synthetic ferritin {i}", "date": "2026-10-01", "href": "/app/labs",
         "excerpt": excerpt, "ai": False, "part": 1, "parts": 2} for i in range(n)]}


def chat(ac, text, extra=None):
    msgs = [{"role": "user", "content": text}]
    return ac.post("/api/helper/chat", json={"messages": msgs, **(extra or {})})


def script(h, *steps):
    for s in steps:
        h.fake_ai.add_script(json.dumps(s), purpose=engine.PURPOSE)


def helper_calls(h):
    return [c for c in h.fake_ai.calls if c["method"] == "chat" and c["purpose"] == engine.PURPOSE]


def cortex_audit(ac):
    rows = [r for r in audit_mod.for_subject(ac.user["id"], limit=50) if r["action"] == "helper.cortex"]
    assert len(rows) == 1, rows
    return rows[0]["meta"]


def test_explicit_opt_in_attaches_ranked_evidence_and_sources(h):
    ac = h.login("member")
    calls = []
    with fake_cortex(recorder(sources_payload(), calls)):
        script(h, {"reply": "Ferritin 12 ng/mL, low (synthetic). [S1]"})
        r = chat(ac, "What did my last ferritin say?", {"cortex": True, "card": "labs"})
        assert r.status_code == 200, r.text
        out = r.json()["data"]
    # searched once, with the person's own question and card
    assert len(calls) == 1 and calls[0]["q"] == "What did my last ferritin say?" and calls[0]["card"] == "labs"
    # the ranked evidence reached the model with citable keys
    system = helper_calls(h)[0]["messages"][0]["content"]
    assert "CORTEX EVIDENCE" in system and "[S1]" in system and "Ferritin 12 ng/mL, low (synthetic)." in system
    assert out["cortex"] == {"status": "attached", "attached": 2}
    assert out["steps"][0]["tool"] == "search_cortex"
    assert out["checked"]["dropped"] == 0
    hrefs = {s.get("href") for s in out["sources"]}
    assert "/app/labs" in hrefs
    keys = {s.get("key") for s in out["sources"]}
    assert {"S1", "S2"} <= keys
    # scoped provenance: every attached source names the record it came from
    refs = {s.get("ref") for s in out["sources"] if s.get("type") == "cortex"}
    assert refs == {"labs:report:r0", "labs:report:r1"}


def test_a_plain_prompt_never_calls_cortex(h):
    ac = h.login("member")
    calls = []
    with fake_cortex(recorder(sources_payload(), calls)):
        script(h, {"reply": "Nothing needed looking up."})
        r = chat(ac, "Hello there")
        assert r.status_code == 200
        out = r.json()["data"]
    assert calls == [] and "cortex" not in out
    assert all(s["tool"] != "search_cortex" for s in out["steps"])


@pytest.mark.parametrize("value", ["true", 1, {}, [], "yes"])
def test_only_true_opts_in(h, value):
    ac = h.login("member")
    calls = []
    with fake_cortex(recorder(sources_payload(), calls)):
        script(h, {"reply": "Asking without the switch does not search."})
        r = chat(ac, "Is my ferritin low?", {"cortex": value})
        assert r.status_code == 200, r.text
    assert calls == [], "only cortex: true (the shell's explicit button) triggers a search"


def test_a_missing_cortex_module_costs_the_evidence_not_the_answer(h, monkeypatch):
    ac = h.login("member")
    monkeypatch.setitem(sys.modules, 'balm.lanes.ask.cortex', None)
    script(h, {"reply": "Your ferritin was low; I could not attach evidence just now."})
    r = chat(ac, "Is my ferritin low?", {"cortex": True})
    assert r.status_code == 200, r.text
    out = r.json()["data"]
    assert out["cortex"]["status"] == "unavailable" and out["cortex"]["attached"] == 0
    assert out["reply"].startswith("Your ferritin was low")
    assert cortex_audit(ac) == {"count": 0, "unavailable": True}


def test_a_failing_search_is_graceful(h):
    ac = h.login("member")

    def boom(rc, q, *, card=None):
        raise RuntimeError("cortex is down")

    with fake_cortex(boom):
        script(h, {"reply": "Answered without the evidence search."})
        r = chat(ac, "Is my ferritin low?", {"cortex": True})
        assert r.status_code == 200, r.text
        out = r.json()["data"]
    assert out["cortex"]["status"] == "unavailable"


def test_without_the_cross_card_consent_nothing_is_read(h):
    ac = h.login("member", consents=("store", "ai_processing"))
    calls = []
    with fake_cortex(recorder(sources_payload(), calls)):
        script(h, {"reply": "Consent for that is off; here is what I know without it."})
        r = chat(ac, "Search every card for my ferritin", {"cortex": True})
        assert r.status_code == 200, r.text
        out = r.json()["data"]
    assert calls == [], "cross-card reading needs the swarm consent, as search_my_records requires"
    assert out["cortex"]["status"] == "consent_off"


def test_a_bad_card_is_refused(h):
    ac = h.login("member")
    script(h, {"reply": "no"})
    for extra in ({"cortex": True, "card": "pharmacy"}, {"cortex": True, "card": 5},
                  {"cortex": True, "card": "labs; DROP"}, {"card": "labs"}):
        with fake_cortex(recorder(sources_payload(), [])):
            r = chat(ac, "What about my labs?", extra)
            assert r.status_code == 400, extra
    r = chat(ac, "What about my labs?", {"cortex": True, "card": "records"})  # a known card passes
    assert r.status_code == 200


def test_unknown_fields_are_still_rejected(h):
    ac = h.login("member")
    r = chat(ac, "hello", {"bogus": 1})
    assert r.status_code == 400


def test_evidence_is_bounded_and_the_caller_budget_kept(h):
    ac = h.login("member")
    calls = []
    big = sources_payload(n=40, excerpt="x" * 5000)
    with fake_cortex(recorder(big, calls)):
        script(h, {"reply": "Kept short."})
        r = chat(ac, "Everything about ferritin", {"cortex": True})
        assert r.status_code == 200, r.text
        out = r.json()["data"]
    assert len(calls) == 1, "one search per opted-in message"
    assert out["cortex"]["attached"] <= 6
    system = helper_calls(h)[0]["messages"][0]["content"]
    block = system[system.index("CORTEX EVIDENCE"):]
    assert len(block) <= engine.TOOL_RESULT_CHARS + 400  # the block never outgrows the turn's budget


def test_the_citation_checker_still_rules_over_attached_evidence(h):
    ac = h.login("member")
    with fake_cortex(recorder(sources_payload(), [])):
        script(h, {"reply": "Zebras migrate at dusk. [S9]"})
        r = chat(ac, "What did my ferritin say?", {"cortex": True})
        assert r.status_code == 200, r.text
        out = r.json()["data"]
    assert out["checked"]["dropped"] >= 1, "a key the evidence does not hold still costs the sentence"
    assert "S9" not in {s.get("key") for s in out["sources"]}


# ------------------------------------------------------- source provenance
def test_an_ai_written_source_is_never_attached_as_evidence(h):
    ac = h.login("member")
    payload = {"mode": "ranked", "sources": [
        dict(sources_payload()["sources"][0]),
        {"key": "C9", "ref": "imaging:draft:d1", "card": "imaging",
         "kind": "AI image read you marked as reviewed", "title": "Synthetic AI read",
         "date": "2026-10-01", "href": "/app/imaging", "excerpt": "AI-written impression (synthetic).",
         "ai": True, "part": 1, "parts": 1}]}
    with fake_cortex(recorder(payload, [])):
        script(h, {"reply": "Ferritin was low. [S1]"})
        r = chat(ac, "What did my ferritin say?", {"cortex": True})
        assert r.status_code == 200, r.text
        out = r.json()["data"]
    assert out["cortex"]["attached"] == 1, "the AI draft never joins the evidence"
    blob = json.dumps(out["sources"])
    assert "AI-written impression" not in blob and "imaging:draft:d1" not in blob


def test_a_source_from_another_card_is_dropped_when_the_person_scoped_one(h):
    ac = h.login("member")
    payload = {"mode": "ranked", "sources": [
        dict(sources_payload()["sources"][0]),
        {"key": "C9", "ref": "records:document:doc1", "card": "records", "kind": "Document",
         "title": "Synthetic discharge letter", "date": "2026-10-01", "href": "/app/records",
         "excerpt": "A letter outside the asked card (synthetic).", "ai": False, "part": 1, "parts": 1}]}
    with fake_cortex(recorder(payload, [])):
        script(h, {"reply": "Ferritin was low. [S1]"})
        r = chat(ac, "What did my ferritin say?", {"cortex": True, "card": "labs"})
        assert r.status_code == 200, r.text
        out = r.json()["data"]
    assert out["cortex"]["attached"] == 1, "a card-scoped ask stays inside that card"
    assert "A letter outside the asked card" not in json.dumps(out["sources"])


def test_a_source_without_a_real_card_type_id_ref_is_dropped(h):
    ac = h.login("member")
    payload = {"mode": "ranked", "sources": [
        dict(sources_payload()["sources"][0]),
        {"key": "C8", "ref": "record:rec9", "card": "labs", "kind": "result",
         "title": "Synthetic no-provenance row", "date": "2026-10-01", "href": "/app/labs",
         "excerpt": "No usable reference (synthetic).", "ai": False, "part": 1, "parts": 1},
        {"key": "C7", "ref": "records:document:doc1", "card": "labs", "kind": "result",
         "title": "Synthetic contradicting row", "date": "2026-10-01", "href": "/app/labs",
         "excerpt": "Its ref names another card (synthetic).", "ai": False, "part": 1, "parts": 1}]}
    with fake_cortex(recorder(payload, [])):
        script(h, {"reply": "Ferritin was low. [S1]"})
        r = chat(ac, "What did my ferritin say?", {"cortex": True})
        assert r.status_code == 200, r.text
        out = r.json()["data"]
    assert out["cortex"]["attached"] == 1
    blob = json.dumps(out["sources"])
    assert "No usable reference" not in blob and "another card" not in blob


# ---------------------------------------------------------------- revocation
def test_evidence_revoked_during_the_search_is_never_sent(h):
    ac = h.login("member")
    calls = []

    def search_and_revoke(rc, q, *, card=None):
        calls.append({"q": q, "card": card})
        rc.consent.set("swarm", False)  # the person switches cross-card reading off mid-search
        return sources_payload()

    with fake_cortex(search_and_revoke):
        script(h, {"reply": "Answered without the evidence."})
        r = chat(ac, "What did my ferritin say?", {"cortex": True})
        assert r.status_code == 200, r.text
        out = r.json()["data"]
    assert len(calls) == 1, "the search itself already happened; its result is what must not go on"
    system = helper_calls(h)[0]["messages"][0]["content"]
    assert "CORTEX EVIDENCE" not in system, "revoked evidence never reaches the model"
    assert "Ferritin 12 ng/mL" not in system
    assert out["cortex"] == {"status": "revoked", "attached": 0}
    assert not any(s.get("type") == "cortex" for s in out["sources"])
    assert cortex_audit(ac) == {"count": 0, "unavailable": True}


def test_evidence_revoked_during_the_reply_is_never_published(h, monkeypatch):
    ac = h.login("member")
    from balm.core import consent as consent_mod
    real_run_turn = engine.run_turn

    def run_turn_then_revoke(ai, tools, messages, **kw):
        consent_mod.set_consent(ac.user["id"], "swarm", False)  # revoked while the answer is on the way
        return real_run_turn(ai, tools, messages, **kw)

    monkeypatch.setattr(engine, "run_turn", run_turn_then_revoke)
    with fake_cortex(recorder(sources_payload(), [])):
        script(h, {"reply": "Ferritin 12 ng/mL, low (synthetic). [S1]"})
        r = chat(ac, "What did my ferritin say?", {"cortex": True})
        assert r.status_code == 200, r.text
        out = r.json()["data"]
    assert out["cortex"] == {"status": "revoked", "attached": 0}
    assert 'Ferritin 12' not in out['reply'] and not out['saved']
    keys = {s.get("key") for s in out["sources"]}
    assert "S1" not in keys and "S2" not in keys, "revoked evidence is never published as a source"
    assert not any(str(s.get("ref") or "").startswith("labs:") for s in out["sources"])


def test_the_audit_never_carries_the_question(h):
    ac = h.login("member")
    calls = []
    with fake_cortex(recorder(sources_payload(), calls)):
        script(h, {"reply": "Ferritin 12 ng/mL, low (synthetic). [S1]"})
        assert chat(ac, "Zebras migrate at dusk for ferritin reasons?", {"cortex": True, "card": "labs"}).status_code == 200
    rows = audit_mod.for_subject(ac.user["id"], limit=50)
    assert any(r["action"] == "helper.chat" for r in rows), "the turn itself is still audited"
    assert all("Zebras migrate" not in str(r) for r in rows)
    # the parent registers helper.cortex with exactly these two count-only fields
    assert cortex_audit(ac) == {"count": 2, "unavailable": False}
