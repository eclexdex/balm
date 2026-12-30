"""Owner-scoped, authenticated-encryption snapshots and atomic audit close."""
from __future__ import annotations

import secrets

from balm.core import audit, crypto, db
from balm.lanes.lifecycle import user_delete_hook

on_user_delete = user_delete_hook("litteam_runs")

MIGRATIONS: list[tuple[int, object]] = [(1, """
CREATE TABLE litteam_runs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    job_id TEXT,
    status TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    audited INTEGER NOT NULL DEFAULT 0,
    payload_enc BLOB NOT NULL,
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE INDEX litteam_runs_owner ON litteam_runs(user_id, created);
CREATE UNIQUE INDEX litteam_runs_active ON litteam_runs(user_id)
    WHERE status IN ('queued', 'running');
""")]
ACTIVE = {"queued", "running"}
TERMINAL = {"complete", "no_consensus", "draft"}


class RunNotFound(Exception):
    pass


class StaleRun(Exception):
    """A snapshot from an older worker attempt cannot replace newer evidence."""


def _aad(uid: str, rid: str) -> str:
    return f"litteam:{uid}:{rid}"


def _row(uid: str, rid: str):
    row = db.get_db().execute("SELECT * FROM litteam_runs WHERE id=? AND user_id=?", (rid, uid)).fetchone()
    if row is None:
        raise RunNotFound()
    return row


def get(uid: str, rid: str) -> dict:
    row = _row(uid, rid)  # ownership BEFORE key access, never an admin bypass
    payload = crypto.keyring.for_user(uid).open_json(row["payload_enc"], _aad(uid, rid))
    return {**payload, "id": rid, "status": row["status"], "job_id": row["job_id"],
            "revision": row["revision"], "created": row["created"], "updated": row["updated"]}


def status(uid: str, rid: str) -> str:
    """The run's status as stored now (the worker asks between turns, so a
    review its owner stopped is not carried on)."""
    return _row(uid, rid)["status"]


def recent(uid: str, limit: int = 20, before: str | None = None) -> list[dict]:
    """The owner's newest runs, for the page's list: id, status, when, and
    the question as asked (opened with the owner's key, like get). `before`
    (one of the owner's run ids) gives the runs older than that one: the next
    page of the list. RunNotFound when it is not one of the owner's runs."""
    mark = None
    if before is not None:
        mark = db.get_db().execute("SELECT created, rowid FROM litteam_runs WHERE id=? AND user_id=?",
                                   (before, uid)).fetchone()
        if mark is None:
            raise RunNotFound()
    created, rowid = (mark["created"], mark["rowid"]) if mark else (None, None)
    rows = db.get_db().execute(
        "SELECT * FROM litteam_runs WHERE user_id=?"
        " AND (? IS NULL OR created < ? OR (created = ? AND rowid < ?))"
        " ORDER BY created DESC, rowid DESC LIMIT ?",
        (uid, created, created, created, rowid, max(1, min(int(limit), 50)))).fetchall()
    key = crypto.keyring.for_user(uid)
    out = []
    for row in rows:
        payload = key.open_json(row["payload_enc"], _aad(uid, row["id"]))
        out.append({"id": row["id"], "status": row["status"], "created": row["created"], "updated": row["updated"],
                    "question": str(payload.get("question") or "")[:240],
                    "reason": payload.get("reason") or "none", "consensus": bool(payload.get("consensus"))})
    return out


def active(uid: str) -> str | None:
    row = db.get_db().execute("SELECT id FROM litteam_runs WHERE user_id=? AND status IN ('queued','running')", (uid,)).fetchone()
    return row["id"] if row else None


def create(uid: str, payload: dict, status: str = "queued") -> str:
    rid = "lt_" + secrets.token_hex(12)
    now = db.now_iso()
    blob = crypto.keyring.for_user(uid).seal_json(payload, _aad(uid, rid))
    with db.tx() as con:
        crypto.require_active_user(uid, con)
        con.execute("INSERT INTO litteam_runs(id,user_id,status,payload_enc,created,updated) VALUES(?,?,?,?,?,?)",
                    (rid, uid, status, blob, now, now))
    return rid


def delete(uid: str, rid: str) -> None:
    """Remove one of the owner's runs, whatever its state. The worker of a
    run still waiting or working finds it gone and stops (lit_team.run_job).
    RunNotFound when it is not one of the owner's runs."""
    with db.tx() as con:
        crypto.require_active_user(uid, con)
        if con.execute("DELETE FROM litteam_runs WHERE id=? AND user_id=?", (rid, uid)).rowcount != 1:
            raise RunNotFound()


def attach_job(uid: str, rid: str, jid: str) -> None:
    with db.tx() as con:
        crypto.require_active_user(uid, con)
        _row(uid, rid)
        con.execute("UPDATE litteam_runs SET job_id=? WHERE id=? AND user_id=?", (jid, rid, uid))


def save(uid: str, rid: str, payload: dict, status: str = "running", *, finish: bool = False) -> None:
    if status not in ACTIVE | TERMINAL:
        raise ValueError("invalid_status")
    key = crypto.keyring.for_user(uid)
    # No provider exception text or caller-supplied audit meta can enter this.
    blob = key.seal_json(payload, _aad(uid, rid))
    with db.tx() as con:
        crypto.require_active_user(uid, con)
        row = _row(uid, rid)
        if row["audited"]:
            return  # retry-safe terminal close; never overwrite a finished run
        if payload.get("revision", row["revision"]) != row["revision"]:
            raise StaleRun("run revision changed")
        if finish:
            audit.record(uid, "lit.team_answer", subject_user_id=uid,
                         target_type="litteam", target_id=rid,
                         meta={"status": status, "reason": payload["reason"],
                               "references": len(payload["evidence"]),
                               "messages": len(payload["transcript"]),
                               "dissent": len((payload.get("final") or {}).get("dissent", []))})
        con.execute("UPDATE litteam_runs SET payload_enc=?,status=?,revision=revision+1,audited=?,updated=? WHERE id=? AND user_id=?",
                    (blob, status, int(finish), db.now_iso(), rid, uid))
    payload["revision"] = row["revision"] + 1
