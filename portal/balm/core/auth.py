"""balm.core.auth — accounts, invites, login, TOTP, recovery (CONTRACT §5).

Invite-only. Argon2id passwords (min 12 chars, common-password rejection),
TOTP RFC 6238 with replay protection, single-use hashed recovery codes,
lockout 5 fails/15 min per account and 30/15 min per IP, uniform failure
response+timing for unknown email vs bad password. The code step of sign-in
has its own count: 5 wrong codes/15 min per account pause it for 15 min, and
a sign-in challenge lives through a wrong code (see "the sign-in code step").

Getting back in (review finding H1, 2026-11-10; see "password reset" below):
a reset link alone never opens an account. A link an administrator issues only
works together with the account's current authenticator code or one of its
recovery codes. When password, authenticator and recovery codes are all lost
the operator recovers the account on the host (`operator_recover`, reached
from deploy/account_tool.py, never over HTTP).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from starlette.responses import JSONResponse, StreamingResponse

from . import account_export, audit, blobs as blobs_mod, consent, crypto, db, onboard_flow, sessions, timeline, totp
from .lanes import Route
from .web import (
    ApiError,
    BadRequest,
    NotFoundE,
    RateLimited,
    AuthRequired,
    ReauthFailed,
    ReauthLocked,
    RequestContext,
    User,
    content_disposition,
    err,
    ok,
)

_ph = PasswordHasher()  # argon2id, library defaults (or stronger)
_dummy_hash: str | None = None

INVITE_TTL_S = 72 * 3600
RESET_TTL_S = 24 * 3600
# login_challenges.kind of a link that sets a new password:
#   "reset"   issued by an administrator (issue_reset_link). It only works with
#             the account's current authenticator code or a recovery code.
#   "recover" issued by the operator on the host (operator_recover), after the
#             account's password, authenticator and recovery codes were wiped.
RESET_KINDS = ("reset", "recover")
# A finished account export is kept this long for its one download.
EXPORT_KEEP_S = 3600
ENROLL_TTL_S = 30 * 60
CHALLENGE_TTL_S = 5 * 60
ACCT_MAX_FAILS = 5
IP_MAX_FAILS = 30
FAIL_WINDOW_S = 15 * 60
MIN_PASSWORD_LEN = 12
MAX_PASSWORD_LEN = 1024

# ---------------------------------------------------------------------------
# Common passwords: curated roots expanded with the suffix variants people
# actually use (well over 1,000 entries). Checked case-insensitively.
_COMMON_ROOTS = [
    "password", "passw0rd", "p@ssword", "qwerty", "qwertyuiop", "azerty",
    "123456", "1234567", "12345678", "123456789", "1234567890", "123123",
    "123123123", "1234", "12345", "1234qwer", "121212", "000000", "111111",
    "101010", "654321", "88888888", "abc123", "abcd1234", "1q2w3e4r",
    "1qaz2wsx", "qazwsx", "zxcvbnm", "asdfgh", "asdfghjkl", "qwe123",
    "iloveyou", "admin", "administrator", "root", "welcome", "monkey",
    "dragon", "letmein", "sunshine", "princess", "football", "baseball",
    "master", "michael", "shadow", "ashley", "bailey", "jordan", "trustno1",
    "superman", "batman", "pokemon", "hannah", "sarah", "robert", "thomas",
    "jessica", "charles", "jennifer", "harvard", "boston", "yankees",
    "dallas", "phoenix", "camaro", "corvette", "ferrari", "hotdog", "pepper",
    "cheese", "pizza", "asdasd", "asdf", "zzzzzz", "xxxx", "ccc", "bbb",
    "hunter", "summer", "winter", "autumn", "spring", "silver", "golden",
    "bronze", "magic", "soccer", "tennis", "hockey", "golfer", "matrix",
    "neo", "strawberry", "moonlight", "butterfly", "flower", "family",
    "friend", "school", "teacher", "doctor", "lawyer", "engineer", "pilot",
    "captain", "sergeant", "general", "college", "university", "library",
    "computer", "internet", "network", "system", "server", "software",
    "hardware", "google", "facebook", "amazon", "apple", "twitter",
    "insta", "tiktok", "netflix", "spotify", "youtube", "ninja", "azerty123",
    "snoopy", "whatever", "samsung", "chocolate", "banana", "chicken",
    "cookie", "kitten", "puppy", "kitty", "hello", "qwerty123", "trustme",
    "passion", "cookie1", "peanut", "jackson", "banana1", "lovely",
    "joshua", "lovers", "player", "nicole", "chelsea", "liverpool",
    "arsenal", "barcelona", "realmadrid", "juventus", "bayern", "munich",
    "britney", "justin", "shannon", "Password", "hunter2", "Ferrari",
]
_ROOT_LIST = [w.lower() for w in _COMMON_ROOTS]
_SUFFIXES = ["", "1", "12", "123", "1234", "12345", "123456", "7", "69", "99",
             "!", "!!", "?", "*", "#", "@", "2023", "2024", "2025", "2026",
             "01", "02", "11", "22", "33", "44", "55", "66", "77", "88",
             "1!", "12!", "123!", "1234!", "@1", "@123", "#1", "$1", "0", "00"]
COMMON_PASSWORDS = {
    root + suf for root in _ROOT_LIST for suf in _SUFFIXES
}


class PasswordRule(BadRequest):
    """A password the policy refuses. Still a plain 400 `bad_request` with the
    same sentence as before; `rule` names the rule that failed (a fixed word,
    never the password) so a page can point at it and the audit trail can
    record why an invite or a reset was refused."""

    def __init__(self, rule: str, msg: str):
        super().__init__(msg)
        self.rule = rule


# Every reason an invite or a reset can be refused for. These fixed words are
# what the audit trail and the pages get; the submitted values never are.
PASSWORD_RULES = ("too_short", "too_long", "blank", "common", "has_email")


def check_password_policy(password: str, *, email: str = "") -> None:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LEN:
        raise PasswordRule(
            "too_short", f"password must be at least {MIN_PASSWORD_LEN} characters"
        )
    if len(password) > MAX_PASSWORD_LEN:  # QS-3: bound DoS-y inputs for argon2
        raise PasswordRule("too_long", "password must be at most 1024 characters")
    low = password.lower()
    if not low.strip():  # QS-3: whitespace-only
        raise PasswordRule("blank", "password must not be whitespace-only")
    if low in COMMON_PASSWORDS:
        raise PasswordRule("common", "password is too common")
    # QS-3: composition variants of listed roots that dodge the exact set —
    # a root repeated (passwordpassword) or root+listed-suffix+<=2 trailing
    # chars (administrator1A).
    for root in _ROOT_LIST:
        if len(root) >= 4 and low.count(root) >= 2:
            raise PasswordRule("common", "password is too common")
    for root in _ROOT_LIST:
        for suf in _SUFFIXES:
            stem = root + suf
            if len(stem) >= 8 and low.startswith(stem) and len(low) - len(stem) <= 2:
                raise PasswordRule("common", "password is too common")
    local = email.split("@")[0].lower() if email else ""
    if local and len(local) >= 6 and (local in low or email.lower() in low):
        raise PasswordRule("has_email", "password must not contain your email name")
    if email and email.lower() in low:
        raise PasswordRule("has_email", "password must not contain your email")


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(stored: str, password: str) -> bool:
    if not isinstance(password, str) or len(password) > MAX_PASSWORD_LEN:
        return False
    try:
        return _ph.verify(stored, password)
    except VerifyMismatchError:
        return False
    except Exception:
        return False


def _dummy_verify(password: str) -> None:
    """Equalize timing for unknown email vs bad password."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = _ph.hash(secrets.token_hex(16))
    try:
        _ph.verify(_dummy_hash, password)
    except Exception:
        pass


# ----------------------------------------------------------------- failures
def _key_hmac(kind: str, key: str) -> str:
    return hmac.new(crypto.secret("login-fails"), f"{kind}:{key}".encode(),
                    hashlib.sha256).hexdigest()


def _record_fail(kind: str, key: str) -> None:
    con = db.get_db()
    with db.tx(con):
        con.execute(
            "INSERT INTO login_fails(kind, key_hmac, ts) VALUES(?,?,?)",
            (kind, _key_hmac(kind, key), db.now_iso()),
        )


def _fail_count(kind: str, key: str) -> int:
    con = db.get_db()
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=FAIL_WINDOW_S)).isoformat(
        timespec="seconds"
    )
    row = con.execute(
        "SELECT COUNT(*) AS c FROM login_fails WHERE kind=? AND key_hmac=? AND ts>=?",
        (kind, _key_hmac(kind, key), cutoff),
    ).fetchone()
    return row["c"]


def _clear_acct_fails(email: str) -> None:
    con = db.get_db()
    with db.tx(con):
        con.execute(
            "DELETE FROM login_fails WHERE kind='acct' AND key_hmac=?",
            (_key_hmac("acct", email),),
        )


def _pause_left_s(counts: tuple, *, max_fails: int, window_s: int, lock_s: int) -> int:
    """Seconds left of a pause; 0 when there is none. A pause starts when
    `max_fails` tries were counted inside `window_s` and runs `lock_s` from the
    newest of them. `counts` is ((kind, key), ...): the login_fails rows that
    add up to one count. Shared by the Account re-check limit and the sign-in
    code step; each has its own kinds, so the two never add up."""
    now = datetime.now(timezone.utc)
    oldest = (now - timedelta(seconds=lock_s + window_s)).isoformat(timespec="seconds")
    where = " OR ".join("(kind=? AND key_hmac=?)" for _ in counts)
    args = [part for kind, key in counts for part in (kind, _key_hmac(kind, key))]
    rows = db.get_db().execute(
        f"SELECT ts FROM login_fails WHERE ({where}) AND ts>=?"
        " ORDER BY ts DESC, id DESC LIMIT ?",
        (*args, oldest, max_fails),
    ).fetchall()
    if len(rows) < max_fails:
        return 0
    # Nothing is counted while a pause is on, so the newest counted try is the
    # one that started it (if there is one).
    last = datetime.fromisoformat(rows[0]["ts"])
    first = datetime.fromisoformat(rows[-1]["ts"])
    if (last - first).total_seconds() >= window_s:
        return 0
    left = lock_s - (now - last).total_seconds()
    return max(0, int(left + 0.999))


def _wait_words(wait_s: int) -> str:
    """How long to wait, in whole minutes rounded up: "15 minutes", "1 minute"."""
    minutes = max(1, (wait_s + 59) // 60)
    return f"{minutes} minute{'' if minutes == 1 else 's'}"


# ------------------------------------------------------------------ invites
def _new_token() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    return token, hashlib.sha256(token.encode()).hexdigest()


def create_invite(admin_rc, email: str, role: str, display_name: str | None) -> dict:
    email = email.strip().lower()
    if role not in ("member", "clinician", "admin"):
        raise BadRequest("role must be member|clinician|admin")
    if "@" not in email:
        raise BadRequest("bad email")
    if user_by_email(email) is not None:
        # ERRATA E37: an invite for an address that has an account could only
        # fail when used (a 500, and the invite used up). Said here instead.
        raise ApiError("account_exists", 409,
                       "this address already has an account; send a password reset instead")
    con = db.get_db()
    token, token_hash = _new_token()
    invite_id = "i_" + secrets.token_hex(8)
    now = datetime.now(timezone.utc)
    with db.tx(con):
        con.execute(
            "INSERT INTO invites(id, email, role, display_name, token_hash,"
            " created, expires, used, revoked, invited_by) VALUES(?,?,?,?,?,?,?,0,0,?)",
            (
                invite_id,
                email,
                role,
                display_name,
                token_hash,
                now.isoformat(timespec="seconds"),
                (now + timedelta(seconds=INVITE_TTL_S)).isoformat(timespec="seconds"),
                admin_rc.user.id if admin_rc and admin_rc.user else None,
            ),
        )
    audit.record(
        admin_rc.user.id if admin_rc and admin_rc.user else None,
        "auth.invite_create",
        subject_user_id=None,
        target_type="invite",
        # QC-12: nothing derived from a person's address goes into the
        # immutable audit trail, not even a hash of it (an address can be
        # guessed and the hash checked). The target is the invite's own id;
        # the address lives only in the revocable, TTL'd invites table.
        target_id=invite_id,
        meta={"role": role},
        ip=admin_rc.ip if admin_rc else None,
    )
    link = f"{admin_rc.settings.public_origin}/invite/{token}" if admin_rc else token
    return {"email": email, "role": role, "link": link, "token": token}


def _lookup_invite(token: str):
    """Non-consuming lookup of a usable invite by token."""
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    con = db.get_db()
    row = con.execute(
        "SELECT * FROM invites WHERE token_hash=?", (token_hash,)
    ).fetchone()
    if row is None or row["used"] or row["revoked"]:
        return None
    if datetime.now(timezone.utc) >= datetime.fromisoformat(row["expires"]):
        return None
    if user_by_email(row["email"]) is not None:
        # ERRATA E37: the address already has an account (a second invite, or
        # an invite older than the account). Refused before anything is used.
        return None
    return row


def _consume_invite(token: str):
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    con = db.get_db()
    row = con.execute(
        "SELECT * FROM invites WHERE token_hash=?", (token_hash,)
    ).fetchone()
    if row is None or row["used"] or row["revoked"]:
        return None
    if datetime.now(timezone.utc) >= datetime.fromisoformat(row["expires"]):
        return None
    with db.tx(con):
        cur = con.execute(
            "UPDATE invites SET used=1 WHERE id=? AND used=0", (row["id"],)
        )
        if cur.rowcount != 1:
            return None
    return row


def _invite_refusal(token: str) -> tuple:
    """Why an invite link cannot be used: (reason, invite id or None). The
    reason is a fixed word for the audit trail and the page; the link itself
    is 256 random bits, so only someone holding it learns which it is."""
    row = db.get_db().execute(
        "SELECT id, used, revoked, expires FROM invites WHERE token_hash=?",
        (hashlib.sha256(token.encode()).hexdigest(),),
    ).fetchone()
    if row is None:
        return "invite_unknown", None
    if row["revoked"]:
        return "invite_revoked", row["id"]
    if row["used"]:
        return "invite_used", row["id"]
    if datetime.now(timezone.utc) >= datetime.fromisoformat(row["expires"]):
        return "invite_expired", row["id"]
    return "account_exists", row["id"]


INVITE_REFUSALS = {
    "invite_unknown": "this invite link is not recognised",
    "invite_revoked": "this invite was withdrawn",
    "invite_used": "this invite was already used",
    "invite_expired": "this invite has expired",
    "account_exists": "this address already has an account; sign in instead",
}


def list_invites() -> list[dict]:
    con = db.get_db()
    rows = con.execute("SELECT * FROM invites ORDER BY created DESC").fetchall()
    return [
        {
            "id": r["id"],
            "email": r["email"],
            "role": r["role"],
            "display_name": r["display_name"],
            "created": r["created"],
            "expires": r["expires"],
            "used": bool(r["used"]),
            "revoked": bool(r["revoked"]),
        }
        for r in rows
    ]


def revoke_invite(invite_id: str) -> None:
    con = db.get_db()
    with db.tx(con):
        cur = con.execute(
            "UPDATE invites SET revoked=1 WHERE id=? AND used=0", (invite_id,)
        )
        if cur.rowcount != 1:
            raise NotFoundE("invite")


# ------------------------------------------------------------------- users
def user_by_email(email: str):
    con = db.get_db()
    return con.execute(
        "SELECT * FROM users WHERE email=?", (email.strip().lower(),)
    ).fetchone()


def user_by_id(user_id: str):
    con = db.get_db()
    return con.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()


def any_admin_exists() -> bool:
    con = db.get_db()
    row = con.execute(
        "SELECT 1 FROM users WHERE role='admin' AND disabled=0 LIMIT 1"
    ).fetchone()
    return row is not None


def _create_user(email: str, role: str, display_name: str, password: str):
    uid = "u_" + secrets.token_hex(8)
    secret = totp.generate_secret()
    con = db.get_db()
    with db.tx(con):
        # QC-5: the TOTP secret is sealed under the master key (aad
        # totp:<uid>); the legacy totp_secret column stays NULL forever.
        con.execute(
            "INSERT INTO users(id, email, display_name, role, password_hash,"
            " totp_secret, totp_secret_enc, totp_enrolled, created)"
            " VALUES(?,?,?,?,?,NULL,?,0,?)",
            (uid, email.strip().lower(), display_name, role,
             hash_password(password), _seal_totp_secret(uid, secret),
             db.now_iso()),
        )
    consent.set_defaults_for_user(uid)
    return user_by_id(uid)


# ------------------------------------------------- TOTP secret at rest (QC-5)
def _seal_totp_secret(user_id: str, secret: str) -> bytes:
    return crypto.master_seal(secret.encode("ascii"), f"totp:{user_id}")


def get_totp_secret(user_row) -> str:
    """Decrypt the stored TOTP secret (sealed under the master key)."""
    if user_row is None:
        raise crypto.CryptoError("no user row for TOTP secret")
    keys = user_row.keys()
    enc = user_row["totp_secret_enc"] if "totp_secret_enc" in keys else None
    if enc is not None:
        return crypto.master_open(bytes(enc), f"totp:{user_row['id']}").decode(
            "ascii"
        )
    legacy = user_row["totp_secret"]  # pre-migration residue; v3 backfill NULLs it
    if legacy is None:
        raise crypto.CryptoError(f"no TOTP secret stored for {user_row['id']}")
    return legacy


def set_totp_secret(user_id: str, secret: str) -> None:
    con = db.get_db()
    with db.tx(con):
        con.execute(
            "UPDATE users SET totp_secret_enc=?, totp_secret=NULL WHERE id=?",
            (_seal_totp_secret(user_id, secret), user_id),
        )


# --------------------------------------------------------------- challenges
def _new_challenge(user_id: str, kind: str, ttl_s: int) -> str:
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    now = datetime.now(timezone.utc)
    con = db.get_db()
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        con.execute(
            "INSERT INTO login_challenges(token_hash, user_id, kind, created,"
            " expires) VALUES(?,?,?,?,?)",
            (
                token_hash,
                user_id,
                kind,
                now.isoformat(timespec="seconds"),
                (now + timedelta(seconds=ttl_s)).isoformat(timespec="seconds"),
            ),
        )
    return token


def _peek_challenge(token: str, kinds: tuple[str, ...]):
    """Non-consuming lookup of a live challenge (QS-4: policy is validated
    BEFORE the one-time link is burned)."""
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    con = db.get_db()
    row = con.execute(
        "SELECT * FROM login_challenges WHERE token_hash=?", (token_hash,)
    ).fetchone()
    if row is None or row["kind"] not in kinds:
        return None
    if datetime.now(timezone.utc) >= datetime.fromisoformat(row["expires"]):
        return None
    return row


def _consume_challenge(token: str, kinds: tuple[str, ...]):
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    con = db.get_db()
    row = con.execute(
        "SELECT * FROM login_challenges WHERE token_hash=?", (token_hash,)
    ).fetchone()
    if row is None or row["kind"] not in kinds:
        return None
    if datetime.now(timezone.utc) >= datetime.fromisoformat(row["expires"]):
        with db.tx(con):
            con.execute("DELETE FROM login_challenges WHERE token_hash=?", (token_hash,))
        return None
    with db.tx(con):
        cur = con.execute(
            "DELETE FROM login_challenges WHERE token_hash=?", (token_hash,)
        )
        if cur.rowcount != 1:
            return None
    return row


# ---------------------------------------------------------------- recovery
def _hash_recovery(code: str) -> str:
    """QS-2 compatibility: codes are generated from a lowercase alphabet;
    accepting uppercase changes no generated entropy. All variants consume
    the SAME stored single-use HMAC row, including legacy 5+5 codes."""
    return hmac.new(crypto.secret("recovery"), code.strip().lower().encode(),
                    hashlib.sha256).hexdigest()


def issue_recovery_codes(user_id: str) -> list[str]:
    codes = totp.generate_recovery_codes(10)
    con = db.get_db()
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        con.execute("DELETE FROM recovery_codes WHERE user_id=?", (user_id,))
        for c in codes:
            con.execute(
                "INSERT INTO recovery_codes(user_id, code_hash, used) VALUES(?,?,0)",
                (user_id, _hash_recovery(c)),
            )
    return codes


def _try_recovery_code(user_id: str, code: str) -> bool:
    con = db.get_db()
    h = _hash_recovery(code)
    row = con.execute(
        "SELECT id FROM recovery_codes WHERE user_id=? AND code_hash=? AND used=0",
        (user_id, h),
    ).fetchone()
    if row is None:
        return False
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        cur = con.execute(
            "UPDATE recovery_codes SET used=1 WHERE id=? AND used=0", (row["id"],)
        )
        if cur.rowcount != 1:
            return False
    return True


# ------------------------------------------------------------- TOTP verify
def _verify_user_totp(user_id: str, secret: str, code: str, *, enrolling: bool = False) -> bool:
    con = db.get_db()
    row = con.execute(
        "SELECT totp_step_used FROM users WHERE id=?", (user_id,)
    ).fetchone()
    last = row["totp_step_used"] if row else 0
    ok, step = totp.verify(secret, code, last_used_step=last)
    if not ok:
        return False
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        claimed = con.execute(
            "UPDATE users SET totp_step_used=?, totp_enrolled=1 WHERE id=?"
            " AND totp_step_used<? AND totp_enrolled=? AND disabled=0",
            (step, user_id, step, 0 if enrolling else 1),
        )
    return claimed.rowcount == 1


def _is_recovery_code(code: str) -> bool:
    """Recovery codes are xxxxx-xxxxx (or the newer 8+8); authenticator codes
    are six digits."""
    return code.count("-") == 1 and len(code) in (11, 17)


def _claim_second_factor(user_row, code: str) -> bool:
    """One look at the account's second factor: its current authenticator code
    or one of its recovery codes. A code that is accepted is used up (the time
    step, or the single-use recovery row), in the caller's transaction when it
    has one, so it rolls back with whatever it was meant to authorise."""
    uid = user_row["id"]
    if _is_recovery_code(code):
        return _try_recovery_code(uid, code)
    if not user_row["totp_enrolled"]:
        return False
    return _verify_user_totp(uid, get_totp_secret(user_row), code)


def _has_second_factor(user_row) -> bool:
    """Is there anything a reset link could be confirmed with?"""
    if user_row["totp_enrolled"]:
        return True
    return db.get_db().execute(
        "SELECT 1 FROM recovery_codes WHERE user_id=? AND used=0 LIMIT 1",
        (user_row["id"],),
    ).fetchone() is not None


UNIFORM_FAIL = ("auth_failed", 401, "invalid email or password")

# Account screens re-check who is asking before a sensitive change. A wrong
# answer there is ReauthFailed (403 reauth_failed), not 401: the session is
# still good and the browser must stay on the page (see web.ReauthFailed).
REAUTH_PASSWORD = "That password is not right. Nothing was changed."
REAUTH_CODE = ("That six-digit code was not accepted. Wait for a fresh code in"
               " your app and try again. Nothing was changed.")
REAUTH_RECOVERY = ("That recovery code was not accepted. Each code works once."
                   " Check it and try again. Nothing was changed.")

# The re-check has an attempt limit, or a signed-in session (a borrowed laptop,
# a stolen cookie) could guess the current password or the six-digit code
# without bound. Wrong answers are counted per PERSON, across all their
# sessions and all four Account actions that re-check (change password, new
# authenticator, new recovery codes, delete account): after REAUTH_MAX_FAILS
# inside REAUTH_WINDOW_S every further re-check is refused with 429
# `reauth_locked` (web.ReauthLocked) for REAUTH_LOCK_S from the last wrong
# answer, before the password or code is looked at. Refused tries are not
# counted, so the pause is not extended by trying again. A correct re-check
# clears the count, with one exception: wrong CODES are only cleared by a
# re-check that also passed a code. One of the four actions (change password)
# asks for the password alone, and if it cleared everything, someone who
# holds the session and the password could guess the six-digit code without
# bound by slipping a password change in after every fourth guess. (New
# recovery codes ask for a code as well since ERRATA E41.) The session is
# never touched: this limits the re-check on the Account page, not sign-in
# (which has its own lockout above).
#
# A re-check is counted BEFORE its password or code is looked at, like a
# sign-in code (`_reauth_gate`, one write transaction): requests sent side by
# side cannot get more than the five looks. While it is in flight the try is
# a row of its own kind (REAUTH_TRY) that only its own request settles
# (`_recheck`): a wrong answer turns it into a wrong password or a wrong code,
# a correct re-check removes it, and so does a request that ends with no
# wrong answer (an account deletion that is busy, say), which is not counted.
# No other request's correct re-check can clear a try that is still in flight.
REAUTH_MAX_FAILS = 5
REAUTH_WINDOW_S = 15 * 60
REAUTH_LOCK_S = 15 * 60
# login_fails.kind for a wrong password / a wrong code on a re-check
REAUTH_KINDS = ("reauth", "reauth_code")
# login_fails.kind for a re-check in flight: counted, its answer not yet known
REAUTH_TRY = "reauth_try"


def _reauth_wait_s(user_id: str) -> int:
    """Seconds until this person may re-check again; 0 when they may now.
    Wrong passwords, wrong codes and re-checks in flight add up to one count."""
    return _pause_left_s(tuple((kind, user_id) for kind in REAUTH_KINDS + (REAUTH_TRY,)),
                         max_fails=REAUTH_MAX_FAILS, window_s=REAUTH_WINDOW_S,
                         lock_s=REAUTH_LOCK_S)


def _reauth_locked_message(wait_s: int) -> str:
    return ("Too many wrong tries. To keep your account safe, changes that need"
            f" your password or code are paused. Try again in {_wait_words(wait_s)}."
            " You are still signed in and nothing was changed.")


def _reauth_gate(rc) -> tuple:
    """Take one re-check, before the password or code is looked at. Refuses
    while paused (nothing is counted then); otherwise counts the try at once.
    Returns (the try's row id, whether it starts the pause if it is wrong)."""
    user_id = rc.user.id
    con = db.get_db()
    with db.tx(con):  # BEGIN IMMEDIATE: re-checks are taken one at a time
        wait_s = _reauth_wait_s(user_id)
        if wait_s > 0:
            raise ReauthLocked(_reauth_locked_message(wait_s))
        cur = con.execute(
            "INSERT INTO login_fails(kind, key_hmac, ts) VALUES(?,?,?)",
            (REAUTH_TRY, _key_hmac(REAUTH_TRY, user_id), db.now_iso()),
        )
        return cur.lastrowid, _reauth_wait_s(user_id) > 0


def _reauth_release(attempt: tuple) -> None:
    """Take a try off the count: its request ended with no wrong answer."""
    con = db.get_db()
    with db.tx(con):
        con.execute("DELETE FROM login_fails WHERE id=? AND kind=?", (attempt[0], REAUTH_TRY))


def _reauth_failed(rc, message: str, attempt: tuple):
    """A wrong current password or code: its try stays counted, as a wrong
    password or a wrong code, then answer 403 `reauth_failed`. The wrong
    answer that starts the pause is audited once (`account.reauth_locked`);
    the refused tries after it are not."""
    kind = REAUTH_KINDS[1] if message in (REAUTH_CODE, REAUTH_RECOVERY) else REAUTH_KINDS[0]
    con = db.get_db()
    with db.tx(con):
        cur = con.execute(
            "UPDATE login_fails SET kind=?, key_hmac=? WHERE id=? AND kind=?",
            (kind, _key_hmac(kind, rc.user.id), attempt[0], REAUTH_TRY),
        )
        if cur.rowcount != 1:  # the try is gone: a wrong answer is counted all the same
            _record_fail(kind, rc.user.id)
    if attempt[1] and _reauth_wait_s(rc.user.id) > 0:
        rc.audit("account.reauth_locked",
                 meta={"fails": REAUTH_MAX_FAILS, "minutes": REAUTH_LOCK_S // 60})
    raise ReauthFailed(message)


def _reauth_passed(user_id: str, attempt: tuple, *, code: bool = False) -> None:
    """A correct re-check: its own try goes, and so do the wrong passwords
    before it, and the wrong codes too when this re-check passed a code as
    well (`code=True`)."""
    con = db.get_db()
    with db.tx(con):
        con.execute("DELETE FROM login_fails WHERE id=? AND kind=?", (attempt[0], REAUTH_TRY))
        for kind in REAUTH_KINDS if code else REAUTH_KINDS[:1]:
            con.execute(
                "DELETE FROM login_fails WHERE kind=? AND key_hmac=?",
                (kind, _key_hmac(kind, user_id)),
            )


@contextmanager
def _recheck(rc):
    """Around the lines of a handler that look at the current password or
    code. Entering takes the try (429 `reauth_locked` while paused). Inside,
    a wrong answer is `raise ReauthFailed(...)` and a right one calls
    `_reauth_passed(user_id, attempt, ...)`. The wrong answer is counted here,
    on the way out: for account deletion that is after its transaction (when
    it had begun) has rolled back, and a count written inside that
    transaction would have been rolled back with it. Anything else that ends
    the request is no wrong answer, so its try is taken off the count."""
    attempt = _reauth_gate(rc)
    try:
        yield attempt
    except ReauthFailed as exc:
        _reauth_failed(rc, exc.message, attempt)
    except BaseException:
        _reauth_release(attempt)
        raise


# ------------------------------------------------- the sign-in code step
# The second step of sign-in asks for the authenticator code or a recovery
# code. Someone who has the password but not the authenticator can reach it,
# so the tries are counted, per ACCOUNT (not per address, and whatever
# challenge they arrive on): after CODE_MAX_FAILS wrong codes inside
# CODE_WINDOW_S the step is paused for CODE_LOCK_S from the last of them. That
# is at most 20 guesses an hour at three chances in a million each. While
# paused, a code is refused with 429 `code_locked` before it is looked at, and
# the password step refuses too once the password was right; it says nothing
# sooner, so the pause never shows whether an email has an account.
#
# A try is counted BEFORE its code is looked at and the count is cleared when
# the code turns out right (`_code_try`, in one write transaction). Requests
# sent side by side therefore cannot get more than the five looks, and a
# request that dies half way stays counted.
#
# The count is cleared only by a code that was accepted at sign-in. A right
# password does not clear it: the person guessing has the password.
#
# A wrong code no longer spends the sign-in challenge (401 `code_rejected`):
# the person types the code again on the same screen. The challenge ends when
# a code is accepted, when it expires, or with the wrong code that starts the
# pause. Replay protection is where it was: the account's last used time step
# (`_verify_user_totp`) and the single-use recovery row (`_try_recovery_code`).
#
# The first set-up of an authenticator goes through the same handler and its
# challenge lives through a wrong code too, but set-up is neither counted nor
# paused. There is nothing to guess there: whoever holds a set-up challenge
# was sent the authenticator secret along with it. Counting it would only
# keep someone out for the rest of a pause after an administrator reset
# their authenticator. A finished set-up clears the count.
CODE_MAX_FAILS = 5
CODE_WINDOW_S = 15 * 60
CODE_LOCK_S = 15 * 60
CODE_KIND = "login_code"  # login_fails.kind; the key is the user id


def _code_wait_s(user_id: str) -> int:
    """Seconds until this account may try a sign-in code again; 0 when it may."""
    return _pause_left_s(((CODE_KIND, user_id),), max_fails=CODE_MAX_FAILS,
                         window_s=CODE_WINDOW_S, lock_s=CODE_LOCK_S)


def _code_locked_message(wait_s: int) -> str:
    return ("Too many wrong codes. To keep your account safe, sign-in is paused."
            f" Try again in {_wait_words(wait_s)}.")


def _code_locked(wait_s: int) -> ApiError:
    """429 `code_locked`: the sentence is written to be shown as it is."""
    return ApiError("code_locked", 429, _code_locked_message(wait_s))


def _code_try(user_id: str) -> bool:
    """Take one try at the code step, before the code is looked at. Refuses
    while the step is paused (nothing is counted then, so trying again does
    not make the wait longer); otherwise counts the try at once. True when
    this try is the one that starts the pause if its code is wrong."""
    con = db.get_db()
    with db.tx(con):  # BEGIN IMMEDIATE: tries are taken one at a time
        wait_s = _code_wait_s(user_id)
        if wait_s > 0:
            raise _code_locked(wait_s)
        _record_fail(CODE_KIND, user_id)
        return _code_wait_s(user_id) > 0


def _code_passed(user_id: str) -> None:
    """A code was accepted at sign-in: forget the wrong ones before it."""
    con = db.get_db()
    with db.tx(con):
        con.execute(
            "DELETE FROM login_fails WHERE kind=? AND key_hmac=?",
            (CODE_KIND, _key_hmac(CODE_KIND, user_id)),
        )


def _drop_challenge(token: str) -> bool:
    """End a challenge; True when this call was the one that ended it."""
    con = db.get_db()
    with db.tx(con):
        cur = con.execute(
            "DELETE FROM login_challenges WHERE token_hash=?",
            (hashlib.sha256(token.encode()).hexdigest(),),
        )
    return cur.rowcount == 1


def _code_wrong(rc, user_id: str, challenge: str, last_try: bool):
    """Answer a wrong code. Its try is already counted. The wrong code that
    reaches the limit starts the pause: audited once (`auth.code_locked`), its
    challenge ends, and the answer is the 429 with the wait. Any other wrong
    code is 401 `code_rejected` and the challenge stays for another try."""
    wait_s = _code_wait_s(user_id) if last_try else 0
    if wait_s > 0:
        _drop_challenge(challenge)
        audit.record(user_id, "auth.code_locked", subject_user_id=user_id,
                     meta={"fails": CODE_MAX_FAILS, "minutes": CODE_LOCK_S // 60},
                     ip=rc.ip)
        raise _code_locked(wait_s)
    raise ApiError("code_rejected", 401, "invalid code")


def _uniform_fail(rc, email: str, reason: str) -> None:
    _record_fail("acct", email)
    if rc and rc.ip:
        _record_fail("ip", rc.ip)
    audit.record(None, "auth.login_fail", meta={"reason": reason},
                 ip=rc.ip if rc else None)
    raise AuthRequired(UNIFORM_FAIL[2])


# ------------------------------------ a new authenticator (ERRATA E41)
# Starting a new authenticator (h_account_totp_reenroll: on Account, or on the
# sign-in page after a recovery code) changes nothing about the account yet.
# Until a code from the new one is confirmed the account keeps its own
# authenticator and its recovery codes, and sign-in, a reset link and the
# Account re-checks go on asking for those. The new secret waits apart, in
# `enrollments`: sealed under the master key, found by the hash of its set-up
# token, for ENROLL_TTL_S, one per account (starting again replaces it). A code
# from it, on /api/account/totp/confirm, /api/auth/enroll/confirm or the
# sign-in page's set-up step (/api/auth/totp), makes it the account's
# authenticator and replaces the recovery codes, in one transaction with
# spending the token. A wrong code spends nothing: whoever holds the token was
# sent the secret with it, so there is nothing to guess. (Before E41 the
# account was un-enrolled at the start, and until the new code was confirmed
# the sign-in page handed the new secret, a session and new recovery codes to
# anyone with the password.)
PENDING_AAD = "totp-pending:"


def _seal_pending_secret(user_id: str, secret: str) -> str:
    """enrollments.secret is a TEXT column: the sealed secret, as base64."""
    return base64.b64encode(
        crypto.master_seal(secret.encode("ascii"), PENDING_AAD + user_id)).decode("ascii")


def _open_pending_secret(row) -> str:
    return crypto.master_open(base64.b64decode(row["secret"]),
                              PENDING_AAD + row["user_id"]).decode("ascii")


def _peek_pending(token: str):
    """The new authenticator a set-up token is for, while it waits; None when
    there is none or it ran out. Nothing is spent."""
    row = db.get_db().execute(
        "SELECT * FROM enrollments WHERE token_hash=?",
        (hashlib.sha256(token.encode()).hexdigest(),),
    ).fetchone()
    if row is None or datetime.now(timezone.utc) >= datetime.fromisoformat(row["expires"]):
        return None
    return row


def _confirm_pending(rc, pending, code: str):
    """A code from a waiting authenticator. Right: in one transaction its token
    is spent, its secret becomes the account's (this code's time step used) and
    new recovery codes replace the old ones; returns them. Wrong: nothing is
    spent; returns None."""
    uid = pending["user_id"]
    secret = _open_pending_secret(pending)
    matched, step = totp.verify(secret, code)
    codes = None
    if matched:
        con = db.get_db()
        with db.tx(con):
            crypto.require_active_user(uid, con)
            spent = con.execute(
                "DELETE FROM enrollments WHERE token_hash=? AND user_id=?",
                (pending["token_hash"], uid),
            ).rowcount == 1
            if spent:
                con.execute(
                    "UPDATE users SET totp_secret_enc=?, totp_secret=NULL,"
                    " totp_enrolled=1, totp_step_used=? WHERE id=?",
                    (_seal_totp_secret(uid, secret), step, uid),
                )
                codes = issue_recovery_codes(uid)
    if codes is None:
        audit.record(uid, "auth.enroll_fail", subject_user_id=uid, ip=rc.ip)
        return None
    audit.record(uid, "auth.enroll", subject_user_id=uid, ip=rc.ip)
    return codes


# ================================================================ handlers
def h_login(rc: RequestContext):
    body = rc.json()
    email = str(body.get("email", "")).strip().lower()
    password = str(body.get("password", ""))
    if not email or not password:
        raise BadRequest("email and password required")
    if not isinstance(body.get("password"), str) or len(password) > MAX_PASSWORD_LEN:
        raise BadRequest("invalid password length or type")
    # lockout gates (checked before doing any password work)
    if _fail_count("acct", email) >= ACCT_MAX_FAILS:
        audit.record(None, "auth.login_fail", meta={"reason": "locked"},
                     ip=rc.ip)
        raise RateLimited("account locked; try again in 15 minutes")
    if rc.ip and _fail_count("ip", rc.ip) >= IP_MAX_FAILS:
        audit.record(None, "auth.login_fail", meta={"reason": "ip_throttle"},
                     ip=rc.ip)
        raise RateLimited("too many attempts from this address")
    row = user_by_email(email)
    if row is None:
        _dummy_verify(password)
        _uniform_fail(rc, email, "bad_credentials")
    if row["disabled"]:
        _dummy_verify(password)
        _uniform_fail(rc, email, "disabled")
    if not verify_password(row["password_hash"], password):
        _uniform_fail(rc, email, "bad_credentials")
    _clear_acct_fails(email)
    if not row["totp_enrolled"]:
        token = _new_challenge(row["id"], "enroll", CHALLENGE_TTL_S)
        audit.record(row["id"], "auth.login_ok", subject_user_id=row["id"],
                     meta={"step": "enroll"}, ip=rc.ip)
        secret = get_totp_secret(row)
        return ok({
            "step": "enroll",
            "challenge": token,  # E6 shape
            "secret": secret,
            "otpauth_url": totp.otpauth_url(secret, row["email"]),
            "qr_svg": totp.qr_svg(secret, row["email"]),
        })
    # The code step is paused after too many wrong codes. Said here, where the
    # password was just right, so the person does not type a code in vain; a
    # wrong password or an unknown email never gets this far, so the pause
    # shows nothing about which emails have an account. No challenge is made.
    wait_s = _code_wait_s(row["id"])
    if wait_s > 0:
        audit.record(row["id"], "auth.login_fail", subject_user_id=row["id"],
                     meta={"reason": "code_locked"}, ip=rc.ip)
        raise _code_locked(wait_s)
    token = _new_challenge(row["id"], "totp", CHALLENGE_TTL_S)
    audit.record(row["id"], "auth.login_ok", subject_user_id=row["id"],
                 meta={"step": "totp"}, ip=rc.ip)
    return ok({"step": "totp", "challenge": token})


def _establish_session(rc: RequestContext, user_row, *, recovery_codes=None) -> object:
    s = sessions.create(
        user_row["id"],
        idle_s=rc.settings.session_idle_s,
        abs_s=rc.settings.session_abs_s,
    )
    rc.set_session_cookie(s["id"], rc.settings.session_abs_s)
    audit.record(user_row["id"], "auth.session_start",
                 subject_user_id=user_row["id"], ip=rc.ip)
    data = {
        "user": {"id": user_row["id"], "email": user_row["email"],
                 "display_name": user_row["display_name"], "role": user_row["role"]},
        "csrf": s["csrf"],
        "expires": s["expires_abs"],  # superseded below by idle deadline (E6)
        "expires_abs": s["expires_abs"],
        "onboarding_state": onboard_flow.state_of(user_row),  # ONB-FLOW
    }
    row = sessions.get_valid(s["id"], idle_s=rc.settings.session_idle_s,
                             abs_s=rc.settings.session_abs_s)
    if row is not None:
        data["expires"] = sessions.idle_deadline(
            row, idle_s=rc.settings.session_idle_s)
    if recovery_codes is not None:
        data["recovery_codes"] = recovery_codes
    notices = pending_notices(user_row["id"])
    if notices:
        # Shown by the sign-in page before it moves on; they stay until the
        # person presses the button (POST /api/auth/notices/seen).
        data["notices"] = notices
    return ok(data)


def h_totp(rc: RequestContext):
    body = rc.json()
    challenge = str(body.get("challenge", ""))
    code = str(body.get("code", "")).strip()
    if not challenge or not code:
        raise BadRequest("challenge and code required")
    # The challenge is only looked at here. It is spent further down, by the
    # code that is accepted: a wrong code leaves it for another try.
    ch = _peek_challenge(challenge, ("totp", "enroll"))
    if ch is None:
        # A new authenticator started on Account or after a recovery-code
        # sign-in is confirmed on the sign-in page's set-up step too.
        pending = _peek_pending(challenge)
        if pending is not None:
            return _totp_confirm_pending(rc, pending, code)
        raise AuthRequired("invalid or expired challenge")
    user_row = user_by_id(ch["user_id"])
    if user_row is None or user_row["disabled"]:
        raise AuthRequired(UNIFORM_FAIL[2])
    uid = user_row["id"]
    # ERRATA E6: /api/auth/totp also confirms an enrollment; codes shown once here
    enrolling = not user_row["totp_enrolled"]
    recovery_mode = code.count("-") == 1 and len(code) in (11, 17)  # xxxxx-xxxxx
    if enrolling and recovery_mode:
        # The wrong kind of code for this step: the challenge stays.
        raise BadRequest("confirm enrollment with a TOTP code first")
    # Sign-in: refused while paused, else this try is counted. Set-up is not
    # counted (see "the sign-in code step").
    last_try = False if enrolling else _code_try(uid)
    con = db.get_db()
    with db.tx(con):
        if recovery_mode:
            accepted = _try_recovery_code(uid, code)
        else:
            accepted = _verify_user_totp(uid, get_totp_secret(user_row), code,
                                         enrolling=enrolling)
        if accepted:
            # The code is claimed and the challenge spent together. If another
            # request spent the challenge meanwhile, raising here undoes the
            # claim, so nothing is used up without a session to show for it.
            if not _drop_challenge(challenge):
                raise AuthRequired("invalid or expired challenge")
            _code_passed(uid)
    if not accepted:
        if enrolling:
            audit.record(uid, "auth.enroll_fail", subject_user_id=uid, ip=rc.ip)
        else:
            audit.record(uid, "auth.totp_fail", subject_user_id=uid,
                         meta={"via": "recovery"} if recovery_mode else None,
                         ip=rc.ip)
        _code_wrong(rc, uid, challenge, last_try)
    if enrolling:
        codes = issue_recovery_codes(uid)
        audit.record(uid, "auth.enroll", subject_user_id=uid, ip=rc.ip)
        return _establish_session(rc, user_row, recovery_codes=codes)
    if recovery_mode:
        audit.record(uid, "auth.recovery_use", subject_user_id=uid, ip=rc.ip)
    return _establish_session(rc, user_row)


def _totp_confirm_pending(rc: RequestContext, pending, code: str):
    """/api/auth/totp with the token of a waiting authenticator: the rules of a
    first set-up on this step (a recovery code is the wrong kind of code, a
    wrong code keeps the token and is not counted, a finished set-up clears
    the count), and the session it ends with shows the new recovery codes."""
    user_row = user_by_id(pending["user_id"])
    if user_row is None or user_row["disabled"]:
        raise AuthRequired(UNIFORM_FAIL[2])
    if _is_recovery_code(code):
        raise BadRequest("confirm enrollment with a TOTP code first")
    codes = _confirm_pending(rc, pending, code)
    if codes is None:
        raise ApiError("code_rejected", 401, "invalid code")
    _code_passed(user_row["id"])
    return _establish_session(rc, user_row, recovery_codes=codes)


def h_logout(rc: RequestContext):
    sid = rc.request.scope["balm"].get("sid") if rc.request is not None else None
    if sid:
        sessions.revoke(sid)
    rc.delete_session_cookie()
    audit.record(rc.user.id if rc.user else None, "auth.logout",
                 subject_user_id=rc.user.id if rc.user else None, ip=rc.ip)
    return ok({"bye": True})


def h_session(rc: RequestContext):
    balm = rc.request.scope["balm"]
    s = balm.get("session")
    u = rc.user
    return ok({
        "user": {"id": u.id, "email": u.email, "display_name": u.display_name,
                 "role": u.role},
        "csrf": s["csrf"],
        "expires": sessions.idle_deadline(
            s, idle_s=rc.settings.session_idle_s),  # E6: sliding idle deadline
        "expires_abs": s["expires_abs"],
        "onboarding_state": onboard_flow.state_of(balm.get("user")),  # ONB-FLOW
    })


def h_invite_peek(rc: RequestContext):
    """F-UX-2 (LOOK-FIX2 request): read-only invite peek so the invite page
    can show the invited email before signup. No CSRF (pre-auth GET).

    The page asks this when it opens, so a link that cannot be used is said
    at once instead of after the form was filled in. Every unusable link gets
    the same answer shape: 404 `not_found` with a fixed sentence and the
    reason as `error.rule` (invite_unknown | invite_used | invite_expired |
    invite_revoked), and nothing else: no address, no role, no time, nobody's
    name. The reason is told because the accept route tells the same holder
    the same thing, and because every reason but "unknown" takes the real
    256-bit link to learn."""
    token = str(rc.path.get("token", ""))
    invite = _lookup_invite(token) if token else None
    if invite is None:
        return _invite_unusable(rc, token)
    return ok({"email": invite["email"], "role": invite["role"]})


def _invite_unusable(rc: RequestContext, token: str):
    rule, invite_id = _invite_refusal(token)
    if invite_id is None:
        # Not a link this server issued. Anybody can ask for any address, so
        # this writes nothing: a GET must not be able to grow the audit trail.
        return JSONResponse(
            {"ok": False, "error": {"code": "not_found", "message": INVITE_REFUSALS[rule], "rule": rule}},
            status_code=404,
        )
    # A real invite that is used up, withdrawn or out of time: the same entry
    # a refused acceptance leaves, so the trace is there although the form is
    # no longer shown for such a link.
    return _refused(rc, "auth.invite_reject", rule, INVITE_REFUSALS[rule],
                    target_type="invite", target_id=invite_id, status=404, code="not_found")


def _refused(rc, action: str, rule: str, message: str, *, subject: str | None = None,
             target_type: str | None = None, target_id: str | None = None,
             status: int = 400, code: str = "bad_request"):
    """Refuse an invite acceptance or a password reset. The audit trail gets
    the reason as a fixed word (never what was typed); the answer carries the
    same word as `error.rule` beside the usual code and sentence, so the page
    can show the person which rule failed. Nobody has proved who they are at
    this point, so the entry has no actor: in the account's history a refused
    try does not read as the owner's own doing."""
    audit.record(None, action, subject_user_id=subject,
                 target_type=target_type if target_id else None,
                 target_id=target_id, meta={"reason": rule}, ip=rc.ip)
    return JSONResponse(
        {"ok": False, "error": {"code": code, "message": message, "rule": rule}},
        status_code=status,
    )


class _InviteGone(Exception):
    """The invite was used or withdrawn between the check and the change."""


def h_invite_accept(rc: RequestContext):
    try:
        body = rc.json()
    except BadRequest as e:
        return _refused(rc, "auth.invite_reject", "body_invalid", e.message)
    token = str(body.get("token", ""))
    password = str(body.get("password", ""))
    display_name = str(body.get("display_name", "")).strip()
    if not token:
        return _refused(rc, "auth.invite_reject", "token_missing", "token required")
    invite = _lookup_invite(token)
    if invite is None:
        rule, invite_id = _invite_refusal(token)
        return _refused(rc, "auth.invite_reject", rule, INVITE_REFUSALS[rule],
                        target_type="invite", target_id=invite_id)
    # validate BEFORE consuming so a bad password does not burn the invite
    try:
        check_password_policy(password, email=invite["email"])
    except PasswordRule as e:
        return _refused(rc, "auth.invite_reject", "password_" + e.rule, e.message,
                        target_type="invite", target_id=invite["id"])
    # ERRATA E37: a second invite to one address, or an invite for an address
    # that already has an account, failed AFTER the invite was used up (a 500,
    # the password just chosen lost). _lookup_invite refuses those first.
    if not display_name:
        display_name = invite["display_name"] or invite["email"].split("@")[0]
    con = db.get_db()
    try:
        # Using the invite and creating the account are one change: either
        # both happen or neither does.
        with db.tx(con):
            if not _consume_invite(token):
                raise _InviteGone()
            user = _create_user(invite["email"], invite["role"], display_name, password)
            # the address has its account: its other open invites are withdrawn
            con.execute("UPDATE invites SET revoked=1 WHERE email=? AND used=0 AND revoked=0 AND id<>?",
                        (invite["email"], invite["id"]))
    except _InviteGone:
        rule, invite_id = _invite_refusal(token)
        return _refused(rc, "auth.invite_reject", rule, INVITE_REFUSALS[rule],
                        target_type="invite", target_id=invite_id)
    except sqlite3.IntegrityError:  # the same address, accepted at the same moment
        return _refused(rc, "auth.invite_reject", "account_exists", INVITE_REFUSALS["account_exists"],
                        target_type="invite", target_id=invite["id"], status=409, code="conflict")
    enroll_token = _new_challenge(user["id"], "enroll", ENROLL_TTL_S)
    audit.record(user["id"], "auth.invite_accept", subject_user_id=user["id"],
                 ip=rc.ip)
    timeline.emit(
        user["id"], card="account", kind="account.created",
        occurred_at=db.now_iso(), title="Account created",
        ref_type="user", ref_id=user["id"],
    )
    secret = get_totp_secret(user)
    return ok({
        "step": "enroll",
        "challenge": enroll_token,  # E6 shape
        "enroll_token": enroll_token,  # compat alias
        "secret": secret,
        "otpauth_url": totp.otpauth_url(secret, user["email"]),
        "qr_svg": totp.qr_svg(secret, user["email"]),
    })


def h_enroll_confirm(rc: RequestContext):
    body = rc.json()
    token = str(body.get("enroll_token", body.get(
        "challenge", body.get("token", ""))))
    code = str(body.get("code", "")).strip()
    if not token or not code:
        raise BadRequest("enroll_token and code required")
    pending = _peek_pending(token)
    if pending is not None:
        # A new authenticator in place of the account's own (ERRATA E41): a
        # wrong code spends nothing, the account keeps its own meanwhile.
        codes = _confirm_pending(rc, pending, code)
        if codes is None:
            raise BadRequest("code did not match; scan the QR and retry")
        return ok({"step": "done", "recovery_codes": codes})
    ch = _consume_challenge(token, ("enroll",))
    if ch is None:
        raise BadRequest("invalid or expired enrollment token")
    user_row = user_by_id(ch["user_id"])
    if user_row is None:
        raise BadRequest("unknown user")
    okv = _verify_user_totp(user_row["id"], get_totp_secret(user_row), code, enrolling=True)
    if not okv:
        audit.record(user_row["id"], "auth.enroll_fail",
                     subject_user_id=user_row["id"], ip=rc.ip)
        raise BadRequest("code did not match; scan the QR and retry")
    codes = issue_recovery_codes(user_row["id"])
    audit.record(user_row["id"], "auth.enroll", subject_user_id=user_row["id"],
                 ip=rc.ip)
    return ok({"step": "done", "recovery_codes": codes})


# ------------------------------------------------------------ password reset
# A link that sets a new password is a row in login_challenges (hashed, single
# use, 24 hours), one of RESET_KINDS.
#
# "reset" is what an administrator can issue from the web. The administrator
# is shown the link, so the link alone must not open the account: finishing
# the reset also needs the account's current authenticator code or one of its
# recovery codes. Those tries share the count of the sign-in code step
# (5 wrong codes in 15 minutes pause both), a wrong code leaves the link for
# another try, and the code, the link, the new password and the sign-out of
# every device commit together or not at all. An account that has neither an
# authenticator nor an unused recovery code cannot be reset this way.
#
# "recover" is issued only by operator_recover below, on the host.
RESET_NEEDS_CODE = ("type the code from your authenticator app, or one of your"
                    " recovery codes, to finish the reset")
RESET_NO_FACTOR = ("This account has no authenticator or recovery code to confirm a"
                   " reset with. The server operator has to recover it.")


def issue_reset_link(user_id: str) -> str:
    """A one-time "reset" token for an enabled account that has a second
    factor to confirm it with (BadRequest otherwise)."""
    row = user_by_id(user_id)
    if row is None or row["disabled"]:
        raise NotFoundE("user")
    if not _has_second_factor(row):
        raise BadRequest(RESET_NO_FACTOR)
    return _new_challenge(user_id, "reset", RESET_TTL_S)


def h_reset_peek(rc: RequestContext):
    """What the reset page needs before it asks for anything: whose account
    the link is for and whether a code will be asked. Read-only, pre-auth GET
    (like the invite peek); an unusable link is a plain 404."""
    token = str(rc.path.get("token", ""))
    ch = _peek_challenge(token, RESET_KINDS) if token else None
    user_row = user_by_id(ch["user_id"]) if ch is not None else None
    if user_row is None or user_row["disabled"]:
        return err("not_found", 404)
    return ok({"email": user_row["email"], "kind": ch["kind"],
               "needs_code": ch["kind"] == "reset"})


def h_reset_accept(rc: RequestContext):
    body = rc.json()
    token = str(body.get("token", ""))
    password = str(body.get("password", ""))
    code = str(body.get("code", "")).strip()
    # QS-4: validate the challenge and the password policy BEFORE consuming
    # the one-time link, so a typo'd weak first attempt does not burn it.
    ch = _peek_challenge(token, RESET_KINDS)
    user_row = user_by_id(ch["user_id"]) if ch is not None else None
    if user_row is None:
        return _refused(rc, "auth.reset_reject", "link_invalid", "invalid or expired reset link")
    # A disabled or deleted account is refused by the write guard below
    # (require_active_user), like every other late write to such an account.
    uid = user_row["id"]
    try:
        check_password_policy(password, email=user_row["email"])
    except PasswordRule as e:
        return _refused(rc, "auth.reset_reject", "password_" + e.rule, e.message, subject=uid)
    needs_code = ch["kind"] == "reset"
    last_try = False
    if needs_code:
        if not code:
            return _refused(rc, "auth.reset_reject", "code_missing", RESET_NEEDS_CODE, subject=uid)
        if not _has_second_factor(user_row):
            return _refused(rc, "auth.reset_reject", "no_second_factor", RESET_NO_FACTOR, subject=uid)
        try:
            # Counted before the code is looked at, with the sign-in code step.
            last_try = _code_try(uid)
        except ApiError:
            audit.record(None, "auth.reset_reject", subject_user_id=uid,
                         meta={"reason": "code_locked"}, ip=rc.ip)
            raise
    password_hash = hash_password(password)
    con = db.get_db()
    accepted = not needs_code
    with db.tx(con):
        # The second factor, link consumption, password update and revocation
        # commit together. A DB failure cannot burn a valid link or a code,
        # nor can concurrent reuse win.
        crypto.require_active_user(uid, con)
        if needs_code:
            accepted = _claim_second_factor(user_row, code)
        # A wrong code spends nothing: no kind matches, the link stays.
        ch = _consume_challenge(token, RESET_KINDS if accepted else ())
        if accepted and ch is None:
            raise BadRequest("invalid or expired reset link")
        if accepted:
            con.execute(
                "UPDATE users SET password_hash=? WHERE id=?",
                (password_hash, uid),
            )
            sessions.revoke_for_user(uid)
            if needs_code:
                _code_passed(uid)
            _clear_acct_fails(user_row["email"])
    if not accepted:
        audit.record(None, "auth.reset_reject", subject_user_id=uid,
                     meta={"reason": "code_wrong"}, ip=rc.ip)
        wait_s = _code_wait_s(uid) if last_try else 0
        if wait_s > 0:
            audit.record(uid, "auth.code_locked", subject_user_id=uid,
                         meta={"fails": CODE_MAX_FAILS, "minutes": CODE_LOCK_S // 60},
                         ip=rc.ip)
            raise _code_locked(wait_s)
        raise ApiError("code_rejected", 401, "invalid code")
    if not needs_code:
        via = "operator_link"
    else:
        via = "recovery" if _is_recovery_code(code) else "totp"
    audit.record(uid, "auth.reset", subject_user_id=uid, meta={"via": via}, ip=rc.ip)
    # After an operator recovery the next sign-in sets up a new authenticator.
    return ok({"reset": True, "enroll_next": not user_row["totp_enrolled"]})


# ------------------------------------------------------- operator recovery
# The last resort, when a person has lost their password, their authenticator
# AND their recovery codes. It is not reachable over HTTP: it runs on the host
# (deploy/account_tool.py recover, as root), because whoever can run it could
# read the keys anyway. It wipes the old way in, signs every device out, and
# hands the operator a one-time link for the person: with it they choose a new
# password, and their next sign-in sets up a new authenticator and gives new
# recovery codes. The account's own access history gets the entry
# `operator.account_recovery`, and the person is told on their next sign-in.
RECOVER_TTL_S = 24 * 3600
NOTICE_PREFIX = "notice."
NOTICE_RECOVERY = "operator_recovery"


class RecoveryRefused(Exception):
    """operator_recover could not go ahead; the message is a fixed sentence."""


def operator_recover(user_id: str, *, ttl_s: int = RECOVER_TTL_S) -> dict:
    """Recover an account from the host. Returns {"token", "sessions_revoked"}.
    One transaction: every step below happens, with its audit entry, or none."""
    if type(ttl_s) is not int or not 300 <= ttl_s <= 7 * 24 * 3600:
        raise RecoveryRefused("the link must last between five minutes and seven days")
    row = user_by_id(user_id)
    if row is None:
        raise RecoveryRefused("no such account")
    if row["disabled"]:
        raise RecoveryRefused("the account is disabled or deleted")
    token, token_hash = _new_token()
    now = datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds")
    con = db.get_db()
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        # No password matches an empty hash; the next sign-in after the link
        # is used starts with a new authenticator secret.
        con.execute(
            "UPDATE users SET password_hash='', totp_secret_enc=?, totp_secret=NULL,"
            " totp_enrolled=0, totp_step_used=0 WHERE id=?",
            (_seal_totp_secret(user_id, totp.generate_secret()), user_id),
        )
        con.execute("DELETE FROM recovery_codes WHERE user_id=?", (user_id,))
        revoked = con.execute(
            "UPDATE sessions SET revoked=1 WHERE user_id=? AND revoked=0", (user_id,)
        ).rowcount
        # Every older link and half-finished sign-in ends here too, and so
        # does a new authenticator that waits for its first code.
        con.execute("DELETE FROM login_challenges WHERE user_id=?", (user_id,))
        con.execute("DELETE FROM enrollments WHERE user_id=?", (user_id,))
        con.execute(
            "INSERT INTO login_challenges(token_hash, user_id, kind, created, expires)"
            " VALUES(?,?,?,?,?)",
            (token_hash, user_id, "recover", stamp,
             (now + timedelta(seconds=ttl_s)).isoformat(timespec="seconds")),
        )
        _add_notice(con, user_id, NOTICE_RECOVERY, stamp)
        # Old wrong tries must not hold up the person the link is for.
        for kind, key in (("acct", row["email"]), (CODE_KIND, user_id),
                          *((k, user_id) for k in REAUTH_KINDS + (REAUTH_TRY,))):
            con.execute("DELETE FROM login_fails WHERE kind=? AND key_hmac=?",
                        (kind, _key_hmac(kind, key)))
        audit.record(None, "operator.account_recovery", subject_user_id=user_id,
                     target_type="user", target_id=user_id,
                     meta={"sessions_revoked": revoked, "link_hours": max(1, ttl_s // 3600)})
    return {"token": token, "sessions_revoked": revoked}


# ----------------------------------------------------------------- notices
# Something the person must be told the next time they sign in. Kept beside
# the other things that wait for a sign-in (login_challenges, kind
# "notice.<what>"; no sign-in or reset ever accepts that kind), so it goes
# with the account when the account is deleted. It never expires: it stays
# until the person has seen it.
def _add_notice(con, user_id: str, what: str, stamp: str) -> None:
    con.execute(
        "INSERT INTO login_challenges(token_hash, user_id, kind, created, expires)"
        " VALUES(?,?,?,?,?)",
        ("n_" + secrets.token_hex(16), user_id, NOTICE_PREFIX + what, stamp,
         "9999-12-31T00:00:00+00:00"),
    )


def pending_notices(user_id: str) -> list[dict]:
    rows = db.get_db().execute(
        "SELECT kind, created FROM login_challenges WHERE user_id=? AND kind LIKE ?"
        " ORDER BY created, token_hash",
        (user_id, NOTICE_PREFIX + "%"),
    ).fetchall()
    return [{"kind": r["kind"][len(NOTICE_PREFIX):], "at": r["created"]} for r in rows]


def h_notices_seen(rc: RequestContext):
    con = db.get_db()
    with db.tx(con):
        n = con.execute(
            "DELETE FROM login_challenges WHERE user_id=? AND kind LIKE ?",
            (rc.user.id, NOTICE_PREFIX + "%"),
        ).rowcount
    if n:
        rc.audit("auth.notice_seen", meta={"count": n})
    return ok({"seen": n})


# ---------------------------------------------------------- account API
def h_account_profile(rc: RequestContext):
    u = rc.user
    return ok({
        "id": u.id, "email": u.email, "display_name": u.display_name,
        "role": u.role, "consents": consent.get_all(u.id),
    })


def h_account_profile_update(rc: RequestContext):
    body = rc.json()
    name = str(body.get("display_name", "")).strip()
    if not name or len(name) > 80:
        raise BadRequest("display_name required (<= 80 chars)")
    con = db.get_db()
    with db.tx(con):
        # A cached RequestContext is not authority after disable/erasure.
        crypto.require_active_user(rc.user.id, con)
        con.execute(
            "UPDATE users SET display_name=? WHERE id=?", (name, rc.user.id)
        )
    rc.audit("account.profile_update")
    return ok({"display_name": name})


def h_account_password_change(rc: RequestContext):
    body = rc.json()
    current = str(body.get("current_password", ""))
    new = str(body.get("new_password", ""))
    with _recheck(rc) as attempt:
        row = user_by_id(rc.user.id)
        if not verify_password(row["password_hash"], current):
            raise ReauthFailed(REAUTH_PASSWORD)
        _reauth_passed(rc.user.id, attempt)
    check_password_policy(new, email=row["email"])
    if verify_password(row["password_hash"], new):
        raise BadRequest("new password must differ")
    con = db.get_db()
    with db.tx(con):
        crypto.require_active_user(rc.user.id, con)
        con.execute(
            "UPDATE users SET password_hash=? WHERE id=?",
            (hash_password(new), rc.user.id),
        )
    sessions.revoke_for_user(rc.user.id)  # revokes other sessions
    rc.audit("account.password_change")
    return ok({"changed": True, "sessions_revoked": True})


def h_account_totp_reenroll(rc: RequestContext):
    body = rc.json()
    password = str(body.get("password", ""))
    # The current authenticator code, or a recovery code when the phone is
    # gone: that is how a lost authenticator is replaced by its owner.
    code = str(body.get("code", "")).strip()
    with _recheck(rc) as attempt:
        row = user_by_id(rc.user.id)
        if not verify_password(row["password_hash"], password):
            raise ReauthFailed(REAUTH_PASSWORD)
        if not _claim_second_factor(row, code):
            raise ReauthFailed(REAUTH_RECOVERY if _is_recovery_code(code) else REAUTH_CODE)
        _reauth_passed(rc.user.id, attempt, code=True)
    new_secret = totp.generate_secret()
    enroll_token, token_hash = _new_token()
    now = datetime.now(timezone.utc)
    con = db.get_db()
    with db.tx(con):
        crypto.require_active_user(rc.user.id, con)
        # The account keeps its own authenticator and recovery codes until a
        # code from the new one is confirmed ("a new authenticator", above).
        # The new secret waits apart, sealed (QC-5); one at a time.
        con.execute("DELETE FROM enrollments WHERE user_id=?", (rc.user.id,))
        con.execute(
            "INSERT INTO enrollments(token_hash, user_id, secret, created, expires)"
            " VALUES(?,?,?,?,?)",
            (token_hash, rc.user.id, _seal_pending_secret(rc.user.id, new_secret),
             now.isoformat(timespec="seconds"),
             (now + timedelta(seconds=ENROLL_TTL_S)).isoformat(timespec="seconds")),
        )
    rc.audit("account.totp_reenroll",
             meta={"via": "recovery" if _is_recovery_code(code) else "totp"})
    return ok({
        "step": "enroll",
        "enroll_token": enroll_token,
        "secret": new_secret,
        "otpauth_url": totp.otpauth_url(new_secret, row["email"]),
        "qr_svg": totp.qr_svg(new_secret, row["email"]),
    })


def h_account_recovery_regen(rc: RequestContext):
    body = rc.json()
    password = str(body.get("password", ""))
    # ERRATA E41: the password AND the current authenticator code, or one of
    # the recovery codes. A recovery code starts a new authenticator (re-enroll
    # accepts one), so with the password alone someone holding the session
    # could make codes and replace the authenticator without any code.
    code = str(body.get("code", "")).strip()
    with _recheck(rc) as attempt:
        row = user_by_id(rc.user.id)
        if not verify_password(row["password_hash"], password):
            raise ReauthFailed(REAUTH_PASSWORD)
        if not _claim_second_factor(row, code):
            raise ReauthFailed(REAUTH_RECOVERY if _is_recovery_code(code) else REAUTH_CODE)
        _reauth_passed(rc.user.id, attempt, code=True)
    codes = issue_recovery_codes(rc.user.id)
    rc.audit("account.recovery_regen")
    return ok({"recovery_codes": codes})


def h_account_sessions(rc: RequestContext):
    """The person's sessions; `current` marks the one making this request
    ("this device") so nobody signs themselves out by mistake."""
    items = sessions.list_for_user(rc.user.id)
    row = rc.request.scope.get("balm", {}).get("session") if rc.request is not None else None
    here = row["id"] if row is not None else None
    for item in items:
        # list_for_user shows a 12-character prefix of the stored session key
        item["current"] = bool(here) and item["id"] == str(here)[:sessions.SID_SHOWN] + "\u2026"
    return ok({"sessions": items})


def h_account_session_revoke(rc: RequestContext):
    sid_prefix = str(rc.path.get("sid", ""))
    # QC-4: ids in this table are sha256(cookie) keys; the reference comes
    # from the user's own session list. It is checked before it is used: a
    # "%" (or an empty or short value) once matched, and ended, every session
    # the caller had.
    if not sessions.is_session_ref(sid_prefix):
        raise BadRequest("session reference must be the 12 characters from your session list")
    n = sessions.revoke_by_ref(rc.user.id, sid_prefix)
    if not n:
        raise NotFoundE("session")
    rc.audit("account.session_revoke", target_type="session",
             target_id=sid_prefix)
    return ok({"revoked": n})


def h_account_consents(rc: RequestContext):
    return ok({"consents": consent.get_all(rc.user.id),
               "events": consent.events_for(rc.user.id, limit=50)})


def h_account_consents_set(rc: RequestContext):
    body = rc.json()
    updates = body.get("consents")
    if not isinstance(updates, dict):
        raise BadRequest("consents {scope: bool} required")
    for scope, allowed in updates.items():
        if scope not in consent.SCOPES:
            raise BadRequest(f"unknown scope {scope!r}")
        if not isinstance(allowed, bool):
            raise BadRequest(f"value for {scope!r} must be bool")
    for scope, allowed in updates.items():
        consent.set_consent(rc.user.id, scope, allowed, actor_id=rc.user.id)
    return ok({"consents": consent.get_all(rc.user.id)})


# ------------------------------------------------------------ export/delete
def build_export_zip(app, user_id: str) -> bytes:
    """Account export (ERRATA E1) as bytes: core blobs/, timeline.json,
    consents.json, audit.json, manifest.json + every enabled lane's
    export(rc)/ files. For tests and tools only: the export job never holds
    the archive whole (export_job_handler writes the same files, in the same
    order, straight into a sealed file on disk)."""
    out = io.BytesIO()
    account_export.write_archive(app, user_by_id(user_id), out)
    return out.getvalue()


def export_job_handler(ctx):
    """The account.export job. The archive is written file by file into one
    sealed file on disk (balm.core.account_export); the job's result is a few
    counts, never the archive itself."""
    from . import jobs as jobs_mod

    app = jobs_mod._APP
    ctx.progress(10, "collecting")
    told = [time.monotonic()]

    def progress(done: int, total: int) -> None:
        if time.monotonic() - told[0] >= 2.0:  # a small write, at most every two seconds
            told[0] = time.monotonic()
            ctx.progress(10 + int(75 * done / max(total, 1)), "collecting")

    summary = account_export.build_file(
        app, user_by_id(ctx.user_id), ctx.job_id,
        checkpoint=getattr(ctx, "checkpoint", None), progress=progress)
    ctx.progress(90, "packaging")
    return {"archive": summary}


# An export that was running when the process stopped is not started again by
# the next start (balm.core.jobs.restart_requeue): it may be what stopped it.
# It ends as failed, `interrupted`, and the person asks for it again.
export_job_handler.rerun_after_restart = False
# While an archive is being built the next export waits in the queue, not in
# one of the two job workers every person's jobs share (ERRATA E41).
export_job_handler.can_start = account_export.can_build


def _data_dir():
    """Where this server keeps its files (None before an app is bound)."""
    from . import jobs as jobs_mod

    app = jobs_mod._APP
    return app.state.settings.data_dir if app is not None else None


def clear_stale_exports() -> int:
    """A finished export is a full copy of a person's records, kept as one
    sealed file for its one download (balm.core.account_export). It leaves the
    disk at that download (h_account_export_download); one that is never
    fetched is cleared here, EXPORT_KEEP_S after it was built: the job's
    result goes, then the sweep removes every archive file that no finished
    job stands behind (this one, and whatever a failed or interrupted build
    left). Returns how many exports were cleared."""
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=EXPORT_KEEP_S)).isoformat(
        timespec="seconds")
    con = db.get_db()
    with db.tx(con):
        cleared = con.execute(
            "UPDATE jobs SET result_enc=NULL WHERE kind='account.export'"
            " AND status='done' AND result_enc IS NOT NULL AND updated<=?",
            (cutoff,),
        ).rowcount
    data_dir = _data_dir()
    if data_dir is not None:
        account_export.sweep(data_dir)
    return cleared


def housekeep() -> dict:
    """Small clean-up that must not wait for anybody to sign in. The security
    middleware runs it every few minutes (any request starts it, the health
    probe included), off the request's own path."""
    return {"exports_cleared": clear_stale_exports()}


def _export_in_hand(con, user_id: str) -> str | None:
    """The person's export that still waits to be built. It is built later,
    so it holds whatever they have stored by now. One that is being built
    does not count: its list of stored files may have been taken already,
    before something they added since. Nor does a row that says running
    while no worker runs it (one whose end could not be written)."""
    row = con.execute(
        "SELECT id FROM jobs WHERE user_id=? AND kind='account.export'"
        " AND status='queued' ORDER BY created DESC, rowid DESC LIMIT 1",
        (user_id,)).fetchone()
    return row["id"] if row is not None else None


def h_account_export(rc: RequestContext):
    """At most one export being built and one waiting per person (ERRATA
    E41). Asking again while one waits answers with that one, instead of
    queueing more full copies of the records. Asking while one is being
    built queues one more, which waits its turn: the one being built is not
    handed back, because a file stored since it started may not be in it.
    Checked, queued and audited in one transaction, so two requests at once
    make one export."""
    from . import jobs as jobs_mod

    clear_stale_exports()
    con = db.get_db()
    with db.tx(con):
        job_id = _export_in_hand(con, rc.user.id)
        if job_id is None:
            job_id = jobs_mod.submit("account.export", rc.user.id, {})
            rc.audit("account.export_start", target_type="job", target_id=job_id)
    return ok({"job_id": job_id}, status=202)


def h_account_export_download(rc: RequestContext):
    from . import jobs as jobs_mod

    job_id = rc.path.get("job_id", "")
    # The key first: after the job has been looked at, the next thing that
    # touches the account is the write below, which re-checks it.
    ukey = rc.ukey
    job = jobs_mod.get(job_id, rc.user.id)  # ownership -> NotFound
    if job.kind != "account.export":
        raise NotFoundE("export")
    con = db.get_db()
    row = con.execute(
        "SELECT job_id FROM export_downloads WHERE job_id=?", (job_id,)
    ).fetchone()
    if row is not None:
        raise NotFoundE("already downloaded")  # download once
    if job.status != "done":
        raise NotFoundE("this export is not ready yet")  # nothing is used up
    data_dir = rc.settings.data_dir
    kept = job.result.get("archive") if isinstance(job.result, dict) else None
    try:
        if not isinstance(kept, dict):
            raise FileNotFoundError(job_id)
        archive = account_export.open_file(data_dir, rc.user.id, job_id)
    except (OSError, ValueError):
        # cleared by clear_stale_exports: never hand out an empty file
        raise NotFoundE("this export is no longer kept; start a new one") from None
    try:
        with db.tx(con):
            crypto.require_active_user(rc.user.id, con)
            con.execute(
                "INSERT INTO export_downloads(job_id, user_id, downloaded_at)"
                " VALUES(?,?,?)",
                (job_id, rc.user.id, db.now_iso()),
            )
            # The archive leaves the server with its one download.
            con.execute(
                "UPDATE jobs SET result_enc=NULL WHERE id=? AND user_id=?",
                (job_id, rc.user.id),
            )
        # Off the disk before the first byte is sent: the file is read to its
        # end through the handle that is already open.
        account_export.remove_file(data_dir, rc.user.id, job_id)
        rc.audit("account.export_download", target_type="job", target_id=job_id)
    except BaseException:
        archive.close()
        raise
    headers = {"Content-Disposition": content_disposition(f"balm-export-{rc.user.id}.zip")}
    if isinstance(kept.get("bytes"), int):
        headers["Content-Length"] = str(kept["bytes"])  # the browser can show how far it is
    # Sent a piece at a time; each piece is authenticated before it leaves.
    return StreamingResponse(account_export.read_file(archive, ukey, rc.user.id, job_id),
                             media_type="application/zip", headers=headers)


def h_account_delete(rc: RequestContext):
    # A wrong password or code inside is counted by `_recheck` on the way out,
    # after the delete transaction (when it had begun) has rolled back.
    with _recheck(rc) as attempt:
        return _delete_account(rc, attempt)


def _cleanup_hooks(app) -> list:
    """Everything that removes one person's rows outside the core tables."""
    from . import onboard_tune
    from balm.lanes.litteam import store as litteam_store

    # These core-mounted data features are not entries in ENABLED, but
    # their owner rows participate in the same fail-closed cleanup.
    hooks = [onboard_tune.on_user_delete, litteam_store.on_user_delete]
    for lane in getattr(app.state, "lanes", []) or []:
        hook = getattr(lane, "on_user_delete", None)
        if hook is not None:
            hooks.append(hook)
    return hooks


def _erase_core_rows(con, user_id: str, old_email: str) -> list:
    """The core half of deleting an account, inside the caller's transaction
    and after the cleanup hooks: blob rows, the key (crypto-shred), identity,
    credentials, sessions and every core table keyed by the person. Returns
    the ids of the blob files to unlink once the transaction has committed."""
    blob_ids = [r[0] for r in con.execute("SELECT id FROM blobs WHERE user_id=?", (user_id,))]
    con.execute("DELETE FROM blobs WHERE user_id=?", (user_id,))
    crypto.keyring.shred(user_id)
    con.execute(
        "UPDATE users SET disabled=1,"
        " email='deleted+'||id||'@balm.invalid', display_name='deleted account',"
        # QC-5 residual clear: second factor + password never linger
        " password_hash='', totp_secret=NULL, totp_secret_enc=NULL,"
        " totp_step_used=0"
        " WHERE id=?",
        (user_id,),
    )
    # QC-4/QL-5 residual clear: dead credentials and identifiers
    con.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    con.execute("DELETE FROM recovery_codes WHERE user_id=?", (user_id,))
    con.execute(
        "DELETE FROM login_challenges WHERE user_id=?", (user_id,)
    )
    con.execute(
        "DELETE FROM enrollments WHERE user_id=?", (user_id,)
    )
    con.execute("DELETE FROM invites WHERE email=?", (old_email,))
    for table in ("jobs", "export_downloads", "home_layout", "timeline_events", "consents"):
        con.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))
    return blob_ids


def reapply_deletion(app, user_id: str) -> bool:
    """Delete again an account that its owner deleted AFTER the snapshot that
    is being restored was taken (deploy/ops.py restore, through
    deploy/account_tool.py; never over HTTP). The restored copy holds the
    account as it was, key included, so the same clean-up runs on it: the
    cards' hooks, then the core rows and the key. False when there is nothing
    to do (no such account in this copy, or already deleted in it). Any
    failure raises with nothing changed; the restore then stops."""
    con = db.get_db()
    row = user_by_id(user_id)
    if row is None or con.execute(
            "SELECT 1 FROM user_shredded WHERE user_id=?", (user_id,)).fetchone():
        return False
    store: blobs_mod.BlobStore = app.state.blobs
    with db.tx(con):
        for hook in _cleanup_hooks(app):
            hook(user_id)
        blob_ids = _erase_core_rows(con, user_id, row["email"])
        audit.record(None, "account.delete_reapplied", subject_user_id=user_id,
                     meta={"blobs": len(blob_ids), "after": "restore"})
    for blob_id in blob_ids:
        store._path(blob_id).unlink(missing_ok=True)
    account_export.remove_for_user(store.data_dir, user_id)
    return True


def _delete_account(rc: RequestContext, attempt: tuple):
    body = rc.json()
    password = str(body.get("password", ""))
    code = str(body.get("code", ""))
    row = user_by_id(rc.user.id)
    if not verify_password(row["password_hash"], password):
        raise ReauthFailed(REAUTH_PASSWORD)
    old_email = row["email"]
    store: blobs_mod.BlobStore = rc.app.state.blobs
    con = db.get_db()

    def checkpoint_cleanup(*, committed: bool):
        # A reader may prevent TRUNCATE without raising. Do not wait on it,
        # change another connection, or treat an unconsumed result as success.
        try:
            timeout = con.execute("PRAGMA busy_timeout").fetchone()[0]
            try:
                con.execute("PRAGMA busy_timeout=0")
                result = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                result = tuple(result) if result is not None else None
            finally:
                con.execute(f"PRAGMA busy_timeout={int(timeout)}")
        except Exception:
            result = None
        if result == (0, 0, 0):
            return
        if committed:
            # The transaction is already durable: never imply a rollback or
            # report deleted=True while old key pages may still be recoverable.
            raise ApiError("deletion_cleanup_pending", 503,
                           "account disabled and live keys/sessions removed; disk cleanup pending; operator assistance required") from None
        if result is None:
            raise ApiError("deletion_unavailable", 503,
                           "database cleanup unavailable; account unchanged; retry later") from None
        raise ApiError("deletion_busy", 409,
                       "database cleanup busy; account unchanged; retry after readers finish")

    # Before consuming MFA or changing account/key state where possible.
    # An empty-WAL main-file reader or a new reader can evade this check, so
    # success still requires the independent postcommit checkpoint below.
    checkpoint_cleanup(committed=False)
    with db.tx(con):
        # A worker owns an in-memory UDK until its handler returns. Do not
        # claim deletion while one is running, or kill unrelated threads.
        # BEGIN IMMEDIATE serializes this check against claims/submissions.
        if con.execute("SELECT 1 FROM jobs WHERE user_id=? AND status='running'", (rc.user.id,)).fetchone():
            raise ApiError("deletion_busy", 409, "wait for active jobs before deleting")
        if not _verify_user_totp(rc.user.id, get_totp_secret(row), code):
            raise ReauthFailed(REAUTH_CODE)
        # Password and code were both right: the re-check counts go, inside
        # this transaction (they come back if the deletion does not complete).
        _reauth_passed(rc.user.id, attempt, code=True)
        for hook in _cleanup_hooks(rc.app):
            try:
                hook(rc.user.id)
            except Exception:
                # No clinical exception text, no swallowed cleanup error,
                # no shred: the outer tx rolls back every hook's SQL.
                raise ApiError("deletion_unavailable", 503, "account cleanup unavailable; retry later") from None
        blob_ids = _erase_core_rows(con, rc.user.id, old_email)
        audit.record(rc.user.id, "account.delete", subject_user_id=rc.user.id,
                     meta={"blobs": len(blob_ids)}, ip=rc.ip)
    # Only remove ciphertext files after the key/metadata transaction commits.
    for blob_id in blob_ids:
        try:
            store._path(blob_id).unlink(missing_ok=True)
        except OSError:
            pass  # orphaned ciphertext cannot be decrypted after the shred
    # An export archive that was waiting for its download goes with the account.
    account_export.remove_for_user(store.data_dir, rc.user.id)
    # Clear the dead session even when postcommit cleanup needs an operator.
    rc.delete_session_cookie()
    # QC-11: only acknowledge completed key-page cleanup, not a busy/error
    # result that can retain wrapped UDKs in the main DB or old WAL frames.
    checkpoint_cleanup(committed=True)
    return ok({"deleted": True})


# ------------------------------------------------------------------ routes
def build_routes() -> list[Route]:
    return [
        Route("POST", "/api/auth/login", h_login, auth=False),
        Route("POST", "/api/auth/totp", h_totp, auth=False),
        Route("POST", "/api/auth/invite/accept", h_invite_accept, auth=False),
        Route("GET", "/api/auth/invite/{token}", h_invite_peek, auth=False),
        Route("POST", "/api/auth/enroll/confirm", h_enroll_confirm, auth=False),
        Route("POST", "/api/auth/reset/accept", h_reset_accept, auth=False),
        Route("GET", "/api/auth/reset/{token}", h_reset_peek, auth=False),
        Route("POST", "/api/auth/notices/seen", h_notices_seen, role="member"),
        Route("POST", "/api/auth/logout", h_logout, role="member"),
        Route("GET", "/api/auth/session", h_session, role="member"),
        Route("GET", "/api/account/profile", h_account_profile, role="member"),
        Route("PUT", "/api/account/profile", h_account_profile_update, role="member"),
        Route("POST", "/api/account/password", h_account_password_change, role="member"),
        Route("POST", "/api/account/totp/re-enroll", h_account_totp_reenroll, role="member"),
        Route("POST", "/api/account/totp/confirm", h_enroll_confirm, role="member"),
        Route("POST", "/api/account/recovery/regenerate", h_account_recovery_regen, role="member"),
        Route("GET", "/api/account/sessions", h_account_sessions, role="member"),
        Route("POST", "/api/account/sessions/{sid}/revoke", h_account_session_revoke, role="member"),
        Route("GET", "/api/account/consents", h_account_consents, role="member"),
        Route("PUT", "/api/account/consents", h_account_consents_set, role="member"),
        Route("POST", "/api/account/export", h_account_export, role="member"),
        Route("GET", "/api/account/export/{job_id}", h_account_export_download, role="member"),
        Route("POST", "/api/account/delete", h_account_delete, role="member"),
    ]
