"""The chat helper, second part (ERRATA E40): saved chats, live steps, checked
record statements with links, and the hand-off to a person. Invented data only."""
from __future__ import annotations

import json

import pytest

from balm import lanes
from balm.core import crypto, db
from balm.lanes.helper import check, engine, store
from balm.testing import make_harness


@pytest.fixture()
def h():
    harness = make_harness(lanes=lanes.load_lanes())
    yield harness
    harness.close()


def script(h, *steps):
    for s in steps:
        h.fake_ai.add_script(s if isinstance(s, str) else json.dumps(s), purpose=engine.PURPOSE)


def chat(ac, text, history=(), thread_id=None, stream=False):
    body = {"messages": list(history) + [{"role": "user", "content": text}]}
    if thread_id:
        body["thread_id"] = thread_id
    headers = {"Accept": "application/x-ndjson"} if stream else {}
    return ac.post("/api/helper/chat", json=body, headers=headers)


def add_a1c(h, ac):
    """An invented lab value, straight into the person's Labs."""
    from balm.lanes.labs.engine import store as labs
    from balm.lanes.labs.engine.agree import single_voter_rows
    from balm.lanes.labs.engine.rows import Row
    uid = ac.user["id"]
    uk = crypto.keyring.for_user(uid)
    con = db.get_db()
    labs.save_report(con, uk, uid, "r_a1c", source_kind="pdf", status="done", job_id=None, payload={"filename": "a1c.pdf"})
    row = Row(name_raw="Hemoglobin A1c", value_raw="7.4", unit_raw="%", range_raw="4.0-5.6", flag_raw="H",
              collected="2026-10-01")
    labs.save_facts(con, uk, uid, "r_a1c", single_voter_rows([row], sex=None, age_years=None))


# ------------------------------------------------------------- saved chats
def test_a_conversation_is_saved_sealed_reopened_and_deleted(h):
    ac = h.login("member")
    script(h, {"reply": "Hello! What can I do?"}, {"reply": "Labs is where your results are."})
    first = chat(ac, "Hi").json()["data"]
    assert first["saved"] is True and store.ID_RE.fullmatch(first["thread_id"])
    history = [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": first["reply"]}]
    second = chat(ac, "Where are my labs?", history, thread_id=first["thread_id"]).json()["data"]
    assert second["thread_id"] == first["thread_id"]
    listed = ac.get("/api/helper/threads").json()["data"]
    assert listed["saving"] is True
    assert [(t["id"], t["title"], t["messages"]) for t in listed["threads"]] == [(first["thread_id"], "Hi", 4)]
    got = ac.get(f"/api/helper/threads/{first['thread_id']}").json()["data"]
    assert [m["role"] for m in got["messages"]] == ["user", "assistant", "user", "assistant"]
    assert "steps" in got["messages"][1], "an earlier reply keeps what it was saved with"
    # sealed: the words are not in the database file in the clear
    row = db.get_db().execute("SELECT body_enc FROM helper_threads").fetchone()
    assert b"Where are my labs" not in bytes(row["body_enc"])
    # someone else cannot read or delete it
    other = h.login("member")
    assert other.get(f"/api/helper/threads/{first['thread_id']}").status_code == 404
    assert other.delete(f"/api/helper/threads/{first['thread_id']}").status_code == 404
    assert ac.delete(f"/api/helper/threads/{first['thread_id']}").status_code == 200
    assert ac.get("/api/helper/threads").json()["data"]["threads"] == []


def test_without_the_store_consent_nothing_is_saved(h):
    ac = h.login("member")
    assert ac.put("/api/account/consents", json={"consents": {"store": False}}).status_code == 200
    script(h, {"reply": "Hello."})
    out = chat(ac, "Hi").json()["data"]
    assert out["saved"] is False and out["thread_id"] is None
    assert ac.get("/api/helper/threads").json()["data"] == {"threads": [], "saving": False, "more": False}


# ------------------------------------------------------------- live steps
def test_a_page_that_asks_gets_each_step_as_it_happens_then_the_answer(h):
    ac = h.login("member")
    script(h, {"tool": "my_status", "args": {}}, {"reply": "All your uploads look fine."})
    r = chat(ac, "Is everything ok?", stream=True)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    events = [json.loads(line) for line in r.text.strip().split("\n")]
    assert [(e["type"], e.get("state")) for e in events] == [("step", "start"), ("step", "done"), ("done", None)]
    assert events[0]["label"] == engine.STEP_LABELS["my_status"]
    assert events[-1]["reply"] == "All your uploads look fine." and events[-1]["saved"] is True


def test_a_streamed_turn_that_fails_says_so_in_the_stream_and_frees_the_person(h):
    ac = h.login("member")
    h.fake_ai.fail_next = True
    r = chat(ac, "Hi", stream=True)
    events = [json.loads(line) for line in r.text.strip().split("\n")]
    assert events[-1]["type"] == "error" and events[-1]["code"] == "ai_unavailable"
    script(h, {"reply": "Back again."})
    assert chat(ac, "Hi").status_code == 200, "the person is not left marked busy"


# ------------------------------------------------------------- checked statements
def test_what_it_says_about_the_records_is_checked_corrected_and_linked(h):
    ac = h.login("member")
    add_a1c(h, ac)
    script(h, {"tool": "my_labs", "args": {"test": "A1c"}},
           {"reply": "Your A1c was 7.6% on Oct 1, 2026 [S1]. Eat more vegetables."},
           {"reply": "Your A1c was 7.4% on Oct 1, 2026 [S1]. A common target is under 7%. Eat more vegetables."})
    out = chat(ac, "How is my A1c?").json()["data"]
    assert out["reply"].startswith("Your A1c was 7.4% on Oct 1, 2026 [S1].")
    assert out["checked"] == {"statements": 1, "corrected": True, "dropped": 0}
    rec = [s for s in out["sources"] if s["type"] == "record"]
    assert rec == [{"key": "S1", "type": "record", "card": "labs", "title": rec[0]["title"],
                    "date": "2026-10-01", "href": "/app/labs"}]
    correction = [c for c in h.fake_ai.calls if c["purpose"] == engine.PURPOSE][-1]["messages"][-1]["content"]
    assert "7.6" in correction and "not in S1" in correction


def test_a_statement_still_wrong_after_the_correction_is_left_out_and_said(h):
    ac = h.login("member")
    add_a1c(h, ac)
    script(h, {"tool": "my_labs", "args": {}},
           {"reply": "Your A1c was 9.9% [S1]. Walk every day."},
           {"reply": "Your A1c was 9.9% [S1]. Walk every day."})
    out = chat(ac, "How is my A1c?").json()["data"]
    assert "9.9" not in out["reply"] and "Walk every day." in out["reply"]
    assert out["checked"]["dropped"] == 1 and "I left out 1 statement" in out["reply"]


def test_the_checker_reads_numbers_and_dates_like_ask_does():
    b = check.SourceBook()
    b.add(card="labs", title="Hemoglobin A1c", date="2026-10-01", text="Hemoglobin A1c 7.4 % range 4.0-5.6 H", href="/app/labs")
    ok_text = "Your A1c was 7.4% on October 1, 2026 [S1]. Aim for walks of 30 minutes."
    assert check.verify(ok_text, b) == ([], 1)
    bad, n = check.verify("- Your A1c is under 7% [S1].\n- Your LDL was 142 [S2].", b)
    assert n == 2 and [f["why"] for f in bad] == ["the number 7 is not in S1", "it names S2, which no tool gave you"]
    text = "Intro.\n\n- Your LDL was 142 [S2].\n- Walk daily."
    assert check.drop(text, check.verify(text, b)[0]) == "Intro.\n\n- Walk daily."


# ------------------------------------------------------------- hand-off to a person
def test_a_person_can_ask_for_a_person_and_an_admin_answers_in_the_inbox(h):
    ac = h.login("member")
    admin = h.admin()
    msgs = [{"role": "user", "content": "My upload failed"}, {"role": "assistant", "content": "Try Read again."}]
    r = ac.post("/api/helper/support", json={"text": "It still fails, please help", "include_chat": True,
                                             "messages": msgs, "page": {"path": "/app/labs", "title": "Labs"}})
    assert r.status_code == 200, r.text
    sid = r.json()["data"]["id"]
    # sealed with the server key, not in the clear
    row = db.get_db().execute("SELECT body_enc FROM helper_support WHERE id=?", (sid,)).fetchone()
    assert b"please help" not in bytes(row["body_enc"])
    # a member cannot read the inbox
    assert ac.get("/api/helper/support/inbox").status_code == 403
    inbox = admin.get("/api/helper/support/inbox").json()["data"]
    assert inbox["open"] == 1
    req = inbox["requests"][0]
    assert req["text"] == "It still fails, please help" and req["chat"] == msgs
    assert req["from"]["id"] == ac.user["id"] and req["page"] == {"path": "/app/labs", "title": "Labs"}
    out = admin.post(f"/api/helper/support/{sid}/reply", json={"text": "I re-read it for you; it works now."})
    assert out.status_code == 200 and out.json()["data"]["status"] == "answered"
    mine = ac.get("/api/helper/support").json()["data"]
    assert mine["unread"] == 1 and mine["requests"][0]["replies"][0]["text"].startswith("I re-read it")
    assert "chat" not in mine["requests"][0]
    assert ac.post("/api/helper/support/seen", json={}).json()["data"]["marked"] == 1
    assert ac.get("/api/helper/support").json()["data"]["unread"] == 0
    closed = admin.post(f"/api/helper/support/{sid}/reply", json={"close": True}).json()["data"]
    assert closed["status"] == "closed"
    for bad in ({}, {"text": "   "}, {"text": "x", "include_chat": True, "messages": "nope"}):
        assert ac.post("/api/helper/support", json=bad).status_code == 400, bad
    assert admin.post(f"/api/helper/support/{sid}/reply", json={}).status_code == 400


def test_a_request_without_the_box_ticked_carries_no_chat(h):
    ac = h.login("member")
    admin = h.admin()
    ac.post("/api/helper/support", json={"text": "Question about billing", "include_chat": False,
                                         "messages": [{"role": "user", "content": "private words"}]})
    req = admin.get("/api/helper/support/inbox").json()["data"]["requests"][0]
    assert req["chat"] == [] and req["chat_included"] is False


def test_export_and_account_delete_cover_chats_and_requests(h):
    from balm.lanes.helper.routes import _on_user_delete
    ac = h.login("member")
    script(h, {"reply": "Hello."})
    chat(ac, "Hi there")
    ac.post("/api/helper/support", json={"text": "Help with my account"})
    from balm.core.web import RequestContext
    from balm.lanes.helper.routes import account_export
    from types import SimpleNamespace
    rc = RequestContext(None, settings=h.settings, app=h.app,
                        user=SimpleNamespace(id=ac.user["id"], email="", display_name="", role="member"))
    text = account_export(rc)["chats.txt"].decode()
    assert "Hi there" in text and "Help with my account" in text
    _on_user_delete(ac.user["id"])
    con = db.get_db()
    assert con.execute("SELECT COUNT(*) FROM helper_threads WHERE user_id=?", (ac.user["id"],)).fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM helper_support WHERE user_id=?", (ac.user["id"],)).fetchone()[0] == 0
