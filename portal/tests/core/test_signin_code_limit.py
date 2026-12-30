"""The code step of sign-in: an attempt limit, and a wrong code can be typed again.

The second step of sign-in asks for the authenticator code or a recovery code.
Two rules, both in `balm.core.auth`:

1. Wrong codes are counted per ACCOUNT. After 5 inside 15 minutes the step is
   paused for 15 minutes: a code is refused with 429 `code_locked` and a plain
   sentence that says how long to wait, before the code is looked at. The
   password step says the same once the password was right, and nothing sooner,
   so the pause never shows which emails have an account. The pause is audited
   once, when it starts. A code that is accepted clears the count; a right
   password alone does not (the person guessing has the password).
2. A wrong code no longer spends the sign-in challenge (401 `code_rejected`):
   the next try goes out on the same challenge, until a code is accepted, the
   challenge's own time runs out, or the wrong code that starts the pause. A
   used one-time code is still never accepted twice and a recovery code still
   works once.

The first set-up of an authenticator goes through the same endpoint: its
challenge lives through a wrong code too, but set-up is not counted or paused
(whoever holds a set-up challenge was sent the authenticator secret with it).

Synthetic accounts only.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta

import pytest

from balm.core import auth as auth_mod
from balm.core import db as db_mod
from balm.core import totp as totp_mod
from balm.core import web as web_mod
from balm.lanes.account import engine as account_engine

PW = "correct-horse-battery-9"          # the harness's synthetic password
WRONG_PW = "wrong-password-99"
PAUSED_15 = ("Too many wrong codes. To keep your account safe, sign-in is paused."
             " Try again in 15 minutes.")


# ------------------------------------------------------------------ helpers
def _post(h, path, body):
    return h.client.post(path, json=body, headers={"Origin": h.settings.public_origin})


def _account(h, email):
    """An enrolled account: (signed-in client from the harness, user id, secret)."""
    u = h.login("member", email=email)
    return u, u.user["id"], auth_mod.get_totp_secret(auth_mod.user_by_email(email))


def _password(h, email, password=PW):
    return _post(h, "/api/auth/login", {"email": email, "password": password})


def _challenge(h, email):
    r = _password(h, email)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["step"] == "totp"
    return data["challenge"]


def _code(h, challenge, code):
    return _post(h, "/api/auth/totp", {"challenge": challenge, "code": code})


def _good(secret, ahead=0):
    """The code of the current time step (`ahead=1`: the next one, which the
    server also takes). Only these two are used for a right code, so a test
    stays right when the clock crosses into the next step half way through."""
    return totp_mod.totp_at(secret, int(time.time()) + 30 * ahead)


def _bad(secret, n=1):
    """`n` different six-digit codes that are wrong now and for the steps around now."""
    near = {totp_mod.totp_at(secret, int(time.time()) + 30 * d) for d in range(-3, 4)}
    out = [c for c in (f"{i:06d}" for i in range(100000, 100000 + n + len(near))) if c not in near]
    return out[:n]


def _counted(uid):
    """Tries on record for this account's code step (rows are keyed by an HMAC of the id)."""
    return db_mod.get_db().execute(
        "SELECT COUNT(*) AS c FROM login_fails WHERE kind=? AND key_hmac=?",
        (auth_mod.CODE_KIND, auth_mod._key_hmac(auth_mod.CODE_KIND, uid))).fetchone()["c"]


def _age(seconds):
    """Let time pass: move every counted code try `seconds` into the past."""
    con = db_mod.get_db()
    rows = con.execute("SELECT id, ts FROM login_fails WHERE kind=?", (auth_mod.CODE_KIND,)).fetchall()
    with db_mod.tx(con):
        for r in rows:
            then = datetime.fromisoformat(r["ts"]) - timedelta(seconds=seconds)
            con.execute("UPDATE login_fails SET ts=? WHERE id=?",
                        (then.isoformat(timespec="seconds"), r["id"]))


def _audits(uid, action="auth.code_locked"):
    return db_mod.get_db().execute(
        "SELECT COUNT(*) AS c FROM audit_log WHERE action=? AND subject_user_id=?",
        (action, uid)).fetchone()["c"]


def _challenges(uid):
    return db_mod.get_db().execute(
        "SELECT COUNT(*) AS c FROM login_challenges WHERE user_id=?", (uid,)).fetchone()["c"]


def _step_used(uid):
    return db_mod.get_db().execute(
        "SELECT totp_step_used FROM users WHERE id=?", (uid,)).fetchone()["totp_step_used"]


def _assert_wrong(r):
    """A wrong code that may be typed again: 401 `code_rejected`, no session."""
    assert r.status_code == 401, r.text
    assert r.json() == {"ok": False, "error": {"code": "code_rejected", "message": "invalid code"}}
    assert "set-cookie" not in r.headers


def _assert_paused(r):
    assert r.status_code == 429, r.text
    err = r.json()["error"]
    assert err["code"] == "code_locked"
    assert "set-cookie" not in r.headers
    return err["message"]


def _assert_signed_in(r, email):
    assert r.status_code == 200, r.text
    assert r.json()["data"]["user"]["email"] == email
    assert "__Host-balm_s=" in r.headers["set-cookie"]


def _assert_challenge_gone(r):
    assert r.status_code == 401, r.text
    assert r.json()["error"] == {"code": "auth_required", "message": "invalid or expired challenge"}
    assert "set-cookie" not in r.headers


def _wrong_codes(h, email, secret, n):
    """`n` wrong codes on one challenge; each is an ordinary wrong code."""
    ch = _challenge(h, email)
    for bad in _bad(secret, n):
        _assert_wrong(_code(h, ch, bad))
    return ch


def _pause(h, email, secret):
    """Five wrong codes: the fifth starts the pause. Returns the fifth answer."""
    ch = _wrong_codes(h, email, secret, 4)
    return _code(h, ch, _bad(secret, 5)[4])


# ------------------------------------------------------------------ the pause
def test_five_wrong_codes_pause_the_code_step_for_the_account(harness):
    h = harness
    email = "paused@example.test"
    u, uid, secret = _account(h, email)
    _other, other_id, other_secret = _account(h, "bystander@example.test")
    recovery = auth_mod.issue_recovery_codes(uid)
    bad = _bad(secret, 5)

    # four wrong codes on one challenge: ordinary wrong codes, each counted
    first = _challenge(h, email)
    for n, code in enumerate(bad[:4], start=1):
        _assert_wrong(_code(h, first, code))
        assert _counted(uid) == n
        assert _audits(uid) == 0
    # the fifth arrives on ANOTHER challenge: the count belongs to the account
    second = _challenge(h, email)
    message = _assert_paused(_code(h, second, bad[4]))
    assert message == PAUSED_15
    assert _counted(uid) == 5
    assert _audits(uid) == 1, "the pause is audited when it starts"
    row = db_mod.get_db().execute(
        "SELECT actor_id, subject_user_id, meta_json FROM audit_log WHERE action='auth.code_locked'").fetchone()
    assert (row["actor_id"], row["subject_user_id"]) == (uid, uid)
    meta = row["meta_json"].replace(" ", "")
    assert '"fails":5' in meta and '"minutes":15' in meta
    assert _audits(uid, "auth.totp_fail") == 5, "each wrong code is still on record"

    # every further code is refused BEFORE it is looked at: the right code too
    assert _assert_paused(_code(h, first, _good(secret))) == PAUSED_15
    assert _step_used(uid) == 0, "the right code was not looked at, so it was not used up"
    assert _assert_paused(_code(h, first, recovery[0])) == PAUSED_15
    assert _assert_paused(_code(h, first, bad[0])) == PAUSED_15
    # the challenge that took the fifth wrong code is over
    _assert_challenge_gone(_code(h, second, _good(secret)))
    # the password step says so too once the password was right, and makes no challenge
    before = _challenges(uid)
    assert _assert_paused(_password(h, email)) == PAUSED_15
    assert _challenges(uid) == before
    # refused tries are neither counted nor audited as a new pause: the wait is not extended
    assert _counted(uid) == 5
    assert _audits(uid) == 1
    # nobody was signed in, and no recovery code was spent
    assert _audits(uid, "auth.session_start") == 0
    assert db_mod.get_db().execute(
        "SELECT COUNT(*) AS c FROM recovery_codes WHERE user_id=? AND used=1", (uid,)).fetchone()["c"] == 0

    # per account, not per address: the same client signs another person in
    r = _code(h, _challenge(h, "bystander@example.test"), _good(other_secret))
    _assert_signed_in(r, "bystander@example.test")
    assert _counted(other_id) == 0
    # it pauses sign-in, not the re-check of a session that is already signed in
    # (new recovery codes need a code as well as the password, ERRATA E41)
    r = u.post("/api/account/recovery/regenerate",
               json={"password": PW, "code": auth_mod.issue_recovery_codes(uid)[0]})
    assert r.status_code == 200 and len(r.json()["data"]["recovery_codes"]) == 10
    assert u.get("/api/auth/session").status_code == 200


def test_the_sentence_is_plain_and_says_how_long_to_wait(harness):
    h = harness
    email = "sentence@example.test"
    _u, uid, secret = _account(h, email)
    message = _assert_paused(_pause(h, email, secret))
    assert message == PAUSED_15
    for jargon in ("lock", "rate", "limit", "auth", "totp", "429", "invalid", "challenge", "attempt"):
        assert jargon not in message.lower(), message
    # the same words at the password step, with the minutes that are left
    _age(6 * 60 + 30)
    assert _assert_paused(_password(h, email)) == PAUSED_15.replace("15 minutes", "9 minutes")
    _age(8 * 60)
    assert _assert_paused(_password(h, email)).endswith("Try again in 1 minute.")
    assert 0 < auth_mod._code_wait_s(uid) <= 60


@pytest.mark.parametrize("wait_s,words", [(900, "15 minutes"), (841, "15 minutes"), (840, "14 minutes"),
                                          (61, "2 minutes"), (60, "1 minute."), (1, "1 minute.")])
def test_the_sentence_counts_in_whole_minutes(wait_s, words):
    message = auth_mod._code_locked_message(wait_s)
    assert message.startswith("Too many wrong codes. To keep your account safe, sign-in is paused.")
    assert f"Try again in {words}" in message and message.endswith(".")
    assert "0 minute" not in message


# ---------------------------------------------------------------- the expiry
def test_the_pause_ends_15_minutes_after_the_last_wrong_code(harness):
    h = harness
    email = "expiry@example.test"
    _u, uid, secret = _account(h, email)
    assert _assert_paused(_pause(h, email, secret)) == PAUSED_15

    _age(14 * 60)                              # 14 minutes later: still paused
    assert _assert_paused(_password(h, email)).endswith("Try again in 1 minute.")
    _age(61)                                   # 15 minutes and a second: open again
    assert auth_mod._code_wait_s(uid) == 0
    ch = _challenge(h, email)
    # a wrong code now is an ordinary wrong code (the old five are too old to count) ...
    _assert_wrong(_code(h, ch, _bad(secret)[0]))
    assert _audits(uid) == 1, "one pause so far, audited once"
    # ... and the right one, on the same challenge, signs in and clears the count
    _assert_signed_in(_code(h, ch, _good(secret)), email)
    assert _counted(uid) == 0


def test_wrong_codes_older_than_15_minutes_do_not_add_up(harness):
    h = harness
    email = "window@example.test"
    _u, uid, secret = _account(h, email)
    _wrong_codes(h, email, secret, 4)
    _age(auth_mod.CODE_WINDOW_S + 1)           # 15 minutes pass without a fifth
    ch = _wrong_codes(h, email, secret, 4)     # 8 on record, at most 4 inside any 15 minutes
    assert _counted(uid) == 8 and auth_mod._code_wait_s(uid) == 0
    _assert_signed_in(_code(h, ch, _good(secret)), email)
    assert _counted(uid) == 0

    # five inside the window pause it; a second pause is audited again
    _assert_paused(_pause(h, email, secret))
    _age(auth_mod.CODE_LOCK_S + 1)
    _assert_paused(_pause(h, email, secret))
    assert _audits(uid) == 2


# ----------------------------------------------------------------- the reset
def test_a_right_code_clears_the_count(harness):
    h = harness
    email = "reset@example.test"
    _u, uid, secret = _account(h, email)
    ch = _wrong_codes(h, email, secret, 4)
    assert _counted(uid) == 4
    _assert_signed_in(_code(h, ch, _good(secret)), email)
    assert _counted(uid) == 0
    # four more wrong codes do not reach five: the earlier four are gone
    ch = _wrong_codes(h, email, secret, 4)
    _assert_signed_in(_code(h, ch, _good(secret, ahead=1)), email)
    assert _counted(uid) == 0
    assert _audits(uid) == 0, "never paused, so nothing to audit"


def test_a_right_password_alone_does_not_clear_wrong_codes(harness):
    """The person guessing codes has the password. If the password step
    cleared the count they could guess for ever: four codes, the password
    again, four more."""
    h = harness
    email = "guesser@example.test"
    u, uid, secret = _account(h, email)
    first = _wrong_codes(h, email, secret, 4)
    again = _challenge(h, email)               # the password, right, a second time
    assert _counted(uid) == 4
    # nor does a re-check on the Account page of a session that is signed in
    spare = auth_mod.issue_recovery_codes(uid)[0]
    assert u.post("/api/account/recovery/regenerate", json={"password": PW, "code": spare}).status_code == 200
    assert _counted(uid) == 4
    _assert_paused(_code(h, again, _bad(secret, 5)[4]))
    assert _audits(uid) == 1
    _assert_paused(_code(h, first, _good(secret)))
    assert _audits(uid, "auth.session_start") == 0


def test_the_account_recheck_count_and_the_sign_in_count_are_separate(harness):
    h = harness
    email = "separate@example.test"
    u, uid, secret = _account(h, email)
    for _ in range(auth_mod.REAUTH_MAX_FAILS):
        r = u.post("/api/account/recovery/regenerate", json={"password": WRONG_PW})
        assert (r.status_code, r.json()["error"]["code"]) == (403, "reauth_failed")
    assert auth_mod._reauth_wait_s(uid) > 0     # the Account re-check is paused ...
    assert auth_mod._code_wait_s(uid) == 0      # ... sign-in is not
    _assert_signed_in(_code(h, _challenge(h, email), _good(secret)), email)
    assert auth_mod._reauth_wait_s(uid) > 0, "signing in does not lift the re-check pause"


# ------------------------------------------------------- the same challenge
def test_a_wrong_code_keeps_the_challenge_for_another_try(harness):
    h = harness
    email = "retry@example.test"
    _u, uid, secret = _account(h, email)
    ch = _challenge(h, email)
    con = db_mod.get_db()
    expires = con.execute("SELECT expires FROM login_challenges WHERE user_id=?", (uid,)).fetchone()["expires"]

    _assert_wrong(_code(h, ch, _bad(secret)[0]))
    row = con.execute("SELECT kind, expires FROM login_challenges WHERE user_id=?", (uid,)).fetchone()
    assert (row["kind"], row["expires"]) == ("totp", expires), "kept, and its time is not extended"
    assert _audits(uid, "auth.login_ok") == 1, "the password was asked for once"

    # the same challenge takes the next try: no second password step
    _assert_signed_in(_code(h, ch, _good(secret)), email)
    assert _audits(uid, "auth.login_ok") == 1
    # the accepted code spent it: it does not sign anyone in a second time
    assert _challenges(uid) == 0
    _assert_challenge_gone(_code(h, ch, _good(secret, ahead=1)))


def test_a_challenge_still_ends_when_its_own_time_runs_out(harness):
    h = harness
    email = "timeout@example.test"
    _u, uid, secret = _account(h, email)
    ch = _challenge(h, email)
    _assert_wrong(_code(h, ch, _bad(secret)[0]))
    con = db_mod.get_db()
    with db_mod.tx(con):
        con.execute("UPDATE login_challenges SET expires='2020-01-01T00:00:00+00:00' WHERE user_id=?", (uid,))
    _assert_challenge_gone(_code(h, ch, _good(secret)))
    assert _step_used(uid) == 0, "the code was not looked at"
    assert _counted(uid) == 1, "a dead challenge takes no try"
    # a challenge nobody was given is the same answer
    _assert_challenge_gone(_code(h, "not-a-challenge", _good(secret)))


def test_the_wrong_kind_of_challenge_is_refused(harness):
    """A password-reset link is not a sign-in challenge."""
    h = harness
    email = "kinds@example.test"
    _u, uid, secret = _account(h, email)
    token = auth_mod._new_challenge(uid, "reset", auth_mod.RESET_TTL_S)
    _assert_challenge_gone(_code(h, token, _good(secret)))
    assert _challenges(uid) == 1 and _counted(uid) == 0


# ---------------------------------------------------------------- the replay
def test_a_used_code_is_never_accepted_twice(harness):
    h = harness
    email = "replay@example.test"
    _u, uid, secret = _account(h, email)
    used = _good(secret)
    first = _challenge(h, email)
    _assert_signed_in(_code(h, first, used), email)
    step = _step_used(uid)
    assert step > 0

    # not on the challenge it was accepted on (that one is spent) ...
    _assert_challenge_gone(_code(h, first, used))
    # ... and not on a new one: it is a wrong code now, and the challenge stays
    second = _challenge(h, email)
    _assert_wrong(_code(h, second, used))
    assert _step_used(uid) == step
    # a wrong code in between does not open the door for it either
    _assert_wrong(_code(h, second, _bad(secret)[0]))
    _assert_wrong(_code(h, second, used))
    # the code of the step BEFORE the used one is refused as well
    _assert_wrong(_code(h, second, totp_mod.totp_at(secret, (step - 1) * 30)))
    assert _counted(uid) == 4
    assert _audits(uid, "auth.session_start") == 1
    # the next step's code is new: accepted, on that same challenge
    _assert_signed_in(_code(h, second, totp_mod.totp_at(secret, (step + 1) * 30)), email)
    assert _step_used(uid) == step + 1
    assert _counted(uid) == 0


def test_a_recovery_code_works_once(harness):
    h = harness
    email = "recovery@example.test"
    _u, uid, secret = _account(h, email)
    codes = auth_mod.issue_recovery_codes(uid)
    con = db_mod.get_db()

    def used():
        return con.execute(
            "SELECT COUNT(*) AS c FROM recovery_codes WHERE user_id=? AND used=1", (uid,)).fetchone()["c"]

    ch = _challenge(h, email)
    # a mistyped recovery code: wrong, nothing spent, the challenge stays
    typo = codes[0][:-1] + ("2" if codes[0][-1] != "2" else "3")
    _assert_wrong(_code(h, ch, typo))
    assert used() == 0 and _counted(uid) == 1
    row = con.execute("SELECT meta_json FROM audit_log WHERE action='auth.totp_fail'").fetchone()
    assert '"via":"recovery"' in row["meta_json"].replace(" ", "")
    # typed again, right, on the same challenge
    _assert_signed_in(_code(h, ch, codes[0]), email)
    assert used() == 1 and _counted(uid) == 0
    assert _audits(uid, "auth.recovery_use") == 1

    # the same recovery code a second time: refused, in any spelling
    ch = _challenge(h, email)
    _assert_wrong(_code(h, ch, codes[0]))
    _assert_wrong(_code(h, ch, codes[0].upper()))
    assert used() == 1
    assert _audits(uid, "auth.session_start") == 1
    # another one of the ten still works, on that same challenge
    _assert_signed_in(_code(h, ch, codes[1]), email)
    assert used() == 2
    assert _step_used(uid) == 0, "a recovery code uses up no authenticator code"


# ---------------------------------------------- nothing shows who has an account
def _answer(r):
    """Everything a caller can see of an answer: status, body, header names, length."""
    return (r.status_code, r.json(), sorted(k.lower() for k in r.headers.keys()),
            r.headers.get("content-length"), r.headers.get("content-type"))


def test_a_known_and_an_unknown_email_get_the_same_answer_at_the_password_step(harness):
    h = harness
    known = "member@example.test"
    _u, uid, secret = _account(h, known)

    # a wrong password
    a, b = _password(h, known, WRONG_PW), _password(h, "nobody-1@example.test", WRONG_PW)
    assert a.status_code == 401 and a.json()["error"]["code"] == "auth_required"
    assert _answer(a) == _answer(b)

    # the account's code step is paused: without the right password that does not show
    assert _password(h, known).status_code == 200          # (clears the wrong password above)
    _assert_paused(_pause(h, known, secret))
    a, b = _password(h, known, WRONG_PW), _password(h, "nobody-2@example.test", WRONG_PW)
    assert a.status_code == 401
    assert _answer(a) == _answer(b)
    assert "paused" not in a.text and "code" not in a.json()["error"]["message"]
    # only the right password is told about the pause
    assert _assert_paused(_password(h, known)) == PAUSED_15

    # five wrong passwords lock an email whether or not it has an account
    # (the right password just above cleared the known email's wrong ones)
    for _ in range(5):
        a, b = _password(h, known, WRONG_PW), _password(h, "nobody-3@example.test", WRONG_PW)
        assert a.status_code == 401
        assert _answer(a) == _answer(b)
    a, b = _password(h, known, WRONG_PW), _password(h, "nobody-3@example.test", WRONG_PW)
    assert a.status_code == 429 and a.json()["error"]["code"] == "rate_limited"
    assert _answer(a) == _answer(b)
    # and with the email locked, the right password gets that same answer: still no hint
    assert _answer(_password(h, known)) == _answer(b)
    assert _counted(uid) == 5, "wrong passwords are not counted as wrong codes"


# ------------------------------------------------------------------ the parts
def test_a_try_is_counted_before_its_code_is_looked_at(harness, monkeypatch):
    """Counted first, cleared when the code turns out right. Counting after the
    look would let requests sent side by side all get their look in before the
    first of them was counted."""
    h = harness
    email = "order@example.test"
    _u, uid, secret = _account(h, email)
    seen = []
    real = auth_mod._verify_user_totp

    def looking(user_id, *args, **kwargs):
        seen.append(_counted(user_id))
        return real(user_id, *args, **kwargs)

    monkeypatch.setattr(auth_mod, "_verify_user_totp", looking)
    ch = _challenge(h, email)
    _assert_wrong(_code(h, ch, _bad(secret)[0]))
    _assert_signed_in(_code(h, ch, _good(secret)), email)
    assert seen == [1, 2], "each try was on record when its code was looked at"
    assert _counted(uid) == 0
    # while paused the code is not looked at at all
    _assert_paused(_pause(h, email, secret))
    looks = len(seen)
    _assert_paused(_code(h, _challenge_row_token(uid), _good(secret, ahead=1)))
    assert len(seen) == looks


def _challenge_row_token(uid):
    """A live sign-in challenge for this account, made without the password
    step (which refuses while the code step is paused)."""
    return auth_mod._new_challenge(uid, "totp", auth_mod.CHALLENGE_TTL_S)


def test_tries_side_by_side_cannot_take_more_than_five(harness):
    _u, uid, _secret = _account(harness, "burst@example.test")
    start = threading.Barrier(12)
    taken, refused, broken = [], [], []

    def one():
        try:
            start.wait(timeout=30)
            taken.append(auth_mod._code_try(uid))
        except web_mod.ApiError as e:
            refused.append((e.code, e.status))
        except Exception as e:  # noqa: BLE001 — reported below
            broken.append(repr(e))

    threads = [threading.Thread(target=one) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not broken, broken
    assert len(taken) == auth_mod.CODE_MAX_FAILS
    assert sorted(taken) == [False, False, False, False, True], "exactly one try is the fifth"
    assert refused == [("code_locked", 429)] * 7
    assert _counted(uid) == auth_mod.CODE_MAX_FAILS


def test_a_code_is_not_used_up_when_its_challenge_was_spent_meanwhile(harness, monkeypatch):
    """Two requests on one challenge, both with a good code: the challenge
    signs one of them in. The other must not use its code up for nothing, so
    the claim on the code and the end of the challenge are one transaction."""
    h = harness
    email = "raced@example.test"
    _u, uid, secret = _account(h, email)
    codes = auth_mod.issue_recovery_codes(uid)
    ch = _challenge(h, email)
    code = _good(secret)
    with monkeypatch.context() as m:
        m.setattr(auth_mod, "_drop_challenge", lambda token: False)   # someone else got there first
        _assert_challenge_gone(_code(h, ch, code))
        _assert_challenge_gone(_code(h, ch, codes[0]))
    assert _step_used(uid) == 0, "the authenticator code was not used up"
    assert db_mod.get_db().execute(
        "SELECT COUNT(*) AS c FROM recovery_codes WHERE user_id=? AND used=1", (uid,)).fetchone()["c"] == 0
    assert _audits(uid, "auth.session_start") == 0 and _audits(uid, "auth.recovery_use") == 0
    assert _counted(uid) == 2, "both tries stay counted"
    # the very same code still signs in
    _assert_signed_in(_code(h, ch, code), email)
    assert _step_used(uid) > 0 and _counted(uid) == 0


def test_setting_up_the_authenticator_can_be_retried_and_is_not_counted(harness):
    """/api/auth/totp also confirms a first set-up (ERRATA E6). A wrong code
    there keeps the challenge too. Set-up is not counted or paused: whoever
    holds a set-up challenge was sent the authenticator secret with it, so
    there is nothing to guess."""
    h = harness
    email = "setup@example.test"
    uid = auth_mod._create_user(email, "member", "Test member", PW)["id"]
    r = _password(h, email)
    assert r.status_code == 200 and r.json()["data"]["step"] == "enroll"
    ch, secret = r.json()["data"]["challenge"], r.json()["data"]["secret"]

    for n, bad in enumerate(_bad(secret, 7), start=1):       # more than five
        _assert_wrong(_code(h, ch, bad))
        assert _audits(uid, "auth.enroll_fail") == n
    assert _counted(uid) == 0 and _audits(uid) == 0
    # a recovery-shaped code is the wrong kind of code here; the challenge stays
    r = _code(h, ch, "abcd2345-efgh6789")
    assert r.status_code == 400 and r.json()["error"]["message"] == "confirm enrollment with a TOTP code first"
    assert _challenges(uid) == 1
    assert auth_mod.user_by_email(email)["totp_enrolled"] == 0

    r = _code(h, ch, _good(secret))
    _assert_signed_in(r, email)
    assert len(r.json()["data"]["recovery_codes"]) == 10
    assert auth_mod.user_by_email(email)["totp_enrolled"] == 1
    assert _challenges(uid) == 0
    _assert_challenge_gone(_code(h, ch, _good(secret, ahead=1)))
    # from here on the account has a second step, and its wrong codes count
    _assert_wrong(_code(h, _challenge(h, email), _bad(secret)[0]))
    assert _counted(uid) == 1


def test_an_account_recovered_by_the_operator_is_not_held_up_by_a_pause(harness):
    """Someone who lost their phone runs into the pause, then has the account
    recovered on the host (an administrator can no longer reset an
    authenticator from the web). They can set the new authenticator up at
    once, and the finished set-up clears the count."""
    h = harness
    email = "lostphone@example.test"
    _u, uid, secret = _account(h, email)
    _assert_paused(_pause(h, email, secret))
    _assert_paused(_password(h, email))

    token = auth_mod.operator_recover(uid)["token"]
    assert _post(h, "/api/auth/reset/accept", {"token": token, "password": PW}).status_code == 200
    r = _password(h, email)
    assert r.status_code == 200 and r.json()["data"]["step"] == "enroll", r.text
    ch, fresh = r.json()["data"]["challenge"], r.json()["data"]["secret"]
    assert fresh != secret
    _assert_wrong(_code(h, ch, _bad(fresh)[0]))            # a typing slip during set-up
    r = _code(h, ch, _good(fresh))
    _assert_signed_in(r, email)
    assert len(r.json()["data"]["recovery_codes"]) == 10
    assert _counted(uid) == 0 and auth_mod._code_wait_s(uid) == 0
    # the next sign-in asks for a code straight away
    _assert_signed_in(_code(h, _challenge(h, email), _good(fresh, ahead=1)), email)


def test_the_limit_is_5_in_15_minutes_for_15_minutes():
    assert (auth_mod.CODE_MAX_FAILS, auth_mod.CODE_WINDOW_S, auth_mod.CODE_LOCK_S) == (5, 900, 900)
    assert auth_mod.CODE_KIND == "login_code"
    assert auth_mod.CODE_KIND not in auth_mod.REAUTH_KINDS + ("acct", "ip")
    # the challenge lives no longer than the pause: one that was open when a
    # pause started is dead before the pause ends
    assert auth_mod.CHALLENGE_TTL_S <= auth_mod.CODE_LOCK_S


def test_the_pause_is_a_429_of_its_own():
    e = auth_mod._code_locked(900)
    assert (e.code, e.status, e.message) == ("code_locked", 429, PAUSED_15)
    assert isinstance(e, web_mod.ApiError)
    assert not isinstance(e, (web_mod.RateLimited, web_mod.ReauthLocked, web_mod.AuthRequired))


def test_the_pause_has_a_plain_name_in_the_account_history():
    label = account_engine.label_for("auth.code_locked")
    assert label == "Sign-in paused after too many wrong codes"
    assert account_engine.category_for("auth.code_locked") == "auth"
