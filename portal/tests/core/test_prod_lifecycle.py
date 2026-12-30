"""Cross-zone deletion and startup safety witnesses (synthetic, in-process)."""
from __future__ import annotations

import threading
import time

import pytest
from starlette.testclient import TestClient

from balm.core import auth, crypto, db, jobs, totp
from balm.core.lanes import Lane
from balm.testing import make_harness


def _delete(user, harness):
    row = auth.user_by_id(user.user["id"])
    code = totp.totp_at(auth.get_totp_secret(row), int(time.time()))
    return user.post("/api/account/delete", json={"password": "correct-horse-battery-9", "code": code})


def test_cleanup_hook_failure_rolls_back_before_shred():
    transactions = []
    def cleanup(uid):
        transactions.append(db.get_db().in_transaction)
        db.get_db().execute("DELETE FROM cleanup_rows WHERE user_id=?", (uid,))
    def broken(uid):
        raise ValueError("synthetic clinical text must not escape")
    h = make_harness(lanes=[Lane(id="cleanup", title="Cleanup", card=None, routes=[], on_user_delete=cleanup),
                            Lane(id="broken", title="Broken", card=None, routes=[], on_user_delete=broken)])
    try:
        user = h.login()
        uid = user.user["id"]
        # Exercise the failing cleanup hook itself, not the separate busy
        # checkpoint guard. A transient worker read can reject deletion at
        # the preflight WAL checkpoint before either hook runs.
        jobs.stop()
        crypto.keyring.for_user(uid)
        con = db.get_db()
        con.execute("CREATE TABLE cleanup_rows (user_id TEXT)")
        con.execute("INSERT INTO cleanup_rows VALUES(?)", (uid,))
        response = _delete(user, h)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "deletion_unavailable"
        assert transactions == [True]
        assert "clinical" not in response.text
        assert crypto.keyring.has_key(uid)
        assert con.execute("SELECT count(*) FROM cleanup_rows WHERE user_id=?", (uid,)).fetchone()[0] == 1
        assert auth.user_by_id(uid)["disabled"] == 0
        assert user.get("/api/auth/session").status_code == 200
    finally:
        h.close()


def test_running_job_blocks_delete_until_worker_releases_cached_key(harness):
    user = harness.login()
    uid = user.user["id"]
    started, release = threading.Event(), threading.Event()
    def waiting(ctx):
        started.set()
        assert release.wait(10)
        return {"synthetic": True}
    jobs.register("probe.wait", waiting)
    job_id = jobs.submit("probe.wait", uid, {})
    assert started.wait(5)
    try:
        response = _delete(user, harness)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "deletion_busy"
        assert crypto.keyring.has_key(uid)
        assert user.get("/api/auth/session").status_code == 200
    finally:
        release.set()
    deadline = time.monotonic() + 5
    while jobs.get(job_id, uid).status == "running" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert jobs.get(job_id, uid).status == "done"
    response = _delete(user, harness)  # rejected attempt did not consume TOTP
    assert response.status_code == 200
    assert not crypto.keyring.has_key(uid)
    assert db.get_db().execute("SELECT 1 FROM jobs WHERE user_id=?", (uid,)).fetchone() is None


@pytest.mark.parametrize("state", ["disabled", "shredded"])
def test_dead_user_cannot_submit_or_claim_queued_job(harness, state):
    user = harness.login()
    uid = user.user["id"]
    jobs.stop()
    jobs.register("probe.noop", lambda ctx: {})
    con = db.get_db()
    if state == "disabled":
        con.execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
    else:
        crypto.keyring.shred(uid)
    with pytest.raises(crypto.KeyShredded):
        jobs.submit("probe.noop", uid, {})
    # Existing queued legacy rows cannot be claimed after disable/delete.
    now = db.now_iso()
    con.execute("INSERT INTO jobs(id,kind,user_id,status,payload_enc,created,updated) VALUES('j_dead','probe.noop',?,'queued',?,?,?)",
                (uid, b"synthetic", now, now))
    assert jobs._claim() is None


def test_startup_backfill_precedes_worker_start(harness, monkeypatch):
    calls = []
    def backfill():
        calls.append("backfill")
    monkeypatch.setattr(jobs, "start", lambda app: calls.append("workers"))
    monkeypatch.setattr(jobs, "stop", lambda: None)
    from balm.core.web import create_app
    app = create_app(harness.settings, lanes=[Lane(id="backfill", title="Backfill", card=None, routes=[], on_startup=backfill)])
    with TestClient(app):
        assert calls == ["backfill", "workers"]


def test_failed_backfill_never_starts_workers(harness, monkeypatch):
    calls = []
    def broken():
        raise RuntimeError("synthetic backfill failure")
    monkeypatch.setattr(jobs, "start", lambda app: calls.append("workers"))
    from balm.core.web import create_app
    app = create_app(harness.settings, lanes=[Lane(id="backfill", title="Backfill", card=None, routes=[], on_startup=broken)])
    with pytest.raises(RuntimeError, match="synthetic backfill failure"):
        with TestClient(app):
            pass
    assert calls == []
