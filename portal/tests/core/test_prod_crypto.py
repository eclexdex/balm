"""Synthetic crypto-shred races and post-delete writer guards."""
from __future__ import annotations

import threading
import time

import pytest

from balm.core import blobs, crypto, db, jobs, timeline
from core_conftest import mkuser


def test_shred_cannot_race_first_key_creation(core, monkeypatch):
    uid = mkuser()
    ready, release = threading.Event(), threading.Event()
    real_get_db = db.get_db
    results = []
    class Cursor:
        def __init__(self, cursor, connection, sql):
            self.cursor, self.connection, self.sql = cursor, connection, sql
        def fetchone(self):
            row = self.cursor.fetchone()
            if "SELECT wrapped FROM user_keys" in self.sql and not self.connection.in_transaction:
                ready.set()
                assert release.wait(5)
            return row
        def __getattr__(self, name):
            return getattr(self.cursor, name)
    class Connection:
        def __init__(self, connection):
            self.connection = connection
        def execute(self, sql, *args):
            return Cursor(self.connection.execute(sql, *args), self.connection, sql)
        def __getattr__(self, name):
            return getattr(self.connection, name)
    def get_db():
        con = real_get_db()
        return Connection(con) if threading.current_thread().name == "synthetic-key-race" else con
    monkeypatch.setattr(db, "get_db", get_db)
    def worker():
        try:
            crypto.keyring.for_user(uid)
            results.append("created")
        except crypto.KeyShredded:
            results.append("refused")
    thread = threading.Thread(target=worker, name="synthetic-key-race")
    thread.start()
    deadline = time.monotonic() + 5
    while not ready.is_set() and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.001)
    try:
        crypto.keyring.shred(uid)
    finally:
        release.set()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert results
    assert not crypto.keyring.has_key(uid)
    with pytest.raises(crypto.KeyShredded):
        crypto.keyring.for_user(uid)


@pytest.mark.parametrize("writer", ["blob", "timeline", "job"])
def test_stale_request_key_cannot_repopulate_after_shred(core, monkeypatch, writer):
    uid = mkuser()
    stale_key = crypto.keyring.for_user(uid)
    crypto.keyring.shred(uid)
    # An in-flight request already possesses a UDK. Its write transaction
    # still has to check the tombstone, not trust the earlier key lookup.
    monkeypatch.setattr(crypto.keyring, "for_user", lambda user_id: stale_key)
    with pytest.raises(crypto.KeyShredded):
        if writer == "blob":
            blobs.BlobStore(str(core["data"])).put(uid, "synthetic", b"synthetic", mime="text/plain")
        elif writer == "timeline":
            timeline.emit(uid, card="synthetic", kind="synthetic.created", occurred_at="2026-01-01", title="synthetic", ref_type="synthetic", ref_id="x")
        else:
            jobs.register("synthetic.noop", lambda ctx: {})
            jobs.submit("synthetic.noop", uid, {})
    table = {"blob": "blobs", "timeline": "timeline_events", "job": "jobs"}[writer]
    assert db.get_db().execute(f"SELECT count(*) FROM {table} WHERE user_id=?", (uid,)).fetchone()[0] == 0
