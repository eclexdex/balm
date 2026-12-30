"""ERRATA E41, records: what Records reads from a document, and how its
answers are kept (fix round of the 24 November bug hunt).

Each test fails on the release it replaces (a2a8009). Most store an invented
document through POST /api/records/documents, read it through
POST /api/records/documents/{id}/read (rules only, or with the harness's
scripted FakeAI as the model), and read the queue back through
GET /api/records/proposals; some confirm an entry and look at what was kept.
Every name, date and number below is invented.
"""
from __future__ import annotations

import hashlib
import io
import json
import threading
import time
import zipfile

import pytest

from balm.core import db as db_mod
from balm.core import docread as D
from balm.lanes.records import LANE as RECORDS
from balm.lanes.records import engine, reader
from balm.lanes.records import understand as U
from balm.lanes.visit import LANE as VISIT
from balm.testing import make_harness

DOCS = "/api/records/documents"


@pytest.fixture()
def h():
    from balm.lanes.labs import LANE as LABS

    harness = make_harness(lanes=[RECORDS, VISIT, LABS])  # the cards a visit or a lab hand-off needs
    yield harness
    harness.close()


@pytest.fixture()
def member(h):
    h.fake_ai.script.clear()
    return h.login("member")


def data(r):
    assert r.status_code == 200, r.text
    return r.json()["data"]


def wait(ac, path: str) -> dict:
    for _ in range(3000):
        job = data(ac.get(path))
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(0.02)
    raise AssertionError("the job never finished")


def settle(ac) -> None:
    """Wait for the text read at storing (it runs in the background)."""
    for _ in range(3000):
        if all(d["read_state"] != "reading" for d in data(ac.get(DOCS))["documents"]):
            return
        time.sleep(0.02)
    raise AssertionError("the text read at storing never finished")


def store(ac, name: str, payload, mime: str = "text/plain") -> str:
    body = payload.encode("utf-8") if isinstance(payload, str) else payload
    (out,) = data(ac.upload(DOCS, [("file", (name, body, mime))]))
    return out["document"]["id"]


def read(ac, did: str, body: dict | None = None) -> dict:
    asked = data(ac.post(f"{DOCS}/{did}/read", json=body or {}))
    job = wait(ac, f"/api/records/jobs/{asked['job_id']}")
    assert job["status"] == "done", job
    return job["result"]


def queue(ac, did: str) -> list[dict]:
    return data(ac.get("/api/records/proposals", params={"document_id": did, "status": "all"}))["proposals"]


def read_doc(ac, name: str, payload, mime: str = "text/plain", body: dict | None = None):
    did = store(ac, name, payload, mime)
    return read(ac, did, body), queue(ac, did)


def reply(*entries, kind="visit_note", day=None) -> str:
    return json.dumps({"kind": kind, "date": day, "entries": [
        {"type": t, "name": n, "status": s, "date": d, "detail": "", "quote": q} for t, n, s, d, q in entries]})


def confirm(ac, p: dict, body: dict | None = None) -> dict:
    return data(ac.post(f"/api/records/proposals/{p['id']}/confirm", json=body or {}))


def meds(props: list[dict]) -> dict:
    """name -> status of each medicine (a queue's entries, or rule_proposals' own)."""
    return {p["display"]: p.get("item_status", p.get("status")) for p in props if p["kind"] == "medication"}


# ------------------------------------------------------------------ 1. a stop the model reads wins the merge
PLAN_STOP = """Synthetic Valley Family Clinic
Office Visit Note
Date of Service: 11/16/2026

Current Medications:
- Ibuprofen 400 mg tablet, as needed for knee pain
- Lisinopril 20 mg tablet, once daily

Plan:
Stop ibuprofen because of kidney risk.
"""


def test_a_medicine_the_plan_stops_is_offered_stopped_with_the_plans_words(h, member):
    h.fake_ai.add_script(reply(("medication", "Ibuprofen 400 mg tablet", "stopped", "2026-11-16",
                                "Stop ibuprofen because of kidney risk.")), purpose=U.PURPOSE)
    result, props = read_doc(member, "plan-stop.txt", PLAN_STOP)
    assert result["model"]["status"] == "ok" and result["model"]["entries"] == 1, result["model"]
    (ibu,) = [p for p in props if "ibuprofen" in p["display"].lower()]
    assert (ibu["display"], ibu["item_status"], ibu["source"]) == ("Ibuprofen 400 mg tablet", "stopped", "model")
    assert ibu["quote"] == "Stop ibuprofen because of kidney risk."
    assert ibu["effective_dt"] is None, "the day a medicine is stopped is never its start day"
    assert meds(props)["Lisinopril 20 mg tablet"] == "active"
    item = confirm(member, ibu)["item"]
    assert (item["display"], item["status"]) == ("Ibuprofen 400 mg tablet", "stopped")


def test_the_merge_takes_a_later_status_only_for_one_clear_match():
    rule = U._proposal("medication", "Ibuprofen 400 mg tablet", "- Ibuprofen 400 mg tablet, as needed",
                       status="active", value={"directions": "as needed"})
    stop = U._proposal("medication", "Ibuprofen", "Stop ibuprofen.", status="stopped", effective_dt="2026-11-16",
                       source="model")
    again = U._proposal("medication", "Ibuprofen 400 mg tablet", "- Ibuprofen 400 mg tablet", status="active",
                        source="model")
    (one,) = U.dedupe([rule, stop, again])
    assert (one["status"], one["quote"], one["source"], one["effective_dt"], one["value"]) == (
        "stopped", "Stop ibuprofen.", "model", None, {"directions": "as needed"})
    # two strengths of one medicine: a bare name matches both and changes neither
    ten = U._proposal("medication", "Lisinopril 10 mg", "a", status="stopped")
    twenty = U._proposal("medication", "Lisinopril 20 mg", "b", status="active")
    bare = U._proposal("medication", "Lisinopril", "c", status="on-hold", source="model")
    assert [(p["display"], p["status"]) for p in U.dedupe([ten, twenty, bare])] == [
        ("Lisinopril 10 mg", "stopped"), ("Lisinopril 20 mg", "active")]


# ------------------------------------------------------------------ 2. a heading BALM does not know ends a section
TO_STOP = """Synthetic Lakeside Hospital
Discharge Summary
Admission Date: 09/14/2026
Discharge Date: 09/17/2026

Discharge Medications:
- Lisinopril 10 mg tablet, once daily
Medications to stop:
- Hydrochlorothiazide 25 mg tablet, once daily
- Lorazepam 0.5 mg tablet, at bedtime
"""

AT_HOME = """Synthetic Lakeside Hospital
Instructions for going home
Date of discharge: 09/17/2026

Diagnosis: Community-acquired pneumonia, right lower lobe

Medicines to take at home:
- Amoxicillin-clavulanate 875 mg tablet, twice daily for 5 more days
- Albuterol 90 mcg inhaler, 2 puffs every 6 hours as needed
"""

AVS_LISTS = """Synthetic Harbor Primary Care
After Visit Summary
Date of visit: 11/10/2026

STOP taking these medications:
- Aspirin 81 mg tablet, once daily
START taking these medications:
- Apixaban 5 mg tablet, twice daily
Medication changes:
- Metoprolol succinate 50 mg tablet, once daily
Hold these medications:
- Metformin 500 mg tablet, twice daily
"""


def test_a_stop_list_under_another_list_is_read_as_stopped(h, member):
    _r, props = read_doc(member, "to-stop.txt", TO_STOP, body={"ai": False})
    assert meds(props) == {"Lisinopril 10 mg tablet": "active", "Hydrochlorothiazide 25 mg tablet": "stopped",
                           "Lorazepam 0.5 mg tablet": "stopped"}
    wheres = {p["display"]: p["where"] for p in props if p["kind"] == "medication"}
    assert wheres["Lorazepam 0.5 mg tablet"] == "the Medications to stop section"


def test_medicines_under_an_unknown_heading_are_not_filed_under_the_diagnosis(h, member):
    _r, props = read_doc(member, "at-home.txt", AT_HOME, body={"ai": False})
    assert [p["display"] for p in props if p["kind"] == "problem"] == [
        "Community-acquired pneumonia, right lower lobe"]
    assert meds(props) == {"Amoxicillin-clavulanate 875 mg tablet": "active", "Albuterol 90 mcg inhaler": "active"}


def test_start_after_stop_is_current_and_an_unknown_list_is_not_read_as_the_one_above():
    got = meds(U.rule_proposals(AVS_LISTS, "visit_note"))
    assert got == {"Aspirin 81 mg tablet": "stopped", "Apixaban 5 mg tablet": "active",
                   "Metformin 500 mg tablet": "on-hold"}, "the 'Medication changes' lines are no one's"
    assert [s["name"] for s in U.split_sections(AVS_LISTS)][-3:] == ["medications", "unknown", "held_medications"]


# ------------------------------------------------------------------ 3. a stop word in the directions is not a stop
AVS = b"""<!doctype html><html><head><title>After Visit Summary (synthetic)</title></head><body>
<h1>Synthetic Harbor Primary Care</h1><p>Date of visit: 11/10/2026</p>
<h2>Your medicines</h2><ul>
<li>Clopidogrel 75 mg tablet, once daily. Do not stop taking it unless your heart doctor tells you to.</li>
<li>Amoxicillin 500 mg capsule, three times daily until the course is completed.</li>
<li>Lamotrigine 25 mg tablet, once daily. Stop taking it and call us if you get a rash.</li>
<li>Aspirin 81 mg tablet, once daily.</li>
<li>Naproxen 250 mg tablet - stopped</li></ul></body></html>"""

CELL_TABLE = b"""<!doctype html><html><head><title>My medication list</title></head><body>
<h1>Synthetic Patient Portal: my medication list</h1>
<table><tr><th>Medication</th><th>Strength</th><th>Directions</th><th>Comments</th></tr>
<tr><td>Montelukast</td><td>10 mg</td><td>1 tablet at bedtime</td><td>Not to be stopped before the spring</td></tr>
<tr><td>Losartan</td><td>50 mg</td><td>1 tablet once daily</td><td>Stopped 03/2026</td></tr></table></body></html>"""


def test_instructions_that_name_stopping_leave_a_medicine_current(h, member):
    _r, props = read_doc(member, "avs.html", AVS, "text/html", body={"ai": False})
    assert meds(props) == {"Clopidogrel 75 mg tablet": "active", "Amoxicillin 500 mg capsule": "active",
                           "Lamotrigine 25 mg tablet": "active", "Aspirin 81 mg tablet": "active",
                           "Naproxen 250 mg tablet": "stopped"}
    h.fake_ai.add_script(reply(("medication", "Clopidogrel 75 mg tablet", "active", None,
                                "Clopidogrel 75 mg tablet, once daily.")), purpose=U.PURPOSE)
    _r2, props2 = read_doc(member, "avs-2.html", AVS, "text/html")
    (clop,) = [p for p in props2 if p["display"].startswith("Clopidogrel")]
    assert confirm(member, clop)["item"]["status"] == "active"
    _r3, props3 = read_doc(member, "portal.html", CELL_TABLE, "text/html", body={"ai": False})
    assert meds(props3) == {"Montelukast 10 mg": "active", "Losartan 50 mg": "stopped"}


# ------------------------------------------------------------------ 4. a medicine table's stop date and dose rows
MED_TABLE = b"""Medication name,Dose,Route,Frequency,Start date,Stop date
Lisinopril,10 mg,Oral,Once daily,2025-01-06,2026-03-02
Lisinopril,20 mg,Oral,Once daily,2026-03-02,
Metformin,500 mg,Oral,Twice daily with meals,2024-05-14,
Simvastatin,20 mg,Oral,At bedtime,2023-02-01,2025-12-15
"""


def test_a_medicine_table_reads_its_stop_date_and_keeps_each_dose_row(h, member):
    _r, props = read_doc(member, "medications-export.csv", MED_TABLE, "text/csv", body={"ai": False})
    rows = sorted((p["display"], p["item_status"], p["effective_dt"]) for p in props if p["kind"] == "medication")
    assert rows == [("Lisinopril 10 mg", "stopped", "2025-01-06"), ("Lisinopril 20 mg", "active", "2026-03-02"),
                    ("Metformin 500 mg", "active", "2024-05-14"), ("Simvastatin 20 mg", "stopped", "2023-02-01")]
    # the model reading every row right agrees with the rules: one entry for each row
    h.fake_ai.add_script(reply(("medication", "Lisinopril 10 mg", "stopped", "2025-01-06",
                                "Lisinopril\t10 mg\tOral\tOnce daily\t2025-01-06\t2026-03-02"),
                               ("medication", "Lisinopril 20 mg", "active", "2026-03-02",
                                "Lisinopril\t20 mg\tOral\tOnce daily\t2026-03-02"), kind="medication_list"),
                         purpose=U.PURPOSE)
    _r2, props2 = read_doc(member, "medications-export-2.csv", MED_TABLE, "text/csv")
    assert sorted((p["display"], p["item_status"]) for p in props2 if p["display"].startswith("Lisinopril")) == [
        ("Lisinopril 10 mg", "stopped"), ("Lisinopril 20 mg", "active")]
    twenty = next(p for p in props if p["display"] == "Lisinopril 20 mg")
    item = confirm(member, twenty)["item"]
    assert (item["display"], item["status"], item["effective_dt"]) == ("Lisinopril 20 mg", "active", "2026-03-02")


# ------------------------------------------------------------------ 5. an entry corrected before it was added
NOTE = """Synthetic Family Clinic
Office Visit Note
Patient: Test Member One
Date of Service: 03/04/2026

Chief Complaint: Cough for three weeks.

Current Medications:
- Lisinopril 10 mg tablet, once daily

Assessment:
1. Acute bronchitis
"""


def test_an_entry_changed_before_it_was_added_is_not_offered_again(h, member):
    did = store(member, "visit.txt", NOTE)
    settle(member)
    read(member, did, {"ai": False})
    props = queue(member, did)
    med = next(p for p in props if p["kind"] == "medication")
    visit = next(p for p in props if p["kind"] == "visit")
    confirm(member, med, {"display": "Lisinopril"})
    confirm(member, visit, {"effective_dt": "2026-03-05"})
    read(member, did, {"ai": False})  # "Read it again"
    again = [p for p in queue(member, did) if p["status"] == "pending"]
    assert [(p["kind"], p["display"]) for p in again] == [("problem", "Acute bronchitis")]
    confirmed = {p["kind"]: p for p in queue(member, did) if p["status"] == "confirmed"}
    assert confirmed["medication"]["display"] == "Lisinopril", "the answer still shows the person's correction"


# ------------------------------------------------------------------ 6. a new reading keeps the words of pages it missed
def test_a_reading_that_finds_no_words_on_a_page_keeps_that_pages_earlier_words():
    kept = {"text": "PAGE ONE Ferritin 10 ng/mL\n\nPAGE TWO Ferritin 11 ng/mL", "ocr": {},
            "pages": [{"n": 1, "method": "ocr", "start": 0, "end": 26}, {"n": 2, "method": "ocr", "start": 28,
                                                                          "end": 54}]}
    opened = D.Opened(kind="pdf", readable=True, text="PAGE ONE Ferritin 10 ng/mL read by the model\n\n",
                      pages=[D.Page(1, "vision", 0, 44), D.Page(2, "none", 46, 46)], page_count=2,
                      pictures_unread=1)
    assert reader._keep_pages_read_before(opened, kept) == 1
    assert opened.text == "PAGE ONE Ferritin 10 ng/mL read by the model\n\nPAGE TWO Ferritin 11 ng/mL"
    assert [(p.number, p.method, opened.text[p.start:p.end]) for p in opened.pages] == [
        (1, "vision", "PAGE ONE Ferritin 10 ng/mL read by the model"), (2, "ocr", "PAGE TWO Ferritin 11 ng/mL")]
    assert opened.pictures_unread == 0 and "kept the text BALM had read before" in opened.notes[0]
    info = reader.text_info(opened, opened.text, "read")
    assert info["in_part"] is False and info["methods"] == ["vision", "ocr"]


@pytest.mark.skipif(D.tesseract_path() is None, reason="tesseract is not installed on this machine")
def test_the_model_failing_on_a_scanned_page_does_not_lose_that_pages_text(h, member):
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.load_default(size=34)
    pages = []
    for n in range(2):
        img = Image.new("RGB", (1500, 500), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.text((40, 40), f"SYNTHETIC LETTER PAGE {n + 1}", font=font, fill=(0, 0, 0))
        draw.text((40, 120), f"Ferritin result {n + 10} ng/mL for Test Member One", font=font, fill=(0, 0, 0))
        pages.append(img)
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", resolution=150.0, save_all=True, append_images=pages[1:])
    did = store(member, "scan.pdf", buf.getvalue(), "application/pdf")
    settle(member)
    h.fake_ai.add_script("SYNTHETIC LETTER PAGE 1\nFerritin result 10 ng/mL for Test Member One",
                         purpose="records_read_picture")
    h.fake_ai.add_script("gate down", fail=True, purpose="records_read_picture")
    h.fake_ai.add_script('{"kind": "letter", "date": null, "entries": []}', purpose=U.PURPOSE)
    read(member, did, {"pictures": "model"})
    got = data(member.get(f"{DOCS}/{did}/text"))
    texts = [got["text"][p["start"]:p["end"]] for p in got["pages"]]
    assert "Ferritin result 11" in texts[1], texts


# ------------------------------------------------------------------ 7. half a character in a FHIR file
LONE = ('{"resourceType":"Bundle","type":"collection","entry":[{"resource":{"resourceType":"Condition",'
        '"code":{"text":"Synthetic migraine \\ud83d"},"clinicalStatus":{"coding":[{"code":"active"}]},'
        '"onsetDateTime":"2025-03-14"}},{"resource":{"resourceType":"Condition",'
        '"code":{"text":"Synthetic asthma"},"clinicalStatus":{"coding":[{"code":"active"}]}}}]}').encode()


def test_a_lone_surrogate_in_a_fhir_file_breaks_neither_the_upload_nor_the_list():
    harness = make_harness(lanes=[RECORDS])
    try:
        ac = harness.login("member", consents=("store",))
        r = ac.upload(DOCS, [("file", ("patient-export.json", LONE, "application/json"))])
        assert r.status_code == 200, r.text
        settle(ac)
        items = data(ac.get("/api/records/items"))["items"]
        assert sorted(it["display"] for it in items) == ["Synthetic asthma", "Synthetic migraine �"]
        (doc,) = data(ac.get(DOCS))["documents"]
        assert doc["read_state"] == "text_read", "the text of the file is read and kept too"
    finally:
        harness.close()


def test_a_reply_never_fails_on_a_string_that_already_holds_half_a_character():
    from balm.core import web

    body = web.ok({"display": "Synthetic migraine \ud83d"}).body
    assert json.loads(body)["data"]["display"] == "Synthetic migraine �"
    assert engine.no_lone_surrogates({"a\ud800": ["x\udfff", 3]}) == {"a�": ["x�", 3]}


# ------------------------------------------------------------------ 8. a delete while the text read finishes
def test_a_document_deleted_as_its_text_is_saved_leaves_no_file_behind(monkeypatch):
    from balm.lanes.records import textread

    harness = make_harness(lanes=[RECORDS])
    try:
        ac = harness.login()
        uid = ac.user["id"]
        monkeypatch.setattr(textread, "ensure", lambda *a, **k: None)  # the at-storing job is played by hand
        did = store(ac, "visit.txt", "Synthetic clinic note for Test Member One. Metformin 500 mg daily.\n" * 20)
        real = engine.Store.delete_document

        def text_saved_first(self, doc_id):
            reader.save_text(self, harness.app.state.blobs, uid, self.get_document(doc_id), "Synthetic text", [])
            return real(self, doc_id)

        monkeypatch.setattr(engine.Store, "delete_document", text_saved_first)
        assert ac.delete(f"{DOCS}/{did}").status_code == 200
        left = db_mod.get_db().execute("SELECT COUNT(*) FROM blobs WHERE user_id=?", (uid,)).fetchone()[0]
        assert left == 0
    finally:
        harness.close()


# ------------------------------------------------------------------ 9. one lab PDF, one Labs report
def _labs_pdf() -> bytes:
    from pathlib import Path

    return (Path(__file__).resolve().parents[1] / "labs" / "corpus" / "A-portal-cmp.pdf").read_bytes()


def test_a_lab_pdf_sent_both_ways_is_one_labs_report(h, member):
    did = store(member, "labs.pdf", _labs_pdf(), "application/pdf")
    settle(member)
    read(member, did, {"ai": False})
    (labs,) = [p for p in queue(member, did) if p["kind"] == "labs"]
    ocr = data(member.post(f"{DOCS}/{did}/ocr", json={}))["ocr"]
    assert ocr["status"] == "requested"
    (answered,) = [p for p in queue(member, did) if p["kind"] == "labs"]
    assert answered["status"] == "confirmed" and answered["result"]["id"] == ocr["labs_report_id"]
    r = member.post(f"/api/records/proposals/{labs['id']}/confirm", json={})
    assert r.status_code == 400, "the 'Send to Labs' entry was answered by 'Read lab results'"
    again = data(member.post(f"{DOCS}/{did}/ocr", json={}))["ocr"]
    assert again["labs_report_id"] == ocr["labs_report_id"] and again["already"] is True
    wait(member, f"/api/labs/jobs/{ocr['job_id']}")
    mine = [r for r in data(member.get("/api/labs/reports")) if r.get("filename") == "labs.pdf"]
    assert len(mine) == 1


def test_send_to_labs_first_then_read_lab_results_is_the_same_report(h, member):
    did = store(member, "labs-b.pdf", _labs_pdf(), "application/pdf")
    settle(member)
    read(member, did, {"ai": False})
    (labs,) = [p for p in queue(member, did) if p["kind"] == "labs"]
    made = confirm(member, labs)["created"]
    ocr = data(member.post(f"{DOCS}/{did}/ocr", json={}))["ocr"]
    assert ocr["labs_report_id"] == made["id"] and ocr["already"] is True
    wait(member, f"/api/labs/jobs/{made['job_id']}")
    assert len([r for r in data(member.get("/api/labs/reports")) if r.get("filename") == "labs-b.pdf"]) == 1


# ------------------------------------------------------------------ 10. a clinic note that quotes lab results
NOTE_WITH_LABS = """Synthetic Valley Family Clinic
Clinic Note
Date of Service: 11/16/2026
Reason for visit: Follow-up of diabetes.
Recent lab results: glucose 168 mg/dL, hemoglobin A1c 7.4%, creatinine 0.9 mg/dL, potassium 4.1 mmol/L.
Assessment: Type 2 diabetes mellitus, not at goal.
Plan: Start metformin 500 mg tablet twice daily with meals. Recheck A1c in 3 months.
"""


def test_a_clinic_note_quoting_lab_results_is_a_visit_note_and_the_model_reads_it(h, member):
    h.fake_ai.add_script(reply(("medication", "Metformin 500 mg tablet", "active", None,
                                "Plan: Start metformin 500 mg tablet twice daily with meals.")), purpose=U.PURPOSE)
    before = len([c for c in h.fake_ai.calls if c.get("purpose") == U.PURPOSE])
    result, props = read_doc(member, "clinic-note.txt", NOTE_WITH_LABS)
    assert result["doc_class"] == "visit_note" and result["model"]["status"] == "ok", result
    assert len([c for c in h.fake_ai.calls if c.get("purpose") == U.PURPOSE]) - before == 1
    assert meds(props) == {"Metformin 500 mg tablet": "active"}
    # a title cue still counts when it is a title and not a heading
    assert U.classify("Synthetic Reference Laboratory\nLab Results\nGlucose 112 mg/dL 70-99 H")["kind"] == \
        "lab_report"
    assert U.classify("Home Medications:\n- Lisinopril 10 mg tablet")["cues"] != ["title: home medications"]


# ------------------------------------------------------------------ 11. dates written day first
SPANISH = """Clínica Sintética de Monterrey
Nota de consulta médica
Fecha: 05/10/2026

Diagnóstico:
1. Hipertensión arterial esencial
Firmado el 5 de octubre de 2026.
"""


def test_a_spanish_note_is_dated_day_first_and_the_models_date_stands(h, member):
    h.fake_ai.add_script(reply(("visit", "Clínica Sintética de Monterrey", "", "2026-10-05", "Fecha: 05/10/2026"),
                               day="2026-10-05"), purpose=U.PURPOSE)
    result, props = read_doc(member, "nota.txt", SPANISH)
    assert result["doc_date"] == "2026-10-05", result
    assert [p["effective_dt"] for p in props if p["kind"] == "visit"] == ["2026-10-05"]
    assert result["model"]["dropped"] == 0, result["model"]


def test_numeric_dates_follow_the_order_the_document_writes():
    assert U.parse_date("5 de octubre de 2026") == "2026-10-05"
    assert U.parse_date("05/10/2026") == "2026-05-10" and U.parse_date("05/10/2026", True) == "2026-10-05"
    assert U.parse_date("13/04/2026") == U.parse_date("13/04/2026", True) == "2026-04-13"
    assert U.parse_date("04/13/2026", True) == "2026-04-13", "an impossible order is never used"
    assert U.date_order("Seen 13/04/2026 and 05/06/2026.") == "dmy"
    assert U.date_order("Seen 04/13/2026 and 13/04/2026.") == "mdy"
    assert U.date_order("Seen 05/06/2026.") == ""
    assert U.document_date("Clinic letter\nSeen 13/04/2026.\nDate: 05/06/2026\n", "letter")[0] == "2026-06-05"
    # nothing tells the order: the model may read 05/06/2026 either way
    text = "Synthetic Clinic\nVisit note\nSeen: 05/06/2026\n"
    got = U.model_proposals(reply(("visit", "Synthetic Clinic", "", "2026-06-05", "Seen: 05/06/2026")), text)
    assert [p["effective_dt"] for p in got["proposals"]] == ["2026-06-05"]


# ------------------------------------------------------------------ 12. a birth date is never the document's date
BIRTH_NOTE = """Synthetic Family Clinic
Office Visit Note
Patient: Test Member One
Date of Birth: 01/02/1960
Date: 03/04/2026
Provider: Dr. Example Synthetic

Chief Complaint: Cough for three weeks.

Assessment:
1. Acute bronchitis
"""


def test_a_birth_date_line_is_never_the_visit_day(h, member):
    did = store(member, "visit-dob.txt", BIRTH_NOTE)
    read(member, did, {"ai": False})
    doc = data(member.get(f"{DOCS}/{did}"))["document"]
    assert doc["read"]["doc_date"] == "2026-03-04" and "1960" not in doc["label"]
    assert [p["effective_dt"] for p in queue(member, did) if p["kind"] == "visit"] == ["2026-03-04"]
    for header in ("Date of Birth: 01/02/1960", "Birth date: 01/02/1960", "DOB: 1960-01-02"):
        letter = f"Synthetic Clinic\n{header}\nDate: March 4, 2026\n\nDear Dr. Example,\nThank you.\n"
        assert U.document_date(letter, U.classify(letter)["kind"])[0] == "2026-03-04", header


# ------------------------------------------------------------------ 13. a title and its header lines
TITLED = """Synthetic County Health Department
Immunization Record
Name: Test Member One (synthetic)
Date of Birth: 04/12/1980
Clinic: Synthetic County Health Department
Printed: 11/20/2026

Vaccine            Date given
Tdap               08/01/2019
Influenza          10/03/2025
"""

TITLED_PROBLEMS = """Problem List
Name: Test Member One (synthetic)
Date of birth: 04/12/1980
Hypertension
Asthma
"""


def test_header_lines_under_a_title_are_not_entries(h, member):
    _r, props = read_doc(member, "titled.txt", TITLED, body={"ai": False})
    assert sorted((p["display"], p["effective_dt"]) for p in props if p["kind"] == "immunization") == [
        ("Influenza", "2025-10-03"), ("Tdap", "2019-08-01")]
    _r2, props2 = read_doc(member, "titled-problems.txt", TITLED_PROBLEMS, body={"ai": False})
    assert [p["display"] for p in props2 if p["kind"] == "problem"] == ["Hypertension", "Asthma"]


# ------------------------------------------------------------------ 14 and 26. denied, ruled out, past and suspected
NEGATED = """Synthetic Hillside Clinic
Office Visit Note
Date of Service: 11/12/2026

Allergies: No drug allergies.

Problem List:
- Hypothyroidism
- No evidence of pneumonia on chest X-ray
- Rule out pulmonary embolism (CT angiogram negative)
- No history of heart disease
- Breast cancer, no recurrence
- H/O deep vein thrombosis of the left leg (2019), treated
- Hx of pulmonary embolism 2018
- Suspected gout of the right big toe
- Possible early cataract, right eye
"""


def test_denied_ruled_out_and_suspected_problems_are_not_offered_and_past_ones_are_inactive(h, member):
    _r, props = read_doc(member, "negated.txt", NEGATED, body={"ai": False})
    assert not [p for p in props if p["kind"] == "allergy"]
    assert [(p["display"], p["item_status"]) for p in props if p["kind"] == "problem"] == [
        ("Hypothyroidism", "active"), ("Breast cancer, no recurrence", "active"),
        ("H/O deep vein thrombosis of the left leg (2019), treated", "inactive"),
        ("Hx of pulmonary embolism 2018", "inactive")]
    _r2, props2 = read_doc(member, "sentence.txt", "Synthetic Clinic\nOffice Visit Note\nDate of Service: "
                           "11/12/2026\n\nAllergies:\nPatient has no known allergies.\n", body={"ai": False})
    assert not [p for p in props2 if p["kind"] == "allergy"]


# ------------------------------------------------------------------ 15. an allergy list on one line
def test_a_one_line_allergy_list_is_cut_only_outside_brackets(h, member):
    note = ("Synthetic Willow Clinic\nOffice Visit Note\nDate of Service: 11/17/2026\n\n"
            "Allergies: Penicillin (hives, swelling), Sulfa drugs (rash)\n\nAssessment:\n1. Sinusitis\n")
    _r, props = read_doc(member, "allergy-line.txt", note, body={"ai": False})
    assert [(p["display"], p["value"]) for p in props if p["kind"] == "allergy"] == [
        ("Penicillin", {"reaction": "hives, swelling"}), ("Sulfa drugs", {"reaction": "rash"})]


# ------------------------------------------------------------------ 16. declined, refused and due vaccines
VACC_LIST = """Synthetic Oak Clinic
Immunization Record
Printed: 11/20/2026

Immunizations:
- Influenza vaccine 10/03/2025
- Influenza vaccine: declined 10/06/2026
- Pneumococcal vaccine - refused 10/06/2026
- Shingrix - due
- Tdap 08/01/2019 (next due 2029)
"""

VACC_CSV = b"""Vaccine,Dose,Date given,Lot,Site
Influenza,annual,10/03/2025,FL9876,Left deltoid
Influenza,annual,declined 10/06/2026,,
Shingrix,1 of 2,due 12/01/2026,,
"""


def test_a_declined_vaccine_is_not_done_and_a_due_one_is_not_offered(h, member):
    _r, props = read_doc(member, "vaccines.txt", VACC_LIST, body={"ai": False})
    assert sorted((p["display"], p["item_status"], p["effective_dt"]) for p in props
                  if p["kind"] == "immunization") == [
        ("Influenza vaccine", "completed", "2025-10-03"), ("Influenza vaccine", "not-done", "2026-10-06"),
        ("Pneumococcal vaccine", "not-done", "2026-10-06"), ("Tdap (next due 2029)", "completed", "2019-08-01")]
    _r2, props2 = read_doc(member, "vaccines.csv", VACC_CSV, "text/csv", body={"ai": False})
    assert sorted((p["display"], p["item_status"], p["effective_dt"]) for p in props2
                  if p["kind"] == "immunization") == [
        ("Influenza", "completed", "2025-10-03"), ("Influenza", "not-done", "2026-10-06")]
    h.fake_ai.add_script(reply(("immunization", "Influenza vaccine", "not-done", "2026-10-06",
                                "- Influenza vaccine: declined 10/06/2026"), kind="immunization_record"),
                         purpose=U.PURPOSE)
    _r3, props3 = read_doc(member, "vaccines-2.txt", VACC_LIST)
    (declined,) = [p for p in props3 if p["effective_dt"] == "2026-10-06" and "nfluenza" in p["display"]]
    assert confirm(member, declined)["item"]["status"] == "not-done"


# ------------------------------------------------------- 17. one medicine in a home and a discharge list
TWO_LISTS = """Synthetic Bayside Hospital
Discharge Summary
Admission Date: 11/03/2026
Discharge Date: 11/06/2026

Home Medications:
- Metoprolol tartrate 25 mg tablet, twice daily
- Furosemide 20 mg tablet, once daily
- Omeprazole 20 mg capsule, once daily
- Atorvastatin 40 mg tablet, at bedtime

Discharge Medications:
- Metoprolol tartrate 50 mg tablet, twice daily
- Furosemide 40 mg tablet, once daily
- Atorvastatin 40 mg tablet, at bedtime
"""


def test_a_home_list_dose_the_discharge_list_changes_is_not_current(h, member):
    _r, props = read_doc(member, "two-lists.txt", TWO_LISTS, body={"ai": False})
    assert meds(props) == {"Metoprolol tartrate 25 mg tablet": "stopped", "Furosemide 20 mg tablet": "stopped",
                           "Omeprazole 20 mg capsule": "unknown", "Atorvastatin 40 mg tablet": "active",
                           "Metoprolol tartrate 50 mg tablet": "active", "Furosemide 40 mg tablet": "active"}


# ------------------------------------------------------------------ 18. a pharmacy label's directions line
LABEL = """SYNTHETIC CORNER PHARMACY
TEST MEMBER ONE
AMOXICILLIN 500 MG CAPSULE
TAKE 1 CAPSULE BY MOUTH THREE TIMES DAILY
QTY: 30   REFILLS: 0
"""


def test_a_label_directions_line_belongs_to_the_medicine_above_it(h, member):
    _r, props = read_doc(member, "label.txt", LABEL, body={"ai": False})
    assert [(p["display"], p["value"]) for p in props if p["kind"] == "medication"] == [
        ("AMOXICILLIN 500 MG CAPSULE", {"directions": "TAKE 1 CAPSULE BY MOUTH THREE TIMES DAILY"})]


# ------------------------------------------------------------------ 19. FHIR medicine and visit statuses
def test_fhir_medicines_not_taken_and_visits_that_did_not_happen_are_not_offered():
    bundle = json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [
        {"resource": {"resourceType": "MedicationStatement", "status": "not-taken",
                      "medicationCodeableConcept": {"text": "Synthetic warfarin 5 mg tablet"}}},
        {"resource": {"resourceType": "MedicationStatement", "status": "entered-in-error",
                      "medicationCodeableConcept": {"text": "Synthetic methotrexate 2.5 mg tablet"}}},
        {"resource": {"resourceType": "MedicationRequest", "status": "draft",
                      "medicationCodeableConcept": {"text": "Synthetic insulin glargine"}}},
        {"resource": {"resourceType": "MedicationStatement", "status": "on-hold",
                      "medicationCodeableConcept": {"text": "Synthetic aspirin 81 mg tablet"}}},
        {"resource": {"resourceType": "MedicationStatement", "status": "intended",
                      "medicationCodeableConcept": {"text": "Synthetic vitamin D 1000 units"}}},
        {"resource": {"resourceType": "MedicationStatement", "status": "active",
                      "medicationCodeableConcept": {"text": "Synthetic lisinopril 10 mg tablet"}}},
        {"resource": {"resourceType": "Encounter", "status": "cancelled", "type": [{"text": "Synthetic cardiology"}],
                      "period": {"start": "2026-04-02T09:00:00Z"}}},
        {"resource": {"resourceType": "Encounter", "status": "planned", "type": [{"text": "Synthetic pre-op"}],
                      "period": {"start": "2026-12-15T09:00:00Z"}}},
        {"resource": {"resourceType": "Encounter", "status": "finished", "type": [{"text": "Synthetic office visit"}],
                      "period": {"start": "2026-03-04T09:00:00Z"}}}]}).encode()
    opened = D.open_document(bundle)
    got = U.fhir_proposals(opened.data, opened.text)
    assert {p["display"]: p["status"] for p in got if p["kind"] == "medication"} == {
        "Synthetic aspirin 81 mg tablet": "on-hold", "Synthetic vitamin D 1000 units": "unknown",
        "Synthetic lisinopril 10 mg tablet": "active"}
    assert [p["effective_dt"] for p in got if p["kind"] == "visit"] == ["2026-03-04"]


# ------------------------------------------------------------------ 20, 21 and 33. the guard on the model's entries
GUARDED = """Synthetic Family Clinic
Progress Note
Patient: Test Member One
Date of Birth: 01/02/1960
Date of Service: 03/04/2026
Family history: mother had breast cancer.
Assessment:
1. Essential hypertension
Patient denies chest pain. No evidence of pulmonary embolism.
Plan: colonoscopy next year.
She takes lisinopril 10 mg once daily and metformin 500 mg twice daily.
"""


def entry(kind, name, quote, status="active", day=None):
    return {"type": kind, "name": name, "status": status, "date": day, "detail": "", "quote": quote}


def test_the_guard_reads_a_fragment_in_its_sentence():
    got = U.model_proposals(json.dumps({"kind": "visit_note", "date": None, "entries": [
        entry("problem", "Breast cancer", "breast cancer"),
        entry("problem", "Pulmonary embolism", "pulmonary embolism"),
        entry("problem", "Chest pain", "chest pain"),
        entry("problem", "Breast cancer, metastatic", "Patient: Test Member One ... breast cancer"),
        entry("procedure", "Colonoscopy", "colonoscopy", "completed", "1960-01-02"),
        entry("problem", "Essential hypertension", "Essential hypertension", day="1960-01-02"),
        entry("visit", "Synthetic Heart Institute", "Date of Service: 03/04/2026", day="2026-03-04"),
    ]}), GUARDED)
    assert got["dropped"] == {"family_history": 1, "negated": 2, "quote_not_in_document": 1, "not_done_yet": 1}
    hyper, visit = got["proposals"]
    assert (hyper["display"], hyper["effective_dt"]) == ("Essential hypertension", None), \
        "a birth date is no entry's date"
    assert (visit["display"], visit["value"]["facility"], visit["effective_dt"]) == ("Visit", "", "2026-03-04")


def test_a_strength_the_quote_does_not_give_is_refused_and_a_true_one_kept():
    q = "She takes lisinopril 10 mg once daily and metformin 500 mg twice daily."
    got = U.model_proposals(json.dumps({"kind": "visit_note", "date": None, "entries": [
        entry("medication", "Lisinopril 40 mg", q), entry("medication", "Metformin 1000 mg", q),
        entry("medication", "Lisinopril 500 mg", q), entry("medication", "Metformin 500 mg", "metformin 500 mg"),
        entry("medication", "Lisinopril 10 mg", q)]}), GUARDED)
    assert [p["display"] for p in got["proposals"]] == ["Metformin 500 mg", "Lisinopril 10 mg"]
    assert got["dropped"] == {"name_not_in_quote": 3}
    assert got["proposals"][0]["quote"] == q, "a fragment is shown as the sentence it sits in"


def test_a_stopped_medicine_keeps_no_stop_day_and_the_prompt_says_what_a_date_is():
    text = "Synthetic Clinic\nVisit note\nCurrent: ibuprofen 400 mg as needed.\nStop ibuprofen on 11/16/2026.\n"
    got = U.model_proposals(json.dumps({"kind": "visit_note", "date": None, "entries": [
        entry("medication", "Ibuprofen 400 mg", "Stop ibuprofen on 11/16/2026.", "stopped", "2026-11-16")]}), text)
    assert [(p["display"], p["status"], p["effective_dt"]) for p in got["proposals"]] == [
        ("Ibuprofen 400 mg", "stopped", None)]
    assert "date is the day it was started" in U.RULES and "not-done when it was declined" in U.RULES


# ------------------------------------------------------------------ 22. "Download my list" keeps an allergy's status
def test_an_allergys_status_survives_the_fhir_export_and_import():
    harness = make_harness(lanes=[RECORDS])
    try:
        one = harness.login("member", consents=("store",))
        data(one.post("/api/records/items", json={"kind": "allergy", "display": "Synthetic sulfa allergy",
                                                  "status": "resolved"}))
        data(one.post("/api/records/items", json={"kind": "problem", "display": "Synthetic childhood asthma",
                                                  "status": "resolved"}))
        bundle = json.loads(one.get("/api/records/export/fhir").content)
        allergy = next(e["resource"] for e in bundle["entry"] if e["resource"]["resourceType"] == "AllergyIntolerance")
        assert allergy["clinicalStatus"]["coding"][0]["code"] == "resolved" and "status" not in allergy
        two = harness.login("member", consents=("store",))
        got = data(two.post("/api/records/fhir", json={"bundle": bundle}))
        assert {it["kind"]: it["status"] for it in got["items"]} == {"allergy": "resolved", "problem": "resolved"}
    finally:
        harness.close()


# ------------------------------------------------------------------ 23. a FHIR file is kept as it was uploaded
def test_an_uploaded_fhir_file_is_stored_byte_for_byte(h, member):
    fhir = ('{\n  "resourceType": "Bundle",\n  "type": "collection",\n  "entry": [\n'
            '    {"resource": {"resourceType": "Patient", "id": "syn-1", "name": [{"text": "Tëst Mèmber"}]}},\n'
            '    {"resource": {"resourceType": "Condition", "clinicalStatus": {"coding": [{"code": "active"}]},\n'
            '                  "code": {"text": "Synthetic anaemia"}, "onsetDateTime": "2025-02-01",\n'
            '                  "extension": [{"url": "urn:synthetic:dose", "valueDecimal": 5.10}]}}\n  ]\n}\n'
            ).encode("utf-8")
    (out,) = data(member.upload(DOCS, [("file", ("export.json", fhir, "application/json"))]))
    assert out["imported"] is True and [i["display"] for i in out["items"]] == ["Synthetic anaemia"]
    back = member.get(f"{DOCS}/{out['document']['id']}/file").content
    assert back == fhir and out["document"]["sha256"] == hashlib.sha256(fhir).hexdigest()


# ------------------------------------------------------------------ 24. a zip locked with a password
def test_a_zip_locked_with_a_password_is_called_locked_and_its_notes_come_back(h, member):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import records_synth as S

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in ("Discharge summary.pdf", "Lab results.pdf"):
            zf.writestr(name, S.pdf(["Synthetic text"]))
    body = bytearray(buf.getvalue())
    for sig, off in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):  # the "encrypted" flag, as 7-Zip sets it
        i = 0
        while (i := body.find(sig, i)) != -1:
            body[i + off] |= 1
            i += 4
    out = data(member.upload(DOCS, [("file", ("records-from-hospital.zip", bytes(body), "application/zip"))]))
    assert out[0]["document"]["read"]["reason"] == "locked"
    assert out[0]["document"]["read_state_words"].startswith("This file is locked with a password")
    assert any("locked with a password" in n for o in out for n in o.get("archive_notes") or [])


# ------------------------------------------------------- 25. a confirm while another click or a reading runs
def test_a_confirm_claims_its_entry_before_the_record_is_made(monkeypatch):
    harness = make_harness(lanes=[RECORDS])
    try:
        ac = harness.login("member", consents=("store",))
        did = store(ac, "meds.txt", "Current Medications:\n- Synthdrugol 10 mg tablet, once daily\n")
        settle(ac)
        read(ac, did, {"ai": False})
        (p,) = queue(ac, did)
        real = engine.Store.create_item
        codes: list[int] = []

        def slow(self, *a, **k):
            time.sleep(0.3)
            return real(self, *a, **k)

        monkeypatch.setattr(engine.Store, "create_item", slow)
        threads = [threading.Thread(target=lambda: codes.append(
            ac.post(f"/api/records/proposals/{p['id']}/confirm", json={}).status_code)) for _ in range(2)]
        for t in threads:
            t.start()
        time.sleep(0.1)
        read(ac, did, {"ai": False})  # "Read it again" while the confirm runs
        for t in threads:
            t.join()
        assert sorted(codes) == [200, 400]
        assert len(data(ac.get("/api/records/items"))["items"]) == 1
        assert [(q["status"], q["display"]) for q in queue(ac, did)] == [("confirmed", "Synthdrugol 10 mg tablet")]
    finally:
        harness.close()


def test_a_confirm_that_fails_gives_its_entry_back():
    harness = make_harness(lanes=[RECORDS])
    try:
        ac = harness.login("member", consents=("store",))
        did = store(ac, "meds.txt", "Current Medications:\n- Synthdrugol 10 mg tablet, once daily\n")
        read(ac, did, {"ai": False})
        (p,) = queue(ac, did)
        r = ac.post(f"/api/records/proposals/{p['id']}/confirm", json={"status": "no-such-status"})
        assert r.status_code == 400
        assert [q["status"] for q in queue(ac, did)] == ["pending"]
        assert confirm(ac, p)["item"]["display"] == "Synthdrugol 10 mg tablet"
    finally:
        harness.close()


# ------------------------------------------------------------------ 27, 28 and 31. vaccine lines
def test_doses_on_one_line_placeholders_and_a_card_row_the_model_also_gives(h, member):
    one_line = ("Synthetic County Health Department\nImmunization Record\nPrinted: 11/20/2026\n\nImmunizations:\n"
                "- COVID-19 vaccine (Pfizer-BioNTech) 01/15/2021 02/05/2021 10/20/2021\n- DTaP 02/01/2021 04/01/2021\n")
    _r, props = read_doc(member, "one-line.txt", one_line, body={"ai": False})
    assert sorted((p["display"], p["effective_dt"]) for p in props if p["kind"] == "immunization") == [
        ("COVID-19 vaccine (Pfizer-BioNTech)", "2021-01-15"), ("COVID-19 vaccine (Pfizer-BioNTech)", "2021-02-05"),
        ("COVID-19 vaccine (Pfizer-BioNTech)", "2021-10-20"), ("DTaP", "2021-02-01"), ("DTaP", "2021-04-01")]
    redacted = ("Synthetic Records Release Copy\nOffice Visit Note\nDate of Service: 11/04/2026\n\nMedications:\n"
                "- XXX 10 mg tablet, once daily\nAllergies:\n- [REDACTED] (rash)\nImmunizations: up to date\n"
                "Assessment:\n1. Hypothyroidism\n2. [REDACTED]\n3. ***\n")
    _r2, props2 = read_doc(member, "redacted.txt", redacted, body={"ai": False})
    assert [(p["kind"], p["display"]) for p in props2 if p["target"] == "item"] == [("problem", "Hypothyroidism")]
    card = ("COVID-19 Vaccination Record Card\nVaccine  Product / Lot Number  Date  Clinic site\n"
            "1st Dose COVID-19  Pfizer EW0150  01/15/2021  Synthetic County Pharmacy\n"
            "2nd Dose COVID-19  Pfizer EN6201  02/05/2021  Synthetic County Pharmacy\n")
    h.fake_ai.add_script(reply(
        ("immunization", "COVID-19 vaccine (Pfizer), 1st dose", "completed", "2021-01-15",
         "1st Dose COVID-19  Pfizer EW0150  01/15/2021  Synthetic County Pharmacy"),
        ("immunization", "COVID-19 vaccine (Pfizer), 2nd dose", "completed", "2021-02-05",
         "2nd Dose COVID-19  Pfizer EN6201  02/05/2021  Synthetic County Pharmacy"), kind="immunization_record"),
        purpose=U.PURPOSE)
    _r3, props3 = read_doc(member, "card.txt", card)
    shots = sorted((p["effective_dt"], p["display"]) for p in props3 if p["kind"] == "immunization")
    assert [day for day, _n in shots] == ["2021-01-15", "2021-02-05"], shots
    assert not any("EW0150" in n or "EN6201" in n for _d, n in shots), "a lot number is not the vaccine's name"
    # two vaccines on one day stay two
    flu = U._proposal("immunization", "Influenza vaccine", "a", status="completed", effective_dt="2025-10-03")
    covid = U._proposal("immunization", "COVID-19 vaccine", "b", status="completed", effective_dt="2025-10-03")
    assert len(U.dedupe([flu, covid])) == 2


# ------------------------------------------------------------------ 29. a C-CDA entry quotes its own line
CCDA = """<?xml version="1.0" encoding="UTF-8"?>
<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <title>Continuity of Care Document (synthetic)</title>
  <component><structuredBody>
    <component><section>
      <code code="10160-0" codeSystem="2.16.840.1.113883.6.1"/>
      <title>Medications</title>
      <text><list><item>Insulin glargine, type: long acting, 10 units at bedtime</item></list></text>
    </section></component>
    <component><section>
      <code code="11450-4" codeSystem="2.16.840.1.113883.6.1"/>
      <title>Problems</title>
      <text><list><item>Acute pharyngitis, resolved 2025</item><item>Acute bronchitis</item>
        <item>Type 2 diabetes mellitus</item></list></text>
      <entry><act classCode="ACT" moodCode="EVN"><entryRelationship typeCode="SUBJ">
        <observation classCode="OBS" moodCode="EVN"><effectiveTime><low value="20250105"/></effectiveTime>
          <value xsi:type="CD" code="363746003" codeSystem="2.16.840.1.113883.6.96" displayName="Acute pharyngitis"/>
        </observation></entryRelationship></act></entry>
      <entry><act classCode="ACT" moodCode="EVN"><entryRelationship typeCode="SUBJ">
        <observation classCode="OBS" moodCode="EVN"><effectiveTime><low value="20260301"/></effectiveTime>
          <value xsi:type="CD" code="10509002" codeSystem="2.16.840.1.113883.6.96" displayName="Acute bronchitis"/>
        </observation></entryRelationship></act></entry>
      <entry><act classCode="ACT" moodCode="EVN"><entryRelationship typeCode="SUBJ">
        <observation classCode="OBS" moodCode="EVN"><effectiveTime><low value="20200101"/></effectiveTime>
          <value xsi:type="CD" code="44054006" codeSystem="2.16.840.1.113883.6.96"
                 displayName="Type 2 diabetes mellitus"/>
        </observation></entryRelationship></act></entry>
    </section></component>
  </structuredBody></component>
</ClinicalDocument>""".encode()


def test_a_ccda_entry_is_shown_with_its_own_line():
    opened = D.open_document(CCDA)
    quotes = {p["display"]: p["quote"] for p in U.ccda_proposals(opened.tree, opened.text)}
    assert "pharyngitis" not in quotes["Acute bronchitis"].lower() and "bronchitis" in quotes["Acute bronchitis"]
    assert "Insulin" not in quotes["Type 2 diabetes mellitus"]


# ------------------------------------------------------- 30. one medicine across the parts of a long document
def test_a_medicine_repeated_in_a_later_part_is_one_entry_with_the_earliest_date():
    first = U._proposal("medication", "Metformin 500 mg tablet", "a", status="active", effective_dt="2026-03-04",
                        source="model")
    later = U._proposal("medication", "Metformin 500 mg tablet", "b", status="active", effective_dt="2026-02-01",
                        source="model")
    stopped = U._proposal("medication", "Metformin 500 mg tablet", "c", status="stopped", source="model")
    got = reader._one_per_medicine([{**first, "part": 1}, {**later, "part": 2}, {**stopped, "part": 2}])
    assert [(p["status"], p["effective_dt"]) for p in got] == [("active", "2026-02-01"), ("stopped", None)]
    assert all("part" not in p for p in got)
