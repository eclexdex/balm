"""ERRATA E41 (platform): balm.core.docread fixes from the 2026-11-24 bug hunt,
through the Records routes where a person would meet them. Synthetic files only."""
from __future__ import annotations

import io
import sys
import time
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import records_synth as S  # noqa: E402

from balm.core import db as db_mod  # noqa: E402
from balm.core import docread as D  # noqa: E402

DOCS = "/api/records/documents"


def data(r):
    assert r.status_code == 200, r.text
    return r.json()["data"]


def idle():
    for _ in range(3000):
        busy = db_mod.get_db().execute(
            "SELECT COUNT(*) FROM jobs WHERE status IN ('queued', 'running')").fetchone()[0]
        if not busy:
            return
        time.sleep(0.02)
    raise AssertionError("jobs still busy")


def words(text: str) -> str:
    return " ".join((text or "").split())


# ------------------------------------------------ stored-zip-sniffed-as-one-pdf
def _hospital_zip(compression) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=compression) as zf:
        zf.writestr("Discharge summary.pdf", S.pdf(["Synthetic discharge summary for Test Member One",
                                                    "Diagnosis: synthetic pneumonia, resolved"]))
        zf.writestr("Lab results.pdf", S.pdf(["Synthetic lab report", "Potassium 4.1 mmol/L"]))
        zf.writestr("Clinic letter.txt", "Synthetic clinic letter: follow up in two weeks.")
    return buf.getvalue()


def test_a_stored_zip_whose_first_entry_is_a_pdf_is_a_zip():
    body = _hospital_zip(zipfile.ZIP_STORED)
    assert body[:1024].find(b"%PDF-") > 0  # the PDF header sits inside the first entry
    assert D.sniff(body).kind == "zip"


def test_a_pdf_behind_a_few_stray_bytes_is_still_a_pdf():
    pdf = S.text_pdf(S.CLINIC_NOTE)
    for lead in (b"\r\n", b"\xef\xbb\xbf", bytes(range(1, 40)), b"\x01\x02junk\x03" * 20):
        assert D.sniff(lead + pdf).kind == "pdf", lead


def test_records_upload_of_a_stored_zip_keeps_every_file(harness):
    ac = harness.login("member", email="member-zip@synthetic.test", consents=("store",))
    data(ac.upload(DOCS, [("file", ("hospital-download.zip", _hospital_zip(zipfile.ZIP_STORED),
                                    "application/zip"))]))
    idle()
    docs = data(ac.get(DOCS))["documents"]
    assert sorted(d["filename"] for d in docs) == [f"hospital-download.zip / {n}" for n in (
        "Clinic letter.txt", "Discharge summary.pdf", "Lab results.pdf")]
    texts = " | ".join(words(data(ac.get(f"{DOCS}/{d['id']}/text"))["text"]) for d in docs)
    assert "discharge summary" in texts.lower() and "clinic letter" in texts.lower()
    assert "Potassium 4.1 mmol/L" in texts


# ------------------------------------------------ tiff-preview-frame-pixel-cap-bypass
def _tiff_small_then_big(small=(400, 300), big=(2000, 2000)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("P", small, 0).save(buf, "TIFF", save_all=True, append_images=[Image.new("P", big, 0)],
                                  compression="tiff_adobe_deflate")
    return buf.getvalue()


def test_preview_of_a_frame_past_the_pixel_cap_is_not_drawn(monkeypatch):
    monkeypatch.setattr(D, "MAX_IMAGE_PIXELS", 2_000_000)   # frame 2 is 4 M pixels
    body = _tiff_small_then_big()
    seen = []
    real_fit = D._fit
    monkeypatch.setattr(D, "_fit", lambda img, *a, **k: (seen.append(img.size), real_fit(img, *a, **k))[1])
    assert D.render_preview(body, 1)[:8] == b"\x89PNG\r\n\x1a\n"
    assert D.render_preview(body, 2) is None
    assert seen == [(400, 300)], "the big frame was never decoded"


def test_records_preview_route_refuses_the_big_frame(harness, monkeypatch):
    monkeypatch.setattr(D, "MAX_IMAGE_PIXELS", 2_000_000)
    ac = harness.login("member", email="member-tiff@synthetic.test", consents=("store",))
    (out,) = data(ac.upload(DOCS, [("file", ("fax.tif", _tiff_small_then_big(), "image/tiff"))]))
    did = out["document"]["id"]
    idle()
    first = ac.get(f"{DOCS}/{did}/preview?page=1")
    assert first.status_code == 200 and first.headers["content-type"].startswith("image/png")
    assert ac.get(f"{DOCS}/{did}/preview?page=2").status_code == 404


# ------------------------------------------------ model-reread-discards-page-text
def _scan(n: int) -> bytes:
    from PIL import Image, ImageDraw

    pages = []
    for i in range(n):
        im = Image.new("L", (1240, 1754), 255)
        ImageDraw.Draw(im).text((100, 100 + 20 * i), f"page {i + 1}", fill=0)   # each page a different picture
        pages.append(im)
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", resolution=150.0, save_all=True, append_images=pages[1:])
    return buf.getvalue()


@pytest.fixture()
def recogniser(monkeypatch):
    """A fake tesseract: every picture gets its own confident words."""
    import hashlib

    monkeypatch.setattr(D, "tesseract_path", lambda: "/synthetic/tesseract")
    monkeypatch.setattr(D, "run_tesseract", lambda png: (
        f"Synthetic recognised words for picture {hashlib.sha256(png).hexdigest()[:8]} of the scan", 92.0))


def _pages_with_words(ac, did):
    got = data(ac.get(f"{DOCS}/{did}/text"))
    return sum(1 for p in got["pages"] if p["end"] > p["start"]), got


def _doc(ac, did):
    return {d["id"]: d for d in data(ac.get(DOCS))["documents"]}[did]


def test_model_reread_keeps_the_pages_the_model_did_not_read(recogniser, harness):
    harness.fake_ai.default_text = "Synthetic model reading of a scanned page with ordinary words"
    ac = harness.login("member", email="member-reread@synthetic.test", consents=("store", "ai_processing"))
    (out,) = data(ac.upload(DOCS, [("file", ("long-scan.pdf", _scan(20), "application/pdf"))]))
    did = out["document"]["id"]
    idle()
    data(ac.post(f"{DOCS}/{did}/read", json={"ai": False}))   # tesseract reads all 20
    idle()
    assert _pages_with_words(ac, did)[0] == 20
    data(ac.post(f"{DOCS}/{did}/read", json={"pictures": "model"}))
    idle()
    n, got = _pages_with_words(ac, did)
    assert n == 20
    methods = [p.get("method") for p in got["pages"]]
    assert methods.count("vision") == D.MAX_VISION_PAGES and methods.count("ocr") == 20 - D.MAX_VISION_PAGES
    doc = _doc(ac, did)
    notes = (doc.get("read") or {}).get("notes") or []
    assert not any("limited number of picture pages" in n for n in notes), notes
    assert any(f"kept the text it had read before for {20 - D.MAX_VISION_PAGES} pages" in n for n in notes), notes
    assert doc["read_in_part"] is False


def test_a_failed_model_call_keeps_the_page_text_it_had(recogniser, harness):
    for i in range(3):
        harness.fake_ai.add_script(f"Synthetic model reading of page {i + 1} with ordinary words",
                                   purpose="records_read_picture", fail=(i == 1))
    harness.fake_ai.default_text = "{}"
    ac = harness.login("member", email="member-fail@synthetic.test", consents=("store", "ai_processing"))
    (out,) = data(ac.upload(DOCS, [("file", ("three.pdf", _scan(3), "application/pdf"))]))
    did = out["document"]["id"]
    idle()
    assert _pages_with_words(ac, did)[0] == 3
    data(ac.post(f"{DOCS}/{did}/read", json={"pictures": "model"}))
    idle()
    n, got = _pages_with_words(ac, did)
    assert n == 3
    assert [p.get("method") for p in got["pages"]] == ["vision", "ocr", "vision"]


def test_a_failed_model_call_with_nothing_kept_is_said_and_read_in_part():
    calls = []

    def vision(png):
        calls.append(len(png))
        if len(calls) == 2:
            raise RuntimeError("gate down (synthetic)")
        return f"Synthetic model reading of picture {len(calls)} with ordinary words"

    opened = D.open_document(_scan(3), ocr=D.Ocr(tesseract=False, vision=vision))
    assert len(calls) == 3
    assert [p.method for p in opened.pages] == ["vision", "none", "vision"]
    assert opened.pictures_unread == 1
    assert any("not read" in n and "did not answer" in n for n in opened.notes), opened.notes


# ------------------------------------------------ tables-past-64-columns-cut-silently
DATES = [f"{2019 + (i // 12)}-{(i % 12) + 1:02d}-01" for i in range(80)]      # 80 monthly draws
LAB_HISTORY = [["Test"] + DATES,
               ["Synthetic HbA1c %"] + [f"{6.0 + (i % 9) / 10:.1f}" for i in range(79)] + ["9.8"],
               ["Synthetic glucose mg/dL"] + [str(100 + i % 7) for i in range(79)] + ["212"]]


def _col(n: int) -> str:
    s, n = "", n + 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _xlsx(sheets: list[tuple[str, list[list[str]]]]) -> bytes:
    sx = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rx = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
        zf.writestr("xl/workbook.xml", f'<?xml version="1.0"?><workbook xmlns="{sx}" xmlns:r="{rx}"><sheets>' + "".join(
            f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>' for i, (name, _rows) in enumerate(sheets, 1))
            + "</sheets></workbook>")
        zf.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.'
                    'openxmlformats.org/package/2006/relationships">' + "".join(
                        f'<Relationship Id="rId{i}" Type="x" Target="worksheets/sheet{i}.xml"/>'
                        for i in range(1, len(sheets) + 1)) + "</Relationships>")
        for i, (_name, rows) in enumerate(sheets, 1):
            body = "".join(f'<row r="{r}">' + "".join(
                f'<c r="{_col(c)}{r}" t="inlineStr"><is><t>{v}</t></is></c>' for c, v in enumerate(row)) + "</row>"
                for r, row in enumerate(rows, 1))
            zf.writestr(f"xl/worksheets/sheet{i}.xml",
                        f'<?xml version="1.0"?><worksheet xmlns="{sx}"><sheetData>{body}</sheetData></worksheet>')
    return buf.getvalue()


def _table_files(rows) -> dict[str, bytes]:
    return {"csv": "\n".join(",".join(r) for r in rows).encode(), "xlsx": _xlsx([("Labs", rows)]),
            "ods": S.ods(rows), "docx": S.docx("Synthetic lab history", table=rows)}


@pytest.mark.parametrize("kind", ["csv", "xlsx", "ods", "docx"])
def test_a_lab_history_eighty_draws_wide_is_read_whole(kind):
    opened = D.open_document(_table_files(LAB_HISTORY)[kind])
    assert opened.kind == kind
    assert DATES[-1] in opened.text and "9.8" in opened.text and "212" in opened.text
    assert not opened.truncated and not opened.notes


@pytest.mark.parametrize("kind", ["csv", "xlsx", "ods", "docx"])
def test_a_table_wider_than_balm_reads_says_so(kind):
    width = D.MAX_COLS + 20
    rows = [["Test"] + [f"Day {i}" for i in range(1, width)], ["Synthetic count"] + [str(i) for i in range(1, width)]]
    opened = D.open_document(_table_files(rows)[kind])
    assert opened.truncated
    assert any(f"more than {D.MAX_COLS} columns" in n for n in opened.notes), opened.notes


def test_trailing_empty_cells_past_the_cap_are_no_cut():
    rows = [["Test", "Result"] + [""] * (D.MAX_COLS + 10), ["Synthetic sodium", "140"] + [""] * (D.MAX_COLS + 10)]
    for kind, body in _table_files(rows).items():
        opened = D.open_document(body)
        assert "Synthetic sodium" in opened.text and not opened.truncated and not opened.notes, kind


def test_a_workbook_with_more_sheets_than_balm_reads_says_so():
    sheets = [(f"Draw {n}", [["Test", "Result"], ["Synthetic sodium", f"{130 + n}"]]) for n in range(1, 61)]
    opened = D.open_document(_xlsx(sheets))
    assert "Sheet: Draw 50" in opened.text and "Sheet: Draw 51" not in opened.text
    assert opened.truncated
    assert any("60 sheets" in n and "first 50" in n for n in opened.notes), opened.notes


def test_records_reads_the_wide_lab_history_whole(harness):
    ac = harness.login("member", email="member-wide@synthetic.test", consents=("store",))
    (out,) = data(ac.upload(DOCS, [("file", ("lab-history.xlsx", _xlsx([("Labs", LAB_HISTORY)]),
                                             D.KINDS["xlsx"][1]))]))
    did = out["document"]["id"]
    idle()
    doc = _doc(ac, did)
    text = data(ac.get(f"{DOCS}/{did}/text"))["text"]
    assert doc["read_state"] == "text_read" and doc["read_in_part"] is False
    assert DATES[-1] in text and "9.8" in text


def test_a_workbook_both_wide_and_with_many_sheets_says_both():
    width = D.MAX_COLS + 5
    wide = [["Test"] + [f"Day {i}" for i in range(1, width)], ["Synthetic count"] + [str(i) for i in range(1, width)]]
    sheets = [("Wide", wide)] + [(f"Draw {n}", [["Test", "Result"], ["Synthetic sodium", "140"]]) for n in range(2, 56)]
    opened = D.open_document(_xlsx(sheets))
    assert opened.truncated
    assert any("55 sheets" in n for n in opened.notes) and any("columns" in n for n in opened.notes), opened.notes


# ------------------------------------------------ rtf-emoji-document-never-read
DIARY = (b"{\\rtf1\\ansi\\ansicpg1252\\cocoartf2822\n{\\fonttbl\\f0\\fswiss Helvetica;}\n"
         b"\\f0\\fs24 \\cf0 Synthetic symptom diary for Test Member One.\\\n"
         b"Headache for 3 days \\uc0\\u55357 \\u56873 , took paracetamol 500 mg twice.\\\n"
         b"Blood pressure 128/84 at the pharmacy.\\\n}")


def test_an_rtf_emoji_written_as_a_surrogate_pair_is_one_character():
    text = D.open_document(DIARY).text
    text.encode("utf-8")
    assert "Headache for 3 days \U0001F629, took paracetamol 500 mg twice." in text


def test_word_negative_surrogates_and_unpaired_halves():
    word = (b"{\\rtf1\\ansi\\uc1 Pain score 7 \\u-10179?\\u-8704? today. Lone \\u-10179? half,"
            b" and a stray \\u56873? low.\\par}")
    text = D.rtf_to_text(word.decode("latin-1"))
    text.encode("utf-8")
    assert "Pain score 7 \U0001F600 today." in text
    assert "Lone  half," in text and "a stray  low." in text


def test_records_reads_the_rtf_diary(harness):
    ac = harness.login("member", email="member-rtf@synthetic.test", consents=("store",))
    (out,) = data(ac.upload(DOCS, [("file", ("diary.rtf", DIARY, "application/rtf"))]))
    did = out["document"]["id"]
    idle()
    doc = _doc(ac, did)
    assert doc["read_state"] == "text_read", doc.get("read_state_words")
    assert "paracetamol 500 mg" in data(ac.get(f"{DOCS}/{did}/text"))["text"]


# ------------------------------------------------ docx-text-box-drops-paragraph-text
_WNS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
        'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
        'xmlns:v="urn:schemas-microsoft-com:vml" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"')
_BOX = '<w:p><w:r><w:t>Synthetic clinic stamp: reviewed</w:t></w:r></w:p>'
_ANCHOR = ('<w:r><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wp:anchor><wp:docPr id="1" '
           'name="Text Box 1"/><a:graphic><a:graphicData uri="x"><wps:wsp><wps:txbx><w:txbxContent>'
           f'{_BOX}</w:txbxContent></wps:txbx></wps:wsp></a:graphicData></a:graphic></wp:anchor></w:drawing>'
           '</mc:Choice><mc:Fallback><w:pict><v:shape><v:textbox><w:txbxContent>'
           f'{_BOX}</w:txbxContent></v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r>')
_KEPT = "Potassium 6.2 mmol/L (high), repeat the test tomorrow."


def _letter(cell: bool = False) -> bytes:
    para = (f'<w:p><w:r><w:t xml:space="preserve">{_KEPT} </w:t></w:r>{_ANCHOR}'
            '<w:r><w:t xml:space="preserve">Seen at the synthetic clinic.</w:t></w:r></w:p>')
    if cell:
        para = f"<w:tbl><w:tr><w:tc>{para}</w:tc><w:tc><w:p><w:r><w:t>Second cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
    doc = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {_WNS}><w:body>{para}'
           '<w:p><w:r><w:t>Plan: stop the synthetic supplement.</w:t></w:r></w:p></w:body></w:document>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
        zf.writestr("word/document.xml", doc)
    return buf.getvalue()


@pytest.mark.parametrize("cell", [False, True], ids=["paragraph", "table-cell"])
def test_a_text_box_keeps_its_paragraph_words_and_is_read_once(cell):
    text = words(D.open_document(_letter(cell)).text)
    assert _KEPT in text and "Seen at the synthetic clinic." in text
    assert text.count("Synthetic clinic stamp: reviewed") == 1
    assert "Plan: stop the synthetic supplement." in text
    if cell:
        assert "Second cell" in text


def test_records_finds_the_potassium_sentence(harness):
    ac = harness.login("member", email="member-docx@synthetic.test", consents=("store",))
    (out,) = data(ac.upload(DOCS, [("file", ("letter.docx", _letter(), D.KINDS["docx"][1]))]))
    idle()
    found = data(ac.get("/api/records/search?q=potassium"))
    assert found.get("count", 0) >= 1, found


# ------------------------------------------------ bom-text-over-256k-unknown
_ROW = "2025-03-14,Synthetic vitamin B12,412,pmol/L,150-650\r\n"
_MU_ROW = "2025-03-14,Synthetic creatinine,74,µmol/L,60-110\r\n"


def _excel_csv(bom: bool = True) -> bytes:
    body = ("﻿" if bom else "") + "Date,Test,Result,Unit,Range\r\n"
    while len(body.encode("utf-8")) < 262144 - 200:
        body += _ROW
    # one row placed so that its µ (2 bytes) starts at byte 262,143: the sniffed sample ends inside it
    room = 262143 - len(body.encode("utf-8")) - _MU_ROW.encode("utf-8").index("µ".encode("utf-8"))
    body += "2025-03-15,Synthetic note," + "9" * (room - len("2025-03-15,Synthetic note,,,\r\n")) + ",,\r\n"
    body += _MU_ROW
    while len(body.encode("utf-8")) < 300_000:
        body += _ROW
    data = body.encode("utf-8")
    assert data.find("µ".encode("utf-8"), 262000) == 262143
    return data


@pytest.mark.parametrize("bom", [True, False], ids=["bom", "no-bom"])
def test_a_utf8_csv_cut_inside_a_character_is_still_a_csv(bom):
    data = _excel_csv(bom)
    assert D.sniff(data).kind == "csv"
    opened = D.open_document(data)
    assert opened.readable and "74 µmol/L 60-110" in words(opened.text.replace("\t", " "))


@pytest.mark.parametrize("bom", [b"\xff\xfe", b"\xfe\xff"], ids=["utf-16-le", "utf-16-be"])
def test_a_utf16_file_cut_inside_a_surrogate_pair_is_still_text(bom):
    codec = "utf-16-le" if bom == b"\xff\xfe" else "utf-16-be"
    head = "Synthetic symptom diary\n" + "Headache today. Took paracetamol 500 mg.\n" * 3000
    filler = (262142 - len(bom) - len(head.encode(codec))) // 2
    text = head + "x" * filler + "\U0001F629 after lunch\n" + "Slept well.\n" * 100
    data = bom + text.encode(codec)
    assert data[262142:262144] in ("\U0001F629".encode(codec)[:2],)   # the sample ends between the halves
    assert D.sniff(data).kind == "text"


def test_records_reads_the_excel_csv(harness):
    ac = harness.login("member", email="member-bom@synthetic.test", consents=("store",))
    r = ac.upload(DOCS, [("file", ("lab-export.csv", _excel_csv(), "text/csv"))])
    (out,) = data(r)
    assert out["document"]["doc_kind"] == "sheet"   # the family of a csv (not "file": unknown)
    idle()
    assert _doc(ac, out["document"]["id"])["read_state"] == "text_read"


# ------------------------------------------------ one-stray-byte-mojibakes-whole-file
_NOTE = ("Synthetic lab history for Test Member One\n"
         "2025-03-14  Creatinine 74 µmol/L (60–110)\n"
         "2025-03-14  Temperature 38.2 °C\n"
         "2025-03-14  eGFR ≥ 90 mL/min/1.73 m²\n")


def test_one_stray_byte_does_not_turn_a_utf8_file_into_mojibake():
    data = _NOTE.encode("utf-8") + "2025-04-02  Note pasted from an old system: caf".encode() + b"\xe9 visit\n"
    text = D.decode_text(data)
    assert "Creatinine 74 µmol/L (60–110)" in text and "38.2 °C" in text and "eGFR ≥ 90" in text
    assert "Âµ" not in text and "â€" not in text
    assert "caf� visit" in text


def test_a_cp1252_file_is_still_read_as_cp1252():
    data = "Synthetic note: café, crème brûlée, 38 °C, “quoted”.\n".encode("cp1252") * 20
    assert D.decode_text(data) == "Synthetic note: café, crème brûlée, 38 °C, “quoted”.\n" * 20


def test_a_utf8_bom_file_with_one_bad_byte_is_read():
    data = b"\xef\xbb\xbf" + _NOTE.encode("utf-8") + b"Stray \xe9 byte\n"
    text = D.decode_text(data)
    assert text is not None and "Creatinine 74 µmol/L (60–110)" in text and "Stray � byte" in text


# ------------------------------------------------ vision-meta-answer-kept-as-page-text
def _blank_scan() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("L", (1700, 2200), 250).save(buf, "PNG")     # the blank back of a duplex scan
    return buf.getvalue()


META_REPLIES = ["There is no text in this image.", "I'm sorry, but I can't help with reading this document.",
                "The image is blank.", "No visible text found.", "This page does not contain any text.",
                "I am unable to read the text in this image.", "[blank page]", "I cannot transcribe this image."]


@pytest.mark.parametrize("reply", META_REPLIES)
def test_what_the_model_says_about_a_picture_is_not_its_words(reply):
    opened = D.open_document(_blank_scan(), ocr=D.Ocr(tesseract=False, vision=lambda png: reply))
    assert opened.text == "" and [p.method for p in opened.pages] == ["none"]


@pytest.mark.parametrize("words_on_page", [
    "No text messages after 9 pm please.", "Sorry, the clinic is closed on Friday 14 March.",
    "There is no change in the 9 mm nodule.", "The image is blurred at the top, repeat views advised.",
    "I can't come to the appointment on 3 April."])
def test_short_page_words_that_look_like_a_comment_are_kept(words_on_page):
    opened = D.open_document(_blank_scan(), ocr=D.Ocr(tesseract=False, vision=lambda png: words_on_page))
    assert opened.text == words_on_page


def test_records_keeps_no_model_comment_as_document_text(harness, monkeypatch):
    monkeypatch.setattr(D, "tesseract_path", lambda: None)   # a server without tesseract
    harness.fake_ai.add_script("There is no text in this image.", purpose="records_read_picture")
    harness.fake_ai.default_text = "{}"
    ac = harness.login("member", email="member-blank@synthetic.test", consents=("store", "ai_processing"))
    (out,) = data(ac.upload(DOCS, [("file", ("scan-page-2.png", _blank_scan(), "image/png"))]))
    did = out["document"]["id"]
    idle()
    data(ac.post(f"{DOCS}/{did}/read", json={"pictures": "model"}))
    idle()
    assert not (data(ac.get(f"{DOCS}/{did}/text"))["text"] or "").strip()


def test_a_short_note_with_several_stray_bytes_is_still_read():
    data = ("Synthetic note: 38 °C, µmol/L, ≥ 90, m², – dash. ".encode("utf-8")
            + b"caf\xe9 cr\xe8me br\xfbl\xe9e")
    text = D.decode_text(data)
    assert text is not None and text.startswith("Synthetic note:")


# ================================================ after the review of ERRATA E41
# ------------------------------------------------ a refusal is the whole reply, not its opening
REAL_NOTES = [   # short pages a person wrote: they open like a model's refusal and are not one
    "I cannot read without glasses. Vision R 6/12 L 6/9.",
    "I am unable to process gluten. Coeliac disease diagnosed 2019.",
    "I can't read the label on the new tablets. Please call the pharmacy. Mum",
    "I cannot help thinking the dose is too high. 40 mg twice daily since Monday.",
    "Sorry, I can't help today - clinic closed. Dr Example. Next visit 12 March 2026.",
    "I won't read this again: allergy to penicillin (rash, 2014).",
    "Unfortunately I cannot access my old records. Blood group O+.",
    "I'm not able to identify the tablets. White, round, marked 'M 20'.",
    "I cannot read this document without my glasses.",
    "I can't read the text in this image. The visible part says: Metformin 500 mg twice daily.",
]
REFUSALS = ["I'm sorry, but I can't help with reading this document.", "I am unable to read the text in this image.",
            "I cannot transcribe this image.", "As an AI, I can't read this.",
            "I’m sorry, but I can’t assist with that.",
            "As an AI language model, I cannot read text from images."]
BLANK_REPLIES = ["There is no text in this image.", "The image is blank.", "[blank page]"]


@pytest.mark.parametrize("words_on_page", REAL_NOTES)
def test_a_short_page_that_opens_in_the_first_person_is_kept(words_on_page):
    opened = D.open_document(_blank_scan(), ocr=D.Ocr(tesseract=False, vision=lambda png: words_on_page))
    assert opened.text == words_on_page and [p.method for p in opened.pages] == ["vision"]
    assert opened.pictures_unread == 0 and not opened.notes


# ------------------------------------------------ a refused page is a page not read
@pytest.mark.parametrize("reply", REFUSALS)
def test_a_page_the_model_refused_is_not_read_and_said(reply):
    opened = D.open_document(_blank_scan(), ocr=D.Ocr(tesseract=False, vision=lambda png: reply))
    assert opened.text == "" and [p.method for p in opened.pages] == ["none"]
    assert opened.pictures_unread == 1, "not a blank page read whole"
    assert any("1 page that is a picture was not read" in n for n in opened.notes), opened.notes


@pytest.mark.parametrize("reply", BLANK_REPLIES)
def test_a_page_the_model_says_is_blank_is_a_page_read(reply):
    opened = D.open_document(_blank_scan(), ocr=D.Ocr(tesseract=False, vision=lambda png: reply))
    assert opened.text == "" and opened.pictures_unread == 0 and not opened.notes


def test_a_refused_page_keeps_the_reading_tesseract_made_of_it(recogniser):
    body = _scan(3)
    first = D.open_document(body, ocr=D.Ocr(tesseract=True))
    assert [p.method for p in first.pages] == ["ocr"] * 3
    replies = iter(["Synthetic model reading of page 1 with ordinary words",
                    "I'm sorry, but I can't help with reading this document.",
                    "Synthetic model reading of page 3 with ordinary words"])
    again = D.open_document(body, ocr=D.Ocr(tesseract=False, vision=lambda png: next(replies),
                                            known=first.recognised))
    assert [p.method for p in again.pages] == ["vision", "ocr", "vision"]
    second = again.pages[1]
    assert again.text[second.start:second.end] == first.text[first.pages[1].start:first.pages[1].end]
    assert again.pictures_unread == 0
    assert any("kept the text it had read before for 1 page" in n for n in again.notes), again.notes


def test_records_says_a_page_the_model_refused_was_not_read(harness, monkeypatch):
    monkeypatch.setattr(D, "tesseract_path", lambda: None)   # a server without tesseract
    harness.fake_ai.default_text = "{}"
    ac = harness.login("member", email="member-refused@synthetic.test", consents=("store", "ai_processing"))
    (out,) = data(ac.upload(DOCS, [("file", ("two-pages.pdf", _scan(2), "application/pdf"))]))
    did = out["document"]["id"]
    idle()
    harness.fake_ai.add_script("Synthetic model reading of page 1 with ordinary words", purpose="records_read_picture")
    harness.fake_ai.add_script("I'm sorry, but I can't help with reading this document.",
                               purpose="records_read_picture")
    data(ac.post(f"{DOCS}/{did}/read", json={"pictures": "model"}))
    idle()
    n, got = _pages_with_words(ac, did)
    assert n == 1 and [p.get("method") for p in got["pages"]] == ["vision", "none"]
    doc = _doc(ac, did)
    assert doc["read_in_part"] is True
    notes = (doc.get("read") or {}).get("notes") or []
    assert any("1 page that is a picture was not read" in n for n in notes), notes


def test_records_does_not_call_a_refused_page_a_file_without_words(harness, monkeypatch):
    monkeypatch.setattr(D, "tesseract_path", lambda: None)
    harness.fake_ai.default_text = "{}"
    ac = harness.login("member", email="member-refused-one@synthetic.test", consents=("store", "ai_processing"))
    (out,) = data(ac.upload(DOCS, [("file", ("scan-page-1.png", _blank_scan(), "image/png"))]))
    did = out["document"]["id"]
    idle()
    harness.fake_ai.add_script("I am unable to read the text in this image.", purpose="records_read_picture")
    data(ac.post(f"{DOCS}/{did}/read", json={"pictures": "model"}))
    idle()
    assert not (data(ac.get(f"{DOCS}/{did}/text"))["text"] or "").strip()
    assert _doc(ac, did)["read_reason"] == "pictures_not_read"


# ------------------------------------------------ blank pages do not use up the kept readings
def _duplex_scan(n: int) -> bytes:
    """A scan of n pages made on both sides: the odd pages carry words (each a
    different picture), the even pages are blank backs."""
    from PIL import Image, ImageDraw

    pages = []
    for i in range(n):
        im = Image.new("L", (620, 877), 255)
        if i % 2 == 0:
            draw = ImageDraw.Draw(im)
            draw.rectangle((40 + 5 * i, 60, 240 + 5 * i, 160), fill=0)
            draw.text((40, 300), f"page {i + 1}", fill=0)
        pages.append(im)
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", resolution=75.0, save_all=True, append_images=pages[1:])
    return buf.getvalue()


def _has_ink(png: bytes) -> bool:
    from PIL import Image

    small = Image.open(io.BytesIO(png)).convert("L").resize((60, 40))
    return sum(1 for v in small.tobytes() if v < 128) > 5


@pytest.fixture()
def duplex_recogniser(monkeypatch):
    """A fake tesseract: confident words for a page with ink on it, nothing for a blank back."""
    import hashlib

    monkeypatch.setattr(D, "tesseract_path", lambda: "/synthetic/tesseract")
    monkeypatch.setattr(D, "run_tesseract", lambda png: (
        f"Synthetic recognised words for picture {hashlib.sha256(png).hexdigest()[:8]} of the scan", 92.0)
        if _has_ink(png) else ("", 0.0))


def test_model_reread_of_a_two_sided_scan_keeps_every_page_that_had_words(duplex_recogniser):
    body = _duplex_scan(40)
    first = D.open_document(body, ocr=D.Ocr(tesseract=True))
    had = [p.number for p in first.pages if p.method != "none"]
    assert had == list(range(1, 40, 2)) and len(first.recognised) == 20   # a blank back leaves no reading
    again = D.open_document(body, ocr=D.Ocr(
        tesseract=False, known=first.recognised,
        vision=lambda png: "Synthetic model reading of a scanned page with ordinary words" if _has_ink(png) else ""))
    methods = {p.number: p.method for p in again.pages}
    assert [n for n in had if methods[n] == "none"] == [], "no page lost the words it had"
    assert [methods[n] for n in had] == ["vision"] * 6 + ["ocr"] * 14
    for n in had[6:]:   # the page's own earlier words, not another page's
        now, then = again.pages[n - 1], first.pages[n - 1]
        assert again.text[now.start:now.end] == first.text[then.start:then.end]
    assert len(again.recognised) == 20, "every kept reading is still kept for the next reading"
    assert any("kept the text it had read before for 14 pages" in n for n in again.notes), again.notes


def test_a_scan_with_no_kept_reading_past_the_model_limit_is_not_looked_up_page_after_page(monkeypatch):
    """The other side of the allowance: once as many look-ups as there are kept
    readings have found nothing, the remaining pages are not drawn for a look-up."""
    drawn = []
    real = D._png
    monkeypatch.setattr(D, "_png", lambda img: (drawn.append(1), real(img))[1])
    known = {"0" * 64: ["Synthetic words of a picture that is not in this file", 92.0],
             "1" * 64: ["Synthetic words of another picture that is not in this file", 92.0]}
    opened = D.open_document(_duplex_scan(30), ocr=D.Ocr(
        tesseract=False, known=known, vision=lambda png: "Synthetic model reading with ordinary words"))
    assert len(drawn) == D.MAX_VISION_PAGES + len(known)
    assert opened.pictures_unread == 30 - D.MAX_VISION_PAGES


def test_records_model_reread_of_a_two_sided_scan_gives_each_kept_page_one_note(duplex_recogniser, harness):
    harness.fake_ai.default_text = "Synthetic model reading of a scanned page with ordinary words"
    ac = harness.login("member", email="member-duplex@synthetic.test", consents=("store", "ai_processing"))
    (out,) = data(ac.upload(DOCS, [("file", ("two-sided-scan.pdf", _duplex_scan(32), "application/pdf"))]))
    did = out["document"]["id"]
    idle()
    data(ac.post(f"{DOCS}/{did}/read", json={"ai": False}))   # tesseract reads the 16 pages with words
    idle()
    before = data(ac.get(f"{DOCS}/{did}/text"))
    had = [p["n"] for p in before["pages"] if p["end"] > p["start"]]
    assert had == list(range(1, 32, 2))
    data(ac.post(f"{DOCS}/{did}/read", json={"pictures": "model"}))
    idle()
    got = data(ac.get(f"{DOCS}/{did}/text"))
    pages = {p["n"]: p for p in got["pages"]}
    assert all(pages[n]["end"] > pages[n]["start"] for n in had)
    assert [pages[n].get("method") for n in had] == ["vision"] * 6 + ["ocr"] * 10
    notes = (_doc(ac, did).get("read") or {}).get("notes") or []
    assert any("kept the text it had read before for 10 pages" in n for n in notes), notes
    assert not any("found no words on kept the text" in n for n in notes), notes
