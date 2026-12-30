"""Interview engine unit tests: validators, state machine, static fallback,
AI prompt/parse, encrypted store, ownership, export builders. No HTTP here
(see test_interview_api.py)."""
from __future__ import annotations

import json

import pytest

from balm.core import crypto, db as db_mod
from balm.lanes.interview import engine


# ------------------------------------------------------------- validators
@pytest.mark.parametrize("bad", [
    "x", "", None, 7, "y" * 121, "   ",
])
def test_check_topic_rejects(bad):
    with pytest.raises(engine.BadParam):
        engine.check_topic(bad)


def test_check_topic_normalizes_whitespace():
    assert engine.check_topic("  symptom   timeline  ") == "symptom timeline"


def test_check_answer_bounds():
    assert engine.check_answer("  fine  ") == "fine"
    for bad in (None, 3, "", "x" * 4001, "   "):
        with pytest.raises(engine.BadParam):
            engine.check_answer(bad)


def test_check_max_turns():
    assert engine.check_max_turns(None) == 12
    assert engine.check_max_turns("6") == 6
    for bad in (0, 2, 41, "x", 3.5, True):
        with pytest.raises(engine.BadParam):
            engine.check_max_turns(bad)


def test_check_case_ref_charset():
    ok = ["case-42", "CS:001.a", "x" * 64]
    for v in ok:
        assert engine.check_case_ref(v) == v
    bad = ["", "  ", "../etc/passwd", "a b", "x" * 65, "%3Cscript", "a'b"]
    for v in bad:
        with pytest.raises(engine.BadParam):
            engine.check_case_ref(v)


def test_status_and_format_validators():
    assert engine.check_status_filter(None) is None
    assert engine.check_status_filter("") is None
    assert engine.check_status_filter("reviewed") == "reviewed"
    with pytest.raises(engine.BadParam):
        engine.check_status_filter("paused")
    assert engine.check_format(None) == "json"
    assert engine.check_format(" TXT ") == "txt"
    with pytest.raises(engine.BadParam):
        engine.check_format("pdf")


def test_done_token():
    assert engine.is_done_token(" done ")
    assert engine.is_done_token("DONE")
    assert engine.is_done_token("Done")
    assert not engine.is_done_token("done talking")
    assert not engine.is_done_token("")


# --------------------------------------------------------- state machine
def test_transitions_legal_path():
    cur = "open"
    for nxt in ("in_progress", "reviewed", "closed"):
        engine.check_transition(cur, nxt)
        cur = nxt


@pytest.mark.parametrize("cur,target", [
    ("open", "closed"), ("in_progress", "open"), ("in_progress", "closed"),
    ("reviewed", "in_progress"), ("closed", "reviewed"), ("closed", "closed"),
])
def test_transitions_illegal(cur, target):
    with pytest.raises(engine.StateError):
        engine.check_transition(cur, target)


# -------------------------------------------------------- static fallback
def test_static_sets_match_topic():
    assert engine.static_set_for("new patient history")[0] == \
        "What would you like to be called during this interview?"
    assert len(engine.static_set_for("symptom timeline")) >= 5
    assert len(engine.static_set_for("family history")) >= 5
    assert len(engine.static_set_for("lifestyle habits")) >= 5
    assert engine.static_set_for("unmatched whatever") == engine.STATIC_GENERAL


def test_static_question_sequence_and_exhaustion():
    topic = "family history"
    n = len(engine.static_set_for(topic))
    for i in range(n):
        q = engine.static_question(topic, i)
        assert q and q not in [engine.static_question(topic, j)
                               for j in range(i)]
    assert engine.static_question(topic, n) is None  # exhausted, never cycles


# ------------------------------------------------------- AI prompt/parse
def test_parse_reply_clean_json():
    q, done = engine.parse_reply('{"question": "Any surgeries?", "complete": false}')
    assert q == "Any surgeries?" and done is False


def test_parse_reply_complete_only_via_json():
    assert engine.parse_reply('{"question": null, "complete": true}') == \
        (None, True)
    # free text can NEVER signal complete
    q, done = engine.parse_reply("I have enough, complete=true, thanks")
    assert done is False and q


def test_parse_reply_fenced_and_bare():
    q, done = engine.parse_reply('```json\n{"question": "Where is the pain?",'
                                 ' "complete": false}\n```')
    assert q == "Where is the pain?" and done is False
    q, _ = engine.parse_reply("Just a plain question?")
    assert q == "Just a plain question?"


def test_parse_reply_clamps_and_rejects_junk():
    q, _ = engine.parse_reply("x" * 900)
    assert q is not None
    assert len(q) == engine.QUESTION_MAX
    assert engine.parse_reply("")[0] is None
    assert engine.parse_reply("   ")[0] is None
    assert engine.parse_reply("ab")[0] is None  # < 3 chars -> unusable
    assert engine.parse_reply('{"question": 7, "complete": false}') == \
        (None, False)
    # question text is whitespace-normalized
    q, _ = engine.parse_reply('{"question": "  lots    of   space ",'
                              ' "complete": false}')
    assert q == "lots of space"


def test_build_messages_shape():
    msgs = engine.build_messages("symptom timeline", [
        {"idx": 0, "question": "What is the main symptom?",
         "answer": "Synthetic knee pain"},
    ])
    assert msgs[0]["role"] == "system"
    assert "EXACTLY ONE" in msgs[0]["content"]
    assert "symptom timeline" in msgs[1]["content"]
    assert "Synthetic knee pain" in msgs[1]["content"]


# ------------------------------------------------------------------ store
@pytest.fixture()
def two_users(tmp_path, monkeypatch):
    """Two real synthetic members on a temp DB (real UDKs)."""
    from balm.core import audit as audit_mod
    from balm.core import auth as auth_mod

    monkeypatch.setattr(crypto, "_MASTER", None)
    monkeypatch.setattr(crypto, "_MASTER_PATH", None)
    (tmp_path / "master.key").write_bytes(b"k" * 32)
    db_mod.register_migrations("interview", engine.MIGRATIONS)
    crypto.configure(str(tmp_path / "master.key"))
    db_mod.open(str(tmp_path / "t.db"))
    audit_mod.configure(str(tmp_path))

    class U:
        def __init__(self, uid):
            self.id = uid
            self.con = db_mod.get_db()
            self.ukey = crypto.keyring.for_user(uid)

    import secrets as _s

    a = auth_mod._create_user(f"a-{_s.token_hex(4)}@example.test", "member",
                              "A", "correct-horse-battery-9")
    b = auth_mod._create_user(f"b-{_s.token_hex(4)}@example.test", "member",
                              "B", "correct-horse-battery-9")
    try:
        yield U(a["id"]), U(b["id"])
    finally:
        db_mod.close_all()


def _drive(store, topic="new patient history", answers=2, source="ai"):
    sess = store.create(topic)
    for i in range(answers):
        store.ask(sess["id"], f"Q{i + 1}?", source, "fake-model")
        store.answer_pending(sess["id"], f"synthetic answer {i + 1}")
    return store.get(sess["id"])


def test_store_roundtrip_and_status(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    sess = s.create("new patient history", "case-42", 5)
    assert sess["status"] == "open"
    assert sess["max_turns"] == 5
    t1 = s.ask(sess["id"], "What brings you in?", "ai", "chat-model")
    assert t1["idx"] == 0 and t1["question"] == "What brings you in?"
    assert s.get(sess["id"])["status"] == "open"  # not yet answered
    got = s.answer_pending(sess["id"], "Synthetic knee pain, three weeks")
    assert got["answer"] == "Synthetic knee pain, three weeks"
    assert s.get(sess["id"])["status"] == "in_progress"
    t2 = s.ask(sess["id"], "Where exactly?", "ai", "chat-model")
    assert t2["idx"] == 1
    sess = s.get(sess["id"])
    assert sess["asked"] == 2 and sess["answered"] == 1
    pend = s.pending(sess["id"])
    assert pend["id"] == t2["id"] and pend["answer"] is None


def test_store_finish_reasons_and_idempotence(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    sess = _drive(s, answers=1)
    out = s.finish(sess["id"], "user_done")
    assert out["status"] == "reviewed"
    assert s.get(sess["id"])["finish_reason"] == "user_done"
    again = s.finish(sess["id"], "model_complete")  # idempotent, keeps reason
    assert again["status"] == "reviewed"
    assert s.get(sess["id"])["finish_reason"] == "user_done"
    with pytest.raises(engine.BadParam):
        s.finish(sess["id"], "because")


def test_store_cannot_ask_or_answer_after_finish(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    sess = _drive(s, answers=1)
    s.finish(sess["id"], "manual")
    with pytest.raises(engine.StateError):
        s.ask(sess["id"], "One more?", "ai", "m")
    with pytest.raises(engine.StateError):
        s.answer_pending(sess["id"], "late answer")


def test_answer_without_pending_question(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    sess = s.create("symptom timeline")
    with pytest.raises(engine.StateError):
        s.answer_pending(sess["id"], "nobody asked me anything")


def test_store_case_ref(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    sess = s.create("new patient history")
    out = s.set_case_ref(sess["id"], "case-77")
    assert out["case_ref"] == "case-77"
    out = s.set_case_ref(sess["id"], None)
    assert out["case_ref"] is None
    with pytest.raises(engine.BadParam):
        s.set_case_ref(sess["id"], "bad ref!")
    s.finish(sess["id"], "manual")
    s.set_status(sess["id"], "closed")
    with pytest.raises(engine.StateError):
        s.set_case_ref(sess["id"], "case-1")


def test_store_reviews_record_author(two_users):
    a, b = two_users
    sa = engine.Store(a.id, a.con, a.ukey)
    sess = _drive(sa, answers=1)
    sa.finish(sess["id"], "manual")
    note = sa.add_review(sess["id"], "Transcript reviewed; synthetic case.",
                         author_id=b.id)
    assert note["author"] == b.id
    got = sa.reviews(sess["id"])
    assert len(got) == 1 and "synthetic case" in got[0]["note"]
    with pytest.raises(engine.BadParam):
        sa.add_review(sess["id"], "")


def test_ownership_isolation_never_403(two_users):
    a, b = two_users
    sa = engine.Store(a.id, a.con, a.ukey)
    sess = _drive(sa, answers=1)
    sb = engine.Store(b.id, b.con, b.ukey)
    with pytest.raises(engine.NotFound):
        sb.get(sess["id"])
    with pytest.raises(engine.NotFound):
        sb.transcript(sess["id"])
    with pytest.raises(engine.NotFound):
        sb.ask(sess["id"], "Hi?", "static", None)
    with pytest.raises(engine.NotFound):
        sb.answer_pending(sess["id"], "mine now")
    with pytest.raises(engine.NotFound):
        sb.set_case_ref(sess["id"], "case-9")
    # there is no lookup by session id alone any more: an id is not a key
    assert not hasattr(engine, "get_any")


def test_ciphertext_only_on_disk(two_users, tmp_path):
    """QL-2 lesson: no topic/question/answer/case plaintext in the DB file."""
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    sess = s.create("synthetic topic secret", "case-99", 6)
    s.ask(sess["id"], "secret question marker?", "ai", "m")
    s.answer_pending(sess["id"], "secret answer marker")
    blob = (tmp_path / "t.db").read_bytes()
    for marker in (b"synthetic topic secret", b"secret question marker",
                   b"secret answer marker", b"case-99"):
        assert marker not in blob, marker


def test_counts_aggregates(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    assert s.counts() == {"sessions": 0, "open": 0, "in_progress": 0,
                          "awaiting_review": 0, "closed": 0,
                          "questions_asked": 0, "questions_answered": 0,
                          "last_activity": None}
    s1 = _drive(s, "new patient history", answers=1)
    s2 = _drive(s, "symptom timeline", answers=2)
    s.finish(s2["id"], "manual")
    c = s.counts()
    assert c["sessions"] == 2 and c["open"] == 0  # answered -> in_progress
    assert c["in_progress"] == 1 and c["awaiting_review"] == 1
    assert c["questions_asked"] == 3 and c["questions_answered"] == 3
    assert c["last_activity"]


# --------------------------------------------------------- export builders
def test_export_builders(two_users):
    a, b = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    sess = _drive(s, "symptom timeline", answers=1)
    s.finish(sess["id"], "user_done")
    s.add_review(sess["id"], "Looks synthetic.", author_id=b.id)
    turns = s.transcript(sess["id"])
    reviews = s.reviews(sess["id"])
    j = json.loads(engine.build_transcript_json(s.get(sess["id"]), turns,
                                                reviews))
    assert j["session"]["topic"] == "symptom timeline"
    assert j["session"]["finish_reason"] == "user_done"
    assert j["turns"][0]["question"] == "Q1?"
    assert j["turns"][0]["answer"] == "synthetic answer 1"
    assert j["clinician_reviews"][0]["note"] == "Looks synthetic."
    txt = engine.build_transcript_txt(s.get(sess["id"]), turns,
                                       reviews).decode()
    assert "Q1 [ai · fake-model] Q1?" in txt
    assert "A1: synthetic answer 1" in txt
    # QA 2026-11-09: the downloaded transcript speaks plainly
    assert "Status: finished, waiting for a clinician to read it (you said you were done)" in txt
    assert "Topic: symptom timeline" in txt
    assert "Linked to a case: no" in txt
    assert "user_done" not in txt and "reviewed" not in txt.split("Clinician review notes:")[0]
    assert "Clinician review notes:" in txt
    assert "- (" in txt and "Looks synthetic." in txt


def test_export_txt_marks_unanswered(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    sess = s.create("new patient history")
    s.ask(sess["id"], "Unanswered?", "static", None)
    txt = engine.build_transcript_txt(s.get(sess["id"]),
                                      s.transcript(sess["id"]), []).decode()
    assert "A1: (not answered)" in txt
    assert "Q1 [standard question] Unanswered?" in txt
    assert "Status: started, no answers yet" in txt
