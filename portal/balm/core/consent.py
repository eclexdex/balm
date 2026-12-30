"""balm.core.consent — consent scopes (CONTRACT §3).

Scopes: store (required to upload anything), ai_processing, literature,
swarm, share_clinician. require(rc, scope) raises ConsentRequired -> 409
consent_required with the scope; allows/revokes are audited and versioned
(consent_events).
"""
from __future__ import annotations

from . import audit, crypto, db

SCOPES = ("store", "ai_processing", "literature", "swarm", "share_clinician", "meds_web_lookup")
DEFAULT_ALLOWED = ("store",)  # accepted with the account; the rest opt-in


class ConsentRequired(Exception):
    def __init__(self, scope: str):
        self.scope = scope
        super().__init__(f"consent required: {scope}")


def is_allowed(user_id: str, scope: str) -> bool:
    if scope not in SCOPES:
        raise ValueError(f"unknown scope {scope!r}")
    con = db.get_db()
    row = con.execute(
        "SELECT allowed FROM consents WHERE user_id=? AND scope=?", (user_id, scope)
    ).fetchone()
    return bool(row and row["allowed"])


def require(rc, scope: str) -> None:
    """Raise ConsentRequired unless the rc's user allowed the scope."""
    if not is_allowed(rc.user.id, scope):
        raise ConsentRequired(scope)


def get_all(user_id: str) -> dict[str, bool]:
    con = db.get_db()
    rows = con.execute(
        "SELECT scope, allowed FROM consents WHERE user_id=?", (user_id,)
    ).fetchall()
    have = {r["scope"]: bool(r["allowed"]) for r in rows}
    return {s: have.get(s, s in DEFAULT_ALLOWED) for s in SCOPES}


def set_consent(
    user_id: str, scope: str, allowed: bool, *, actor_id: str | None = None
) -> None:
    if scope not in SCOPES:
        raise ValueError(f"unknown scope {scope!r}")
    con = db.get_db()
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        con.execute(
            "INSERT INTO consents(user_id, scope, allowed, updated) VALUES(?,?,?,?)"
            " ON CONFLICT(user_id, scope) DO UPDATE SET allowed=excluded.allowed,"
            " updated=excluded.updated",
            (user_id, scope, 1 if allowed else 0, db.now_iso()),
        )
        con.execute(
            "INSERT INTO consent_events(user_id, scope, allowed, actor_id, ts)"
            " VALUES(?,?,?,?,?)",
            (user_id, scope, 1 if allowed else 0, actor_id, db.now_iso()),
        )
        # Only core owns consent events. Purge the optional derived Records
        # cache in this same transaction, including for a later re-allow.
        if not allowed and scope in ("store", "ai_processing") and con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='records_atlas_vectors'"
        ).fetchone():
            con.execute("DELETE FROM records_atlas_vectors WHERE user_id=?", (user_id,))
    audit.record(
        actor_id or user_id,
        "consent.allow" if allowed else "consent.revoke",
        subject_user_id=user_id,
        target_type="consent",
        target_id=scope,
        meta={"scope": scope, "allowed": allowed},
    )


def events_for(user_id: str, limit: int = 200) -> list[dict]:
    con = db.get_db()
    rows = con.execute(
        "SELECT * FROM consent_events WHERE user_id=? ORDER BY id DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    return [
        {
            "id": r["id"],
            "scope": r["scope"],
            "allowed": bool(r["allowed"]),
            "actor_id": r["actor_id"],
            "ts": r["ts"],
        }
        for r in rows
    ]


def set_defaults_for_user(user_id: str) -> None:
    """Insert default consent rows at account creation (no audit noise)."""
    con = db.get_db()
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        for s in DEFAULT_ALLOWED:
            con.execute(
                "INSERT OR IGNORE INTO consents(user_id, scope, allowed, updated)"
                " VALUES(?,?,?,?)",
                (user_id, s, 1, db.now_iso()),
            )
            con.execute(
                "INSERT INTO consent_events(user_id, scope, allowed, actor_id, ts)"
                " VALUES(?,?,1,?,?)",
                (user_id, s, user_id, db.now_iso()),
            )
