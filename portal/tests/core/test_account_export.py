"""The account export after the bug scan of 2026-11-22 (S5).

What was wrong: the archive was built whole in memory, base64'd into one
database value and loaded whole again to be served (400 MB of stored files:
2.7 GB to build, 3.3 GB to download; over about 750 MB it could never
succeed); a killed export was queued again at every start; only the newest
1,000 access-history rows and timeline entries were exported, and Literature
team reviews, onboarding answers and unreleased Swarm reviews were in no
file; one stored file missing on disk failed the whole export.

These tests hold the new behaviour: one sealed file on disk written and
served in pieces, memory bounded by one stored file, nothing cut, nothing
failed by one bad item, never run again by itself. Synthetic data only.
"""
from __future__ import annotations

import asyncio
import gc
import hashlib
import inspect
import io
import json
import os
import stat
import time
import weakref
import zipfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from starlette.requests import Request

from balm import lanes as lanes_pkg
from balm.core import account_export, audit, auth, crypto, db, jobs, onboard_flow, sealed_stream, timeline, totp
from balm.core.lanes import Lane
from balm.core.web import RequestContext, User
from balm.testing import make_harness

MB = 1024 * 1024


@contextmanager
def harness_with(lanes):
    """A harness, and afterwards the migration registry as it was: the real
    cards register their tables for the whole process, and later tests in
    this folder register made-up tables under the same card names."""
    saved = {prefix: list(steps) for prefix, steps in db._REGISTRY.items()}
    h = make_harness(lanes=lanes)
    try:
        yield h
    finally:
        h.close()
        db._REGISTRY.clear()
        db._REGISTRY.update(saved)


@pytest.fixture()
def plain():
    """The core alone: no card installed."""
    with harness_with([]) as h:
        yield h


@pytest.fixture()
def full():
    """Every card of the release."""
    with harness_with(lanes_pkg.load_lanes()) as h:
        yield h


def run_export(u, wait_s: float = 60.0):
    r = u.post("/api/account/export", json={})
    assert r.status_code == 202, r.text
    job_id = r.json()["data"]["job_id"]
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        job = jobs.get(job_id, u.user["id"])
        if job.status in ("done", "failed"):
            return job
        time.sleep(0.02)
    raise AssertionError("export job did not finish")


def fetch(u, job_id):
    r = u.get(f"/api/account/export/{job_id}")
    assert r.status_code == 200, r.text
    return r, zipfile.ZipFile(io.BytesIO(r.content))


def sealed_file(h, uid, job_id):
    return account_export.archive_path(h.settings.data_dir, uid, job_id)


def job_row(job_id):
    return db.get_db().execute(
        "SELECT status, error, error_enc, length(result_enc) AS n, result_enc FROM jobs WHERE id=?", (job_id,)).fetchone()


def make_old(job_id, seconds):
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE jobs SET updated=? WHERE id=?",
                    ((datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat(timespec="seconds"), job_id))


def rc_for(h, u, job_id=None):
    request = Request({"type": "http", "method": "GET", "path": "/synthetic", "headers": [], "query_string": b"",
                       "path_params": {"job_id": job_id} if job_id else {}, "balm": {"client_ip": ""}})
    user = u.user
    return RequestContext(request, settings=h.settings, app=h.app,
                          user=User(user["id"], user["email"], user["display_name"], user["role"]))


# ============================================================ where it lives
def test_the_archive_is_one_sealed_file_and_the_database_holds_only_counts(plain):
    u, other = plain.login("member", email="member1@synthetic.test"), plain.login("member")
    uid = u.user["id"]
    store = plain.app.state.blobs
    store.put(uid, "records_doc", os.urandom(2 * MB), mime="application/pdf", name_hint="SYNTHETIC-NAME-MARKER.pdf")
    store.put(uid, "records_doc", b"Synthetic document two", mime="text/plain", name_hint="two.txt")
    blobs_before = db.get_db().execute("SELECT COUNT(*) FROM blobs").fetchone()[0]

    job = run_export(u)
    assert job.status == "done", job.error
    # the job keeps a few numbers; the archive is not in the database
    row = job_row(job.id)
    assert row["n"] < 1024, "jobs.result_enc used to hold the whole archive"
    assert set(job.result) == {"archive"}
    assert job.result["archive"]["v"] == 1 and job.result["archive"]["not_included"] == 0
    # it is not a stored file either: no card lists it, no later export or pack picks it up
    assert db.get_db().execute("SELECT COUNT(*) FROM blobs").fetchone()[0] == blobs_before
    # one file, the owner's alone, sealed
    path = sealed_file(plain, uid, job.id)
    assert path.is_file() and path.parent.name == uid and path.parent.parent.name == account_export.EXPORT_DIR
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert [p.name for p in path.parent.iterdir()] == [path.name], "no part file is left beside it"
    on_disk = path.read_bytes()
    assert on_disk.startswith(sealed_stream.MAGIC)
    assert b"SYNTHETIC-NAME-MARKER" not in on_disk, "a zip names its files in the clear; the sealed file must not"
    label = account_export._label(uid, job.id)
    with pytest.raises(crypto.CryptoError):        # not with another person's key
        list(sealed_stream.read_pieces(io.BytesIO(on_disk), crypto.keyring.for_user(other.user["id"]), label))
    with pytest.raises(crypto.CryptoError):        # and not as another job's archive
        list(sealed_stream.read_pieces(io.BytesIO(on_disk), crypto.keyring.for_user(uid),
                                       account_export._label(uid, "j_another")))
    # only its owner reaches it
    assert other.get(f"/api/account/export/{job.id}").status_code == 404
    assert path.is_file()

    r, zf = fetch(u, job.id)
    assert int(r.headers["content-length"]) == len(r.content) == job.result["archive"]["bytes"]
    assert r.headers["content-type"] == "application/zip"
    assert r.headers["content-disposition"] == f'attachment; filename="balm-export-{uid}.zip"'
    assert zf.testzip() is None
    names = zf.namelist()
    manifest = json.loads(zf.read("manifest.json"))
    assert set(manifest) == {"generated", "user_id", "files", "not_included"} and manifest["not_included"] == []
    assert set(manifest["files"]) == set(names) - {"manifest.json"}
    for name, digest in manifest["files"].items():
        assert hashlib.sha256(zf.read(name)).hexdigest() == digest
    assert len(names) == job.result["archive"]["files"]
    assert {"timeline.json", "consents.json", "audit.json", "litteam/reviews.json", "onboarding/setup.json"} <= set(names)
    assert account_export.NOTE_NAME not in names
    assert sum(1 for n in names if n.startswith("blobs/records_doc/")) == 2
    assert any(n.endswith("_SYNTHETIC-NAME-MARKER.pdf") for n in names)
    # gone from the disk with its one download, and from the job
    assert not path.exists()
    assert job_row(job.id)["result_enc"] is None
    assert u.get(f"/api/account/export/{job.id}").status_code == 404


# ====================================================== the memory it needs
class Tracked(bytearray):
    """Bytes that can be watched: a test can ask whether they are still held."""

    __hash__ = object.__hash__          # a bytearray is unhashable; a WeakSet needs identity

    def __eq__(self, other):
        return self is other


def test_building_holds_one_stored_file_at_a_time_and_never_the_archive(plain, monkeypatch):
    """The bound, structurally: when the bytes of a stored file are asked for,
    no earlier file's bytes are still held; a lane's files are let go one by
    one as well; and what reaches the archive file arrives in pieces of about
    a megabyte, never as the whole archive."""
    u = plain.login("member", email="member1@synthetic.test")
    uid = u.user["id"]
    store = plain.app.state.blobs
    for i in range(4):
        store.put(uid, "records_doc", os.urandom(2 * MB + i), mime="application/pdf", name_hint=f"synthetic-{i}.pdf")
    held = weakref.WeakSet()
    held_when_asked = []
    real_get = store.get

    def watched_get(user_id, blob_id):
        gc.collect()
        held_when_asked.append(len(held))
        data = Tracked(real_get(user_id, blob_id))
        held.add(data)
        return data

    monkeypatch.setattr(store, "get", watched_get)

    lane_held = weakref.WeakSet()
    lane_held_when_asked = []

    def lazy(n):
        def make():
            gc.collect()
            lane_held_when_asked.append(len(lane_held))
            data = Tracked(os.urandom(MB + n))
            lane_held.add(data)
            return data
        return make

    def export(rc):
        files = {"plain.json": b'{"plain": "bytes still work"}'}
        files.update({f"lazy-{n}.bin": lazy(n) for n in range(3)})
        return files

    plain.app.state.lanes.append(Lane(id="lazylane", title="Lazy card", card=None, routes=[], export=export))

    writes = []

    class Sink:
        def write(self, data):
            writes.append(len(data))

    summary = account_export.write_archive(plain.app, auth.user_by_id(uid), Sink())
    assert summary["not_included"] == 0
    assert held_when_asked == [0, 0, 0, 0], "a stored file's bytes were still held when the next was read"
    assert lane_held_when_asked == [0, 0, 0], "a lane's file was still held when the next was asked for"
    gc.collect()
    assert len(held) == 0 and len(lane_held) == 0, "nothing of the account is held once the archive is written"
    total = sum(writes)
    assert total > 11 * MB
    assert max(writes) <= 2 * account_export.SLICE, "the archive must reach its file in pieces"
    assert len(writes) >= total // account_export.SLICE

    # the job and the download use exactly this path: no whole archive in either
    job_src = inspect.getsource(auth.export_job_handler)
    assert "account_export.build_file" in job_src and "build_export_zip" not in job_src and "BytesIO" not in job_src
    serve_src = inspect.getsource(auth.h_account_export_download)
    assert "StreamingResponse" in serve_src and "account_export.read_file" in serve_src
    assert "raw(" not in serve_src and "b64" not in serve_src and ".read()" not in serve_src
    build_src = inspect.getsource(account_export.build_file) + inspect.getsource(account_export.write_archive)
    assert "BytesIO" not in build_src and "getvalue" not in build_src


def test_the_download_is_sent_in_pieces_each_no_larger_than_one_sealed_piece(plain):
    u = plain.login("member", email="member1@synthetic.test")
    uid = u.user["id"]
    for i in range(3):
        plain.app.state.blobs.put(uid, "records_doc", os.urandom(2 * MB), mime="application/pdf",
                                  name_hint=f"synthetic-{i}.pdf")
    job = run_export(u)
    path = sealed_file(plain, uid, job.id)
    response = auth.h_account_export_download(rc_for(plain, u, job.id))
    assert response.status_code == 200
    assert not path.exists(), "off the disk before the first byte is sent"

    async def pieces():
        return [piece async for piece in response.body_iterator]

    sent = asyncio.run(pieces())
    assert len(sent) >= 6 and max(len(p) for p in sent) <= sealed_stream.PIECE
    whole = b"".join(sent)
    assert len(whole) == int(response.headers["content-length"])
    assert zipfile.ZipFile(io.BytesIO(whole)).testzip() is None


def test_a_changed_archive_file_is_never_served_as_if_whole(plain):
    u = plain.login("member", email="member1@synthetic.test")
    uid = u.user["id"]
    plain.app.state.blobs.put(uid, "records_doc", os.urandom(3 * MB), mime="application/pdf", name_hint="synthetic.pdf")
    job = run_export(u)
    path = sealed_file(plain, uid, job.id)
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 0x01
    path.write_bytes(bytes(data))
    response = auth.h_account_export_download(rc_for(plain, u, job.id))

    async def pieces():
        return [piece async for piece in response.body_iterator]

    with pytest.raises(crypto.CryptoError):
        asyncio.run(pieces())


# ============================================================== its lifetime
def test_an_archive_nobody_fetches_leaves_the_disk_after_an_hour(plain):
    u, other = plain.login("member"), plain.login("member")
    old, young, foreign = run_export(u), run_export(u), run_export(other)
    paths = {j.id: sealed_file(plain, who.user["id"], j.id) for j, who in ((old, u), (young, u), (foreign, other))}
    assert all(p.is_file() for p in paths.values())
    make_old(old.id, auth.EXPORT_KEEP_S + 5)
    make_old(foreign.id, auth.EXPORT_KEEP_S + 5)
    make_old(young.id, auth.EXPORT_KEEP_S - 60)
    assert auth.housekeep() == {"exports_cleared": 2}
    assert not paths[old.id].exists() and not paths[foreign.id].exists()
    assert paths[young.id].is_file()
    r = u.get(f"/api/account/export/{old.id}")
    assert r.status_code == 404 and "no longer kept" in r.json()["error"]["message"]
    assert db.get_db().execute("SELECT COUNT(*) FROM export_downloads").fetchone()[0] == 0, "nothing was used up"
    assert u.get(f"/api/account/export/{young.id}").status_code == 200


def test_the_sweep_removes_every_file_no_finished_job_stands_behind(plain):
    u, other = plain.login("member"), plain.login("member")
    uid = u.user["id"]
    kept = run_export(u)
    jobs.stop()  # from here on nothing is run: the rows below are set by hand
    con = db.get_db()
    running, failed, queued = (jobs.submit("account.export", uid, {}) for _ in range(3))
    with db.tx(con):
        con.execute("UPDATE jobs SET status='running' WHERE id=?", (running,))
        con.execute("UPDATE jobs SET status='failed', error='interrupted' WHERE id=?", (failed,))
    folder = sealed_file(plain, uid, kept.id).parent
    wrong_folder = folder.parent / other.user["id"]
    wrong_folder.mkdir()
    stays = [folder / f"{kept.id}.bin", folder / f"{running}.bin.part", folder / f"{running}.bin"]
    goes = [folder / f"{failed}.bin.part", folder / f"{failed}.bin", folder / f"{queued}.bin",
            folder / f"{kept.id}.bin.part", folder / "j_unknownjob.bin", folder / "stray.txt",
            wrong_folder / f"{kept.id}.bin"]          # a finished job's name in another person's folder
    for p in stays[1:] + goes:
        p.write_bytes(b"synthetic leftover")
    assert account_export.sweep(plain.settings.data_dir) == len(goes)
    assert all(p.exists() for p in stays) and not any(p.exists() for p in goes)
    assert account_export.sweep(plain.settings.data_dir) == 0
    # a download ends the last one too
    with db.tx(con):
        con.execute("UPDATE jobs SET result_enc=NULL WHERE id=?", (kept.id,))
    assert account_export.sweep(plain.settings.data_dir) == 1 and not stays[0].exists()


def test_deleting_the_account_removes_its_archive(plain):
    u, other = plain.login("member"), plain.login("member")
    uid = u.user["id"]
    mine, theirs = run_export(u), run_export(other)
    folder = sealed_file(plain, uid, mine.id).parent
    assert folder.is_dir()
    factor = totp.generate_secret()  # a throwaway synthetic factor
    auth.set_totp_secret(uid, factor)
    r = u.post("/api/account/delete", json={"password": "correct-horse-battery-9",
                                             "code": totp.totp_at(factor, int(time.time()))})
    assert r.status_code == 200, r.text
    assert not folder.exists(), "an archive waiting for its download goes with the account"
    assert sealed_file(plain, other.user["id"], theirs.id).is_file()


def test_a_restore_that_deletes_an_account_again_removes_its_archive_too(plain):
    u = plain.login("member")
    uid = u.user["id"]
    job = run_export(u)
    folder = sealed_file(plain, uid, job.id).parent
    assert auth.reapply_deletion(plain.app, uid) is True
    assert not folder.exists()


def test_no_id_can_name_a_path_outside_the_archive_folder_and_removal_never_fails(plain):
    data_dir = plain.settings.data_dir
    for bad in ("", "..", "../x", "a/b", "u.1", "u:1", "x" * 65, None, 7):
        with pytest.raises(ValueError):
            account_export.archive_path(data_dir, bad, "j_1")
        with pytest.raises(ValueError):
            account_export.archive_path(data_dir, "u_1", bad)
        account_export.remove_for_user(data_dir, bad)      # deleting an account never depends on this
    keep = plain.tmpdir / "data" / "balm.db"
    assert keep.exists()
    # the ids of the deletion ledger (deploy/ops.py) that are plain names are fine
    assert account_export.archive_path(data_dir, "u-synthetic-001", "j_1").parent.name == "u-synthetic-001"
    account_export.remove_for_user(data_dir, "u-synthetic-001")


# ============================================== killed, stopped, interrupted
def test_an_export_that_was_running_at_a_restart_fails_once_and_is_never_run_again(full):
    """The proof exp_export_restart.py: the process died while the export was
    being built, and the next start ran the same job again, every time."""
    assert auth.export_job_handler.rerun_after_restart is False
    u = full.login("member", email="member1@synthetic.test")
    uid = u.user["id"]
    jobs.stop()                                            # the process "dies" here
    con = db.get_db()
    job_id = jobs.submit("account.export", uid, {})
    waiting = jobs.submit("account.export", uid, {})      # asked for, not started yet
    with db.tx(con):
        con.execute("UPDATE jobs SET status='running', progress_pct=40 WHERE id=?", (job_id,))
    part = sealed_file(full, uid, job_id).parent / f"{job_id}.bin.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(b"half an archive")

    jobs.start(full.app)                                   # the next start
    deadline = time.monotonic() + 30
    while jobs.get(waiting, uid).status != "done" and time.monotonic() < deadline:
        time.sleep(0.02)
    job = jobs.get(job_id, uid)
    assert (job.status, job.error) == ("failed", "interrupted")
    row = job_row(job_id)
    assert row["error"] == jobs.INTERRUPTED and row["error_enc"] is None and row["result_enc"] is None
    assert jobs.get(waiting, uid).status == "done", "one that had not been started yet is still built"
    # what the page is told, and that it cannot be downloaded
    st = u.get(f"/api/account/export/status/{job_id}").json()["data"]
    assert (st["state"], st["error"]) == ("failed", "interrupted") and st["download_href"] is None
    assert u.get(f"/api/account/export/{job_id}").status_code == 404
    # the half-built file goes with the next housekeeping; the finished one stays
    auth.housekeep()
    assert not part.exists() and sealed_file(full, uid, waiting).is_file()
    # asking again works
    assert run_export(u).status == "done"


def test_only_a_handler_that_says_so_is_kept_from_running_again(plain):
    jobs.stop()
    once = lambda ctx: {"ok": True}          # noqa: E731
    once.rerun_after_restart = False
    jobs.register("t.once", once)
    jobs.register("t.again", lambda ctx: {"ok": True})
    uid = plain.login("member").user["id"]
    con = db.get_db()
    ids = {name: jobs.submit(kind, uid, {}) for name, kind in
           (("once_running", "t.once"), ("once_queued", "t.once"), ("again_running", "t.again"))}
    with db.tx(con):
        con.execute("UPDATE jobs SET status='running' WHERE id IN (?,?)", (ids["once_running"], ids["again_running"]))
    try:
        jobs.restart_requeue()
        status = {name: con.execute("SELECT status, error FROM jobs WHERE id=?", (jid,)).fetchone() for name, jid in ids.items()}
        assert tuple(status["once_running"]) == ("failed", "interrupted")
        assert tuple(status["once_queued"]) == ("queued", None)
        assert tuple(status["again_running"]) == ("queued", None)
        # in the release exactly one kind opts out; every other kind is started again as before
        opted_out = sorted(k for k, h in jobs.handlers().items() if getattr(h, "rerun_after_restart", True) is False)
        assert opted_out == ["account.export", "t.once"]
    finally:
        jobs._HANDLERS.pop("t.once", None)
        jobs._HANDLERS.pop("t.again", None)
        with db.tx(con):
            con.execute("UPDATE jobs SET status='failed' WHERE id IN (?,?,?)", tuple(ids.values()))


def test_a_build_that_is_told_to_stop_leaves_nothing_behind_and_ends_as_interrupted(plain):
    u = plain.login("member", email="member1@synthetic.test")
    uid = u.user["id"]
    for i in range(3):
        plain.app.state.blobs.put(uid, "records_doc", os.urandom(MB), mime="application/pdf", name_hint=f"s-{i}.pdf")
    calls = []

    def checkpoint():
        calls.append(1)
        if len(calls) > 3:
            raise jobs.Interrupted()

    with pytest.raises(jobs.Interrupted):
        account_export.build_file(plain.app, auth.user_by_id(uid), "j_stopped", checkpoint=checkpoint)
    folder = sealed_file(plain, uid, "j_stopped").parent
    assert list(folder.iterdir()) == [], "no half-built archive is left on disk"
    # the lock that keeps builds one at a time was given back
    assert account_export.build_file(plain.app, auth.user_by_id(uid), "j_after")["not_included"] == 0

    # a handler that gives up at a checkpoint ends as failed with the fixed code, not a class name
    def gives_up(ctx):
        raise jobs.Interrupted()

    jobs.register("t.gives_up", gives_up)
    try:
        jid = jobs.submit("t.gives_up", uid, {})
        deadline = time.monotonic() + 10
        while jobs.get(jid, uid).status not in ("done", "failed") and time.monotonic() < deadline:
            time.sleep(0.02)
        assert (jobs.get(jid, uid).status, jobs.get(jid, uid).error) == ("failed", "interrupted")
        assert job_row(jid)["error_enc"] is None
    finally:
        jobs._HANDLERS.pop("t.gives_up", None)
    # JobContext.checkpoint is quiet while the server runs and raises once it is stopping
    ctx = jobs.JobContext(uid, {}, None, None, None, None, "j_ctx")
    ctx.checkpoint()
    jobs.stop()
    with pytest.raises(jobs.Interrupted):
        ctx.checkpoint()


# ======================================================= nothing cut silently
def test_every_access_history_row_and_every_timeline_entry_is_exported():
    """The proof test_export_caps.py: 1,200 rows of each were stored and 1,000
    exported, with nothing in the archive saying so."""
    from balm.lanes.account import LANE as ACCOUNT
    from balm.lanes.timeline import LANE as TIMELINE

    with harness_with([ACCOUNT, TIMELINE]) as h:
        u = h.login("member", email="member1@synthetic.test")
        uid = u.user["id"]
        for _ in range(1200):
            audit.record(uid, "home.layout_set", subject_user_id=uid, meta={"count": 1})
        timeline.emit(uid, card="visit", kind="visit", occurred_at="2019-05-01", title="Synthetic oldest visit",
                      ref_type="visit", ref_id="v1")
        for i in range(1100):
            timeline.emit(uid, card="labs", kind="panel", occurred_at=f"2026-{1 + i % 9:02d}-{1 + i % 27:02d}",
                          title=f"Synthetic panel {i}", ref_type="study", ref_id=f"s{i}")
        con = db.get_db()
        stored_audit = con.execute("SELECT COUNT(*) FROM audit_log WHERE subject_user_id=?", (uid,)).fetchone()[0]
        stored_consent = con.execute("SELECT COUNT(*) FROM consent_events WHERE user_id=?", (uid,)).fetchone()[0]
        assert stored_audit > 1200
        zf = zipfile.ZipFile(io.BytesIO(auth.build_export_zip(h.app, uid)))
        history = json.loads(zf.read("audit.json"))
        assert len(history) == stored_audit
        seqs = [row["seq"] for row in history]
        assert seqs == sorted(seqs, reverse=True) and len(set(seqs)) == len(seqs), "newest first, each row once"
        entries = json.loads(zf.read("timeline.json"))
        assert len(entries) == 1101 and any(e["title"] == "Synthetic oldest visit" for e in entries)
        lane = json.loads(zf.read("timeline/events.json"))
        assert lane["count"] == 1101 and len(lane["events"]) == 1101
        assert zf.read("timeline/events.csv").count(b"Synthetic panel") == 1100
        assert len(json.loads(zf.read("account/consent_history.json"))) == stored_consent


def test_consent_history_is_not_cut_at_a_thousand(plain):
    from balm.lanes.account.routes import lane_export

    u = plain.login("member")
    uid = u.user["id"]
    con = db.get_db()
    with db.tx(con):
        con.executemany("INSERT INTO consent_events(user_id, scope, allowed, actor_id, ts) VALUES(?,?,?,?,?)",
                        [(uid, "store", i % 2, uid, db.now_iso()) for i in range(1050)])
    stored = con.execute("SELECT COUNT(*) FROM consent_events WHERE user_id=?", (uid,)).fetchone()[0]
    assert stored > 1050
    assert len(json.loads(lane_export(rc_for(plain, u))["consent_history.json"])) == stored


def test_what_was_in_no_file_before_is_exported_now(full):
    """The proof test_bsA_export.py: Literature team reviews and onboarding
    answers were in no file; nor was a Swarm review that was discarded."""
    from balm.lanes.litteam import store as litteam
    from balm.lanes.swarm.engine import store as swarm

    u = full.login("member", email="member5@synthetic.test")
    uid = u.user["id"]
    ukey = crypto.keyring.for_user(uid)
    litteam.create(uid, {"question": "SYNTHETIC-LIT-QUESTION about a made-up topic", "answer": "SYNTHETIC-LIT-ANSWER",
                         "reason": "none", "consensus": True}, status="complete")
    onboard_flow.save_data(uid, ukey, {"v": 1, "consult": {"raw": {"worries": "SYNTHETIC-ONBOARD-WORRY"}}})
    con = db.get_db()
    with db.tx(con):
        con.execute("INSERT INTO home_layout(user_id, kinds_json) VALUES(?,?)"
                    " ON CONFLICT(user_id) DO UPDATE SET kinds_json=excluded.kinds_json",
                    (uid, json.dumps(["labs", "imaging"])))
    discarded = swarm.new_run(uid, question="SYNTHETIC-SWARM-QUESTION that was discarded?", records=[], job_id=None)
    swarm.set_status(uid, discarded, "held")
    swarm.set_status(uid, discarded, "discarded")
    failed = swarm.new_run(uid, question="SYNTHETIC-SWARM-QUESTION that failed?", records=[], job_id=None)
    swarm.set_status(uid, failed, "failed", error="synthetic")
    assert u.put("/api/labs/prefs", json={"sex": "F", "birth_year": 1980}).status_code == 200

    job = run_export(u)
    assert job.status == "done", job.error
    _r, zf = fetch(u, job.id)
    names = set(zf.namelist())
    assert account_export.NOTE_NAME not in names and not [n for n in names if n.endswith("ERROR.txt")], names

    reviews = json.loads(zf.read("litteam/reviews.json"))
    assert reviews["count"] == 1 and reviews["reviews"][0]["status"] == "complete"
    assert reviews["reviews"][0]["question"].startswith("SYNTHETIC-LIT-QUESTION")
    assert reviews["reviews"][0]["answer"] == "SYNTHETIC-LIT-ANSWER"

    answers = json.loads(zf.read("onboarding/answers.json"))
    assert answers["saved"]["consult"]["raw"]["worries"] == "SYNTHETIC-ONBOARD-WORRY"
    setup = json.loads(zf.read("onboarding/setup.json"))
    assert setup["home_cards"] == ["labs", "imaging"]
    assert {"comfort", "focus_cards", "reminders", "undo_steps"} <= set(setup)

    assert json.loads(zf.read("swarm/swarm.json"))["count"] == 0, "swarm.json stays the released reviews"
    rest = zf.read("swarm/reviews-not-released.txt").decode("utf-8")
    assert f"Review {discarded}: DISCARDED" in rest and "SYNTHETIC-SWARM-QUESTION that was discarded?" in rest
    assert f"Review {failed}: FAILED" in rest and "SYNTHETIC-SWARM-QUESTION that failed?" in rest

    assert json.loads(zf.read("labs/labs.json"))["prefs"] == {"sex": "F", "birth_year": 1980}


def test_an_account_with_nothing_of_the_new_kinds_still_exports_cleanly(full):
    u = full.login("member")
    job = run_export(u)
    assert job.status == "done", job.error
    _r, zf = fetch(u, job.id)
    names = set(zf.namelist())
    assert json.loads(zf.read("litteam/reviews.json")) == {"kind": "literature team reviews", "count": 0, "reviews": []}
    assert "onboarding/answers.json" not in names, "written only while BALM still holds what was typed"
    assert json.loads(zf.read("onboarding/setup.json"))["home_cards"] is None
    assert "swarm/reviews-not-released.txt" not in names and "swarm/swarm.json" in names
    assert json.loads(zf.read("labs/labs.json"))["prefs"] == {}
    assert account_export.NOTE_NAME not in names and not [n for n in names if n.endswith("ERROR.txt")], names


# ===================================== one bad item never fails the export
def test_a_stored_file_that_cannot_be_read_is_named_in_a_note_and_the_rest_is_exported(plain):
    """The proof test_export_missing_file.py: one file missing on disk and
    the job failed with BlobNotFound; nothing was exported at all."""
    u = plain.login("member", email="member1@synthetic.test")
    uid = u.user["id"]
    store = plain.app.state.blobs
    good = store.put(uid, "records_doc", b"Synthetic document one", mime="text/plain", name_hint="one.txt")
    lost = store.put(uid, "records_doc", b"SYNTHETIC-LOST-CONTENT two", mime="text/plain", name_hint="two.txt")
    damaged = store.put(uid, "dicom", b"SYNTHETIC-DAMAGED-CONTENT three" * 50, mime="application/dicom",
                        name_hint="three.dcm")
    nameless = store.put(uid, "proof_pack", b"SYNTHETIC-NAMELESS four", mime="application/zip")
    store._path(lost.id).unlink()                       # the row stays, the file is gone
    data = bytearray(store._path(damaged.id).read_bytes())
    data[40] ^= 0x01                                    # one changed byte on disk
    store._path(damaged.id).write_bytes(bytes(data))
    store._path(nameless.id).write_bytes(b"")           # an empty file

    job = run_export(u)
    assert job.status == "done", job.error
    assert job.result["archive"]["not_included"] == 3
    _r, zf = fetch(u, job.id)
    names = zf.namelist()
    assert [n for n in names if n.startswith("blobs/")] == [f"blobs/records_doc/{good.id}_one.txt"]
    assert zf.read(f"blobs/records_doc/{good.id}_one.txt") == b"Synthetic document one"
    note = zf.read(account_export.NOTE_NAME).decode("utf-8")
    assert "- Stored files: document “two.txt”" in note
    assert "- Stored files: scan file “three.dcm”" in note
    assert "- Stored files: one evidence pack" in note
    assert "Nothing was changed or deleted." in note
    whole = b"".join(zf.read(n) for n in names)
    assert b"SYNTHETIC-LOST-CONTENT" not in whole and b"SYNTHETIC-DAMAGED-CONTENT" not in whole
    manifest = json.loads(zf.read("manifest.json"))
    assert sorted(manifest["not_included"], key=lambda e: e["item"]) == [
        {"card": "Stored files", "item": "document “two.txt”"},
        {"card": "Stored files", "item": "one evidence pack"},
        {"card": "Stored files", "item": "scan file “three.dcm”"}]
    assert account_export.NOTE_NAME in manifest["files"]
    # nothing was repaired, hidden or deleted on the way
    assert db.get_db().execute("SELECT COUNT(*) FROM blobs WHERE user_id=?", (uid,)).fetchone()[0] == 4


def test_the_note_names_the_card_a_stored_file_belongs_to(full):
    u = full.login("member", email="member1@synthetic.test")
    uid = u.user["id"]
    store = full.app.state.blobs
    lost = store.put(uid, "visit", b"Synthetic attachment", mime="application/pdf", name_hint="letter.pdf")
    store._path(lost.id).unlink()
    zf = zipfile.ZipFile(io.BytesIO(auth.build_export_zip(full.app, uid)))
    assert json.loads(zf.read("manifest.json"))["not_included"] == [
        {"card": "Visits", "item": "visit attachment “letter.pdf”"}]
    assert "- Visits: visit attachment “letter.pdf”" in zf.read(account_export.NOTE_NAME).decode("utf-8")


def test_a_card_or_one_of_its_files_that_fails_is_noted_and_the_rest_is_exported(plain):
    def broken(rc):
        raise RuntimeError("SYNTHETIC-PRIVATE-DETAIL in an exception")

    def partly(rc):
        def unreadable():
            raise OSError("SYNTHETIC-PRIVATE-DETAIL in a file error")

        return {"good.json": b'{"good": true}', "text.txt": "plain text is taken as UTF-8: é",
                "late.bin": lambda: b"asked for when its turn came", "bad.bin": unreadable, "none.bin": None}

    plain.app.state.lanes.extend([
        Lane(id="brokenlane", title="Broken card", card=None, routes=[], export=broken),
        Lane(id="partlane", title="Partly card", card=None, routes=[], export=partly),
        Lane(id="silentlane", title="Silent card", card=None, routes=[], export=None),
    ])
    u = plain.login("member", email="member1@synthetic.test")
    job = run_export(u)
    assert job.status == "done", job.error
    _r, zf = fetch(u, job.id)
    names = set(zf.namelist())
    assert {"partlane/good.json", "partlane/text.txt", "partlane/late.bin", "brokenlane/ERROR.txt"} <= names
    assert "partlane/bad.bin" not in names and "partlane/none.bin" not in names
    assert zf.read("partlane/late.bin") == b"asked for when its turn came"
    assert zf.read("partlane/text.txt").decode("utf-8") == "plain text is taken as UTF-8: é"
    manifest = json.loads(zf.read("manifest.json"))
    assert manifest["not_included"] == [
        {"card": "Broken card", "item": "everything this card holds"},
        {"card": "Partly card", "item": "bad.bin"},
        {"card": "Partly card", "item": "none.bin"}]
    whole = b"".join(zf.read(n) for n in names)
    assert b"SYNTHETIC-PRIVATE-DETAIL" not in whole, "exception text is never written into the archive"
    assert b"could not be built" in zf.read("brokenlane/ERROR.txt")


def test_a_disabled_account_has_no_export_at_all(plain):
    """One unreadable item is skipped; an account that is gone is not turned
    into an archive of notes."""
    u = plain.login("member")
    uid = u.user["id"]
    plain.app.state.blobs.put(uid, "records_doc", b"Synthetic", mime="text/plain", name_hint="one.txt")
    user = auth.user_by_id(uid)
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
    with pytest.raises(crypto.KeyShredded):
        account_export.write_archive(plain.app, user, io.BytesIO())
