"""ERRATA E41 interview fixes, through the real routes (synthetic data only).

1. An emergency in an answer (or the topic) shows Ask's notice first and
   pauses the interview: nothing is asked, by the model or the standard set,
   until the person carries on.
2. An answer names the question it answers; one for a question already
   answered is refused (409), never filed under a question nobody saw.
3. 'family history' gets the family questions, not the new-patient ones.
4. One failed model call never ends the interview.
5. An interview left with no question waiting can carry on (POST .../next).
6. A finished interview "waits for a clinician" only while it is shared.
7. A model reply with a JSON object inside other words is read for its
   question; braces that cannot be read are never shown as the question.
8. Two requests asking at once leave one question waiting, and a finish
   during the question call is the interview's state, not an error.

After the review of the branch:
9. An emergency answer or topic gets its notice even when the request is
   refused (a stale tab, an interview finished elsewhere, keeping records
   switched off): nothing is stored, the reply is 200 with the notice and
   `refused`.
10. Only a reply that is one JSON object and nothing else may end an
    interview; from an object inside other words at most a question is taken.
11. An emergency sign named for an earlier time gets Ask's quiet line with
    the next question, and nothing is paused.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from balm.core import consent as consent_mod
from balm.core import db as db_mod
from balm.core.crypto import keyring
from balm.lanes.ask import emergency as ask_emergency
from balm.lanes.interview import LANE
from balm.lanes.interview import engine as E
from balm.lanes.interview import routes as R
from balm.testing import make_harness

EMERGENCY = "I have crushing chest pain right now and my left arm is numb."
SELF_HARM = "I keep thinking about killing myself"


def q(text, complete=False):
    return json.dumps({"question": text, "complete": complete})


def d(r, status=200):
    assert r.status_code == status, (r.status_code, r.text[:400])
    return r.json()["data"]


def chats(h, uid=None):
    return [c for c in h.fake_ai.calls if c["method"] == "chat"
            and (uid is None or c.get("user_id") == uid)]


@pytest.fixture()
def h():
    hh = make_harness(lanes=[LANE])
    yield hh
    hh.close()


@pytest.fixture()
def m(h):
    return h.login("member")


def no_ai(h, ac):
    consent_mod.set_consent(ac.user["id"], "ai_processing", False, actor_id=ac.user["id"])


def start(h, ac, topic="symptom timeline", first="What is the main symptom?", **body):
    h.fake_ai.add_script(q(first))
    return d(ac.post("/api/interview/sessions", json={"topic": topic, **body}))


def store_of(ac):
    uid = ac.user["id"]
    return E.Store(uid, db_mod.get_db(), keyring.for_user(uid))


# ----------------------------------------------------- 1. emergencies
def test_an_emergency_answer_gets_the_notice_first_and_the_model_is_not_asked(h, m):
    out = start(h, m)
    sid, q1 = out["session"]["id"], out["question"]
    assert out["emergency"] is None
    before = len(chats(h))
    # if the model were asked it would carry on with a routine question
    h.fake_ai.add_script(q("How long does each episode last?"))
    got = d(m.post(f"/api/interview/sessions/{sid}/turn", json={"answer": EMERGENCY, "turn_id": q1["id"]}))
    want = ask_emergency.check(EMERGENCY)
    assert want["level"] == "now"
    assert got["emergency"] == {k: want[k] for k in ("level", "categories", "headline", "lines")}
    assert "911" in got["emergency"]["headline"]
    assert got["recorded"]["answer"] == EMERGENCY          # the answer is kept
    assert got["question"] is None and got["done"] is False  # nothing routine asked under the notice
    assert len(chats(h)) == before                          # and the model was not asked
    assert got["session"]["status"] == "in_progress"
    # a reload still shows the notice, with no question waiting
    page = d(m.get(f"/api/interview/sessions/{sid}"))
    assert page["pending"] is None and page["emergency"]["level"] == "now"
    # the person chooses to carry on: then the next question is asked
    nxt = d(m.post(f"/api/interview/sessions/{sid}/next", json={}))
    assert nxt["question"]["question"] == "How long does each episode last?"
    assert nxt["emergency"]["level"] == "now"               # still the latest thing they wrote
    calm = d(m.post(f"/api/interview/sessions/{sid}/turn",
                    json={"answer": "About ten minutes", "turn_id": nxt["question"]["id"]}))
    assert calm["emergency"] is None


def test_the_model_cannot_end_the_interview_on_an_emergency_answer(h, m):
    out = start(h, m)
    h.fake_ai.add_script(q(None, complete=True))
    got = d(m.post(f"/api/interview/sessions/{out['session']['id']}/turn", json={"answer": EMERGENCY}))
    assert got["done"] is False and got["finish_reason"] is None
    assert got["emergency"]["headline"] and got["session"]["status"] == "in_progress"


def test_the_standard_set_pauses_on_an_emergency_too(h, m):
    no_ai(h, m)
    first = d(m.post("/api/interview/sessions", json={"topic": "symptom timeline"}))
    assert first["source"] == "static" and first["emergency"] is None
    got = d(m.post(f"/api/interview/sessions/{first['session']['id']}/turn", json={"answer": EMERGENCY}))
    assert got["emergency"]["level"] == "now" and got["question"] is None
    assert "When did you first notice it?" not in json.dumps(got)
    assert chats(h, m.user["id"]) == []
    nxt = d(m.post(f"/api/interview/sessions/{first['session']['id']}/next", json={}))
    assert nxt["question"]["question"] == "When did you first notice it?"
    assert nxt["source"] == "static" and nxt["degraded_reason"] == "consent"


def test_thoughts_of_self_harm_bring_the_crisis_line(h, m):
    out = start(h, m)
    got = d(m.post(f"/api/interview/sessions/{out['session']['id']}/turn", json={"answer": SELF_HARM}))
    assert "self_harm" in got["emergency"]["categories"]
    assert any("988" in line for line in got["emergency"]["lines"])


def test_an_emergency_topic_shows_the_notice_and_asks_nothing_yet(h, m):
    before = len(chats(h))
    out = d(m.post("/api/interview/sessions", json={"topic": "Chest pain"}))
    assert out["emergency"]["level"] == "now" and out["question"] is None and out["done"] is False
    assert out["session"]["status"] == "open" and out["session"]["asked"] == 0
    assert len(chats(h)) == before
    h.fake_ai.add_script(q("When did the pain start?"))
    nxt = d(m.post(f"/api/interview/sessions/{out['session']['id']}/next", json={}))
    assert nxt["question"]["idx"] == 0 and nxt["question"]["question"] == "When did the pain start?"


def test_an_emergency_in_the_last_allowed_answer_still_gets_the_notice(h, m):
    out = start(h, m, max_turns=3)
    sid = out["session"]["id"]
    for i in range(2):
        h.fake_ai.add_script(q(f"Q{i + 2}?"))
        d(m.post(f"/api/interview/sessions/{sid}/turn", json={"answer": f"synthetic {i}"}))
    got = d(m.post(f"/api/interview/sessions/{sid}/turn", json={"answer": EMERGENCY}))
    assert got["done"] is True and got["finish_reason"] == "max_turns"
    assert got["emergency"]["level"] == "now"


def test_an_answer_about_the_past_carries_on_with_the_quiet_line(h, m):
    out = start(h, m)
    assert ask_emergency.check("I had chest pain last year")["level"] == "past"
    h.fake_ai.add_script(q("Has it come back since?"))
    got = d(m.post(f"/api/interview/sessions/{out['session']['id']}/turn",
                   json={"answer": "I had chest pain last year"}))
    # no pause: the next question is asked; Ask's quiet line comes with it (section 11)
    assert got["question"]["question"] == "Has it come back since?"
    assert got["emergency"]["level"] == "past" and got["emergency"]["headline"] == ""


def test_a_shared_read_carries_no_notice_for_the_reader(h, m):
    clin = h.login("clinician")
    out = start(h, m)
    sid = out["session"]["id"]
    d(m.post(f"/api/interview/sessions/{sid}/turn", json={"answer": EMERGENCY}))
    code = d(clin.post("/api/interview/sharing/code"))["code"]
    d(m.post(f"/api/interview/sessions/{sid}/allows", json={"code": code}))
    seen = d(clin.get(f"/api/interview/sessions/{sid}"))
    assert seen["shared"] and "emergency" not in seen


# ---------------------------------------- 2. the answer names its question
def test_a_retyped_answer_for_a_question_already_answered_is_refused(h, m):
    out = start(h, m, topic="new patient history", first="Do you have any allergies? If yes, to what?")
    sid, q1 = out["session"]["id"], out["question"]
    h.fake_ai.add_script(q("Which medicines do you take regularly?"))
    d(m.post(f"/api/interview/sessions/{sid}/turn",
             json={"answer": "Penicillin, I get hives", "turn_id": q1["id"]}))
    # the reply was lost; the page still shows Q1 and the person sends again
    h.fake_ai.add_script(q("Have you ever had surgery?"))
    r = m.post(f"/api/interview/sessions/{sid}/turn",
               json={"answer": "Penicillin - hives and swelling", "turn_id": q1["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "question_moved_on"
    turns = d(m.get(f"/api/interview/sessions/{sid}"))["turns"]
    assert [(t["question"], t["answer"]) for t in turns] == [
        ("Do you have any allergies? If yes, to what?", "Penicillin, I get hives"),
        ("Which medicines do you take regularly?", None),
    ]


def test_turn_id_must_name_the_waiting_question(h, m):
    out = start(h, m)
    sid = out["session"]["id"]
    r = m.post(f"/api/interview/sessions/{sid}/turn", json={"answer": "x", "turn_id": "0123456789abcdef"})
    assert r.status_code == 409
    r = m.post(f"/api/interview/sessions/{sid}/turn", json={"answer": "x", "turn_id": 7})
    assert r.status_code == 400
    # nothing was stored by either
    assert d(m.get(f"/api/interview/sessions/{sid}"))["session"]["answered"] == 0
    # a caller that does not name the question (the AI self-check) is answered as before
    h.fake_ai.add_script(q("Next?"))
    ok = d(m.post(f"/api/interview/sessions/{sid}/turn", json={"answer": "synthetic"}))
    assert ok["recorded"]["idx"] == 0


# --------------------------------------------- 3. the family questions
def test_family_history_gets_the_family_questions(h, m):
    no_ai(h, m)
    out = d(m.post("/api/interview/sessions", json={"topic": "family history"}))
    assert out["question"]["question"] == "Which conditions run in your family, if any?"
    assert E.static_set_for("family history")[0] == "Which conditions run in your family, if any?"
    assert E.static_set_for("new patient history")[0] == "What would you like to be called during this interview?"
    assert E.static_set_for("medical history")[0] == "What would you like to be called during this interview?"
    assert E.static_set_for("lifestyle habits")[0] == "How would you describe a typical day of eating for you?"
    assert E.static_set_for("symptom timeline")[0] == "What is the main symptom you want to track?"


# --------------------------------------- 4. one AI failure ends nothing
@pytest.mark.parametrize("topic", ["my knee", "lifestyle habits"])
def test_one_failed_model_call_does_not_end_the_interview(h, m, topic):
    n_static = len(E.static_set_for(topic))
    h.fake_ai.add_script(q("AI question 1?"))
    sid = d(m.post("/api/interview/sessions", json={"topic": topic, "max_turns": 20}))["session"]["id"]
    for i in range(2, n_static + 1):
        h.fake_ai.add_script(q(f"AI question {i}?"))
        d(m.post(f"/api/interview/sessions/{sid}/turn", json={"answer": f"synthetic answer {i - 1}"}))
    h.fake_ai.add_script("gate busy", fail="timeout")
    out = d(m.post(f"/api/interview/sessions/{sid}/turn", json={"answer": f"synthetic answer {n_static}"}))
    assert out["done"] is False
    assert out["source"] == "static" and out["degraded_reason"] == "gate"
    assert out["question"]["question"] == E.static_set_for(topic)[0]   # the first standard one not yet asked


def test_with_every_standard_question_asked_a_failed_call_waits_instead_of_ending(h, m):
    topic = "lifestyle habits"
    qs = E.static_set_for(topic)
    st = store_of(m)
    sess = st.create(topic, None, 20)
    for text in qs:                                          # every standard question already asked
        st.ask(sess["id"], text, "static", None)
        st.answer_pending(sess["id"], "synthetic")
    h.fake_ai.add_script("gate busy", fail="timeout")
    out = d(m.post(f"/api/interview/sessions/{sess['id']}/next", json={}))
    assert out["done"] is False and out["question"] is None
    assert out["degraded"] is True and out["degraded_reason"] == "gate"
    assert d(m.get(f"/api/interview/sessions/{sess['id']}"))["session"]["status"] == "in_progress"
    # the model is back: carrying on asks its question
    h.fake_ai.add_script(q("Anything else about your sleep?"))
    out = d(m.post(f"/api/interview/sessions/{sess['id']}/next", json={}))
    assert out["question"]["question"] == "Anything else about your sleep?"


def test_with_the_ai_switched_off_the_standard_set_still_ends_the_interview(h, m):
    no_ai(h, m)
    n = len(E.static_set_for("family history"))
    sid = d(m.post("/api/interview/sessions", json={"topic": "family history", "max_turns": 20}))["session"]["id"]
    for i in range(n):
        out = d(m.post(f"/api/interview/sessions/{sid}/turn", json={"answer": f"synthetic {i}"}))
    assert out["done"] is True and out["finish_reason"] == "static_exhausted"


def test_next_static_question_skips_what_was_asked():
    qs = E.static_set_for("symptom timeline")
    assert E.next_static_question("symptom timeline", []) == qs[0]
    assert E.next_static_question("symptom timeline", ["AI one?", qs[0], "AI two?"]) == qs[1]
    assert E.next_static_question("symptom timeline", list(qs)) is None


# ------------------------------- 5. an interview with no question waiting
def test_an_interrupted_question_call_can_carry_on(h, m):
    out = start(h, m)
    sid = out["session"]["id"]
    store_of(m).answer_pending(sid, "synthetic knee pain")   # the process stopped before the next question
    got = d(m.get(f"/api/interview/sessions/{sid}"))
    assert got["pending"] is None and got["session"]["status"] == "in_progress"
    h.fake_ai.add_script(q("When did it start?"))
    nxt = d(m.post(f"/api/interview/sessions/{sid}/next", json={}))
    assert nxt["question"]["question"] == "When did it start?" and nxt["done"] is False
    h.fake_ai.add_script(q("Does it swell?"))
    d(m.post(f"/api/interview/sessions/{sid}/turn",
             json={"answer": "last week", "turn_id": nxt["question"]["id"]}))


def test_an_interview_created_without_its_first_question_can_start(h, m):
    sess = store_of(m).create("lifestyle habits")
    h.fake_ai.add_script(q("What do you eat on a usual day?"))
    nxt = d(m.post(f"/api/interview/sessions/{sess['id']}/next", json={}))
    assert nxt["question"]["idx"] == 0


def test_next_with_a_question_waiting_returns_it_and_asks_nothing(h, m):
    out = start(h, m)
    before = len(chats(h))
    nxt = d(m.post(f"/api/interview/sessions/{out['session']['id']}/next", json={}))
    assert nxt["question"]["id"] == out["question"]["id"] and len(chats(h)) == before
    assert d(m.get(f"/api/interview/sessions/{out['session']['id']}"))["session"]["asked"] == 1


def test_next_refuses_what_it_must(h, m):
    other = h.login("member")
    out = start(h, m)
    sid = out["session"]["id"]
    assert other.post(f"/api/interview/sessions/{sid}/next", json={}).status_code == 404
    d(m.post(f"/api/interview/sessions/{sid}/finish"))
    assert m.post(f"/api/interview/sessions/{sid}/next", json={}).status_code == 400
    consent_mod.set_consent(m.user["id"], "store", False, actor_id=m.user["id"])
    r = m.post(f"/api/interview/sessions/{sid}/next", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"


def _slow_model(h):
    """Every model call waits for `release`; `entered` counts calls that started."""
    import threading
    entered, release = threading.Semaphore(0), threading.Event()
    real_chat = h.fake_ai.chat

    def slow_chat(*a, **kw):
        entered.release()
        release.wait(10)
        return real_chat(*a, **kw)
    h.fake_ai.chat = slow_chat
    return entered, release


def _in_thread(box, key, fn):
    import threading
    t = threading.Thread(target=lambda: box.setdefault(key, fn()))
    t.start()
    return t


def test_carrying_on_while_the_turn_still_asks_leaves_one_question(h, m):
    out = start(h, m)
    sid = out["session"]["id"]
    entered, release = _slow_model(h)
    h.fake_ai.add_script(q("Asked for the turn?"))
    h.fake_ai.add_script(q("Asked for carrying on?"))
    box = {}
    t1 = _in_thread(box, "turn", lambda: m.post(f"/api/interview/sessions/{sid}/turn", json={"answer": "synthetic"}))
    assert entered.acquire(timeout=10)       # the answer is saved; the turn's model call is running
    t2 = _in_thread(box, "next", lambda: m.post(f"/api/interview/sessions/{sid}/next", json={}))
    assert entered.acquire(timeout=10)       # carrying on found no question waiting and asked too
    release.set()
    t1.join(10)
    t2.join(10)
    assert box["turn"].status_code == 200 and box["next"].status_code == 200
    turns = d(m.get(f"/api/interview/sessions/{sid}"))["turns"]
    waiting = [t for t in turns if t["answer"] is None]
    assert len(turns) == 2 and len(waiting) == 1     # never a second, unanswerable question
    assert box["turn"].json()["data"]["question"]["id"] == waiting[0]["id"]
    assert box["next"].json()["data"]["question"]["id"] == waiting[0]["id"]


def test_finishing_while_the_next_question_is_asked_is_not_an_error(h, m):
    out = start(h, m)
    sid = out["session"]["id"]
    entered, release = _slow_model(h)
    h.fake_ai.add_script(q("When did it start?"))
    box = {}
    t = _in_thread(box, "turn", lambda: m.post(f"/api/interview/sessions/{sid}/turn",
                                               json={"answer": "synthetic knee pain"}))
    assert entered.acquire(timeout=10)
    fin = m.post(f"/api/interview/sessions/{sid}/finish")
    release.set()
    t.join(10)
    assert fin.status_code == 200
    r = box["turn"]
    assert r.status_code == 200, r.text[:300]
    got = r.json()["data"]
    assert got["done"] is True and got["finish_reason"] == "manual" and got["question"] is None
    assert got["recorded"]["answer"] == "synthetic knee pain"
    turns = d(m.get(f"/api/interview/sessions/{sid}"))["turns"]
    assert [t["answer"] for t in turns] == ["synthetic knee pain"]   # nothing asked after it ended


def test_the_store_keeps_one_question_waiting_at_a_time(h, m):
    st = store_of(m)
    sess = st.create("symptom timeline")
    st.ask(sess["id"], "First?", "static", None)
    with pytest.raises(E.StateError):
        st.ask(sess["id"], "Second at the same time?", "static", None)
    assert st.get(sess["id"])["asked"] == 1


# ---------------------------- 6. waiting for a clinician means shared
def _card(m):
    rc = SimpleNamespace(user=SimpleNamespace(id=m.user["id"]), db=db_mod.get_db(),
                         ukey=keyring.for_user(m.user["id"]))
    card = R.card_summary(rc)
    return card, {r["label"]: r["value"] for r in card["rows"]}


def test_a_finished_interview_waits_for_a_clinician_only_while_shared(h, m):
    clin = h.login("clinician")
    out = start(h, m)
    sid = out["session"]["id"]
    d(m.post(f"/api/interview/sessions/{sid}/finish"))
    summ = d(m.get("/api/interview/summary"))
    assert summ["awaiting_review"] == 0 and summ["finished_not_shared"] == 1
    card, rows = _card(m)
    assert rows["Awaiting clinician review"] == "0" and card.get("badge") is None
    code = d(clin.post("/api/interview/sharing/code"))["code"]
    allow = d(m.post(f"/api/interview/sessions/{sid}/allows", json={"code": code}))["allow"]
    summ = d(m.get("/api/interview/summary"))
    assert summ["awaiting_review"] == 1 and summ["finished_not_shared"] == 0
    card, rows = _card(m)
    assert rows["Awaiting clinician review"] == "1" and card["badge"]["text"] == "awaiting review"
    d(m.post(f"/api/interview/allows/{allow['id']}/revoke"))
    assert d(m.get("/api/interview/summary"))["awaiting_review"] == 0
    assert _card(m)[0].get("badge") is None


# ------------------------------------- 7. a reply with words around JSON
def test_a_json_object_inside_other_words_is_read_for_its_question():
    assert E.parse_reply('Sure! {"question": "When did it start?", "complete": false}') == \
        ("When did it start?", False)
    assert E.parse_reply('<think>a cough</think> {"question": "How long has it lasted?", "complete": false}') == \
        ("How long has it lasted?", False)
    # a thinking model's notes are never read as the reply, nor shown
    assert E.parse_reply('<think>I could say {"question": null, "complete": true}</think>'
                         ' {"question": "Where is it?", "complete": false}') == ("Where is it?", False)
    assert E.parse_reply("<think>The person has a cough.</think> When did it start?") == ("When did it start?", False)
    assert E.parse_reply("<think>cut off while thinking") == (None, False)
    # unchanged: clean JSON, a fence, a bare question, complete only from JSON
    assert E.parse_reply('{"question": "Any surgeries?", "complete": false}') == ("Any surgeries?", False)
    assert E.parse_reply("Just a plain question?") == ("Just a plain question?", False)
    assert E.parse_reply("I have enough, complete=true, thanks")[1] is False


def test_braces_that_cannot_be_read_are_never_shown_as_the_question(h, m):
    broken = 'Sure, here is the next question: {"question": "When did it start?", "complete": false'
    assert E.parse_reply(broken) == (None, False)
    assert E.parse_reply('<think>The person has a cough.</think> {"question": "How long') == (None, False)
    h.fake_ai.add_script(broken)
    out = d(m.post("/api/interview/sessions", json={"topic": "symptom timeline"}))
    assert out["source"] == "static" and out["degraded_reason"] == "reply"
    assert "{" not in out["question"]["question"]


# ------------------- 9. a refused request still gets its emergency notice
def _notice(text, level="now"):
    want = ask_emergency.check(text)
    assert want["level"] == level
    return {k: want[k] for k in ("level", "categories", "headline", "lines")}


def _turn_url(sid):
    return f"/api/interview/sessions/{sid}/turn"


def test_an_emergency_typed_in_a_stale_tab_is_refused_and_still_gets_the_notice(h, m):
    out = start(h, m)
    sid, q1 = out["session"]["id"], out["question"]
    h.fake_ai.add_script(q("When did it start?"))
    q2 = d(m.post(_turn_url(sid), json={"answer": "a cough", "turn_id": q1["id"]}))["question"]
    before = len(chats(h))
    # tab 2 still shows Q1, and the person types an emergency under it
    got = d(m.post(_turn_url(sid), json={"answer": EMERGENCY, "turn_id": q1["id"]}))
    assert got["emergency"] == _notice(EMERGENCY)
    assert got["refused"]["code"] == "question_moved_on" and got["refused"]["status"] == 409
    # the refusal itself stands: nothing stored, nothing asked, the model not called
    assert got["recorded"] is None
    assert got["question"]["id"] == q2["id"] and got["done"] is False   # the interview as it stands
    page = d(m.get(f"/api/interview/sessions/{sid}"))
    assert [t["answer"] for t in page["turns"]] == ["a cough", None]
    assert page["emergency"] is None and len(chats(h)) == before
    # an answer that is no emergency is refused as before
    r = m.post(_turn_url(sid), json={"answer": "second try", "turn_id": q1["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "question_moved_on"
    # so is one about an earlier time: the quiet line is not an emergency notice
    r = m.post(_turn_url(sid), json={"answer": "I had chest pain last year", "turn_id": q1["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "question_moved_on"


def test_an_emergency_typed_after_the_interview_was_finished_elsewhere_still_gets_the_notice(h, m):
    out = start(h, m)
    sid, q1 = out["session"]["id"], out["question"]
    d(m.post(f"/api/interview/sessions/{sid}/finish"))
    # the page (names its question), and a caller that names none
    for body in ({"answer": EMERGENCY, "turn_id": q1["id"]}, {"answer": EMERGENCY}):
        got = d(m.post(_turn_url(sid), json=body))
        assert got["emergency"] == _notice(EMERGENCY)
        assert got["refused"]["status"] == 400 and got["recorded"] is None
        assert got["question"] is None and got["done"] is True and got["finish_reason"] == "manual"
        assert got["session"]["status"] == "reviewed"
    page = d(m.get(f"/api/interview/sessions/{sid}"))
    assert page["session"]["answered"] == 0 and [t["answer"] for t in page["turns"]] == [None]
    assert m.post(_turn_url(sid), json={"answer": "a cough", "turn_id": q1["id"]}).status_code == 400


def test_an_emergency_answer_with_keeping_records_switched_off_still_gets_the_notice(h, m):
    out = start(h, m)
    sid, q1 = out["session"]["id"], out["question"]
    consent_mod.set_consent(m.user["id"], "store", False, actor_id=m.user["id"])
    got = d(m.post(_turn_url(sid), json={"answer": EMERGENCY, "turn_id": q1["id"]}))
    assert got["emergency"] == _notice(EMERGENCY)
    assert got["refused"] == {"code": "consent_required", "status": 409, "message": "store"}
    assert got["recorded"] is None and got["question"]["id"] == q1["id"]     # still waiting, unanswered
    assert store_of(m).get(sid)["answered"] == 0
    r = m.post(_turn_url(sid), json={"answer": "a cough", "turn_id": q1["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"


def test_an_emergency_topic_with_keeping_records_switched_off_still_gets_the_notice(h, m):
    consent_mod.set_consent(m.user["id"], "store", False, actor_id=m.user["id"])
    topic = "I can't breathe"
    before = len(chats(h))
    got = d(m.post("/api/interview/sessions", json={"topic": topic}))
    assert got["emergency"] == _notice(topic)
    assert got["refused"] == {"code": "consent_required", "status": 409, "message": "store"}
    assert got["session"] is None and got["question"] is None and got["done"] is False
    assert store_of(m).list() == [] and len(chats(h)) == before         # nothing made, nothing asked
    r = m.post("/api/interview/sessions", json={"topic": "symptom timeline"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"


def test_any_other_refusal_of_an_emergency_still_gets_the_notice(h, m):
    other = h.login("member")
    out = start(h, m)
    sid = out["session"]["id"]
    # too long to be a topic
    long_topic = "I can't breathe and my chest hurts right now. " * 4
    assert len(long_topic) > E.TOPIC_MAX
    got = d(m.post("/api/interview/sessions", json={"topic": long_topic}))
    assert got["emergency"]["level"] == "now" and got["refused"]["status"] == 400 and got["session"] is None
    assert len(store_of(m).list()) == 1
    # someone else's interview, and one that does not exist: the notice, the same
    # reply for both, and nothing about any interview
    theirs = d(other.post(_turn_url(sid), json={"answer": EMERGENCY}))
    assert theirs["emergency"] == _notice(EMERGENCY) and theirs["refused"]["status"] == 404
    assert theirs["session"] is None and theirs["question"] is None and theirs["recorded"] is None
    assert d(other.post(_turn_url("0123456789abcdef"), json={"answer": EMERGENCY})) == theirs
    assert other.post(_turn_url(sid), json={"answer": "a cough"}).status_code == 404
    assert store_of(m).get(sid)["answered"] == 0


# --------------------- 10. only one clean JSON object may end an interview
def test_an_object_inside_other_words_never_ends_the_interview(h, m):
    said = ('I should not send {"question": null, "complete": true} yet. '
            '{"question": "Where is the pain?", "complete": false}')
    assert E.parse_reply(said) == ("Where is the pain?", False)
    assert E.parse_reply('The interview can be handed over. {"question": null, "complete": true}') == (None, False)
    assert E.parse_reply('{"question": null, "complete": true} I hope that helps.') == (None, False)
    assert E.parse_reply('Here it is:\n```json\n{"question": null, "complete": true}\n```\nThanks.') == (None, False)
    # from words around an object: at most its question
    assert E.parse_reply('All done. {"question": "Anything else?", "complete": true}') == ("Anything else?", False)
    # a reply that is one JSON object and nothing else (bare, or alone in a fence,
    # after any thinking notes) is the only one that may end it
    assert E.parse_reply('{"question": null, "complete": true}') == (None, True)
    assert E.parse_reply('```json\n{"question": null, "complete": true}\n```') == (None, True)
    assert E.parse_reply('<think>enough now</think>\n{"question": null, "complete": true}') == (None, True)
    # through the route: the interview goes on
    out = start(h, m)
    sid = out["session"]["id"]
    h.fake_ai.add_script(said)
    got = d(m.post(_turn_url(sid), json={"answer": "a cough", "turn_id": out["question"]["id"]}))
    assert got["done"] is False and got["finish_reason"] is None
    assert got["question"]["question"] == "Where is the pain?" and got["session"]["status"] == "in_progress"
    h.fake_ai.add_script('The interview can be handed over. {"question": null, "complete": true}')
    got = d(m.post(_turn_url(sid), json={"answer": "in my chest, last spring", "turn_id": got["question"]["id"]}))
    assert got["done"] is False and got["session"]["status"] == "in_progress"
    assert got["source"] == "static" and got["degraded_reason"] == "reply"


# ------------- 11. an earlier emergency: Ask's quiet line, and no pause
def test_an_answer_about_an_earlier_time_gets_the_quiet_line_with_the_next_question(h, m):
    out = start(h, m)
    sid = out["session"]["id"]
    said = "The chest pain started 3 days ago and comes when I walk upstairs"
    want = _notice(said, "past")
    assert want["lines"] and "911" in want["lines"][0]
    before = len(chats(h))
    h.fake_ai.add_script(q("Has it come back since?"))
    got = d(m.post(_turn_url(sid), json={"answer": said, "turn_id": out["question"]["id"]}))
    assert got["emergency"] == want
    # not paused: the model is asked and its question comes with the line
    assert got["question"]["question"] == "Has it come back since?" and got["done"] is False
    assert len(chats(h)) == before + 1
    # opened again: the line is still there, with the question
    page = d(m.get(f"/api/interview/sessions/{sid}"))
    assert page["emergency"] == want and page["pending"]["id"] == got["question"]["id"]
    # an ordinary answer after it: no line
    h.fake_ai.add_script(q("Anything else?"))
    calm = d(m.post(_turn_url(sid), json={"answer": "No", "turn_id": got["question"]["id"]}))
    assert calm["emergency"] is None and calm["question"]["question"] == "Anything else?"


def test_the_standard_set_carries_on_with_the_quiet_line_too(h, m):
    no_ai(h, m)
    first = d(m.post("/api/interview/sessions", json={"topic": "symptom timeline"}))
    got = d(m.post(_turn_url(first["session"]["id"]), json={"answer": "I was coughing up blood last week"}))
    assert got["emergency"] == _notice("I was coughing up blood last week", "past")
    assert got["question"]["question"] == "When did you first notice it?" and got["source"] == "static"


def test_a_topic_about_an_earlier_time_gets_the_quiet_line_with_the_first_question(h, m):
    topic = "history of chest pain"
    h.fake_ai.add_script(q("When was the first time?"))
    out = d(m.post("/api/interview/sessions", json={"topic": topic}))
    assert out["emergency"] == _notice(topic, "past")
    assert out["question"]["question"] == "When was the first time?" and out["session"]["asked"] == 1
