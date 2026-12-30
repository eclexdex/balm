"""ERRATA E41 (platform): imaging lane fixes from the 2026-11-24 bug hunt.
Synthetic DICOM only; the harness is the lane's session harness (conftest)."""
from __future__ import annotations

import json
import threading
import time

import pytest

import imaging_synthetic as synth
from balm.lanes.imaging.engine import dicom
from imaging_conftest import upload_files, wait_job


# ------------------------------------------------ multiframe-first-look-oom
def test_first_looks_at_one_clip_open_the_file_one_at_a_time(harness, ac, us_study, monkeypatch):
    inst = us_study["series"][0]["instances"][0]
    assert inst["frames"] == 5
    guard, active, most, opened = threading.Lock(), [0], [0], [0]
    real = dicom.load_dataset

    def slow_open(data):   # each first look parses the whole file: count how many at once
        with guard:
            active[0] += 1
            opened[0] += 1
            most[0] = max(most[0], active[0])
        try:
            time.sleep(0.05)
            return real(data)
        finally:
            with guard:
                active[0] -= 1

    monkeypatch.setattr(dicom, "load_dataset", slow_open)
    codes, start = [], threading.Barrier(10)

    def look(f):   # a slider drag: two requests for every step
        start.wait()
        codes.append(ac.get(f"/api/imaging/frame/{inst['id']}?frame={f}").status_code)

    ts = [threading.Thread(target=look, args=(f,)) for f in list(range(5)) * 2]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    assert codes == [200] * 10
    assert most[0] == 1, "the whole file is opened by one request at a time"
    assert opened[0] == 5, "a request that waited found its frame cached"


# ------------------------------------------------ series-uid-crosses-studies
def _studies(ac):
    r = ac.get("/api/imaging/studies")
    assert r.status_code == 200, r.text
    return {s["id"]: s for s in r.json()["data"]["studies"]}


def _detail(ac, sid):
    r = ac.get(f"/api/imaging/studies/{sid}")
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _held(detail):
    return sum(len(s["instances"]) for s in detail["series"])


def test_two_studies_sharing_a_series_uid_keep_their_own_pictures(harness, ac):
    from pydicom.uid import generate_uid

    shared = "2.25.4242"   # a wrapping tool that writes one fixed Series UID
    mr = synth.make_mr(study_uid=generate_uid(prefix="2.25.7800."), series_uid=shared, slices=2)
    ct = synth.make_ct(study_uid=generate_uid(prefix="2.25.7900."), series_uid=shared, slices=3,
                       study_date="20260401")
    upload_files(ac, [(f"mr{i}.dcm", f) for i, f in enumerate(mr)])
    job, _ = upload_files(ac, [(f"ct{i}.dcm", f) for i, f in enumerate(ct)])
    assert job["result"]["ok"] == 3
    by_mod = {s["modalities"][0]: s for s in _studies(ac).values()}
    for mod, n in (("MR", 2), ("CT", 3)):
        st = by_mod[mod]
        d = _detail(ac, st["id"])
        assert (st["instance_count"], st["series_count"], _held(d)) == (n, 1, n), mod
    # deleting the MR study leaves every CT picture
    assert ac.delete(f"/api/imaging/studies/{by_mod['MR']['id']}").status_code == 200
    d = _detail(ac, by_mod["CT"]["id"])
    assert _held(d) == 3
    inst = d["series"][0]["instances"][0]["id"]
    assert ac.get(f"/api/imaging/frame/{inst}?frame=0").status_code == 200


def test_pictures_refiled_under_a_new_study_leave_the_old_study_counted_right(harness, ac):
    import io

    from pydicom import dcmread
    from pydicom.uid import generate_uid

    files = synth.make_ct(slices=3, study_date="20250101")
    upload_files(ac, [(f"a{i}.dcm", f) for i, f in enumerate(files)])
    old_id = next(iter(_studies(ac)))
    new_study, new_series = generate_uid(prefix="2.25.7700."), generate_uid(prefix="2.25.7701.")
    moved = []
    for f in files:   # a PACS re-filed the study: new study and series UIDs, the same pictures
        ds = dcmread(io.BytesIO(f))
        ds.StudyInstanceUID, ds.SeriesInstanceUID = new_study, new_series
        buf = io.BytesIO()
        ds.save_as(buf, enforce_file_format=True)
        moved.append(buf.getvalue())
    job, _ = upload_files(ac, [(f"b{i}.dcm", f) for i, f in enumerate(moved)])
    assert job["result"]["ok"] == 3
    listed = _studies(ac)
    new_id = next(s for s in listed if s != old_id)
    assert (listed[new_id]["instance_count"], _held(_detail(ac, new_id))) == (3, 3)
    old = _detail(ac, old_id)
    assert listed[old_id]["instance_count"] == 0 and listed[old_id]["series_count"] == 0
    assert old["series"] == [], "no series is left that holds no picture"


def test_a_series_stored_before_this_fix_still_takes_its_new_pictures(harness, ac):
    """Rows written before ERRATA E41 carry the series tag without the study:
    a new picture of the same series in the same study joins that series."""
    from balm.core import db as db_mod
    from balm.core.crypto import keyring
    from balm.lanes import atrest

    files = synth.make_ct(slices=2)
    upload_files(ac, [("a0.dcm", files[0])])
    con = db_mod.get_db()
    row = con.execute("SELECT id FROM imaging_series WHERE user_id=?", (ac.user["id"],)).fetchone()
    detail = _detail(ac, next(iter(_studies(ac))))
    key = atrest.index_key(con, keyring.for_user(ac.user["id"]), ac.user["id"], "imaging")
    with db_mod.tx(con):
        con.execute("UPDATE imaging_series SET uid_tag=? WHERE id=?",
                    (atrest.tag(key, "series_uid", detail["series"][0]["series_uid"]), row["id"]))
    upload_files(ac, [("a1.dcm", files[1])])
    st = next(iter(_studies(ac).values()))
    assert (st["series_count"], st["instance_count"]) == (1, 2)


# ------------------------------------------------ the report check (concordance)
V1 = {"abnormal": "yes", "where": "over the scaphoid", "features_sure": [
    {"feature": "A round bright area over the scaphoid.", "series": 1, "pictures": [1]}],
    "most_likely": "a ganglion cyst", "alternatives": [], "could_not_determine": [],
    "fixed": {"contents": "fluid-like", "leading_kind": "cyst-like"}}
ANKLE_REPORT = ("SYNTHETIC REPORT. Ankle radiograph, two views. FINDINGS: Small well-defined lucency in the "
                "scaphoid waist. IMPRESSION: Probable intraosseous ganglion.")


@pytest.fixture()
def one_read(harness):
    from balm.core import jobs as jobs_mod

    settings = jobs_mod._APP.state.settings
    before = settings.imaging_picture_reads
    object.__setattr__(settings, "imaging_picture_reads", 1)      # Settings is frozen
    yield
    object.__setattr__(settings, "imaging_picture_reads", before)


def _ankle(ac):
    job, _ = upload_files(ac, [("cr.dcm", synth.make_cr_monochrome1()[0])])
    assert job["status"] == "done", job
    return next(iter(_studies(ac)))


def _read(harness, ac, sid, *verdicts):
    harness.fake_ai.add_script("Looks like a ankle.", purpose="imaging_read_look")
    for v in verdicts:
        harness.fake_ai.add_script(v, purpose="imaging_read_verdict")
    r = ac.post(f"/api/imaging/studies/{sid}/ai-read")
    assert r.status_code == 200, r.text
    assert wait_job(ac, r.json()["data"]["job_id"], timeout=120)["status"] == "done"


def _check(harness, ac, sid, reply, report=ANKLE_REPORT):
    harness.fake_ai.add_script(reply if isinstance(reply, str) else json.dumps(reply),
                               purpose="imaging_concordance")
    return ac.post(f"/api/imaging/studies/{sid}/concordance", json={"report_text": report})


def test_report_check_shows_no_quote_that_is_not_in_its_text(harness, ac, one_read):
    sid = _ankle(ac)
    _read(harness, ac, sid, json.dumps(V1))
    r = _check(harness, ac, sid, {
        "agreements": [{"item": "fracture", "report_quote": "acute scaphoid fracture is excluded",
                        "draft_quote": "no fracture line is seen"},
                       {"item": "ganglion", "report_quote": "probable  intraosseous GANGLION",
                        "draft_quote": "a round bright area over the scaphoid"}],
        "disagreements": [],
        "missed": [{"item": "displacement", "report_quote": "8 mm displacement"},
                   {"item": "lucency", "report_quote": "Small well-defined lucency ... scaphoid waist"}]})
    assert r.status_code == 200, r.text
    res = r.json()["data"]
    stored = _detail(ac, sid)["concordances"][0]["result"]
    for got in (res, stored):
        invented, real = got["agreements"]
        assert "report_quote" not in invented and "draft_quote" not in invented
        assert invented["not_found"] == ["report_quote", "draft_quote"] and invented["item"] == "fracture"
        assert real["report_quote"] == "probable  intraosseous GANGLION" and "not_found" not in real
        assert real["draft_quote"] == "a round bright area over the scaphoid"
        gone, kept = got["missed"]
        assert "report_quote" not in gone and gone["not_found"] == ["report_quote"]
        assert kept["report_quote"].startswith("Small well-defined lucency") and "not_found" not in kept


def test_report_check_compares_with_the_newest_draft_that_has_a_verdict(harness, ac, one_read):
    sid = _ankle(ac)
    _read(harness, ac, sid, json.dumps(V1))
    time.sleep(1.1)   # drafts are ordered by a created time in whole seconds
    _read(harness, ac, sid, "I think it is a cyst.", "Still a cyst.")   # a verdict unreadable twice
    drafts = _detail(ac, sid)["ai_drafts"]
    assert [d["draft"]["status"] for d in drafts] == ["empty", "ok"]
    harness.fake_ai.calls.clear()
    r = _check(harness, ac, sid, {"agreements": [{"item": "ganglion", "report_quote": "Probable intraosseous ganglion",
                                                  "draft_quote": "a ganglion cyst"}], "disagreements": [], "missed": []})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["draft_id"] == drafts[1]["id"]
    call = [c for c in harness.fake_ai.calls if c.get("purpose") == "imaging_concordance"][0]
    sent = call["messages"][1]["content"]
    assert "A round bright area over the scaphoid." in sent.split("<<<DRAFT")[1]


def test_report_check_refuses_plainly_when_no_draft_has_a_verdict(harness, ac, one_read):
    sid = _ankle(ac)
    _read(harness, ac, sid, "I think it is a cyst.", "Still a cyst.")
    harness.fake_ai.calls.clear()
    r = _check(harness, ac, sid, {"agreements": [], "disagreements": [], "missed": [
        {"item": "ganglion", "report_quote": "Probable intraosseous ganglion"}]})
    assert r.status_code == 400
    assert "verdict" in r.json()["error"]["message"]
    assert not [c for c in harness.fake_ai.calls if c.get("purpose") == "imaging_concordance"]
    harness.fake_ai.script.clear()


# A read that gave its verdict and found nothing abnormal: status ok, nothing listed.
NORMAL = {"abnormal": "no", "where": "", "features_sure": [], "most_likely": "", "alternatives": [],
          "could_not_determine": [], "fixed": {}}
NORMAL_ABSENT = {**NORMAL, "features_sure": [{"feature": "No fracture is seen.", "series": 1, "pictures": [1]}]}
MISSED = {"agreements": [], "disagreements": [], "missed": [
    {"item": "ganglion", "report_quote": "Probable intraosseous ganglion"}]}


def _checked_against(harness):
    (call,) = [c for c in harness.fake_ai.calls if c.get("purpose") == "imaging_concordance"]
    return call["messages"][1]["content"].split("<<<DRAFT")[1]


@pytest.mark.parametrize("verdict", [NORMAL, NORMAL_ABSENT], ids=["normal", "normal-with-absent"])
def test_report_check_against_a_read_that_found_nothing_abnormal(harness, ac, one_read, verdict):
    sid = _ankle(ac)
    _read(harness, ac, sid, json.dumps(verdict))
    (draft,) = _detail(ac, sid)["ai_drafts"]
    assert draft["draft"]["status"] == "ok" and draft["draft"]["findings"] == []
    harness.fake_ai.calls.clear()
    r = _check(harness, ac, sid, MISSED)
    harness.fake_ai.script.clear()
    assert r.status_code == 200, r.text
    res = r.json()["data"]
    assert res["status"] == "ok" and res["draft_id"] == draft["id"]
    # the report's finding is listed as missed by the draft, as before ERRATA E41
    assert res["missed"] == [{"item": "ganglion", "report_quote": "Probable intraosseous ganglion"}]
    assert "scaphoid" not in _checked_against(harness)   # the model was shown a draft that lists nothing
    (stored,) = _detail(ac, sid)["concordances"]
    assert stored["result"]["missed"] == res["missed"]


def test_report_check_takes_the_newest_read_with_a_verdict_even_when_it_lists_nothing(harness, ac, one_read):
    sid = _ankle(ac)
    _read(harness, ac, sid, json.dumps(V1))
    time.sleep(1.1)   # drafts are ordered by a created time in whole seconds
    _read(harness, ac, sid, json.dumps(NORMAL))   # the newer read saw nothing abnormal
    drafts = _detail(ac, sid)["ai_drafts"]
    assert [(d["draft"]["status"], len(d["draft"]["findings"])) for d in drafts] == [("ok", 0), ("ok", 1)]
    harness.fake_ai.calls.clear()
    r = _check(harness, ac, sid, MISSED)
    harness.fake_ai.script.clear()
    assert r.status_code == 200, r.text
    assert r.json()["data"]["draft_id"] == drafts[0]["id"], "the newest read, not the older one that listed a finding"
    assert "A round bright area over the scaphoid." not in _checked_against(harness)


def test_report_check_against_an_earlier_kind_of_draft_that_said_normal(harness, ac):
    """A draft stored before the threaded read (ERRATA E19): status ok, normal, no findings."""
    from balm.core.crypto import keyring
    from balm.lanes.imaging.engine import store

    sid = _ankle(ac)
    saved = store.save_draft(ac.user["id"], keyring.for_user(ac.user["id"]), sid, {
        "version": 2, "label": "aiDraft", "status": "ok", "normal": True, "findings": [], "series": []},
        "synthetic-model")
    r = _check(harness, ac, sid, MISSED)
    harness.fake_ai.script.clear()
    assert r.status_code == 200, r.text
    assert r.json()["data"]["draft_id"] == saved["id"] and len(r.json()["data"]["missed"]) == 1


def test_an_unreadable_report_check_is_not_kept_or_put_on_the_timeline(harness, ac, one_read):
    from balm.core import timeline as timeline_mod

    sid = _ankle(ac)
    _read(harness, ac, sid, json.dumps(V1))
    r = _check(harness, ac, sid, "I compared them and they mostly agree.")
    assert r.status_code == 200 and r.json()["data"]["status"] == "parse_error"
    assert _detail(ac, sid)["concordances"] == []
    assert not [e for e in timeline_mod.list(ac.user["id"], cards=["imaging"], limit=50) if e["kind"] == "concordance"]
    r = _check(harness, ac, sid, {"agreements": [{"item": "ganglion", "report_quote": "Probable intraosseous ganglion",
                                                  "draft_quote": "a ganglion cyst"}], "disagreements": [], "missed": []})
    assert r.json()["data"]["status"] == "ok" and len(_detail(ac, sid)["concordances"]) == 1
    assert [e["kind"] for e in timeline_mod.list(ac.user["id"], cards=["imaging"], limit=50)].count("concordance") == 1


# ------------------------------------------------ odd-study-date-breaks-timeline
@pytest.mark.parametrize("raw,want", [
    ("20260301", "2026-03-01"), ("2026.03.01", "2026-03-01"), ("20260301120000.000", "2026-03-01"),
    ("20260301120000", "2026-03-01"), ("20260301-120000", "2026-03-01"), ("2026-03-01", "2026-03-01"),
    ("20260301120000.000+0100", "2026-03-01"), ("20261301", None), ("20260230", None), ("unknown", None),
    ("26.03.2026", None), ("2026030", None), ("   ", None)])
def test_a_study_date_is_a_real_day_or_undated(raw, want):
    import io

    import pydicom
    from pydicom.dataelem import DataElement

    ds = dicom.dcmread(io.BytesIO(synth.make_mr(slices=1)[0]))
    with pydicom.config.disable_value_validation():
        ds[0x00080020] = DataElement(0x00080020, "DA", raw)
    assert dicom.parse_meta(ds).study_date == want


def test_an_old_form_study_date_files_the_study_on_its_day(harness, ac):
    import io

    import pydicom
    from pydicom import dcmread
    from pydicom.dataelem import DataElement

    from balm.core import timeline as timeline_mod

    upload_files(ac, [("new.dcm", synth.make_ct(slices=1, study_date="20261120")[0])])
    ds = dcmread(io.BytesIO(synth.make_mr(slices=1)[0]))
    with pydicom.config.disable_value_validation():
        ds[0x00080020] = DataElement(0x00080020, "DA", "2026.03.01")
        buf = io.BytesIO()
        ds.save_as(buf, enforce_file_format=True)
    job, _ = upload_files(ac, [("dotted.dcm", buf.getvalue())])
    assert job["result"]["ok"] == 1
    listed = ac.get("/api/imaging/studies").json()["data"]["studies"]
    assert [s["study_date"] for s in listed] == ["2026-11-20", "2026-03-01"]
    days = sorted(e["occurred_at"][:10] for e in timeline_mod.list(ac.user["id"], cards=["imaging"], limit=20)
                  if e["kind"] == "study")
    assert days == ["2026-03-01", "2026-11-20"]   # real days: the Timeline orders and pages them


# ------------------------------------------------ damaged-zip-500
def _zip_two(method=None):
    import io
    import zipfile

    files = synth.make_ct(slices=2)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", method or zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("DICOM/IM0001", files[0])
        zf.writestr("DICOM/IM0002", files[1])
    return buf.getvalue()


def _damaged_deflate() -> bytes:
    import io
    import struct
    import zipfile

    z = bytearray(_zip_two())
    info = zipfile.ZipFile(io.BytesIO(bytes(z))).infolist()[0]
    n, m = struct.unpack("<HH", z[info.header_offset + 26:info.header_offset + 30])
    z[info.header_offset + 30 + n + m] = 0xFF      # first deflate block: BTYPE=11 (reserved)
    return bytes(z)


def test_a_damaged_zip_is_refused_in_plain_words():
    from balm.lanes.imaging.engine import zipsafe

    with pytest.raises(zipsafe.ZipRejected) as got:
        zipsafe.read_zip(_damaged_deflate())
    assert got.value.code == "zip_invalid"


def test_no_corruption_of_a_zip_escapes_as_an_unexpected_error():
    import random
    import zipfile

    from balm.lanes.imaging.engine import zipsafe

    rng = random.Random(11)
    for method in (zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
        base = _zip_two(method)
        for _ in range(300):
            z = bytearray(base)
            for _k in range(rng.randint(1, 3)):
                z[rng.randrange(len(z))] = rng.randrange(256)
            try:
                zipsafe.read_zip(bytes(z))
            except zipsafe.ZipRejected:
                pass


def test_upload_of_a_damaged_zip_beside_a_good_file(harness, ac):
    good = synth.make_mr(slices=1)[0]
    r = ac.upload("/api/imaging/upload", [("file", ("disc.zip", _damaged_deflate(), "application/zip")),
                                          ("file", ("good.dcm", good, "application/dicom"))])
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["accepted"] == 1 and [x["code"] for x in body["rejected"]] == ["zip_invalid"]
    assert wait_job(ac, body["job_id"])["result"]["ok"] == 1
