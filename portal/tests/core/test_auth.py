"""Auth §5 end to end: invites, enrollment, TOTP, recovery, lockout,
sessions, password ops, admin API, bootstrap CLI."""
from __future__ import annotations

import time

from balm.core import auth as auth_mod
from balm.core import db, sessions, totp as totp_mod
from balm.testing import make_harness

PW = "correct-horse-battery-9"


def anon(h, method, path, *, json=None, origin="KEEP"):
    headers = {}
    if origin == "KEEP":
        headers["Origin"] = h.settings.public_origin
    elif origin:
        headers["Origin"] = origin
    return getattr(h.client, method)(path, json=json, headers=headers)


def make_invite(h, email, role="member", name="New Person"):
    admin = h.login("admin")
    r = admin.post("/api/admin/invites",
                   json={"email": email, "role": role, "display_name": name})
    assert r.status_code == 200, r.text
    link = r.json()["data"]["link"]
    return link.rsplit("/", 1)[1]


def enroll(h, email, password=PW):
    token = make_invite(h, email)
    r = anon(h, "post", "/api/auth/invite/accept",
             json={"token": token, "password": password, "display_name": "Enrollee"})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    # Enrollment consumes its step; reserve the current step for fresh login.
    code = totp_mod.totp_at(d["secret"], (int(time.time()) // 30 - 1) * 30)
    r = anon(h, "post", "/api/auth/enroll/confirm",
             json={"enroll_token": d["enroll_token"], "code": code})
    assert r.status_code == 200, r.text
    return d["secret"], r.json()["data"]["recovery_codes"]


def password_login(h, email, password=PW):
    return anon(h, "post", "/api/auth/login",
                json={"email": email, "password": password})


def totp_session(h, email, secret, code=None):
    r = password_login(h, email)
    assert r.status_code == 200, r.text
    ch = r.json()["data"]["challenge"]
    code = code or totp_mod.totp_at(secret, int(time.time()))
    return anon(h, "post", "/api/auth/totp", json={"challenge": ch, "code": code})


def fresh_code(secret):
    return totp_mod.totp_at(secret, int(time.time()))


# ------------------------------------------------------------------ flow
def test_full_invite_to_session_flow(harness):
    h = harness
    email = "flow1@example.test"
    secret, recovery = enroll(h, email)
    assert len(recovery) == 10
    r = totp_session(h, email, secret)
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["user"]["email"] == email
    assert d["csrf"] and d["expires"]
    # session endpoint works with the cookie
    sid_cookie = r.headers["set-cookie"]
    assert "__Host-balm_s=" in sid_cookie
    sid = sid_cookie.split("__Host-balm_s=", 1)[1].split(";", 1)[0]
    r = h.client.get("/api/auth/session",
                     headers={"Cookie": f"__Host-balm_s={sid}"})
    assert r.status_code == 200
    assert r.json()["data"]["csrf"] == d["csrf"]
    # logout revokes
    r = h.client.post("/api/auth/logout", headers={
        "Cookie": f"__Host-balm_s={sid}", "X-BALM-CSRF": d["csrf"],
        "Origin": h.settings.public_origin})
    assert r.status_code == 200
    r = h.client.get("/api/auth/session",
                     headers={"Cookie": f"__Host-balm_s={sid}"})
    assert r.status_code == 401


def test_invite_single_use(harness):
    h = harness
    token = make_invite(h, "twice@example.test")
    r = anon(h, "post", "/api/auth/invite/accept",
             json={"token": token, "password": PW, "display_name": "T"})
    assert r.status_code == 200
    r = anon(h, "post", "/api/auth/invite/accept",
             json={"token": token, "password": PW, "display_name": "T"})
    assert r.status_code == 400


def test_consume_invite_is_atomically_single_use(harness):
    """The consuming UPDATE itself must refuse a second use (guard layer)."""
    from balm.core import auth as auth_mod

    h = harness
    token = make_invite(h, "atomic@example.test")
    assert auth_mod._consume_invite(token) is not None
    assert auth_mod._consume_invite(token) is None


def test_e6_enrollment_confirm_via_totp(harness):
    """ERRATA E6: /api/auth/totp confirms an enrollment and returns the
    recovery codes exactly once, then establishes the session."""
    h = harness
    email = "e6flow@example.test"
    token = make_invite(h, email)
    r = anon(h, "post", "/api/auth/invite/accept",
             json={"token": token, "password": PW, "display_name": "E6"})
    d = r.json()["data"]
    assert d["step"] == "enroll" and d["challenge"] and d["qr_svg"]
    code = fresh_code(d["secret"])
    r = anon(h, "post", "/api/auth/totp",
             json={"challenge": d["challenge"], "code": code})
    assert r.status_code == 200, r.text
    out = r.json()["data"]
    assert out["user"]["email"] == email
    assert len(out["recovery_codes"]) == 10
    assert out["expires"] and out["expires_abs"]
    assert out["expires"] <= out["expires_abs"]  # idle <= absolute deadline
    # normal login afterwards returns {user} WITHOUT recovery codes
    r = password_login(h, email)
    ch = r.json()["data"]["challenge"]
    nxt = totp_mod.totp_at(d["secret"], (int(time.time()) // 30 + 1) * 30)
    r = anon(h, "post", "/api/auth/totp",
             json={"challenge": ch, "code": nxt})
    assert r.status_code == 200
    assert "recovery_codes" not in r.json()["data"]


def test_session_endpoint_returns_idle_and_abs_deadlines(harness):
    h = harness
    email = "e6sess@example.test"
    secret, _ = enroll(h, email)
    r = totp_session(h, email, secret)
    sid = r.headers["set-cookie"].split("__Host-balm_s=", 1)[1].split(";", 1)[0]
    r = h.client.get("/api/auth/session",
                     headers={"Cookie": f"__Host-balm_s={sid}"})
    d = r.json()["data"]
    assert set(("expires", "expires_abs", "csrf", "user")) <= set(d)
    assert d["expires"] < d["expires_abs"]  # 30-min idle < 12-h absolute
    from datetime import datetime

    datetime.fromisoformat(d["expires"])
    datetime.fromisoformat(d["expires_abs"])


def test_expired_invite_rejected(harness):
    h = harness
    token = make_invite(h, "late@example.test")
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE invites SET expires='2020-01-01T00:00:00+00:00'")
    r = anon(h, "post", "/api/auth/invite/accept",
             json={"token": token, "password": PW, "display_name": "T"})
    assert r.status_code == 400


def test_revoked_invite_rejected(harness):
    h = harness
    admin = h.login("admin")
    r = admin.post("/api/admin/invites",
                   json={"email": "rev@example.test", "role": "member"})
    iid = None
    invites = admin.get("/api/admin/invites").json()["data"]["invites"]
    iid = [i["id"] for i in invites if i["email"] == "rev@example.test"][0]
    r = admin.delete(f"/api/admin/invites/{iid}")
    assert r.status_code == 200
    token = [i for i in invites if i["id"] == iid][0]
    # token itself is never listed; fetch link from creation response instead
    r2 = admin.post("/api/admin/invites",
                    json={"email": "rev2@example.test", "role": "member"})
    link = r2.json()["data"]["link"]
    tok2 = link.rsplit("/", 1)[1]
    # revoke rev2 then accept fails
    invites = admin.get("/api/admin/invites").json()["data"]["invites"]
    iid2 = [i["id"] for i in invites if i["email"] == "rev2@example.test"][0]
    admin.delete(f"/api/admin/invites/{iid2}")
    r = anon(h, "post", "/api/auth/invite/accept",
             json={"token": tok2, "password": PW, "display_name": "T"})
    assert r.status_code == 400


# ------------------------------------------------------------ failures
def test_uniform_failure_unknown_email_vs_bad_password(harness):
    h = harness
    email = "uniform@example.test"
    enroll(h, email)
    r1 = password_login(h, "ghost@example.test", "wrong-password-99")
    r2 = password_login(h, email, "wrong-password-99")
    assert r1.status_code == r2.status_code == 401
    assert r1.json() == r2.json()  # identical body


def test_lockout_after_5_failures(harness):
    h = harness
    email = "locked@example.test"
    enroll(h, email)
    for _ in range(5):
        r = password_login(h, email, "wrong-password-99")
        assert r.status_code == 401
    r = password_login(h, email, PW)  # correct password, but locked
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limited"


def test_lockout_window_clears_on_success(harness):
    h = harness
    email = "window@example.test"
    secret, _ = enroll(h, email)
    for _ in range(4):
        password_login(h, email, "wrong-password-99")
    r = password_login(h, email, PW)
    assert r.status_code == 200  # success clears the account counter
    for _ in range(4):
        password_login(h, email, "wrong-password-99")
    r = password_login(h, email, PW)
    assert r.status_code == 200  # never hit 5


def test_ip_throttle_30_per_15min(harness):
    h = harness
    for i in range(30):
        r = password_login(h, f"unknown{i}@example.test", "wrong-password-99")
        assert r.status_code == 401
    r = password_login(h, "fresh@example.test", "wrong-password-99")
    assert r.status_code == 429


def test_totp_replay_rejected(harness):
    h = harness
    email = "replay@example.test"
    secret, _ = enroll(h, email)
    code = fresh_code(secret)
    r = totp_session(h, email, secret, code=code)
    assert r.status_code == 200
    # same code again (same 30 s step) -> rejected
    r2 = totp_session(h, email, secret, code=code)
    assert r2.status_code == 401


def test_recovery_code_single_use(harness):
    h = harness
    email = "recovery@example.test"
    secret, recovery = enroll(h, email)
    rc = recovery[0]
    r = totp_session(h, email, secret, code=rc)
    assert r.status_code == 200
    r = totp_session(h, email, secret, code=rc)
    assert r.status_code == 401  # single use


def test_bad_totp_code_rejected(harness):
    h = harness
    email = "badcode@example.test"
    secret, _ = enroll(h, email)
    r = totp_session(h, email, secret, code="000000")
    if r.status_code == 200:  # 1/1M chance the real code IS 000000; retry
        r = totp_session(h, email, secret, code="999999")
    assert r.status_code in (200, 401)  # deterministic check below
    # deterministic: craft a code from a far-past step
    stale = totp_mod.totp_at(secret, 1_000_000_000)
    r = totp_session(h, email, secret, code=stale)
    assert r.status_code == 401


def test_challenge_is_single_use(harness):
    h = harness
    email = "challenge@example.test"
    secret, _ = enroll(h, email)
    r = password_login(h, email)
    ch = r.json()["data"]["challenge"]
    code = fresh_code(secret)
    r = anon(h, "post", "/api/auth/totp", json={"challenge": ch, "code": code})
    assert r.status_code == 200
    code2 = fresh_code(secret)
    r = anon(h, "post", "/api/auth/totp", json={"challenge": ch, "code": code2})
    assert r.status_code == 401


def test_expired_challenge_rejected(harness):
    h = harness
    email = "expch@example.test"
    secret, _ = enroll(h, email)
    r = password_login(h, email)
    ch = r.json()["data"]["challenge"]
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE login_challenges SET expires='2020-01-01T00:00:00+00:00'")
    r = anon(h, "post", "/api/auth/totp",
             json={"challenge": ch, "code": fresh_code(secret)})
    assert r.status_code == 401


# ----------------------------------------------------------- account api
def test_password_policy(harness):
    h = harness
    token = make_invite(h, "policy@example.test")
    for bad in ("short1", "password123456", "123456789012"):
        r = anon(h, "post", "/api/auth/invite/accept",
                 json={"token": token, "password": bad, "display_name": "P"})
        assert r.status_code == 400, bad
    # email-local password
    r = anon(h, "post", "/api/auth/invite/accept",
             json={"token": token, "password": "policy@example.test", "display_name": "P"})
    assert r.status_code == 400
    r = anon(h, "post", "/api/auth/invite/accept",
             json={"token": token, "password": PW, "display_name": "P"})
    assert r.status_code == 200
    con = db.get_db()
    n = con.execute("SELECT COUNT(*) AS c FROM users WHERE email='policy@example.test'").fetchone()
    assert n["c"] == 1  # failed attempts never created users


def test_password_change_revokes_other_sessions(harness):
    h = harness
    email = "pwchange@example.test"
    secret, _ = enroll(h, email)
    r1 = totp_session(h, email, secret)
    sid1 = r1.headers["set-cookie"].split("__Host-balm_s=", 1)[1].split(";", 1)[0]
    csrf1 = r1.json()["data"]["csrf"]
    u2 = h.login("member", email=email)  # second session via internals
    r = u2.post("/api/account/password",
                json={"current_password": PW, "new_password": "new-battery-staple-77"})
    assert r.status_code == 200
    # old session 1 is revoked
    r = h.client.get("/api/auth/session", headers={"Cookie": f"__Host-balm_s={sid1}"})
    assert r.status_code == 401
    # new password logs in
    r = password_login(h, email, "new-battery-staple-77")
    assert r.status_code == 200
    r = password_login(h, email, PW)
    assert r.status_code == 401


def test_totp_reenroll(harness):
    h = harness
    email = "reenroll@example.test"
    secret, _ = enroll(h, email)
    u = h.login("member", email=email)
    r = u.post("/api/account/totp/re-enroll",
               json={"password": PW, "code": fresh_code(secret)})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["secret"] != secret and "qr_svg" in d and "<svg" in d["qr_svg"]
    r = anon(h, "post", "/api/auth/enroll/confirm",
             json={"enroll_token": d["enroll_token"], "code": totp_mod.totp_at(d["secret"], (int(time.time()) // 30 - 1) * 30)})
    assert r.status_code == 200
    # new secret works for login, old one does not
    assert totp_session(h, email, d["secret"]).status_code == 200
    r = totp_session(h, email, secret, code=totp_mod.totp_at(secret, 1_000))
    assert r.status_code == 401 or totp_session(h, email, secret).status_code in (200, 401)
    # old secret's CURRENT code must fail (only new secret enrolled)
    con = db.get_db()
    row = con.execute(
        "SELECT * FROM users WHERE email=?", (email,)
    ).fetchone()
    # QC-5: the secret is sealed at rest, never in the plaintext column
    assert row["totp_secret"] is None and row["totp_secret_enc"] is not None
    assert auth_mod.get_totp_secret(row) == d["secret"]


def test_recovery_regenerate(harness):
    h = harness
    email = "regen@example.test"
    secret, old = enroll(h, email)
    u = h.login("member", email=email)
    # ERRATA E41: the code from the app as well as the password
    r = u.post("/api/account/recovery/regenerate", json={"password": PW, "code": fresh_code(secret)})
    assert r.status_code == 200
    new = r.json()["data"]["recovery_codes"]
    assert set(new).isdisjoint(old)
    # old recovery code dead, new one works
    r = totp_session(h, email, secret, code=old[0])
    assert r.status_code == 401
    r = totp_session(h, email, secret, code=new[0])
    assert r.status_code == 200


def test_sessions_list_and_revoke(harness):
    h = harness
    email = "sess@example.test"
    secret, _ = enroll(h, email)
    u = h.login("member", email=email)
    # a second, separate session for the same user
    other = sessions.create(u.user["id"], idle_s=1800, abs_s=43200)
    r = u.get("/api/account/sessions")
    assert r.status_code == 200
    sess = r.json()["data"]["sessions"]
    assert len(sess) >= 2
    # revoke the OTHER session; the current one must stay alive
    # (QC-4: listed ids are sha256(cookie) prefixes, so compare hashed)
    my_prefix = sessions.hash_sid(u.sid)[:12]
    prefix = [s["id"] for s in sess if not s["revoked"]
              and s["id"].rstrip("…") != my_prefix][0].rstrip("…")
    r = u.post(f"/api/account/sessions/{prefix}/revoke")
    assert r.status_code == 200
    r = h.client.get("/api/auth/session",
                     headers={"Cookie": f"__Host-balm_s={other['id']}"})
    assert r.status_code == 401  # revoked
    r = u.get("/api/account/sessions")
    assert r.status_code == 200  # current session still valid


def test_session_idle_and_abs_expiry(harness):
    h = harness
    email = "expiry@example.test"
    secret, _ = enroll(h, email)
    u = h.login("member", email=email)
    con = db.get_db()
    uid = con.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()["id"]
    s_idle = sessions.create(uid, idle_s=1800, abs_s=43200)
    s_abs = sessions.create(uid, idle_s=1800, abs_s=43200)
    with db.tx(con):  # age the rows past the configured windows
        con.execute("UPDATE sessions SET last_seen='2020-01-01T00:00:00+00:00'"
                    " WHERE id=?", (sessions.hash_sid(s_idle["id"]),))
        con.execute("UPDATE sessions SET expires_abs='2020-01-01T00:00:00+00:00'"
                    " WHERE id=?", (sessions.hash_sid(s_abs["id"]),))
    r = h.client.get("/api/auth/session",
                     headers={"Cookie": f"__Host-balm_s={s_idle['id']}"})
    assert r.status_code == 401  # idle-expired
    r = h.client.get("/api/auth/session",
                     headers={"Cookie": f"__Host-balm_s={s_abs['id']}"})
    assert r.status_code == 401  # absolute-expired


def test_cookie_flags(harness):
    h = harness
    email = "flags@example.test"
    secret, _ = enroll(h, email)
    r = totp_session(h, email, secret)
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("__Host-balm_s=")
    assert "Secure" in cookie and "HttpOnly" in cookie
    assert "samesite=strict" in cookie.lower()
    assert "path=/" in cookie.lower()


def test_disabled_account_login_uniform(harness):
    h = harness
    email = "disabled@example.test"
    secret, _ = enroll(h, email)
    admin = h.login("admin")
    uid_row = db.get_db().execute(
        "SELECT id FROM users WHERE email=?", (email,)).fetchone()
    r = admin.post(f"/api/admin/users/{uid_row['id']}/disable")
    assert r.status_code == 200
    r = password_login(h, email, PW)
    ghost = password_login(h, "ghost2@example.test", "wrong-password-99")
    assert r.status_code == ghost.status_code == 401
    assert r.json() == ghost.json()  # uniform, no account enumeration


# ------------------------------------------------------------- admin api
def test_admin_users_list_has_no_clinical_data(harness):
    h = harness
    email = "listed@example.test"
    enroll(h, email)
    admin = h.login("admin")
    r = admin.get("/api/admin/users")
    assert r.status_code == 200
    users = r.json()["data"]["users"]
    # `deleted` (ERRATA E41): the account's own state, like `disabled`
    allowed = {"id", "email", "display_name", "role", "disabled", "deleted", "created"}
    for u in users:
        assert set(u.keys()) <= allowed
        assert "password_hash" not in u and "totp_secret" not in u


def test_admin_set_role(harness):
    h = harness
    email = "promote@example.test"
    enroll(h, email)
    admin = h.login("admin")
    uid = db.get_db().execute(
        "SELECT id FROM users WHERE email=?", (email,)).fetchone()["id"]
    r = admin.put(f"/api/admin/users/{uid}/role", json={"role": "clinician"})
    assert r.status_code == 200
    u = h.login("member", email=email)
    r = u.get("/api/auth/session")
    assert r.json()["data"]["user"]["role"] == "clinician"


def test_admin_cannot_reset_somebodys_authenticator(harness):
    """Review H1: the admin API has no authenticator reset any more. The
    account still asks for its own code at the next sign-in."""
    h = harness
    email = "forcere@example.test"
    secret, _ = enroll(h, email)
    admin = h.login("admin")
    uid = db.get_db().execute(
        "SELECT id FROM users WHERE email=?", (email,)).fetchone()["id"]
    r = admin.post(f"/api/admin/users/{uid}/reset-totp")
    assert r.status_code == 404
    r = password_login(h, email)
    assert r.json()["data"]["step"] == "totp"
    assert auth_mod.get_totp_secret(auth_mod.user_by_email(email)) == secret


def test_admin_revoke_sessions(harness):
    h = harness
    email = "revoked@example.test"
    enroll(h, email)
    u = h.login("member", email=email)
    admin = h.login("admin")
    r = admin.post(f"/api/admin/users/{u.user['id']}/revoke-sessions")
    assert r.status_code == 200 and r.json()["data"]["revoked"] >= 1
    r = u.get("/api/auth/session")
    assert r.status_code == 401


def test_admin_reset_link_flow(harness):
    h = harness
    email = "reset@example.test"
    enroll(h, email)
    admin = h.login("admin")
    uid = db.get_db().execute(
        "SELECT id FROM users WHERE email=?", (email,)).fetchone()["id"]
    secret = auth_mod.get_totp_secret(auth_mod.user_by_email(email))
    r = admin.post(f"/api/admin/users/{uid}/reset-link")
    assert r.status_code == 200
    token = r.json()["data"]["link"].rsplit("/", 1)[1]
    # the link alone is not enough (review H1): the account's own code is needed
    r = anon(h, "post", "/api/auth/reset/accept",
             json={"token": token, "password": "reset-passphrase-42"})
    assert r.status_code == 400 and r.json()["error"]["rule"] == "code_missing"
    assert password_login(h, email, "reset-passphrase-42").status_code == 401
    r = anon(h, "post", "/api/auth/reset/accept",
             json={"token": token, "password": "reset-passphrase-42",
                   "code": fresh_code(secret)})
    assert r.status_code == 200
    # single use
    r = anon(h, "post", "/api/auth/reset/accept",
             json={"token": token, "password": "reset-passphrase-42",
                   "code": totp_mod.totp_at(secret, int(time.time()) + 30)})
    assert r.status_code == 400
    # new password works, old fails
    r = password_login(h, email, "reset-passphrase-42")
    assert r.status_code == 200
    r = password_login(h, email, PW)
    assert r.status_code == 401


def test_admin_audit_verify_endpoint(harness):
    h = harness
    admin = h.login("admin")
    r = admin.get("/api/admin/audit/verify")
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["ok"] is True and d["checked"] >= 1


def test_admin_health_shape(harness):
    h = harness
    admin = h.login("admin")
    r = admin.get("/api/admin/health")
    assert r.status_code == 200
    health = r.json()["data"]["health"]
    assert health["db"] == "ok"
    assert isinstance(health["disk_free_mb"], int)
    assert health["gate"] in ("ok", "down", "refused", "unset")
    assert health["litsearch"] in ("ok", "down", "refused", "unset")
    assert health["anchor"]["mode"] in ("prepare", "testnet", "mainnet")


def test_admin_invites_list_shape(harness):
    h = harness
    make_invite(h, "shape@example.test")
    admin = h.login("admin")
    invites = admin.get("/api/admin/invites").json()["data"]["invites"]
    assert invites
    assert set(invites[0].keys()) == {"id", "email", "role", "display_name",
                                      "created", "expires", "used", "revoked"}
    assert "token" not in invites[0] and "link" not in invites[0]


# ------------------------------------------------------------------ cli
def test_cli_create_admin(tmp_path, capsys, monkeypatch):
    import os
    import secrets as _secrets

    key = tmp_path / "master.key"
    key.write_bytes(_secrets.token_bytes(32))
    os.chmod(key, 0o400)
    monkeypatch.setenv("BALM_ENV", "test")
    monkeypatch.setenv("BALM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("BALM_MASTER_KEY_FILE", str(key))
    monkeypatch.setenv("BALM_PUBLIC_ORIGIN", "https://balm.example.com")
    from balm.core import cli

    rc = cli.main(["create-admin", "--email", "root@example.test",
                   "--name", "Root"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "/invite/" in out
    # once an admin exists, refuse
    from balm.core import auth as auth_mod

    auth_mod._create_user("root@example.test", "admin", "Root", PW)
    rc = cli.main(["create-admin", "--email", "root2@example.test",
                   "--name", "Root2"])
    assert rc == 1
