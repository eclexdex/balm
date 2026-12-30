"""Interview lane API tests through the real harness (CONTRACT §11):
auth, CSRF/Origin, consent (store / ai_processing), ownership isolation
404s, the one-question AI loop + visible static fallback, stop conditions,
notes and closing by the account an interview is shared with, audit rows,
timeline events, exports, the home card summary and the E1 export hook.
Sharing itself (allows, looks, expiry, withdrawal) is in
test_interview_sharing.py."""
from __future__ import annotations

import json
from types import SimpleNamespace

from balm.core import audit as audit_mod
from balm.core import consent as consent_mod
from balm.core import timeline as timeline_mod
from balm.lanes.interview import routes as R

def ai_question(text="What brings you in today?", complete=False):
    """A scripted gate reply the engine's parser understands."""
    return json.dumps({"question": text, "complete": complete})


TOPIC = "new patient history"


def _d(r):
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _actions(uid):
    return [e["action"] for e in audit_mod.for_subject(uid, limit=300)]


def _events(uid):
    return timeline_mod.list(uid, limit=100)


def _create(ac, harness, topic=TOPIC, max_turns=None, case_ref=None,
            ai=True, complete=False):
    if ai:
        harness.fake_ai.add_script(ai_question(complete=complete))
    body = {"topic": topic}
    if max_turns is not None:
        body["max_turns"] = max_turns
    if case_ref is not None:
        body["case_ref"] = case_ref
    return _d(ac.post("/api/interview/sessions", json=body))


# ------------------------------------------------------------- auth + CSRF
def test_auth_required(harness):
    r = harness.client.get("/api/interview/sessions")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth_required"


def test_csrf_and_origin_enforced(member, harness):
    sid = _create(member, harness)["session"]["id"]
    path = f"/api/interview/sessions/{sid}/turn"
    # cookie but no CSRF header -> 403 csrf
    r = harness.client.post(
        path, json={"answer": "synthetic"},
        headers={"Cookie": f"__Host-balm_s={member.sid}",
                 "Origin": harness.settings.public_origin})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"
    # CSRF but wrong Origin -> 403
    r = harness.client.post(
        path, json={"answer": "synthetic"},
        headers={"Cookie": f"__Host-balm_s={member.sid}",
                 "X-BALM-CSRF": member.csrf, "Origin": "https://evil.test"})
    assert r.status_code == 403


# --------------------------------------------------------- create + AI loop
def test_create_asks_exactly_one_question_with_audit_and_timeline(
        member, harness):
    d = _create(member, harness, case_ref="case-11")
    sess = d["session"]
    assert sess["status"] == "open"
    assert sess["topic"] == TOPIC and sess["case_ref"] == "case-11"
    q = d["question"]
    assert q and q["idx"] == 0 and q["source"] == "ai"
    assert q["question"] == "What brings you in today?"
    assert q["model"]  # labelled with the model that asked
    assert d["degraded"] is False and d["source"] == "ai"
    # exactly ONE call to the gate, purpose-stamped for the owner
    chats = [c for c in harness.fake_ai.calls if c["method"] == "chat"]
    assert len(chats) == 1
    assert chats[0]["purpose"] == "interview.question"
    assert chats[0]["user_id"] == member.user["id"]
    assert chats[0]["json_mode"] is True
    acts = _actions(member.user["id"])
    assert "interview.create" in acts and "interview.ask" in acts
    kinds = [e["kind"] for e in _events(member.user["id"])]
    assert kinds.count("created") == 1


def test_turn_answers_and_asks_next(member, harness):
    d = _create(member, harness)
    sid = d["session"]["id"]
    harness.fake_ai.add_script(ai_question("Where is the pain?"))
    d = _d(member.post(f"/api/interview/sessions/{sid}/turn",
                       json={"answer": "Synthetic knee pain"}))
    assert d["recorded"]["answer"] == "Synthetic knee pain"
    assert d["recorded"]["idx"] == 0
    assert d["session"]["status"] == "in_progress"
    assert d["question"]["idx"] == 1 and d["question"]["question"] == \
        "Where is the pain?"
    # transcript carries both turns; exactly one pending
    d = _d(member.get(f"/api/interview/sessions/{sid}"))
    assert len(d["turns"]) == 2
    assert d["pending"]["idx"] == 1
    assert "interview.answer" in _actions(member.user["id"])


def test_gate_down_falls_back_to_static_visibly(member, harness):
    harness.fake_ai.fail_next = True
    d = _create(member, harness, topic="symptom timeline")
    q = d["question"]
    assert q["source"] == "static" and q["model"] is None
    assert d["degraded"] is True and d["degraded_reason"] == "gate"
    assert q["question"]  # real static set, never an invented model reply
    assert q["question"] in R.engine.STATIC_SETS[1][2]


def test_missing_ai_consent_never_calls_the_model(member, harness):
    consent_mod.set_consent(member.user["id"], "ai_processing", False,
                            actor_id=member.user["id"])
    d = _create(member, harness, topic="symptom timeline")
    assert d["degraded"] is True and d["degraded_reason"] == "consent"
    assert d["question"]["source"] == "static"
    assert not [c for c in harness.fake_ai.calls if c["method"] == "chat"]
    # and it recovers when consent returns
    consent_mod.set_consent(member.user["id"], "ai_processing", True,
                            actor_id=member.user["id"])
    harness.fake_ai.add_script(ai_question("Next?"))
    d = _d(member.post(
        f"/api/interview/sessions/{d['session']['id']}/turn",
        json={"answer": "synthetic answer"}))
    assert d["source"] == "ai" and d["degraded"] is False


def test_unparseable_reply_falls_back_to_static(member, harness):
    harness.fake_ai.add_script("   ")  # gate returns nothing usable
    d = _create(member, harness, topic="symptom timeline")
    assert d["degraded"] is True and d["degraded_reason"] == "reply"
    assert d["question"]["source"] == "static"


# ---------------------------------------------------------- stop conditions
def test_stop_user_done_token(member, harness):
    sid = _create(member, harness)["session"]["id"]
    d = _d(member.post(f"/api/interview/sessions/{sid}/turn",
                       json={"answer": "DONE"}))
    assert d["done"] is True and d["finish_reason"] == "user_done"
    assert d["session"]["status"] == "reviewed"
    assert d["question"] is None and d["recorded"] is None
    kinds = [e["kind"] for e in _events(member.user["id"])]
    assert "finished" in kinds
    # no further answers accepted
    r = member.post(f"/api/interview/sessions/{sid}/turn",
                    json={"answer": "one more"})
    assert r.status_code == 400


def test_stop_max_turns(member, harness):
    sid = _create(member, harness, max_turns=3)["session"]["id"]
    for i in range(3):
        harness.fake_ai.add_script(ai_question(f"Q{i + 2}?"))
        d = _d(member.post(f"/api/interview/sessions/{sid}/turn",
                           json={"answer": f"synthetic {i}"}))
    assert d["done"] is True and d["finish_reason"] == "max_turns"
    assert d["session"]["status"] == "reviewed"


def test_stop_model_complete(member, harness):
    sid = _create(member, harness)["session"]["id"]
    harness.fake_ai.add_script(ai_question(complete=True))
    d = _d(member.post(f"/api/interview/sessions/{sid}/turn",
                       json={"answer": "synthetic"}))
    assert d["done"] is True and d["finish_reason"] == "model_complete"
    assert d["question"] is None


def test_stop_static_exhausted(member, harness):
    consent_mod.set_consent(member.user["id"], "ai_processing", False,
                            actor_id=member.user["id"])
    n = len(R.engine.static_set_for("family history"))
    d = _create(member, harness, topic="family history",
                max_turns=n + 5)
    sid = d["session"]["id"]
    for i in range(n - 1):
        d = _d(member.post(f"/api/interview/sessions/{sid}/turn",
                           json={"answer": f"synthetic {i}"}))
    assert d["done"] is False  # still has the last static question
    d = _d(member.post(f"/api/interview/sessions/{sid}/turn",
                       json={"answer": "last synthetic"}))
    assert d["done"] is True
    assert d["finish_reason"] == "static_exhausted"


def test_finish_endpoint_is_the_applicants_own_act(member, harness):
    sid = _create(member, harness)["session"]["id"]
    d = _d(member.post(f"/api/interview/sessions/{sid}/finish"))
    assert d["session"]["status"] == "reviewed"
    assert d["finish_reason"] == "manual"
    # finishing twice keeps reviewed (idempotent state, single event class)
    d = _d(member.post(f"/api/interview/sessions/{sid}/finish"))
    assert d["session"]["status"] == "reviewed"


# --------------------------------------------------- validation + isolation
def test_create_validation(member, harness):
    for bad in ({"topic": "x"}, {"topic": ""}, {"topic": 5},
                {"topic": TOPIC, "max_turns": 2},
                {"topic": TOPIC, "case_ref": "bad ref"}):
        r = member.post("/api/interview/sessions", json=bad)
        assert r.status_code == 400, bad
    r = member.post("/api/interview/sessions", json={"topic": TOPIC})
    assert r.status_code == 200


def test_answer_validation(member, harness):
    sid = _create(member, harness)["session"]["id"]
    for bad in ({"answer": ""}, {"answer": "x" * 4001}, {}, {"answer": 7}):
        r = member.post(f"/api/interview/sessions/{sid}/turn", json=bad)
        assert r.status_code == 400, bad


def test_unknown_session_404(member):
    r = member.get("/api/interview/sessions/deadbeef")
    assert r.status_code == 404
    r = member.post("/api/interview/sessions/deadbeef/turn",
                    json={"answer": "x"})
    assert r.status_code == 404


def test_wrong_user_isolation_404_never_403(member, other, harness):
    sid = _create(member, harness)["session"]["id"]
    # the two clinician-role routes fire the ROLE gate first for a plain
    # member (403, no existence leak); everything else must be a 404
    for call in (
        lambda: other.get(f"/api/interview/sessions/{sid}"),
        lambda: other.post(f"/api/interview/sessions/{sid}/turn",
                           json={"answer": "mine"}),
        lambda: other.post(f"/api/interview/sessions/{sid}/finish"),
        lambda: other.post(f"/api/interview/sessions/{sid}/case",
                           json={"case_ref": "c-1"}),
        lambda: other.get(f"/api/interview/sessions/{sid}/export"),
    ):
        r = call()
        assert r.status_code == 404, call
    for call in (
        lambda: other.post(f"/api/interview/sessions/{sid}/review",
                           json={"note": "hi"}),
        lambda: other.post(f"/api/interview/sessions/{sid}/close"),
    ):
        r = call()
        assert r.status_code == 403, call
    # B's list never shows A's session
    assert _d(other.get("/api/interview/sessions"))["count"] == 0


def test_store_consent_required(member, harness):
    consent_mod.set_consent(member.user["id"], "store", False,
                            actor_id=member.user["id"])
    r = member.post("/api/interview/sessions", json={"topic": TOPIC})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    consent_mod.set_consent(member.user["id"], "store", True,
                            actor_id=member.user["id"])
    assert member.post("/api/interview/sessions",
                       json={"topic": TOPIC}).status_code == 200


def test_case_link_flow(member, harness):
    sid = _create(member, harness)["session"]["id"]
    d = _d(member.post(f"/api/interview/sessions/{sid}/case",
                       json={"case_ref": "case-2031"}))
    assert d["session"]["case_ref"] == "case-2031"
    assert "interview.link_case" in _actions(member.user["id"])
    # security review H6: the reference that was typed stays out of the audit trail
    linked_row = next(e for e in audit_mod.for_subject(member.user["id"], limit=50)
                      if e["action"] == "interview.link_case")
    assert linked_row["meta"] == {"session": sid}
    assert "case-2031" not in json.dumps(audit_mod.for_subject(member.user["id"], limit=50))
    kinds = [e["kind"] for e in _events(member.user["id"])]
    assert "linked" in kinds
    # QA 2026-11-09: the timeline line is words, not the case's internal id
    linked = [e for e in _events(member.user["id"]) if e["kind"] == "linked"]
    assert linked[0]["title"] == "Interview linked to a case"
    assert "case-2031" not in linked[0]["title"]
    d = _d(member.post(f"/api/interview/sessions/{sid}/case",
                       json={"case_ref": ""}))
    assert d["session"]["case_ref"] is None
    assert "interview.unlink_case" in _actions(member.user["id"])


def test_list_filters_by_status(member, harness):
    a = _create(member, harness)["session"]["id"]
    _d(member.post(f"/api/interview/sessions/{a}/turn",
                   json={"answer": "done"}))
    _create(member, harness, topic="symptom timeline")
    d = _d(member.get("/api/interview/sessions?status=reviewed"))
    assert d["count"] == 1 and d["sessions"][0]["status"] == "reviewed"
    r = member.get("/api/interview/sessions?status=nope")
    assert r.status_code == 400


# ------------------------------------------- shared interviews (by allow)
# The full set of sharing rules is in test_interview_sharing.py; these are
# the journeys the old role-based tests covered, under the new rule.
def _finished_session(ac, harness):
    d = _create(ac, harness)
    sid = d["session"]["id"]
    _d(ac.post(f"/api/interview/sessions/{sid}/turn",
               json={"answer": "done"}))
    return sid


def _share(owner, recipient, sid, **allow):
    code = _d(recipient.post("/api/interview/sharing/code"))["code"]
    return _d(owner.post(f"/api/interview/sessions/{sid}/allows",
                         json={"code": code, "allow": allow}))["allow"]


def test_consent_and_role_alone_open_nothing(member, clinician, harness):
    sid = _finished_session(member, harness)  # owner HAS share_clinician on
    r = clinician.get(f"/api/interview/sessions/{sid}")
    assert r.status_code == 404  # never a hint that it exists
    r = clinician.get(f"/api/interview/sessions/{sid}/export")
    assert r.status_code == 404
    r = clinician.post(f"/api/interview/sessions/{sid}/close")
    assert r.status_code == 404
    r = clinician.post(f"/api/interview/sessions/{sid}/review",
                       json={"note": "n"})
    assert r.status_code == 404


def test_member_cannot_review_or_close(member, harness):
    sid = _finished_session(member, harness)
    r = member.post(f"/api/interview/sessions/{sid}/review",
                    json={"note": "self review"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "forbidden"
    r = member.post(f"/api/interview/sessions/{sid}/close")
    assert r.status_code == 403


def test_recipient_reads_adds_a_note_and_closes(member, clinician, harness):
    sid = _finished_session(member, harness)
    _share(member, clinician, sid, annotate=True, close=True)
    d = _d(clinician.get(f"/api/interview/sessions/{sid}"))
    assert d["session"]["id"] == sid and d["session"]["status"] == "reviewed"
    assert isinstance(d["turns"], list)
    assert d["shared"]["allows"] == {"read": True, "export": False,
                                     "annotate": True, "close": True}
    d = _d(clinician.post(f"/api/interview/sessions/{sid}/review",
                          json={"note": "Synthetic transcript reviewed."}))
    assert d["note"]["author"] == clinician.user["id"]
    # recorded under the OWNER, with the clinician as the actor
    assert "interview.shared_note" in _actions(member.user["id"])
    assert "interview.shared_note" not in _actions(clinician.user["id"])
    kinds = [e["kind"] for e in _events(member.user["id"])]
    assert "reviewed" in kinds  # owner is told, on THEIR timeline
    d = _d(clinician.post(f"/api/interview/sessions/{sid}/close"))
    assert d["session"]["status"] == "closed"
    assert "interview.shared_close" in _actions(member.user["id"])
    assert "closed" in [e["kind"] for e in _events(member.user["id"])]
    # the owner reads the note with its author's name
    d = _d(member.get(f"/api/interview/sessions/{sid}"))
    assert d["reviews"][0]["author_name"] == clinician.user["display_name"]
    # closing twice is a 400 (closed -> closed is not a transition)
    r = clinician.post(f"/api/interview/sessions/{sid}/close")
    assert r.status_code == 400


def test_recipient_cannot_close_unfinished(member, clinician, harness):
    sid = _create(member, harness)["session"]["id"]  # still open
    _share(member, clinician, sid, annotate=True, close=True)
    r = clinician.post(f"/api/interview/sessions/{sid}/close")
    assert r.status_code == 400
    r = clinician.post(f"/api/interview/sessions/{sid}/review",
                       json={"note": "early"})
    assert r.status_code == 400  # not awaiting review yet
    # a refused act is not a look, and leaves nothing behind
    acts = _actions(member.user["id"])
    assert "interview.shared_note" not in acts
    assert "interview.shared_close" not in acts


def test_admin_gets_nothing_by_role_and_is_allowed_like_any_other(
        member, admin, harness):
    sid = _finished_session(member, harness)
    r = admin.post(f"/api/interview/sessions/{sid}/review",
                   json={"note": "Admin synthetic note."})
    assert r.status_code == 404
    assert admin.get(f"/api/interview/sessions/{sid}").status_code == 404
    _share(member, admin, sid, annotate=True)
    d = _d(admin.post(f"/api/interview/sessions/{sid}/review",
                      json={"note": "Admin synthetic note."}))
    assert d["note"]["note"] == "Admin synthetic note."


# ------------------------------------------------------------- exports + E1
def test_export_json_and_txt_audited(member, harness):
    sid = _create(member, harness)["session"]["id"]
    harness.fake_ai.add_script(ai_question("Second?"))
    member.post(f"/api/interview/sessions/{sid}/turn",
                json={"answer": "synthetic answer one"})
    member.post(f"/api/interview/sessions/{sid}/turn",
                json={"answer": "done"})
    r = member.get(f"/api/interview/sessions/{sid}/export?format=json")
    assert r.status_code == 200
    j = json.loads(r.content)
    assert j["session"]["topic"] == TOPIC
    assert j["turns"][0]["answer"] == "synthetic answer one"
    assert "attachment" in r.headers.get("content-disposition", "")
    r = member.get(f"/api/interview/sessions/{sid}/export?format=txt")
    assert "A1: synthetic answer one" in r.text
    assert "interview.export" in _actions(member.user["id"])
    r = member.get(f"/api/interview/sessions/{sid}/export?format=pdf")
    assert r.status_code == 400


def test_e1_export_hook(member, harness):
    sid = _create(member, harness)["session"]["id"]
    harness.fake_ai.add_script(ai_question())
    member.post(f"/api/interview/sessions/{sid}/turn",
                json={"answer": "synthetic answer"})
    stub_rc = SimpleNamespace(user=SimpleNamespace(
        id=member.user["id"], email=member.user["email"],
        display_name=member.user["display_name"],
        role=member.user["role"]))
    # real db + real UDK, the same way handlers reach them
    from balm.core import db as db_mod
    from balm.core.crypto import keyring
    stub_rc.db = db_mod.get_db()
    stub_rc.ukey = keyring.for_user(member.user["id"])
    files = R.account_export(stub_rc)
    assert f"{sid}.json" in files and f"{sid}.txt" in files
    assert "index.json" in files
    j = json.loads(files[f"{sid}.json"])
    assert j["session"]["topic"] == TOPIC
    assert b"synthetic answer" in files[f"{sid}.txt"]
    idx = json.loads(files["index.json"])
    assert idx[0]["id"] == sid and idx[0]["status"] == "in_progress"


# ------------------------------------------------------ card + summary
def test_summary_counts(member, harness):
    d = _d(member.get("/api/interview/summary"))
    assert d["sessions"] == 0
    sid = _create(member, harness)["session"]["id"]
    harness.fake_ai.add_script(ai_question())
    member.post(f"/api/interview/sessions/{sid}/turn",
                json={"answer": "synthetic"})
    d = _d(member.get("/api/interview/summary"))
    assert d["sessions"] == 1 and d["in_progress"] == 1
    assert d["questions_answered"] == 1


def test_home_card_summary_real_and_degraded(member, harness):
    d = _d(member.get("/api/home/cards"))
    card = next(c for c in d["cards"] if c["kind"] == "interview")
    assert card["source"] and card["as_of"]
    labels = [r["label"] for r in card["rows"]]
    assert "Awaiting clinician review" in labels
    assert card.get("badge") is None  # nothing awaiting yet
    sid = _create(member, harness)["session"]["id"]
    member.post(f"/api/interview/sessions/{sid}/turn",
                json={"answer": "done"})
    # ERRATA E41: finished but shared with nobody, so nobody can review it
    d = _d(member.get("/api/home/cards"))
    card = next(c for c in d["cards"] if c["kind"] == "interview")
    assert card.get("badge") is None
    row = next(r for r in card["rows"] if r["label"] == "Awaiting clinician review")
    assert row["value"] == "0"
    _share(member, harness.login("clinician"), sid)
    d = _d(member.get("/api/home/cards"))
    card = next(c for c in d["cards"] if c["kind"] == "interview")
    assert card["badge"]["tone"] == "hold"
    assert card["badge"]["text"] == "awaiting review"
    row = next(r for r in card["rows"] if r["label"] == "Awaiting clinician review")
    assert row["value"] == "1"


def test_audit_meta_has_no_clinical_values(member, harness):
    sid = _create(member, harness)["session"]["id"]
    harness.fake_ai.add_script(ai_question("Second?"))
    member.post(f"/api/interview/sessions/{sid}/turn",
                json={"answer": "secret synthetic answer text"})
    rows = audit_mod.for_subject(member.user["id"], limit=300)
    iv = [e for e in rows if e["action"].startswith("interview.")]
    assert iv
    for e in iv:
        for v in (e.get("meta") or {}).values():
            assert isinstance(v, (int, float, bool)) or \
                (isinstance(v, str) and len(v) <= 64)
    blob = json.dumps(rows).encode()
    assert b"secret synthetic answer" not in blob
