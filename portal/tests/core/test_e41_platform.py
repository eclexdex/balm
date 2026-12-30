"""ERRATA E41 (platform): core fixes from the 2026-11-24 bug hunt. Synthetic data only."""
from __future__ import annotations

import json
import os
import threading
import time

import pytest

from balm.core import db


# ------------------------------------------------ db-conn-leak-per-thread
def _fds() -> int:
    return len(os.listdir("/dev/fd"))


def _settle(pred, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def test_a_thread_connection_is_closed_when_the_thread_ends(core):
    db.get_db()
    conns0, fds0 = len(db._ALL), _fds()

    def work():
        db.get_db().execute("SELECT count(*) FROM users").fetchone()

    for _ in range(30):
        t = threading.Thread(target=work)
        t.start()
        t.join()
    assert _settle(lambda: len(db._ALL) <= conns0), len(db._ALL)
    assert _fds() <= fds0 + 2


def test_a_live_thread_keeps_its_one_connection(core):
    seen, go_on, done = [], threading.Event(), threading.Event()

    def work():
        seen.append(db.get_db())
        go_on.wait(5)
        seen.append(db.get_db())
        seen.append(seen[-1].execute("SELECT 1").fetchone()[0])
        done.set()

    t = threading.Thread(target=work)
    t.start()
    assert _settle(lambda: len(seen) == 1)
    assert db._ALL.get(id(seen[0])) is seen[0]
    go_on.set()
    t.join(5)
    assert done.is_set() and seen[0] is seen[1] and seen[2] == 1


def test_a_thread_ending_inside_a_transaction_does_not_hold_the_write_lock(core):
    def work():
        con = db.get_db()
        con.execute("BEGIN IMMEDIATE")
        con.execute("INSERT INTO app_config(key, value_json) VALUES('e41-left-open', '1')")

    t = threading.Thread(target=work)
    t.start()
    t.join()
    con = db.get_db()
    con.execute("PRAGMA busy_timeout=2000")
    try:
        with db.tx(con):
            con.execute("INSERT INTO app_config(key, value_json) VALUES('e41-after', '1')")
    finally:
        con.execute("PRAGMA busy_timeout=15000")
    assert con.execute("SELECT 1 FROM app_config WHERE key='e41-left-open'").fetchone() is None


def test_close_all_still_closes_every_live_thread_connection(core):
    import sqlite3

    held, stop = [], threading.Event()

    def work():
        held.append(db.get_db())
        stop.wait(5)

    t = threading.Thread(target=work)
    t.start()
    assert _settle(lambda: len(held) == 1)
    db.close_all()
    with pytest.raises(sqlite3.ProgrammingError):
        held[0].execute("SELECT 1")
    stop.set()
    t.join(5)


def test_requests_on_new_worker_threads_do_not_leak_connections():
    import anyio._backends._asyncio as aio

    from balm.testing import make_harness

    h = make_harness(lanes=[])
    old = aio.WorkerThread.MAX_IDLE_TIME
    aio.WorkerThread.MAX_IDLE_TIME = 0.05   # production: 10 s idle, same mechanism
    try:
        ac = h.login("member", email="member1@synthetic.test")
        assert ac.get("/api/auth/session").status_code == 200
        conns0, fds0 = len(db._ALL), _fds()
        for _ in range(12):
            barrier, codes = threading.Barrier(6), []

            def one():
                barrier.wait()
                codes.append(ac.get("/api/account/consents").status_code)

            ts = [threading.Thread(target=one) for _ in range(6)]
            [t.start() for t in ts]
            [t.join() for t in ts]
            assert codes == [200] * 6
            time.sleep(0.15)
        live = sum(1 for t in threading.enumerate() if t.name == "AnyIO worker thread")
        # The workers still alive may keep theirs; the ones that ended closed theirs.
        assert _settle(lambda: len(db._ALL) <= conns0 + live + 1), (conns0, live, len(db._ALL))
        assert _fds() <= fds0 + 2 * (live + 1) + 4
    finally:
        aio.WorkerThread.MAX_IDLE_TIME = old
        h.close()


def test_streamed_helper_turns_do_not_leak_connections():
    from balm import lanes
    from balm.lanes.helper import engine
    from balm.testing import make_harness

    def helper_threads_done():
        return not any(t.name == "balm-helper-turn" and t.is_alive() for t in threading.enumerate())

    h = make_harness(lanes=lanes.load_lanes())
    try:
        ac = h.login("member", email="member1@synthetic.test")

        def turn(i):
            h.fake_ai.add_script(json.dumps({"reply": f"Hello {i}."}), purpose=engine.PURPOSE)
            r = ac.post("/api/helper/chat", json={"messages": [{"role": "user", "content": f"Hi {i}"}]},
                        headers={"Accept": "application/x-ndjson"})
            assert _settle(helper_threads_done)
            assert r.status_code == 200 and '"type": "done"' in r.text, r.text[:200]

        turn(0)
        conns0, fds0 = len(db._ALL), _fds()
        for i in range(1, 21):
            turn(i)
        assert _settle(lambda: len(db._ALL) <= conns0), (conns0, len(db._ALL))
        assert _fds() <= fds0 + 2
    finally:
        h.close()


# ------------------------------------------------ blob-meta-decrypts-whole-file
@pytest.fixture()
def visit_harness():
    from balm.lanes.visit import LANE
    from balm.testing import make_harness

    h = make_harness(lanes=[LANE])
    yield h
    h.close()


def _visit_with_attachment(h, size=3 * 1024 * 1024):
    ac = h.login("member", email="member-blob@synthetic.test")
    v = ac.post("/api/visit/visits", json={"visit_date": "2026-10-01", "reason": "Synthetic check-up"})
    assert v.status_code == 200, v.text
    vid = v.json()["data"]["visit"]["id"]
    up = ac.upload(f"/api/visit/visits/{vid}/attachments",
                   files=[("file", ("scan.pdf", os.urandom(size), "application/pdf"))])
    assert up.status_code == 200, up.text[:200]
    return ac, vid


def test_blob_meta_reads_the_row_not_the_file(visit_harness, monkeypatch):
    from balm.core import blobs as blobs_mod

    h = visit_harness
    ac, vid = _visit_with_attachment(h)
    opened = []
    real = blobs_mod.BlobStore._decrypt
    monkeypatch.setattr(blobs_mod.BlobStore, "_decrypt",
                        lambda self, row: (opened.append(row["id"]), real(self, row))[1])
    r = ac.get(f"/api/visit/visits/{vid}")
    assert r.status_code == 200
    att = r.json()["data"]["attachments"][0]
    assert att["name"] == "scan.pdf" and att["size"] == 3 * 1024 * 1024
    assert opened == [], "showing a file's name opens no stored file"
    d = ac.get(f"/api/visit/visits/{vid}/attachments/{att['id']}/file")
    assert d.status_code == 200 and len(d.content) == 3 * 1024 * 1024
    assert len(opened) == 1, "a download opens the file once"
    ref = h.app.state.blobs.meta(ac.user["id"], att["blob_id"])
    assert (ref.name, ref.kind, ref.size) == ("scan.pdf", "visit", 3 * 1024 * 1024)
    assert len(ref.sha256) == 64


def test_a_damaged_stored_file_does_not_break_its_visit_or_its_delete(visit_harness):
    h = visit_harness
    ac, vid = _visit_with_attachment(h, size=4096)
    att = ac.get(f"/api/visit/visits/{vid}").json()["data"]["attachments"][0]
    path = h.app.state.blobs._path(att["blob_id"])
    raw = bytearray(path.read_bytes())
    raw[100] ^= 0x01            # one changed byte on disk: the file no longer authenticates
    path.write_bytes(bytes(raw))
    r = ac.get(f"/api/visit/visits/{vid}")
    assert r.status_code == 200 and r.json()["data"]["attachments"][0]["name"] == "scan.pdf"
    gone = ac.delete(f"/api/visit/visits/{vid}/attachments/{att['id']}")
    assert gone.status_code == 200, gone.text[:200]
    assert h.app.state.blobs.list(ac.user["id"], "visit") == []
    assert not path.exists()
