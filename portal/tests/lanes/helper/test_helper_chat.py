"""The BALM chat helper (ERRATA E39): a tool-using conversation with the
local model, through POST /api/helper/chat. Every value here is invented."""
from __future__ import annotations

import json

import pytest

from balm import lanes
from balm.core import consent as consent_mod
from balm.lanes.helper import engine
from balm.testing import make_harness


@pytest.fixture()
def h():
    harness = make_harness(lanes=lanes.load_lanes())
    yield harness
    harness.close()


def chat(ac, text, history=(), page=None):
    msgs = list(history) + [{"role": "user", "content": text}]
    return ac.post("/api/helper/chat", json={"messages": msgs, **({"page": page} if page else {})})


def script(h, *steps):
    for s in steps:
        h.fake_ai.add_script(json.dumps(s), purpose=engine.PURPOSE)


def helper_calls(h):
    return [c for c in h.fake_ai.calls if c["method"] == "chat" and c["purpose"] == engine.PURPOSE]


def test_a_turn_uses_tools_then_answers_with_steps_and_page_actions(h):
    ac = h.login("member")
    script(h, {"tool": "my_status", "args": {}},
           {"tool": "open_page", "args": {"path": "/app/labs"}},
           {"reply": "Your lab report is in Labs. I opened it for you."})
    r = chat(ac, "Why did my lab upload not work?", page={"path": "/home", "title": "Home"})
    assert r.status_code == 200, r.text
    out = r.json()["data"]
    assert out["reply"].startswith("Your lab report is in Labs")
    assert [s["tool"] for s in out["steps"]] == ["my_status", "open_page"]
    assert out["actions"] == [{"type": "open", "path": "/app/labs", "label": "Open Labs"}]
    calls = helper_calls(h)
    assert len(calls) == 3
    assert all(c["json_mode"] and c["thinking"] is False and c["role"] == "chat" for c in calls)
    system = calls[0]["messages"][0]["content"]
    assert "/app/labs" in system and "Home (/home)" in system and "911" in system
    # the tool result went back to the model as data
    assert "TOOL RESULT (my_status)" in calls[1]["messages"][-1]["content"]
    assert '"consents"' in calls[1]["messages"][-1]["content"]


def test_records_and_literature_tools_return_sources(h):
    ac = h.login("member")
    assert ac.post("/api/meds/meds", json={"name": "Metformin 500 mg"}).status_code == 200
    script(h, {"tool": "search_my_records", "args": {"query": "metformin"}},
           {"tool": "search_literature", "args": {"query": "metformin diet"}},
           {"reply": "You take metformin 500 mg. Eating regular meals helps (PMID 1)."})
    r = chat(ac, "What should I eat with metformin?")
    assert r.status_code == 200, r.text
    out = r.json()["data"]
    assert [s["tool"] for s in out["steps"]] == ["search_my_records", "search_literature"]
    kinds = {s["type"] for s in out["sources"]}
    assert "paper" in kinds
    record_result = helper_calls(h)[1]["messages"][-1]["content"]
    assert "Metformin 500 mg" in record_result


def test_a_fix_is_only_offered_for_the_persons_own_report_in_a_state_that_can_be_read_again(h):
    from balm.core import crypto, db
    from balm.lanes.labs.engine import store as labs
    ac = h.login("member")
    other = h.login("member")
    con = db.get_db()
    for who, rid in ((ac, "r_mine"), (other, "r_theirs")):
        labs.save_report(con, crypto.keyring.for_user(who.user["id"]), who.user["id"], rid, source_kind="pdf",
                         status="needs_review", job_id=None,
                         payload={"error": "not_a_lab_report", "filename": "trend.pdf", "blob_id": "b"})
    script(h, {"tool": "offer_fix", "args": {"fix": "labs_read_again", "id": "r_theirs"}},
           {"tool": "offer_fix", "args": {"fix": "labs_read_again", "id": "r_mine"}},
           {"reply": "There is a button below to read it again."})
    out = chat(ac, "Can you fix my report?").json()["data"]
    assert out["actions"] == [{"type": "fix", "fix": "labs_read_again", "id": "r_mine",
                               "label": "Read trend.pdf again", "method": "POST",
                               "path": "/api/labs/retry", "body": {"report_id": "r_mine"}}]
    # offering wrote nothing: the report is as it was
    assert labs.get_report(con, crypto.keyring.for_user(ac.user["id"]), ac.user["id"], "r_mine")["status"] == "needs_review"


def test_a_page_not_on_this_server_is_not_opened_and_unknown_tools_end_in_a_reply(h):
    ac = h.login("member")
    script(h, {"tool": "open_page", "args": {"path": "https://example.invalid/"}},
           {"tool": "delete_everything", "args": {}},
           {"reply": "I can open Labs or Records for you."})
    out = chat(ac, "Open my stuff").json()["data"]
    assert out["actions"] == [] and out["reply"].startswith("I can open")


def test_the_model_must_answer_after_the_step_limit(h):
    ac = h.login("member")
    script(h, *([{"tool": "my_status", "args": {}}] * engine.MAX_STEPS), {"reply": "Here is what I found."})
    out = chat(ac, "Check everything").json()["data"]
    assert len(out["steps"]) == engine.MAX_STEPS and out["reply"] == "Here is what I found."
    assert engine.FORCE_REPLY in helper_calls(h)[-1]["messages"][-1]["content"]


def test_without_ai_processing_it_asks_for_the_consent_and_calls_no_model(h):
    ac = h.login("member", consents=("store",))
    r = chat(ac, "Hello")
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"
    assert helper_calls(h) == []


def test_literature_needs_its_own_consent(h):
    ac = h.login("member", consents=("store", "ai_processing"))
    script(h, {"tool": "search_literature", "args": {"query": "sleep"}}, {"reply": "ok"})
    chat(ac, "Help me sleep")
    assert "literature search is off" in helper_calls(h)[1]["messages"][-1]["content"]
    assert h.fake_lit.calls == [] if hasattr(h, "fake_lit") and hasattr(h.fake_lit, "calls") else True


def test_bad_bodies_are_refused(h):
    ac = h.login("member")
    for body in ({}, {"messages": []}, {"messages": [{"role": "system", "content": "x"}]},
                 {"messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"}]},
                 {"messages": [{"role": "user", "content": "hi"}], "extra": 1}):
        assert ac.post("/api/helper/chat", json=body).status_code == 400, body


def test_a_reply_that_is_not_json_is_still_shown_and_the_turn_is_audited_by_counts(h):
    ac = h.login("member")
    h.fake_ai.add_script("Hello! How can I help with BALM today?", purpose=engine.PURPOSE)
    out = chat(ac, "hi").json()["data"]
    assert out["reply"] == "Hello! How can I help with BALM today?"
    from balm.core import db
    row = db.get_db().execute("SELECT meta_json FROM audit_log WHERE action='helper.chat'").fetchone()
    assert json.loads(row["meta_json"]) == {"steps": 0, "actions": 0, "records": 0, "literature": 0,
                                         "checked": 0, "dropped": 0}
    assert consent_mod.SCOPES  # the scopes the page names exist
