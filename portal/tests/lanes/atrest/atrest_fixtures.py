"""Helpers for the at-rest tests (security review H5). Synthetic data only.
(The pytest fixtures that use them are in conftest.py; this module has a name
of its own because every test directory has a `conftest`.)

`populate(h, ac)` gives one account something in every clinical field of the
lanes H5 covers, through the lanes' own routes, with a distinctive marker in
each: a made-up word in every name and text, an impossible-to-confuse date in
every clinical date, a long made-up number in every code and reference
number. The tests then look for those markers where they must not be (the raw
database file) and where they must be (what the person reads back, the
export).
"""
from __future__ import annotations

import importlib.util
import io
import sys
import time
from pathlib import Path

TESTS = Path(__file__).resolve().parents[2]


def load_by_path(rel: str, name: str):
    """A helper module from another test directory, by path."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, TESTS / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- markers
# Words: never part of any vocabulary BALM ships. Dates: far in the past, one
# per field. Numbers: long enough not to occur by chance in a few megabytes.
WORDS = {
    "visit.facility": "Zqxhfacility Clinic",
    "visit.provider": "Dr Zqxhprovider",
    "visit.reason": "zqxhreason check",
    "visit.summary": "zqxhsummary of the visit",
    "visit.followup": "zqxhfollowup call back",
    "visit.attachment_name": "zqxhattachment.txt",
    "visit.attachment_body": "zqxhattachmentbody",
    "meds.name": "Zqxhmedicine",
    "meds.dose": "zqxhdose 5 mg",
    "meds.schedule": "zqxhschedule mornings",
    "meds.notes": "zqxhmednotes with food",
    "records.display": "Zqxhcondition (synthetic)",
    "records.value": "zqxhvalue",
    "records.filename": "zqxhletter.txt",
    "records.text": "zqxhdocumenttext of a synthetic letter",
    "labs.unmapped_name": "Zqxhanalyte",
    "labs.panel": "Zqxhpanel",
    "imaging.study_desc": "ZQXHSTUDYDESC",
    "imaging.series_desc": "ZQXHSERIESDESC",
    "imaging.body_part": "ZQXHBODYPART",
    "imaging.note": "zqxhimagingnote about the phantom",
    "genomics.filename": "zqxhgenome.vcf",
    "genomics.rsid": "rsZQXH905",
    "genomics.rna_name": "zqxhexpression.tsv",
    "genomics.rna_sample": "zqxhsample",
    "trials.note": "zqxhtrialnote ask about this one",
    "watch.title": "Zqxhreminder quarterly panel",
    "watch.note": "zqxhwatchnote fasting",
    "watch.done_note": "zqxhdonenote went fine",
    "advocacy.what": "Zqxhrecord from the emergency room",
    "advocacy.holder": "Zqxhholder General Hospital",
    "advocacy.note": "zqxhadvocacynote they said they did one",
    "advocacy.request_note": "zqxhrequestnote spoke to the records office",
    "case.title": "Zqxhcase knee",
    "case.link_label": "zqxhlinklabel a paper",
    "insights.note": "ZqxhInsightsAnnotation trend note",
    # what a browser may claim an uploaded file is: free text from the client
    "upload.declared_type": "application/zqxhdeclared",
}
DATES = {
    "visit.visit_date": "1961-04-07",
    "visit.due": "1962-05-08",
    "meds.start_day": "1963-06-09",
    "meds.end_day": "1964-07-10",
    "meds.checkin": "1965-08-11",
    "records.effective_dt": "1966-09-12",
    "labs.collected": "1967-10-13",
    "imaging.study_date": "1968-11-14",
    "watch.anchor_date": "1969-12-15",
    "watch.done_date": "1970-01-16",
    "advocacy.record_date": "1971-02-17",
    "advocacy.sent_on": "1972-03-18",
    "advocacy.delivered_on": "1972-03-21",
    "advocacy.due_on": "1972-04-20",            # 30 days after it was delivered
    "advocacy.received_on": "1973-04-19",
    "advocacy.note_on": "1974-05-20",
}
# The four days of a lab series that makes Insights raise a flag, and the fifth.
HGB_DAYS = ["1975-06-01", "1975-07-02", "1975-08-03", "1975-09-04", "1975-10-05"]
NUMBERS = {
    "records.code": "987654321012345",          # SNOMED-shaped
    "meds.code": "76543219",                    # RxNorm-shaped
    "imaging.study_uid": "2.25.918273645546372819001",
    "imaging.series_uid": "2.25.918273645546372819002",
    "imaging.sop_uid": "2.25.918273645546372819003",
}
# A saved paper's id (sealed in the Library card and in the timeline). A saved
# trial's number is also a row of the public catalog, so that one is not looked
# for as bytes: the tests check the timeline's copy of it, which is sealed.
PAPER_ID = "pubmed:91827364"
# What a case link points at when the person types a reference in.
CASE_REF = "zqxh.paper:55667788"
SENDER = {"full_name": "Sam Q. Example", "date_of_birth": "1970-01-02",
          "address": "9 Test Lane\nExampletown, ST 00000", "phone": "555-0100",
          "email": "sam@example.test", "record_number": ""}
# The key of a known lab test: the plain column used to hold exactly this.
LAB_GROUP = "glu_serum"
TRIAL = {"nct_id": "NCT09090909", "title": "Synthetic catalog trial (public reference row)",
         "status": "RECRUITING", "phase": "PHASE2", "conditions": "Synthetic condition"}


def all_markers() -> dict:
    """{name: bytes} of everything that must not be readable in the database."""
    out = {k: v.encode() for k, v in {**WORDS, **DATES, **NUMBERS}.items()}
    out["labs.group"] = LAB_GROUP.encode()
    out["imaging.study_date_dicom"] = DATES["imaging.study_date"].replace("-", "").encode()
    out["library.paper_id"] = PAPER_ID.encode()
    out["case.link_ref"] = CASE_REF.encode()
    for n, day in enumerate(HGB_DAYS):
        out[f"insights.series_day_{n}"] = day.encode()
    return out


def _ok(r, code=(200, 201)):
    assert r.status_code in code, f"{r.request.method} {r.request.url}: {r.status_code} {r.text[:300]}"
    return r.json()["data"]


def _wait(ac, url: str, pick=lambda d: d, timeout: float = 60.0, must_succeed: bool = True) -> dict:
    t0 = time.time()
    while time.time() - t0 < timeout:
        job = pick(_ok(ac.get(url)))
        if job["status"] in ("done", "failed"):
            assert job["status"] == "done" or not must_succeed, job
            return job
        time.sleep(0.05)
    raise AssertionError(f"job at {url} did not finish")


def marker_dicom() -> bytes:
    """One synthetic CT picture carrying the imaging markers."""
    import pydicom

    synth = load_by_path("lanes/imaging/imaging_synthetic.py", "atrest_imaging_synthetic")
    data = synth.make_ct(study_uid=NUMBERS["imaging.study_uid"],
                         series_uid=NUMBERS["imaging.series_uid"], slices=1,
                         study_date=DATES["imaging.study_date"].replace("-", ""))[0]
    ds = pydicom.dcmread(io.BytesIO(data), force=True)
    ds.SOPInstanceUID = NUMBERS["imaging.sop_uid"]
    ds.file_meta.MediaStorageSOPInstanceUID = NUMBERS["imaging.sop_uid"]
    ds.BodyPartExamined = WORDS["imaging.body_part"]
    ds.StudyDescription = WORDS["imaging.study_desc"]
    ds.SeriesDescription = WORDS["imaging.series_desc"]
    out = io.BytesIO()
    ds.save_as(out, enforce_file_format=True)
    return out.getvalue()


VCF = ("##fileformat=VCFv4.2\n"
       "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tSYNTH\n"
       f"12\t25245347\t{WORDS['genomics.rsid']}\tC\tT\t99\tPASS\t.\tGT\t0/1\n")


MATRIX = ("gene\tzqxhsampleA\tzqxhsampleB\tzqxhsampleC\tzqxhsampleD\n"
          "G1\t10\t12\t2\t3\nG2\t5\t4\t40\t44\nG3\t8\t8\t8\t8\n")


def populate(h, ac) -> dict:
    """Fill every covered lane for one account; returns the ids made."""
    from datetime import datetime, timezone

    ids: dict = {"today": datetime.now(timezone.utc).strftime("%Y-%m-%d")}
    # ---- Visits
    visit = _ok(ac.post("/api/visit/visits", json={
        "visit_date": DATES["visit.visit_date"], "facility": WORDS["visit.facility"],
        "provider": WORDS["visit.provider"], "reason": WORDS["visit.reason"],
        "summary": WORDS["visit.summary"]}))["visit"]
    ids["visit"] = visit["id"]
    ids["followup"] = _ok(ac.post(f"/api/visit/visits/{visit['id']}/followups", json={
        "text": WORDS["visit.followup"], "due": DATES["visit.due"]}))["followup"]["id"]
    _ok(ac.upload(f"/api/visit/visits/{visit['id']}/attachments", files=[(
        "file", (WORDS["visit.attachment_name"], WORDS["visit.attachment_body"].encode(),
                 "text/plain"))]))
    # ---- Medications (stopped, so it has an end day; one "taken" mark)
    med = _ok(ac.post("/api/meds/meds", json={
        "name": WORDS["meds.name"], "code": NUMBERS["meds.code"], "dose": WORDS["meds.dose"],
        "route": "oral", "schedule": WORDS["meds.schedule"], "notes": WORDS["meds.notes"],
        "start_day": DATES["meds.start_day"], "end_day": DATES["meds.end_day"]}))["med"]
    ids["med"] = med["id"]
    _ok(ac.post(f"/api/meds/meds/{med['id']}/checkin", json={"day": DATES["meds.checkin"]}))
    # (and one for today, so the export is seen to carry old and new marks alike)
    _ok(ac.post(f"/api/meds/meds/{med['id']}/checkin", json={"day": ids["today"]}))
    # ---- Records: an entry with a code, a status and a date; a document
    item = _ok(ac.post("/api/records/items", json={
        "kind": "problem", "code": NUMBERS["records.code"], "code_system": "snomed",
        "display": WORDS["records.display"], "status": "remission",
        "effective_dt": DATES["records.effective_dt"],
        "value": {"note": WORDS["records.value"]}, "source": "manual"}))["item"]
    ids["item"] = item["id"]
    docs = _ok(ac.upload("/api/records/documents", [(
        "file", (WORDS["records.filename"], WORDS["records.text"].encode(), "text/plain"))]))
    ids["document"] = docs[0]["document"]["id"]
    # ---- Labs: a known test (flagged high) and an unknown one
    ids["report"] = _ok(ac.post("/api/labs/manual", json={
        "collected_at": DATES["labs.collected"], "panel": WORDS["labs.panel"],
        "rows": [{"name": "Glucose", "value": "102", "unit": "mg/dL", "range": "70-99"},
                 {"name": WORDS["labs.unmapped_name"], "value": "42", "unit": "mg/dL"}]}))["report_id"]
    # (and an uploaded table, whose type the browser declares as it likes)
    up = _ok(ac.upload("/api/labs/upload", files=[(
        "files", ("zqxhtable.csv", b"test,value,unit\nGlucose,101,mg/dL\n",
                  WORDS["upload.declared_type"]))]))
    ids["labs_blob"] = up[0]["blob_id"]
    _wait(ac, f"/api/labs/jobs/{up[0]['job_id']}", must_succeed=False)
    # ---- Imaging: one picture, one note
    up = _ok(ac.upload("/api/imaging/upload", [("file", ("zqxh.dcm", marker_dicom(),
                                                          "application/dicom"))]))
    if up.get("job_id"):
        _wait(ac, f"/api/imaging/jobs/{up['job_id']}")
    study = _ok(ac.get("/api/imaging/studies"))["studies"][0]
    ids["study"] = study["id"]
    _ok(ac.post(f"/api/imaging/studies/{study['id']}/notes", json={"text": WORDS["imaging.note"]}))
    # ---- Genomics: one small VCF
    files = _ok(ac.upload("/api/genomics/upload", files=[(
        "file", (WORDS["genomics.filename"], io.BytesIO(VCF.encode()),
                 WORDS["upload.declared_type"]))]))["files"]
    _wait(ac, f"/api/genomics/jobs/{files[0]['job_id']}", pick=lambda d: d["job"])
    ids["genomics_file"] = files[0]["file_id"]
    rna = _ok(ac.upload("/api/genomics/rna/upload", files=[(
        "file", (WORDS["genomics.rna_name"], io.BytesIO(MATRIX.encode()), "text/plain"))]))
    ids["rna_set"] = rna["set_id"]
    _ok(ac.post("/api/genomics/rna/compare", json={
        "dataset_id": rna["set_id"], "group_a": ["zqxhsampleA", "zqxhsampleB"],
        "group_b": ["zqxhsampleC", "zqxhsampleD"]}))
    # ---- Trials: the catalog is public (an admin loads it); what a member saves is not
    admin = h.login("admin")
    _ok(admin.post("/api/trials/catalog", json={"trials": [TRIAL], "source": "synthetic"}))
    ids["saved"] = _ok(ac.post("/api/trials/saved", json={
        "nct_id": TRIAL["nct_id"], "note": WORDS["trials.note"]}))["saved"]["id"]
    # ---- Library: one saved paper (its timeline entry points at the paper's id)
    ids["paper"] = _ok(ac.post("/api/library/items", json={
        "doc_id": PAPER_ID, "title": "Synthetic study", "journal": "Journal of Tests", "year": 2026,
        "authors": "Ada Synthetic", "tags": [], "snippet": "synthetic", "score": 0.9}))["item"]["id"]
    # ---- Watch: a reminder, done once, then snoozed
    item = _ok(ac.post("/api/watch/items", json={
        "title": WORDS["watch.title"], "category": "lab", "cadence_n": 3, "cadence_unit": "m",
        "anchor_date": DATES["watch.anchor_date"], "artifact_ref": None,
        "note": WORDS["watch.note"]}))["item"]
    ids["watch_item"] = item["id"]
    ids["watch_event"] = _ok(ac.post(f"/api/watch/items/{item['id']}/done", json={
        "done_date": DATES["watch.done_date"], "note": WORDS["watch.done_note"]}))["event"]["id"]
    _ok(ac.post(f"/api/watch/items/{item['id']}/snooze", json={"days": 7}))
    # ---- Advocacy: a missing record, asked for, sent, noted, received
    gap = _ok(ac.post("/api/advocacy/gaps", json={
        "what": WORDS["advocacy.what"], "holder": WORDS["advocacy.holder"],
        "date": DATES["advocacy.record_date"], "note": WORDS["advocacy.note"]}))["gap"]
    ids["gap"], ids["gap_key"] = gap["id"], gap["key"]
    req = _ok(ac.post("/api/advocacy/requests", json={
        "kind": "access", "holder": {"name": WORDS["advocacy.holder"], "address": "1 Synthetic Way"},
        "item_ids": [gap["id"]]}))["request"]
    ids["request"] = req["id"]
    _ok(ac.post(f"/api/advocacy/requests/{req['id']}/letters",
                json={"kind": "request", "sender": SENDER}))
    _ok(ac.post(f"/api/advocacy/requests/{req['id']}/sent", json={
        "sent_on": DATES["advocacy.sent_on"], "sent_how": "certified_mail",
        "delivered_on": DATES["advocacy.delivered_on"]}))
    _ok(ac.post(f"/api/advocacy/requests/{req['id']}/notes", json={
        "text": WORDS["advocacy.request_note"], "on": DATES["advocacy.note_on"]}))
    _ok(ac.post(f"/api/advocacy/requests/{req['id']}/items/{gap['id']}/received",
                json={"received_on": DATES["advocacy.received_on"]}))
    # ---- Insights: a lab series that raises a flag, a run, an AI note on it
    for day, value in zip(HGB_DAYS, (13.5, 13.6, 13.4, 13.5, 17.9)):
        _ok(ac.post("/api/labs/manual", json={"collected_at": day, "rows": [{
            "name": "Hemoglobin", "value": str(value), "unit": "g/dL", "range": "13.0-17.0"}]}))
    ids["insights_run"] = _ok(ac.post("/api/insights/run", json={}))["run"]["id"]
    h.fake_ai.add_script(WORDS["insights.note"])
    ids["insights_explain"] = _ok(ac.post("/api/insights/explain", json={"group": "hgb"}))["explain"]["id"]
    ids["input_hash"] = _ok(ac.get("/api/insights/overview"))["current_input_hash"]
    # ---- Cases: a case with a link whose reference the person typed in
    case = _ok(ac.post("/api/case/cases", json={"title": WORDS["case.title"],
                                                "condition": "synthetic"}))["case"]
    ids["case"] = case["id"]
    ids["case_link"] = _ok(ac.post(f"/api/case/cases/{case['id']}/links", json={
        "step_n": 6, "kind": "library", "ref_id": CASE_REF,
        "label": WORDS["case.link_label"]}))["link"]["id"]
    return ids


def raw_database(harness) -> dict:
    """{file name: bytes} of the database file and its write-ahead files, as
    they are on disk right now (nothing is checkpointed first)."""
    data_dir = Path(harness.settings.data_dir)
    return {p.name: p.read_bytes() for p in sorted(data_dir.glob("balm.db*"))}
