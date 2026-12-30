"""Records: any document is stored, read on request, and what it says waits
in a confirm queue until the person answers (2026-11-10).

Synthetic documents only (records_synth.py). The model is the harness's
scripted fake; nothing here reaches a real gate.
"""
from __future__ import annotations

import io
import json
import sys
import time
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import records_synth as S  # noqa: E402

from balm.core import audit as audit_mod  # noqa: E402
from balm.core import consent as consent_mod  # noqa: E402
from balm.core import db as db_mod  # noqa: E402
from balm.core import docread as D  # noqa: E402
from balm.lanes.records import LANE  # noqa: E402
from balm.lanes.records import routes as rec_routes  # noqa: E402
from balm.lanes.records import understand as U  # noqa: E402
from balm.testing import make_harness  # noqa: E402

DOCS = "/api/records/documents"


def data(r):
    assert r.status_code == 200, r.text
    return r.json()["data"]


def put(ac, name: str, body: bytes, mime: str = "application/octet-stream") -> dict:
    (out,) = data(ac.upload(DOCS, [("file", (name, body, mime))]))
    return out


def stored(ac, name: str, body: bytes, mime: str = "application/octet-stream") -> dict:
    out = put(ac, name, body, mime)
    assert "document" in out, out
    return out["document"]


def read(ac, doc_id: str, **body) -> dict:
    """Ask for a reading and wait for its job; returns the finished job."""
    asked = data(ac.post(f"{DOCS}/{doc_id}/read", json=body or None))
    assert asked["job_id"], asked
    for _ in range(1500):
        job = data(ac.get(f"/api/records/jobs/{asked['job_id']}"))
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(0.02)
    raise AssertionError("the reading job did not finish")


def settle(ac) -> list[dict]:
    """Wait until no document of this person is still having its text read
    (the "records.text" job that storing starts); returns the documents."""
    for _ in range(3000):
        docs = data(ac.get(DOCS))["documents"]
        if all(d["read_state"] != "reading" for d in docs):
            return docs
        time.sleep(0.02)
    raise AssertionError("the text of a stored document was never read")


def proposals(ac, **params) -> list[dict]:
    return data(ac.get("/api/records/proposals", params=params))["proposals"]


def model_reply(*entries, kind="visit_note", day="2026-03-04") -> str:
    return json.dumps({"kind": kind, "date": day, "entries": list(entries)})


@pytest.fixture()
def plain(harness):
    """A member who has NOT allowed a model to read their records."""
    return harness.login("member", consents=("store",))


def blob_count(user_id: str, kind: str | None = None) -> int:
    sql, args = "SELECT COUNT(*) FROM blobs WHERE user_id=?", [user_id]
    if kind:
        sql, args = sql + " AND kind=?", args + [kind]
    return db_mod.get_db().execute(sql, args).fetchone()[0]


# ------------------------------------------------------------------ storing
@pytest.mark.parametrize("name,make,doc_kind,mime", [
    ("visit.txt", lambda: S.CLINIC_NOTE.encode(), "text", "text/plain"),
    ("notes.md", lambda: b"# Notes\n\n## Plan\n- rest\n\n## Next\ncall\n", "text", "text/markdown"),
    ("labs.csv", lambda: b"Test,Result,Units\nGlucose,112,mg/dL\nSodium,140,mmol/L\n", "sheet", "text/csv"),
    ("letter.rtf", lambda: S.rtf(S.LETTER), "office", "application/rtf"),
    ("summary.docx", lambda: S.docx(S.DISCHARGE_SUMMARY), "office", D.KINDS["docx"][1]),
    ("letter.odt", lambda: S.odt(S.LETTER), "office", D.KINDS["odt"][1]),
    ("labs.xlsx", lambda: S.xlsx([["Test", "Result"], ["Glucose", 112]]), "sheet", D.KINDS["xlsx"][1]),
    ("labs.ods", lambda: S.ods([["Test", "Result"], ["Glucose", "112"]]), "sheet", D.KINDS["ods"][1]),
    ("portal.html", lambda: S.html(S.CLINIC_NOTE), "web", "text/html"),
    ("message.eml", lambda: S.eml("Your summary is below.\n"), "email", "message/rfc822"),
    ("summary.xml", S.ccda, "health", "application/xml"),
    ("scan.tiff", lambda: S.image_bytes("Synthetic", "TIFF"), "image", "image/tiff"),
    ("scan.webp", lambda: S.image_bytes("Synthetic", "WEBP"), "image", "image/webp"),
    ("visit.pdf", lambda: S.text_pdf(S.CLINIC_NOTE), "pdf", "application/pdf"),
])
def test_any_common_document_is_stored_byte_for_byte_by_what_it_is(member, name, make, doc_kind, mime):
    body = make()
    doc = stored(member, name, body, "application/octet-stream")
    assert (doc["doc_kind"], doc["mime"]) == (doc_kind, mime)
    assert doc["read"] is None and doc["to_check"] == 0, "storing reads nothing"
    back = member.get(f"{DOCS}/{doc['id']}/file")
    assert back.status_code == 200 and back.content == body
    assert "attachment" in back.headers["content-disposition"]


def test_storing_queues_the_text_job_and_no_other_work(harness, member):
    stored(member, "visit.txt", S.CLINIC_NOTE.encode())
    stored(member, "summary.docx", S.docx(S.DISCHARGE_SUMMARY))
    settle(member)
    kinds = {r[0] for r in db_mod.get_db().execute("SELECT kind FROM jobs")}
    assert kinds == {"records.text"}, "storing reads the text; reading for entries is still its own request"
    assert harness.fake_ai.calls == [], "no model is called when a document is stored"
    assert proposals(member, status="all") == [], "and nothing is proposed"


def test_the_kind_comes_from_the_bytes_not_the_name(member):
    doc = stored(member, "holiday-photo.bin", S.docx("Synthetic line"), "text/plain")
    assert doc["doc_kind"] == "office"
    # a PDF or a picture under the other's name is still one of the two
    doc = stored(member, "scan.pdf", S.image_bytes("Synthetic", "JPEG"), "application/pdf")
    assert (doc["doc_kind"], doc["mime"]) == ("image", "image/jpeg")


def test_a_file_that_says_it_is_a_pdf_or_a_picture_and_is_not_is_refused(member):
    for name, mime, body in (("renamed.pdf", "application/pdf", b"not really a pdf"),
                             ("page.pdf", "application/pdf", b"<script>alert(1)</script>"),
                             ("photo.jpg", "image/jpeg", S.docx("Synthetic line")),
                             ("notes.txt", "application/pdf", b"plain words")):
        out = put(member, name, body, mime)
        assert out == {"filename": name, "error": "unsupported_type"}
    assert data(member.get(DOCS))["count"] == 0
    assert db_mod.get_db().execute("SELECT COUNT(*) FROM blobs").fetchone()[0] == 0


@pytest.mark.parametrize("name,body,says,hint", [
    ("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, "older Word, Excel or PowerPoint", "PDF"),
    ("IMG_0001.heic", b"\0\0\0\x18ftypheic\0\0\0\0mif1heic" + b"\0" * 64, "iPhone-format photo", "PDF"),
    ("mystery.dat", bytes(range(256)) * 8, "does not recognise", "export it as PDF"),
])
def test_what_cannot_be_opened_is_stored_with_a_plain_reason(member, name, body, says, hint):
    doc = stored(member, name, body)
    assert doc["doc_kind"] == "file"
    read_info = doc["read"]
    assert read_info["status"] == "stored_only" and says in read_info["why_not"] and hint in read_info["suggestion"]
    assert "stored exactly as you gave it" in read_info["summary"]
    assert member.get(f"{DOCS}/{doc['id']}/file").content == body
    # asking to read it again answers at once with the same reason and queues nothing
    again = data(member.post(f"{DOCS}/{doc['id']}/read"))
    assert again["job_id"] is None and again["read"]["reason"] == read_info["reason"]
    assert db_mod.get_db().execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0


def test_a_locked_pdf_is_stored_and_explained_when_read(member):
    doc = stored(member, "locked.pdf", S.locked_pdf(), "application/pdf")
    job = read(member, doc["id"])
    assert job["status"] == "done" and job["result"]["status"] == "stored_only"
    info = data(member.get(f"{DOCS}/{doc['id']}"))["document"]["read"]
    assert info["reason"] == "pdf_locked" and "locked with a password" in info["why_not"]
    assert "new PDF without one" in info["suggestion"]
    assert data(member.get(f"{DOCS}/{doc['id']}/text"))["text"] is None


def test_a_stored_web_page_is_never_served_back_as_one(member):
    page = S.html("Synthetic", script="alert('x')")
    doc = stored(member, "portal.html", page)
    back = member.get(f"{DOCS}/{doc['id']}/file")
    assert back.content == page
    assert back.headers["content-type"].startswith("application/octet-stream")
    assert back.headers["content-disposition"] == 'attachment; filename="record.html"'
    assert back.headers["x-content-type-options"] == "nosniff"


def test_a_zip_archive_is_stored_as_its_documents(member):
    inner = S.archive({"deep.txt": b"Synthetic text inside a nested archive"})
    archive = S.archive({"2026/visit.txt": S.CLINIC_NOTE.encode(), "labs.pdf": S.text_pdf(S.LAB_REPORT),
                         "old.doc": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, "nested.zip": inner,
                         "__MACOSX/._visit.txt": b"junk", "fake.pdf": b"not a pdf"})
    out = data(member.upload(DOCS, [("file", ("records.zip", archive, "application/zip"))]))
    assert all(o["from_archive"] == "records.zip" for o in out)
    assert [(o.get("document") or {}).get("filename") or o.get("error") for o in out] == [
        "records.zip / 2026 / visit.txt", "records.zip / labs.pdf", "records.zip / old.doc",
        "records.zip / nested.zip", "unsupported_type"]
    kinds = {o["document"]["filename"]: o["document"]["doc_kind"] for o in out if "document" in o}
    assert kinds == {"records.zip / 2026 / visit.txt": "text", "records.zip / labs.pdf": "pdf",
                     "records.zip / old.doc": "file", "records.zip / nested.zip": "archive"}
    nested = next(o["document"] for o in out if o.get("document", {}).get("filename", "").endswith("nested.zip"))
    assert nested["read"]["reason"] == "nested" and "does not open that deep" in nested["read"]["why_not"]


def test_a_zip_bomb_is_kept_as_a_file_and_never_unpacked(member):
    doc = stored(member, "bomb.zip", S.zip_bomb(64), "application/zip")
    assert doc["doc_kind"] == "archive" and doc["read"]["reason"] == "hostile"
    assert "could harm the program reading it" in doc["read"]["why_not"]
    assert data(member.get(DOCS))["count"] == 1


def test_a_fhir_file_dropped_with_the_others_goes_through_the_import(member):
    out = put(member, "export.json", S.fhir_bundle(), "application/json")
    assert out["imported"] is True and out["document"]["doc_kind"] == "fhir"
    assert out["report"]["created"] == 1 and out["report"]["skipped"] == 2
    assert [i["display"] for i in data(member.get("/api/records/items"))["items"]] == ["Asthma (synthetic)"]
    # reading it afterwards proposes what the import does not take
    job = read(member, out["document"]["id"])
    assert job["result"]["counts"] == {"medication": 1}, "its visit is not proposed: no Visits card here"
    assert [p["display"] for p in proposals(member)] == ["Salbutamol inhaler (synthetic)"]


def test_consent_and_ownership_on_the_new_routes(harness, member, other):
    doc = stored(member, "visit.txt", S.CLINIC_NOTE.encode())
    read(member, doc["id"], ai=False)
    (first, *_rest) = proposals(member)
    for method, path in (("get", f"{DOCS}/{doc['id']}/text"), ("get", f"{DOCS}/{doc['id']}/preview"),
                         ("post", f"{DOCS}/{doc['id']}/read"),
                         ("post", f"/api/records/proposals/{first['id']}/confirm"),
                         ("post", f"/api/records/proposals/{first['id']}/dismiss")):
        r = getattr(other, method)(path)
        assert r.status_code == 404, (method, path, r.text)
    assert proposals(other) == []
    assert data(other.get("/api/records/search", params={"q": "bronchitis"}))["hits"] == []
    r = other.patch(f"{DOCS}/{doc['id']}", json={"label": "mine now"}) if hasattr(other, "patch") else None
    assert r is None or r.status_code == 404
    consent_mod.set_consent(member.user["id"], "store", False, actor_id=member.user["id"])
    for path in (f"{DOCS}/{doc['id']}/read", f"/api/records/proposals/{first['id']}/confirm",
                 f"/api/records/proposals/{first['id']}/dismiss"):
        r = member.post(path)
        assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required", path
    assert harness.client.get(f"{DOCS}/{doc['id']}/text").status_code == 401


# ------------------------------------------------------------------ reading, by rules alone
def test_reading_without_the_ai_consent_uses_rules_only_and_calls_no_model(harness, plain):
    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    job = read(plain, doc["id"])
    assert job["status"] == "done"
    result = job["result"]
    assert result["status"] == "read" and result["doc_class"] == "visit_note" and result["doc_date"] == "2026-03-04"
    assert result["counts"] == {"allergy": 2, "medication": 2, "problem": 2}, "no Visits card on this server"
    assert result["summary"] == ("This looks like a visit note from March 2026. BALM found 2 medicines, "
                                 "2 diagnoses and 2 allergies to check.")
    assert result["model"]["status"] == "off" and result["methods"] == ["text"]
    assert harness.fake_ai.calls == [], "no model call without the ai_processing consent"
    info = data(plain.get(f"{DOCS}/{doc['id']}"))["document"]
    assert info["read"]["status"] == "read" and info["read"]["doc_class_words"] == "a visit note"
    assert info["label"] == "Visit note: Office Visit Note (2026-03-04)" and info["read"]["label_auto"] is True
    assert info["to_check"] == 6 and info["text_chars"] > 500
    assert data(plain.get("/api/records/items"))["count"] == 0, "nothing became a record"
    assert data(plain.get("/api/records/summary"))["to_check"] == 6
    # the job result and the audit trail carry no clinical words
    assert "bronchitis" not in json.dumps({k: v for k, v in result.items() if k != "summary"}).lower()
    events = [e for e in audit_mod.for_subject(plain.user["id"], limit=20) if e["action"] == "records.document_read"]
    # "methods" is how many ways the file was read: a count, never their names
    assert events and events[0]["meta"] == {"doc_kind": "text", "status": "read", "methods": 1,
                                            "model": "off", "proposals": 6}


def test_consent_withdrawn_after_the_request_still_keeps_the_model_out(harness, member):
    """The job checks the consent itself, at the time it runs: a reading that
    was asked for with the model allowed does not use it once that is off."""
    from types import SimpleNamespace

    from balm.lanes.records import reader

    doc = stored(member, "visit.txt", S.CLINIC_NOTE.encode())
    uid = member.user["id"]
    consent_mod.set_consent(uid, "ai_processing", False, actor_id=uid)
    ctx = SimpleNamespace(user_id=uid, payload={"document_id": doc["id"], "ai": True, "pictures": "model"},
                          ukey=member_rc(harness, member).ukey, ai=harness.fake_ai,
                          blobs=harness.app.state.blobs, job_id="j_synthetic", progress=lambda _pct, _stage: None)
    result = reader.read_job(ctx)
    assert result["status"] == "read" and result["model"]["status"] == "off"
    assert harness.fake_ai.calls == []
    consent_mod.set_consent(uid, "store", False, actor_id=uid)
    with pytest.raises(ValueError, match="consent_required"):
        reader.read_job(ctx)


def test_every_proposal_shows_the_line_it_came_from(plain):
    doc = stored(plain, "summary.docx", S.docx(S.DISCHARGE_SUMMARY))
    read(plain, doc["id"])
    text = data(plain.get(f"{DOCS}/{doc['id']}/text"))["text"]
    queue = proposals(plain, document_id=doc["id"])
    assert len(queue) == 6
    for p in queue:
        assert p["status"] == "pending" and p["source"] == "rule" and p["document"]["id"] == doc["id"]
        assert p["quote"] and U.quote_in(p["quote"], U.norm(text)), p
        assert p["where"].startswith("the ")
    meds = [p for p in queue if p["kind"] == "medication"]
    assert [(p["display"], p["quote"]) for p in meds][0] == (
        "Amoxicillin-clavulanate 875 mg tablet", "- Amoxicillin-clavulanate 875 mg tablet, twice daily for 5 days")


def test_the_text_is_kept_sealed_and_shown_with_its_pages(plain):
    pages = [["Synthetic Clinic", "Visit note", "Date of Service: 03/04/2026"],
             ["Current Medications:", "- Lisinopril 10 mg tablet, once daily"]]
    doc = stored(plain, "visit.pdf", S.pdf(pages), "application/pdf")
    read(plain, doc["id"])
    got = data(plain.get(f"{DOCS}/{doc['id']}/text"))
    assert got["text"].split("\n\n")[1] == "Current Medications:\n- Lisinopril 10 mg tablet, once daily"
    assert [(p["n"], p["method"]) for p in got["pages"]] == [(1, "text"), (2, "text")]
    assert got["text"][got["pages"][1]["start"]:got["pages"][1]["end"]].startswith("Current Medications:")
    assert got["has_preview"] is True
    (med,) = [p for p in proposals(plain) if p["kind"] == "medication"]
    assert med["page"] == 2, "a proposal says which page its words are on"
    # at rest: one sealed blob for the file, one for its text; the words are in neither in the clear
    uid = plain.user["id"]
    assert blob_count(uid, "records_doc") == 1 and blob_count(uid, "records_text") == 1
    data_dir = Path(plain.settings.data_dir)
    for path in list(data_dir.rglob("*.bin")) + list(data_dir.glob("balm.db*")):
        assert b"Lisinopril" not in path.read_bytes(), path
    # the page preview is a PNG; a page that is not there is a 404
    png = plain.get(f"{DOCS}/{doc['id']}/preview", params={"page": 2})
    assert png.status_code == 200 and png.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert png.headers["content-type"] == "image/png"
    assert plain.get(f"{DOCS}/{doc['id']}/preview", params={"page": 3}).status_code == 404
    txt = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    assert plain.get(f"{DOCS}/{txt['id']}/preview").status_code == 404


@pytest.mark.skipif(D.tesseract_path() is None, reason="tesseract is not installed on this machine")
def test_a_photo_is_read_with_tesseract_and_says_so(harness, plain):
    doc = stored(plain, "photo.jpg", S.image_bytes(S.MED_LIST, "JPEG"), "image/jpeg")
    job = read(plain, doc["id"])
    assert job["result"]["methods"] == ["ocr"] and job["result"]["doc_class"] == "medication_list"
    assert job["result"]["counts"] == {"medication": 3}
    assert harness.fake_ai.calls == []
    assert "Atorvastatin 20 mg tablet" in data(plain.get(f"{DOCS}/{doc['id']}/text"))["text"]


def test_without_tesseract_a_photo_waits_for_the_persons_consent(harness, plain, member, monkeypatch):
    monkeypatch.setattr(D, "tesseract_path", lambda: None)
    doc = stored(plain, "photo.png", S.image_bytes(S.MED_LIST), "image/png")
    job = read(plain, doc["id"])
    assert job["result"]["status"] == "no_text" and harness.fake_ai.calls == []
    info = data(plain.get(f"{DOCS}/{doc['id']}"))["document"]["read"]
    assert "text recognition is not installed" in info["why_not"]
    assert "turn on AI processing" in info["suggestion"]
    # with the consent, the vision model reads the picture and the reading says so
    harness.fake_ai.add_script(S.MED_LIST)                                   # the vision transcription
    harness.fake_ai.add_script(model_reply(kind="medication_list", day="2026-01-15"))  # the chat pass
    doc = stored(member, "photo.png", S.image_bytes(S.MED_LIST), "image/png")
    job = read(member, doc["id"])
    assert job["result"]["methods"] == ["vision"] and job["result"]["counts"] == {"medication": 3}
    vision, chat = harness.fake_ai.calls
    assert vision["method"] == "vision" and vision["purpose"] == "records_read_picture"
    assert "Copy out all the text in this picture exactly" in vision["prompt"]
    assert chat["method"] == "chat" and chat["purpose"] == "records_read" and chat["json_mode"] is True


def test_the_person_can_ask_for_the_pictures_to_be_read_by_the_model(harness, plain, member, monkeypatch):
    calls = []
    monkeypatch.setattr(D, "tesseract_path", lambda: "/synthetic/tesseract")
    monkeypatch.setattr(D, "run_tesseract", lambda png: calls.append(1) or ("Garbled rn l1 reading of the page", 88.0))
    doc = stored(plain, "photo.png", S.image_bytes(S.MED_LIST), "image/png")
    r = plain.post(f"{DOCS}/{doc['id']}/read", json={"pictures": "model"})
    assert r.status_code == 409 and r.json()["error"] == {"code": "consent_required", "message": "ai_processing"}
    doc = stored(member, "photo.png", S.image_bytes(S.MED_LIST), "image/png")
    settle(plain)
    settle(member)   # storing read the picture with tesseract; the reading asked for here must not
    del calls[:]
    harness.fake_ai.add_script(S.MED_LIST)
    harness.fake_ai.add_script(model_reply(kind="medication_list", day="2026-01-15"))
    job = read(member, doc["id"], pictures="model")
    assert job["result"]["methods"] == ["vision"] and calls == [], "tesseract was not run at all"
    assert harness.fake_ai.calls[0]["method"] == "vision"
    assert job["result"]["counts"] == {"medication": 3}


# ------------------------------------------------------------------ reading, with the model
def entry(**kw):
    base = {"type": "problem", "name": "dry cough", "status": "active", "date": None, "detail": "",
            "quote": "The patient reports a dry cough for three weeks with no fever."}
    base.update(kw)
    return base


def test_the_model_adds_entries_and_only_those_that_quote_the_document(harness, member):
    harness.fake_ai.add_script(model_reply(
        entry(),                                                              # kept: quote and name are there
        entry(name="Lung cancer", quote="Biopsy confirmed lung cancer."),     # invented: dropped
        entry(name="Lung cancer", quote="Chief Complaint: Cough for three weeks."),  # real quote, wrong name
        entry(type="medication", name="Lisinopril 10 mg", quote="- Lisinopril 10 mg tablet, once daily"),  # repeat
        entry(name="Acute bronchitis", quote="1. Acute bronchitis", date="1999-01-01"),  # repeat of a rule entry
    ))
    doc = stored(member, "visit.txt", S.CLINIC_NOTE.encode())
    job = read(member, doc["id"])
    model = job["result"]["model"]
    assert model["status"] == "ok" and model["entries"] == 3 and model["dropped"] == 2
    assert model["dropped_why"] == {"quote_not_in_document": 1, "name_not_in_quote": 1}
    queue = proposals(member)
    assert [p["display"] for p in queue if p["source"] == "model"] == ["dry cough"]
    assert len(queue) == 7 and "Lung cancer" not in json.dumps(queue)
    (call,) = harness.fake_ai.calls
    assert call["role"] == "chat" and call["json_mode"] is True and call["purpose"] == "records_read"
    user_text = call["messages"][1]["content"]
    assert "<<<DOCUMENT" in user_text and S.CLINIC_NOTE.strip() in user_text
    assert U.OUTPUT_CONTRACT in user_text


@pytest.mark.parametrize("script,status,code", [
    ({"text": "FAKE-AI-REPLY"}, "unreadable", None),
    ({"text": "down", "fail": True}, "failed", "ai_unavailable"),
    ({"text": "slow", "fail": "timeout"}, "failed", "ai_timeout"),
    ({"text": "cut", "fail": "truncated"}, "failed", "ai_truncated"),
])
def test_a_model_that_fails_leaves_the_rule_reading_and_says_what_happened(harness, member, script, status, code):
    harness.fake_ai.add_script(**script)
    doc = stored(member, "visit.txt", S.CLINIC_NOTE.encode())
    job = read(member, doc["id"])
    assert job["status"] == "done", "the reading itself does not fail"
    assert job["result"]["model"]["status"] == status and job["result"]["model"].get("code") == code
    assert job["result"]["counts"] == {"allergy": 2, "medication": 2, "problem": 2}
    stored_model = data(member.get(f"{DOCS}/{doc['id']}"))["document"]["read"]["model"]
    assert stored_model["status"] == status


def test_reading_without_the_model_can_be_asked_for_and_some_kinds_never_ask_it(harness, member):
    doc = stored(member, "visit.txt", S.CLINIC_NOTE.encode())
    assert read(member, doc["id"], ai=False)["result"]["model"]["status"] == "off"
    for name, text in (("labs.txt", S.LAB_REPORT), ("bill.txt", S.BILL)):
        d = stored(member, name, text.encode())
        assert read(member, d["id"])["result"]["model"]["status"] == "not_asked"
    ccda = stored(member, "ccd.xml", S.ccda())
    job = read(member, ccda["id"])
    assert job["result"]["model"]["status"] == "not_asked" and job["result"]["doc_class"] == "record_summary"
    assert job["result"]["counts"] == {"allergy": 1, "medication": 2, "problem": 1, "immunization": 1,
                                       "procedure": 1}
    assert harness.fake_ai.calls == []


def test_the_models_reading_names_a_document_the_rules_could_not(harness, member):
    note = ("Seen today for a sore knee after a fall while hiking on 03/04/2026. Ice, rest and a brace were "
            "advised.\nShe takes ibuprofen 400 mg when the knee hurts.\n")
    assert U.classify(note)["kind"] == "other"
    harness.fake_ai.add_script(model_reply(
        entry(type="medication", name="ibuprofen 400 mg", quote="She takes ibuprofen 400 mg when the knee hurts.",
              detail="when the knee hurts"), kind="visit_note", day="2026-03-04"))
    doc = stored(member, "note.txt", note.encode())
    job = read(member, doc["id"])
    assert job["result"]["doc_class"] == "visit_note" and job["result"]["doc_date"] == "2026-03-04"
    (p,) = proposals(member)
    assert (p["display"], p["value"], p["source"]) == ("ibuprofen 400 mg", {"directions": "when the knee hurts"},
                                                       "model")


def test_a_long_document_is_sent_to_the_model_in_parts_one_after_another(harness, member, monkeypatch):
    monkeypatch.setattr(U, "MODEL_CHUNK_CHARS", 4000)
    monkeypatch.setattr(U.chunks, "__defaults__", (4000, 3))
    filler = "\n".join(f"Synthetic filler line {n} with nothing clinical in it." for n in range(400))
    text = S.CLINIC_NOTE + "\n" + filler
    for _ in range(3):
        harness.fake_ai.add_script(model_reply())
    doc = stored(member, "long.txt", text.encode())
    job = read(member, doc["id"])
    model = job["result"]["model"]
    assert model["status"] == "ok" and model["calls"] == 3 and model["partial"] is True
    assert [("part %d of 3" % n) in c["messages"][1]["content"] for n, c in enumerate(harness.fake_ai.calls, 1)] == [
        True, True, True]


# ------------------------------------------------------------------ the confirm queue
def queue_for(plain, name="visit.txt", body=None):
    doc = stored(plain, name, body or S.CLINIC_NOTE.encode())
    read(plain, doc["id"])
    return doc, proposals(plain, document_id=doc["id"])


def test_confirming_makes_the_record_linked_to_its_document(plain):
    doc, queue = queue_for(plain)
    med = next(p for p in queue if p["display"] == "Lisinopril 10 mg tablet")
    out = data(plain.post(f"/api/records/proposals/{med['id']}/confirm"))
    item = out["item"]
    assert (item["kind"], item["display"], item["status"], item["source"]) == (
        "medication", "Lisinopril 10 mg tablet", "active", "upload")
    assert item["value"] == {"directions": "once daily"} and item["document_id"] == doc["id"]
    assert item["provenance"]["document"]["filename"] == "visit.txt"
    assert out["created"] == {"card": "records", "id": item["id"]}
    assert out["proposal"]["status"] == "confirmed" and out["proposal"]["result"] == out["created"]
    assert [i["display"] for i in data(plain.get("/api/records/items"))["items"]] == ["Lisinopril 10 mg tablet"]
    assert len(proposals(plain)) == 5 and data(plain.get("/api/records/summary"))["to_check"] == 5
    # answered once: a second answer is refused, and nothing is added twice
    for verb in ("confirm", "dismiss"):
        r = plain.post(f"/api/records/proposals/{med['id']}/{verb}")
        assert r.status_code == 400 and "already confirmed" in r.json()["error"]["message"]
    assert data(plain.get("/api/records/items"))["count"] == 1
    actions = [e["action"] for e in audit_mod.for_subject(plain.user["id"], limit=10)]
    assert "records.proposal_confirm" in actions and "records.item_add" in actions


def test_the_person_can_correct_an_entry_while_confirming_it(plain):
    _doc, queue = queue_for(plain)
    problem = next(p for p in queue if p["display"] == "Essential hypertension")
    out = data(plain.post(f"/api/records/proposals/{problem['id']}/confirm", json={
        "display": "High blood pressure", "status": "resolved", "effective_dt": "2020-05-01",
        "value": {"note": "diet controlled"}}))
    item = out["item"]
    assert (item["display"], item["status"], item["effective_dt"], item["value"]) == (
        "High blood pressure", "resolved", "2020-05-01", {"note": "diet controlled"})
    assert out["proposal"]["display"] == "High blood pressure", "the answer is kept as given"
    # a correction the list would refuse is refused here too, and the entry stays in the queue
    allergy = next(p for p in queue if p["display"] == "Latex")
    r = plain.post(f"/api/records/proposals/{allergy['id']}/confirm", json={"status": "galloping"})
    assert r.status_code == 400
    assert any(p["id"] == allergy["id"] for p in proposals(plain))


def test_dismissing_makes_no_record_and_a_later_reading_does_not_ask_again(plain):
    doc, queue = queue_for(plain)
    latex = next(p for p in queue if p["display"] == "Latex")
    kept = next(p for p in queue if p["display"] == "Penicillin")
    assert data(plain.post(f"/api/records/proposals/{latex['id']}/dismiss"))["proposal"]["status"] == "dismissed"
    data(plain.post(f"/api/records/proposals/{kept['id']}/confirm"))
    assert [i["display"] for i in data(plain.get("/api/records/items"))["items"]] == ["Penicillin"]
    job = read(plain, doc["id"])
    assert job["result"]["counts"] == {"medication": 2, "problem": 2}, "neither allergy is asked about again"
    answers = {p["display"]: p["status"] for p in proposals(plain, status="all")}
    assert answers["Latex"] == "dismissed" and answers["Penicillin"] == "confirmed"
    assert sorted(v for v in answers.values()) == ["confirmed", "dismissed"] + ["pending"] * 4


def test_what_is_already_on_the_list_is_not_proposed_again(plain):
    data(plain.post("/api/records/items", json={"kind": "medication", "display": "lisinopril 10 MG tablet",
                                                 "status": "active", "source": "manual"}))
    _doc, queue = queue_for(plain)
    assert [p["display"] for p in queue if p["kind"] == "medication"] == ["Metformin 500 mg tablet"]


def test_the_persons_own_name_for_a_document_wins_over_balms(plain):
    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    r = plain._c.patch(f"{DOCS}/{doc['id']}", json={"label": "Dr Example, March"}, headers=plain._headers())
    assert data(r)["document"]["label"] == "Dr Example, March"
    read(plain, doc["id"])
    info = data(plain.get(f"{DOCS}/{doc['id']}"))["document"]
    assert info["label"] == "Dr Example, March" and not info["read"].get("label_auto")
    assert plain._c.patch(f"{DOCS}/{doc['id']}", json={}, headers=plain._headers()).status_code == 400


# ------------------------------------------------------------------ search, export, deletion
def test_full_text_search_across_documents(plain):
    a = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    b = stored(plain, "summary.docx", S.docx(S.DISCHARGE_SUMMARY))
    # stored and never "read" by request: its text was read when it was stored, so it is searched too
    stored(plain, "stored.txt", b"Metformin is mentioned here, in a file nobody asked BALM to read.")
    # a file BALM cannot open has no text: it is counted, and not searched
    stored(plain, "mystery.dat", bytes(range(256)) * 8)
    read(plain, a["id"])
    read(plain, b["id"])
    settle(plain)
    got = data(plain.get("/api/records/search", params={"q": "metformin"}))
    assert got["count"] == 3 and got["documents_read"] == 3 and got["documents"] == 4
    assert {h["filename"] for h in got["hits"]} == {"visit.txt", "summary.docx", "stored.txt"}
    hit = next(h for h in got["hits"] if h["filename"] == "visit.txt")
    assert hit["snippets"][0]["match"] == "Metformin" and "500 mg tablet" in hit["snippets"][0]["after"]
    # every word must be in the document; words need not be next to each other
    assert [h["filename"] for h in data(plain.get("/api/records/search", params={"q": "pneumonia oxygen"}))["hits"]
            ] == ["summary.docx"]
    assert data(plain.get("/api/records/search", params={"q": "zebrafish"}))["hits"] == []
    assert plain.get("/api/records/search", params={"q": "x"}).status_code == 400


def member_rc(harness, ac, with_blobs=True):
    from types import SimpleNamespace

    from balm.core.crypto import keyring

    ns = SimpleNamespace(user=SimpleNamespace(id=ac.user["id"]), db=db_mod.get_db(),
                         ukey=keyring.for_user(ac.user["id"]))
    if with_blobs:
        ns.blobs = harness.app.state.blobs
    return ns


def test_the_export_hook_carries_the_text_and_the_answers(harness, plain):
    doc, queue = queue_for(plain)
    data(plain.post(f"/api/records/proposals/{queue[0]['id']}/confirm"))
    data(plain.post(f"/api/records/proposals/{queue[1]['id']}/dismiss"))
    files = rec_routes.account_export(member_rc(harness, plain))
    assert set(files) == {"items.json", "documents.json", "items.fhir.json"}
    (row,) = json.loads(files["documents.json"])
    assert row["kind_of_document"] == "a visit note" and row["document_date"] == "2026-03-04"
    assert row["read_by"] == "text" and row["label"].startswith("Visit note")
    assert [p["part"] for p in row["text_parts"]] == ["1 of 1"]
    assert row["text_parts"][0]["document_id"] == doc["id"]
    assert "Lisinopril 10 mg tablet, once daily" in row["text_parts"][0]["text"]
    answers = [e["answer"] for e in row["entries_read"]]
    assert answers == ["confirmed", "dismissed", "pending", "pending", "pending", "pending"]
    assert all({"id", "document_id", "item_id"}.isdisjoint(e) for e in row["entries_read"]), \
        "an unanswered proposal must never look like a record to the cards that read this export"
    assert row["entries_read"][0]["words"] == queue[0]["quote"]
    assert row["read_state"] == "text_read" and row["has_text"] is True and row["read_how"] == "text"
    assert row["text_chars"] == len(row["text_parts"][0]["text"]) and "read_in_part" not in row
    # a caller without the blob store still gets the export, without the texts: the row then says
    # it carries no text, and nothing in it is taken from the document's content
    bare = json.loads(rec_routes.account_export(member_rc(harness, plain, with_blobs=False))["documents.json"])
    assert "text_parts" not in bare[0] and bare[0]["has_text"] is False
    assert bare[0]["read_state"] == "could_not_read" and bare[0]["read_reason"] == "text_unavailable"
    assert not {"kind_of_document", "document_date", "read_by"} & set(bare[0])


def test_a_long_text_is_exported_in_parts_cut_at_line_ends(harness, plain):
    from balm.lanes.records import engine

    text = "\n".join(f"Synthetic line {n} of a long discharge summary." for n in range(600))
    doc = stored(plain, "long.txt", text.encode())
    read(plain, doc["id"])
    (row,) = json.loads(rec_routes.account_export(member_rc(harness, plain))["documents.json"])
    parts = row["text_parts"]
    assert len(parts) > 5 and all(len(p["text"]) <= engine.EXPORT_PART_CHARS for p in parts)
    assert parts[0]["part"] == f"1 of {len(parts)}"
    assert "\n".join(p["text"] for p in parts) == text


def test_the_swarms_content_source_reads_the_document_not_its_file_name(harness, plain):
    from balm.lanes.swarm.engine.sources import LaneContentSource, RecordSummary

    doc, queue = queue_for(plain)
    data(plain.post(f"/api/records/proposals/{queue[0]['id']}/confirm"))
    rc = member_rc(harness, plain)
    source = LaneContentSource([LANE], lambda _card: rc)
    record = RecordSummary(id="77", card="records", kind="document", title="Document added: visit.txt",
                           occurred_at="2026-11-10T00:00:00Z", ref_type="records_item", ref_id=doc["id"])
    blocks, missing = source.read([record])
    assert missing == {}
    block = blocks["77"]
    assert "kind_of_document: a visit note" in block and "document_date: 2026-03-04" in block
    assert "Chief Complaint: Cough for three weeks." in block and "Lisinopril 10 mg tablet, once daily" in block
    assert "display: Penicillin" in block, "the confirmed entry is listed under its document"
    assert "Latex" not in block.replace("- Latex", ""), "an unanswered proposal is not passed off as a record"


def test_deleting_a_document_removes_its_text_and_its_queue_and_keeps_confirmed_entries(harness, plain):
    doc, queue = queue_for(plain)
    data(plain.post(f"/api/records/proposals/{queue[0]['id']}/confirm"))
    uid = plain.user["id"]
    assert blob_count(uid) == 2
    assert data(plain.delete(f"{DOCS}/{doc['id']}"))["deleted"] == doc["id"]
    assert blob_count(uid) == 0, "the file and the text read from it are both gone"
    assert proposals(plain, status="all") == []
    assert data(plain.get("/api/records/summary"))["to_check"] == 0
    assert data(plain.get("/api/records/search", params={"q": "bronchitis"}))["hits"] == []
    (item,) = data(plain.get("/api/records/items"))["items"]
    assert item["document_id"] is None and item["display"] == "Penicillin"
    assert plain.post(f"/api/records/proposals/{queue[1]['id']}/confirm").status_code == 404
    files = rec_routes.account_export(member_rc(harness, plain))
    assert json.loads(files["documents.json"]) == []
    assert not list(Path(plain.settings.data_dir).rglob("*.bin"))


def test_a_document_deleted_while_it_is_read_leaves_no_text_behind(harness, plain):
    from balm.lanes.records import engine, reader

    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    uid = plain.user["id"]
    store = engine.Store(uid, db_mod.get_db(), member_rc(harness, plain).ukey)
    snapshot = store.get_document(doc["id"])
    data(plain.delete(f"{DOCS}/{doc['id']}"))
    with pytest.raises(engine.NotFound):
        reader.save_text(store, harness.app.state.blobs, uid, snapshot, "Synthetic text read too late", [])
    assert blob_count(uid) == 0


def test_reading_again_replaces_the_text_blob_instead_of_piling_up(plain):
    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    for _ in range(3):
        read(plain, doc["id"])
    assert blob_count(plain.user["id"], "records_text") == 1
    assert len(proposals(plain)) == 6


def test_the_account_export_holds_the_text_and_account_deletion_removes_it(harness, plain):
    from balm.core import auth as auth_mod
    from balm.core import totp

    doc, queue = queue_for(plain)
    data(plain.post(f"/api/records/proposals/{queue[0]['id']}/confirm"))
    uid = plain.user["id"]
    archive = zipfile.ZipFile(io.BytesIO(auth_mod.build_export_zip(harness.app, uid)))
    name = next(n for n in archive.namelist() if n.endswith("records/documents.json"))
    (row,) = json.loads(archive.read(name))
    assert "Lisinopril 10 mg tablet, once daily" in row["text_parts"][0]["text"]
    assert [e["answer"] for e in row["entries_read"]].count("pending") == 5
    # deleting the account leaves nothing of the document, its text or its queue
    factor = totp.generate_secret()  # a disposable synthetic factor
    auth_mod.set_totp_secret(uid, factor)
    r = plain.post("/api/account/delete", json={"password": "correct-horse-battery-9",
                                                "code": totp.totp_at(factor, int(time.time()))})
    assert r.status_code == 200, r.text
    con = db_mod.get_db()
    for table in ("records_documents", "records_items", "blobs"):
        assert con.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id=?", (uid,)).fetchone()[0] == 0, table
    assert not list(Path(plain.settings.data_dir).rglob("*.bin"))


# ------------------------------------------------------------------ the other cards
def test_a_visit_is_made_in_visits_with_the_document_attached():
    from balm.lanes.visit import LANE as VISIT

    h = make_harness(lanes=[LANE, VISIT])
    try:
        m = h.login("member", consents=("store",))
        doc = stored(m, "visit.txt", S.CLINIC_NOTE.encode())
        job = read(m, doc["id"])
        assert job["result"]["counts"]["visit"] == 1
        visit = next(p for p in proposals(m) if p["kind"] == "visit")
        assert visit["target"] == "visit" and visit["quote"] == "Date of Service: 03/04/2026"
        out = data(m.post(f"/api/records/proposals/{visit['id']}/confirm", json={"provider": "Dr. A. Example"}))
        assert out["created"]["card"] == "visit" and out["created"]["attached"] is True
        (made,) = data(m.get("/api/visit/visits"))["visits"]
        assert (made["visit_date"], made["facility"], made["provider"], made["reason"]) == (
            "2026-03-04", "Northfield Family Clinic (synthetic)", "Dr. A. Example", "Cough for three weeks.")
        assert made["n_attachments"] == 1 and "Acute bronchitis" in made["summary"]
        links = data(m.get(f"{DOCS}/{doc['id']}"))["document"]["links"]
        assert links == [{"card": "visit", "id": made["id"], "kind": "visit"}]
        actions = [e["action"] for e in audit_mod.for_subject(m.user["id"], limit=12)]
        assert "visit.create" in actions and "visit.attach" in actions, "the Visits card's own audit rows"
    finally:
        h.close()


def test_no_visit_is_proposed_or_confirmable_where_there_is_no_visits_card(harness, plain):
    from balm.lanes.records import engine

    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    read(plain, doc["id"])
    assert all(p["kind"] != "visit" for p in proposals(plain)), "nothing is proposed for a card that is not here"
    # a visit proposal left from before the card was switched off cannot be confirmed
    store = engine.Store(plain.user["id"], db_mod.get_db(), member_rc(harness, plain).ukey)
    (p,) = store.add_proposals(doc["id"], [{"target": "visit", "kind": "visit", "display": "Visit",
                                            "effective_dt": "2026-03-04", "quote": "Date of Service: 03/04/2026",
                                            "value": {"facility": "", "provider": "", "reason": "", "summary": ""}}])
    r = plain.post(f"/api/records/proposals/{p['id']}/confirm")
    assert r.status_code == 400 and "Visits card is not available" in r.json()["error"]["message"]
    assert store.get_proposal(p["id"])["status"] == "pending"


def test_a_lab_report_in_any_format_is_handed_to_the_labs_reader():
    from balm.lanes.labs import LANE as LABS

    h = make_harness(lanes=[LANE, LABS])
    try:
        m = h.login("member", consents=("store",))
        doc = stored(m, "labs.docx", S.docx(S.LAB_REPORT))
        job = read(m, doc["id"])
        assert job["result"]["doc_class"] == "lab_report" and job["result"]["counts"] == {"labs": 1}
        (p,) = proposals(m)
        out = data(m.post(f"/api/records/proposals/{p['id']}/confirm"))
        created = out["created"]
        assert created["card"] == "labs" and created["job_id"]
        for _ in range(1500):
            lab_job = data(m.get(f"/api/labs/jobs/{created['job_id']}"))
            if lab_job["status"] in ("done", "failed"):
                break
            time.sleep(0.02)
        assert lab_job["status"] == "done", lab_job
        report = data(m.get(f"/api/labs/reports/{created['id']}"))
        names = {f["name"] for f in report["facts"]}
        assert {"Glucose", "Creatinine", "Sodium", "Potassium"} <= names, names
        info = data(m.get(f"{DOCS}/{doc['id']}"))["document"]
        assert info["ocr_status"] == "requested" and info["ocr_job_id"] == created["job_id"]
        assert {"card": "labs", "id": created["id"], "kind": "lab_report"} in info["links"]
        # Labs got a PDF printed from the text; deleting the Labs report leaves the Word file in Records
        assert blob_count(m.user["id"], "labs_report") == 1
        data(m.delete(f"/api/labs/reports/{created['id']}"))
        assert blob_count(m.user["id"], "labs_report") == 0 and blob_count(m.user["id"], "records_doc") == 1
    finally:
        h.close()


def test_text_printed_for_labs_reads_back_line_for_line():
    from balm.lanes.records import reader

    opened = D.open_document(reader.text_pdf(S.LAB_REPORT + "\nNaïve café — 5 µg\n" + "x" * 250))
    lines = opened.text.split("\n")
    assert "Glucose 112 mg/dL 70-99 H" in lines and "Hemoglobin A1c 6.1 % 4.0-5.6 H" in lines
    assert len(reader.text_pdf("\n".join(f"line {n}" for n in range(130)))) > 0
    assert D.open_document(reader.text_pdf("\n".join(f"line {n}" for n in range(130)))).page_count == 3


def test_an_imaging_report_is_matched_to_its_study_by_day_and_kind_of_scan():
    from balm.lanes.records import reader

    studies = [{"id": "s1", "study_date": "2026-03-11", "modalities": ["CT"], "desc": "CT CHEST W CONTRAST"},
               {"id": "s2", "study_date": "2026-03-11", "modalities": ["MR"], "desc": "MR BRAIN"},
               {"id": "s3", "study_date": "2026-01-02", "modalities": ["CT"], "desc": "CT ABDOMEN"}]
    assert reader.report_modalities(S.IMAGING_REPORT) == {"CT"}
    assert reader.match_study(studies, S.IMAGING_REPORT, "2026-03-11")["id"] == "s1"
    assert reader.match_study(studies, S.IMAGING_REPORT, "2026-03-12")["id"] == "s1", "a day either side"
    assert reader.match_study(studies, S.IMAGING_REPORT, "2026-03-20") is None
    assert reader.match_study(studies, S.IMAGING_REPORT, None) is None
    assert reader.match_study(studies + [dict(studies[0], id="s4")], S.IMAGING_REPORT, "2026-03-11") is None, \
        "two studies fit: BALM does not pick one"
    assert reader.match_study(studies, "A letter with no scan named in it.", "2026-03-11") is None


def test_an_imaging_report_is_linked_to_its_study_as_a_note_on_it():
    from balm.lanes.imaging import LANE as IMAGING
    from balm.lanes.imaging.engine import store as imaging_store

    h = make_harness(lanes=[LANE, IMAGING])
    try:
        m = h.login("member", consents=("store",))
        up = data(m.upload("/api/imaging/upload", [("file", ("chest.dcm", S.dicom(), "application/dicom"))]))
        for _ in range(1500):
            job = data(m.get(f"/api/imaging/jobs/{up['job_id']}"))
            if job["status"] in ("done", "failed"):
                break
            time.sleep(0.02)
        study_id = job["result"]["studies"][0]["study_id"]
        report = ("Synthetic Imaging Center\nRADIOLOGY REPORT\n\nExam: Chest X-ray, two views\n"
                  "Date of Exam: 09/10/2026\nFindings: A rounded opacity in the left lower zone.\n"
                  "Impression: Rounded opacity, left lower zone. CT is suggested.\nRadiologist: Dr. Casey Reader\n")
        doc = stored(m, "xray-report.txt", report.encode())
        result = read(m, doc["id"])["result"]
        assert result["doc_class"] == "imaging_report" and result["counts"] == {"imaging_report": 1}
        (p,) = proposals(m)
        assert p["target"] == "imaging_report" and p["extra"]["study_id"] == study_id
        assert p["display"] == "Link this report to your scan: Synthetic chest radiograph"
        out = data(m.post(f"/api/records/proposals/{p['id']}/confirm"))
        assert out["created"] == {"card": "imaging", "id": study_id}
        from balm.core.crypto import keyring

        notes = imaging_store.notes_through(m.user["id"], keyring.for_user(m.user["id"]), study_id)
        assert len(notes) == 1 and notes[0]["this_study"] is True
        assert notes[0]["text"].startswith('Radiologist\'s report (from the document "xray-report.txt" in Records):')
        assert "Rounded opacity, left lower zone." in notes[0]["text"]
        links = data(m.get(f"{DOCS}/{doc['id']}"))["document"]["links"]
        assert links == [{"card": "imaging", "id": study_id, "kind": "imaging_report"}]
    finally:
        h.close()


def test_the_home_tile_says_when_entries_wait(harness, plain):
    from balm.lanes.records.routes import card_summary

    class RC:
        user = type("U", (), {"id": plain.user["id"]})()
        db = db_mod.get_db()
        ukey = member_rc(harness, plain).ukey
    assert all(row["label"] != "To check" for row in card_summary(RC)["rows"])
    queue_for(plain)
    row = next(r for r in card_summary(RC)["rows"] if r["label"] == "To check")
    assert row == {"label": "To check", "value": "6", "hint": "read from your documents"}


def test_the_advocacy_gap_report_learns_what_a_document_is_from_its_reading():
    """Advocacy reads Records through list_documents (label and file name). A
    document that was read carries what it is in its label, so a pathology
    report under a meaningless file name answers "biopsy: no report on file"."""
    from balm.lanes.advocacy import LANE as ADVOCACY
    from balm.lanes.visit import LANE as VISIT

    h = make_harness(lanes=[LANE, VISIT, ADVOCACY])
    try:
        m = h.login("member", consents=("store",))
        data(m.post("/api/visit/visits", json={
            "visit_date": "2026-02-20", "facility": "Synthetic Skin Clinic", "provider": "Dr. Morgan Slide",
            "reason": "Spot on the forearm", "summary": "A shave biopsy was taken today."}))

        def biopsy_gaps():
            gaps = data(m.get("/api/advocacy/overview"))["gaps"]
            return [g for g in gaps if g["kind"] == "procedure" and "Biopsy" in g["what"]]

        assert len(biopsy_gaps()) == 1
        doc = stored(m, "scan0007.pdf", S.text_pdf(S.PATHOLOGY_REPORT), "application/pdf")
        assert len(biopsy_gaps()) == 1, "a file name says nothing"
        job = read(m, doc["id"])
        assert job["result"]["doc_class"] == "pathology_report"
        label = data(m.get(f"{DOCS}/{doc['id']}"))["document"]["label"]
        assert label == "Pathology report: SURGICAL PATHOLOGY REPORT (2026-02-20)"
        assert biopsy_gaps() == [], "the report is on file, and Advocacy can now tell"
    finally:
        h.close()
