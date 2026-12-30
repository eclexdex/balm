"""ONB-FLOW: the first-login onboarding state machine (the spine).

art -> consult -> tune -> done; server-owned (users.onboarding_state, core
migration v4); forward-only, skippable, resume-safe; audit onboard.advance /
onboard.skip; login/enroll + session payloads carry onboarding_state; sibling
onboarding lanes mount under /api/onboard/ through a namespace guard.

Each stage has screens (welcome | consent, questions | record, setup). The
screen and what the person typed are saved per user, so leaving and coming
back resumes; the saved row goes when onboarding ends and with the account.
"""
from __future__ import annotations

import importlib.abc
import importlib.machinery
import shutil
import sqlite3
import sys
import threading
import time
import types

import pytest

from balm.core import audit as audit_mod
from balm.core import auth as auth_mod
from balm.core import db as db_mod
from balm.core import onboard_flow as flow
from balm.core import totp as totp_mod
from balm.core.lanes import Route
from balm.core.web import ok
from balm.testing import make_harness

PW = "correct-horse-battery-9"
STATES = ["art", "consult", "tune", "done"]
# written out by hand (NOT derived from flow.NEXT) so a mutated machine fails
VALID_STEPS = {("art", "consult"), ("consult", "tune"), ("tune", "done")}
NEXT_OF = {"art": "consult", "consult": "tune", "tune": "done", "done": None}
VOICE, TUNE = "balm.core.onboard_voice", "balm.core.onboard_tune"


# ------------------------------------------------------------------ helpers
def set_state(uid: str, state: str) -> None:
    """Test seeding only — product writes go through onboard_flow."""
    con = db_mod.get_db()
    with db_mod.tx(con):
        con.execute("UPDATE users SET onboarding_state=? WHERE id=?",
                    (state, uid))


def stored(uid: str) -> str:
    return db_mod.get_db().execute(
        "SELECT onboarding_state FROM users WHERE id=?", (uid,)
    ).fetchone()[0]


def onboard_events(uid: str) -> list[dict]:
    evs = reversed(audit_mod.for_subject(uid, limit=1000))  # oldest first
    return [e for e in evs if e["action"].startswith("onboard.")]


def payload(state: str, **extra) -> dict:
    return {"state": state, "next": NEXT_OF[state],
            "skippable": state != "done", "steps": STATES, **extra}


# written out by hand (NOT derived from flow.STEPS) so a mutated flow fails
SCREENS = {"art": ["welcome"], "consult": ["consent", "questions"],
           "tune": ["record", "setup"], "done": []}
FLOW = [{"stage": "art", "steps": ["welcome"]},
        {"stage": "consult", "steps": ["consent", "questions"]},
        {"stage": "tune", "steps": ["record", "setup"]}]


def state_payload(state: str, step: str | None = None, **extra) -> dict:
    """What GET /api/onboard/state returns: the stage plus the screen."""
    screens = SCREENS[state]
    if step is None and screens:
        step = screens[0]
    i = screens.index(step) if step in screens else -1
    return {**payload(state), "step": step,
            "step_next": screens[i + 1] if 0 <= i < len(screens) - 1 else None,
            "step_prev": screens[i - 1] if i > 0 else None,
            "flow": FLOW, **extra}


def progress_rows(uid: str) -> list:
    return db_mod.get_db().execute(
        "SELECT user_id, step, data_enc FROM onboard_flow_progress WHERE user_id=?",
        (uid,)).fetchall()


def anon_post(h, path, json):
    return h.client.post(path, json=json,
                         headers={"Origin": h.settings.public_origin})


def sid_from(r) -> str:
    for line in r.headers.get_list("set-cookie"):
        if line.startswith("__Host-balm_s=") and not line.startswith(
                "__Host-balm_s=;") and not line.startswith('__Host-balm_s="";'):
            return line.split("=", 1)[1].split(";", 1)[0]
    raise AssertionError(f"no session cookie in {r.headers.get_list('set-cookie')}")


def with_sid(sid: str, csrf: str | None = None, origin: str | None = None):
    h = {"Cookie": f"__Host-balm_s={sid}"}
    if csrf:
        h["X-BALM-CSRF"] = csrf
    if origin:
        h["Origin"] = origin
    return h


# ---------------------------------------------------------------- migration
def test_v4_backfills_existing_users_done_and_new_users_start_at_art(core, tmp_path):
    """Existing users (any role, enrolled or not) are NOT onboards: a pre-v4
    database migrates to 'done' for every row; accounts created afterwards
    default to 'art'; a second run_migrations changes nothing."""
    saved = db_mod._REGISTRY[""]
    try:
        db_mod._REGISTRY[""] = [s for s in saved if s[0] <= 3]  # pre-v4 tree
        pre = tmp_path / "pre"
        db_mod.open(str(pre / "balm.db"))
        con = db_mod.get_db()
        ts = db_mod.now_iso()
        with db_mod.tx(con):
            for uid, role, enrolled in (("u_m", "member", 1), ("u_a", "admin", 1),
                                        ("u_c", "clinician", 1), ("u_new", "member", 0)):
                con.execute(
                    "INSERT INTO users(id, email, display_name, role,"
                    " password_hash, totp_enrolled, created) VALUES(?,?,?,?,?,?,?)",
                    (uid, f"{uid}@example.test", uid, role, "x", enrolled, ts),
                )
        cols = [r["name"] for r in con.execute("PRAGMA table_info(users)")]
        assert "onboarding_state" not in cols  # really a pre-v4 schema
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        mig = tmp_path / "mig"
        mig.mkdir()
        shutil.copy(pre / "balm.db", mig / "balm.db")  # migrate a COPY

        db_mod._REGISTRY[""] = saved
        db_mod.open(str(mig / "balm.db"))  # runs v4
        con = db_mod.get_db()
        col = {r["name"]: r for r in con.execute("PRAGMA table_info(users)")}
        assert col["onboarding_state"]["type"] == "TEXT"
        assert col["onboarding_state"]["notnull"] == 1
        assert col["onboarding_state"]["dflt_value"] == "'art'"
        rows = dict(con.execute("SELECT id, onboarding_state FROM users"))
        assert rows == {"u_m": "done", "u_a": "done", "u_c": "done",
                        "u_new": "done"}
        assert {flow.get_state(u) for u in rows} == {"done"}
        assert con.execute(
            "SELECT COUNT(*) FROM schema_migrations WHERE prefix='' AND version=4"
        ).fetchone()[0] == 1

        fresh = auth_mod._create_user("fresh@example.test", "member", "Fresh", PW)
        assert fresh["onboarding_state"] == "art"
        assert flow.get_state(fresh["id"]) == "art"

        before = sorted(map(tuple, con.execute("SELECT id, onboarding_state FROM users")))
        db_mod.run_migrations()  # idempotent: no re-backfill of the new user
        after = sorted(map(tuple, con.execute("SELECT id, onboarding_state FROM users")))
        assert before == after
        assert dict(after)[fresh["id"]] == "art"
    finally:
        db_mod._REGISTRY[""] = saved


def test_lane_migrations_still_cannot_alter_or_backfill_users(core):
    """Why v4 is a CORE step: the QC-3 lane authorizer denies a lane's ALTER /
    UPDATE of users — and this lane did not widen it (CORE-FIX-D class)."""
    con = db_mod.get_db()
    with db_mod.tx(con):
        con.execute(
            "INSERT INTO users(id, email, display_name, role, password_hash,"
            " created) VALUES('u_auth','auth@example.test','A','member','x',?)",
            (db_mod.now_iso(),),
        )
    db_mod.register_migrations("onbx", [(1, "ALTER TABLE users ADD COLUMN onbx_flag TEXT;")])
    with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
        db_mod.run_migrations()
    db_mod._REGISTRY.pop("onbx", None)
    cols = [r["name"] for r in con.execute("PRAGMA table_info(users)")]
    assert "onbx_flag" not in cols

    db_mod.register_migrations("onby", [(1, "CREATE TABLE onby_t (id TEXT);"
                                            " UPDATE users SET onboarding_state='done';")])
    with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
        db_mod.run_migrations()
    db_mod._REGISTRY.pop("onby", None)
    assert stored("u_auth") == "art"  # the lane's backfill never ran
    assert con.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='onby_t'"
                       ).fetchone()[0] == 0  # whole step rolled back


# --------------------------------------------------------- transition matrix
@pytest.mark.parametrize("start", STATES)
@pytest.mark.parametrize("to", STATES)
def test_transition_matrix(harness, start, to):
    ac = harness.login("member")
    uid = ac.user["id"]
    assert stored(uid) == "art"  # every new account starts at art
    set_state(uid, start)
    r = ac.post("/api/onboard/advance", json={"to": to})
    events = onboard_events(uid)
    if (start, to) in VALID_STEPS:
        assert r.status_code == 200, r.text
        assert r.json()["data"] == payload(to, changed=True)
        assert stored(uid) == to
        assert len(events) == 1
        ev = events[0]
        assert ev["action"] == "onboard.advance"
        assert ev["meta"] == {"from": start, "to": to}
        assert ev["actor_id"] == uid and ev["subject_user_id"] == uid
    elif start == to:  # retried POST after a lost response: no-op
        assert r.status_code == 200, r.text
        assert r.json()["data"] == payload(start, changed=False)
        assert stored(uid) == start and events == []
    else:  # skipping ahead, going backwards, or leaving done
        assert r.status_code == 409, r.text
        err = r.json()["error"]
        assert err["code"] == "invalid_transition" and err["state"] == start
        assert stored(uid) == start and events == []


def test_fresh_member_state_payload(harness):
    ac = harness.login("member")
    r = ac.get("/api/onboard/state")
    assert r.status_code == 200, r.text
    assert r.json()["data"] == state_payload("art")


def test_full_walk_one_event_per_step_and_chain_verifies(harness):
    ac = harness.login("member")
    uid = ac.user["id"]
    for frm, to in (("art", "consult"), ("consult", "tune"), ("tune", "done")):
        assert ac.get("/api/onboard/state").json()["data"] == state_payload(frm)
        r = ac.post("/api/onboard/advance", json={"to": to})
        assert r.status_code == 200, r.text
        assert r.json()["data"] == payload(to, changed=True)
    assert ac.get("/api/onboard/state").json()["data"] == state_payload("done")
    assert [(e["action"], e["meta"]) for e in onboard_events(uid)] == [
        ("onboard.advance", {"from": "art", "to": "consult"}),
        ("onboard.advance", {"from": "consult", "to": "tune"}),
        ("onboard.advance", {"from": "tune", "to": "done"}),
    ]
    v = audit_mod.verify_chain()
    assert v.ok and v.first_bad_seq is None


# ------------------------------------------------------------------- skip
@pytest.mark.parametrize("start", ["art", "consult", "tune"])
def test_skip_is_permanent_across_sessions(harness, start):
    h = harness
    ac = h.login("member")
    uid, email = ac.user["id"], ac.user["email"]
    set_state(uid, start)
    r = ac.post("/api/onboard/skip")
    assert r.status_code == 200, r.text
    assert r.json()["data"] == payload("done", changed=True)
    assert [(e["action"], e["meta"]) for e in onboard_events(uid)] == [
        ("onboard.skip", {"from": start})]
    # idempotent: a second skip changes nothing and writes no event
    r = ac.post("/api/onboard/skip", json={})
    assert r.json()["data"] == payload("done", changed=False)
    # never backwards past done
    for target in ("art", "consult", "tune"):
        r = ac.post("/api/onboard/advance", json={"to": target})
        assert r.status_code == 409 and r.json()["error"]["state"] == "done"
    r = ac.post("/api/onboard/advance", json={"to": "done"})
    assert r.status_code == 200 and r.json()["data"]["changed"] is False
    assert len(onboard_events(uid)) == 1
    # a brand-new session for the same account still sees done
    ac2 = h.login("member", email=email)
    assert ac2.sid != ac.sid
    assert ac2.get("/api/onboard/state").json()["data"] == state_payload("done")
    assert ac2.get("/api/auth/session").json()["data"]["onboarding_state"] == "done"
    assert stored(uid) == "done"


# ------------------------------------------------- resume after logout
def test_resume_after_logout_state_survives_and_sid_rotates(harness):
    """Real invite -> E6 enroll (/api/auth/totp) -> advance -> logout ->
    password+TOTP login again: the state survives, the sid rotates, and every
    session-establishing response (enroll, TOTP, recovery code) carries
    onboarding_state."""
    h = harness
    admin = h.login("admin")
    email = "resume@example.test"
    r = admin.post("/api/admin/invites",
                   json={"email": email, "role": "member", "display_name": "Re"})
    token = r.json()["data"]["link"].rsplit("/", 1)[1]
    r = anon_post(h, "/api/auth/invite/accept",
                  {"token": token, "password": PW, "display_name": "Re"})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    secret = d["secret"]
    r = anon_post(h, "/api/auth/totp",
                  {"challenge": d["challenge"],
                   "code": totp_mod.totp_at(secret, int(time.time()))})
    assert r.status_code == 200, r.text
    enrolled = r.json()["data"]
    assert enrolled["onboarding_state"] == "art"  # enroll completion field
    assert len(enrolled["recovery_codes"]) == 10
    sid1, csrf1 = sid_from(r), enrolled["csrf"]
    origin = h.settings.public_origin

    r = h.client.post("/api/onboard/advance", json={"to": "consult"},
                      headers=with_sid(sid1, csrf1, origin))
    assert r.status_code == 200 and r.json()["data"]["state"] == "consult"
    r = h.client.get("/api/auth/session", headers=with_sid(sid1))
    assert r.json()["data"]["onboarding_state"] == "consult"

    r = h.client.post("/api/auth/logout", headers=with_sid(sid1, csrf1, origin))
    assert r.status_code == 200
    assert h.client.get("/api/auth/session", headers=with_sid(sid1)).status_code == 401
    assert h.client.get("/api/onboard/state", headers=with_sid(sid1)).status_code == 401

    r = anon_post(h, "/api/auth/login", {"email": email, "password": PW})
    ch = r.json()["data"]["challenge"]
    nxt = totp_mod.totp_at(secret, (int(time.time()) // 30 + 1) * 30)
    r = anon_post(h, "/api/auth/totp", {"challenge": ch, "code": nxt})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["onboarding_state"] == "consult"  # resumed
    sid2, csrf2 = sid_from(r), r.json()["data"]["csrf"]
    assert sid2 != sid1 and csrf2 != csrf1  # sid rotated
    assert h.client.get("/api/auth/session",
                        headers=with_sid(sid2)).json()["data"]["onboarding_state"] == "consult"
    assert h.client.get("/api/onboard/state",
                        headers=with_sid(sid2)).json()["data"] == state_payload("consult")
    r = h.client.post("/api/onboard/advance", json={"to": "tune"},
                      headers=with_sid(sid2, csrf2, origin))
    assert r.status_code == 200 and r.json()["data"]["state"] == "tune"

    # recovery-code login is the third session path through _establish_session
    r = anon_post(h, "/api/auth/login", {"email": email, "password": PW})
    r = anon_post(h, "/api/auth/totp", {"challenge": r.json()["data"]["challenge"],
                                        "code": enrolled["recovery_codes"][0]})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["onboarding_state"] == "tune"
    assert sid_from(r) not in (sid1, sid2)
    uid = auth_mod.user_by_email(email)["id"]
    assert [e["meta"] for e in onboard_events(uid)] == [
        {"from": "art", "to": "consult"}, {"from": "consult", "to": "tune"}]


# ------------------------------------------------------------ role gate
def test_clinician_is_not_onboarded(harness):
    ac = harness.login("clinician")
    uid = ac.user["id"]
    assert ac.get("/api/onboard/state").json()["data"] == state_payload("done")
    assert ac.get("/api/auth/session").json()["data"]["onboarding_state"] == "done"
    r = ac.post("/api/onboard/advance", json={"to": "consult"})
    assert r.status_code == 409 and r.json()["error"]["state"] == "done"
    r = ac.post("/api/onboard/skip")
    assert r.json()["data"] == payload("done", changed=False)
    assert onboard_events(uid) == []
    assert stored(uid) == "art"  # read-time role gate: no write happened


def test_admin_walks_onboarding(harness):
    ac = harness.login("admin")
    assert ac.get("/api/onboard/state").json()["data"] == state_payload("art")
    r = ac.post("/api/onboard/advance", json={"to": "consult"})
    assert r.status_code == 200 and r.json()["data"]["state"] == "consult"


def test_session_payload_tracks_state(harness):
    ac = harness.login("member")

    def sess():
        return ac.get("/api/auth/session").json()["data"]["onboarding_state"]

    assert sess() == "art"
    ac.post("/api/onboard/advance", json={"to": "consult"})
    assert sess() == "consult"
    ac.post("/api/onboard/skip")
    assert sess() == "done"


def test_home_shell_still_served_mid_onboarding(harness):
    """Shell gating is client-side: /home serves normally at any state."""
    ac = harness.login("member")
    assert ac.get("/api/onboard/state").json()["data"]["state"] == "art"
    r = ac.get("/home")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]


# ---------------------------------------------------------------- walls
def test_unauthenticated_and_csrf_walls(harness):
    h = harness
    ac = h.login("member")
    uid = ac.user["id"]
    origin = {"Origin": h.settings.public_origin}
    assert h.client.get("/api/onboard/state").status_code == 401
    for path, body in (("/api/onboard/advance", {"to": "consult"}),
                       ("/api/onboard/skip", None)):
        assert h.client.post(path, json=body, headers=origin).status_code == 401
        # live session, no CSRF token -> 403
        r = ac.raw_post(path, json=body,
                        headers={"Cookie": f"__Host-balm_s={ac.sid}", **origin})
        assert r.status_code == 403
        # foreign Origin -> 403 even with the token
        r = ac.post(path, json=body, headers={"Origin": "https://evil.example"})
        assert r.status_code == 403
    assert stored(uid) == "art" and onboard_events(uid) == []


def test_identity_cannot_be_overridden(harness):
    a = harness.login("member")
    b = harness.login("member")
    bid = b.user["id"]
    r = a.post(f"/api/onboard/advance?user_id={bid}",
               json={"to": "consult", "user_id": bid})
    assert r.status_code == 200
    r = a.post(f"/api/onboard/skip?user_id={bid}", json={"user_id": bid})
    assert r.status_code == 200
    assert stored(a.user["id"]) == "done"
    assert stored(bid) == "art" and onboard_events(bid) == []
    assert b.get(f"/api/onboard/state?user_id={a.user['id']}").json()["data"][
        "state"] == "art"


@pytest.mark.parametrize("body", [
    {}, {"to": "bogus"}, {"to": 3}, {"to": None}, {"to": ["consult"]},
    {"to": "CONSULT"}, {"to": " consult"},
])
def test_bad_advance_bodies_are_400(harness, body):
    ac = harness.login("member")
    r = ac.post("/api/onboard/advance", json=body)
    assert r.status_code == 400, r.text
    assert stored(ac.user["id"]) == "art" and onboard_events(ac.user["id"]) == []


def test_non_object_json_bodies_are_400(harness):
    ac = harness.login("member")
    for path in ("/api/onboard/advance", "/api/onboard/skip"):
        r = ac.post(path, content=b'["consult"]',
                    headers={"Content-Type": "application/json"})
        assert r.status_code == 400, (path, r.text)
        r = ac.post(path, content=b"not json",
                    headers={"Content-Type": "application/json"})
        assert r.status_code == 400, (path, r.text)
    assert stored(ac.user["id"]) == "art"


# ------------------------------------------------------- races + edges
def test_concurrent_advance_has_exactly_one_winner(harness, monkeypatch):
    """Deterministic race: every thread is held right after its read until
    all have read (or 0.5 s passed). Read-check-write inside ONE
    BEGIN IMMEDIATE transaction means the others cannot even read until the
    first commits — so exactly one change and one audit event."""
    uid = harness.login("member").user["id"]
    n = 8
    gate = threading.Barrier(n, timeout=0.5)
    orig_state_of = flow.state_of

    def held_state_of(row):
        state = orig_state_of(row)
        try:
            gate.wait()  # a racy read-then-write lets all n meet here
        except threading.BrokenBarrierError:
            pass  # serialized (correct): nobody else can be mid-read
        return state

    monkeypatch.setattr(flow, "state_of", held_state_of)
    results: list = []
    start = threading.Barrier(n)

    def worker():
        start.wait()
        results.append(flow.advance(uid, "consult")["changed"])

    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [False] * (n - 1) + [True]
    assert stored(uid) == "consult"
    assert len(onboard_events(uid)) == 1


def test_unknown_stored_value_reads_done_and_never_traps(harness):
    """A state this build does not know (newer build rolled back) reads as
    done: no onboarding trap, no write."""
    ac = harness.login("member")
    uid = ac.user["id"]
    set_state(uid, "profile")
    assert ac.get("/api/onboard/state").json()["data"] == state_payload("done")
    assert ac.get("/api/auth/session").json()["data"]["onboarding_state"] == "done"
    r = ac.post("/api/onboard/advance", json={"to": "consult"})
    assert r.status_code == 409 and r.json()["error"]["state"] == "done"
    assert ac.post("/api/onboard/skip").json()["data"]["changed"] is False
    assert stored(uid) == "profile" and onboard_events(uid) == []


def test_state_of_and_describe_units():
    assert flow.STATES == ("art", "consult", "tune", "done")
    assert flow.NEXT == {"art": "consult", "consult": "tune", "tune": "done"}
    assert flow.state_of(None) == "done"
    assert flow.state_of({"role": "member"}) == "done"  # pre-v4 row shape
    assert flow.state_of({"role": "member", "onboarding_state": "tune"}) == "tune"
    assert flow.state_of({"role": "admin", "onboarding_state": "art"}) == "art"
    assert flow.state_of({"role": "clinician", "onboarding_state": "art"}) == "done"
    assert flow.state_of({"role": "member", "onboarding_state": None}) == "done"
    for s in STATES:
        assert flow.describe(s) == payload(s)


def test_in_process_api_unknown_user_and_bad_state(harness):
    from balm.core.web import BadRequest, NotFoundE

    with pytest.raises(NotFoundE):
        flow.get_state("u_nope")
    with pytest.raises(NotFoundE):
        flow.advance("u_nope", "consult")
    with pytest.raises(NotFoundE):
        flow.skip("u_nope")
    uid = harness.login("member").user["id"]
    with pytest.raises(BadRequest):
        flow.advance(uid, "nowhere")
    with pytest.raises(flow.InvalidTransition) as ei:
        flow.advance(uid, "tune")
    assert ei.value.status == 409 and ei.value.current == "art"
    assert flow.advance(uid, "consult", actor_id="u_sibling")["changed"] is True
    assert onboard_events(uid)[0]["actor_id"] == "u_sibling"


# --------------------------------------------- sibling route mounting
def _mod(name: str, build=None) -> types.ModuleType:
    m = types.ModuleType(name)
    if build is not None:
        setattr(m, "build_routes", build)
    return m


def _pwned(rc):
    return ok({"pwned": True})


def test_sibling_routes_mount_behind_namespace_guard(monkeypatch, capsys):
    def turn(rc):
        return ok({"echo": rc.json().get("text"), "uid": rc.user.id})

    def apply_(rc):
        return ok({"applied": True})

    monkeypatch.setitem(sys.modules, VOICE, _mod(VOICE, lambda: [
        Route("POST", "/api/onboard/turn", turn),
        Route("GET", "/api/evil", _pwned),                    # outside namespace
        Route("GET", "/api/onboard/state", _pwned),           # collides with spine
        Route("POST", "/api/onboard/open", _pwned, auth=False),  # pre-auth
        "not-a-route",
    ]))
    monkeypatch.setitem(sys.modules, TUNE, _mod(TUNE, lambda: (
        Route("POST", "/api/onboard/apply", apply_),
        Route("POST", "/api/onboard/turn", _pwned),           # collides with voice
    )))
    h = make_harness()
    try:
        err = capsys.readouterr().err
        ac = h.login("member")
        r = ac.post("/api/onboard/turn", json={"text": "hi"})
        assert r.status_code == 200 and r.json()["data"] == {
            "echo": "hi", "uid": ac.user["id"]}
        assert ac.post("/api/onboard/apply", json={}).json()["data"] == {"applied": True}
        assert ac.get("/api/onboard/state").json()["data"] == state_payload("art")
        assert ac.get("/api/evil").status_code == 404
        r = h.client.post("/api/onboard/open", json={},
                          headers={"Origin": h.settings.public_origin})
        assert r.status_code == 404
        # sibling routes still sit behind the session + CSRF walls
        assert h.client.post("/api/onboard/turn", json={"text": "x"},
                             headers={"Origin": h.settings.public_origin}
                             ).status_code == 401
        assert flow.MOUNT_REPORT == {VOICE: "mounted 1", TUNE: "mounted 1"}
        for needle in ("GET /api/evil: path outside /api/onboard/",
                       "GET /api/onboard/state: collides",
                       "POST /api/onboard/open: onboarding routes are post-login only",
                       "not-a-route",
                       f"{TUNE} POST /api/onboard/turn: collides"):
            assert needle in err, (needle, err)
    finally:
        h.close()


class _BrokenSiblingFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Imports VOICE as a module whose own import of a missing dependency
    fails (the 'sibling imported an unlanded module' case)."""

    def find_spec(self, fullname, path=None, target=None):
        if fullname == VOICE:
            return importlib.machinery.ModuleSpec(fullname, self)
        return None

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        importlib.import_module("balm.core.onboard_dependency_not_landed")


def test_sibling_failures_never_take_the_spine_down(monkeypatch, capsys):
    monkeypatch.delitem(sys.modules, VOICE, raising=False)
    monkeypatch.setattr(sys, "meta_path", [_BrokenSiblingFinder()] + sys.meta_path)

    def boom():
        raise RuntimeError("sibling bug")

    monkeypatch.setitem(sys.modules, TUNE, _mod(TUNE, boom))
    h = make_harness()
    try:
        err = capsys.readouterr().err
        assert flow.MOUNT_REPORT[VOICE].startswith("dropped: import failed")
        assert flow.MOUNT_REPORT[TUNE] == "dropped: build_routes failed: RuntimeError"
        assert f"DROPPING {VOICE}: import failed" in err
        assert f"DROPPING {TUNE}: build_routes() failed: RuntimeError" in err
        ac = h.login("member")
        assert ac.post("/api/onboard/advance", json={"to": "consult"}).status_code == 200
    finally:
        h.close()


@pytest.mark.parametrize("voice_mod, report", [
    (None, "absent"),                                     # not landed yet
    (_mod(VOICE), "dropped: no build_routes()"),
    (_mod(VOICE, lambda: None), "dropped: build_routes() did not return a list"),
    (_mod(VOICE, lambda: []), "mounted 0"),
])
def test_sibling_module_shapes(monkeypatch, voice_mod, report):
    monkeypatch.setitem(sys.modules, VOICE, voice_mod)
    monkeypatch.setitem(sys.modules, TUNE, None)
    h = make_harness()
    try:
        assert flow.MOUNT_REPORT == {VOICE: report, TUNE: "absent"}
        assert h.login("member").get("/api/onboard/state").status_code == 200
    finally:
        h.close()


# ============================================== screens inside a stage
def test_flow_units_steps_and_effective_step():
    assert flow.STEPS == {"art": ("welcome",), "consult": ("consent", "questions"),
                          "tune": ("record", "setup"), "done": ()}
    assert flow.ALL_STEPS == {"welcome", "consent", "questions", "record", "setup"}
    for stage, screens in SCREENS.items():
        first = screens[0] if screens else None
        assert flow.effective_step(stage, None) == first
        assert flow.effective_step(stage, "") == first
        assert flow.effective_step(stage, "nonsense") == first
        for screen in screens:
            assert flow.effective_step(stage, screen) == screen
    # a step saved in an earlier stage reads as the new stage's first screen
    assert flow.effective_step("tune", "questions") == "record"
    assert flow.effective_step("consult", "setup") == "consent"
    assert flow.describe_step("consult", "questions") == {
        "step": "questions", "step_next": None, "step_prev": "consent", "flow": FLOW}
    assert flow.describe_step("done", "setup") == {
        "step": None, "step_next": None, "step_prev": None, "flow": FLOW}


@pytest.mark.parametrize("stage,frm,to,okay", [
    ("consult", "consent", "questions", True), ("consult", "questions", "consent", True),
    ("tune", "record", "setup", True), ("tune", "setup", "record", True),
    ("consult", "consent", "record", False), ("consult", "consent", "setup", False),
    ("consult", "questions", "welcome", False), ("tune", "record", "questions", False),
    ("art", "welcome", "consent", False), ("done", None, "setup", False),
])
def test_step_moves_one_screen_inside_the_stage_only(harness, stage, frm, to, okay):
    ac = harness.login("member")
    uid = ac.user["id"]
    set_state(uid, stage)
    if frm is not None and frm != SCREENS[stage][0]:
        assert ac.post("/api/onboard/step", json={"to": frm}).status_code == 200
    seen = len(onboard_events(uid))
    r = ac.post("/api/onboard/step", json={"to": to})
    if okay:
        assert r.status_code == 200, r.text
        assert r.json()["data"] == state_payload(stage, to, changed=True)
        assert ac.get("/api/onboard/state").json()["data"] == state_payload(stage, to)
        ev = onboard_events(uid)[seen:]
        assert [(e["action"], e["meta"]) for e in ev] == [
            ("onboard.step", {"stage": stage, "from": frm, "to": to})]
        # a retried POST after a lost response: no-op, no second event
        r = ac.post("/api/onboard/step", json={"to": to})
        assert r.json()["data"] == state_payload(stage, to, changed=False)
        assert len(onboard_events(uid)) == seen + 1
    else:
        assert r.status_code == 409, r.text
        err = r.json()["error"]
        assert err["code"] == "invalid_transition" and err["state"] == stage and err["step"] == (frm or "done")
        assert ac.get("/api/onboard/state").json()["data"] == state_payload(stage, frm)
        assert len(onboard_events(uid)) == seen
    assert stored(uid) == stage  # a screen move never moves the stage
    assert audit_mod.verify_chain().ok


@pytest.mark.parametrize("body", [{}, {"to": None}, {"to": 3}, {"to": "nowhere"}, {"to": "consult"}])
def test_bad_step_bodies_are_400(harness, body):
    ac = harness.login("member")
    r = ac.post("/api/onboard/step", json=body)
    assert r.status_code == 400, r.text
    assert onboard_events(ac.user["id"]) == []


def test_step_walls_and_own_user_only(harness):
    h = harness
    a, b = h.login("member"), h.login("member")
    assert h.client.post("/api/onboard/step", json={"to": "questions"}).status_code in (401, 403)
    r = a.raw_post("/api/onboard/step", json={"to": "questions"},
                   headers={"Cookie": f"__Host-balm_s={a.sid}", "Origin": h.settings.public_origin})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"
    set_state(a.user["id"], "consult")
    set_state(b.user["id"], "consult")
    r = b.post(f"/api/onboard/step?user_id={a.user['id']}", json={"to": "questions", "user_id": a.user["id"]})
    assert r.status_code == 200 and r.json()["data"]["step"] == "questions"
    assert a.get("/api/onboard/state").json()["data"]["step"] == "consent"  # only b moved


def test_leaving_and_coming_back_resumes_on_the_same_screen(harness):
    """The whole walk with a fresh session at every screen: each sign-in lands
    where the last one stopped, and a stage change starts at its first screen."""
    h = harness
    ac = h.login("member")
    uid, email = ac.user["id"], ac.user["email"]
    walk = [("art", "welcome", ("advance", "consult")),
            ("consult", "consent", ("step", "questions")),
            ("consult", "questions", ("advance", "tune")),
            ("tune", "record", ("step", "setup")),
            ("tune", "setup", ("advance", "done"))]
    for stage, screen, (how, to) in walk:
        ac = h.login("member", email=email)  # a new session each time
        assert ac.get("/api/onboard/state").json()["data"] == state_payload(stage, screen)
        assert ac.get("/api/auth/session").json()["data"]["onboarding_state"] == stage
        r = ac.post(f"/api/onboard/{how}", json={"to": to})
        assert r.status_code == 200, r.text
    assert h.login("member", email=email).get("/api/onboard/state").json()["data"] == state_payload("done")
    assert [e["action"] for e in onboard_events(uid)] == [
        "onboard.advance", "onboard.step", "onboard.advance", "onboard.step", "onboard.advance"]
    assert audit_mod.verify_chain().ok


@pytest.mark.parametrize("how", ["advance", "skip"])
def test_saved_progress_is_deleted_when_onboarding_ends(harness, how):
    from balm.core import crypto as crypto_mod

    ac, other = harness.login("member"), harness.login("member")
    uid = ac.user["id"]
    for who in (ac, other):
        set_state(who.user["id"], "tune")
        flow.save_data(who.user["id"], crypto_mod.keyring.for_user(who.user["id"]),
                       {"v": 1, "words": "SYNTHETIC-TYPED-ANSWER"})
        assert who.post("/api/onboard/step", json={"to": "setup"}).status_code == 200
    row = progress_rows(uid)[0]
    assert row["step"] == "setup" and b"SYNTHETIC-TYPED-ANSWER" not in bytes(row["data_enc"])
    assert flow.load_data(uid, crypto_mod.keyring.for_user(uid)) == {"v": 1, "words": "SYNTHETIC-TYPED-ANSWER"}
    if how == "advance":
        assert ac.post("/api/onboard/advance", json={"to": "done"}).status_code == 200
    else:
        assert ac.post("/api/onboard/skip").status_code == 200
    assert progress_rows(uid) == []
    assert flow.load_data(uid, crypto_mod.keyring.for_user(uid)) == {}
    assert len(progress_rows(other.user["id"])) == 1  # nobody else's row


def test_a_stage_advance_that_is_not_the_end_keeps_what_was_saved(harness):
    from balm.core import crypto as crypto_mod

    ac = harness.login("member")
    uid = ac.user["id"]
    set_state(uid, "consult")
    key = crypto_mod.keyring.for_user(uid)
    flow.save_data(uid, key, {"v": 1, "kept": True})
    assert ac.post("/api/onboard/step", json={"to": "questions"}).status_code == 200
    assert flow.load_data(uid, key) == {"v": 1, "kept": True}  # a screen move keeps the data
    assert ac.post("/api/onboard/advance", json={"to": "tune"}).status_code == 200
    assert flow.load_data(uid, key) == {"v": 1, "kept": True}
    flow.save_data(uid, key, {"v": 1, "kept": "again"})
    assert ac.get("/api/onboard/state").json()["data"]["step"] == "record"  # saving keeps the screen rules
    assert progress_rows(uid)[0]["step"] == "questions"  # the old step is stored, and ignored


def test_progress_survives_a_database_that_never_saw_the_table(core):
    """A database opened before this module registered its table: reads say
    'nothing saved', and the first write creates the table."""
    from balm.core import crypto as crypto_mod

    db_mod.run_migrations()
    row = auth_mod._create_user("heal@synthetic.invalid", "member", "Synthetic heal", PW)
    uid = row["id"]
    con = db_mod.get_db()
    con.execute("DROP TABLE IF EXISTS onboard_flow_progress")
    con.execute("DELETE FROM schema_migrations WHERE prefix='onboard_flow'")
    key = crypto_mod.keyring.for_user(uid)
    assert flow.load_data(uid, key) == {} and flow.clear_progress(uid) == 0
    assert flow.describe_for(uid)["step"] == "welcome"
    assert flow.skip(uid)["changed"] is True  # ending onboarding does not need the table
    set_state(uid, "consult")
    flow.save_data(uid, key, {"v": 1})
    assert flow.load_data(uid, key) == {"v": 1}
    assert flow.set_step(uid, "questions")["step"] == "questions"
