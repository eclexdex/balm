"""Swarm run storage: one row per run, everything clinical encrypted under the
user's UDK; only counts and status are plaintext columns (audit/card safe).
Status: running -> held -> released | discarded ; failed on error.
"""
from __future__ import annotations

import json
import secrets
import sqlite3

from balm.core import crypto, db

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
CREATE TABLE swarm_runs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    job_id TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    error TEXT,
    n_records INTEGER NOT NULL DEFAULT 0,
    n_claims INTEGER NOT NULL DEFAULT 0,
    n_dropped INTEGER NOT NULL DEFAULT 0,
    payload_enc BLOB NOT NULL,
    created TEXT NOT NULL,
    updated TEXT NOT NULL,
    released_at TEXT
);
CREATE INDEX swarm_runs_user ON swarm_runs(user_id, created);
""",
    ),
]

STATUSES = ("running", "held", "released", "discarded", "failed")


class RunNotFound(Exception):
    """Unknown run OR a run owned by another user (404, never 403)."""


class RunStateError(Exception):
    """A stale worker or human action cannot rewrite a terminal run."""


def _aad(run_id: str) -> str:
    return f"swarm:{run_id}"


def _seal(user_id: str, run_id: str, payload: dict) -> bytes:
    ukey = crypto.keyring.for_user(user_id)
    return ukey.seal_json(payload, _aad(run_id))


def _open(user_id: str, run_id: str, blob: bytes) -> dict:
    ukey = crypto.keyring.for_user(user_id)
    return ukey.open_json(blob, _aad(run_id))


def new_run(user_id: str, *, question: str, records: list[dict], job_id: str | None) -> str:
    run_id = "sr_" + secrets.token_hex(10)
    payload = {
        "question": question,
        "records": records,
        "roster": [],
        "claims": [],
        "groups": [],
        "dropped": {"uncited": 0, "foreign": 0, "foreign_cites": 0},
        "lit_hits": [],
        "synthesis": None,
    }
    now = db.now_iso()
    con = db.get_db()
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        con.execute(
            "INSERT INTO swarm_runs(id, user_id, job_id, status, n_records,"
            " payload_enc, created, updated) VALUES(?,?,?,?,?,?,?,?)",
            (run_id, user_id, job_id, "running", len(records),
             _seal(user_id, run_id, payload), now, now),
        )
    return run_id


def _row_exists(con: sqlite3.Connection, run_id: str, user_id: str):
    row = con.execute(
        "SELECT * FROM swarm_runs WHERE id=? AND user_id=?", (run_id, user_id)
    ).fetchone()
    if row is None:
        raise RunNotFound(run_id)
    return row


def update_payload(user_id: str, run_id: str, payload: dict, *,
                   counts: tuple[int, int, int] | None = None) -> None:
    """Replace the encrypted payload (live roster updates from the job)."""
    con = db.get_db()
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        row = _row_exists(con, run_id, user_id)
        if row["status"] != "running":
            raise RunStateError("run is not running")
        n_claims, n_records, n_dropped = counts if counts else (
            len(payload.get("claims", [])),
            len(payload.get("records", [])),
            (payload.get("dropped", {}).get("uncited", 0)
             + payload.get("dropped", {}).get("foreign", 0)),
        )
        con.execute(
            "UPDATE swarm_runs SET payload_enc=?, n_claims=?, n_records=?,"
            " n_dropped=?, updated=? WHERE id=? AND user_id=?",
            (_seal(user_id, run_id, payload), n_claims, n_records, n_dropped,
             db.now_iso(), run_id, user_id),
        )


def set_status(user_id: str, run_id: str, status: str, *,
               error: str | None = None, released: bool = False) -> None:
    if status not in STATUSES:
        raise ValueError(f"bad status {status!r}")
    con = db.get_db()
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        row = _row_exists(con, run_id, user_id)
        transitions = {"running": {"held", "failed"},
                       "held": {"released", "discarded"},
                       "released": {"discarded"},
                       "failed": {"discarded"}}
        if status not in transitions.get(row["status"], set()):
            raise RunStateError("run state changed")
        con.execute(
            "UPDATE swarm_runs SET status=?, error=?, updated=?,"
            " released_at=COALESCE(?, released_at) WHERE id=? AND user_id=?",
            (status, error, db.now_iso(),
             db.now_iso() if released else None, run_id, user_id),
        )


def get(user_id: str, run_id: str) -> dict:
    """Decrypted run: {id, status, error, job_id, created, updated,
    released_at, n_records, n_claims, n_dropped, question, records, roster,
    claims, groups, dropped, lit_hits, synthesis}."""
    con = db.get_db()
    row = con.execute(
        "SELECT * FROM swarm_runs WHERE id=? AND user_id=?", (run_id, user_id)
    ).fetchone()
    if row is None:
        raise RunNotFound(run_id)
    try:
        payload = _open(user_id, run_id, row["payload_enc"])
    except crypto.CryptoError:
        payload = {"question": "", "records": [], "roster": [], "claims": [],
                   "groups": [], "dropped": {}, "lit_hits": [],
                   "synthesis": None}
    return {
        "id": row["id"],
        "job_id": row["job_id"],
        "status": row["status"],
        "error": row["error"],
        "created": row["created"],
        "updated": row["updated"],
        "released_at": row["released_at"],
        "n_records": row["n_records"],
        "n_claims": row["n_claims"],
        "n_dropped": row["n_dropped"],
        **payload,
    }


def list_runs(user_id: str, limit: int = 50) -> list[dict]:
    """Run list with decrypted question (for the owner only)."""
    con = db.get_db()
    rows = con.execute(
        "SELECT * FROM swarm_runs WHERE user_id=? ORDER BY created DESC, id DESC"
        " LIMIT ?",
        (user_id, max(1, min(limit, 200))),
    ).fetchall()
    out = []
    for row in rows:
        try:
            question = _open(user_id, row["id"], row["payload_enc"]).get("question", "")
        except crypto.CryptoError:
            question = ""
        out.append({
            "id": row["id"], "status": row["status"], "error": row["error"],
            "created": row["created"], "updated": row["updated"],
            "released_at": row["released_at"], "n_records": row["n_records"],
            "n_claims": row["n_claims"], "n_dropped": row["n_dropped"],
            "question": question,
        })
    return out


def summary(user_id: str) -> dict:
    """Counts for the card + audit meta (no decryption)."""
    con = db.get_db()
    rows = con.execute(
        "SELECT status, COUNT(*) AS n FROM swarm_runs WHERE user_id=?"
        " GROUP BY status",
        (user_id,),
    ).fetchall()
    by = {r["status"]: r["n"] for r in rows}
    last = con.execute(
        "SELECT id, status, created FROM swarm_runs WHERE user_id=?"
        " ORDER BY created DESC, id DESC LIMIT 1",
        (user_id,),
    ).fetchone()
    total = sum(by.values())
    return {
        "runs": total,
        "held": by.get("held", 0) + by.get("running", 0),
        "released": by.get("released", 0),
        "discarded": by.get("discarded", 0),
        "failed": by.get("failed", 0),
        "last": {"id": last["id"], "status": last["status"],
                 "created": last["created"]} if last else None,
    }


def released_runs(user_id: str) -> list[dict]:
    """All released runs, decrypted — used by the export hook (ERRATA E1)."""
    con = db.get_db()
    rows = con.execute(
        "SELECT id FROM swarm_runs WHERE user_id=? AND status='released'"
        " ORDER BY created",
        (user_id,),
    ).fetchall()
    return [get(user_id, r["id"]) for r in rows]


# ERRATA E26: the work behind the answer; null in the export of a run stored before it
_E26_KEYS = ("differential", "issues", "minds", "advocate", "seat_questions", "tournament", "unused_records",
             "reading")


def export_json(user_id: str) -> bytes:
    """The released runs, each with everything BALM stored for it (the
    reviewers' memos, the literature found, the plan, what was and was not
    read, the rounds: the page and the sheet show them; the bug hunt of 24
    November found them left out), but the id of the job that ran it."""
    runs = released_runs(user_id)
    doc = {
        "lane": "swarm",
        "kind": "released swarm runs",
        "count": len(runs),
        "runs": [{**dict.fromkeys(_E26_KEYS), **{k: v for k, v in r.items() if k != "job_id"}} for r in runs],
    }
    return json.dumps(doc, indent=2, sort_keys=True).encode("utf-8")
