"""Records: a document's text is read when it is stored (2026-11-10).

A person stored a report and asked for a review before anybody had pressed
"Read"; the reviewers were handed the file's name and dates and read nothing.
Storing now reads the text (job "records.text": no model, no proposals), every
document says where its text stands (`read_state`), and a row of the export
that carries no text cannot be taken for one that does.

Synthetic documents only (records_synth.py). No real gate, no real person.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import records_synth as S  # noqa: E402

from balm.core import audit as audit_mod  # noqa: E402
from balm.core import audit_fields  # noqa: E402
from balm.core import consent as consent_mod  # noqa: E402
from balm.core import db as db_mod  # noqa: E402
from balm.core import docread as D  # noqa: E402
from balm.core.crypto import keyring  # noqa: E402
from balm.lanes.records import engine, reader, textread  # noqa: E402
from balm.lanes.records import routes as rec_routes  # noqa: E402

DOCS = "/api/records/documents"
STATES = ("text_read", "reading", "no_text", "could_not_read")
# What a row of documents.json may carry when it has no text: the custody
# fields it always had, where its text stands, and what came from elsewhere
# (links to other cards, entries the person answered). A new key on such a row
# fails this test until it is decided here that it is not content.
CUSTODY_KEYS = {"id", "doc_kind", "mime", "size", "sha256", "received_at", "filename", "label",
                "ocr_status", "ocr_job_id", "entered_by_name"}
TEXTLESS_KEYS = CUSTODY_KEYS | {"read_state", "has_text", "read_reason", "read_state_words",
                                "file_details_only", "not_read_because", "links", "entries_read"}
# Keys under which the cards that read this export look for a document's words
# (Ask's corpus and the Swarm's content source, 2026-11-10).
CONTENT_KEYS = {"text", "text_parts", "parts", "chunks", "passages", "blocks", "pages", "sections",
                "extracted_text", "ocr_text", "full_text", "content", "body", "transcript", "summary",
                "excerpt", "report_text", "report", "notes", "note", "findings", "impression", "answer",
                "kind_of_document", "document_date", "read_by"}


def data(r):
    assert r.status_code == 200, r.text
    return r.json()["data"]


def stored(ac, name: str, body: bytes, mime: str = "application/octet-stream") -> dict:
    (out,) = data(ac.upload(DOCS, [("file", (name, body, mime))]))
    assert "document" in out, out
    return out["document"]


def settle(ac) -> dict:
    """Wait for the text job; returns the person's documents by id."""
    for _ in range(3000):
        docs = data(ac.get(DOCS))["documents"]
        if all(d["read_state"] != "reading" for d in docs):
            return {d["id"]: d for d in docs}
        time.sleep(0.02)
    raise AssertionError("the text of a stored document was never read")


def idle() -> None:
    """Wait until no job is queued or running (a text job that has read its
    last document looks once more for a new one before it ends)."""
    for _ in range(3000):
        busy = db_mod.get_db().execute(
            "SELECT COUNT(*) FROM jobs WHERE status IN ('queued', 'running')").fetchone()[0]
        if not busy:
            return
        time.sleep(0.02)
    raise AssertionError("a job never finished")


def rc_for(harness, ac, with_blobs=True):
    ns = SimpleNamespace(user=SimpleNamespace(id=ac.user["id"]), db=db_mod.get_db(),
                         ukey=keyring.for_user(ac.user["id"]))
    if with_blobs:
        ns.blobs = harness.app.state.blobs
    return ns


def export_rows(harness, ac, **kw) -> dict:
    files = rec_routes.account_export(rc_for(harness, ac, **kw))
    return {row["id"]: row for row in json.loads(files["documents.json"])}


def store_of(ac) -> engine.Store:
    return engine.Store(ac.user["id"], db_mod.get_db(), keyring.for_user(ac.user["id"]))


def job_kinds() -> list[str]:
    return [r[0] for r in db_mod.get_db().execute("SELECT kind FROM jobs ORDER BY created, id")]


def text_events(ac) -> list[dict]:
    return [e for e in audit_mod.for_subject(ac.user["id"], limit=100) if e["action"] == "records.text_read"]


@pytest.fixture()
def plain(harness):
    """A member who has NOT allowed a model to read their records."""
    return harness.login("member", consents=("store",))


@pytest.fixture()
def no_job(monkeypatch):
    """Storing without the text job starting: the document stays waiting."""
    monkeypatch.setattr(textread, "ensure", lambda user_id, **kw: None)


# ------------------------------------------------------------------ upload -> text, with no Read
def walk(harness, ac, name: str, body: bytes, needle: str, how: str) -> dict:
    doc = stored(ac, name, body)
    assert doc["read_state"] == "reading" and doc["read"] is None, "the upload answers before anything is read"
    after = settle(ac)[doc["id"]]
    assert after["read_state"] == "text_read" and after["read_how"] == [how] and after["text_chars"] > 0
    assert after["read"] is None and after["to_check"] == 0, "nothing was classified and nothing proposed"
    row = export_rows(harness, ac)[doc["id"]]
    text = " ".join(p["text"] for p in row["text_parts"])
    assert needle.lower() in " ".join(text.lower().split())
    assert (row["read_state"], row["has_text"], row["read_how"]) == ("text_read", True, how)
    assert row["text_chars"] == after["text_chars"] and all(p["document_id"] == doc["id"] for p in row["text_parts"])
    assert set(job_kinds()) == {"records.text"}, "no Read was asked for"
    assert harness.fake_ai.calls == [], "and no model was called"
    return row


def test_a_text_pdf_is_in_the_export_without_any_read(harness, plain):
    row = walk(harness, plain, "report.pdf", S.text_pdf(S.IMAGING_REPORT), "Synthetic Imaging Center", "text")
    assert not {"kind_of_document", "document_date", "read_by"} & set(row), "storing classifies nothing"


def test_a_plain_text_file_is_in_the_export_without_any_read(harness, plain):
    walk(harness, plain, "visit.txt", S.CLINIC_NOTE.encode(), "Northfield Family Clinic", "text")


def test_a_scanned_page_is_in_the_export_without_any_read(harness, plain):
    if not D.tesseract_path():
        pytest.skip("tesseract is not installed on this machine: a scanned page cannot be recognised here")
    # the scan is made here with Pillow: one page that is a picture of the words, no text layer
    scan = S.scanned_pdf("Synthetic Imaging Center\nChest radiograph report\nNo acute findings in this made up report")
    row = walk(harness, plain, "scan.pdf", scan, "chest radiograph report", "ocr")
    assert "read_in_part" not in row


@pytest.mark.parametrize("name,make", [
    ("letter.docx", lambda: S.docx(S.LETTER)),
    ("letter.odt", lambda: S.odt(S.LETTER)),
    ("letter.rtf", lambda: S.rtf(S.LETTER)),
    ("portal.html", lambda: S.html(S.LETTER)),
    ("summary.xml", S.ccda),
])
def test_the_formats_the_reader_already_opens_are_read_at_storing_too(harness, plain, name, make):
    doc = stored(plain, name, make())
    after = settle(plain)[doc["id"]]
    assert after["read_state"] == "text_read" and after["read_how"] == ["text"]
    assert export_rows(harness, plain)[doc["id"]]["text_parts"]


def test_a_fhir_file_added_as_a_document_has_its_text_read_too(harness, plain):
    (out,) = data(plain.upload(DOCS, [("file", ("bundle.json", S.fhir_bundle(), "application/json"))]))
    assert out.get("imported") is True
    after = settle(plain)[out["document"]["id"]]
    assert after["read_state"] == "text_read"


def test_the_upload_is_never_held_up_by_the_reading(harness, plain, monkeypatch):
    gate, entered = threading.Event(), threading.Event()
    real = textread.read_one

    def slow(*args, **kw):
        entered.set()
        assert gate.wait(30), "the test never let the reading go on"
        return real(*args, **kw)
    monkeypatch.setattr(textread, "read_one", slow)
    try:
        doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())       # returns while the job is held
        assert doc["read_state"] == "reading" and "reading the text" in doc["read_state_words"]
        assert entered.wait(30)
        listed = data(plain.get(DOCS))["documents"][0]
        assert listed["read_state"] == "reading", "a listing does not wait for it either"
        assert export_rows(harness, plain)[doc["id"]]["read_state"] == "reading"
    finally:
        gate.set()
    assert settle(plain)[doc["id"]]["read_state"] == "text_read"


def test_one_job_reads_every_file_of_one_upload(harness, plain):
    files = [("file", (f"note{n}.txt", f"Synthetic note number {n} about nothing.".encode(), "text/plain"))
             for n in range(4)]
    out = data(plain.upload(DOCS, files))
    assert len(out) == 4
    docs = settle(plain)
    assert [d["read_state"] for d in docs.values()] == ["text_read"] * 4
    assert job_kinds() == ["records.text"], "one job for the person, not one for each file"
    assert len(text_events(plain)) == 4


# ------------------------------------------------------------------ every document says where it stands
def test_no_text_found_says_what_the_person_can_do(harness, plain, monkeypatch):
    monkeypatch.setattr(D, "tesseract_path", lambda: "/synthetic/tesseract")
    monkeypatch.setattr(D, "run_tesseract", lambda png: ("", 0.0))        # a page with no words on it
    doc = stored(plain, "blank.png", S.image_bytes(" "), "image/png")
    after = settle(plain)[doc["id"]]
    assert after["read_state"] == "no_text" and after["read_reason"] == "no_words" and after["text_chars"] == 0
    assert after["read_state_words"] == "BALM found no text in this file."
    assert "Read the pictures with the AI model" in after["read_can_do"] and "AI processing" in after["read_can_do"]
    row = export_rows(harness, plain)[doc["id"]]
    assert row["read_state"] == "no_text" and row["has_text"] is False and "text_parts" not in row


def test_pictures_nobody_could_read_say_so(harness, plain, monkeypatch):
    monkeypatch.setattr(D, "tesseract_path", lambda: None)               # no text recognition on this server
    doc = stored(plain, "scan.pdf", S.scanned_pdf("Synthetic words nobody here can recognise"))
    after = settle(plain)[doc["id"]]
    assert (after["read_state"], after["read_reason"]) == ("no_text", "pictures_not_read")
    assert "made of pictures" in after["read_state_words"] and "AI" in after["read_can_do"]
    assert harness.fake_ai.calls == [], "the vision model is never asked when a document is stored"


@pytest.mark.parametrize("name,make,reason,says", [
    ("mystery.dat", lambda: bytes(range(256)) * 8, "unknown", "does not recognise"),
    ("locked.pdf", S.locked_pdf, "pdf_locked", "locked with a password"),
    ("old.doc", lambda: b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, "ole", "older Word"),
])
def test_could_not_be_read_carries_a_plain_reason(harness, plain, name, make, reason, says):
    doc = stored(plain, name, make())
    after = settle(plain)[doc["id"]]
    assert (after["read_state"], after["read_reason"]) == ("could_not_read", reason)
    assert says in after["read_state_words"] and after["read_can_do"]
    row = export_rows(harness, plain)[doc["id"]]
    assert (row["read_state"], row["read_reason"], row["has_text"]) == ("could_not_read", reason, False)
    assert says in row["read_state_words"]


def test_every_reason_has_plain_words_and_every_state_is_one_of_four():
    for reason in engine.READ_REASONS:
        state = "no_text" if reason in ("no_words", "pictures_not_read") else "could_not_read"
        got = engine.describe_read_state({"text_state": state, "text_info": {"reason": reason}, "doc_kind": "pdf"})
        assert got["read_state"] == state and got["read_reason"] == reason
        assert len(got["read_state_words"]) > 20 and got["read_state_words"].endswith(".")
    assert set(D.STORED_ONLY) <= set(engine.READ_REASONS), "every reason docread gives has a code here"
    for column in engine.TEXT_STATES:
        assert engine.read_state_code(column, "", 0) in STATES
        assert engine.read_state_code(column, "b" * 16, 12) == "text_read", "text that is there always counts"
    assert engine.READ_STATES == STATES
    registered = audit_fields.REGISTRY["records.text_read"]["fields"]
    assert set(registered["state"]) == {"text_read", "no_text", "could_not_read"}
    assert set(engine.READ_REASONS) - {"storing_off", "text_unavailable"} <= set(registered["reason"])


# ------------------------------------------------------------------ a row without text is not content
def textless_rows(harness, plain, monkeypatch) -> dict:
    """One row of the export for each way a document can be without text."""
    monkeypatch.setattr(D, "tesseract_path", lambda: None)
    rows = {}
    blank = stored(plain, "Report of the left knee 2026-03-04.png", S.image_bytes(" "), "image/png")
    unknown = stored(plain, "Discharge summary.dat", bytes(range(256)) * 8)
    settle(plain)
    got = export_rows(harness, plain)
    rows["no_text"], rows["could_not_read"] = got[blank["id"]], got[unknown["id"]]
    idle()
    monkeypatch.setattr(textread, "ensure", lambda user_id, **kw: None)
    waiting = stored(plain, "Clinic letter about asthma.txt", S.LETTER.encode())
    rows["reading"] = export_rows(harness, plain)[waiting["id"]]
    return rows


def test_a_row_without_text_cannot_be_taken_for_content(harness, plain, monkeypatch):
    rows = textless_rows(harness, plain, monkeypatch)
    assert {name: row["read_state"] for name, row in rows.items()} == {
        "no_text": "no_text", "could_not_read": "could_not_read", "reading": "reading"}
    for name, row in rows.items():
        assert row["has_text"] is False and "text_parts" not in row, name
        assert row["file_details_only"] == engine.FILE_DETAILS_ONLY, name
        assert not CONTENT_KEYS & set(row), f"{name}: {sorted(CONTENT_KEYS & set(row))} looks like content"
        assert set(row) <= TEXTLESS_KEYS, f"{name}: unclassified keys {sorted(set(row) - TEXTLESS_KEYS)}"
        # every string in the row is a custody value, a fixed code or one of BALM's own sentences
        for key, value in row.items():
            if key in CUSTODY_KEYS or not isinstance(value, str):
                continue
            assert key in ("read_state", "read_reason", "read_state_words", "file_details_only",
                           "not_read_because"), key
        assert row["read_state_words"], name


def test_the_cards_that_read_the_export_find_no_words_in_a_textless_row(harness, plain, monkeypatch):
    corpus = pytest.importorskip("balm.lanes.ask.corpus")
    for name, row in textless_rows(harness, plain, monkeypatch).items():
        assert corpus._texts(row) == [], f"{name}: Ask found words in a row that has no text"


def test_a_row_is_text_read_exactly_when_it_carries_text(harness, plain, monkeypatch):
    rows = textless_rows(harness, plain, monkeypatch)
    monkeypatch.undo()
    read_one = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    settle(plain)
    everything = export_rows(harness, plain)
    assert everything[read_one["id"]]["read_state"] == "text_read"
    for row in list(everything.values()) + list(rows.values()):
        assert (row["read_state"] == "text_read") == bool(row.get("text_parts")) == row["has_text"]
    # an export built without the texts: no row claims text it does not carry
    for row in export_rows(harness, plain, with_blobs=False).values():
        assert row["has_text"] is False and row["read_state"] != "text_read" and "text_parts" not in row
        assert not CONTENT_KEYS & set(row)


def test_existing_fields_of_a_read_document_are_unchanged(harness, plain):
    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    settle(plain)
    job = data(plain.post(f"{DOCS}/{doc['id']}/read"))["job_id"]
    for _ in range(1500):
        if data(plain.get(f"/api/records/jobs/{job}"))["status"] in ("done", "failed"):
            break
        time.sleep(0.02)
    row = export_rows(harness, plain)[doc["id"]]
    assert row["kind_of_document"] == "a visit note" and row["document_date"] == "2026-03-04"
    assert row["read_by"] == "text" and [p["part"] for p in row["text_parts"]] == ["1 of 1"]
    assert list(row["text_parts"][0]) == ["document_id", "part", "text"]
    assert CUSTODY_KEYS <= set(row)


# ------------------------------------------------------------------ limits
def test_a_long_pdf_is_read_in_part_and_says_so(harness, plain, monkeypatch):
    monkeypatch.setattr(textread, "MAX_PDF_PAGES", 2)
    pages = [[f"Synthetic page {n} line {i} of a long made up report." for i in range(5)] for n in range(1, 6)]
    doc = stored(plain, "long.pdf", S.pdf(pages))
    after = settle(plain)[doc["id"]]
    assert after["read_state"] == "text_read" and after["read_in_part"] is True
    assert "the first 2 of its 5 pages were read" in after["read_in_part_note"]
    assert "Read this document" in after["read_can_do"]
    row = export_rows(harness, plain)[doc["id"]]
    assert row["read_in_part"] is True and "first 2 of its 5 pages" in row["read_in_part_note"]
    text = " ".join(p["text"] for p in row["text_parts"])
    assert "page 2 line 4" in text and "page 3" not in text
    (event,) = text_events(plain)
    assert event["meta"]["in_part"] is True and event["meta"]["pages"] == 2


def test_text_past_the_character_cap_is_cut_and_says_so(harness, plain, monkeypatch):
    monkeypatch.setattr(textread, "MAX_CHARS", 2000)
    body = "\n".join(f"Synthetic line {n} of a very long made up note." for n in range(400)).encode()
    doc = stored(plain, "long.txt", body)
    after = settle(plain)[doc["id"]]
    assert after["read_state"] == "text_read" and after["read_in_part"] is True
    assert 1500 < after["text_chars"] <= 2000 and "longer than BALM keeps" in after["read_in_part_note"]
    kept = data(plain.get(f"{DOCS}/{doc['id']}/text"))
    assert len(kept["text"]) == after["text_chars"] and kept["pages"][-1]["end"] <= after["text_chars"]


def test_recognition_stops_at_the_page_cap_and_at_the_time_allowed(monkeypatch):
    calls = []
    monkeypatch.setattr(D, "tesseract_path", lambda: "/synthetic/tesseract")
    monkeypatch.setattr(D, "run_tesseract", lambda png: calls.append(1) or ("Synthetic recognised words here", 90.0))
    scan = S.scanned_pdf("x")
    capped = D.open_document(scan, ocr=D.Ocr(max_ocr_pages=0))
    assert calls == [] and capped.pictures_unread == 1 and not capped.text
    late = D.open_document(scan, ocr=D.Ocr(deadline=time.monotonic() - 1))
    assert calls == [] and late.pictures_unread == 1 and "taking too long" in " ".join(late.notes)
    ok = D.open_document(scan, ocr=D.Ocr(deadline=time.monotonic() + 60))
    assert calls == [1] and ok.text == "Synthetic recognised words here" and ok.pictures_unread == 0
    assert list(ok.recognised.values()) == [["Synthetic recognised words here", 90.0]]
    short = D.open_document(S.pdf([["Synthetic page one."], ["Synthetic page two."], ["Synthetic page three."]]),
                            ocr=D.Ocr(max_pdf_pages=2))
    assert len(short.pages) == 2 and short.page_count == 3 and "page two" in short.text


def test_the_caps_are_what_the_contract_says():
    assert (textread.MAX_PDF_PAGES, textread.MAX_OCR_PAGES, textread.MAX_CHARS) == (300, 12, 600_000)
    assert (textread.PAGE_SECONDS, textread.DOC_SECONDS) == (45.0, 180.0)
    assert (textread.JOB_MAX_DOCS, textread.JOB_SECONDS, textread.MAX_TRIES) == (25, 300.0, 2)
    assert textread.MAX_BYTES == 100 * 1024 * 1024
    assert textread.MAX_PDF_PAGES <= D.MAX_PDF_PAGES and textread.MAX_OCR_PAGES <= D.MAX_OCR_PAGES
    assert textread.MAX_CHARS <= engine.TEXT_MAX_CHARS and textread.PAGE_SECONDS <= D.TESSERACT_TIMEOUT_S


def test_a_job_hands_over_after_its_share_of_documents(harness, plain, monkeypatch, no_job):
    for n in range(5):
        stored(plain, f"note{n}.txt", f"Synthetic note number {n}.".encode())
    monkeypatch.undo()                       # the job may start again
    monkeypatch.setattr(textread, "JOB_MAX_DOCS", 2)
    docs = settle(plain)
    assert [d["read_state"] for d in docs.values()] == ["text_read"] * 5
    assert job_kinds() == ["records.text"] * 3, "two documents, two documents, one document"


def test_a_file_too_large_is_not_opened(harness, plain, monkeypatch):
    monkeypatch.setattr(textread, "MAX_BYTES", 10)
    monkeypatch.setattr(D, "open_document", lambda *a, **kw: pytest.fail("the file was opened"))
    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    after = settle(plain)[doc["id"]]
    assert (after["read_state"], after["read_reason"]) == ("could_not_read", "too_large")


def test_a_document_that_keeps_failing_is_given_up_on_and_not_opened_a_third_time(harness, plain, monkeypatch):
    opened = []

    def boom(*args, **kw):
        opened.append(1)
        raise RuntimeError("synthetic failure while opening")
    monkeypatch.setattr(D, "open_document", boom)
    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    for _ in range(4):                       # each listing queues it again while it is still waiting
        idle()
        data(plain.get(DOCS))
    after = settle(plain)[doc["id"]]
    assert (after["read_state"], after["read_reason"]) == ("could_not_read", "failed")
    assert len(opened) == textread.MAX_TRIES
    assert "try again" in after["read_can_do"]


# ------------------------------------------------------------------ documents stored before
def old_document(ac, harness, name="old.txt", body=None) -> dict:
    """A document as an earlier release left it: stored, never looked at."""
    doc = stored(ac, name, body or S.CLINIC_NOTE.encode())
    con = db_mod.get_db()
    with db_mod.tx(con):
        con.execute("UPDATE records_documents SET text_state='' WHERE id=?", (doc["id"],))
    return doc


def test_documents_stored_before_are_queued_at_start_up(harness, plain, no_job, monkeypatch):
    a = old_document(plain, harness, "a.txt")
    b = old_document(plain, harness, "b.pdf", S.text_pdf(S.LAB_REPORT))
    other = harness.login("member", consents=("store",))
    c = old_document(other, harness, "c.txt")
    assert job_kinds() == []
    monkeypatch.undo()
    assert textread.queue_backlog() == 2, "one job for each person, whatever they have waiting"
    assert sorted(job_kinds()) == ["records.text", "records.text"]
    assert textread.queue_backlog() == 0, "queued once: a second start-up adds nothing while they wait or run"
    mine, theirs = settle(plain), settle(other)
    assert {mine[a["id"]]["read_state"], mine[b["id"]]["read_state"], theirs[c["id"]]["read_state"]} == {"text_read"}
    assert [e["meta"]["source"] for e in text_events(plain)] == ["backfill", "backfill"]
    assert textread.queue_backlog() == 0


def test_the_lane_start_up_hook_queues_them_and_still_reports_the_sealing_count(harness, plain, no_job, monkeypatch):
    doc = old_document(plain, harness)
    monkeypatch.undo()
    assert rec_routes.LANE.on_startup is rec_routes._startup
    assert rec_routes._startup() == 0, "the count of rows sealed at start-up, as before (none here)"
    assert job_kinds() == ["records.text"]
    assert settle(plain)[doc["id"]]["read_state"] == "text_read"
    # start-up never fails over the queue: a broken job table is logged and passed over
    monkeypatch.setattr(textread.jobs_mod, "submit", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("down")))
    old_document(plain, harness, "second.txt")
    assert rec_routes._startup() == 0 and textread.queue_backlog() == 0


def test_documents_stored_before_are_queued_on_first_listing_without_waiting(harness, plain, no_job, monkeypatch):
    doc = old_document(plain, harness)
    monkeypatch.undo()
    gate = threading.Event()
    real = textread.read_one
    monkeypatch.setattr(textread, "read_one", lambda *a, **kw: (gate.wait(30), real(*a, **kw))[1])
    try:
        listed = data(plain.get(DOCS))["documents"][0]     # answers while the job is held
        assert listed["read_state"] == "reading"
        assert job_kinds() == ["records.text"]
        data(plain.get(DOCS))
        assert job_kinds() == ["records.text"], "a second listing does not queue a second job"
    finally:
        gate.set()
    assert settle(plain)[doc["id"]]["read_state"] == "text_read"


def test_a_document_already_read_before_keeps_its_text_and_is_not_opened_again(harness, plain, monkeypatch):
    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    settle(plain)
    job = data(plain.post(f"{DOCS}/{doc['id']}/read"))["job_id"]
    for _ in range(1500):
        if data(plain.get(f"/api/records/jobs/{job}"))["status"] in ("done", "failed"):
            break
        time.sleep(0.02)
    before = data(plain.get(f"{DOCS}/{doc['id']}/text"))["text"]
    con = db_mod.get_db()
    with db_mod.tx(con):                                   # as a release before this one left it
        con.execute("UPDATE records_documents SET text_state='' WHERE id=?", (doc["id"],))
    assert store_of(plain).get_document(doc["id"])["read_state"] == "text_read", "text that is there counts"
    monkeypatch.setattr(D, "open_document", lambda *a, **kw: pytest.fail("it was opened again"))
    settle(plain)
    idle()
    after = settle(plain)[doc["id"]]
    assert after["read_state"] == "text_read" and after["read_how"] == ["text"]
    assert data(plain.get(f"{DOCS}/{doc['id']}/text"))["text"] == before
    assert con.execute("SELECT text_state FROM records_documents WHERE id=?", (doc["id"],)).fetchone()[0] == "text_read"


def test_an_interrupted_run_is_picked_up_again(harness, plain, no_job, monkeypatch):
    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())    # queued; the job never started
    con = db_mod.get_db()
    assert con.execute("SELECT text_state FROM records_documents WHERE id=?", (doc["id"],)).fetchone()[0] == "queued"
    monkeypatch.undo()
    assert textread.queue_backlog() == 1
    assert settle(plain)[doc["id"]]["read_state"] == "text_read"


def test_with_storing_switched_off_nothing_is_read_until_it_is_on_again(harness, plain, no_job, monkeypatch):
    doc = old_document(plain, harness)
    monkeypatch.undo()
    consent_mod.set_consent(plain.user["id"], "store", False, actor_id=plain.user["id"])
    assert textread.queue_backlog() == 0
    listed = data(plain.get(DOCS))["documents"][0]
    assert (listed["read_state"], listed["read_reason"]) == ("could_not_read", "storing_off")
    assert "Consents" in listed["read_can_do"] and job_kinds() == []
    assert export_rows(harness, plain)[doc["id"]]["has_text"] is False
    consent_mod.set_consent(plain.user["id"], "store", True, actor_id=plain.user["id"])
    assert settle(plain)[doc["id"]]["read_state"] == "text_read"


def test_the_job_holds_the_documents_when_storing_was_switched_off_after_it_was_queued(harness, plain, no_job):
    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    consent_mod.set_consent(plain.user["id"], "store", False, actor_id=plain.user["id"])
    ctx = SimpleNamespace(user_id=plain.user["id"], payload={}, ukey=keyring.for_user(plain.user["id"]),
                          blobs=harness.app.state.blobs, progress=lambda *_a: None)
    assert textread.text_job(ctx) == {"documents": 0, "held": 1, "more": False}
    assert store_of(plain).get_document(doc["id"])["text_state"] == "held"


# ------------------------------------------------------------------ the Read action beside it
def test_read_reuses_what_tesseract_already_read(harness, plain, monkeypatch):
    calls = []
    monkeypatch.setattr(D, "tesseract_path", lambda: "/synthetic/tesseract")
    monkeypatch.setattr(D, "run_tesseract", lambda png: calls.append(1) or (S.MED_LIST, 91.0))
    doc = stored(plain, "list.png", S.image_bytes(S.MED_LIST), "image/png")
    assert settle(plain)[doc["id"]]["read_how"] == ["ocr"] and calls == [1]
    job = data(plain.post(f"{DOCS}/{doc['id']}/read"))["job_id"]
    for _ in range(1500):
        got = data(plain.get(f"/api/records/jobs/{job}"))
        if got["status"] in ("done", "failed"):
            break
        time.sleep(0.02)
    assert got["status"] == "done" and got["result"]["status"] == "read" and got["result"]["methods"] == ["ocr"]
    assert calls == [1], "the picture was not recognised a second time"
    assert got["result"]["counts"] == {"medication": 3}


def test_a_reading_that_finds_nothing_keeps_the_text_already_held(harness, member, monkeypatch):
    monkeypatch.setattr(D, "tesseract_path", lambda: "/synthetic/tesseract")
    monkeypatch.setattr(D, "run_tesseract", lambda png: (S.MED_LIST, 91.0))
    doc = stored(member, "list.png", S.image_bytes(S.MED_LIST), "image/png")
    before = settle(member)[doc["id"]]
    assert before["read_state"] == "text_read"
    harness.fake_ai.add_script("NO TEXT")                   # the vision model sees nothing
    harness.fake_ai.add_script(json.dumps({"kind": "medication_list", "date": None, "entries": []}))
    job = data(member.post(f"{DOCS}/{doc['id']}/read", json={"pictures": "model"}))["job_id"]
    for _ in range(1500):
        got = data(member.get(f"/api/records/jobs/{job}"))
        if got["status"] in ("done", "failed"):
            break
        time.sleep(0.02)
    assert got["status"] == "done" and got["result"]["status"] == "read"
    after = data(member.get(f"{DOCS}/{doc['id']}"))["document"]
    assert after["read_state"] == "text_read" and after["text_chars"] == before["text_chars"]
    assert any("kept the text it had read before" in n for n in after["read"]["notes"])


def test_one_document_of_one_person_is_opened_at_a_time(harness, plain, monkeypatch):
    inside, most = [0], [0]
    guard = threading.Lock()
    real = D.open_document

    def watched(*args, **kw):
        with guard:
            inside[0] += 1
            most[0] = max(most[0], inside[0])
        try:
            time.sleep(0.05)
            return real(*args, **kw)
        finally:
            with guard:
                inside[0] -= 1
    monkeypatch.setattr(D, "open_document", watched)
    docs = [stored(plain, f"note{n}.txt", S.CLINIC_NOTE.encode()) for n in range(3)]
    jobs = [data(plain.post(f"{DOCS}/{d['id']}/read"))["job_id"] for d in docs]    # Read jobs beside the text job
    for job in jobs:
        for _ in range(1500):
            if data(plain.get(f"/api/records/jobs/{job}"))["status"] in ("done", "failed"):
                break
            time.sleep(0.02)
    settle(plain)
    assert most[0] == 1, "two readings of one person's documents ran at the same time"


# ------------------------------------------------------------------ audit and privacy
def test_the_audit_row_holds_codes_and_counts_only(harness, plain):
    name = "Synthetic Person knee report.txt"
    doc = stored(plain, name, S.CLINIC_NOTE.encode())
    settle(plain)
    (event,) = text_events(plain)
    assert event["target_id"] == doc["id"]
    assert event["meta"] == {"doc_kind": "text", "state": "text_read", "methods": 1, "pages": 1,
                             "in_part": False, "reason": "none", "source": "upload"}
    rows = db_mod.get_db().execute("SELECT meta_json FROM audit_log").fetchall()
    assert not any("Synthetic Person" in (r[0] or "") or "bronchitis" in (r[0] or "").lower() for r in rows)
    from balm.lanes.account.engine import ACTION_LABELS
    assert ACTION_LABELS["records.text_read"]


def test_the_text_and_how_it_was_read_are_sealed_and_the_column_is_a_code(harness, plain):
    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    settle(plain)
    con = db_mod.get_db()
    row = con.execute("SELECT * FROM records_documents WHERE id=?", (doc["id"],)).fetchone()
    assert row["text_state"] == "text_read" and row["text_state"] in engine.TEXT_STATES
    plain_cells = " ".join(str(row[k]) for k in row.keys() if k != "meta_enc")
    assert "Northfield" not in plain_cells and "visit.txt" not in plain_cells
    assert b"Northfield" not in bytes(row["meta_enc"]) and b"textread" not in bytes(row["meta_enc"])
    blob = con.execute("SELECT id FROM blobs WHERE user_id=? AND kind='records_text'",
                       (plain.user["id"],)).fetchone()
    files = [p for p in Path(plain.settings.data_dir).rglob("*") if p.is_file() and blob["id"] in p.name]
    assert files and all(b"Northfield" not in p.read_bytes() for p in files), "the text blob is sealed on disk"


def test_deleting_a_document_removes_the_text_read_at_storing(harness, plain):
    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    settle(plain)
    uid = plain.user["id"]
    count = lambda: db_mod.get_db().execute("SELECT COUNT(*) FROM blobs WHERE user_id=?", (uid,)).fetchone()[0]  # noqa: E731
    assert count() == 2
    assert data(plain.delete(f"{DOCS}/{doc['id']}"))["deleted"] == doc["id"]
    assert count() == 0 and export_rows(harness, plain) == {}


def test_a_document_deleted_while_it_waits_is_skipped(harness, plain, no_job, monkeypatch):
    doc = stored(plain, "gone.txt", S.CLINIC_NOTE.encode())
    keep = stored(plain, "kept.txt", S.LETTER.encode())
    data(plain.delete(f"{DOCS}/{doc['id']}"))
    monkeypatch.undo()
    assert settle(plain)[keep["id"]]["read_state"] == "text_read"
    assert reader.load_text(harness.app.state.blobs, plain.user["id"],
                            store_of(plain).get_document(keep["id"]))["text"].startswith("Northfield")


def test_a_write_that_fails_leaves_no_text_blob_behind(harness, plain, no_job, monkeypatch):
    doc = stored(plain, "visit.txt", S.CLINIC_NOTE.encode())
    store, uid = store_of(plain), plain.user["id"]
    count = lambda: db_mod.get_db().execute(  # noqa: E731
        "SELECT COUNT(*) FROM blobs WHERE user_id=? AND kind='records_text'", (uid,)).fetchone()[0]

    def locked(*args, **kw):
        raise RuntimeError("synthetic: the database was busy")
    monkeypatch.setattr(store, "swap_text_blob", locked)
    with pytest.raises(RuntimeError):
        reader.save_text(store, harness.app.state.blobs, uid, store.get_document(doc["id"]), "Synthetic text", [])
    assert count() == 0
    assert store.get_document(doc["id"])["read_state"] == "reading", "it is still waiting, and is read later"


def test_a_report_stored_and_never_read_reaches_a_reviewer_as_its_text(harness, plain):
    """The production case: a radiologist's report stored as a PDF, nobody
    pressed Read, a review asked for. The content source the Swarm, Ask and
    the image read share now hands over the report's words."""
    sources = pytest.importorskip("balm.lanes.swarm.engine.sources")
    doc = stored(plain, "report.pdf", S.text_pdf(S.IMAGING_REPORT))
    settle(plain)
    rc = rc_for(harness, plain)
    source = sources.LaneContentSource([rec_routes.LANE], lambda _card: rc)
    record = sources.RecordSummary(id="77", card="records", kind="document", title="Document added: report.pdf",
                                   occurred_at="2026-11-10T00:00:00Z", ref_type="records_item", ref_id=doc["id"])
    blocks, missing = source.read([record])
    assert missing == {} and "Synthetic Imaging Center" in blocks["77"]
    assert harness.fake_ai.calls == [] and set(job_kinds()) == {"records.text"}
