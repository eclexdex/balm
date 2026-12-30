"""Security review 2026-11-10: sign-in, password reset and the admin API.

H1  A reset link alone never opens an account: finishing a reset needs the
    account's current authenticator code or one of its recovery codes. An
    administrator cannot reset somebody's authenticator. When everything is
    lost the operator recovers the account on the host, and the person is told.
    Every admin action on an account is audited under THAT account.
B2  /reset/<token> has a page; the whole flow is walked here.
B5  A refused invite acceptance leaves a reason code in the audit trail (never
    what was typed) and tells the person which rule failed.

Synthetic accounts only.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from balm.core import admin as admin_mod
from balm.core import audit as audit_mod
from balm.core import auth as auth_mod
from balm.core import db, totp as totp_mod
from balm.lanes.account import LANE as ACCOUNT_LANE
from balm.testing import make_harness

ROOT = Path(__file__).resolve().parents[2]
PW = "correct-horse-battery-9"
NEW_PW = "sturdy-signal-canyon-42"


@pytest.fixture()
def h():
    harness = make_harness(lanes=[ACCOUNT_LANE])
    yield harness
    harness.close()


# ------------------------------------------------------------------ helpers
def post(h, path, body):
    return h.client.post(path, json=body, headers={"Origin": h.settings.public_origin})


def invite(h, email, role="member"):
    r = h.login("admin").post("/api/admin/invites", json={"email": email, "role": role,
                                                         "display_name": "Synthetic Person"})
    assert r.status_code == 200, r.text
    return r.json()["data"]["link"].rsplit("/", 1)[1]


def enroll(h, email):
    """A real account through the real doors: (user id, secret, recovery codes)."""
    r = post(h, "/api/auth/invite/accept", {"token": invite(h, email), "password": PW,
                                            "display_name": "Synthetic Person"})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    # set-up uses the step before now, so the current code stays free for the test
    r = post(h, "/api/auth/enroll/confirm", {"enroll_token": d["enroll_token"],
                                             "code": totp_mod.totp_at(d["secret"], (int(time.time()) // 30 - 1) * 30)})
    assert r.status_code == 200, r.text
    return auth_mod.user_by_email(email)["id"], d["secret"], r.json()["data"]["recovery_codes"]


def good(secret, ahead=0):
    return totp_mod.totp_at(secret, int(time.time()) + 30 * ahead)


def bad(secret, n=1):
    taken = {totp_mod.totp_at(secret, int(time.time()) + 30 * k) for k in range(-3, 4)}
    out, value = [], 111111
    while len(out) < n:
        if f"{value:06d}" not in taken:
            out.append(f"{value:06d}")
        value += 1
    return out


def sign_in(h, email, password, code):
    r = post(h, "/api/auth/login", {"email": email, "password": password})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["step"] == "totp"
    return post(h, "/api/auth/totp", {"challenge": r.json()["data"]["challenge"], "code": code})


def reset_link(h, uid):
    r = h.login("admin").post(f"/api/admin/users/{uid}/reset-link")
    assert r.status_code == 200, r.text
    assert r.json()["data"]["needs_second_factor"] is True
    return r.json()["data"]["link"].rsplit("/", 1)[1]


def audits(uid, action=None):
    rows = db.get_db().execute(
        "SELECT * FROM audit_log WHERE subject_user_id IS ? ORDER BY seq", (uid,)).fetchall()
    return [r for r in rows if action is None or r["action"] == action]


def last_audit(action):
    return db.get_db().execute(
        "SELECT * FROM audit_log WHERE action=? ORDER BY seq DESC LIMIT 1", (action,)).fetchone()


def age_code_tries(seconds):
    """Move every counted try `seconds` into the past."""
    con = db.get_db()
    with db.tx(con):
        for row in con.execute("SELECT id, ts FROM login_fails").fetchall():
            moved = datetime.fromisoformat(row["ts"]) - timedelta(seconds=seconds)
            con.execute("UPDATE login_fails SET ts=? WHERE id=?",
                        (moved.isoformat(timespec="seconds"), row["id"]))


# ======================================================================= H1
def test_a_reset_link_alone_never_opens_an_account_the_whole_flow(h):
    """B2 + H1, end to end: the page, the peek, the refusals, the reset."""
    email = "walk@example.test"
    uid, secret, _codes = enroll(h, email)
    other_device = h.login("member", email=email)
    token = reset_link(h, uid)

    # the link has a page (it used to be a 404), and the page's script is there
    page = h.client.get(f"/reset/{token}")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert "/static/shell/reset.js" in page.text
    assert h.client.get("/static/shell/reset.js").status_code == 200
    # what the page is told: whose account, and that a code will be asked
    peek = h.client.get(f"/api/auth/reset/{token}")
    assert peek.status_code == 200
    assert peek.json()["data"] == {"email": email, "kind": "reset", "needs_code": True}
    assert h.client.get("/api/auth/reset/not-a-link").status_code == 404

    # the link and a new password are NOT enough
    r = post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW})
    assert r.status_code == 400 and r.json()["error"]["rule"] == "code_missing"
    # a wrong code: refused, the link stays for another try
    r = post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW, "code": bad(secret)[0]})
    assert r.status_code == 401 and r.json()["error"]["code"] == "code_rejected"
    assert h.client.get(f"/api/auth/reset/{token}").status_code == 200
    # nothing has changed so far: the old password still signs in, the device is still in
    assert sign_in(h, email, PW, good(secret)).status_code == 200
    assert other_device.get("/api/auth/session").status_code == 200

    # a password the policy refuses does not use the code or the link up
    r = post(h, "/api/auth/reset/accept", {"token": token, "password": "passwordpassword", "code": good(secret, 1)})
    assert r.status_code == 400 and r.json()["error"]["rule"] == "password_common"
    # the account's own code finishes it
    r = post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW, "code": good(secret, 1)})
    assert r.status_code == 200, r.text
    assert r.json()["data"] == {"reset": True, "enroll_next": False}
    # single use; every device signed out; old password dead, new one works
    assert h.client.get(f"/api/auth/reset/{token}").status_code == 404
    assert post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW,
                                              "code": good(secret, 2)}).status_code == 400
    assert other_device.get("/api/auth/session").status_code == 401
    assert post(h, "/api/auth/login", {"email": email, "password": PW}).status_code == 401
    r = post(h, "/api/auth/login", {"email": email, "password": NEW_PW})
    assert r.status_code == 200 and r.json()["data"]["step"] == "totp"

    # the person's own history: who issued the link, the refusals by reason, the reset
    reasons = [json.loads(row["meta_json"])["reason"] for row in audits(uid, "auth.reset_reject")]
    assert reasons == ["code_missing", "code_wrong", "password_common"]
    assert json.loads(audits(uid, "auth.reset")[-1]["meta_json"]) == {"via": "totp"}
    issued = audits(uid, "admin.reset_link")
    assert len(issued) == 1 and issued[0]["actor_id"] not in (None, uid)


def test_a_reset_can_be_confirmed_with_a_recovery_code_which_is_then_used_up(h):
    email = "recoverycode@example.test"
    uid, secret, codes = enroll(h, email)
    token = reset_link(h, uid)
    r = post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW, "code": "abcde-fghij"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "code_rejected"
    r = post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW, "code": codes[0].upper()})
    assert r.status_code == 200, r.text
    assert json.loads(audits(uid, "auth.reset")[-1]["meta_json"]) == {"via": "recovery"}
    # that code is spent: it does not sign in afterwards, another one does
    assert sign_in(h, email, NEW_PW, codes[0]).status_code == 401
    assert sign_in(h, email, NEW_PW, codes[1]).status_code == 200


def test_wrong_codes_on_a_reset_link_share_the_limit_of_the_sign_in_code_step(h):
    """Whoever holds a link cannot guess the six digits without bound, and
    cannot add the link's guesses to the ones the sign-in page allows."""
    email = "guess@example.test"
    uid, secret, _codes = enroll(h, email)
    token = reset_link(h, uid)
    wrong = bad(secret, 6)
    # two wrong codes at sign-in, then three on the link: the fifth starts the pause
    r = post(h, "/api/auth/login", {"email": email, "password": PW})
    challenge = r.json()["data"]["challenge"]
    for code in wrong[:2]:
        assert post(h, "/api/auth/totp", {"challenge": challenge, "code": code}).status_code == 401
    for code in wrong[2:4]:
        r = post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW, "code": code})
        assert r.status_code == 401
    r = post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW, "code": wrong[4]})
    assert r.status_code == 429 and r.json()["error"]["code"] == "code_locked"
    assert len(audits(uid, "auth.code_locked")) == 1
    # paused: even the right code is refused unread, on the link and at sign-in
    r = post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW, "code": good(secret)})
    assert r.status_code == 429 and r.json()["error"]["code"] == "code_locked"
    assert post(h, "/api/auth/login", {"email": email, "password": PW}).status_code == 429
    assert post(h, "/api/auth/login", {"email": email, "password": NEW_PW}).status_code == 401, "nothing was reset"
    # the link outlives the pause, and the right code then finishes the reset
    age_code_tries(auth_mod.CODE_LOCK_S + 1)
    r = post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW, "code": good(secret)})
    assert r.status_code == 200, r.text
    assert auth_mod._code_wait_s(uid) == 0


def test_an_account_with_nothing_to_confirm_a_reset_with_cannot_be_reset_by_link(h):
    """An account that never finished set-up has no authenticator and no
    recovery codes. If a link worked there, the link alone would be enough."""
    email = "halfway@example.test"
    r = post(h, "/api/auth/invite/accept", {"token": invite(h, email), "password": PW, "display_name": "Half Way"})
    assert r.status_code == 200
    uid = auth_mod.user_by_email(email)["id"]
    admin = h.login("admin")
    r = admin.post(f"/api/admin/users/{uid}/reset-link")
    assert r.status_code == 400 and "operator" in r.json()["error"]["message"]
    assert not audits(uid, "admin.reset_link")
    # and if such a link existed all the same, finishing it is refused
    token = auth_mod._new_challenge(uid, "reset", auth_mod.RESET_TTL_S)
    r = post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW, "code": "123456"})
    assert r.status_code == 400 and r.json()["error"]["rule"] == "no_second_factor"
    assert post(h, "/api/auth/login", {"email": email, "password": NEW_PW}).status_code == 401
    # a disabled account gets no link either
    admin.post(f"/api/admin/users/{uid}/disable")
    assert admin.post(f"/api/admin/users/{uid}/reset-link").status_code == 404


def test_the_tenant_mid_way_through_a_new_authenticator_is_not_an_open_door(h):
    """Starting a new authenticator changes nothing until a code from it is
    confirmed (ERRATA E41; it used to un-enrol the account). A reset link in
    that window needs the account's own authenticator or a recovery code; the
    new secret confirms nothing but its own set-up."""
    email = "midway@example.test"
    uid, secret, codes = enroll(h, email)
    member = h.login("member", email=email)
    r = member.post("/api/account/totp/re-enroll", json={"password": PW, "code": good(secret)})
    assert r.status_code == 200 and auth_mod.user_by_id(uid)["totp_enrolled"] == 1
    token = reset_link(h, uid)
    for attempt in ({}, {"code": good(r.json()["data"]["secret"])}):
        refused = post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW, **attempt})
        assert refused.status_code in (400, 401), refused.text
    assert post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW,
                                              "code": codes[3]}).status_code == 200
    # and the account's own authenticator still counts for a reset
    token = reset_link(h, uid)
    assert post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW,
                                              "code": good(secret, 1)}).status_code == 200


# ------------------------------------------------------- admin: what is left
USER_ROUTES = {
    ("PUT", "/api/admin/users/{user_id}/role"),
    ("POST", "/api/admin/users/{user_id}/disable"),
    ("POST", "/api/admin/users/{user_id}/enable"),
    ("POST", "/api/admin/users/{user_id}/revoke-sessions"),
    ("POST", "/api/admin/users/{user_id}/reset-link"),
}


def test_the_admin_api_touches_an_account_only_in_these_ways():
    """Structural: a new admin route on somebody's account must be added here
    on purpose (and to the audit test below). None of these sets a password
    or replaces an authenticator."""
    routes = {(r.method, r.path) for r in admin_mod.build_routes() if "{user_id}" in r.path}
    assert routes == USER_ROUTES
    source = (ROOT / "balm/core/admin.py").read_text()
    for forbidden in ("totp_secret", "password_hash", "set_totp_secret", "hash_password",
                      "operator_recover", "recovery_codes", "totp_enrolled"):
        assert forbidden not in source, forbidden


def test_every_admin_action_on_an_account_is_in_that_accounts_own_history_with_the_admins_name(h):
    """Structural: every admin route that names a user is called, and each must
    leave an audit entry whose SUBJECT is that user and whose actor is the admin."""
    email = "watched@example.test"
    uid, _secret, _codes = enroll(h, email)
    admin = h.login("admin")
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE users SET display_name='Synthetic Administrator' WHERE id=?", (admin.user["id"],))
    bodies = {"/api/admin/users/{user_id}/role": {"role": "clinician"}}
    order = ["role", "revoke-sessions", "reset-link", "disable", "enable"]
    routes = sorted((r for r in admin_mod.build_routes() if "{user_id}" in r.path),
                    key=lambda r: order.index(r.path.rsplit("/", 1)[1]) if r.path.rsplit("/", 1)[1] in order else 99)
    seen = []
    for route in routes:
        before_subject = len(audits(uid))
        before_admin = len(audits(admin.user["id"]))
        path = route.path.replace("{user_id}", uid)
        call = admin.put if route.method == "PUT" else admin.post
        r = call(path, json=bodies.get(route.path, {}))
        assert r.status_code == 200, (route.path, r.text)
        fresh = audits(uid)[before_subject:]
        assert len(fresh) == 1, route.path
        assert fresh[0]["action"].startswith("admin.") and fresh[0]["actor_id"] == admin.user["id"], route.path
        assert (fresh[0]["target_type"], fresh[0]["target_id"]) == ("user", uid)
        assert len(audits(admin.user["id"])) == before_admin, f"{route.path} was filed under the admin, not the account"
        seen.append(fresh[0]["action"])
    assert len(seen) == len(USER_ROUTES)
    # the person reads it in Account -> access history, with the administrator's name
    member = h.login("member", email=email)
    view = member.get("/api/account/history?actor=others&limit=100").json()["data"]
    events = [e for e in view["events"] if e["type"] == "event"]
    by_action = {e["action"]: e for e in events}
    assert set(seen) <= set(by_action)
    for action in seen:
        assert by_action[action]["actor"] == {"kind": "admin", "display": "Synthetic Administrator", "role": "admin"}


def test_a_deleted_account_cannot_be_enabled_again(h):
    uid, _secret, _codes = enroll(h, "gone@example.test")
    from balm.core import crypto

    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
    crypto.keyring.shred(uid)
    assert h.login("admin").post(f"/api/admin/users/{uid}/enable").status_code == 404
    assert auth_mod.user_by_id(uid)["disabled"] == 1


# ------------------------------------------------ the lost authenticator
def test_a_lost_authenticator_is_replaced_by_its_owner_with_recovery_codes(h):
    """End to end, with no administrator: sign in with a recovery code, start a
    new authenticator with the password and another recovery code, confirm it."""
    email = "lostphone@example.test"
    uid, secret, codes = enroll(h, email)
    r = sign_in(h, email, PW, codes[0])
    assert r.status_code == 200, r.text
    csrf = r.json()["data"]["csrf"]
    sid = r.headers["set-cookie"].split("__Host-balm_s=", 1)[1].split(";", 1)[0]
    headers = {"Cookie": f"__Host-balm_s={sid}", "X-BALM-CSRF": csrf, "Origin": h.settings.public_origin}

    def reenroll(code):
        return h.client.post("/api/account/totp/re-enroll", json={"password": PW, "code": code}, headers=headers)

    # the code just used to sign in is spent; a made-up one is refused in plain words
    for used_or_wrong in (codes[0], "abcde-fghij"):
        r = reenroll(used_or_wrong)
        assert r.status_code == 403 and r.json()["error"]["code"] == "reauth_failed"
        assert r.json()["error"]["message"] == auth_mod.REAUTH_RECOVERY
    assert auth_mod.user_by_id(uid)["totp_enrolled"] == 1
    r = reenroll(codes[1])
    assert r.status_code == 200, r.text
    fresh = r.json()["data"]
    assert fresh["secret"] != secret
    assert json.loads(audits(uid, "account.totp_reenroll")[-1]["meta_json"]) == {"via": "recovery"}
    # the new authenticator is confirmed on the sign-in page's own step
    r = post(h, "/api/auth/totp", {"challenge": fresh["enroll_token"], "code": good(fresh["secret"])})
    assert r.status_code == 200, r.text
    new_codes = r.json()["data"]["recovery_codes"]
    assert len(new_codes) == 10 and not set(new_codes) & set(codes)
    # from now on: the new authenticator signs in, the old one and the old codes do not
    assert sign_in(h, email, PW, good(fresh["secret"], 1)).status_code == 200
    assert sign_in(h, email, PW, good(secret, 2)).status_code == 401
    assert sign_in(h, email, PW, codes[2]).status_code == 401


# ------------------------------------------------------ operator recovery
def test_operator_recovery_end_to_end_and_the_person_is_told(h):
    email = "allgone@example.test"
    uid, secret, codes = enroll(h, email)
    device = h.login("member", email=email)
    stale_link = reset_link(h, uid)

    out = auth_mod.operator_recover(uid)
    token = out["token"]
    assert out["sessions_revoked"] >= 1
    # the old way in is gone, all of it
    assert device.get("/api/auth/session").status_code == 401
    assert post(h, "/api/auth/login", {"email": email, "password": PW}).status_code == 401
    row = auth_mod.user_by_id(uid)
    assert row["password_hash"] == "" and row["totp_enrolled"] == 0
    assert auth_mod.get_totp_secret(row) != secret
    assert db.get_db().execute("SELECT COUNT(*) FROM recovery_codes WHERE user_id=?", (uid,)).fetchone()[0] == 0
    assert h.client.get(f"/api/auth/reset/{stale_link}").status_code == 404, "older links end too"
    # written under the account, by nobody who is signed in
    entry = audits(uid, "operator.account_recovery")
    assert len(entry) == 1 and entry[0]["actor_id"] is None
    assert json.loads(entry[0]["meta_json"]) == {"sessions_revoked": out["sessions_revoked"], "link_hours": 24}

    # the operator's link: a new password, no code (there is none left)
    assert h.client.get(f"/api/auth/reset/{token}").json()["data"] == {
        "email": email, "kind": "recover", "needs_code": False}
    r = post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW})
    assert r.status_code == 200 and r.json()["data"] == {"reset": True, "enroll_next": True}
    assert post(h, "/api/auth/reset/accept", {"token": token, "password": NEW_PW}).status_code == 400
    # the next sign-in sets a new authenticator up and gives new recovery codes
    r = post(h, "/api/auth/login", {"email": email, "password": NEW_PW})
    assert r.status_code == 200 and r.json()["data"]["step"] == "enroll"
    fresh = r.json()["data"]["secret"]
    r = post(h, "/api/auth/totp", {"challenge": r.json()["data"]["challenge"], "code": good(fresh)})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert len(data["recovery_codes"]) == 10 and not set(data["recovery_codes"]) & set(codes)
    # ... and tells the person what happened, until they have seen it
    assert [n["kind"] for n in data["notices"]] == ["operator_recovery"]
    again = sign_in(h, email, NEW_PW, good(fresh, 1))
    assert [n["kind"] for n in again.json()["data"]["notices"]] == ["operator_recovery"]
    sid = again.headers["set-cookie"].split("__Host-balm_s=", 1)[1].split(";", 1)[0]
    headers = {"Cookie": f"__Host-balm_s={sid}", "X-BALM-CSRF": again.json()["data"]["csrf"],
               "Origin": h.settings.public_origin}
    seen = h.client.post("/api/auth/notices/seen", json={}, headers=headers)
    assert seen.status_code == 200 and seen.json()["data"] == {"seen": 1}
    assert auth_mod.pending_notices(uid) == []
    assert "notices" not in sign_in(h, email, NEW_PW, data["recovery_codes"][0]).json()["data"]
    assert len(audits(uid, "auth.notice_seen")) == 1
    # it is in their access history as something somebody else did
    view = h.client.get("/api/account/history?actor=others&limit=100", headers=headers).json()["data"]
    assert "operator.account_recovery" in {e["action"] for e in view["events"] if e["type"] == "event"}


def test_operator_recovery_refuses_what_it_should_and_changes_nothing(h):
    uid, _secret, _codes = enroll(h, "refuse@example.test")
    before = tuple(auth_mod.user_by_id(uid))
    for call in (lambda: auth_mod.operator_recover("u_nobody"),
                 lambda: auth_mod.operator_recover(uid, ttl_s=10),
                 lambda: auth_mod.operator_recover(uid, ttl_s=30 * 24 * 3600)):
        with pytest.raises(auth_mod.RecoveryRefused):
            call()
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
    with pytest.raises(auth_mod.RecoveryRefused):
        auth_mod.operator_recover(uid)
    with db.tx(con):
        con.execute("UPDATE users SET disabled=0 WHERE id=?", (uid,))
    assert tuple(auth_mod.user_by_id(uid)) == before
    assert not audits(uid, "operator.account_recovery")


def test_a_sign_in_without_a_notice_has_the_same_answer_as_before(h):
    """The frozen session shape (ERRATA E6) only grows when there is a notice."""
    email = "plain@example.test"
    _uid, secret, _codes = enroll(h, email)
    data = sign_in(h, email, PW, good(secret)).json()["data"]
    assert set(data) == {"user", "csrf", "expires", "expires_abs", "onboarding_state"}


def test_account_recovery_is_not_reachable_over_http():
    """Structural: nothing under balm/ calls operator_recover (so no route can),
    and no route path mentions recovery of an account. The host tool does."""
    callers = [str(path.relative_to(ROOT)) for path in sorted((ROOT / "balm").rglob("*.py"))
               if re.search(r"operator_recover\(", path.read_text()) and path.name != "auth.py"]
    assert callers == []
    assert len(re.findall(r"operator_recover\(", (ROOT / "balm/core/auth.py").read_text())) == 1, "only its definition"
    assert "auth.operator_recover(" in (ROOT / "deploy/account_tool.py").read_text()
    paths = {r.path for r in auth_mod.build_routes()} | {r.path for r in admin_mod.build_routes()}
    assert not [p for p in paths if re.search(r"/(recover|operator)([/-]|$)", p)]


# ======================================================================= B5
def expire(token):
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE invites SET expires=? WHERE token_hash=?",
                    ((datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds"),
                     __import__("hashlib").sha256(token.encode()).hexdigest()))


def revoke(token):
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE invites SET revoked=1 WHERE token_hash=?",
                    (__import__("hashlib").sha256(token.encode()).hexdigest(),))


SECRET_NAME = "Synthetic Typed Name Zq7"


@pytest.mark.parametrize("case, password, rule", [
    ("common", "passwordpassword", "password_common"),
    ("short", "short-1", "password_too_short"),
    ("email", "refusedperson-is-my-name-9", "password_has_email"),
    ("blank", " " * 14, "password_blank"),
    ("long", "x1" * 600, "password_too_long"),
    ("unknown", PW, "invite_unknown"),
    ("expired", PW, "invite_expired"),
    ("revoked", PW, "invite_revoked"),
    ("used", PW, "invite_used"),
    ("no-token", PW, "token_missing"),
])
def test_a_refused_invite_acceptance_leaves_a_reason_code_and_tells_the_person(h, case, password, rule):
    email = "refusedperson@example.test"
    token = invite(h, email)
    sent = token
    if case == "unknown":
        sent = "not-the-token-that-was-issued"
    elif case == "expired":
        expire(token)
    elif case == "revoked":
        revoke(token)
    elif case == "used":
        assert post(h, "/api/auth/invite/accept", {"token": token, "password": PW, "display_name": "First"}).status_code == 200
    elif case == "no-token":
        sent = ""
    before = audit_mod.last_seq()
    r = post(h, "/api/auth/invite/accept", {"token": sent, "password": password, "display_name": SECRET_NAME})
    assert r.status_code == 400, r.text
    error = r.json()["error"]
    # the person: the usual code and sentence, plus which rule it was
    assert error["code"] == "bad_request" and error["rule"] == rule and error["message"]
    # the audit trail: exactly one entry, the same reason, nothing that was typed
    rows = db.get_db().execute("SELECT * FROM audit_log WHERE seq>? ORDER BY seq", (before,)).fetchall()
    assert [row["action"] for row in rows] == ["auth.invite_reject"]
    row = rows[0]
    assert json.loads(row["meta_json"]) == {"reason": rule}
    assert row["subject_user_id"] is None and row["actor_id"] is None
    known = case not in ("unknown", "no-token")
    assert (row["target_type"], bool(row["target_id"])) == (("invite", True) if known else (None, False))
    mirror = "".join(p.read_text() for p in sorted((Path(h.settings.data_dir) / "audit").glob("audit-*.jsonl")))
    written = " ".join(str(value) for value in tuple(row)) + mirror
    for typed in (password, SECRET_NAME, token, sent or "\x00", email):
        assert typed not in written
    assert audit_mod.verify_chain().ok
    # a refused password does not use the invite up
    if rule.startswith("password_"):
        assert post(h, "/api/auth/invite/accept", {"token": token, "password": PW,
                                                   "display_name": "Second Try"}).status_code == 200


def test_every_password_rule_has_a_name_the_pages_know():
    """Structural: a rule added to the password policy must get its sentence
    on the sign-in page, or the person is told nothing useful."""
    source = (ROOT / "balm/core/auth.py").read_text()
    raised = set(re.findall(r'raise PasswordRule\(\s*"([a-z_]+)"', source))
    assert raised == set(auth_mod.PASSWORD_RULES)
    assert "raise BadRequest(" not in source[source.index("def check_password_policy"):source.index("def hash_password")]
    page = (ROOT / "static/shell/login.js").read_text()
    for rule in sorted(raised):
        assert f"password_{rule}:" in page, rule
    for rule in auth_mod.INVITE_REFUSALS:
        assert f"{rule}:" in page, rule


# ============================================== the invite link, as it opens
DEAD_KEYS = {"code", "message", "rule"}


@pytest.mark.parametrize("state, rule", [
    ("unknown", "invite_unknown"), ("used", "invite_used"),
    ("expired", "invite_expired"), ("revoked", "invite_revoked"),
])
def test_an_invite_link_that_cannot_be_used_says_which_it_is_as_the_page_opens(h, state, rule):
    """The page asks GET /api/auth/invite/<token> when it opens. Every dead
    link gets ONE answer shape: 404 not_found, a fixed sentence and the reason
    as `rule`; never an address, a role, a time or anybody's name."""
    email = "opener@example.test"
    token = invite(h, email)
    sent = token
    if state == "unknown":
        sent = "not-the-token-that-was-issued"
    elif state == "used":
        assert post(h, "/api/auth/invite/accept", {"token": token, "password": PW, "display_name": "First"}).status_code == 200
    elif state == "expired":
        expire(token)
    else:
        revoke(token)
    before = audit_mod.last_seq()
    r = h.client.get(f"/api/auth/invite/{sent}")
    assert r.status_code == 404, r.text
    body = r.json()
    assert set(body) == {"ok", "error"} and body["ok"] is False
    assert set(body["error"]) == DEAD_KEYS, "the same shape whatever the reason"
    assert body["error"]["code"] == "not_found" and body["error"]["rule"] == rule
    assert body["error"]["message"] == auth_mod.INVITE_REFUSALS[rule]
    assert r.headers["cache-control"] == "no-store"
    for private in (email, "opener", "member", "Synthetic Person", token, "u_", "i_", "202"):
        assert private not in r.text, private
    rows = db.get_db().execute("SELECT * FROM audit_log WHERE seq>? ORDER BY seq", (before,)).fetchall()
    if state == "unknown":
        # anybody can ask for any address: that must not grow the audit trail
        assert rows == []
    else:
        # a real invite: the trace a refused acceptance leaves, by reason
        assert [row["action"] for row in rows] == ["auth.invite_reject"]
        row = rows[0]
        assert json.loads(row["meta_json"]) == {"reason": rule}
        assert row["actor_id"] is None and row["subject_user_id"] is None
        assert row["target_type"] == "invite" and re.fullmatch(r"i_[0-9a-f]{16}", row["target_id"])
        assert email not in " ".join(str(value) for value in tuple(row))
    assert audit_mod.verify_chain().ok
    # and the accept route gives the same reason for the same link
    again = post(h, "/api/auth/invite/accept", {"token": sent, "password": PW, "display_name": "Late"})
    assert again.status_code == 400 and again.json()["error"]["rule"] == rule


def test_a_usable_invite_link_answers_as_before_and_writes_nothing(h):
    token = invite(h, "welcome@example.test", role="clinician")
    before = audit_mod.last_seq()
    r = h.client.get(f"/api/auth/invite/{token}")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "data": {"email": "welcome@example.test", "role": "clinician"}}
    assert audit_mod.last_seq() == before
    # the page itself is served for any token: it is the answer above that decides what it shows
    for path in (f"/invite/{token}", "/invite/not-the-token-that-was-issued"):
        page = h.client.get(path)
        assert page.status_code == 200 and "/static/shell/login.js" in page.text


def test_every_dead_invite_answer_is_built_in_one_place_with_one_shape():
    """Structural: a new reason, or a new field in the answer, has to go
    through the two builders that this test reads."""
    source = (ROOT / "balm/core/auth.py").read_text()
    peek = source[source.index("def h_invite_peek"):source.index("def _refused")]
    assert peek.count("return ok(") == 1 and peek.count('invite["email"]') == 1, "the address is only in the usable answer"
    assert peek.count("JSONResponse(") == 1 and peek.count("return _refused(") == 1
    assert '{"code": "not_found", "message": INVITE_REFUSALS[rule], "rule": rule}' in peek
    assert set(auth_mod.INVITE_REFUSALS) == {"invite_unknown", "invite_used", "invite_expired", "invite_revoked",
                                             "account_exists"}  # ERRATA E37
    for sentence in auth_mod.INVITE_REFUSALS.values():
        assert "@" not in sentence and not re.search(r"\d", sentence)
    page = (ROOT / "static/shell/login.js").read_text()
    said = page[page.index("export function deadInviteText"):page.index("/** Said when sign-in is paused")]
    for rule in auth_mod.INVITE_REFUSALS:
        assert f"{rule}:" in said, rule
