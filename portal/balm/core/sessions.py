"""balm.core.sessions — server-side sessions with idle/absolute expiry.

QC-4: only sha256(cookie value) is stored; the cookie value itself never
touches the database (a DB-at-rest leak yields no live session ids)."""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

from . import crypto, db


def hash_sid(sid: str) -> str:
    """The at-rest key for a session cookie value (QC-4)."""
    return hashlib.sha256(sid.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def create(user_id: str, *, idle_s: int, abs_s: int) -> dict:
    sid = "s_" + secrets.token_hex(24)
    csrf = secrets.token_hex(24)
    now = _now()
    expires_abs = (now + timedelta(seconds=abs_s)).isoformat(timespec="seconds")
    con = db.get_db()
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        con.execute(
            "INSERT INTO sessions(id, user_id, csrf, created, last_seen,"
            " expires_abs, revoked) VALUES(?,?,?,?,?,?,0)",
            (
                hash_sid(sid),
                user_id,
                csrf,
                now.isoformat(timespec="seconds"),
                now.isoformat(timespec="seconds"),
                expires_abs,
            ),
        )
    return {"id": sid, "csrf": csrf, "user_id": user_id, "expires_abs": expires_abs}


def get_valid(sid: str, *, idle_s: int, abs_s: int, touch: bool = True) -> dict | None:
    con = db.get_db()
    key = hash_sid(sid)
    row = con.execute("SELECT * FROM sessions WHERE id=?", (key,)).fetchone()
    if row is None or row["revoked"]:
        return None
    now = _now()
    try:
        last_seen = _parse(row["last_seen"])
        expires_abs = _parse(row["expires_abs"])
    except ValueError:
        return None
    if now - last_seen > timedelta(seconds=idle_s):
        return None  # idle expiry
    if now >= expires_abs:
        return None  # absolute expiry
    if touch:
        # ERRATA E6: any authenticated request slides the idle deadline
        try:
            with db.tx(con):
                crypto.require_active_user(row["user_id"], con)
                con.execute(
                    "UPDATE sessions SET last_seen=? WHERE id=? AND revoked=0",
                    (now.isoformat(timespec="seconds"), key),
                )
                row = con.execute("SELECT * FROM sessions WHERE id=? AND revoked=0", (key,)).fetchone()
        except crypto.KeyShredded:
            return None
        except sqlite3.OperationalError as exc:
            if (getattr(exc, "sqlite_errorcode", 0) & 0xFF) != sqlite3.SQLITE_BUSY:
                raise
            # ERRATA E41: another writer held the database past its busy
            # timeout. Only this slide of the idle deadline is skipped. The
            # session is read again, because it may have been revoked while
            # this request waited (sign-out, a password change, the admin's
            # revoke), and the account is still checked, by reading.
            row = con.execute("SELECT * FROM sessions WHERE id=? AND revoked=0", (key,)).fetchone()
            if row is None or not _owner_active(con, row["user_id"]):
                return None
    return row


def _owner_active(con, user_id: str) -> bool:
    """crypto.require_active_user's check, by reading: enabled, not shredded."""
    if con.execute("SELECT 1 FROM users WHERE id=? AND disabled=0", (user_id,)).fetchone() is None:
        return False
    return con.execute("SELECT 1 FROM user_shredded WHERE user_id=?", (user_id,)).fetchone() is None


def idle_deadline(session_row, *, idle_s: int) -> str:
    """ERRATA E6: expires = idle deadline (slides), capped by the absolute."""
    base = _parse(session_row["last_seen"]) + timedelta(seconds=idle_s)
    cap = _parse(session_row["expires_abs"])
    return min(base, cap).isoformat(timespec="seconds")


def rotate(sid: str) -> dict:
    """Issue a fresh id+csrf for the same user; revokes the old row."""
    con = db.get_db()
    key = hash_sid(sid)
    with db.tx(con):
        row = con.execute("SELECT * FROM sessions WHERE id=? AND revoked=0", (key,)).fetchone()
        if row is None:
            raise KeyError(sid)
        # create() guards the owner in this same transaction; neither a
        # deletion nor revocation can interleave the remaining rotation.
        new = create(row["user_id"], idle_s=0, abs_s=0)  # placeholder, fixed below
        expires_abs = row["expires_abs"]
        con.execute("UPDATE sessions SET revoked=1 WHERE id=?", (key,))
        con.execute(
            "UPDATE sessions SET expires_abs=? WHERE id=?",
            (expires_abs, hash_sid(new["id"])),
        )
    new["expires_abs"] = expires_abs
    return new


def user_for_session(session_row) -> dict | None:
    con = db.get_db()
    return con.execute(
        "SELECT * FROM users WHERE id=?", (session_row["user_id"],)
    ).fetchone()


def revoke(sid: str) -> None:
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE sessions SET revoked=1 WHERE id=?", (hash_sid(sid),))


def revoke_for_user(user_id: str, keep_sid: str | None = None) -> int:
    con = db.get_db()
    with db.tx(con):
        if keep_sid:
            cur = con.execute(
                "UPDATE sessions SET revoked=1 WHERE user_id=? AND id<>?",
                (user_id, keep_sid),
            )
        else:
            cur = con.execute(
                "UPDATE sessions SET revoked=1 WHERE user_id=?", (user_id,)
            )
    return cur.rowcount


# What a person is shown of one of their sessions, and what they send back to
# end it: the first SID_SHOWN hex digits of the stored (hashed) key.
SID_SHOWN = 12
_HEX = frozenset("0123456789abcdef")


def is_session_ref(value) -> bool:
    """The reference from the session list (or a whole stored key): lower-case
    hex of exactly that length. Nothing else, and so no LIKE wildcard, is ever
    matched against the table."""
    return isinstance(value, str) and len(value) in (SID_SHOWN, 64) and set(value) <= _HEX


def revoke_by_ref(user_id: str, ref: str) -> int:
    """End this person's session(s) whose stored key starts with `ref`.
    Returns how many were ended; 0 for a reference that is not one."""
    if not is_session_ref(ref):
        return 0
    con = db.get_db()
    with db.tx(con):
        return con.execute(
            "UPDATE sessions SET revoked=1 WHERE user_id=? AND substr(id, 1, ?)=?"
            " AND revoked=0",
            (user_id, len(ref), ref),
        ).rowcount


def list_for_user(user_id: str) -> list[dict]:
    con = db.get_db()
    rows = con.execute(
        "SELECT id, created, last_seen, expires_abs, revoked FROM sessions"
        " WHERE user_id=? ORDER BY created DESC",
        (user_id,),
    ).fetchall()
    return [
        {
            "id": r["id"][:SID_SHOWN] + "…",
            "created": r["created"],
            "last_seen": r["last_seen"],
            "expires": r["expires_abs"],
            "revoked": bool(r["revoked"]),
        }
        for r in rows
    ]


def count_active(user_id: str) -> int:
    con = db.get_db()
    row = con.execute(
        "SELECT COUNT(*) AS c FROM sessions WHERE user_id=? AND revoked=0",
        (user_id,),
    ).fetchone()
    return row["c"]
