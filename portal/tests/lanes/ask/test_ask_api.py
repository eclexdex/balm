"""Ask through the harness (CONTRACT §11): auth, CSRF, ownership isolation
(404 never 403), consent gating, the answer over the other cards' real
export hooks, audit rows, no timeline entry, history, follow-ups, deletion,
the home tile, the export hook and account deletion, and the visible
degraded path when the model fails. Synthetic data only."""
from __future__ import annotations

import io
import json
import re
import threading
import zipfile
from types import SimpleNamespace

from balm.core import consent as consent_mod
from balm.core import crypto, db
from balm.core import timeline as tl
from balm.core.audit import for_subject
from balm.lanes.ask import answer, routes, store

from ask_synth import TZ, ask, data, error, script, seed

META_OK = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
NUMB = ("The visit of 2026-02-03 lists the reason as numbness and tingling in the left hand for two weeks.", ["S1"])


def audit(ac, action=None):
    rows = for_subject(ac.user["id"], limit=400)
    return [r for r in rows if action is None or r["action"] == action]


def rows_of(ac):
    return db.get_db().execute("SELECT COUNT(*) FROM ask_turns WHERE user_id=?", (ac.user["id"],)).fetchone()[0]


# ------------------------------------------------------------ access rules
def test_every_route_needs_a_session_and_writes_need_csrf(harness, member):
    c = harness.client
    for path in ("/api/ask/overview", "/api/ask/threads", "/api/ask/threads/0123456789abcdef"):
        assert c.get(path).status_code == 401
    assert c.post("/api/ask/questions", json={"question": "When did it start?"}).status_code in (401, 403)
    assert c.post("/api/ask/screen", json={"question": "When did it start?"}).status_code in (401, 403)
    assert c.post("/api/ask/context", json={"term": "asthma"}).status_code in (401, 403)
    assert member.raw_post("/api/ask/context", json={"term": "asthma"},
                           headers={"Cookie": f"__Host-balm_s={member.sid}",
                                    "Origin": harness.settings.public_origin}).status_code == 403
    assert c.delete("/api/ask/history").status_code in (401, 403)
    no_csrf = member.raw_post("/api/ask/questions", json={"question": "When did it start?"},
                              headers={"Cookie": f"__Host-balm_s={member.sid}", "Origin": harness.settings.public_origin})
    assert no_csrf.status_code == 403 and no_csrf.json()["error"]["code"] == "csrf"
    assert harness.fake_ai.calls == []


def test_another_members_conversation_is_a_404_never_a_403(harness, member, other):
    seed(member)
    script(harness, [NUMB])
    mine = ask(member, "When did my numbness start?")
    thread, turn = mine["thread_id"], mine["turn"]["id"]
    admin = harness.login("admin")
    for ac in (other, admin):
        assert error(ac.get(f"/api/ask/threads/{thread}"), 404)["code"] == "not_found"
        assert error(ac.delete(f"/api/ask/threads/{thread}"), 404)["code"] == "not_found"
        assert error(ac.delete(f"/api/ask/turns/{turn}"), 404)["code"] == "not_found"
        assert data(ac.get("/api/ask/threads"))["threads"] == []
        # a follow-up into someone else's conversation is refused before any record is read
        calls = len(harness.fake_ai.calls)
        assert ask(ac, "And the dose?", thread_id=thread, status=404)["code"] == "not_found"
        assert len(harness.fake_ai.calls) == calls
    for bad in ("nope", "../x", "0123456789abcdeg", "0" * 17):
        assert member.get(f"/api/ask/threads/{bad}").status_code == 404
    # naming the owner in the request changes nothing: identity is the session's
    assert other.get(f"/api/ask/threads/{thread}?user_id={member.user['id']}").status_code == 404
    assert data(other.get(f"/api/ask/threads?user_id={member.user['id']}"))["threads"] == []
    assert len(data(member.get(f"/api/ask/threads/{thread}"))["turns"]) == 1, "untouched"
    assert rows_of(other) == 0 and rows_of(admin) == 0


# ---------------------------------------------------------------- consents
def test_asking_needs_store_ai_processing_and_the_cross_card_consent(harness, monkeypatch):
    reads = []
    real_build = routes.corpus.build
    monkeypatch.setattr(routes.corpus, "build", lambda *a, **k: reads.append(1) or real_build(*a, **k))
    for missing in routes.REQUIRED_CONSENTS:
        ac = harness.login("member", consents=tuple(s for s in routes.REQUIRED_CONSENTS if s != missing))
        if missing == "store":
            consent_mod.set_consent(ac.user["id"], "store", False, actor_id=ac.user["id"])
        seed_ok = missing != "store"
        if seed_ok:
            seed(ac)
        refused = ask(ac, "When did my numbness start?", status=409)
        assert refused == {"code": "consent_required", "message": missing}
        assert reads == [], "refused before a single record is read"
        ov = data(ac.get("/api/ask/overview"))
        reads.clear()
        assert ov["ready"] is False and ov["needs"] == [missing] and ov["consents"][missing] is False
        assert rows_of(ac) == 0 and audit(ac, "ask.question") == []
    assert harness.fake_ai.calls == [], "no model call without every consent"


def test_without_the_cross_card_consent_nothing_is_read_and_the_page_says_so(harness):
    ac = harness.login("member", consents=("store", "ai_processing"))
    seed(ac)
    ov = data(ac.get("/api/ask/overview"))
    assert [s["state"] for s in ov["sources"]] == ["consent_off"] * 7 and ov["records"] == 0
    allowed = harness.login("member")
    seed(allowed)
    ov = data(allowed.get("/api/ask/overview"))
    assert ov["ready"] is True and ov["needs"] == []
    states = {s["card"]: (s["state"], s["records"]) for s in ov["sources"]}
    assert states == {"visit": ("searched", 3), "records": ("searched", 3), "labs": ("searched", 2),
                      "meds": ("searched", 3), "imaging": ("empty", 0), "case": ("searched", 2),
                      "swarm": ("empty", 0)}
    assert ov["records"] == 13 and ov["examples"] and ov["limits"] == {"question_max": 600, "thread_turns": 12}
    assert audit(allowed, "ask.question") == [], "looking at the page is not a question"


def test_the_emergency_rules_need_no_consent_and_read_nothing(harness):
    bare = harness.login("member", consents=("store",))
    seen = data(bare.post("/api/ask/screen", json={"question": "I can't breathe"}))
    assert seen["emergency"]["level"] == "now" and "911" in seen["emergency"]["headline"]
    assert data(bare.post("/api/ask/screen", json={"question": "Should I stop metformin?"}))["refusal"]["class"] == "advice"
    assert data(bare.post("/api/ask/screen", json={"question": "When did it start?"})) == {
        "emergency": None, "refusal": None}
    # an emergency that is happening now is answered without the AI or cross-card consents
    out = ask(bare, "I have chest pain and trouble breathing right now")
    turn = out["turn"]
    assert turn["outcome"] == "emergency" and turn["emergency"]["level"] == "now" and out["saved"] is True
    assert turn["searched"] == [] and turn["ai"]["used"] is False and harness.fake_ai.calls == []
    # and without the store consent it is still answered, just not kept
    consent_mod.set_consent(bare.user["id"], "store", False, actor_id=bare.user["id"])
    out = ask(bare, "I want to kill myself")
    assert out["saved"] is False and out["turn"]["id"] is None and out["thread_id"] is None
    assert "988" in " ".join(out["turn"]["emergency"]["lines"]) and rows_of(bare) == 1
    assert error(bare.post("/api/ask/screen", json={"question": ""}), 400)["code"] == "bad_request"


def test_an_emergency_is_never_refused_for_a_thread_or_a_question_in_flight(harness, member, other, monkeypatch):
    theirs = ask(other, "When was my last colonoscopy?")["thread_id"]
    for thread in (theirs, "0123456789abcdef", "not-an-id"):
        out = ask(member, "I can't breathe", thread_id=thread)
        assert out["turn"]["outcome"] == "emergency" and out["saved"] is True
        assert out["thread_id"] not in (theirs, thread), "kept in a conversation of the person's own"
    monkeypatch.setattr(store, "THREAD_TURNS", 1)
    full = ask(member, "When was my last colonoscopy?")["thread_id"]
    assert ask(member, "And my last endoscopy?", thread_id=full, status=400)["code"] == "thread_full"
    out = ask(member, "my husband is unconscious", thread_id=full)
    assert out["turn"]["emergency"]["level"] == "now" and out["thread_id"] != full
    # while another question of this person is still being answered
    with routes._BUSY_LOCK:
        routes._BUSY.add(member.user["id"])
    try:
        assert ask(member, "When was my last colonoscopy?", status=429)["code"] == "rate_limited"
        assert ask(member, "I think I'm having a heart attack")["turn"]["outcome"] == "emergency"
    finally:
        with routes._BUSY_LOCK:
            routes._BUSY.discard(member.user["id"])
    assert harness.fake_ai.calls == [] and len(data(other.get(f"/api/ask/threads/{theirs}"))["turns"]) == 1


def test_a_consent_withdrawn_while_the_records_are_read_stops_the_model_call(harness, member, monkeypatch):
    seed(member)
    real = routes.corpus.build

    def build_then_withdraw(source, cards=None):
        found = real(source, cards)
        consent_mod.set_consent(member.user["id"], "ai_processing", False, actor_id=member.user["id"])
        return found
    monkeypatch.setattr(routes.corpus, "build", build_then_withdraw)
    assert ask(member, "When did my numbness start?", status=409) == {
        "code": "consent_required", "message": "ai_processing"}
    assert harness.fake_ai.calls == [] and rows_of(member) == 0


# ------------------------------------------------------------- the answer
def test_a_question_is_answered_from_the_other_cards_real_exports(harness, member):
    ids = seed(member)
    script(harness, [NUMB, ("You have carpal tunnel syndrome.", ["S1"])], missing=["when the numbness started"])
    out = ask(member, "When did my numbness start?")
    turn = out["turn"]
    assert turn["outcome"] == "answered" and out["saved"] is True and out["thread_id"] == turn["thread_id"]
    assert [s["text"] for s in turn["sentences"]] == [NUMB[0]]
    assert turn["dropped"] == {"count": 1, "reasons": {"about_you": 1}}
    assert turn["missing"] == ["when the numbness started"]
    (source,) = turn["sources"]
    assert source["ref"] == f"visit:visit:{ids['visit1']}" and source["date"] == "2026-02-03"
    assert source["href"] == f"/app/visit#open=visit:{ids['visit1']}" and source["card_title"] == "Visits"
    assert "in_view" not in turn, "retrieval state is not sent to the page"
    assert turn["note"] == answer.AI_NOTE
    searched = {s["card"]: s["state"] for s in turn["searched"]}
    assert searched["visit"] == "searched" and searched["imaging"] == "empty" and searched["swarm"] == "empty"
    (call,) = harness.fake_ai.calls
    assert call["purpose"] == "ask.answer" and call["role"] == "chat" and call["user_id"] == member.user["id"]
    sent = call["messages"][1]["content"]
    assert "numbness and tingling in the left hand" in sent and ids["visit1"] not in sent
    assert "Lisinopril" not in sent, "a record the question is not about stays out of the prompt"


def test_a_stored_documents_text_reaches_ask_once_records_has_read_it(harness, member, monkeypatch):
    """Through the Records card's own routes: store a PDF with a text layer,
    have Records read it, and the report's words are what Ask retrieves."""
    import time

    import pytest
    from deploy.ai_selfcheck import synthetic_pdf

    lines = ["SYNTHETIC IMAGING REPORT", "MRI LEFT ANKLE WITH AND WITHOUT CONTRAST", "Date of exam: 10/02/2026",
             "Findings: a 9 mm lobulated fluid-signal lesion at the volar ankle,",
             "most consistent with a ganglion cyst. No fracture.", "Impression: volar ganglion cyst, 9 mm."]
    # Upload also schedules an asynchronous text extraction. Hold that queue
    # only for the unread assertion, then exercise the normal explicit reader.
    # The companion case below exercises auto-read without this fixture.
    from balm.lanes.records import textread
    with monkeypatch.context() as pause:
        pause.setattr(textread, "ensure", lambda user_id, **kw: None)
        up = data(member.upload("/api/records/documents",
                                files=[("file", ("mri-report.pdf", synthetic_pdf(lines), "application/pdf"))]))
        doc_id = up[0]["document"]["id"]
        turn = ask(member, "What did my last MRI say?")["turn"]
        assert turn["outcome"] == "not_in_records" and harness.fake_ai.calls == [], "stored, not yet read: nothing to cite"
    started = member.post(f"/api/records/documents/{doc_id}/read", json={})
    if started.status_code == 404:
        pytest.skip("this Records card has no document reading")
    data(started)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        got = data(member.get(f"/api/records/documents/{doc_id}"))
        if ((got.get("document") or got).get("read") or {}).get("status") in ("read", "failed", "not_read"):
            break
        time.sleep(0.1)
    assert ((got.get("document") or got).get("read") or {}).get("status") == "read"
    before = len(harness.fake_ai.calls)
    script(harness, [("The report dated 2026-10-02 states no fracture.", ["S1"]),
                     ("The impression is volar ganglion cyst, 9 mm.", ["S1"]),
                     ("The report shows a fracture.", ["S1"])])
    turn = ask(member, "What did my last MRI say?")["turn"]
    sent = harness.fake_ai.calls[-1]["messages"][1]["content"]
    assert len(harness.fake_ai.calls) > before and "Impression: volar ganglion cyst, 9 mm." in sent
    assert "<<<S1 | Document | 2026-10-02 |" in sent, "dated by the report itself, not by the upload"
    assert [s["text"] for s in turn["sentences"]] == ["The report dated 2026-10-02 states no fracture.",
                                                      "The impression is volar ganglion cyst, 9 mm."]
    assert turn["dropped"]["reasons"] == {"negation": 1}, "the record says 'No fracture'"
    (source,) = turn["sources"]
    assert source["ref"] == f"records:document:{doc_id}" and source["href"] == f"/app/records#open=document:{doc_id}"


def test_the_question_is_audited_without_its_text_and_leaves_no_timeline_entry(harness, member):
    seed(member)
    before_timeline = len(tl.list(member.user["id"], limit=500))
    script(harness, [NUMB, ("Unsupported 42.", [])])
    turn = ask(member, "When did my numbness start?")["turn"]
    (row,) = audit(member, "ask.question")
    assert row["target_type"] == "ask_turn" and row["target_id"] == turn["id"]
    meta = row["meta"]
    assert meta == {"outcome": "answered", "class": "none", "emergency": "none", "cards": 5, "records": 13,
                    "excerpts": turn["retrieved"], "kept": 1, "dropped": 1, "ai_calls": 1, "follow_up": False}
    for value in meta.values():
        assert isinstance(value, (bool, int)) or META_OK.match(value), value
    assert "numbness" not in json.dumps(row)
    assert len(tl.list(member.user["id"], limit=500)) == before_timeline, "an answer is not a record"
    # the hooks' own audit calls (labs audits its export) are not written as phantom exports
    assert audit(member, "labs.export_account") == []
    # declined and emergency questions are audited with what they were
    script(harness, [])
    ask(member, "Should I stop taking metformin?")
    ask(member, "I have chest pain right now")
    kinds = [(r["meta"]["outcome"], r["meta"]["class"], r["meta"]["emergency"]) for r in audit(member, "ask.question")]
    assert sorted(kinds) == sorted([("answered", "none", "none"), ("cannot_answer", "advice", "none"),
                                    ("emergency", "none", "now")])


def test_not_in_the_records_says_so_with_what_was_searched_and_calls_no_model(harness, member):
    seed(member)
    turn = ask(member, "When was my last colonoscopy?")["turn"]
    assert turn["outcome"] == "not_in_records" and turn["text"] == "Your records here do not say."
    assert turn["sentences"] == [] and harness.fake_ai.calls == []
    assert sum(s["records"] for s in turn["searched"] if s["state"] == "searched") == 13
    assert [p["label"] for p in turn["pointers"]] == ["Swarm review", "Literature team", "Your care team"]
    empty = harness.login("member")
    turn = ask(empty, "When did my numbness start?")["turn"]
    assert turn["outcome"] == "not_in_records" and {s["state"] for s in turn["searched"]} == {"empty"}


def test_a_declined_question_is_told_so_and_shown_what_the_records_say(harness, member):
    seed(member)
    script(harness, [("Metformin is listed as 500 mg, started 2026-06-20, status: current.", ["S1"]),
                     ("You should keep taking it.", ["S1"])])
    turn = ask(member, "Should I stop taking metformin?")["turn"]
    assert turn["outcome"] == "cannot_answer" and turn["refusal"]["class"] == "advice"
    assert turn["refusal"]["text"] == "BALM cannot tell you what to take, stop or do. That is for you and your care team to decide."
    assert [s["text"] for s in turn["sentences"]] == ["Metformin is listed as 500 mg, started 2026-06-20, status: current."]
    assert turn["dropped"]["reasons"] == {"advice": 1}
    assert [p["card"] for p in turn["pointers"]] == ["careteam", "lit-team"]
    assert "Do NOT answer the question" in harness.fake_ai.calls[-1]["messages"][1]["content"]


def test_a_failed_model_call_is_a_visible_error_and_nothing_is_kept(harness, member):
    seed(member)
    harness.fake_ai.fail_next = True
    assert ask(member, "When did my numbness start?", status=503)["code"] == "ai_unavailable"
    harness.fake_ai.add_script("slow", fail="timeout")
    assert ask(member, "When did my numbness start?", status=503)["code"] == "ai_timeout"
    harness.fake_ai.add_script("cut", fail="truncated")
    assert ask(member, "When did my numbness start?", status=503)["code"] == "ai_truncated"
    harness.fake_ai.add_script("not json").add_script("still not json")
    unreadable = ask(member, "When did my numbness start?", status=503)
    assert unreadable == {"code": "ai_unusable", "message": "The AI's answer could not be read. Please try again."}
    assert rows_of(member) == 0 and audit(member, "ask.question") == []
    assert data(member.get("/api/ask/threads"))["threads"] == []
    script(harness, [NUMB])
    assert ask(member, "When did my numbness start?")["turn"]["outcome"] == "answered", "the next try works"


def test_bad_questions_are_refused_before_anything_is_read(harness, member):
    for body in ({}, {"question": ""}, {"question": "a"}, {"question": 7}, {"question": "x" * 601},
                 {"question": "When did it start?", "thread_id": 5}):
        assert error(member.post("/api/ask/questions", json=body, headers=TZ), 400)["code"] == "bad_request"
    assert harness.fake_ai.calls == [] and rows_of(member) == 0


def test_one_question_at_a_time_per_person(harness, member, other):
    seed(member)
    entered, release = threading.Event(), threading.Event()
    real = harness.fake_ai.chat

    def slow_chat(messages, **kw):
        entered.set()
        assert release.wait(10)
        return real(messages, **kw)
    harness.fake_ai.chat = slow_chat
    script(harness, [NUMB])
    script(harness, [NUMB])
    first = {}
    t = threading.Thread(target=lambda: first.update(ask(member, "When did my numbness start?")))
    t.start()
    try:
        assert entered.wait(10)
        busy = ask(member, "What did my last visit say?", status=429)
        assert busy["code"] == "rate_limited" and "One question at a time" in busy["message"]
    finally:
        release.set()
        t.join(10)
    harness.fake_ai.chat = real
    assert first["turn"]["outcome"] == "answered" and rows_of(member) == 1
    assert ask(member, "When was my last colonoscopy?")["turn"]["outcome"] == "not_in_records", "free again"


# ------------------------------------------------------------ conversation
def test_a_follow_up_keeps_the_earlier_turns_records_in_view(harness, member):
    ids = seed(member)
    question = "Which of my medicines were started this year?"
    # retrieval is deterministic: a first pass shows which key the metformin excerpt gets
    script(harness, [])
    probe = ask(member, question)
    key = re.search(r"<<<(S\d+) \| Medicine \| 2026-06-20 \| Metformin>>>",
                    harness.fake_ai.calls[-1]["messages"][1]["content"]).group(1)
    data(member.delete(f"/api/ask/threads/{probe['thread_id']}"))
    script(harness, [("Metformin was started on 2026-06-20.", [key])])
    first = ask(member, question)
    thread = first["thread_id"]
    assert first["turn"]["follow_up"] is False and first["turn"]["outcome"] == "answered"
    script(harness, [])
    second = ask(member, "And what is the eye center visit about?", thread_id=thread)
    assert second["thread_id"] == thread and second["turn"]["follow_up"] is True
    sent = harness.fake_ai.calls[-1]["messages"][1]["content"]
    assert "Earlier question: Which of my medicines were started this year?" in sent
    assert "Earlier answer: Metformin was started on 2026-06-20." in sent
    assert "Medicine | 2026-06-20 | Metformin" in sent, "the medicines stay in view"
    assert "Sample Harbor Eye Center" in sent and ids["med1"] not in sent
    got = data(member.get(f"/api/ask/threads/{thread}"))
    assert [t["question"] for t in got["turns"]] == ["Which of my medicines were started this year?",
                                                     "And what is the eye center visit about?"]
    assert got["full"] is False and all("in_view" not in t for t in got["turns"])
    (listed,) = data(member.get("/api/ask/threads"))["threads"]
    assert listed["thread_id"] == thread and listed["turns"] == 2
    assert listed["question"] == "Which of my medicines were started this year?"
    assert listed["last_outcome"] == second["turn"]["outcome"]
    assert audit(member, "ask.question")[0]["meta"]["follow_up"] is True


def test_a_conversation_is_short(harness, member, monkeypatch):
    monkeypatch.setattr(store, "THREAD_TURNS", 3)
    thread = ask(member, "When was my last colonoscopy?")["thread_id"]
    for _ in range(2):
        ask(member, "When was my last colonoscopy?", thread_id=thread)
    assert data(member.get(f"/api/ask/threads/{thread}"))["full"] is True
    reads = []
    real_build = routes.corpus.build
    monkeypatch.setattr(routes.corpus, "build", lambda *a, **k: reads.append(1) or real_build(*a, **k))
    full = ask(member, "When was my last colonoscopy?", thread_id=thread, status=400)
    assert full == {"code": "thread_full", "message": "This conversation is full. Start a new one."}
    assert rows_of(member) == 3 and reads == [], "refused before any record is read or model called"


def test_history_is_sealed_per_person(harness, member):
    seed(member)
    script(harness, [NUMB])
    ask(member, "When did my numbness start?")
    row = db.get_db().execute("SELECT * FROM ask_turns WHERE user_id=?", (member.user["id"],)).fetchone()
    blob = bytes(row["body_enc"])
    for secret in (b"numbness", b"Example Valley", b"visit"):
        assert secret not in blob
    assert row["outcome"] == "answered" and set(row.keys()) == {"id", "user_id", "thread_id", "outcome", "created", "body_enc"}
    key = crypto.keyring.for_user(member.user["id"])
    assert key.open_json(blob, f"ask_turn:{row['id']}:{member.user['id']}")["question"] == "When did my numbness start?"
    try:
        key.open_json(blob, f"ask_turn:{row['id']}:someone-else")
        raise AssertionError("the row id and the owner are bound into the seal")
    except crypto.CryptoError:
        pass


def test_questions_can_be_deleted_one_by_one_by_conversation_or_all(harness, member):
    seed(member)
    t1 = ask(member, "When was my last colonoscopy?")
    t2 = ask(member, "And my last endoscopy?", thread_id=t1["thread_id"])
    t3 = ask(member, "What is my shoe size?")
    assert rows_of(member) == 3
    gone = data(member.delete(f"/api/ask/turns/{t2['turn']['id']}"))
    assert gone == {"deleted": t2["turn"]["id"], "thread_id": t1["thread_id"]}
    assert [t["id"] for t in data(member.get(f"/api/ask/threads/{t1['thread_id']}"))["turns"]] == [t1["turn"]["id"]]
    assert error(member.delete(f"/api/ask/turns/{t2['turn']['id']}"), 404)["code"] == "not_found"
    assert data(member.delete(f"/api/ask/threads/{t3['thread_id']}")) == {"deleted": t3["thread_id"], "turns_deleted": 1}
    assert member.get(f"/api/ask/threads/{t3['thread_id']}").status_code == 404
    ask(member, "What is my shoe size?")
    assert data(member.delete("/api/ask/history")) == {"turns_deleted": 2}
    assert rows_of(member) == 0 and data(member.get("/api/ask/threads")) == {"threads": [], "count": 0}
    acts = [r["action"] for r in audit(member) if r["action"].startswith("ask.delete") or r["action"] == "ask.clear"]
    assert sorted(acts) == ["ask.clear", "ask.delete_thread", "ask.delete_turn"]
    for r in audit(member):
        for value in (r["meta"] or {}).values():
            assert isinstance(value, (bool, int, float)) or META_OK.match(value), (r["action"], value)


def test_the_store_itself_refuses_a_turn_in_someone_elses_conversation(harness, member, other):
    """Behind the route's own check: the store never appends to a thread that
    is not this person's, and never stores an outcome it does not know."""
    thread = ask(member, "When was my last colonoscopy?")["thread_id"]
    uid = other.user["id"]
    mine = store.Store(uid, db.get_db(), crypto.keyring.for_user(uid))
    body = {"outcome": "not_in_records", "question": "Synthetic question?"}
    for bad in (thread, "0123456789abcdef", "not-an-id"):
        try:
            mine.add(bad, body)
            raise AssertionError(f"added to {bad}")
        except store.NotFound:
            pass
    try:
        mine.add(None, {"outcome": "made_up", "question": "x"})
        raise AssertionError("an unknown outcome was stored")
    except ValueError:
        pass
    assert rows_of(other) == 0 and rows_of(member) == 1
    assert mine.add(None, body)["thread_id"] != thread


# ------------------------------------------------------- tile and exports
def test_the_home_tile_counts_questions_from_its_own_table(harness, member):
    def tile():
        cards = data(member.get("/api/home/cards"))["cards"]
        return next(c for c in cards if c["kind"] == "ask")

    quiet = tile()
    assert quiet["title"] == "Ask" and quiet["href"] == "/app/ask" and quiet["error"] is None
    assert [r["value"] for r in quiet["rows"]] == ["0", "—", "0", "0"] and "badge" not in quiet
    assert len(quiet["rows"]) <= 6 and quiet["source"] and quiet["as_of"] and quiet["stale"] is False
    seed(member)
    script(harness, [NUMB])
    ask(member, "When did my numbness start?")
    ask(member, "When was my last colonoscopy?")
    rows = {r["label"]: r["value"] for r in tile()["rows"]}
    assert rows["Questions asked"] == "2" and rows["Answered from your records"] == "1"
    assert rows["Not in your records"] == "1" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", rows["Last question"])
    assert data(member.get("/api/home/catalog"))["titles"]["ask"] == "Ask"


def test_the_export_hook_is_text_and_reaches_the_account_export(harness, member):
    seed(member)
    script(harness, [NUMB, ("You have a rare disease.", ["S1"])], missing=["when the numbness started"])
    ask(member, "When did my numbness start?")
    ask(member, "I have chest pain right now")
    script(harness, [])
    ask(member, "Should I stop taking metformin?")
    uid = member.user["id"]
    rc = SimpleNamespace(user=SimpleNamespace(id=uid), db=db.get_db(), ukey=crypto.keyring.for_user(uid), app=harness.app)
    out = routes.account_export(rc)
    assert routes.LANE.export is routes.account_export and set(out) == {"history.txt"}
    text = out["history.txt"].decode()
    assert not any(name.endswith(".json") for name in out), "never JSON: no card may read an answer back as a record"
    assert "You asked: When did my numbness start?" in text and NUMB[0] in text
    assert "[Visit, 2026-02-03: Visit at Example Valley Clinic with Dr. Sample Rivera]" in text
    assert "Your records here do not say: when the numbness started" in text
    assert "(1 sentence the AI wrote was left out: your records did not back it.)" in text and "rare disease" not in text
    assert "EMERGENCY NOTICE: If this is happening now, call 911 right away." in text
    assert "BALM cannot tell you what to take, stop or do." in text
    assert "not medical advice" in text and "Searched: Visits (3)" in text
    assert store.export_text([]).decode().endswith("No questions asked.")
    from balm.core.auth import build_export_zip
    names = zipfile.ZipFile(io.BytesIO(build_export_zip(harness.app, uid))).namelist()
    assert "ask/history.txt" in names and "ask/ERROR.txt" not in names
    # Ask's own answers never come back as records: the Swarm's reader finds nothing to read in this lane
    from balm.lanes.swarm.engine.sources import LaneContentSource
    assert LaneContentSource([routes.LANE], lambda _c: rc)._items("ask") == []


def test_account_deletion_removes_every_question_of_that_person_only(harness, member, other):
    for ac in (member, other):
        ask(ac, "When was my last colonoscopy?")
        ask(ac, "What is my shoe size?")
    con = db.get_db()
    owned = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'ask_%'")}
    assert owned == {"ask_turns", "ask_desk"}, "a new table needs a line in the delete hook"
    for ac in (member, other):
        con.execute('INSERT INTO ask_desk(user_id,body_enc) VALUES (?,?)', (ac.user['id'], b'synthetic'))
    routes.LANE.on_user_delete(member.user["id"])
    assert rows_of(member) == 0 and rows_of(other) == 2
    assert [row[0] for row in con.execute('SELECT user_id FROM ask_desk')] == [other.user['id']]


def test_deleting_the_account_through_the_real_route_erases_the_questions():
    import time

    from balm.core import auth, totp
    from balm.lanes.account import LANE as ACCOUNT
    from balm.testing import make_harness

    h = make_harness(lanes=[ACCOUNT, routes.LANE])
    try:
        owner, keep = h.login(), h.login()
        for ac in (owner, keep):
            ask(ac, "When was my last colonoscopy?")
        uid = owner.user["id"]
        factor = totp.generate_secret()  # disposable synthetic factor
        auth.set_totp_secret(uid, factor)
        gone = owner.post("/api/account/delete", json={
            "password": "correct-horse-battery-9", "code": totp.totp_at(factor, int(time.time()))})
        assert gone.status_code == 200 and gone.json()["data"]["deleted"] is True, gone.text
        assert rows_of(owner) == 0 and rows_of(keep) == 1 and not crypto.keyring.has_key(uid)
    finally:
        h.close()


# ------------------------------------------------------------------ alone
def test_alone_on_a_server_every_card_is_reported_as_not_there(solo):
    ac = solo.login("member")
    ov = data(ac.get("/api/ask/overview"))
    assert ov["ready"] is True and {s["state"] for s in ov["sources"]} == {"not_installed"} and ov["records"] == 0
    turn = ask(ac, "When did my numbness start?")["turn"]
    assert turn["outcome"] == "not_in_records" and solo.fake_ai.calls == []
    assert {s["state"] for s in turn["searched"]} == {"not_installed"}


def test_a_card_the_admin_switched_off_is_not_read(harness, member):
    seed(member)
    admin = harness.login("admin")
    offered = data(admin.get("/api/admin/cards"))["offered"]
    data(admin.put("/api/admin/cards", json={"offered": [k for k in offered if k != "meds"]}))
    states = {s["card"]: s["state"] for s in data(member.get("/api/ask/overview"))["sources"]}
    assert states["meds"] == "not_installed" and states["visit"] == "searched"
    turn = ask(member, "what radiology do I have")["turn"]
    assert {s["card"]: s["state"] for s in turn["searched"]}["meds"] == "not_installed"


def test_lane_registration():
    from balm import lanes
    lane = routes.LANE
    assert lane.id == "ask" and lane.card.kind == "ask" and lane.card.title == "Ask" and "ask" in lanes.ENABLED
    assert lanes.ENABLED.index("swarm") < lanes.ENABLED.index("ask") < lanes.ENABLED.index("library"), \
        "near the top of the Understanding shelf on a fresh home"
    assert lane.jobs == {} and lane.export and lane.on_user_delete
    paths = sorted((r.method, r.path) for r in lane.routes)
    assert paths == sorted([("GET", "overview"), ("POST", "screen"), ("POST", "questions"), ("GET", "threads"),
                            ("POST", "context"), ("POST", "cortex"), ("POST", "visit-clip"),
                            ("POST", "desk/{feature}"),
                            ("GET", "threads/{thread_id}"), ("DELETE", "threads/{thread_id}"),
                            ("DELETE", "turns/{turn_id}"), ("DELETE", "history")])
    assert all(r.role == "member" and r.auth for r in lane.routes)
    db.validate_migrations("ask", store.MIGRATIONS)

def test_ask_after_automatic_text_read_without_explicit_reader(harness, member):
    """Opposite schedule: the background job completes before the first question."""
    import time
    from deploy.ai_selfcheck import synthetic_pdf
    lines = ["SYNTHETIC IMAGING REPORT", "MRI LEFT ANKLE", "Impression: No fracture."]
    up = data(member.upload("/api/records/documents",
                           files=[("file", ("mri-report.pdf", synthetic_pdf(lines), "application/pdf"))]))
    did = up[0]["document"]["id"]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        doc = data(member.get(f"/api/records/documents/{did}"))["document"]
        if doc["read_state"] == "text_read":
            break
        time.sleep(0.05)
    assert doc["read_state"] == "text_read"
    assert not harness.fake_ai.calls
    script(harness, [("The report states no fracture.", ["S1"])])
    turn = ask(member, "What did my last MRI say?")["turn"]
    assert turn["sentences"][0]["text"] == "The report states no fracture."
    assert turn["sources"][0]["ref"] == f"records:document:{did}"
    assert harness.fake_ai.calls[-1]["purpose"] == "ask.answer"
