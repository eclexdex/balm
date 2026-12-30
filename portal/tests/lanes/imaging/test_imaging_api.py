"""API behaviour: auth, consent, audit, timeline, isolation, exports, summary."""
from __future__ import annotations

import io
import json
import zipfile

import imaging_synthetic as synth
from balm.core import audit as audit_mod
from balm.core import timeline as timeline_mod
from balm.testing import AuthedClient  # noqa: F401  (type reference)
from imaging_conftest import first_study, upload_files, wait_job


# ------------------------------------------------------------------ upload
def test_upload_requires_auth(harness):
    files = [("file", ("x.dcm", synth.make_ct(slices=1)[0], "application/dicom"))]
    r = harness.client.post(
        "/api/imaging/upload", files=files,
        headers={"Origin": harness.settings.public_origin})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth_required"


def test_upload_requires_store_consent(harness):
    from balm.core import consent as consent_mod
    ac = harness.login("member", consents=("ai_processing",))
    # 'store' is allowed by default with the account — revoke it explicitly
    consent_mod.set_consent(ac.user["id"], "store", False,
                            actor_id=ac.user["id"])
    files = [("file", ("x.dcm", synth.make_ct(slices=1)[0], "application/dicom"))]
    r = ac.upload("/api/imaging/upload", files)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    assert r.json()["error"]["message"] == "store"


def test_upload_empty_body_is_bad_request(ac):
    r = ac.upload("/api/imaging/upload", [("file", ("x.txt", b"", "text/plain"))])
    # an empty file reaches the job and fails per-file, not as bad_request
    assert r.status_code == 200
    job = wait_job(ac, r.json()["data"]["job_id"])
    assert job["result"]["ok"] == 0
    assert job["result"]["errors"][0]["code"] == "not_dicom"


def test_upload_progress_and_result_shape(harness, ac):
    files = synth.make_mr(slices=2)
    job, body = upload_files(ac, [("mr-0.dcm", files[0]), ("mr-1.dcm", files[1])])
    assert body["accepted"] == 2 and body["rejected"] == []
    assert job["status"] == "done"
    res = job["result"]
    assert res["ok"] == 2 and res["studies"][0]["modalities"] == ["MR"]
    assert res["studies"][0]["frames"] == 2
    assert 0 <= job["progress"] <= 100


def test_zip_upload_flattens_safely(harness, ac):
    z = synth.make_zip([
        ("study/mr-1.dcm", synth.make_mr(slices=1)[0]),
        ("study/cr-1.dcm", synth.make_cr_monochrome1()[0])])
    job, body = upload_files(ac, [("batch.zip", z)], mime="application/zip")
    assert body["accepted"] == 2
    assert job["result"]["ok"] == 2
    studies = ac.get("/api/imaging/studies").json()["data"]["studies"]
    assert len(studies) == 2  # two different study uids


def test_zip_bomb_rejected_at_route_not_in_job(harness, ac):
    # The ratio rule is on the whole archive after a free allowance of 32 MB
    # (engine/zipsafe.py), so the bomb is one that matters: about 64 KB sent,
    # one entry that unpacks to the most an entry may be.
    from balm.lanes.imaging.engine import zipsafe

    bomb = synth.make_zip_bomb(entries=1, size=zipsafe.MAX_ENTRY_BYTES)
    assert len(bomb) < 100 * 1024
    r = ac.upload("/api/imaging/upload",
                  [("file", ("bomb.zip", bomb, "application/zip"))])
    assert r.status_code == 200
    body = r.json()["data"]
    assert body["accepted"] == 0
    assert body["job_id"] is None
    assert body["rejected"][0]["code"] == "zip_ratio"
    assert "the file 'bomb-0.dcm' inside this zip" in body["rejected"][0]["message"]


def _blank(file_bytes: bytes) -> bytes:
    """The same DICOM file with a blank picture (every stored value zero)."""
    from pydicom import dcmread

    ds = dcmread(io.BytesIO(file_bytes))
    ds.PixelData = bytes(len(ds.PixelData))
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()


def test_a_study_zip_with_blank_slices_is_taken_in_whole(harness, ac):
    """One blank slice used to have the whole zip refused: it packs about 500
    to 1 as a file, and the limit was 200 to 1 for every file."""
    from balm.lanes.imaging.engine import zipsafe

    slices = synth.make_mr(slices=5, rows=512, cols=512)
    files = [(f"series/IM{i:05d}", _blank(s) if i in (0, 4) else s) for i, s in enumerate(slices)]
    z = synth.make_zip(files)
    with zipfile.ZipFile(io.BytesIO(z)) as zf:
        packed = {i.filename: i.file_size / i.compress_size for i in zf.infolist()}
    assert packed["series/IM00000"] > zipsafe.MAX_RATIO and packed["series/IM00004"] > zipsafe.MAX_RATIO
    job, body = upload_files(ac, [("study.zip", z)], mime="application/zip")
    assert body["accepted"] == 5 and body["rejected"] == []
    assert job["status"] == "done" and job["result"]["ok"] == 5 and job["result"]["errors"] == []
    st = first_study(ac)
    assert st["instance_count"] == 5 and st["series_count"] == 1
    # a blank slice opens like any other picture
    blank = st["series"][0]["instances"][0]
    assert ac.get(f"/api/imaging/frame/{blank['id']}?frame=0").status_code == 200
    assert ac.get(f"/api/imaging/thumb/{blank['id']}").status_code == 200


def test_the_zips_of_one_upload_share_one_free_allowance(harness, ac, monkeypatch):
    """Each of these zips alone is within the ratio rule only thanks to the free
    allowance. Two in one upload do not get it twice."""
    from balm.lanes.imaging.engine import zipsafe

    mib = 1024 * 1024
    monkeypatch.setattr(zipsafe, "RATIO_FREE_BYTES", 3 * mib)
    z = synth.make_zip([("blank.bin", bytes(5 * mib // 2))])
    assert 5 * mib // 2 > zipsafe.MAX_RATIO * len(z), "over the ratio by itself"
    _, alone = upload_files(ac, [("one.zip", z)], mime="application/zip")
    assert alone["accepted"] == 1 and alone["rejected"] == []
    _, both = upload_files(ac, [("one.zip", z), ("two.zip", z)], mime="application/zip")
    assert both["accepted"] == 1
    (rej,) = both["rejected"]
    assert rej["name"] == "two.zip" and rej["code"] == "zip_ratio"


def test_traversal_named_entries_rejected(harness, ac):
    z = synth.make_zip([("../evil.dcm", synth.make_ct(slices=1)[0])])
    r = ac.upload("/api/imaging/upload",
                  [("file", ("evil.zip", z, "application/zip"))])
    body = r.json()["data"]
    assert body["accepted"] == 0
    assert body["rejected"][0]["code"] == "zip_unsafe_name"


# ------------------------------------------------------------------ reads
def test_studies_list_and_detail_shape(harness, ac, ct_study):
    r = ac.get("/api/imaging/studies")
    assert r.status_code == 200
    s = r.json()["data"]["studies"][0]
    assert s["modalities"] == ["CT"] and s["study_date"] == "2026-03-01"
    assert s["series_count"] == 1 and s["frame_count"] == 3
    assert set(s) >= {"id", "study_date", "modalities", "body_part",
                      "series_count", "instance_count", "frame_count",
                      "pending_drafts"}


def test_frame_endpoint_is_owner_only(harness, ac, ct_study):
    inst = ct_study["series"][0]["instances"][0]
    r = ac.get(f"/api/imaging/frame/{inst['id']}")
    assert r.status_code == 200
    assert r.content[:4] == b"\x89PNG"
    other = harness.login("member")
    r2 = other.get(f"/api/imaging/frame/{inst['id']}")
    assert r2.status_code == 404  # ownership: NotFound, never 403
    assert r2.json()["error"]["code"] == "not_found"


def test_thumb_endpoint_is_owner_only(harness, ac, ct_study):
    inst = ct_study["series"][0]["instances"][0]
    assert ac.get(f"/api/imaging/thumb/{inst['id']}").status_code == 200
    other = harness.login("member")
    assert other.get(f"/api/imaging/thumb/{inst['id']}").status_code == 404


def test_study_detail_is_owner_only(harness, ac, ct_study):
    other = harness.login("member")
    r = other.get(f"/api/imaging/studies/{ct_study['id']}")
    assert r.status_code == 404
    r = other.delete(f"/api/imaging/studies/{ct_study['id']}")
    assert r.status_code == 404


def test_unknown_ids_are_404(ac):
    assert ac.get("/api/imaging/studies/st_nope").status_code == 404
    assert ac.get("/api/imaging/frame/in_nope").status_code == 404
    assert ac.get("/api/imaging/jobs/j_nope").status_code == 404
    assert ac.get("/api/imaging/thumb/in_nope").status_code == 404


def test_job_polling_is_owner_only(harness, ac):
    job, _ = upload_files(ac, [("mr.dcm", synth.make_mr(slices=1)[0])])
    job_id = None
    r = ac.upload("/api/imaging/upload",
                  [("file", ("mr.dcm", synth.make_mr(slices=1)[0], "application/dicom"))])
    job_id = r.json()["data"]["job_id"]
    wait_job(ac, job_id)
    other = harness.login("member")
    assert other.get(f"/api/imaging/jobs/{job_id}").status_code == 404


# ------------------------------------------------------------------ audit
def test_audit_rows_written_with_valid_meta(harness, ac, ct_study):
    inst = ct_study["series"][0]["instances"][0]
    ac.get(f"/api/imaging/frame/{inst['id']}?frame=0")
    events = audit_mod.for_subject(ac.user["id"], limit=100)
    actions = [e["action"] for e in events]
    assert "imaging.upload" in actions
    assert "imaging.ingest" in actions
    assert "imaging.view" in actions
    assert "imaging.frame" in actions
    v = audit_mod.verify_chain()
    assert v.ok, f"audit chain broken at {v.first_bad_seq}"


def test_audit_meta_survives_validation_rules(harness, ac):
    """Every imaging audit event's meta validates against the strict regex."""
    upload_files(ac, [("mr.dcm", synth.make_mr(slices=1)[0])])
    events = audit_mod.for_subject(ac.user["id"], limit=100)
    assert events
    for e in events:
        if e["action"].startswith("imaging."):
            assert audit_mod._ACTION_RE.match(e["action"]), e["action"]
            for v in (e.get("meta") or {}).values():
                if isinstance(v, str):
                    assert audit_mod._META_VAL_RE.match(v), v


# ------------------------------------------------------------------ timeline
def test_timeline_events_emitted(harness, ac, ct_study):
    evs = timeline_mod.list(ac.user["id"], cards=["imaging"], limit=50)
    kinds = [e["kind"] for e in evs]
    assert "study" in kinds
    up = next(e for e in evs if e["kind"] == "study")
    assert up["title"]  # decrypted
    assert up["ref_type"] == "study"


def test_note_creates_timeline_event(harness, ac, ct_study):
    ac.post(f"/api/imaging/studies/{ct_study['id']}/notes",
            json={"text": "Follow-up in six months"})
    evs = timeline_mod.list(ac.user["id"], cards=["imaging"], limit=50)
    assert any(e["kind"] == "note" for e in evs)


def test_notes_roundtrip_encrypted(harness, ac, ct_study):
    r = ac.post(f"/api/imaging/studies/{ct_study['id']}/notes",
                json={"text": "Synthetic note about the phantom lesion"})
    assert r.status_code == 200
    detail = ac.get(f"/api/imaging/studies/{ct_study['id']}").json()["data"]
    assert detail["notes"][0]["text"] == "Synthetic note about the phantom lesion"
    # ciphertext check: note text not in the db file
    import sqlite3
    from balm.core import db as db_mod
    con = db_mod.get_db()
    row = con.execute("SELECT note_enc FROM imaging_notes").fetchone()
    assert b"phantom lesion" not in bytes(row["note_enc"])


# ------------------------------------------------------------------ summary
def test_card_summary_counts(harness, ac, ct_study):
    r = ac.get("/api/imaging/summary")
    data = r.json()["data"]
    rows = {x["label"]: x["value"] for x in data["rows"]}
    assert rows["Studies"] == "1"
    assert rows["Last study"] == "2026-03-01"
    assert rows["Pending AI drafts"] == "0"
    assert data["source"] and data["as_of"]


def test_summary_for_empty_account(harness, ac):
    data = ac.get("/api/imaging/summary").json()["data"]
    rows = {x["label"]: x["value"] for x in data["rows"]}
    assert rows["Studies"] == "0" and rows["Last study"] == "—"


# ------------------------------------------------------------------ export
def test_study_export_is_deidentified_zip(harness, ac, ct_study):
    r = ac.get(f"/api/imaging/studies/{ct_study['id']}/export")
    assert r.status_code == 200
    assert r.content[:2] == b"PK"
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    names = zf.namelist()
    assert "manifest.json" in names
    assert any(n.startswith("dicom/") and n.endswith(".dcm") for n in names)
    manifest = json.loads(zf.read("manifest.json"))
    assert manifest["deidentified"] is True
    blob = b"".join(zf.read(n) for n in names if n.endswith(".dcm"))
    assert b"SYNTHETIC^PATIENT" not in blob
    assert b"SYN-CT" not in blob
    assert b"BALM Synthetic Hospital" not in blob


def test_export_is_owner_only_and_audited(harness, ac, ct_study):
    other = harness.login("member")
    assert other.get(f"/api/imaging/studies/{ct_study['id']}/export").status_code == 404
    ac.get(f"/api/imaging/studies/{ct_study['id']}/export")
    evs = audit_mod.for_subject(ac.user["id"], limit=100)
    assert any(e["action"] == "imaging.export" for e in evs)


def test_lane_export_hook_returns_files(harness, ac, ct_study):
    from balm.lanes.imaging import LANE
    from balm.core.web import RequestContext
    rc = RequestContext(None, settings=harness.settings, app=harness.app,
                        user=type("U", (), {"id": ac.user["id"], "email": "",
                                            "display_name": "", "role": "member"})())
    files = LANE.export(rc)
    assert "imaging/index.json" in files
    idx = json.loads(files["imaging/index.json"])
    assert len(idx) == 1 and idx[0]["series"][0]["modality"] == "CT"
    study_id = idx[0]["id"]
    assert f"imaging/{study_id}/study.json" in files


# ---- a deleted note or study leaves the timeline (so the swarm's record picker
# never offers a title with nothing behind it); the audit log keeps the history
def _imaging_events(ac):
    return [(e["kind"], e["ref_type"], e["title"])
            for e in timeline_mod.list(ac.user["id"], cards=["imaging"], limit=50)]


def test_a_deleted_note_takes_only_its_own_timeline_entry(harness, ac, ct_study):
    sid = ct_study["id"]
    long_note = "Synthetic note that runs well past sixty characters so its entry is cut with an ellipsis"
    ids = [ac.post(f"/api/imaging/studies/{sid}/notes", json={"text": text}).json()["data"]["id"]
           for text in ("Follow-up in six months", long_note, "Follow-up in six months")]
    notes = [t for k, _rt, t in _imaging_events(ac) if k == "note"]
    assert sorted(notes) == ["Imaging note added: Follow-up in six months",
                             "Imaging note added: Follow-up in six months",
                             "Imaging note added: " + long_note[:60] + "…"]
    assert ac.delete(f"/api/imaging/notes/{ids[1]}").status_code == 200
    notes = [t for k, _rt, t in _imaging_events(ac) if k == "note"]
    assert notes == ["Imaging note added: Follow-up in six months"] * 2, "the deleted note's words are gone"
    assert ac.delete(f"/api/imaging/notes/{ids[0]}").status_code == 200
    events = _imaging_events(ac)
    assert [t for k, _rt, t in events if k == "note"] == ["Imaging note added: Follow-up in six months"], \
        "two notes with the same words: one entry goes per note deleted"
    assert any(k == "study" for k, _rt, _t in events), "the study's own entry stays"
    actions = [r["action"] for r in audit_mod.for_subject(ac.user["id"], limit=100)]
    assert actions.count("imaging.note") == 3 and actions.count("imaging.note_delete") == 2


def test_a_deleted_study_leaves_the_timeline_with_its_notes_and_ai_drafts(harness, ac, ct_study):
    from balm.core import crypto
    from balm.lanes.imaging.engine import store as imaging_store
    sid = ct_study["id"]
    uid = ac.user["id"]
    ac.post(f"/api/imaging/studies/{sid}/notes", json={"text": "Synthetic note on the study"})
    draft = imaging_store.save_draft(uid, crypto.keyring.for_user(uid), sid,
                                     {"label": "aiDraft", "status": "ok", "findings": []}, "synthetic-vision")
    timeline_mod.emit(uid, card="imaging", kind="ai_draft", occurred_at="2026-03-01",
                      title="AI draft ready for review (0 findings)", ref_type="draft", ref_id=draft["id"])
    other = timeline_mod.emit(uid, card="imaging", kind="study", occurred_at="2026-03-02",
                              title="Another synthetic study", ref_type="study", ref_id="st_other")
    assert sorted({k for k, _rt, _t in _imaging_events(ac)}) == ["ai_draft", "note", "study"]
    assert ac.delete(f"/api/imaging/studies/{sid}").status_code == 200
    left = timeline_mod.list(uid, cards=["imaging"], limit=50)
    assert [str(e["id"]) for e in left] == [other], "only the other study's entry is left"
    actions = [r["action"] for r in audit_mod.for_subject(uid, limit=100)]
    assert "imaging.ingest" in actions and "imaging.study_delete" in actions, "the activity log keeps both"


# ---------------------------------------------------------------- real study sizes
def _tiny_series(n: int, study_uid: str, series_uid: str) -> list[tuple[str, bytes]]:
    """n one-slice files of one series (8 x 8 pixels each)."""
    import io as _io

    from pydicom import dcmread
    from pydicom.uid import generate_uid

    ds = dcmread(_io.BytesIO(synth.make_mr(slices=1, rows=8, cols=8, study_uid=study_uid,
                                           series_uid=series_uid)[0]))
    out = []
    for i in range(n):
        ds.SOPInstanceUID = generate_uid(prefix="2.25.6100.")
        ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        ds.InstanceNumber = i + 1
        buf = _io.BytesIO()
        ds.save_as(buf, enforce_file_format=True)
        out.append((f"series/IM{i:05d}", buf.getvalue()))
    return out


import pytest


@pytest.mark.parametrize("count", [358, 3000])
def test_a_zip_of_a_whole_study_goes_in_as_one_study(harness, ac, count):
    """358 pictures is the MRI that had to be split in two under the old limits
    (256 files a zip, 512 an upload); 3,000 is a routine CT."""
    from pydicom.uid import generate_uid

    files = _tiny_series(count, generate_uid(prefix="2.25.6000."), generate_uid(prefix="2.25.6050."))
    job, body = upload_files(ac, [("study.zip", synth.make_zip(files))], mime="application/zip")
    assert body["accepted"] == count and body["rejected"] == []
    assert job["status"] == "done" and job["result"]["ok"] == count
    assert job["result"]["errors"] == []
    (study,) = ac.get("/api/imaging/studies").json()["data"]["studies"]
    assert study["instance_count"] == count and study["frame_count"] == count
    assert study["series_count"] == 1


def test_the_per_upload_limit_is_the_zip_limit_and_its_refusal_says_what_to_do(harness, ac, monkeypatch):
    from balm.lanes.imaging import routes
    from balm.lanes.imaging.engine import zipsafe

    assert routes.MAX_FILES_PER_UPLOAD == zipsafe.MAX_ENTRIES == 5000
    monkeypatch.setattr(routes, "MAX_FILES_PER_UPLOAD", 3)
    one = synth.make_mr(slices=1, rows=8, cols=8)[0]
    z = synth.make_zip([(f"a{i}.dcm", one) for i in range(2)])
    r = ac.upload("/api/imaging/upload", [("file", ("a.zip", z, "application/zip")),
                                          ("file", ("b.zip", z, "application/zip"))])
    assert r.status_code == 400
    msg = r.json()["error"]["message"]
    assert msg.startswith("4 files is more than the per-upload limit of 3;")
    assert "in parts" in msg
    r = ac.upload("/api/imaging/upload", [("file", ("a.zip", z, "application/zip")),
                                          ("file", ("c.dcm", one, "application/dicom"))])
    assert r.status_code == 200 and r.json()["data"]["accepted"] == 3


def test_a_zip_over_the_entry_limit_is_rejected_by_name_and_the_rest_still_goes_in(harness, ac):
    import io as _io

    buf = _io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for i in range(5001):
            zf.writestr(f"disc/IM{i:05d}", b"x")
    one = synth.make_mr(slices=1, rows=8, cols=8)[0]
    job, body = upload_files(ac, [("whole-disc.zip", buf.getvalue()), ("loose.dcm", one)])
    assert body["accepted"] == 1
    (rej,) = body["rejected"]
    assert rej["name"] == "whole-disc.zip" and rej["code"] == "zip_too_many_entries"
    assert rej["message"].startswith("5001 files in this zip is more than the 5000 one zip can hold")
    assert "smaller zips" in rej["message"]
    assert job["result"]["ok"] == 1


def test_an_upload_that_unpacks_past_the_limit_is_refused_whole_and_says_what_to_do(harness, ac):
    """The total uncompressed size is the limit that bounds what an upload can
    cost. The harness allows 8 MB; this zip is small on the wire and 9 MB unpacked."""
    import random

    block = random.Random(11).randbytes(16384)    # compresses, but well under 200:1
    z = synth.make_zip([(f"part-{i}.dcm", block * 183) for i in range(3)])   # 3 x 3 MB
    assert len(z) < 1024 * 1024
    before = len(ac.get("/api/imaging/studies").json()["data"]["studies"])
    r = ac.upload("/api/imaging/upload", [("file", ("big.zip", z, "application/zip"))])
    assert r.status_code == 413
    err = r.json()["error"]
    assert err["code"] == "upload_too_large"
    assert err["message"].startswith("this upload unpacks to more than 8 MB")
    assert "in parts" in err["message"] and "one series folder at a time" in err["message"]
    assert len(ac.get("/api/imaging/studies").json()["data"]["studies"]) == before


def test_a_zip_inside_a_zip_is_not_opened_and_is_reported_as_not_a_scan(harness, ac):
    inner = synth.make_zip([("mr.dcm", synth.make_mr(slices=1)[0])])
    outer = synth.make_zip([("study/ct.dcm", synth.make_ct(slices=1)[0]), ("study/more.zip", inner)])
    job, body = upload_files(ac, [("disc.zip", outer)], mime="application/zip")
    assert body["accepted"] == 2
    assert job["result"]["ok"] == 1
    (err,) = job["result"]["errors"]
    assert err["name"] == "more.zip" and err["code"] == "not_dicom"
    studies = ac.get("/api/imaging/studies").json()["data"]["studies"]
    assert [s["modalities"] for s in studies] == [["CT"]], "the MR inside the inner zip was not taken in"


def test_a_mac_made_zip_is_taken_in_without_its_housekeeping_files(harness, ac):
    files = [("study/IM1", synth.make_mr(slices=1)[0]),
             ("__MACOSX/study/._IM1", b"\x00\x05\x16\x07 resource fork"),
             ("study/.DS_Store", b"\x00\x00\x00\x01Bud1")]
    job, body = upload_files(ac, [("mac.zip", synth.make_zip(files))], mime="application/zip")
    assert body["accepted"] == 1, "only the scan is taken from the zip"
    assert job["result"]["ok"] == 1 and job["result"]["errors"] == []


# ---------------------------------------- SECFIX-B2: security review H6
def test_the_ingest_audit_row_names_the_modality_with_a_fixed_word(harness, ac):
    """The modality is text read from the uploaded files; the audit row keeps
    one of a fixed set of words for it, never that text."""
    from balm.lanes.imaging import jobs
    assert jobs.audit_modality({"CT"}) == "CT"
    assert jobs.audit_modality({"CT", "MR"}) == "mixed"
    assert jobs.audit_modality({"Jane Doe 1960-01-02"}) == "other"
    assert jobs.audit_modality({"", None}) == jobs.audit_modality(set()) == "none"
    upload_files(ac, [("mr.dcm", synth.make_mr(slices=1)[0])])
    rows = [e for e in audit_mod.for_subject(ac.user["id"], limit=100)
            if e["action"] == "imaging.ingest"]
    assert rows and all(e["meta"]["modality"] == "MR" for e in rows)
