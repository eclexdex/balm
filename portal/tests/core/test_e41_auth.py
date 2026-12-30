"""ERRATA E41, sign-in and the Account re-checks (bug hunt of 24 November 2026).

1. reenroll-pending-password-only-signin. Starting a new authenticator
   un-enrolled the account until a code from the new one was confirmed (for
   good after one mistyped code or a closed tab): the password alone then got
   the new secret at sign-in, a session and new recovery codes. Now nothing
   changes until the new one is confirmed: the account keeps its own
   authenticator and recovery codes, the new secret waits apart, sealed.
2. regen-then-reenroll-without-code. New recovery codes asked for the password
   alone, and a recovery code starts a new authenticator, so a signed-in
   session plus the password replaced the authenticator with no code at all.
   New recovery codes now need the code from the app (or a recovery code).
3. session-touch-blocks-event-loop. Looking up a session slides its idle
   deadline, a database write; it ran on the event loop, so a write lock held
   elsewhere froze every request of the server. It now runs in the thread
   pool, and a lock held past the busy timeout skips that one slide instead of
   failing the request.
4. non-ascii-digits-totp-500. A code typed in other digits (full-width from an
   input method, Arabic-Indic) answered 500 and counted toward the pause. Such
   digits are read as the digits they are.

Synthetic accounts only.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from balm.core import auth as auth_mod
from balm.core import db, jobs as jobs_mod, sessions, totp as totp_mod

PW = "correct-horse-battery-9"


# ------------------------------------------------------------------ helpers
def anon(h, method, path, *, json=None, headers=None):
    hdr = {"Origin": h.settings.public_origin}
    hdr.update(headers or {})
    return getattr(h.client, method)(path, json=json, headers=hdr)


def make_invite(h, email):
    admin = h.login("admin")
    r = admin.post("/api/admin/invites", json={"email": email, "role": "member",
                                               "display_name": "Test Member One"})
    assert r.status_code == 200, r.text
    return r.json()["data"]["link"].rsplit("/", 1)[1]


def enroll(h, email):
    """A real account through the real doors: (user id, secret, recovery codes).
    Set-up uses the step before now, so the current code stays free."""
    r = anon(h, "post", "/api/auth/invite/accept",
             json={"token": make_invite(h, email), "password": PW, "display_name": "Test Member One"})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    r = anon(h, "post", "/api/auth/totp",
             json={"challenge": d["challenge"],
                   "code": totp_mod.totp_at(d["secret"], (int(time.time()) // 30 - 1) * 30)})
    assert r.status_code == 200, r.text
    return auth_mod.user_by_email(email)["id"], d["secret"], r.json()["data"]["recovery_codes"]


def code_now(secret, ahead=0):
    return totp_mod.totp_at(secret, int(time.time()) + 30 * ahead)


def wrong_code(secret):
    taken = {totp_mod.totp_at(secret, int(time.time()) + 30 * k) for k in range(-3, 4)}
    return next(c for c in ("000000", "111111", "222222", "333333", "444444") if c not in taken)


def password_step(h, email):
    return anon(h, "post", "/api/auth/login", json={"email": email, "password": PW})


def sign_in(h, email, code):
    """Password, then the code step with `code`: the code step's answer."""
    r = password_step(h, email)
    assert r.status_code == 200, r.text
    assert r.json()["data"]["step"] == "totp", r.json()["data"]
    return anon(h, "post", "/api/auth/totp", json={"challenge": r.json()["data"]["challenge"], "code": code})


def signed_in_headers(r):
    assert r.status_code == 200, r.text
    sid = r.headers["set-cookie"].split("__Host-balm_s=", 1)[1].split(";", 1)[0]
    return {"Cookie": f"__Host-balm_s={sid}", "X-BALM-CSRF": r.json()["data"]["csrf"]}


def unused_codes(uid):
    return db.get_db().execute(
        "SELECT COUNT(*) FROM recovery_codes WHERE user_id=? AND used=0", (uid,)).fetchone()[0]


def waiting(uid):
    return db.get_db().execute("SELECT * FROM enrollments WHERE user_id=?", (uid,)).fetchall()


# ===================================== 1. a new authenticator changes nothing
@pytest.mark.parametrize("mistype", [False, True])
def test_the_password_alone_never_signs_in_while_a_new_authenticator_waits(harness, mistype):
    h = harness
    email = f"member-e41-wait-{int(mistype)}@synthetic.test"
    uid, secret, old_codes = enroll(h, email)
    owner = signed_in_headers(sign_in(h, email, code_now(secret)))
    r = anon(h, "post", "/api/account/totp/re-enroll", headers=owner,
             json={"password": PW, "code": code_now(secret, 1)})
    assert r.status_code == 200, r.text
    started = r.json()["data"]
    new_secret, token = started["secret"], started["enroll_token"]
    assert started["step"] == "enroll" and new_secret != secret and "<svg" in started["qr_svg"]
    if mistype:
        # one mistyped code on Account: refused, and the change can still be finished
        r = anon(h, "post", "/api/account/totp/confirm", headers=owner,
                 json={"token": token, "code": wrong_code(new_secret)})
        assert r.status_code == 400 and "did not match" in r.json()["error"]["message"]

    # the account still has its own authenticator
    row = auth_mod.user_by_id(uid)
    assert row["totp_enrolled"] == 1 and auth_mod.get_totp_secret(row) == secret
    # someone who has only the password gets the ordinary code step, and no secret
    r = password_step(h, email)
    assert r.status_code == 200 and r.json()["data"]["step"] == "totp", r.json()["data"]
    assert "secret" not in r.json()["data"] and "qr_svg" not in r.json()["data"]
    # and a code from the new, unconfirmed secret signs nobody in
    r = anon(h, "post", "/api/auth/totp",
             json={"challenge": r.json()["data"]["challenge"], "code": code_now(new_secret)})
    assert r.status_code == 401 and r.json()["error"]["code"] == "code_rejected"
    # the owner's recovery codes still work meanwhile
    assert unused_codes(uid) == len(old_codes)
    assert sign_in(h, email, old_codes[0]).status_code == 200

    # the owner confirms the new one: it takes over, with new recovery codes
    r = anon(h, "post", "/api/account/totp/confirm", headers=owner,
             json={"token": token, "code": code_now(new_secret)})
    assert r.status_code == 200, r.text
    new_codes = r.json()["data"]["recovery_codes"]
    assert len(new_codes) == 10 and not set(new_codes) & set(old_codes)
    row = auth_mod.user_by_id(uid)
    assert row["totp_enrolled"] == 1 and auth_mod.get_totp_secret(row) == new_secret
    assert waiting(uid) == []
    # from now on the new authenticator signs in; the old recovery codes do not
    assert sign_in(h, email, code_now(new_secret, 1)).status_code == 200
    assert sign_in(h, email, old_codes[1]).status_code == 401
    # and the token is spent
    r = anon(h, "post", "/api/account/totp/confirm", headers=owner,
             json={"token": token, "code": code_now(new_secret, 1)})
    assert r.status_code == 400


def test_the_sign_in_page_confirms_a_waiting_authenticator_and_a_wrong_code_keeps_it(harness):
    """The sign-in page's "help me set up a new one" (login.js) confirms on its
    own set-up step, /api/auth/totp: like a first set-up there, a wrong code
    keeps the token and is not counted, a recovery code is the wrong kind."""
    h = harness
    email = "member-e41-signin-page@synthetic.test"
    uid, secret, codes = enroll(h, email)
    owner = signed_in_headers(sign_in(h, email, codes[0]))          # lost phone: a recovery code
    r = anon(h, "post", "/api/account/totp/re-enroll", headers=owner, json={"password": PW, "code": codes[1]})
    assert r.status_code == 200, r.text
    started = r.json()["data"]

    def confirm(code):
        return anon(h, "post", "/api/auth/totp", json={"challenge": started["enroll_token"], "code": code})

    r = confirm(codes[2])
    assert r.status_code == 400 and r.json()["error"]["message"] == "confirm enrollment with a TOTP code first"
    r = confirm(wrong_code(started["secret"]))
    assert r.status_code == 401 and r.json()["error"]["code"] == "code_rejected"
    assert auth_mod._fail_count(auth_mod.CODE_KIND, uid) == 0, "set-up is not counted"
    # meanwhile the account's own authenticator still signs in
    assert sign_in(h, email, code_now(secret)).status_code == 200
    r = confirm(code_now(started["secret"]))
    assert r.status_code == 200, r.text
    assert len(r.json()["data"]["recovery_codes"]) == 10 and r.json()["data"]["csrf"]
    assert auth_mod.get_totp_secret(auth_mod.user_by_id(uid)) == started["secret"]
    # once only
    r = confirm(code_now(started["secret"], 1))
    assert r.status_code == 401 and r.json()["error"]["code"] == "auth_required"


def test_starting_again_replaces_the_waiting_authenticator(harness):
    h = harness
    email = "member-e41-again@synthetic.test"
    uid, secret, _codes = enroll(h, email)
    owner = h.login("member", email=email)
    first = owner.post("/api/account/totp/re-enroll", json={"password": PW, "code": code_now(secret)})
    second = owner.post("/api/account/totp/re-enroll", json={"password": PW, "code": code_now(secret, 1)})
    assert first.status_code == 200 and second.status_code == 200
    first, second = first.json()["data"], second.json()["data"]
    assert len(waiting(uid)) == 1
    r = owner.post("/api/account/totp/confirm", json={"token": first["enroll_token"], "code": code_now(first["secret"])})
    assert r.status_code == 400, "the first QR code no longer confirms anything"
    assert auth_mod.get_totp_secret(auth_mod.user_by_id(uid)) == secret
    r = owner.post("/api/account/totp/confirm", json={"token": second["enroll_token"], "code": code_now(second["secret"])})
    assert r.status_code == 200, r.text
    assert auth_mod.get_totp_secret(auth_mod.user_by_id(uid)) == second["secret"]


def test_a_waiting_authenticator_runs_out_and_changes_nothing(harness):
    h = harness
    email = "member-e41-runs-out@synthetic.test"
    uid, secret, _codes = enroll(h, email)
    owner = h.login("member", email=email)
    started = owner.post("/api/account/totp/re-enroll", json={"password": PW, "code": code_now(secret)}).json()["data"]
    con = db.get_db()
    with db.tx(con):
        past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(timespec="seconds")
        con.execute("UPDATE enrollments SET expires=? WHERE user_id=?", (past, uid))
    for path, body in (("/api/account/totp/confirm", {"token": started["enroll_token"]}),
                       ("/api/auth/enroll/confirm", {"enroll_token": started["enroll_token"]})):
        r = owner.post(path, json={**body, "code": code_now(started["secret"])})
        assert r.status_code == 400 and "expired" in r.json()["error"]["message"], path
    r = anon(h, "post", "/api/auth/totp", json={"challenge": started["enroll_token"], "code": code_now(started["secret"])})
    assert r.status_code == 401
    row = auth_mod.user_by_id(uid)
    assert row["totp_enrolled"] == 1 and auth_mod.get_totp_secret(row) == secret
    assert sign_in(h, email, code_now(secret, 1)).status_code == 200


def test_operator_recovery_and_account_deletion_end_a_waiting_authenticator(harness):
    h = harness
    email = "member-e41-recovered@synthetic.test"
    uid, secret, _codes = enroll(h, email)
    owner = h.login("member", email=email)
    started = owner.post("/api/account/totp/re-enroll", json={"password": PW, "code": code_now(secret)}).json()["data"]
    auth_mod.operator_recover(uid)
    assert waiting(uid) == []
    r = anon(h, "post", "/api/auth/enroll/confirm",
             json={"enroll_token": started["enroll_token"], "code": code_now(started["secret"])})
    assert r.status_code == 400
    assert auth_mod.user_by_id(uid)["totp_enrolled"] == 0, "the operator's wipe stands"
    # account deletion clears it as well (core rows: enrollments)
    con = db.get_db()
    with db.tx(con):
        auth_mod._erase_core_rows(con, uid, email)
    assert waiting(uid) == []


def test_the_waiting_secret_is_sealed_at_rest(harness):
    h = harness
    email = "member-e41-sealed@synthetic.test"
    uid, secret, _codes = enroll(h, email)
    owner = h.login("member", email=email)
    started = owner.post("/api/account/totp/re-enroll", json={"password": PW, "code": code_now(secret)}).json()["data"]
    rows = waiting(uid)
    assert len(rows) == 1
    stored = rows[0]["secret"]
    raw = stored.encode() if isinstance(stored, str) else bytes(stored)
    assert started["secret"].encode() not in raw and started["secret"].lower().encode() not in raw.lower()
    import hashlib
    assert rows[0]["token_hash"] == hashlib.sha256(started["enroll_token"].encode()).hexdigest()
    assert started["enroll_token"].encode() not in raw


# ===================== 2. new recovery codes need the code, not the password alone
def test_new_recovery_codes_need_the_code_as_well_as_the_password(harness):
    h = harness
    email = "member-e41-regen@synthetic.test"
    uid, secret, old_codes = enroll(h, email)
    session = signed_in_headers(sign_in(h, email, code_now(secret)))

    def regenerate(body):
        return anon(h, "post", "/api/account/recovery/regenerate", headers=session, json=body)

    for body in ({"password": PW}, {"password": PW, "code": ""}, {"password": PW, "code": wrong_code(secret)}):
        r = regenerate(body)
        assert r.status_code == 403 and r.json()["error"]["code"] == "reauth_failed", (body, r.text)
        assert r.json()["error"]["message"] == auth_mod.REAUTH_CODE
    r = regenerate({"password": PW, "code": "abcde-fghij"})
    assert r.status_code == 403 and r.json()["error"]["message"] == auth_mod.REAUTH_RECOVERY
    # a wrong code counts like one on the other re-checks
    assert auth_mod._fail_count("reauth_code", uid) == 4
    assert unused_codes(uid) == len(old_codes), "nothing was changed"
    # with the code from the app: new codes, and the wrong codes are forgotten
    r = regenerate({"password": PW, "code": code_now(secret, 1)})
    assert r.status_code == 200, r.text
    first = r.json()["data"]["recovery_codes"]
    assert len(first) == 10 and not set(first) & set(old_codes)
    assert auth_mod._fail_count("reauth_code", uid) == 0
    # with one of the recovery codes (phone lost): it is used, the rest are replaced
    r = regenerate({"password": PW, "code": first[0]})
    assert r.status_code == 200, r.text
    second = r.json()["data"]["recovery_codes"]
    assert not set(second) & set(first)
    # a wrong password is still said as a wrong password
    r = regenerate({"password": "wrong-password-99", "code": code_now(secret)})
    assert r.status_code == 403 and r.json()["error"]["message"] == auth_mod.REAUTH_PASSWORD


def test_a_session_and_the_password_cannot_replace_the_authenticator(harness):
    """The case of the bug hunt: a signed-in browser with the password saved
    (a borrowed laptop). Before: new codes for the password, one of them to
    start a new authenticator, confirm it, and the owner's own app no longer
    signs in."""
    h = harness
    email = "member-e41-borrowed@synthetic.test"
    uid, secret, _codes = enroll(h, email)
    borrowed = signed_in_headers(sign_in(h, email, code_now(secret)))
    r = anon(h, "post", "/api/account/recovery/regenerate", headers=borrowed, json={"password": PW})
    assert r.status_code == 403 and "recovery_codes" not in (r.json().get("data") or {})
    for code in ("", "abcdefgh-jkmnpqrs"):
        r = anon(h, "post", "/api/account/totp/re-enroll", headers=borrowed, json={"password": PW, "code": code})
        assert r.status_code == 403, r.text
    assert waiting(uid) == []
    assert auth_mod.get_totp_secret(auth_mod.user_by_id(uid)) == secret
    assert sign_in(h, email, code_now(secret, 1)).status_code == 200, "the owner's app still signs in"


# ====================== 3. a session look-up never holds up the whole server
def _hold_write_lock(path, seconds, started):
    con = sqlite3.connect(path, isolation_level=None, timeout=30)
    try:
        con.execute("BEGIN IMMEDIATE")
        started.set()
        time.sleep(seconds)
        con.execute("COMMIT")
    finally:
        con.close()


def test_a_write_lock_held_elsewhere_does_not_hold_up_other_requests(harness):
    """A stored file is written and synced inside its row's transaction, so a
    big one holds the write lock for seconds. A signed-in request waits for it
    (its look-up slides the idle deadline); a request of somebody else must not
    wait behind that request."""
    h = harness
    ac = h.login("member", email="member-e41-lock@synthetic.test")
    path = str(h.tmpdir / "data" / "balm.db")
    seen = {}

    def signed_in():
        r = ac.get("/api/auth/session")
        seen["signed_in"] = r.status_code

    started = threading.Event()
    holder = threading.Thread(target=_hold_write_lock, args=(path, 2.5, started))
    holder.start()
    assert started.wait(10)
    waiting_request = threading.Thread(target=signed_in)
    waiting_request.start()
    time.sleep(0.3)                 # the signed-in request now waits for the lock
    t0 = time.monotonic()
    css = h.client.get("/static/kit/balm.css")
    took = time.monotonic() - t0
    waiting_request.join(30)
    holder.join(30)
    assert css.status_code == 200
    assert took < 1.0, f"a signed-out request waited {took:.2f} s behind another request's session look-up"
    assert seen["signed_in"] == 200, "the signed-in request went ahead once the lock was free"


def test_a_lock_past_the_busy_timeout_skips_the_slide_and_keeps_the_session(harness):
    """Held past the busy timeout (15 s in production, 0.2 s here), the slide of
    the idle deadline cannot be written. That one slide is skipped: the session
    was live when read, so the request goes ahead. Before, the look-up raised and
    the browser got a plain-text 500."""
    h = harness
    ac = h.login("member", email="member-e41-busy@synthetic.test")
    gone = h.login("member", email="member-e41-busy-gone@synthetic.test")
    sessions.revoke(gone.sid)
    off = h.login("member", email="member-e41-busy-off@synthetic.test")
    path = str(h.tmpdir / "data" / "balm.db")
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE users SET disabled=1 WHERE id=?", (off.user["id"],))
    con.execute("PRAGMA busy_timeout=200")
    started = threading.Event()
    holder = threading.Thread(target=_hold_write_lock, args=(path, 2.0, started))
    holder.start()
    assert started.wait(10)
    try:
        t0 = time.monotonic()
        kept = sessions.get_valid(ac.sid, idle_s=h.settings.session_idle_s, abs_s=h.settings.session_abs_s)
        took = time.monotonic() - t0
        revoked = sessions.get_valid(gone.sid, idle_s=h.settings.session_idle_s, abs_s=h.settings.session_abs_s)
        disabled = sessions.get_valid(off.sid, idle_s=h.settings.session_idle_s, abs_s=h.settings.session_abs_s)
    finally:
        holder.join(30)
        con.execute("PRAGMA busy_timeout=15000")
    assert kept is not None and kept["user_id"] == ac.user["id"]
    assert took < 1.5, "it waited for the busy timeout, not for the lock"
    assert revoked is None, "a revoked session is still refused"
    assert disabled is None, "so is the session of a disabled account"
    # the next look-up slides it as before
    row = sessions.get_valid(ac.sid, idle_s=h.settings.session_idle_s, abs_s=h.settings.session_abs_s)
    assert row is not None


def test_a_session_revoked_while_the_look_up_waited_is_refused(harness):
    """The lock is held past the busy timeout and, while this request waits, the
    session is revoked and committed (sign out everywhere, a password change, the
    admin's revoke). The skipped slide must not turn into honouring the row that
    was read before the wait: the session is read again."""
    h = harness
    ac = h.login("member", email="member-e41-busy-revoked@synthetic.test")
    path = str(h.tmpdir / "data" / "balm.db")
    key = sessions.hash_sid(ac.sid)
    con = db.get_db()
    con.execute("PRAGMA busy_timeout=400")
    started = threading.Event()

    def holder():
        c = sqlite3.connect(path, isolation_level=None, timeout=30)
        try:
            c.execute("BEGIN IMMEDIATE")
            started.set()
            time.sleep(0.1)  # the look-up is waiting by now
            c.execute("UPDATE sessions SET revoked=1 WHERE id=?", (key,))
            c.execute("COMMIT")  # the revocation is committed
            c.execute("BEGIN IMMEDIATE")  # and the next writer takes the lock at once
            time.sleep(1.5)
            c.execute("COMMIT")
        finally:
            c.close()

    t = threading.Thread(target=holder)
    t.start()
    assert started.wait(10)
    try:
        row = sessions.get_valid(ac.sid, idle_s=h.settings.session_idle_s, abs_s=h.settings.session_abs_s)
    finally:
        t.join(30)
        con.execute("PRAGMA busy_timeout=15000")
    assert row is None, "a session revoked during the wait was honoured"


# ============================ 4. codes typed in other digits are read as digits
def _in_digits(code, zero):
    return "".join(chr(ord(zero) + int(c)) for c in code)


FULL_WIDTH, ARABIC_INDIC = "０", "٠"


@pytest.mark.parametrize("zero", [FULL_WIDTH, ARABIC_INDIC])
def test_a_code_in_other_digits_is_read_as_those_digits(zero):
    secret = totp_mod.generate_secret()
    t = 1_800_000_000
    right = totp_mod.totp_at(secret, t)
    assert totp_mod.verify(secret, _in_digits(right, zero), at=t) == (True, t // 30)
    wrong = "".join(str((int(c) + 1) % 10) for c in right)
    assert totp_mod.verify(secret, _in_digits(wrong, zero), at=t) == (False, 0)
    # other characters that are digits of a sort, or not digits: a wrong code, never an error
    for typed in ("¹²³⁴⁵⁶", "①②③④⑤⑥", "12345١x", "é" * 6):
        assert totp_mod.verify(secret, typed, at=t) == (False, 0), typed


@pytest.mark.parametrize("zero", [FULL_WIDTH, ARABIC_INDIC])
def test_codes_in_other_digits_on_every_screen_that_asks_for_one(harness, zero):
    """The sign-in code step, the reset page, a new authenticator, account
    deletion: a wrong code in other digits is a wrong code (it was a 500), and
    the right code in other digits works."""
    h = harness
    # No job is submitted here. Stop the idle job workers so their polling
    # cannot make account deletion's checkpoint answer "busy" (409) before
    # its code is looked at (as tests/core/test_reauth_limit.py does).
    jobs_mod.stop()
    email = f"member-e41-digits-{ord(zero):x}@synthetic.test"
    uid, secret, _codes = enroll(h, email)
    wrong = _in_digits(wrong_code(secret), zero)
    r = sign_in(h, email, wrong)
    assert r.status_code == 401 and r.json()["error"]["code"] == "code_rejected", r.text
    assert auth_mod._fail_count(auth_mod.CODE_KIND, uid) == 1
    # the right code, typed the same way, signs in
    r = sign_in(h, email, _in_digits(code_now(secret), zero))
    assert r.status_code == 200, r.text
    session = signed_in_headers(r)
    # the reset page's code
    link = h.login("admin").post(f"/api/admin/users/{uid}/reset-link", json={}).json()["data"]["link"]
    r = anon(h, "post", "/api/auth/reset/accept",
             json={"token": link.rsplit("/", 1)[1], "password": "a-new-synthetic-pass-42", "code": wrong})
    assert r.status_code == 401 and r.json()["error"]["code"] == "code_rejected", r.text
    # the Account re-checks that ask for a code
    for path in ("/api/account/totp/re-enroll", "/api/account/delete", "/api/account/recovery/regenerate"):
        r = anon(h, "post", path, headers=session, json={"password": PW, "code": wrong})
        assert r.status_code == 403 and r.json()["error"]["code"] == "reauth_failed", (path, r.text)
        assert r.json()["error"]["message"] == auth_mod.REAUTH_CODE, path
    assert auth_mod.user_by_id(uid)["disabled"] == 0
