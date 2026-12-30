"""Sharing an interview: one session, one named account, for a stated time.

The rule under test (review finding M1): neither the `share_clinician`
consent nor a clinician or admin role opens anybody's interview. The owner
makes a allow; every look by the recipient is an audit row under the OWNER;
the allow stops the moment it is stopped, runs out, or the consent is
withdrawn. Synthetic data only.
"""
from __future__ import annotations

import ast
import dataclasses
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from balm.core import audit as audit_mod
from balm.core import consent as consent_mod
from balm.core import db as db_mod
from balm.core import timeline as timeline_mod
from balm.lanes.interview import LANE, engine, sharing
from balm.lanes.interview import routes as R
from balm.testing import make_harness


def ai_question(text="What brings you in today?", complete=False):
    """A scripted gate reply the engine's parser understands."""
    return json.dumps({"question": text, "complete": complete})


LANE_DIR = Path(R.__file__).resolve().parent
TOPIC = "new patient history"
ANSWER = "synthetic private answer text"
LOOKS = set(sharing.LOOK_ACTIONS.values())


@pytest.fixture(autouse=True)
def _fresh_code_tries():
    sharing._TRIES.clear()
    yield
    sharing._TRIES.clear()


@pytest.fixture()
def clinician2(harness):
    return harness.login("clinician")


# ------------------------------------------------------------------ helpers
def _d(r):
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _session(ac, harness, topic=TOPIC, finished=True):
    harness.fake_ai.add_script(ai_question())
    sid = _d(ac.post("/api/interview/sessions", json={"topic": topic}))["session"]["id"]
    harness.fake_ai.add_script(ai_question("Second?"))
    _d(ac.post(f"/api/interview/sessions/{sid}/turn", json={"answer": ANSWER}))
    if finished:
        _d(ac.post(f"/api/interview/sessions/{sid}/finish"))
    return sid


def _code(recipient):
    return _d(recipient.post("/api/interview/sharing/code"))["code"]


def _share(owner, recipient, sid, days=None, **allow):
    body = {"code": _code(recipient), "allow": allow}
    if days is not None:
        body["days"] = days
    return _d(owner.post(f"/api/interview/sessions/{sid}/allows", json=body))["allow"]


def _rows(uid):
    return audit_mod.for_subject(uid, limit=500)


def _look_rows(uid):
    return [e for e in _rows(uid) if e["action"] in LOOKS]


def _overview(ac):
    return _d(ac.get("/api/interview/sharing"))


def _every_shared_call(ac, sid):
    return {
        "read": ac.get(f"/api/interview/sessions/{sid}"),
        "export": ac.get(f"/api/interview/sessions/{sid}/export?format=txt"),
        "note": ac.post(f"/api/interview/sessions/{sid}/review",
                        json={"note": "Synthetic note."}),
        "close": ac.post(f"/api/interview/sessions/{sid}/close"),
    }


def _assert_shut(ac, sid):
    for name, r in _every_shared_call(ac, sid).items():
        assert r.status_code == 404, (name, r.status_code, r.text)
        assert ANSWER not in r.text and TOPIC not in r.text, name


# ============================================================ who gets in
def test_clinician_without_a_allow_gets_404_for_a_known_session(
        member, clinician, harness):
    sid = _session(member, harness)
    assert consent_mod.is_allowed(member.user["id"], "share_clinician")
    _assert_shut(clinician, sid)
    # the same answer as an id that does not exist
    unknown = clinician.get("/api/interview/sessions/0123456789abcdef")
    known = clinician.get(f"/api/interview/sessions/{sid}")
    assert unknown.status_code == known.status_code == 404
    assert unknown.json() == known.json()
    assert _look_rows(member.user["id"]) == []


def test_admin_without_a_allow_gets_404(member, admin, harness):
    sid = _session(member, harness)
    _assert_shut(admin, sid)
    assert _d(admin.get("/api/interview/shared"))["shared"] == []
    assert _look_rows(member.user["id"]) == []


def test_a_allow_for_one_session_does_not_open_another(
        member, other, clinician, harness):
    shared = _session(member, harness)
    private = _session(member, harness, topic="symptom timeline")
    someone_elses = _session(other, harness)
    _share(member, clinician, shared, export=True, annotate=True, close=True)
    assert clinician.get(f"/api/interview/sessions/{shared}").status_code == 200
    _assert_shut(clinician, private)
    _assert_shut(clinician, someone_elses)
    listed = _d(clinician.get("/api/interview/shared"))["shared"]
    assert [g["session_id"] for g in listed] == [shared]


def test_a_allow_names_one_account_not_a_role(
        member, clinician, clinician2, admin, harness):
    sid = _session(member, harness)
    _share(member, clinician, sid, export=True, annotate=True, close=True)
    _assert_shut(clinician2, sid)
    _assert_shut(admin, sid)


def test_recipient_can_only_do_what_was_ticked(member, clinician, harness):
    sid = _session(member, harness)
    _share(member, clinician, sid)          # nothing ticked: read only
    calls = _every_shared_call(clinician, sid)
    assert calls["read"].status_code == 200
    for name in ("export", "note", "close"):
        assert calls[name].status_code == 403, name
        assert calls[name].json()["error"]["code"] == "forbidden"
        assert ANSWER not in calls[name].text
    # refused acts are not looks and changed nothing
    assert [e["action"] for e in _look_rows(member.user["id"])] == \
        ["interview.shared_read"]
    d = _d(member.get(f"/api/interview/sessions/{sid}"))
    assert d["session"]["status"] == "reviewed" and d["reviews"] == []
    # each tick opens exactly its own act
    _share(member, clinician, sid, export=True)
    calls = _every_shared_call(clinician, sid)
    assert calls["export"].status_code == 200 and ANSWER in calls["export"].text
    assert calls["note"].status_code == 403 and calls["close"].status_code == 403


def test_owner_cannot_be_their_own_recipient_and_members_cannot_be_named(
        member, other, clinician, harness):
    sid = _session(clinician, harness)      # a clinician's own interview
    own_code = _code(clinician)
    r = clinician.post(f"/api/interview/sessions/{sid}/allows",
                       json={"code": own_code})
    assert r.status_code == 404
    # a member has no sharing code to hand out
    assert other.post("/api/interview/sharing/code").status_code == 403
    assert other.get("/api/interview/sharing/code").status_code == 403
    assert other.get("/api/interview/shared").status_code == 403


# ================================================= stopping: at once, for good
def test_revoked_allow_stops_access_at_once(member, clinician, harness):
    sid = _session(member, harness)
    allow = _share(member, clinician, sid, export=True, annotate=True, close=True)
    assert clinician.get(f"/api/interview/sessions/{sid}").status_code == 200
    d = _d(member.post(f"/api/interview/allows/{allow['id']}/revoke"))
    assert d["allow"]["status"] == "revoked"
    _assert_shut(clinician, sid)
    assert _d(clinician.get("/api/interview/shared"))["shared"] == []
    # stopping twice is harmless; one audit row for the one real stop
    _d(member.post(f"/api/interview/allows/{allow['id']}/revoke"))
    acts = [e["action"] for e in _rows(member.user["id"])]
    assert acts.count("interview.share_revoke") == 1


def test_expired_allow_stops_access_at_once(member, clinician, harness,
                                            monkeypatch):
    sid = _session(member, harness)
    start = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(sharing, "now", lambda: start)
    allow = _share(member, clinician, sid, days=7, export=True)
    assert allow["expires"] == "2026-03-08T12:00:00+00:00"
    last = start + timedelta(days=7) - timedelta(seconds=1)
    monkeypatch.setattr(sharing, "now", lambda: last)
    assert clinician.get(f"/api/interview/sessions/{sid}").status_code == 200
    monkeypatch.setattr(sharing, "now", lambda: start + timedelta(days=7))
    _assert_shut(clinician, sid)
    assert _d(clinician.get("/api/interview/shared"))["shared"] == []
    mine = _overview(member)["allows"]
    assert [g["status"] for g in mine] == ["expired"]


def test_revoke_during_an_export_stops_the_export(member, clinician, harness,
                                                  monkeypatch):
    """The file is being put together when the owner stops sharing: no file
    leaves, and no export is recorded for a file that was not handed over."""
    sid = _session(member, harness)
    allow = _share(member, clinician, sid, export=True)
    real = engine.build_transcript_txt
    built = []

    def slow_build(sess, turns, reviews):
        data = real(sess, turns, reviews)
        built.append(len(data))
        sharing.revoke_allow(db_mod.get_db(), owner_id=member.user["id"],
                             allow_id=allow["id"])
        return data

    monkeypatch.setattr(engine, "build_transcript_txt", slow_build)
    r = clinician.get(f"/api/interview/sessions/{sid}/export?format=txt")
    assert built, "the export was under way when the allow was stopped"
    assert r.status_code == 404
    assert ANSWER not in r.text and "attachment" not in r.headers.get(
        "content-disposition", "")
    assert _look_rows(member.user["id"]) == []


def test_expiry_during_an_export_stops_the_export(member, clinician, harness,
                                                  monkeypatch):
    sid = _session(member, harness)
    start = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
    clock = {"now": start}
    monkeypatch.setattr(sharing, "now", lambda: clock["now"])
    _share(member, clinician, sid, days=1, export=True)
    real = engine.build_transcript_json

    def slow_build(sess, turns, reviews):
        clock["now"] = start + timedelta(days=1, seconds=1)
        return real(sess, turns, reviews)

    monkeypatch.setattr(engine, "build_transcript_json", slow_build)
    r = clinician.get(f"/api/interview/sessions/{sid}/export?format=json")
    assert r.status_code == 404 and ANSWER not in r.text
    assert _look_rows(member.user["id"]) == []


def test_revoke_during_a_read_stops_the_read(member, clinician, harness,
                                             monkeypatch):
    sid = _session(member, harness)
    allow = _share(member, clinician, sid)
    real = engine.Store.transcript

    def slow_transcript(self, session_id):
        out = real(self, session_id)
        if self.uid == member.user["id"] and db_mod.get_db() is self.con:
            sharing.revoke_allow(self.con, owner_id=member.user["id"],
                                 allow_id=allow["id"])
        return out

    monkeypatch.setattr(engine.Store, "transcript", slow_transcript)
    r = clinician.get(f"/api/interview/sessions/{sid}")
    assert r.status_code == 404 and ANSWER not in r.text
    assert _look_rows(member.user["id"]) == []


def test_withdrawing_the_consent_ends_every_allow(
        member, clinician, clinician2, harness):
    a = _session(member, harness)
    b = _session(member, harness, topic="symptom timeline")
    _share(member, clinician, a, export=True, annotate=True, close=True)
    _share(member, clinician2, b, export=True)
    uid = member.user["id"]
    consent_mod.set_consent(uid, "share_clinician", False, actor_id=uid)
    _assert_shut(clinician, a)
    _assert_shut(clinician2, b)
    for ac in (clinician, clinician2):
        assert _d(ac.get("/api/interview/shared"))["shared"] == []
    assert {g["status"] for g in _overview(member)["allows"]} == {"consent_off"}
    # turning the consent on again does NOT bring an old allow back
    consent_mod.set_consent(uid, "share_clinician", True, actor_id=uid)
    _assert_shut(clinician, a)
    _assert_shut(clinician2, b)
    assert {g["status"] for g in _overview(member)["allows"]} == {"consent_off"}
    # a new allow, made under the new consent, works
    _share(member, clinician, a)
    assert clinician.get(f"/api/interview/sessions/{a}").status_code == 200
    _assert_shut(clinician2, b)
    # and the old ones still say why they ended
    assert sorted(g["status"] for g in _overview(member)["allows"]) == \
        ["active", "consent_off", "consent_off"]


def test_consent_is_the_precondition_for_any_allow(member, clinician, harness):
    sid = _session(member, harness)
    code = _code(clinician)
    uid = member.user["id"]
    consent_mod.set_consent(uid, "share_clinician", False, actor_id=uid)
    for r in (member.post("/api/interview/sharing/lookup", json={"code": code}),
              member.post(f"/api/interview/sessions/{sid}/allows",
                          json={"code": code})):
        assert r.status_code == 409
        assert r.json()["error"] == {"code": "consent_required",
                                     "message": "share_clinician"}
    assert _overview(member)["allows"] == []
    assert _overview(member)["consent"] is False


def test_stopping_needs_no_consent(member, clinician, harness):
    sid = _session(member, harness)
    allow = _share(member, clinician, sid)
    uid = member.user["id"]
    consent_mod.set_consent(uid, "share_clinician", False, actor_id=uid)
    consent_mod.set_consent(uid, "store", False, actor_id=uid)
    r = member.post(f"/api/interview/allows/{allow['id']}/revoke")
    assert r.status_code == 200


def test_account_that_loses_the_role_or_is_disabled_loses_access(
        member, clinician, clinician2, harness):
    sid = _session(member, harness)
    _share(member, clinician, sid)
    _share(member, clinician2, sid)
    con = db_mod.get_db()
    with db_mod.tx(con):
        con.execute("UPDATE users SET role='member' WHERE id=?",
                    (clinician.user["id"],))
        con.execute("UPDATE users SET disabled=1 WHERE id=?",
                    (clinician2.user["id"],))
    assert clinician.get(f"/api/interview/sessions/{sid}").status_code == 404
    assert sharing.live_allow(con, session_id=sid,
                              recipient_id=clinician2.user["id"]) is None
    allows = _overview(member)["allows"]
    assert {g["status"] for g in allows} == {"person_unavailable"}
    # on hold, not over: the owner can still stop it, and the stop is recorded
    d = _d(member.post(f"/api/interview/allows/{allows[0]['id']}/revoke"))
    assert d["allow"]["status"] == "revoked"
    acts = [e["action"] for e in _rows(member.user["id"])]
    assert acts.count("interview.share_revoke") == 1
    # the other one comes back with the account, and only until it runs out
    with db_mod.tx(con):
        con.execute("UPDATE users SET role='clinician', disabled=0 WHERE id IN (?,?)",
                    (clinician.user["id"], clinician2.user["id"]))
    back = [ac for ac in (clinician, clinician2)
            if ac.get(f"/api/interview/sessions/{sid}").status_code == 200]
    assert len(back) == 1


def test_only_the_owner_can_stop_or_see_a_allow(member, other, clinician,
                                                admin, harness):
    sid = _session(member, harness)
    allow = _share(member, clinician, sid)
    for ac in (other, clinician, admin):
        r = ac.post(f"/api/interview/allows/{allow['id']}/revoke")
        assert r.status_code == 404
        assert _overview(ac)["allows"] == [] and _overview(ac)["looks"] == []
    assert clinician.get(f"/api/interview/sessions/{sid}").status_code == 200
    # and nobody can share an interview that is not theirs
    r = other.post(f"/api/interview/sessions/{sid}/allows",
                   json={"code": _code(clinician)})
    assert r.status_code == 404


# ================================================ every look, under the owner
def test_every_permitted_look_is_in_the_members_history(
        member, clinician, harness):
    sid = _session(member, harness)
    _share(member, clinician, sid, export=True, annotate=True, close=True)
    for name, r in _every_shared_call(clinician, sid).items():
        assert r.status_code == 200, (name, r.text)
    owner, recipient = member.user["id"], clinician.user["id"]

    # 1. the audit log: member = subject, recipient = actor, one row per look
    rows = list(reversed(_look_rows(owner)))
    assert [e["action"] for e in rows] == [
        "interview.shared_read", "interview.shared_export",
        "interview.shared_note", "interview.shared_close"]
    for e in rows:
        assert e["subject_user_id"] == owner and e["actor_id"] == recipient
        assert e["target_type"] == "interview" and e["target_id"] == sid
        assert e["meta"]["session"] == sid and e["meta"]["allow"]
    assert rows[0]["meta"]["turns"] == 2 and rows[0]["meta"]["notes"] == 0
    assert rows[1]["meta"]["format"] == "txt" and rows[1]["meta"]["turns"] == 2
    # nothing is filed under the recipient instead
    assert [e for e in _rows(recipient) if e["action"] in LOOKS] == []
    assert audit_mod.verify_chain().ok

    # 2. codes and counts only, no content
    for e in rows:
        assert set(e["meta"]) <= {"session", "allow", "turns", "notes", "format"}
        assert re.fullmatch(r"[0-9a-f]{16}", e["meta"]["allow"])
        assert all(isinstance(e["meta"][k], int) for k in ("turns", "notes")
                   if k in e["meta"])
        assert e["meta"].get("format", "txt") in ("json", "txt")
    with pytest.raises(ValueError):
        sharing.record_look(db_mod.get_db(),
                            {"id": "g", "session_id": sid, "owner_id": owner,
                             "recipient_id": recipient}, "read",
                            counts={"topic": "synthetic"})
    blob = json.dumps(_rows(owner))
    for secret in (ANSWER, TOPIC, "Synthetic note.", "What brings you in"):
        assert secret not in blob
    for e in _rows(owner):
        if e["action"].startswith("interview."):
            for v in (e["meta"] or {}).values():
                assert isinstance(v, (bool, int)) or re.fullmatch(
                    r"[A-Za-z0-9_.:\-]{1,64}", v)

    # 3. the member sees it in the product: who, what, when
    looks = _overview(member)["looks"]
    assert [look["what"] for look in looks] == ["close", "annotate", "export", "read"]
    for look in looks:
        assert look["who"] == clinician.user["display_name"]
        assert look["when"] and look["session_id"] == sid
        assert look["topic"] == TOPIC
    # the list IS the audit rows: same rows, same order
    assert [look["seq"] for look in looks] == [e["seq"] for e in _look_rows(owner)]
    # the recipient's own page does not get the member's list
    assert _overview(clinician)["looks"] == []
    # the member's timeline says who added the note and who closed it
    titles = [e["title"] for e in timeline_mod.list(owner, limit=50)]
    assert any(clinician.user["display_name"] in t and "note" in t for t in titles)


def test_each_read_is_its_own_look(member, clinician, harness):
    sid = _session(member, harness)
    _share(member, clinician, sid)
    for _ in range(3):
        assert clinician.get(f"/api/interview/sessions/{sid}").status_code == 200
    assert len(_look_rows(member.user["id"])) == 3
    # the list of what is shared shows no interview content and is not a look
    listing = clinician.get("/api/interview/shared")
    assert TOPIC not in listing.text and ANSWER not in listing.text
    assert _d(listing)["shared"][0]["member"]["name"] == member.user["display_name"]
    assert len(_look_rows(member.user["id"])) == 3


def test_a_look_that_cannot_be_recorded_does_not_happen(
        member, clinician, harness, monkeypatch):
    sid = _session(member, harness)
    _share(member, clinician, sid, export=True, annotate=True, close=True)

    def refuse(*a, **kw):
        raise RuntimeError("synthetic audit failure")

    monkeypatch.setattr(sharing, "record_look", refuse)
    for name, r in _every_shared_call(clinician, sid).items():
        assert r.status_code == 500, name
        assert ANSWER not in r.text and TOPIC not in r.text
    monkeypatch.undo()
    d = _d(member.get(f"/api/interview/sessions/{sid}"))
    assert d["session"]["status"] == "reviewed" and d["reviews"] == []
    assert _look_rows(member.user["id"]) == []


def test_a_allow_that_cannot_be_recorded_is_not_made(member, clinician,
                                                     harness, monkeypatch):
    sid = _session(member, harness)
    code = _code(clinician)
    real = audit_mod.record

    def refuse(actor, action, **kw):
        if action == "interview.share_allow":
            raise RuntimeError("synthetic audit failure")
        return real(actor, action, **kw)

    monkeypatch.setattr(audit_mod, "record", refuse)
    r = member.post(f"/api/interview/sessions/{sid}/allows", json={"code": code})
    assert r.status_code == 500
    monkeypatch.undo()
    assert db_mod.get_db().execute(
        "SELECT COUNT(*) FROM interview_allows").fetchone()[0] == 0
    assert clinician.get(f"/api/interview/sessions/{sid}").status_code == 404
    assert "shared" not in [e["kind"] for e in
                            timeline_mod.list(member.user["id"], limit=50)]


def test_owner_acts_are_recorded_too(member, clinician, harness):
    sid = _session(member, harness)
    allow = _share(member, clinician, sid, days=30, export=True)
    _d(member.post(f"/api/interview/allows/{allow['id']}/revoke"))
    rows = {e["action"]: e for e in _rows(member.user["id"])}
    made = rows["interview.share_allow"]
    assert made["actor_id"] == made["subject_user_id"] == member.user["id"]
    assert made["meta"] == {"session": sid, "allow": allow["id"],
                            "recipient": clinician.user["id"], "days": 30,
                            "export": True, "annotate": False, "close": False}
    assert rows["interview.share_revoke"]["meta"] == {"session": sid,
                                                      "allow": allow["id"]}
    kinds = [e["kind"] for e in timeline_mod.list(member.user["id"], limit=50)]
    assert "shared" in kinds


# ======================================================== making a allow
def test_allow_shape_default_and_maximum_duration(member, clinician, harness,
                                                  monkeypatch):
    sid = _session(member, harness)
    start = datetime(2026, 3, 1, 9, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(sharing, "now", lambda: start)
    allow = _share(member, clinician, sid)
    assert allow["days"] == sharing.DEFAULT_DAYS == 14
    assert allow["created"] == "2026-03-01T09:30:00+00:00"
    assert allow["expires"] == "2026-03-15T09:30:00+00:00"
    assert allow["allows"] == {"read": True, "export": False,
                               "annotate": False, "close": False}
    assert allow["status"] == "active"
    assert allow["person"] == {"name": clinician.user["display_name"]}
    assert "recipient_id" not in allow and "owner_id" not in allow
    limits = _overview(member)["limits"]
    assert limits == {"default_days": 14, "max_days": 90,
                      "choices": [1, 7, 14, 30, 90]}
    code = _code(clinician)
    path = f"/api/interview/sessions/{sid}/allows"
    assert _d(member.post(path, json={"code": code, "days": 90}))["allow"][
        "expires"] == "2026-05-30T09:30:00+00:00"
    for bad in (0, 91, -1, "7", 7.5, True):
        assert member.post(path, json={"code": code, "days": bad}).status_code == 400, bad
    for bad in ({"read": False}, {"export": "yes"}, {"delete": True}, [], "all"):
        assert member.post(path, json={"code": code, "allow": bad}).status_code == 400, bad


def test_sharing_again_with_the_same_person_replaces_the_allow(
        member, clinician, harness):
    sid = _session(member, harness)
    first = _share(member, clinician, sid, export=True)
    second = _share(member, clinician, sid)          # read only this time
    by_id = {g["id"]: g for g in _overview(member)["allows"]}
    assert by_id[first["id"]]["status"] == "replaced"
    assert by_id[second["id"]]["status"] == "active"
    assert clinician.get(
        f"/api/interview/sessions/{sid}/export").status_code == 403
    assert len(_d(clinician.get("/api/interview/shared"))["shared"]) == 1


def test_at_most_five_people_per_interview(member, harness):
    sid = _session(member, harness)
    for _ in range(sharing.MAX_LIVE_PER_SESSION):
        _share(member, harness.login("clinician"), sid)
    extra = harness.login("clinician")
    r = member.post(f"/api/interview/sessions/{sid}/allows",
                    json={"code": _code(extra)})
    assert r.status_code == 400
    assert extra.get(f"/api/interview/sessions/{sid}").status_code == 404


# ====================================================== the sharing code
def test_code_names_the_person_without_listing_accounts(
        member, clinician, clinician2, harness):
    code = _code(clinician)
    assert re.fullmatch(r"[A-HJKMNP-TV-Z2-9]{4}(-[A-HJKMNP-TV-Z2-9]{4}){2}", code)
    assert _d(clinician.get("/api/interview/sharing/code"))["code"] == code
    assert _d(clinician2.get("/api/interview/sharing/code"))["code"] is None
    look = lambda c: member.post("/api/interview/sharing/lookup", json={"code": c})
    assert _d(look(code)) == {"person": {"name": clinician.user["display_name"]}}
    assert _d(look(code.replace("-", " ").lower()))["person"]["name"]
    # a well-formed code nobody has: one answer, whatever the reason
    miss = look("ABCD-EFGH-JKMN")
    assert miss.status_code == 404
    # the code is not stored in the clear
    con = db_mod.get_db()
    row = con.execute("SELECT * FROM interview_share_codes").fetchone()
    plain = code.replace("-", "")
    assert plain.encode() not in bytes(row["code_enc"])
    assert plain not in row["code_tag"] and len(row["code_tag"]) == 64
    # a replaced code stops working at once; what was shared stays shared
    sid = _session(member, harness)
    _share(member, clinician, sid)
    new = _code(clinician)
    assert new != code
    assert look(code).status_code == 404 and look(code).json() == miss.json()
    assert clinician.get(f"/api/interview/sessions/{sid}").status_code == 200
    # the code of an account that can no longer be named: the same 404
    with db_mod.tx(con):
        con.execute("UPDATE users SET role='member' WHERE id=?",
                    (clinician.user["id"],))
    assert look(new).status_code == 404 and look(new).json() == miss.json()
    for bad in ("", "ABCD", "ABCD-EFGH-JKM0", 12, None):
        assert look(bad).status_code == 400, bad


def test_wrong_codes_are_limited(member, clinician, harness):
    code = _code(clinician)
    look = lambda c: member.post("/api/interview/sharing/lookup", json={"code": c})
    for _ in range(sharing.LOOKUP_TRIES):
        assert look("ABCD-EFGH-JKMN").status_code == 404
    r = look(code)                          # even the right code now waits
    assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"
    sid = _session(member, harness)
    r = member.post(f"/api/interview/sessions/{sid}/allows", json={"code": code})
    assert r.status_code == 429
    # someone else's tries are their own
    other = harness.login("member")
    assert other.post("/api/interview/sharing/lookup",
                      json={"code": code}).status_code == 200


# =============================================== existing data (migration)
def _old_rule_harness(monkeypatch):
    """A database as the previous release left it: interview steps 1..5."""
    monkeypatch.setitem(db_mod._REGISTRY, "interview", list(engine.MIGRATIONS))
    return make_harness(lanes=[dataclasses.replace(
        LANE, migrations=list(engine.MIGRATIONS))])


def test_migration_ends_implicit_access_and_tells_the_member(monkeypatch):
    h = _old_rule_harness(monkeypatch)
    try:
        con = db_mod.get_db()
        tables = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert "interview_allows" not in tables
        shared_old = h.login("member")                 # consent on + interview
        no_interview = h.login("member")               # consent on, nothing
        never_shared = h.login("member", consents=("store", "ai_processing"))
        clin, adm = h.login("clinician"), h.login("admin")
        from balm.core.crypto import keyring
        sids = {}
        for ac in (shared_old, never_shared):
            store = engine.Store(ac.user["id"], con, keyring.for_user(ac.user["id"]))
            sid = store.create(TOPIC)["id"]
            store.ask(sid, "Synthetic question?", "static", None)
            store.answer_pending(sid, ANSWER)
            store.finish(sid, "manual")
            sids[ac.user["id"]] = sid

        # the new release starts: steps 6.. run on a database with rows
        db_mod.register_migrations("interview", sharing.MIGRATIONS)
        db_mod.run_migrations()
        db_mod.run_migrations()                        # and again: no change

        assert con.execute("SELECT COUNT(*) FROM interview_allows").fetchone()[0] == 0
        told = [r[0] for r in con.execute(
            "SELECT user_id FROM interview_share_notice")]
        assert told == [shared_old.user["id"]]
        # nobody reads anything on the strength of the old switch
        for ac in (clin, adm):
            for sid in sids.values():
                _assert_shut(ac, sid)
        # the owner's own interview is untouched and still readable
        d = _d(shared_old.get(f"/api/interview/sessions/{sids[shared_old.user['id']]}"))
        assert d["turns"][0]["answer"] == ANSWER

        # told on the next visit: on the home card and on the page, once
        assert _overview(shared_old)["notice"] == {"kind": "named_person"}
        assert _overview(no_interview)["notice"] is None
        assert _overview(never_shared)["notice"] is None
        card = next(c for c in _d(shared_old.get("/api/home/cards"))["cards"]
                    if c["kind"] == "interview")
        assert card["badge"] == {"text": "sharing has changed", "tone": "hold"}
        assert _d(shared_old.post("/api/interview/sharing/notice/seen")) == {"notice": None}
        assert _overview(shared_old)["notice"] is None
        card = next(c for c in _d(shared_old.get("/api/home/cards"))["cards"]
                    if c["kind"] == "interview")
        # ERRATA E41: finished but shared with nobody is not awaiting review
        assert card.get("badge") is None
        # and sharing by name works on the migrated database
        _share(shared_old, clin, sids[shared_old.user["id"]])
        assert clin.get(
            f"/api/interview/sessions/{sids[shared_old.user['id']]}").status_code == 200
        card = next(c for c in _d(shared_old.get("/api/home/cards"))["cards"]
                    if c["kind"] == "interview")
        assert card["badge"] == {"text": "awaiting review", "tone": "hold"}
    finally:
        h.close()


def test_migrations_are_append_only():
    """Steps 1..5 are on production: their text never changes; new steps
    only ever go on the end."""
    shipped = {
        1: "21305d32", 2: "9be1f7cc", 3: "7ca5c9ed", 4: "c1ced3e9", 5: "a82ab0f6",
    }
    steps = list(LANE.migrations)
    versions = [v for v, _sql in steps]
    assert versions == sorted(set(versions)) == list(range(1, len(steps) + 1))
    got = {v: hashlib.sha256(sql.encode()).hexdigest()[:8]
           for v, sql in steps if v in shipped}
    assert got == shipped
    assert steps[:5] == list(engine.MIGRATIONS)


def test_account_deletion_takes_the_persons_own_sharing_rows(
        member, other, clinician, harness):
    sid = _session(member, harness)
    theirs = _session(other, harness)
    _share(member, clinician, sid)
    _share(other, clinician, theirs)
    for s_id in (sid, theirs):
        assert clinician.get(f"/api/interview/sessions/{s_id}").status_code == 200
    con = db_mod.get_db()
    LANE.on_user_delete(member.user["id"])
    LANE.on_user_delete(clinician.user["id"])
    for table in ("interview_allows", "interview_looks"):
        assert con.execute(f"SELECT COUNT(*) FROM {table} WHERE owner_id=?",
                           (member.user["id"],)).fetchone()[0] == 0, table
    assert con.execute("SELECT COUNT(*) FROM interview_share_codes WHERE user_id=?",
                       (clinician.user["id"],)).fetchone()[0] == 0
    # the other member's record of having shared, and of who looked, stays
    for table in ("interview_allows", "interview_looks"):
        assert con.execute(f"SELECT COUNT(*) FROM {table} WHERE owner_id=?",
                           (other.user["id"],)).fetchone()[0] == 1, table


# ================================================================ structure
PARAM_VALUES = ("session_id", "allow_id")


def _fill(path: str, values: dict) -> str:
    names = re.findall(r"{(\w+)}", path)
    unknown = [n for n in names if n not in values]
    assert not unknown, (
        f"route {path!r} takes {unknown}: teach this test what another "
        "person's id looks like for it, so the route is covered")
    for n in names:
        path = path.replace("{" + n + "}", values[n])
    return path


def test_no_route_gives_another_persons_interview_to_an_id_holder(
        member, other, clinician, clinician2, admin, harness):
    """Every route of the lane that takes an id, called with a REAL id of the
    member's by everyone who should get nothing: another member, a clinician
    and an admin with no allow, and a clinician whose allow is for a
    different interview of the same member. A route added later is swept up
    here automatically."""
    sid = _session(member, harness)
    elsewhere = _session(member, harness, topic="symptom timeline")
    allow = _share(member, clinician, sid, export=True, annotate=True, close=True)
    _share(member, clinician2, elsewhere, export=True, annotate=True, close=True)
    values = {"session_id": sid, "allow_id": allow["id"]}
    bodies = {
        "sessions/{session_id}/turn": {"answer": "synthetic"},
        "sessions/{session_id}/case": {"case_ref": "case-1"},
        "sessions/{session_id}/review": {"note": "synthetic"},
        "sessions/{session_id}/allows": {"code": _code(admin)},
    }
    order = {"member": 0, "clinician": 1, "admin": 2}
    swept = 0
    for route in LANE.routes:
        if "{" not in route.path:
            continue
        url = "/api/interview/" + _fill(route.path, values)
        for ac in (other, clinician2, admin):
            if route.method == "GET":
                r = ac.get(url)
            else:
                r = ac.post(url, json=bodies.get(route.path, {}))
            floor_refuses = order[ac.user["role"]] < order[route.role]
            want = 403 if floor_refuses else 404
            assert r.status_code == want, (route.method, route.path,
                                           ac.user["role"], r.status_code, r.text)
            assert ANSWER not in r.text and TOPIC not in r.text
            swept += 1
    assert swept >= 24
    # nothing above was a look, and nothing changed for the owner
    assert _look_rows(member.user["id"]) == []
    assert _d(member.get(f"/api/interview/sessions/{sid}"))["session"]["status"] == "reviewed"
    assert {g["status"] for g in _overview(member)["allows"]} == {"active"}
    # lists that take no id hold only the caller's own things
    for ac in (other, clinician2, admin):
        assert _d(ac.get("/api/interview/sessions"))["count"] == 0
    assert _d(admin.get("/api/interview/shared"))["shared"] == []


def _functions(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _calls(fn, attr=None, name=None):
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if attr and isinstance(f, ast.Attribute) and f.attr == attr:
            yield node
        if name and isinstance(f, ast.Name) and f.id == name:
            yield node


def test_another_persons_key_is_reachable_only_through_the_allow_gate():
    """Structure, not examples: in this lane another person's data key is
    taken in ONE function, that function is fed only by the allow gate, a
    role never decides anything in a handler, and no query finds a session
    by its id alone."""
    sources = {p.name: p.read_text(encoding="utf-8")
               for p in sorted(LANE_DIR.glob("*.py"))}
    trees = {name: ast.parse(src) for name, src in sources.items()}

    key_users = {(name, fn.name) for name, tree in trees.items()
                 for fn in _functions(tree) if any(_calls(fn, attr="for_user"))}
    assert key_users == {("routes.py", "_allowed_store")}

    routes = trees["routes.py"]
    store_makers = {fn.name for fn in _functions(routes)
                    if any(_calls(fn, attr="Store"))}
    assert store_makers == {"_store", "_allowed_store"}
    for fn in _functions(routes):
        if fn.name != "_allowed_store" and any(_calls(fn, name="_allowed_store")):
            assert any(_calls(fn, name="_gate")), (
                f"{fn.name} opens an owner's store without the allow gate")
        if any(_calls(fn, attr="record_look")):
            assert any(_calls(fn, name="_gate")), fn.name

    # a role is a floor on a Route, never a reason inside a handler
    for node in ast.walk(routes):
        assert not (isinstance(node, ast.Attribute) and node.attr == "role"), \
            "a handler must not decide by role"
        assert not (isinstance(node, ast.Name) and node.id == "role_at_least")

    # every statement that reads or changes interview rows names their owner
    checked = 0
    for name, tree in trees.items():
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "execute" and node.args):
                continue
            sql = _sql_text(node.args[0])
            if not re.match(r"\s*(SELECT|UPDATE|DELETE)\b", sql):
                continue
            if re.search(r"\binterview_(sessions|turns|reviews|allows|looks)\b", sql):
                checked += 1
                assert re.search(r"\b(user_id|owner_id|recipient_id)\s*(=|!=)", sql), \
                    (name, " ".join(sql.split())[:140])
    assert checked >= 20


def _sql_text(node) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value for v in node.values
                       if isinstance(v, ast.Constant) and isinstance(v.value, str))
    if isinstance(node, ast.BinOp):
        return _sql_text(node.left) + _sql_text(node.right)
    return ""


def test_allow_gate_starts_from_the_callers_own_rows(member, clinician, harness):
    """live_allow never answers for an id alone or for somebody else."""
    sid = _session(member, harness)
    _share(member, clinician, sid)
    con = db_mod.get_db()
    assert sharing.live_allow(con, session_id=sid,
                              recipient_id=clinician.user["id"])["session_id"] == sid
    for who in (member.user["id"], "", None, "u_0000000000000000", "%"):
        assert sharing.live_allow(con, session_id=sid, recipient_id=who) is None
    for bad_sid in ("", None, "%", "0123456789abcdef"):
        assert sharing.live_allow(con, session_id=bad_sid,
                                  recipient_id=clinician.user["id"]) is None
