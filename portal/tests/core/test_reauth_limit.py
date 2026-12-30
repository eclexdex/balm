"""The re-check on Account actions has an attempt limit (2026-11-09 release cleanup).

A wrong current password or code on a signed-in Account action is 403
`reauth_failed` and keeps the session (tests/core/test_qa_shared.py). Without a
limit a signed-in session could guess the password or the six-digit code without
bound. So: 5 wrong answers for one person inside 15 minutes and every further
re-check is refused for 15 minutes with 429 `reauth_locked` and a plain
sentence, before the password or code is looked at. The session stays, the
pause is audited once, a correct re-check clears the count, and the pause ends
by itself. Synthetic accounts only.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta

import pytest

from balm.core import auth as auth_mod
from balm.core import db as db_mod
from balm.core import jobs as jobs_mod
from balm.core import totp as totp_mod
from balm.core import web as web_mod
from balm.lanes.account import engine as account_engine

PW = "correct-horse-battery-9"          # the harness's synthetic password
WRONG = "wrong-password-99"
NEW = "new-battery-staple-77"


def _enrolled(h, email):
    u = h.login("member", email=email)
    return u, auth_mod.get_totp_secret(auth_mod.user_by_email(email))


def _bad_code(secret):
    good = {totp_mod.totp_at(secret, int(time.time()) + d) for d in (-60, -30, 0, 30, 60)}
    return next(c for c in ("000000", "111111", "222222", "333333", "444444", "555555") if c not in good)


def _spare(u):
    """An unused recovery code of this person. New recovery codes need a code
    as well as the password (ERRATA E41); a recovery code leaves the time step
    of the app's code free for the rest of the test."""
    return auth_mod.issue_recovery_codes(u.user["id"])[0]


def _fails(u, kinds=auth_mod.REAUTH_KINDS):
    """Counted wrong answers for this person: wrong passwords (kind "reauth")
    and wrong codes ("reauth_code"). Rows are keyed by an HMAC of the id."""
    con = db_mod.get_db()
    return sum(con.execute(
        "SELECT COUNT(*) AS c FROM login_fails WHERE kind=? AND key_hmac=?",
        (kind, auth_mod._key_hmac(kind, u.user["id"]))).fetchone()["c"] for kind in kinds)


def _age_fails(seconds):
    """Let time pass: move every counted wrong answer `seconds` into the past."""
    con = db_mod.get_db()
    rows = con.execute("SELECT id, ts FROM login_fails WHERE kind IN ('reauth', 'reauth_code')").fetchall()
    with db_mod.tx(con):
        for r in rows:
            then = datetime.fromisoformat(r["ts"]) - timedelta(seconds=seconds)
            con.execute("UPDATE login_fails SET ts=? WHERE id=?",
                        (then.isoformat(timespec="seconds"), r["id"]))


def _audits(u, action="account.reauth_locked"):
    return db_mod.get_db().execute(
        "SELECT COUNT(*) AS c FROM audit_log WHERE action=? AND subject_user_id=?",
        (action, u.user["id"])).fetchone()["c"]


def _wrong(u, n):
    for i in range(n):
        r = u.post("/api/account/recovery/regenerate", json={"password": WRONG})
        assert (r.status_code, r.json()["error"]["code"]) == (403, "reauth_failed"), (i, r.text)


def _assert_locked(r):
    assert r.status_code == 429, r.text
    err = r.json()["error"]
    assert err["code"] == "reauth_locked"
    return err["message"]


# ------------------------------------------------------------------ the lock
def test_five_wrong_answers_pause_every_recheck_with_429_and_keep_the_session(harness):
    h = harness
    u, secret = _enrolled(h, "limit@example.test")
    other, _ = _enrolled(h, "bystander@example.test")
    bad = _bad_code(secret)
    # five wrong answers, on different Account actions, wrong password or wrong code
    tries = [
        ("/api/account/password", {"current_password": WRONG, "new_password": NEW}),
        ("/api/account/totp/re-enroll", {"password": WRONG, "code": bad}),
        ("/api/account/totp/re-enroll", {"password": PW, "code": bad}),
        ("/api/account/recovery/regenerate", {"password": WRONG}),
        ("/api/account/delete", {"password": WRONG, "code": bad}),
    ]
    for n, (path, body) in enumerate(tries, start=1):
        r = u.post(path, json=body)
        assert (r.status_code, r.json()["error"]["code"]) == (403, "reauth_failed"), (path, r.text)
        assert _fails(u) == n
        assert _audits(u) == (1 if n == 5 else 0), "the pause is audited when it starts"

    # every re-check is now refused, with the RIGHT password and code too
    good = totp_mod.totp_at(secret, int(time.time()))
    refused = [
        ("/api/account/password", {"current_password": PW, "new_password": NEW}),
        ("/api/account/totp/re-enroll", {"password": PW, "code": good}),
        ("/api/account/recovery/regenerate", {"password": PW, "code": _spare(u)}),
        ("/api/account/delete", {"password": PW, "code": good}),
        ("/api/account/recovery/regenerate", {"password": WRONG}),
    ]
    for path, body in refused:
        message = _assert_locked(u.post(path, json=body))
        # plain words; the page shows them as they are
        assert message.startswith("Too many wrong tries."), message
        assert "Try again in 15 minutes." in message
        assert "You are still signed in and nothing was changed." in message
        for jargon in ("lock", "rate", "limit", "auth", "totp", "429", "invalid"):
            assert jargon not in message.lower(), (path, message)
        # the session is untouched: the browser stays where it is
        assert u.get("/api/auth/session").status_code == 200, path
    # refused tries are neither counted nor audited again: the pause is not extended
    assert _fails(u) == 5
    assert _audits(u) == 1
    row = db_mod.get_db().execute(
        "SELECT actor_id, meta_json FROM audit_log WHERE action='account.reauth_locked'").fetchone()
    assert row["actor_id"] == u.user["id"]
    assert '"fails":5' in row["meta_json"].replace(" ", "") and '"minutes":15' in row["meta_json"].replace(" ", "")

    # nothing was changed: same password, same authenticator, the account lives
    live = auth_mod.user_by_email("limit@example.test")
    assert live["disabled"] == 0 and live["totp_enrolled"] == 1
    assert auth_mod.verify_password(live["password_hash"], PW)
    assert auth_mod.get_totp_secret(live) == secret
    # it limits the re-check, not sign-in, and only for this person
    r = h.client.post("/api/auth/login", json={"email": "limit@example.test", "password": PW},
                      headers={"Origin": h.settings.public_origin})
    assert r.status_code == 200 and r.json()["data"]["step"] == "totp"
    r = other.post("/api/account/recovery/regenerate", json={"password": PW, "code": _spare(other)})
    assert r.status_code == 200 and len(r.json()["data"]["recovery_codes"]) == 10
    # a second session of the same person is paused too (the count is per person)
    again = h.login("member", email="limit@example.test")
    _assert_locked(again.post("/api/account/recovery/regenerate", json={"password": PW}))
    # other Account requests are not re-checks and still work
    assert u.get("/api/account/profile").status_code == 200
    assert u.put("/api/account/profile", json={"display_name": "Still Here"}).status_code == 200


def test_wrong_codes_are_counted_like_wrong_passwords(harness):
    u, secret = _enrolled(harness, "codes@example.test")
    bad = _bad_code(secret)
    for _ in range(5):
        r = u.post("/api/account/totp/re-enroll", json={"password": PW, "code": bad})
        assert (r.status_code, r.json()["error"]["code"]) == (403, "reauth_failed")
        assert "code" in r.json()["error"]["message"]
    good = totp_mod.totp_at(secret, int(time.time()))
    _assert_locked(u.post("/api/account/totp/re-enroll", json={"password": PW, "code": good}))
    # the authenticator was not replaced
    assert auth_mod.user_by_email("codes@example.test")["totp_enrolled"] == 1


def test_a_wrong_code_on_delete_is_counted_although_its_transaction_rolls_back(harness):
    h = harness
    # No job is submitted here. Stop the idle job workers so their short
    # polling transactions cannot make the delete's non-waiting checkpoint
    # answer "busy" (409) in place of the answer under test.
    jobs_mod.stop()
    u, secret = _enrolled(h, "delete-limit@example.test")
    bad = _bad_code(secret)
    for n in range(1, 6):
        r = u.post("/api/account/delete", json={"password": PW, "code": bad})
        assert (r.status_code, r.json()["error"]["code"]) == (403, "reauth_failed"), r.text
        assert _fails(u) == n
    good = totp_mod.totp_at(secret, int(time.time()))
    _assert_locked(u.post("/api/account/delete", json={"password": PW, "code": good}))
    assert auth_mod.user_by_email("delete-limit@example.test")["disabled"] == 0
    assert u.get("/api/auth/session").status_code == 200

    # once the pause is over the right password and code delete the account,
    # and the counted tries go with it
    _age_fails(auth_mod.REAUTH_LOCK_S + 1)
    r = u.post("/api/account/delete", json={"password": PW, "code": good})
    assert r.status_code == 200 and r.json()["data"] == {"deleted": True}, r.text
    assert _fails(u) == 0
    assert auth_mod.user_by_email("delete-limit@example.test") is None


# ----------------------------------------------------------------- the reset
def test_a_correct_recheck_clears_the_count(harness):
    u, secret = _enrolled(harness, "reset@example.test")
    _wrong(u, 4)
    assert _fails(u) == 4
    r = u.post("/api/account/recovery/regenerate", json={"password": PW, "code": _spare(u)})
    assert r.status_code == 200 and len(r.json()["data"]["recovery_codes"]) == 10
    assert _fails(u) == 0
    # four more wrong answers do not reach five: the earlier four are gone
    _wrong(u, 4)
    r = u.post("/api/account/recovery/regenerate", json={"password": PW, "code": _spare(u)})
    assert r.status_code == 200
    assert _audits(u) == 0, "never paused, so nothing to audit"

    # the other actions clear it as well: a password change whose NEW password
    # is refused has still passed the re-check ...
    _wrong(u, 4)
    r = u.post("/api/account/password", json={"current_password": PW, "new_password": "short"})
    assert r.status_code == 400
    assert _fails(u) == 0
    # ... and a new authenticator needs BOTH the password and the code
    _wrong(u, 3)
    r = u.post("/api/account/totp/re-enroll", json={"password": PW, "code": _bad_code(secret)})
    assert r.status_code == 403 and _fails(u) == 4, "right password, wrong code: counted, not cleared"
    r = u.post("/api/account/totp/re-enroll",
               json={"password": PW, "code": totp_mod.totp_at(secret, int(time.time()))})
    assert r.status_code == 200 and r.json()["data"]["step"] == "enroll"
    assert _fails(u) == 0


def test_a_right_password_alone_does_not_clear_wrong_codes(harness):
    """One of the four actions asks for the password only: changing the
    password (new recovery codes ask for a code as well since ERRATA E41). If
    passing it cleared everything, someone holding the session and the password
    could guess the six-digit code for ever: four guesses, one password-only
    re-check, four more. Wrong codes are cleared only by a re-check that passed
    a code."""
    u, secret = _enrolled(harness, "guesser@example.test")
    bad = _bad_code(secret)
    for n in range(1, 5):
        r = u.post("/api/account/totp/re-enroll", json={"password": PW, "code": bad})
        assert (r.status_code, r.json()["error"]["code"]) == (403, "reauth_failed")
        # a password-only re-check in between passes (its new password is then
        # refused, so nothing changes) and clears wrong PASSWORDS only
        r = u.post("/api/account/password", json={"current_password": PW, "new_password": "short"})
        assert r.status_code == 400
        assert _fails(u, ("reauth_code",)) == n and _fails(u, ("reauth",)) == 0
    # the fifth wrong code pauses the re-check, the password-only actions included
    r = u.post("/api/account/totp/re-enroll", json={"password": PW, "code": bad})
    assert (r.status_code, r.json()["error"]["code"]) == (403, "reauth_failed")
    assert _audits(u) == 1
    _assert_locked(u.post("/api/account/recovery/regenerate", json={"password": PW}))
    _assert_locked(u.post("/api/account/totp/re-enroll",
                          json={"password": PW, "code": totp_mod.totp_at(secret, int(time.time()))}))
    assert auth_mod.user_by_email("guesser@example.test")["totp_enrolled"] == 1

    # wrong passwords and wrong codes add up to the five
    v, vsecret = _enrolled(harness, "mixed@example.test")
    _wrong(v, 3)
    for _ in range(2):
        r = v.post("/api/account/totp/re-enroll", json={"password": PW, "code": _bad_code(vsecret)})
        assert r.status_code == 403
    assert (_fails(v, ("reauth",)), _fails(v, ("reauth_code",))) == (3, 2)
    _assert_locked(v.post("/api/account/recovery/regenerate", json={"password": PW}))


# ------------------------------------------------------------ side by side
def _tries_in_flight(u):
    return db_mod.get_db().execute(
        "SELECT COUNT(*) AS c FROM login_fails WHERE kind=? AND key_hmac=?",
        (auth_mod.REAUTH_TRY, auth_mod._key_hmac(auth_mod.REAUTH_TRY, u.user["id"]))).fetchone()["c"]


def test_wrong_rechecks_sent_side_by_side_are_looked_at_five_times_at_most(harness, monkeypatch):
    """A re-check is counted before its password is looked at. Counted after
    the look, twelve requests sent together would all get their look in before
    the first of them was on record."""
    u, _secret = _enrolled(harness, "burst@example.test")
    looked, answers = [], []
    hold = threading.Event()
    real = auth_mod.verify_password

    def looking(stored, password):
        looked.append(password)
        hold.wait(timeout=30)      # every look that got this far stays in flight together
        return real(stored, password)

    monkeypatch.setattr(auth_mod, "verify_password", looking)

    def one():
        r = u.post("/api/account/recovery/regenerate", json={"password": WRONG})
        answers.append((r.status_code, r.json()["error"]["code"]))

    threads = [threading.Thread(target=one) for _ in range(12)]
    for t in threads:
        t.start()
    # the refused ones answer at once; the looks are held until every request
    # has either been refused or has reached its look
    deadline = time.time() + 30
    while len(answers) + len(looked) < 12 and time.time() < deadline:
        time.sleep(0.02)
    in_flight = _tries_in_flight(u)
    hold.set()
    for t in threads:
        t.join(timeout=60)

    assert len(looked) == auth_mod.REAUTH_MAX_FAILS, "no more than five passwords were looked at"
    assert in_flight == 5, "the five were on record while their passwords were being looked at"
    assert sorted(answers) == [(403, "reauth_failed")] * 5 + [(429, "reauth_locked")] * 7
    assert _fails(u) == 5 and _tries_in_flight(u) == 0
    assert _audits(u) == 1, "one pause, audited once"
    assert u.get("/api/auth/session").status_code == 200, "the session is kept"
    # the pause it started is the ordinary one: it ends, and a correct re-check clears the count
    _assert_locked(u.post("/api/account/recovery/regenerate", json={"password": PW}))
    _age_fails(auth_mod.REAUTH_LOCK_S + 1)
    r = u.post("/api/account/recovery/regenerate", json={"password": PW, "code": _spare(u)})
    assert r.status_code == 200 and _fails(u) == 0 and _tries_in_flight(u) == 0


def test_a_recheck_that_ends_with_no_wrong_answer_is_not_counted(harness):
    """Counting first must not count more than before: a right password whose
    action then cannot go ahead leaves nothing on the count."""
    h = harness
    jobs_mod.stop()   # see the delete test above: no idle workers near the checkpoint
    u, secret = _enrolled(h, "busy@example.test")
    con = db_mod.get_db()
    with db_mod.tx(con):  # a job of this person is running: deletion must wait for it
        con.execute(
            "INSERT INTO jobs(id, kind, user_id, status, payload_enc, created, updated)"
            " VALUES('j_synthetic_busy', 'dummy', ?, 'running', x'00', ?, ?)",
            (u.user["id"], db_mod.now_iso(), db_mod.now_iso()))
    for _ in range(auth_mod.REAUTH_MAX_FAILS + 1):
        r = u.post("/api/account/delete",
                   json={"password": PW, "code": totp_mod.totp_at(secret, int(time.time()))})
        assert (r.status_code, r.json()["error"]["code"]) == (409, "deletion_busy"), r.text
    assert _fails(u) == 0 and _tries_in_flight(u) == 0 and _audits(u) == 0
    assert auth_mod._reauth_wait_s(u.user["id"]) == 0
    # a password change that passes the re-check and is then refused for the NEW password
    r = u.post("/api/account/password", json={"current_password": PW, "new_password": "short"})
    assert r.status_code == 400 and _tries_in_flight(u) == 0
    # and a wrong answer in between is still one wrong answer
    _wrong(u, 1)
    assert _fails(u) == 1 and _tries_in_flight(u) == 0
    assert auth_mod.user_by_email("busy@example.test")["disabled"] == 0


# ---------------------------------------------------------------- the expiry
def test_the_pause_ends_15_minutes_after_the_last_wrong_answer(harness):
    u, _secret = _enrolled(harness, "expiry@example.test")
    _wrong(u, 5)
    assert "Try again in 15 minutes." in _assert_locked(
        u.post("/api/account/recovery/regenerate", json={"password": PW}))

    _age_fails(14 * 60)                       # 14 minutes later: still paused
    message = _assert_locked(u.post("/api/account/recovery/regenerate", json={"password": PW}))
    assert "Try again in 1 minute." in message
    assert 0 < auth_mod._reauth_wait_s(u.user["id"]) <= 60

    _age_fails(61)                            # 15 minutes and a second: open again
    assert auth_mod._reauth_wait_s(u.user["id"]) == 0
    # a wrong answer now is an ordinary wrong answer (the old five are too old to count) ...
    r = u.post("/api/account/recovery/regenerate", json={"password": WRONG})
    assert (r.status_code, r.json()["error"]["code"]) == (403, "reauth_failed")
    assert _audits(u) == 1, "one pause so far, audited once"
    # ... and the right one works and clears the count
    r = u.post("/api/account/recovery/regenerate", json={"password": PW, "code": _spare(u)})
    assert r.status_code == 200 and len(r.json()["data"]["recovery_codes"]) == 10
    assert _fails(u) == 0


def test_wrong_answers_older_than_15_minutes_do_not_count_towards_the_five(harness):
    u, _secret = _enrolled(harness, "window@example.test")
    _wrong(u, 4)
    _age_fails(auth_mod.REAUTH_WINDOW_S + 1)  # 15 minutes pass without a fifth
    _wrong(u, 4)                              # 8 on record, at most 4 inside any 15 minutes
    assert _fails(u) == 8 and auth_mod._reauth_wait_s(u.user["id"]) == 0
    r = u.post("/api/account/recovery/regenerate", json={"password": PW, "code": _spare(u)})
    assert r.status_code == 200

    # five inside the window pause it; a second pause is audited again
    _wrong(u, 5)
    _assert_locked(u.post("/api/account/recovery/regenerate", json={"password": PW}))
    _age_fails(auth_mod.REAUTH_LOCK_S + 1)
    _wrong(u, 5)
    _assert_locked(u.post("/api/account/recovery/regenerate", json={"password": PW}))
    assert _audits(u) == 2


# ------------------------------------------------------------------ the parts
def test_the_limit_is_5_in_15_minutes_for_15_minutes():
    assert (auth_mod.REAUTH_MAX_FAILS, auth_mod.REAUTH_WINDOW_S, auth_mod.REAUTH_LOCK_S) == (5, 900, 900)
    assert auth_mod.REAUTH_KINDS == ("reauth", "reauth_code")


def test_reauth_locked_is_a_distinct_429_that_is_not_a_sign_in_error():
    e = web_mod.ReauthLocked("x")
    assert (e.code, e.status, e.message) == ("reauth_locked", 429, "x")
    assert isinstance(e, web_mod.ApiError)
    assert not isinstance(e, (web_mod.AuthRequired, web_mod.ReauthFailed, web_mod.RateLimited))


@pytest.mark.parametrize("wait_s,words", [(900, "15 minutes"), (841, "15 minutes"), (840, "14 minutes"),
                                          (61, "2 minutes"), (60, "1 minute."), (1, "1 minute.")])
def test_the_sentence_says_how_long_in_whole_minutes(wait_s, words):
    message = auth_mod._reauth_locked_message(wait_s)
    assert f"Try again in {words}" in message
    assert "0 minute" not in message


def test_the_pause_has_a_plain_name_in_the_account_history():
    label = account_engine.label_for("account.reauth_locked")
    assert label == "Password and code checks paused after too many wrong tries"
    assert account_engine.category_for("account.reauth_locked") == "account"
