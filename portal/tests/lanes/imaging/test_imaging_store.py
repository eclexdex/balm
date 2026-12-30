"""Store-level behaviour: indexing, encrypted meta, frame cache, deletion."""
from __future__ import annotations

import io
import zipfile

import numpy as np
import pytest
from PIL import Image

import imaging_synthetic as synth
from balm.core import blobs as blobs_mod
from balm.core import db as db_mod
from balm.lanes.imaging.engine import dicom, store
from imaging_conftest import first_study, upload_files


def _blobs(harness):
    return blobs_mod.BlobStore(harness.settings.data_dir)


def test_index_builds_study_series_instance(harness, ac):
    job, _ = upload_files(ac, [("mri.dcm", synth.make_mr(slices=1)[0])])
    assert job["result"]["ok"] == 1
    st = first_study(ac)
    assert st["series_count"] == 1 and st["instance_count"] == 1
    assert st["modalities"] == ["MR"]
    assert st["series"][0]["modality"] == "MR"
    assert st["series"][0]["instances"][0]["frames"] == 1


def test_same_study_second_file_merges_not_duplicates(harness, ac):
    files = synth.make_ct(slices=2)
    upload_files(ac, [("a.dcm", files[0])])
    upload_files(ac, [("b.dcm", files[1])])
    r = ac.get("/api/imaging/studies")
    studies = r.json()["data"]["studies"]
    assert len(studies) == 1
    assert studies[0]["instance_count"] == 2
    assert studies[0]["frame_count"] == 2


def test_reupload_same_sop_replaces_instance(harness, ac):
    files = synth.make_ct(slices=1)
    upload_files(ac, [("a.dcm", files[0])])
    upload_files(ac, [("a-again.dcm", files[0])])
    studies = ac.get("/api/imaging/studies").json()["data"]["studies"]
    assert len(studies) == 1
    assert studies[0]["instance_count"] == 1  # replaced, not duplicated


def test_plaintext_columns_stay_minimal_and_meta_is_encrypted(harness, ac, ct_study):
    con = db_mod.get_db()
    row = con.execute("SELECT * FROM imaging_series WHERE user_id=?",
                      (ac.user["id"],)).fetchone()
    # Security review H5: the kind of scan, the body part and the series UID
    # are no longer plaintext. The old columns are empty (the UID column
    # holds the row's own id), the values are sealed, and the page still
    # gets them.
    assert row["modality"] == "" and row["body_part"] is None
    assert row["series_uid"] == row["id"]
    assert row["facts_enc"] is not None and row["uid_tag"] is not None
    assert ct_study["series"][0]["modality"] == "CT"
    assert ct_study["series"][0]["series_uid"] not in (row["id"], "", None)
    for sealed in (row["facts_enc"], row["uid_tag"]):
        assert b"CT" not in bytes(sealed) or len(bytes(sealed)) > 16  # ciphertext, not the value
        assert ct_study["series"][0]["series_uid"].encode() not in bytes(sealed)
    blob = row["meta_enc"]
    assert blob is not None
    raw = bytes(blob)
    desc = "Synthetic CT chest".encode()
    assert desc not in raw  # description lives only in ciphertext


def test_frame_cache_decodes_once(harness, ac, us_study):
    inst = us_study["series"][0]["instances"][0]
    blobs = _blobs(harness)
    from balm.core import crypto as crypto_mod
    ukey = crypto_mod.keyring.for_user(ac.user["id"])
    p1 = store.frame_png(ac.user["id"], ukey, blobs, inst["id"], 2)
    con = db_mod.get_db()
    n1 = con.execute("SELECT COUNT(*) FROM imaging_frames WHERE instance_id=?",
                     (inst["id"],)).fetchone()[0]
    p2 = store.frame_png(ac.user["id"], ukey, blobs, inst["id"], 2)
    n2 = con.execute("SELECT COUNT(*) FROM imaging_frames WHERE instance_id=?",
                     (inst["id"],)).fetchone()[0]
    assert n1 == 1 and n2 == 1          # cached, no second decode row
    assert p1[0] == p2[0]               # identical bytes


def test_frame_cache_is_keyed_by_instance_and_frame(harness, ac, us_study):
    """Frame 0 and frame 3 of a multi-frame instance must not collide."""
    inst = us_study["series"][0]["instances"][0]
    blobs = _blobs(harness)
    from balm.core import crypto as crypto_mod
    ukey = crypto_mod.keyring.for_user(ac.user["id"])
    f0, h0 = store.frame_png(ac.user["id"], ukey, blobs, inst["id"], 0)
    f3, h3 = store.frame_png(ac.user["id"], ukey, blobs, inst["id"], 3)
    assert f0 != f3
    a0 = np.asarray(Image.open(io.BytesIO(f0)))
    a3 = np.asarray(Image.open(io.BytesIO(f3)))
    assert not np.array_equal(a0, a3)
    rows = db_mod.get_db().execute(
        "SELECT frame FROM imaging_frames WHERE instance_id=? ORDER BY frame",
        (inst["id"],)).fetchall()
    assert [r["frame"] for r in rows] == [0, 3]


def test_frame_out_of_range_is_not_found(harness, ac, ct_study):
    inst = ct_study["series"][0]["instances"][0]
    blobs = _blobs(harness)
    from balm.core import crypto as crypto_mod
    ukey = crypto_mod.keyring.for_user(ac.user["id"])
    with pytest.raises(store.NotFound):
        store.frame_png(ac.user["id"], ukey, blobs, inst["id"], 99)


def test_frame_png_carries_rescale_for_signed_ct(harness, ac):
    job, _ = upload_files(ac, [("signed.dcm", synth.make_signed_ct()[0])])
    assert job["result"]["ok"] == 1
    st = first_study(ac)
    inst = st["series"][0]["instances"][0]
    r = ac.get(f"/api/imaging/frame/{inst['id']}")
    assert r.status_code == 200
    assert float(r.headers["X-Rescale-Intercept"]) == -32768  # offset remap
    assert r.headers["X-Photometric"] == "MONOCHROME2"
    samples = np.asarray(Image.open(io.BytesIO(r.content)))
    assert samples.dtype == np.uint16
    assert samples.min() >= 32768 - 300  # signed negatives lifted near 32k


def test_thumbnail_is_small_png(harness, ac, ct_study):
    inst = ct_study["series"][0]["instances"][0]
    r = ac.get(f"/api/imaging/thumb/{inst['id']}")
    assert r.status_code == 200
    img = Image.open(io.BytesIO(r.content))
    assert img.width <= 256 and img.mode == "L"


def test_key_frames_pick_middle_instance_and_frame(harness, ac, us_study, ct_study):
    from pydicom.uid import generate_uid
    shared = generate_uid(prefix="2.25.9990.")
    ct3 = synth.make_ct(slices=3, study_uid=shared)
    job, _ = upload_files(ac, [
        ("u.dcm", synth.make_us_multiframe(frames=6, study_uid=shared)[0]),
        ("c0.dcm", ct3[0]), ("c1.dcm", ct3[1]), ("c2.dcm", ct3[2])])
    assert job["result"]["ok"] == 4
    studies = ac.get("/api/imaging/studies").json()["data"]["studies"]
    target = None
    for s in studies:
        d = ac.get(f"/api/imaging/studies/{s['id']}").json()["data"]
        if len(d["series"]) == 2:
            target = d
    assert target is not None
    keys = store.key_frames(ac.user["id"], target["id"])
    assert len(keys) == 2
    for k in keys:
        assert 0 <= k["frame"]
        inst = next(i for s in target["series"] for i in s["instances"]
                    if i["id"] == k["instance_id"])
        assert k["frame"] == inst["frames"] // 2  # middle frame


def test_delete_study_removes_rows_and_blobs(harness, ac, ct_study):
    sid = ct_study["id"]
    blobs = _blobs(harness)
    before = blobs.list(ac.user["id"], kind="dicom")
    assert len(before) == 3
    r = ac.delete(f"/api/imaging/studies/{sid}")
    assert r.status_code == 200
    con = db_mod.get_db()
    assert con.execute("SELECT COUNT(*) FROM imaging_studies WHERE id=?",
                       (sid,)).fetchone()[0] == 0
    assert con.execute(
        "SELECT COUNT(*) FROM imaging_instances WHERE user_id=?",
        (ac.user["id"],)).fetchone()[0] == 0
    after = blobs.list(ac.user["id"], kind="dicom")
    assert len(after) == 0


def test_frame_lookup_is_user_scoped_at_store_level(harness, ac, ct_study):
    """The INSTANCE row lookup itself must be user-scoped (store.NotFound for a
    foreign id), independent of the blob layer's own ownership check."""
    from balm.core import blobs as blobs_mod
    from balm.core import crypto as crypto_mod
    other = harness.login("member")
    inst = ct_study["series"][0]["instances"][0]
    blobs = blobs_mod.BlobStore(harness.settings.data_dir)
    ukey = crypto_mod.keyring.for_user(other.user["id"])
    with pytest.raises(store.NotFound):
        store.frame_png(other.user["id"], ukey, blobs, inst["id"], 0)


def test_study_summary_accessor_for_swarm(harness, ac, ct_study):
    """V-SWARM-facing engine accessor: compact summary, ownership-scoped."""
    from balm.core import crypto as crypto_mod
    ukey = crypto_mod.keyring.for_user(ac.user["id"])
    s = store.study_summary(ac.user["id"], ukey, ct_study["id"])
    assert s["modality"] == "CT"
    assert s["n_series"] == 1
    assert s["occurred_at"] == "2026-03-01"
    assert s["read_state"] == "none"
    assert "frames" in s["title"]
    assert store.study_summary(ac.user["id"], ukey, "st_missing") is None


def test_delete_note_by_owner_only(harness, ac, ct_study):
    r = ac.post(f"/api/imaging/studies/{ct_study['id']}/notes",
                json={"text": "temporary note"})
    note_id = r.json()["data"]["id"]
    r = ac.delete(f"/api/imaging/notes/{note_id}")
    assert r.status_code == 200
    detail = ac.get(f"/api/imaging/studies/{ct_study['id']}").json()["data"]
    assert detail["notes"] == []


def test_bad_file_reports_error_and_still_indexes_good_ones(harness, ac):
    job, _ = upload_files(ac, [
        ("good.dcm", synth.make_ct(slices=1)[0]),
        ("bad.txt", b"not a dicom at all" * 8)])
    assert job["status"] == "done"
    assert job["result"]["ok"] == 1
    errs = job["result"]["errors"]
    assert len(errs) == 1 and errs[0]["code"] == "not_dicom"
    assert errs[0]["name"] == "bad.txt"


def test_derived_frame_blobs_use_the_dicom_frame_kind(harness, ac, us_study):
    inst = us_study["series"][0]["instances"][0]
    ac.get(f"/api/imaging/frame/{inst['id']}?frame=1")
    blobs = _blobs(harness)
    frames = blobs.list(ac.user["id"], kind="dicom_frame")
    assert any(f.mime == "image/png" for f in frames)


def test_delete_study_keeps_the_other_studies_images(harness, ac):
    """QA 2026-11-09: deleting ONE study must only remove that study's stored
    files. Another study of the same person keeps its originals, thumbnails
    and cached frames, and still opens."""
    ct = synth.make_ct(slices=2, study_date="20260301")
    mr = synth.make_mr(slices=1, study_date="20260410")
    job, _ = upload_files(ac, [("ct-0.dcm", ct[0]), ("ct-1.dcm", ct[1]),
                               ("mr-0.dcm", mr[0])])
    assert job["result"]["ok"] == 3
    studies = ac.get("/api/imaging/studies").json()["data"]["studies"]
    assert len(studies) == 2
    by_mod = {s["modalities"][0]: s for s in studies}
    keep = ac.get(f"/api/imaging/studies/{by_mod['MR']['id']}").json()["data"]
    keep_inst = keep["series"][0]["instances"][0]["id"]
    assert ac.get(f"/api/imaging/frame/{keep_inst}?frame=0").status_code == 200  # warm cache

    assert ac.delete(f"/api/imaging/studies/{by_mod['CT']['id']}").status_code == 200

    blobs = _blobs(harness)
    assert len(blobs.list(ac.user["id"], kind="dicom")) == 1, "only the CT originals go"
    assert ac.get(f"/api/imaging/frame/{keep_inst}?frame=0").status_code == 200
    assert ac.get(f"/api/imaging/thumb/{keep_inst}").status_code == 200
    r = ac.get(f"/api/imaging/studies/{keep['id']}/export")
    assert r.status_code == 200


def test_refused_files_are_not_kept(harness, ac):
    """QA 2026-11-09: a file that is refused (not a medical image, or a
    compressed format BALM cannot open) leaves nothing behind in storage."""
    good = synth.make_mr(slices=1)[0]
    job, _ = upload_files(ac, [("holiday-photo.jpg", b"\xff\xd8\xff\xe0 not a dicom" * 8),
                               ("lossless-1.dcm", synth.make_unsupported()),
                               ("no-picture.dcm", synth.make_jpeg_fake()),
                               ("mr.dcm", good)])
    assert job["result"]["ok"] == 1
    assert sorted(e["code"] for e in job["result"]["errors"]) == [
        "no_pixel_data", "not_dicom", "unsupported_transfer_syntax"]
    kept = _blobs(harness).list(ac.user["id"], kind="dicom")
    assert len(kept) == 1, "only the indexed original is stored"


def test_study_list_carries_description_and_every_modality(harness, ac):
    """The list card shows what the server knows: the study's own name and all
    kinds of scan in it (a second series of another kind is not dropped)."""
    from pydicom.uid import generate_uid
    study_uid = generate_uid(prefix="2.25.7700.")
    ct = synth.make_ct(study_uid=study_uid, slices=1)[0]
    mr = synth.make_mr(study_uid=study_uid, slices=1)[0]
    job, _ = upload_files(ac, [("a.dcm", ct), ("b.dcm", mr)])
    assert job["result"]["ok"] == 2
    studies = ac.get("/api/imaging/studies").json()["data"]["studies"]
    assert len(studies) == 1
    st = studies[0]
    assert st["modalities"] == ["CT", "MR"]
    assert st["desc"] == "Synthetic CT screening"
    assert st["series_count"] == 2 and st["frame_count"] == 2
    assert st["body_part"] == "CHEST"
    # engine callers without a key still get the list (no description)
    assert store.list_studies(ac.user["id"])[0]["desc"] == ""
