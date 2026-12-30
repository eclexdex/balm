"""No stored imaging file is left that the person cannot see or delete.

A stored file is reachable only through a picture (its original, its
thumbnail, its cached frames). One that nothing points at is not on the
Imaging page and does not go when a study is deleted, yet it is in the full
export and in every pack. These tests hold each way an upload can stop, and
the start-up sweep of what was left before (QA 2026-11-10: 18 such files on
the stage). Synthetic files only.
"""
from __future__ import annotations

import re
import secrets
from pathlib import Path

import pytest

import imaging_synthetic as synth
from balm.core import audit as audit_mod
from balm.core import blobs as blobs_mod
from balm.core import crypto as crypto_mod
from balm.core import db as db_mod
from balm.core import jobs as jobs_mod
from balm.lanes.imaging import LANE
from balm.lanes.imaging.engine import store
from imaging_conftest import first_study, upload_files

LANE_SOURCE = Path(store.__file__).resolve().parents[1]


def _blobs(harness):
    return blobs_mod.BlobStore(harness.settings.data_dir)


def _imaging_files(uid: str) -> set:
    return {r["id"] for r in db_mod.get_db().execute(
        "SELECT id FROM blobs WHERE user_id=? AND kind IN ('dicom','dicom_frame')", (uid,))}


def _unreachable(uid: str) -> set:
    """Stored imaging files of the person that no picture points at (worked
    out here from the tables, not with the lane's own helper)."""
    con = db_mod.get_db()
    used = set()
    for r in con.execute("SELECT dicom_blob, thumb_blob FROM imaging_instances WHERE user_id=?", (uid,)):
        used.update(b for b in (r["dicom_blob"], r["thumb_blob"]) if b)
    used.update(r["blob_id"] for r in con.execute(
        "SELECT blob_id FROM imaging_frames WHERE user_id=?", (uid,)))
    return _imaging_files(uid) - used


def _removed(uid: str) -> list:
    """[(who the row names, its detail)] of the person's "leftover files
    removed" rows in the access history, oldest first."""
    rows = [e for e in audit_mod.for_subject(uid, limit=500)
            if e["action"] == "imaging.leftovers_removed"]
    for e in rows:
        assert e["target_type"] is None and e["target_id"] is None, "a count, never an id"
    return [(e["actor_id"], e["meta"]) for e in reversed(rows)]


def _post(ac, files):
    return ac.upload("/api/imaging/upload",
                     [("file", (name, data, "application/dicom")) for name, data in files])


# ------------------------------------------------------------ an upload that stops
def test_an_upload_that_cannot_be_queued_keeps_nothing(harness, ac, monkeypatch):
    def refuse(kind, user_id, payload):
        raise RuntimeError("synthetic: the queue is not there")

    monkeypatch.setattr(jobs_mod, "submit", refuse)
    files = synth.make_ct(slices=2)
    try:
        r = _post(ac, [("ct-0.dcm", files[0]), ("ct-1.dcm", files[1])])
    except RuntimeError:
        pass
    else:
        assert r.status_code >= 500, r.text
    assert _imaging_files(ac.user["id"]) == set(), "the files stored for the upload are removed"
    assert _removed(ac.user["id"]) == [(ac.user["id"], {"files": 2})], "and the access history says so"


def test_an_upload_that_cannot_be_stored_whole_keeps_nothing(harness, ac, monkeypatch):
    real = blobs_mod.BlobStore.put
    seen = []

    def second_fails(self, user_id, kind, data, **kw):
        seen.append(kind)
        if len(seen) == 2:
            raise OSError("synthetic: no room")
        return real(self, user_id, kind, data, **kw)

    monkeypatch.setattr(blobs_mod.BlobStore, "put", second_fails)
    files = synth.make_ct(slices=3)
    try:
        r = _post(ac, [(f"ct-{i}.dcm", d) for i, d in enumerate(files)])
    except OSError:
        pass
    else:
        assert r.status_code >= 500, r.text
    assert len(seen) == 2
    assert _imaging_files(ac.user["id"]) == set()
    assert _removed(ac.user["id"]) == [(ac.user["id"], {"files": 1})]


def test_a_job_that_stops_keeps_only_the_pictures_it_indexed(harness, ac, monkeypatch):
    real = store.index_file
    seen = []

    def second_fails(*a, **kw):
        seen.append(1)
        if len(seen) == 2:
            raise OSError("synthetic stop")
        return real(*a, **kw)

    monkeypatch.setattr(store, "index_file", second_fails)
    files = synth.make_ct(slices=3)
    job, body = upload_files(ac, [(f"ct-{i}.dcm", d) for i, d in enumerate(files)])
    assert body["accepted"] == 3 and job["status"] == "failed"
    uid = ac.user["id"]
    assert len(_blobs(harness).list(uid, kind="dicom")) == 1, "the two files it did not index are gone"
    assert _unreachable(uid) == set()
    assert first_study(ac)["instance_count"] == 1, "what was indexed before the stop shows as a study"
    assert _removed(uid) == [(uid, {"files": 2})]


def test_an_original_that_cannot_be_read_back_is_not_kept(harness, ac, monkeypatch):
    real = blobs_mod.BlobStore.get
    seen = []

    def first_unreadable(self, user_id, blob_id):
        seen.append(blob_id)
        if len(seen) == 1:
            raise crypto_mod.CryptoError("synthetic")
        return real(self, user_id, blob_id)

    monkeypatch.setattr(blobs_mod.BlobStore, "get", first_unreadable)
    files = synth.make_ct(slices=2)
    job, _ = upload_files(ac, [("ct-0.dcm", files[0]), ("ct-1.dcm", files[1])])
    monkeypatch.undo()
    assert job["status"] == "done" and job["result"]["ok"] == 1
    assert [e["code"] for e in job["result"]["errors"]] == ["blob_unreadable"]
    uid = ac.user["id"]
    assert len(_blobs(harness).list(uid, kind="dicom")) == 1
    assert _unreachable(uid) == set()
    assert _removed(uid) == [(uid, {"files": 1})]


def test_a_refused_file_is_not_a_leftover_and_writes_no_row(harness, ac):
    """A file that is not a scan is refused and removed as part of an upload
    that worked; the upload's own result says so. Only files stranded by an
    upload that failed are recorded as leftovers."""
    uid = ac.user["id"]
    job, _ = upload_files(ac, [("mr.dcm", synth.make_mr(slices=1)[0]),
                               ("holiday-photo.jpg", b"\xff\xd8\xff\xe0 not a scan" * 8),
                               ("readme.txt", b"synthetic text file " * 4)])
    assert job["status"] == "done" and job["result"]["ok"] == 1 and len(job["result"]["errors"]) == 2
    assert _unreachable(uid) == set()
    assert _removed(uid) == []


def test_a_picture_that_is_not_indexed_keeps_no_file(harness, ac, monkeypatch):
    uid = ac.user["id"]
    ukey = crypto_mod.keyring.for_user(uid)
    blobs = _blobs(harness)
    data = synth.make_mr(slices=1)[0]

    def stop(*a, **kw):
        raise OSError("synthetic stop inside the write")

    monkeypatch.setattr(store, "_refresh_counts", stop)
    with pytest.raises(OSError):
        store.index_file(uid, ukey, blobs, data, "mr.dcm")
    assert _imaging_files(uid) == set(), "neither the original nor the thumbnail stays"
    assert db_mod.get_db().execute(
        "SELECT COUNT(*) FROM imaging_instances WHERE user_id=?", (uid,)).fetchone()[0] == 0

    # an original the caller stored is the caller's to remove (the job does):
    # only the thumbnail made here goes
    ref = blobs.put(uid, "dicom", data, mime="application/dicom", name_hint="mr.dcm")
    with pytest.raises(OSError):
        store.index_file(uid, ukey, blobs, data, "mr.dcm", dicom_blob_id=ref.id)
    assert _imaging_files(uid) == {ref.id}
    assert store.discard_unindexed(blobs, uid, [ref.id]) == 1
    assert _imaging_files(uid) == set()
    assert store.discard_unindexed(blobs, uid, [ref.id]) == 0, "a file already gone is not counted again"


def test_a_cached_picture_whose_row_is_not_written_is_not_kept(harness, ac, us_study, monkeypatch):
    uid = ac.user["id"]
    inst = us_study["series"][0]["instances"][0]
    before = _imaging_files(uid)

    def gone(user_id, con):
        raise crypto_mod.KeyShredded("synthetic: the account went meanwhile")

    monkeypatch.setattr(store, "require_active_user", gone)
    with pytest.raises(crypto_mod.KeyShredded):
        store.frame_png(uid, crypto_mod.keyring.for_user(uid), _blobs(harness), inst["id"], 1)
    assert _imaging_files(uid) == before
    assert _unreachable(uid) == set()


def test_discard_unindexed_never_takes_a_file_a_picture_points_at(harness, ac, ct_study):
    uid = ac.user["id"]
    before = _imaging_files(uid)
    assert before and store.discard_unindexed(_blobs(harness), uid, sorted(before)) == 0
    assert _imaging_files(uid) == before
    assert store.discard_unindexed(_blobs(harness), uid, []) == 0


# ------------------------------------------------------------ what a person does
def test_uploading_a_study_again_and_deleting_it_leaves_no_file(harness, ac):
    """What left a cached picture behind on the stage: look at a picture,
    upload the same study again, delete it."""
    uid = ac.user["id"]
    files = [(f"ct-{i}.dcm", d) for i, d in enumerate(synth.make_ct(slices=2))]
    for _ in range(2):
        job, _body = upload_files(ac, files + [("holiday-photo.jpg", b"\xff\xd8\xff\xe0 not a scan" * 8)])
        assert job["result"]["ok"] == 2 and len(job["result"]["errors"]) == 1
        st = first_study(ac)
        for inst in st["series"][0]["instances"]:
            assert ac.get(f"/api/imaging/frame/{inst['id']}?frame=0").status_code == 200
        assert _unreachable(uid) == set()
    assert len(_blobs(harness).list(uid, kind="dicom")) == 2
    assert ac.delete(f"/api/imaging/studies/{st['id']}").status_code == 200
    assert _imaging_files(uid) == set()


# ------------------------------------------------------------ the start-up sweep
def _leftovers(blobs, uid):
    a = blobs.put(uid, "dicom", b"synthetic refused file", mime="application/dicom",
                  name_hint="refused.bin")
    b = blobs.put(uid, "dicom_frame", b"synthetic cached picture", mime="image/png",
                  name_hint="old.png")
    return a, b


def test_start_up_removes_the_files_nothing_points_at_and_only_those(harness, ac, ct_study):
    uid = ac.user["id"]
    blobs = _blobs(harness)
    inst = ct_study["series"][0]["instances"][0]
    assert ac.get(f"/api/imaging/frame/{inst['id']}?frame=0").status_code == 200
    reachable = _imaging_files(uid)
    assert len(reachable) == 7, "3 originals, 3 thumbnails, 1 cached frame"
    a, b = _leftovers(blobs, uid)
    other = blobs.put(uid, "labs_report", b"synthetic report", mime="application/pdf",
                      name_hint="report.pdf")
    stranger = harness.login("member")
    c, d = _leftovers(blobs, stranger.user["id"])
    assert _unreachable(uid) == {a.id, b.id}

    assert store.sweep_at_startup() >= 4
    # one row each, under the person whose files they were, by nobody (BALM
    # itself), saying how many and nothing else
    assert _removed(uid) == [(None, {"files": 2})]
    assert _removed(stranger.user["id"]) == [(None, {"files": 2})]
    assert _imaging_files(uid) == reachable
    assert _imaging_files(stranger.user["id"]) == set(), "every account is swept"
    for ref in (a, b, c, d):
        assert not blobs._path(ref.id).exists(), "the file itself is gone, not only its row"
    assert blobs.get(uid, other.id) == b"synthetic report", "another card's file is not touched"
    assert ac.get(f"/api/imaging/frame/{inst['id']}?frame=0").status_code == 200
    assert ac.get(f"/api/imaging/thumb/{inst['id']}").status_code == 200
    assert ac.get(f"/api/imaging/studies/{ct_study['id']}/export").status_code == 200
    assert store.sweep_at_startup() == 0, "a second start finds nothing"
    assert _removed(uid) == [(None, {"files": 2})], "and writes nothing"


def test_the_sweep_leaves_the_files_of_an_upload_that_is_still_waiting(harness, ac):
    uid = ac.user["id"]
    blobs = _blobs(harness)
    waiting = blobs.put(uid, "dicom", b"synthetic file not read yet", mime="application/dicom",
                        name_hint="waiting.dcm")
    con = db_mod.get_db()
    job_id = "j_" + secrets.token_hex(12)
    now = db_mod.now_iso()
    # 'running': the workers of the shared harness do not claim it
    with db_mod.tx(con):
        con.execute("INSERT INTO jobs(id, kind, user_id, status, payload_enc, created, updated)"
                    " VALUES(?,?,?,?,?,?,?)", (job_id, "imaging.ingest", uid, "running", b"-", now, now))
    try:
        assert store.upload_waiting(uid)
        assert store.sweep_leftovers(blobs, uid) == 0
        store.sweep_at_startup()
        assert _imaging_files(uid) == {waiting.id}
        assert _removed(uid) == []
        with db_mod.tx(con):
            con.execute("UPDATE jobs SET status='failed' WHERE id=?", (job_id,))
        assert not store.upload_waiting(uid)
        assert store.sweep_leftovers(blobs, uid) == 1
        assert _imaging_files(uid) == set()
        assert _removed(uid) == [(None, {"files": 1})]
    finally:
        with db_mod.tx(con):
            con.execute("DELETE FROM jobs WHERE id=?", (job_id,))


def test_a_sweep_that_cannot_run_does_not_stop_start_up(harness, ac, monkeypatch, capsys):
    uid = ac.user["id"]
    a, b = _leftovers(_blobs(harness), uid)

    def broken(blobs, user_id):
        raise OSError("synthetic: storage went away")

    monkeypatch.setattr(store, "sweep_leftovers", broken)
    assert store.sweep_at_startup() == 0
    assert "leftover files not swept" in capsys.readouterr().err
    assert _imaging_files(uid) == {a.id, b.id}, "left for the next start"
    monkeypatch.undo()
    assert store.sweep_leftovers(_blobs(harness), uid) == 2


def test_the_start_up_hook_seals_old_rows_then_sweeps(monkeypatch):
    assert LANE.on_startup is store.startup
    order = []
    monkeypatch.setattr(store, "migrate_at_rest", lambda: order.append("seal") or 5)
    monkeypatch.setattr(store, "sweep_at_startup", lambda: order.append("sweep") or 9)
    assert store.startup() == 5, "the hook still answers with the rows it converted"
    assert order == ["seal", "sweep"]


def test_the_sweep_looks_in_the_folder_the_app_stores_files_in(harness, ac):
    _blobs(harness).put(ac.user["id"], "labs_report", b"synthetic", mime="text/plain")
    found = store._blob_store_beside_db(db_mod.get_db())
    assert found is not None
    assert Path(found.data_dir).resolve() == Path(harness.app.state.blobs.data_dir).resolve()


# ------------------------------------------------------------ structure
def test_every_kind_of_file_the_lane_stores_is_one_the_sweep_looks_at():
    """A new kind of stored file must be added to store.BLOB_KINDS, or the
    sweep would never see what is left of it."""
    kinds = []
    for path in sorted(LANE_SOURCE.rglob("*.py")):
        kinds += re.findall(r"blobs\.put\(\s*[^,()]+,\s*([^,]+),", path.read_text())
    assert len(kinds) >= 4
    assert {k.strip() for k in kinds} == {f'"{k}"' for k in store.BLOB_KINDS}


def test_every_column_that_points_at_a_stored_file_is_one_the_sweep_reads(harness):
    """A new column holding a stored file's id must be added to
    store.BLOB_COLUMNS, or the sweep would remove files it points at."""
    con = db_mod.get_db()
    found = set()
    for t in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'imaging_%'"):
        for c in con.execute(f"PRAGMA table_info({t['name']})"):
            if "blob" in c["name"].lower():
                found.add((t["name"], c["name"]))
    assert found == set(store.BLOB_COLUMNS)


def test_the_leftover_row_has_a_plain_name_and_carries_a_count_only():
    from balm.core import audit_fields
    from balm.lanes.account import engine as account_engine

    entry = audit_fields.REGISTRY["imaging.leftovers_removed"]
    assert entry["targets"] == {} and set(entry["fields"]) == {"files"}
    assert entry["fields"]["files"] == audit_fields.COUNT, "a number: no text can be written there"
    assert account_engine.label_for("imaging.leftovers_removed") == (
        "Leftover scan files from a failed upload removed")
