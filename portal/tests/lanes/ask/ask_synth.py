"""Ask lane test data and helpers (CONTRACT §11). Synthetic data only: every
person, clinic, value, date and note below is invented.

`seed` loads a dozen records through the other cards' own routes. `LANES` is
what the `harness` fixture (conftest.py) runs next to Ask, so retrieval is
exercised through the other cards' real export hooks. `fake_source` builds
the Swarm's content source over hand-made lane exports for the engine tests.

Kept in a module of its own name (not conftest.py) so the tests import the
same helpers whichever folders a pytest run is given.
"""
from __future__ import annotations

import json

from balm.lanes.ask import LANE
from balm.lanes.case import LANE as CASE
from balm.lanes.imaging import LANE as IMAGING
from balm.lanes.labs import LANE as LABS
from balm.lanes.meds import LANE as MEDS
from balm.lanes.records import LANE as RECORDS
from balm.lanes.swarm import LANE as SWARM
from balm.lanes.swarm.engine.sources import LaneContentSource
from balm.lanes.timeline import LANE as TIMELINE
from balm.lanes.visit import LANE as VISIT

LANES = [VISIT, RECORDS, LABS, MEDS, IMAGING, CASE, SWARM, TIMELINE, LANE]
TZ = {"X-BALM-TZ": "UTC"}
TODAY = "2026-11-10"


def data(response, status=None):
    """The data of a successful reply (any 2xx unless `status` is given)."""
    if status is None:
        assert 200 <= response.status_code < 300, response.text
    else:
        assert response.status_code == status, response.text
    return response.json()["data"]


def error(response, status):
    assert response.status_code == status, response.text
    return response.json()["error"]


# ------------------------------------------------------------ real records
def seed(ac) -> dict:
    """A dozen synthetic records through the other cards' own routes."""
    ids = {}
    ids["visit1"] = data(ac.post("/api/visit/visits", json={
        "visit_date": "2026-02-03", "facility": "Example Valley Clinic", "provider": "Dr. Sample Rivera",
        "reason": "numbness and tingling in the left hand for two weeks",
        "summary": "Numbness in the thumb and index finger, worse at night. Ankle splint advised. "
                   "Nerve conduction study ordered."}))["visit"]["id"]
    ids["visit2"] = data(ac.post("/api/visit/visits", json={
        "visit_date": "2026-06-18", "facility": "Example Valley Clinic", "provider": "Dr. Sample Rivera",
        "reason": "follow-up of left hand numbness",
        "summary": "Numbness unchanged. MRI of the left ankle requested. Fasting glucose 112 mg/dL discussed."}))["visit"]["id"]
    ids["visit3"] = data(ac.post("/api/visit/visits", json={
        "visit_date": "2025-11-20", "facility": "Sample Harbor Eye Center", "provider": "Dr. Test Okafor",
        "reason": "routine eye examination", "summary": "No change in prescription."}))["visit"]["id"]
    for key, body in (
        ("med1", {"name": "Metformin", "dose": "500 mg", "route": "oral",
                  "schedule": "1 tablet with the evening meal", "start_day": "2026-06-20"}),
        ("med2", {"name": "Lisinopril", "dose": "10 mg", "route": "oral", "schedule": "once daily",
                  "start_day": "2024-03-11"}),
        ("med3", {"name": "Gabapentin", "dose": "100 mg", "route": "oral", "schedule": "at bedtime",
                  "start_day": "2026-02-10"}),
    ):
        ids[key] = data(ac.post("/api/meds/meds", json=body))["med"]["id"]
    for key, body in (
        ("problem1", {"kind": "problem", "display": "Carpal tunnel syndrome, left", "status": "active",
                      "effective_dt": "2026-07-02", "source": "manual"}),
        ("problem2", {"kind": "problem", "display": "Essential hypertension", "status": "active",
                      "effective_dt": "2024-03-11", "source": "manual"}),
        ("allergy1", {"kind": "allergy", "display": "Penicillin (rash)", "status": "active",
                      "effective_dt": "2010-05-01", "source": "manual"}),
    ):
        ids[key] = data(ac.post("/api/records/items", json=body))["item"]["id"]
    for key, day, glucose, a1c in (("lab1", "2026-03-02", "104", "5.8"), ("lab2", "2026-09-08", "112", "6.1")):
        ids[key] = data(ac.post("/api/labs/manual", json={
            "collected_at": day, "panel": "Metabolic Panel",
            "rows": [{"name": "Glucose", "value": glucose, "unit": "mg/dL", "range": "70-99"},
                     {"name": "Hemoglobin A1c", "value": a1c, "unit": "%", "range": "4.0-5.6"}]}))["report_id"]
    case = data(ac.post("/api/case/cases", json={"title": "Left hand numbness", "condition": "hand numbness"}))["case"]
    ids["case"] = case["id"]
    data(ac.post(f"/api/case/cases/{case['id']}/notes", json={
        "body": "Splint helps at night. Typing for long periods makes the tingling worse."}))
    return ids


def script(h, sentences, missing=()):
    """Queue one model reply in the harness's fake AI: the answer's JSON."""
    h.fake_ai.add_script(json.dumps({"sentences": [{"text": t, "sources": list(s)} for t, s in sentences],
                                     "not_in_records": list(missing)}))


def ask(ac, question, thread_id=None, status=200):
    body = {"question": question}
    if thread_id:
        body["thread_id"] = thread_id
    response = ac.post("/api/ask/questions", json=body, headers=TZ)
    assert response.status_code == status, response.text
    return response.json()["data"] if status == 200 else response.json()["error"]


# ------------------------------------------------------------- fake lanes
class FakeLane:
    """A lane with nothing but an id and an export hook (ERRATA E1)."""

    def __init__(self, lane_id: str, files: dict | None = None, *, fails: bool = False, hook: bool = True):
        self.id = lane_id
        self._files = files or {}
        self._fails = fails
        if hook:
            self.export = self._export

    def _export(self, _ctx) -> dict:
        if self._fails:
            raise RuntimeError("synthetic export failure with a secret-looking detail")
        return {name: json.dumps(node).encode() if not isinstance(node, (bytes, str)) else node
                for name, node in self._files.items()}


def fake_source(*lanes) -> LaneContentSource:
    return LaneContentSource(list(lanes), lambda _card: None)


VISITS = [
    {"id": "v1", "visit_date": "2026-02-03", "facility": "Example Valley Clinic", "provider": "Dr. Sample Rivera",
     "provider_contact_id": None, "reason": "numbness and tingling in the left hand for two weeks",
     "summary": "Numbness in the thumb and index finger, worse at night. Ankle splint advised.",
     "created": "2026-02-03T10:00:00+00:00", "updated": "2026-02-03T10:00:00+00:00",
     "followups": [{"due": "2026-03-03", "done": False, "text": "Nerve conduction study"}]},
    {"id": "v2", "visit_date": "2026-06-18", "facility": "Example Valley Clinic", "provider": "Dr. Sample Rivera",
     "provider_contact_id": None, "reason": "follow-up of left hand numbness",
     "summary": "Numbness unchanged. MRI of the left ankle requested.",
     "created": "2026-06-18T10:00:00+00:00", "updated": "2026-06-18T10:00:00+00:00", "followups": []},
    {"id": "v3", "visit_date": "2025-11-20", "facility": "Sample Harbor Eye Center", "provider": "Dr. Test Okafor",
     "provider_contact_id": None, "reason": "routine eye examination", "summary": "No change in prescription.",
     "created": "2025-11-20T10:00:00+00:00", "updated": "2025-11-20T10:00:00+00:00", "followups": []},
]
MEDS_JSON = [
    {"id": "m1", "name": "Metformin", "code": None, "dose": "500 mg", "route": "oral",
     "schedule": "1 tablet with the evening meal", "prescriber_id": None, "notes": "", "active": True,
     "start_day": "2026-06-20", "end_day": None, "created_day": "2026-06-20", "updated_day": "2026-06-20"},
    {"id": "m2", "name": "Lisinopril", "code": None, "dose": "10 mg", "route": "oral", "schedule": "once daily",
     "prescriber_id": None, "notes": "", "active": True, "start_day": "2024-03-11", "end_day": None,
     "created_day": "2024-03-11", "updated_day": "2024-03-11"},
    {"id": "m3", "name": "Ibuprofen", "code": None, "dose": "400 mg", "route": "oral", "schedule": "as needed",
     "prescriber_id": None, "notes": "stopped after stomach upset", "active": False, "start_day": "2026-01-05",
     "end_day": "2026-02-01", "created_day": "2026-01-05", "updated_day": "2026-02-01"},
]
ITEMS = [
    {"id": "i1", "kind": "problem", "code": None, "code_system": None, "display": "Carpal tunnel syndrome, left",
     "status": "active", "effective_dt": "2026-07-02", "value": None, "source": "manual", "document_id": None,
     "entered_by": "u", "entered_by_name": "", "created": "2026-07-02T09:00:00+00:00", "updated": "2026-07-02T09:00:00+00:00"},
    {"id": "i2", "kind": "allergy", "code": None, "code_system": None, "display": "Penicillin (rash)",
     "status": "active", "effective_dt": "2010-05-01", "value": None, "source": "manual", "document_id": None,
     "entered_by": "u", "entered_by_name": "", "created": "2026-01-01T09:00:00+00:00", "updated": "2026-01-01T09:00:00+00:00"},
]
DOCUMENTS = [
    {"id": "d1", "doc_kind": "pdf", "mime": "application/pdf", "size": 1200, "sha256": "0" * 64,
     "received_at": "2026-10-05T12:00:00+00:00", "filename": "mri-report.pdf", "label": "MRI report, left ankle",
     "ocr_status": "done", "ocr_job_id": None, "entered_by_name": "",
     # as the Records card exports a document it has read
     "kind_of_document": "imaging report", "document_date": "2026-10-02", "read_by": "text layer",
     "text_parts": [
         {"document_id": "d1", "part": "1 of 2",
          "text": "MRI LEFT ANKLE WITH AND WITHOUT CONTRAST. Date of exam: 2026-10-02. Findings: a 9 mm lobulated "
                  "fluid-signal lesion at the volar ankle, most consistent with a ganglion cyst."},
         {"document_id": "d1", "part": "2 of 2",
          "text": "Mild flattening of the median nerve in the carpal tunnel. No fracture. Impression: volar "
                  "ganglion cyst, 9 mm."}],
     "entries_read": [{"entry": "problem", "answer": "rejected", "name": "REJECTED-PROPOSAL ganglion cyst",
                       "date": "2026-10-02", "detail": None, "words": "ganglion cyst", "found_by": "rules",
                       "made": None}]},
    {"id": "d2", "doc_kind": "image", "mime": "image/png", "size": 900, "sha256": "1" * 64,
     "received_at": "2026-04-01T12:00:00+00:00", "filename": "scan-0001.png", "label": "",
     "ocr_status": "none", "ocr_job_id": None, "entered_by_name": "",
     "not_read_because": "the picture holds no readable text"},
]
LABS_JSON = {
    "reports": [
        {"id": "r1", "kind": "manual", "status": "done", "created": "2026-03-02T08:00:00+00:00", "filename": None,
         "collected_at": "2026-03-02", "panel": "Metabolic Panel", "n_facts": 2, "notes": []},
        {"id": "r2", "kind": "manual", "status": "done", "created": "2026-09-08T08:00:00+00:00", "filename": None,
         "collected_at": "2026-09-08", "panel": "Metabolic Panel", "n_facts": 2, "notes": []},
    ],
    "facts": [
        {"fact_id": "f1", "report_id": "r1", "name": "Glucose", "value_raw": "104", "unit_raw": "mg/dL",
         "range_raw": "70-99", "flag": "H", "collected": "2026-03-02", "panel": "Metabolic Panel"},
        {"fact_id": "f2", "report_id": "r1", "name": "Hemoglobin A1c", "value_raw": "5.8", "unit_raw": "%",
         "range_raw": "4.0-5.6", "flag": "H", "collected": "2026-03-02", "panel": "Metabolic Panel"},
        {"fact_id": "f3", "report_id": "r2", "name": "Glucose", "value_raw": "112", "unit_raw": "mg/dL",
         "range_raw": "70-99", "flag": "H", "collected": "2026-09-08", "panel": "Metabolic Panel"},
        {"fact_id": "f4", "report_id": "r2", "name": "Hemoglobin A1c", "value_raw": "6.1", "unit_raw": "%",
         "range_raw": "4.0-5.6", "flag": "H", "collected": "2026-09-08", "panel": "Metabolic Panel",
         "needs_confirm": True},
    ],
}
STUDY = {
    "id": "s1", "study_uid": "2.25.1", "study_date": "2026-10-02", "modalities": ["MR"], "body_part": "ANKLE",
    "series_count": 6, "instance_count": 120, "frame_count": 120, "created": "2026-10-03T08:00:00+00:00",
    "desc": "MRI ANKLE LEFT W WO CONTRAST",
    "notes": [{"id": "n1", "text": "The radiologist told me by phone it is probably a cyst.",
               "created": "2026-10-06T08:00:00+00:00", "updated": "2026-10-06T08:00:00+00:00"}],
    "ai_drafts": [
        {"id": "a1", "status": "ok", "model": "synthetic", "reviewed": True, "created": "2026-10-04T08:00:00+00:00",
         "draft": {"findings": [{"region": "volar ankle", "finding": "a rounded fluid-bright lesion"}]}},
        {"id": "a2", "status": "ok", "model": "synthetic", "reviewed": False, "created": "2026-10-05T08:00:00+00:00",
         "draft": {"findings": [{"region": "dorsal ankle", "finding": "UNREVIEWED-MARKER a second lesion"}]}},
    ],
    "concordances": [{"id": "c1", "model": "synthetic", "created": "2026-10-07T08:00:00+00:00",
                      "result": {"agreements": [], "disagreements": [], "missed": [],
                                 "report_excerpt": "Impression: volar ganglion cyst, 9 mm. No fracture."}}],
}
CASES_JSON = {
    "cases": [{"id": "c1", "title": "Left hand numbness", "condition": "hand numbness", "halt_reason": "",
               "status": "active", "created_by": "u", "created": "2026-02-04T08:00:00+00:00",
               "updated": "2026-02-04T08:00:00+00:00"}],
    "steps": {"c1": [{"n": 1, "state": "done", "note": "Uploaded the clinic notes.", "updated": "2026-02-04T08:00:00+00:00"}]},
    "links": {"c1": []},
    "notes": {"c1": [{"id": "cn1", "case_id": "c1", "body": "Splint helps at night.", "on_sheet": False,
                      "created": "2026-02-20T08:00:00+00:00", "updated": "2026-02-20T08:00:00+00:00"}]},
}
SWARM_JSON = {"lane": "swarm", "kind": "released swarm runs", "count": 1, "runs": [
    {"id": "run1", "question": "What could explain the numbness in my left hand?", "created": "2026-10-10T08:00:00+00:00",
     "released_at": "2026-10-11T08:00:00+00:00", "records": [], "roster": [], "claims": [], "groups": [], "dropped": {},
     "synthesis": {"text": "The reviewers agreed the records point to compression of the median nerve at the ankle.",
                   "points": ["The MRI shows a 9 mm cyst."], "questions": ["Was a nerve conduction study done?"],
                   "gaps": ["The nerve conduction result is not on file."]}}]}


def full_source() -> LaneContentSource:
    """Every card Ask reads, as hand-made exports in the lanes' real shapes."""
    return fake_source(
        FakeLane("visit", {"visits.json": VISITS, "attachments.json": [], "followups.txt": b"text"}),
        FakeLane("records", {"items.json": ITEMS, "documents.json": DOCUMENTS, "items.fhir.json": {"entry": []}}),
        FakeLane("labs", {"labs.json": LABS_JSON, "labs-fhir-bundle.json": {"entry": []}}),
        FakeLane("meds", {"medications.json": MEDS_JSON, "adherence.csv": b"med_id,day,taken\n",
                          "interaction-check.txt": b"AI-WRITTEN-CHECK must never be read"}),
        FakeLane("imaging", {"imaging/s1/study.json": STUDY, "imaging/s1/notes.json": STUDY["notes"],
                             "imaging/index.json": [{"id": "s1"}]}),
        FakeLane("case", {"cases.json": CASES_JSON, "sheet-c1-v1.txt": b"SHEET TEXT"}),
        FakeLane("swarm", {"swarm.json": SWARM_JSON}),
    )
