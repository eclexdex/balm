"""Jobs: submit/run/get, restart semantics, ownership, encryption (§3)."""
from __future__ import annotations

import time

import pytest

from balm.core import jobs
from core_conftest import mkuser

MARKER = "PAYLOAD-MARKER-77aa-do-not-store-plaintext"


@pytest.fixture()
def run_workers(core):
    jobs.register("t.echo", lambda ctx: {"echo": ctx.payload})
    jobs.register("t.bytes", lambda ctx: b"raw-bytes-result")
    jobs.register("t.progress", _progress_handler)
    jobs.register("t.boom", _boom)
    jobs.start()
    yield
    jobs.stop()


def _progress_handler(ctx):
    ctx.progress(10, "starting")
    ctx.progress(50, "middle")
    return {"done": True}


def _boom(ctx):
    raise ValueError("synthetic job failure")


def _wait_status(job_id, uid, want, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        j = jobs.get(job_id, uid)
        if j.status == want:
            return j
        time.sleep(0.05)
    return jobs.get(job_id, uid)


def test_submit_runs_and_returns_result(run_workers):
    uid = mkuser()
    jid = jobs.submit("t.echo", uid, {"msg": MARKER})
    j = _wait_status(jid, uid, "done")
    assert j.status == "done"
    assert j.result == {"echo": {"msg": MARKER}}


def test_bytes_result_roundtrip(run_workers):
    uid = mkuser()
    jid = jobs.submit("t.bytes", uid, {})
    j = _wait_status(jid, uid, "done")
    assert j.result == b"raw-bytes-result"


def test_progress_updates(run_workers):
    uid = mkuser()
    jid = jobs.submit("t.progress", uid, {})
    j = _wait_status(jid, uid, "done")
    assert j.status == "done" and j.progress == 100


def test_failed_job_records_error(run_workers):
    uid = mkuser()
    jid = jobs.submit("t.boom", uid, {})
    j = _wait_status(jid, uid, "failed")
    assert j.status == "failed"
    assert "synthetic job failure" in (j.error or "")


def test_other_user_gets_not_found(run_workers):
    uid = mkuser("u_jobs_owner")
    other = mkuser("u_jobs_other")
    jid = jobs.submit("t.echo", uid, {})
    _wait_status(jid, uid, "done")
    with pytest.raises(jobs.JobNotFound):
        jobs.get(jid, other)
    with pytest.raises(jobs.JobNotFound):
        jobs.get("j_nope", uid)


def test_unknown_kind_rejected(run_workers):
    uid = mkuser()
    with pytest.raises(KeyError):
        jobs.submit("t.unknown_kind", uid, {})


def test_payload_encrypted_at_rest(run_workers):
    from balm.core import db as db_mod

    uid = mkuser()
    jid = jobs.submit("t.echo", uid, {"msg": MARKER})
    row = db_mod.get_db().execute(
        "SELECT payload_enc FROM jobs WHERE id=?", (jid,)
    ).fetchone()
    assert MARKER.encode() not in bytes(row["payload_enc"])


def test_restart_requeues_interrupted_jobs(core):
    from balm.core import db as db_mod

    jobs.register("t.slow", lambda ctx: {"ok": True})
    uid = mkuser()
    jid = jobs.submit("t.slow", uid, {})  # no workers running yet
    con = db_mod.get_db()
    with db_mod.tx(con):
        con.execute("UPDATE jobs SET status='running' WHERE id=?", (jid,))
    jobs.restart_requeue()  # what app startup does (jobs.bind)
    row = con.execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()
    assert row["status"] == "queued"
