"""balm.lanes.interview.sharing — one interview, one named account, for a stated time.

The `share_clinician` consent is only the precondition for making a allow. On
its own it gives nobody access, and neither does a role: a clinician or an
admin account reads another person's interview only through a allow row that
names that account, for that one session, until its end date.

A allow:
- is made by the session's owner, for ONE session and ONE account;
- names an existing clinician-role account. The owner identifies it with that
  account's sharing code (the clinician reads it out or writes it down for
  them), so the app never lists or confirms who has an account to anyone who
  does not already hold a code;
- always allows reading; exporting, adding a note and closing only when the
  owner ticked them;
- lasts DEFAULT_DAYS unless the owner picks another length, never more than
  MAX_DAYS;
- ends the moment the owner stops it, its time runs out, or the owner
  withdraws the `share_clinician` consent (for good: turning the consent on
  again does not bring a allow back);
- is on hold, opening nothing, while the named account is disabled, deleted
  or not clinician-role.

`live_allow()` is the only gate. It starts from the allow rows of the CALLER
(recipient_id is in the WHERE clause), never from a session id alone, so holding
an id opens nothing.

Every look by the recipient is written to the audit log with the owner as
subject and the recipient as actor (`record_look`); `looks_for_owner` reads the
same rows back for the owner's "who has looked" list.

Pure library: no Starlette. The allow columns are structural (ids, dates,
flags); nothing from a transcript is stored here.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

from balm.core import audit as audit_mod
from balm.core import crypto as crypto_mod
from balm.core import db as db_mod
from balm.core.crypto import require_active_user

CONSENT_SCOPE = "share_clinician"

# Who can be named. A role is what makes an account nameable; it is never what
# gives access (an admin account is allowed like any other, or not at all).
recipient_ROLES = ("clinician", "admin")

DEFAULT_DAYS = 14
MAX_DAYS = 90
DAY_CHOICES = (1, 7, 14, 30, 90)
MAX_LIVE_PER_SESSION = 5
LIST_CAP = 200

# a allow its owner can still stop: in force, or on hold while the named
# account cannot be used (disabled, deleted, or no longer clinician-role);
# an on-hold allow is in force again if the account is, until it runs out
STOPPABLE = ("active", "person_unavailable")

# what a allow can allow beyond reading
OPTIONAL_ACTS = ("export", "annotate", "close")

# audit actions for a recipient's looks (subject = the owner, actor = the recipient)
LOOK_ACTIONS = {
    "read": "interview.shared_read",
    "export": "interview.shared_export",
    "annotate": "interview.shared_note",
    "close": "interview.shared_close",
}
_LOOK_KIND = {v: k for k, v in LOOK_ACTIONS.items()}
# all a look row may say beyond which session and which allow: counts, and
# the file format of a copy. Nothing else can be written (record_look).
LOOK_DETAIL = {"turns": int, "notes": int, "format": ("json", "txt")}

# sharing code: 12 characters, no look-alikes (no I, L, O, U, 0, 1); ~59 bits
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
CODE_LEN = 12
LOOKUP_TRIES = 10          # wrong codes allowed per person ...
LOOKUP_WINDOW_S = 3600     # ... in this many seconds


class BadParam(ValueError):
    """Input rejected before any storage (-> 400)."""


class NotFound(Exception):
    """Unknown id, or a row that is not the caller's (-> 404, never 403)."""


class ConsentOff(Exception):
    """The owner has not turned on the sharing consent (-> 409)."""


class NoSuchPerson(Exception):
    """The code names nobody who can be shared with (-> 404, one message)."""


class TooManyTries(Exception):
    """Too many wrong codes in a short time (-> 429)."""


# -------------------------------------------------------------------- clock
def now() -> datetime:
    """The one clock read of this module (tests move it)."""
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------- validators
def check_days(v) -> int:
    if v is None:
        return DEFAULT_DAYS
    if isinstance(v, bool) or not isinstance(v, int):
        raise BadParam("days must be a whole number")
    if not (1 <= v <= MAX_DAYS):
        raise BadParam(f"days must be 1..{MAX_DAYS}")
    return v


def check_allow(v) -> dict:
    """{export, annotate, close} -> booleans. Anything not ticked is off."""
    if v is None:
        v = {}
    if not isinstance(v, dict):
        raise BadParam("allow must be an object")
    out = {}
    for key, val in v.items():
        if key not in OPTIONAL_ACTS:
            raise BadParam("allow has an unknown entry")
        if not isinstance(val, bool):
            raise BadParam("allow entries must be true or false")
        out[key] = val
    return {k: bool(out.get(k, False)) for k in OPTIONAL_ACTS}


def normalize_code(v) -> str:
    """The 12 characters of a sharing code, however it was typed."""
    if not isinstance(v, str):
        raise BadParam("code must be text")
    code = "".join(ch for ch in v.upper() if ch not in " -\t")
    if len(code) != CODE_LEN or any(ch not in CODE_ALPHABET for ch in code):
        raise BadParam("that is not a sharing code")
    return code


def format_code(code: str) -> str:
    return "-".join(code[i:i + 4] for i in range(0, len(code), 4))


def code_tag(code: str) -> str:
    """Keyed tag for finding a code without storing it in the clear."""
    key = crypto_mod.secret("interview-share-code")
    return hmac.new(key, code.encode("ascii"), hashlib.sha256).hexdigest()


# ----------------------------------------------------- people (core reads)
def _account(con, user_id: str) -> dict | None:
    row = con.execute(
        "SELECT id, display_name, role, disabled FROM users WHERE id=?",
        (user_id,),
    ).fetchone()
    if row is None:
        return None
    gone = con.execute(
        "SELECT 1 FROM user_shredded WHERE user_id=?", (user_id,)).fetchone()
    return {"id": row["id"], "display_name": row["display_name"],
            "role": row["role"],
            "active": not row["disabled"] and gone is None}


def can_receive(con, user_id: str) -> bool:
    """Is this an active account that a person can name in a allow?"""
    acct = _account(con, user_id)
    return bool(acct and acct["active"] and acct["role"] in recipient_ROLES)


def name_of(con, user_id: str) -> str | None:
    """Display name of an account (None when it no longer exists)."""
    acct = _account(con, user_id)
    return acct["display_name"] if acct else None


# ------------------------------------------------------- the consent state
def _consent_on(con, owner_id: str) -> bool:
    row = con.execute(
        "SELECT allowed FROM consents WHERE user_id=? AND scope=?",
        (owner_id, CONSENT_SCOPE),
    ).fetchone()
    return bool(row and row["allowed"])


def _consent_mark(con, owner_id: str) -> int:
    """The newest consent event for sharing. A allow remembers it; any
    withdrawal recorded after it ends the allow for good."""
    row = con.execute(
        "SELECT COALESCE(MAX(id), 0) AS m FROM consent_events"
        " WHERE user_id=? AND scope=?",
        (owner_id, CONSENT_SCOPE),
    ).fetchone()
    return int(row["m"])


def _withdrawn_at(con, owner_id: str, mark: int) -> str | None:
    """When the owner first withdrew the consent after `mark` (None: never)."""
    row = con.execute(
        "SELECT ts FROM consent_events WHERE user_id=? AND scope=?"
        " AND allowed=0 AND id>? ORDER BY id ASC LIMIT 1",
        (owner_id, CONSENT_SCOPE, mark),
    ).fetchone()
    return row["ts"] if row else None


# -------------------------------------------------------------------- allows
def _allow_dict(row) -> dict:
    return {
        "id": row["id"],
        "session_id": row["session_id"],
        "owner_id": row["owner_id"],
        "recipient_id": row["recipient_id"],
        "allows": {"read": True,
                   "export": bool(row["can_export"]),
                   "annotate": bool(row["can_annotate"]),
                   "close": bool(row["can_close"])},
        "created": row["created"],
        "expires": row["expires"],
        "revoked_at": row["revoked_at"],
        "ended_reason": row["ended_reason"],
        "consent_mark": row["consent_mark"],
    }


def _standing(con, allow: dict, at: str) -> tuple[str, str | None]:
    """(status, ended_at) of one allow at time `at`: the one place that says
    whether a allow is in force.

    active | revoked | replaced | consent_off | expired | person_unavailable
    """
    if allow["revoked_at"]:
        why = allow["ended_reason"] if allow["ended_reason"] in (
            "revoked", "replaced") else "revoked"
        return why, allow["revoked_at"]
    expired = allow["expires"] <= at
    withdrawn = _withdrawn_at(con, allow["owner_id"], allow["consent_mark"])
    if withdrawn is not None and not (expired and allow["expires"] <= withdrawn):
        return "consent_off", withdrawn      # for good: see _withdrawn_at
    if expired:
        return "expired", allow["expires"]
    if not _consent_on(con, allow["owner_id"]):
        return "consent_off", None
    if not can_receive(con, allow["recipient_id"]):
        return "person_unavailable", None
    owner = _account(con, allow["owner_id"])
    if owner is None or not owner["active"]:
        return "person_unavailable", None
    return "active", None


def live_allow(con, *, session_id: str, recipient_id: str) -> dict | None:
    """THE gate. The allow that lets `recipient_id` look at `session_id` right
    now, or None. Fails closed: any doubt is None.

    Starts from the caller's own allow rows; a session id alone finds nothing.
    """
    if not isinstance(session_id, str) or not isinstance(recipient_id, str):
        return None
    at = _iso(now())
    rows = con.execute(
        "SELECT g.* FROM interview_allows g"
        " JOIN interview_sessions s ON s.id=g.session_id AND s.user_id=g.owner_id"
        " WHERE g.session_id=? AND g.recipient_id=?"
        " ORDER BY g.created DESC, g.id DESC LIMIT ?",
        (session_id, recipient_id, LIST_CAP),
    ).fetchall()
    for row in rows:
        allow = _allow_dict(row)
        if allow["owner_id"] == recipient_id:
            continue
        if _standing(con, allow, at)[0] == "active":
            return allow
    return None


def create_allow(con, *, owner_id: str, session_id: str, recipient_id: str,
                 days: int, allow: dict) -> dict:
    """The owner shares ONE of their sessions with ONE account.

    One write transaction: ownership, the consent, the named account and the
    insert cannot be separated by a withdrawal or a deletion.
    """
    days = check_days(days)
    allow = check_allow(allow)
    moment = now()
    created = _iso(moment)
    expires = _iso(moment + timedelta(days=days))
    gid = secrets.token_hex(8)
    with db_mod.tx(con):
        require_active_user(owner_id, con)
        mine = con.execute(
            "SELECT 1 FROM interview_sessions WHERE id=? AND user_id=?",
            (session_id, owner_id),
        ).fetchone()
        if mine is None:
            raise NotFound("no such interview session")
        if not _consent_on(con, owner_id):
            raise ConsentOff(CONSENT_SCOPE)
        if recipient_id == owner_id or not can_receive(con, recipient_id):
            raise NoSuchPerson("nobody to share with")
        rows = con.execute(
            "SELECT * FROM interview_allows WHERE session_id=? AND owner_id=?"
            " AND revoked_at IS NULL",
            (session_id, owner_id),
        ).fetchall()
        live = 0
        for row in rows:
            if _standing(con, _allow_dict(row), created)[0] not in STOPPABLE:
                continue
            if row["recipient_id"] != recipient_id:
                live += 1
                continue
            # sharing again with the same person replaces what they had
            con.execute(
                "UPDATE interview_allows SET revoked_at=?,"
                " ended_reason='replaced' WHERE id=? AND owner_id=?",
                (created, row["id"], owner_id),
            )
        if live >= MAX_LIVE_PER_SESSION:
            raise BadParam("this interview is already shared with"
                           f" {MAX_LIVE_PER_SESSION} people")
        con.execute(
            "INSERT INTO interview_allows(id, session_id, owner_id, recipient_id,"
            " can_export, can_annotate, can_close, consent_mark, created,"
            " expires) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (gid, session_id, owner_id, recipient_id,
             1 if allow["export"] else 0, 1 if allow["annotate"] else 0,
             1 if allow["close"] else 0, _consent_mark(con, owner_id),
             created, expires),
        )
    return {**get_allow(con, owner_id=owner_id, allow_id=gid), "days": days}


def _owner_row(con, owner_id: str, allow_id: str):
    return con.execute(
        "SELECT * FROM interview_allows WHERE id=? AND owner_id=?",
        (allow_id, owner_id),
    ).fetchone()


def _owner_view(con, row, at: str) -> dict:
    allow = _allow_dict(row)
    status, ended_at = _standing(con, allow, at)
    acct = _account(con, allow["recipient_id"])
    return {
        "id": allow["id"],
        "session_id": allow["session_id"],
        "recipient_id": allow["recipient_id"],
        "person": {"name": acct["display_name"] if acct else None},
        "allows": allow["allows"],
        "created": allow["created"],
        "expires": allow["expires"],
        "status": status,
        "ended_at": ended_at,
    }


def get_allow(con, *, owner_id: str, allow_id: str) -> dict:
    row = _owner_row(con, owner_id, allow_id)
    if row is None:
        raise NotFound("no such sharing")
    return _owner_view(con, row, _iso(now()))


def revoke_allow(con, *, owner_id: str, allow_id: str) -> dict:
    """The owner stops one allow. Takes effect with this commit; needs no
    consent and no reason. Stopping one that already ended changes nothing."""
    with db_mod.tx(con):
        row = _owner_row(con, owner_id, allow_id)
        if row is None:
            raise NotFound("no such sharing")
        if row["revoked_at"] is None:
            con.execute(
                "UPDATE interview_allows SET revoked_at=?,"
                " ended_reason='revoked' WHERE id=? AND owner_id=?"
                " AND revoked_at IS NULL",
                (_iso(now()), allow_id, owner_id),
            )
    return get_allow(con, owner_id=owner_id, allow_id=allow_id)


def list_for_owner(con, owner_id: str) -> list[dict]:
    """Every allow the owner made, newest first, with where each stands."""
    at = _iso(now())
    rows = con.execute(
        "SELECT * FROM interview_allows WHERE owner_id=?"
        " ORDER BY created DESC, id DESC LIMIT ?",
        (owner_id, LIST_CAP),
    ).fetchall()
    return [_owner_view(con, r, at) for r in rows]


def list_for_recipient(con, recipient_id: str) -> list[dict]:
    """What is shared with this account right now. Names and dates only:
    nothing from an interview is in this list, so it is not a look."""
    rows = con.execute(
        "SELECT session_id FROM interview_allows WHERE recipient_id=?"
        " ORDER BY created DESC, id DESC LIMIT ?",
        (recipient_id, LIST_CAP),
    ).fetchall()
    out, seen = [], set()
    for row in rows:
        if row["session_id"] in seen:
            continue
        seen.add(row["session_id"])
        allow = live_allow(con, session_id=row["session_id"],
                           recipient_id=recipient_id)
        if allow is None:
            continue
        out.append({
            "allow_id": allow["id"],
            "session_id": allow["session_id"],
            "member": {"name": name_of(con, allow["owner_id"])},
            "allows": allow["allows"],
            "created": allow["created"],
            "expires": allow["expires"],
        })
    return out


# --------------------------------------------------------------------- looks
def record_look(con, allow: dict, kind: str, *, counts: dict | None = None,
                ip: str | None = None) -> int:
    """One audit row for one look: the owner is the subject, the recipient the
    actor. Codes and counts only; nothing from the transcript.

    The row's number is also filed under the owner (interview_looks), so
    their "who has looked" list is found without reading through everyone's
    audit rows. Both writes are one transaction on `con` (the calling
    thread's connection, as everywhere in this lane).
    """
    if kind not in LOOK_ACTIONS:
        raise ValueError("unknown kind of look")
    meta = {"session": allow["session_id"], "allow": allow["id"]}
    for key, val in (counts or {}).items():
        allowed = LOOK_DETAIL.get(key)
        if allowed is int:
            ok = isinstance(val, int) and not isinstance(val, bool) and val >= 0
        else:
            ok = allowed is not None and val in allowed
        if not ok:
            raise ValueError("look detail must be a known count or code")
        meta[key] = val
    with db_mod.tx(con):
        require_active_user(allow["owner_id"], con)
        seq = audit_mod.record(
            allow["recipient_id"], LOOK_ACTIONS[kind],
            subject_user_id=allow["owner_id"],
            target_type="interview", target_id=allow["session_id"],
            meta=meta, ip=ip,
        )
        con.execute(
            "INSERT INTO interview_looks(seq, owner_id) VALUES(?,?)",
            (seq, allow["owner_id"]),
        )
    return seq


def looks_for_owner(con, owner_id: str, limit: int = LIST_CAP) -> list[dict]:
    """Who looked at the owner's interviews, what they did, and when: the
    audit rows written by record_look, newest first. What is shown comes
    from the audit log itself; interview_looks only says which rows."""
    marks = ",".join("?" for _ in LOOK_ACTIONS)
    rows = con.execute(
        "SELECT a.seq, a.ts, a.actor_id, a.action, a.target_id"
        " FROM interview_looks k JOIN audit_log a ON a.seq=k.seq"
        f" WHERE k.owner_id=? AND a.subject_user_id=? AND a.action IN ({marks})"
        " ORDER BY k.seq DESC LIMIT ?",
        (owner_id, owner_id, *LOOK_ACTIONS.values(),
         max(1, min(int(limit), LIST_CAP))),
    ).fetchall()
    names: dict[str, str | None] = {}
    out = []
    for row in rows:
        actor = row["actor_id"]
        if actor not in names:
            names[actor] = name_of(con, actor) if actor else None
        out.append({"seq": row["seq"], "when": row["ts"],
                    "who": names[actor], "what": _LOOK_KIND[row["action"]],
                    "session_id": row["target_id"]})
    return out


# ------------------------------------------------------------ sharing codes
def _code_aad(user_id: str) -> str:
    return f"interview_share_code:{user_id}"


def get_code(con, ukey, user_id: str) -> str | None:
    row = con.execute(
        "SELECT code_enc FROM interview_share_codes WHERE user_id=?",
        (user_id,),
    ).fetchone()
    if row is None:
        return None
    return format_code(ukey.open(row["code_enc"], _code_aad(user_id)).decode("ascii"))


def new_code(con, ukey, user_id: str) -> str:
    """Give this account a fresh sharing code. An earlier code stops working
    at once; what is already shared with the account is not touched."""
    for _attempt in range(5):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
        try:
            with db_mod.tx(con):
                require_active_user(user_id, con)
                con.execute(
                    "INSERT INTO interview_share_codes(user_id, code_tag,"
                    " code_enc, created) VALUES(?,?,?,?)"
                    " ON CONFLICT(user_id) DO UPDATE SET"
                    " code_tag=excluded.code_tag, code_enc=excluded.code_enc,"
                    " created=excluded.created",
                    (user_id, code_tag(code),
                     ukey.seal(code.encode("ascii"), _code_aad(user_id)),
                     _iso(now())),
                )
            return format_code(code)
        except sqlite3.IntegrityError:
            continue  # the tag is already someone's code: draw again
    raise RuntimeError("could not make a sharing code")


def resolve_code(con, code: str, *, asker_id: str) -> dict | None:
    """The account a (normalized) code names, when the asker may share with
    it; None for an unknown code, the asker's own code, or an account that
    can no longer be shared with. One answer for all of those."""
    row = con.execute(
        "SELECT user_id FROM interview_share_codes WHERE code_tag=?",
        (code_tag(code),),
    ).fetchone()
    if row is None or row["user_id"] == asker_id:
        return None
    if not can_receive(con, row["user_id"]):
        return None
    return {"id": row["user_id"], "display_name": name_of(con, row["user_id"])}


# wrong-code limiter: process-local (the portal runs one worker), per person
_TRIES: dict[str, list[float]] = {}
_TRIES_LOCK = threading.Lock()


def _recent_tries(user_id: str, at: float) -> list[float]:
    kept = [t for t in _TRIES.get(user_id, ()) if at - t < LOOKUP_WINDOW_S]
    if kept:
        _TRIES[user_id] = kept
    else:
        _TRIES.pop(user_id, None)
    return kept


def find_person(con, raw_code, *, asker_id: str) -> dict:
    """Code typed by `asker_id` -> {"id", "display_name"}.

    BadParam for something that is not a code, NoSuchPerson for a code that
    names nobody they can share with, TooManyTries after LOOKUP_TRIES wrong
    codes inside LOOKUP_WINDOW_S (checked before the code is looked at)."""
    at = time.monotonic()
    with _TRIES_LOCK:
        if len(_recent_tries(asker_id, at)) >= LOOKUP_TRIES:
            raise TooManyTries("too many wrong codes")
    code = normalize_code(raw_code)
    person = resolve_code(con, code, asker_id=asker_id)
    if person is None:
        with _TRIES_LOCK:
            _TRIES.setdefault(asker_id, []).append(at)
        raise NoSuchPerson("nobody has that code")
    return person


# -------------------------------------------------------- the one-time notice
def notice_for(con, user_id: str) -> dict | None:
    """The unread notice for a person whose interviews were open to clinician
    accounts under the old rule (written once, by migration)."""
    row = con.execute(
        "SELECT reason FROM interview_share_notice WHERE user_id=?"
        " AND seen_at IS NULL",
        (user_id,),
    ).fetchone()
    return {"kind": row["reason"]} if row else None


def mark_notice_seen(con, user_id: str) -> None:
    with db_mod.tx(con):
        require_active_user(user_id, con)
        con.execute(
            "UPDATE interview_share_notice SET seen_at=? WHERE user_id=?"
            " AND seen_at IS NULL",
            (_iso(now()), user_id),
        )


# ---------------------------------------------------------------- migrations
# Appended to the lane's steps (engine.MIGRATIONS holds 1..5). Append-only.
MIGRATIONS: list[tuple[int, str]] = [
    (6, """
     CREATE TABLE interview_allows(
       id TEXT PRIMARY KEY,
       session_id TEXT NOT NULL REFERENCES interview_sessions(id) ON DELETE CASCADE,
       owner_id TEXT NOT NULL,
       recipient_id TEXT NOT NULL,
       can_export INTEGER NOT NULL DEFAULT 0,
       can_annotate INTEGER NOT NULL DEFAULT 0,
       can_close INTEGER NOT NULL DEFAULT 0,
       consent_mark INTEGER NOT NULL,
       created TEXT NOT NULL,
       expires TEXT NOT NULL,
       revoked_at TEXT,
       ended_reason TEXT)"""),
    (7, """
     CREATE INDEX interview_allows_by_recipient
       ON interview_allows(recipient_id, session_id)"""),
    (8, """
     CREATE INDEX interview_allows_by_owner
       ON interview_allows(owner_id, session_id)"""),
    (9, """
     CREATE TABLE interview_share_codes(
       user_id TEXT PRIMARY KEY,
       code_tag TEXT NOT NULL UNIQUE,
       code_enc BLOB NOT NULL,
       created TEXT NOT NULL)"""),
    (10, """
     CREATE TABLE interview_share_notice(
       user_id TEXT PRIMARY KEY,
       reason TEXT NOT NULL,
       seen_at TEXT)"""),
    # The old rule let any clinician or admin account that held a session id
    # read it while the owner's sharing consent was on. That access ended with
    # this release (nothing is carried over: there were no named people to
    # carry). Everyone who had the consent on and has an interview is told
    # once, on their next visit. Safe to run on any database: no rows, no
    # notices; INSERT OR IGNORE never doubles one.
    (11, """
     INSERT OR IGNORE INTO interview_share_notice(user_id, reason)
       SELECT c.user_id, 'named_person' FROM consents c
        WHERE c.scope='share_clinician' AND c.allowed=1
          AND EXISTS (SELECT 1 FROM interview_sessions s
                       WHERE s.user_id=c.user_id)"""),
    # which audit rows are looks at whose interviews (see record_look)
    (12, """
     CREATE TABLE interview_looks(
       seq INTEGER PRIMARY KEY,
       owner_id TEXT NOT NULL)"""),
    (13, """
     CREATE INDEX interview_looks_by_owner
       ON interview_looks(owner_id, seq)"""),
]
