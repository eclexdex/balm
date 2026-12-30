"""Synthetic documents for the records tests, built in memory.

Every name, date, number and finding below is invented. Nothing here is read
from a file and nothing is written to one; the hostile documents are small
(the point of each is what it claims, not how big it is).
"""
from __future__ import annotations

import io
import json
import zipfile

CLINIC_NOTE = """Northfield Family Clinic (synthetic)
Office Visit Note

Patient: Test Person (synthetic)
Date of Service: 03/04/2026
Provider: Dr. Avery Example, MD

Chief Complaint: Cough for three weeks.

History of Present Illness:
The patient reports a dry cough for three weeks with no fever.

Allergies:
- Penicillin (rash)
- Latex

Current Medications:
- Lisinopril 10 mg tablet, once daily
- Metformin 500 mg tablet, twice daily with meals

Assessment:
1. Acute bronchitis
2. Essential hypertension, stable

Plan:
Chest X-ray ordered. Return in two weeks if the cough persists.
"""

DISCHARGE_SUMMARY = """Lakeside General Hospital (synthetic)
DISCHARGE SUMMARY

Patient: Test Person (synthetic)
Admission Date: 03/10/2026
Discharge Date: 03/14/2026
Attending Physician: Dr. Jordan Sample, MD

Discharge Diagnoses:
1. Community-acquired pneumonia
2. Type 2 diabetes mellitus

Hospital Course:
The patient was admitted with fever and shortness of breath and treated with
intravenous antibiotics. Oxygen was weaned by day three.

Procedures:
- Chest X-ray 03/10/2026

Discharge Medications:
- Amoxicillin-clavulanate 875 mg tablet, twice daily for 5 days
- Metformin 500 mg tablet, twice daily
- Albuterol inhaler, 2 puffs every 4 hours as needed

Allergies: No known drug allergies

Follow-up: Primary care in one week.
"""

LAB_REPORT = """Synthetic Reference Laboratory
LABORATORY REPORT

Patient: Test Person (synthetic)
Collected: 03/02/2026
Test Result Units Reference Range Flag
Glucose 112 mg/dL 70-99 H
Hemoglobin A1c 6.1 % 4.0-5.6 H
Creatinine 0.9 mg/dL 0.6-1.3
Sodium 140 mmol/L 135-145
Potassium 4.2 mmol/L 3.5-5.1
"""

IMAGING_REPORT = """Synthetic Imaging Center
RADIOLOGY REPORT

Exam: CT Chest with contrast
Date of Exam: 03/11/2026
Indication: Cough and fever.
Technique: Axial images of the chest were obtained after intravenous contrast.
Comparison: None.
Findings: A 1.2 cm nodule in the right lower lobe. No pleural effusion.
Impression: Right lower lobe nodule, 1.2 cm. Follow-up CT in three months is suggested.
Radiologist: Dr. Casey Reader, MD
"""

PATHOLOGY_REPORT = """Synthetic Pathology Associates
SURGICAL PATHOLOGY REPORT

Collected: 02/20/2026
Specimen: Skin, left forearm, shave biopsy
Gross Description: A tan fragment of skin measuring 0.6 cm.
Microscopic Description: Sections show nests of basaloid cells with peripheral palisading.
Final Diagnosis:
Basal cell carcinoma, nodular type. Margins are free of tumor.
Pathologist: Dr. Morgan Slide, MD
"""

MED_LIST = """Current Medication List (synthetic)
Printed: 01/15/2026

Atorvastatin 20 mg tablet - take 1 tablet by mouth at bedtime
Levothyroxine 50 mcg tablet - take 1 tablet by mouth every morning
Vitamin D3 1000 units capsule - take 1 capsule daily
"""

IMMUNISATIONS = """Immunization Record (synthetic)

Vaccine Date Given
Influenza vaccine 10/02/2025
Tdap 06/15/2021
COVID-19 vaccine 11/20/2024
"""

BILL = """Lakeside General Hospital (synthetic)
PATIENT STATEMENT

Statement Date: 04/01/2026
Account Number: SYN-000123
Total Charges: $1,240.00
Insurance Payment: $990.00
Amount Due: $250.00
Please pay by the due date. Deductible and copay information is on the back.
"""

LETTER = """Northfield Family Clinic (synthetic)
March 6, 2026

Dear Dr. Sample,

Thank you for seeing this patient, whom I am referring for evaluation of a
persistent cough. Please do not hesitate to contact me with any questions.

Sincerely,
Dr. Avery Example, MD
"""


# ------------------------------------------------------------------ PDF
def pdf(pages: list[list[str]] | list[str], *, claimed_pages: int | None = None) -> bytes:
    """A PDF with a real text layer (Courier, no embedded font), written by
    hand. `pages` is a list of pages (each a list of lines) or one page's lines.
    `claimed_pages` overstates the page count in the page tree (a hostile
    header: the pages it promises do not exist)."""
    if pages and isinstance(pages[0], str):
        pages = [pages]  # type: ignore[list-item]
    objects: list[bytes] = [b"", b""]  # catalog and page tree, filled in below
    kids = []
    for lines in pages:  # type: ignore[assignment]
        ops = ["BT", "/F1 10 Tf", "14 TL", "54 760 Td"]
        for line in lines:
            text = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"({text}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1", "replace")
        page_no = len(objects) + 1
        kids.append(page_no)
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents "
                       + str(page_no + 1).encode() + b" 0 R /Resources << /Font << /F1 "
                       + b"FONTREF 0 R >> >> >>")
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    font_no = len(objects) + 1
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>")
    objects = [o.replace(b"FONTREF", str(font_no).encode()) for o in objects]
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    count = claimed_pages if claimed_pages is not None else len(kids)
    objects[1] = (b"<< /Type /Pages /Kids [" + b" ".join(str(k).encode() + b" 0 R" for k in kids)
                  + b"] /Count " + str(count).encode() + b" >>")
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += str(number).encode() + b" 0 obj\n" + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (b"trailer\n<< /Size " + str(len(objects) + 1).encode() + b" /Root 1 0 R >>\nstartxref\n"
            + str(xref).encode() + b"\n%%EOF\n")
    return bytes(out)


def text_pdf(text: str) -> bytes:
    return pdf(text.strip().split("\n"))


# ------------------------------------------------------------------ pictures
def picture(text: str, fmt: str = "PNG", *, size: int = 30, width: int = 1500):
    """A white page with the text drawn on it, as a PIL image."""
    from PIL import Image, ImageDraw, ImageFont

    lines = text.strip().split("\n")
    font = ImageFont.load_default(size=size)
    img = Image.new("RGB", (width, 60 + int(size * 1.5) * len(lines)), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        draw.text((40, 30 + int(size * 1.5) * i), line, font=font, fill=(0, 0, 0))
    return img


def image_bytes(text: str, fmt: str = "PNG", **kw) -> bytes:
    buf = io.BytesIO()
    img = picture(text, **kw)
    if fmt == "GIF":
        img = img.convert("P")
    img.save(buf, fmt)
    return buf.getvalue()


def scanned_pdf(text: str) -> bytes:
    """A PDF whose only page is a picture of the text (no text layer)."""
    buf = io.BytesIO()
    picture(text).save(buf, "PDF", resolution=150.0)
    return buf.getvalue()


# ------------------------------------------------------------------ office files
def _zip(files: dict[str, bytes | str], *, stored_first: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if stored_first is not None:
            zf.writestr(zipfile.ZipInfo("mimetype"), stored_first, zipfile.ZIP_STORED)
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def docx(text: str, *, table: list[list[str]] | None = None, header: str = "") -> bytes:
    paras = "".join(
        f'<w:p><w:pPr><w:tabs><w:tab w:val="left" w:pos="720"/></w:tabs></w:pPr>'
        f'<w:r><w:t xml:space="preserve">{_esc(line)}</w:t></w:r></w:p>'
        for line in text.strip().split("\n"))
    tbl = ""
    if table:
        rows = "".join("<w:tr>" + "".join(
            f"<w:tc><w:p><w:r><w:t>{_esc(c)}</w:t></w:r></w:p></w:tc>" for c in row) + "</w:tr>" for row in table)
        tbl = f"<w:tbl>{rows}</w:tbl>"
    body = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{W}"><w:body>{paras}{tbl}</w:body></w:document>'
    files = {
        "[Content_Types].xml": '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "word/document.xml": body,
    }
    if header:
        files["word/header1.xml"] = (f'<?xml version="1.0"?><w:hdr xmlns:w="{W}"><w:p><w:r><w:t>{_esc(header)}'
                                     f'</w:t></w:r></w:p></w:hdr>')
    return _zip(files)


T = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
O = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
TB = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"


def odt(text: str) -> bytes:
    paras = "".join(f"<text:p>{_esc(line)}</text:p>" for line in text.strip().split("\n"))
    content = (f'<?xml version="1.0"?><office:document-content xmlns:office="{O}" xmlns:text="{T}">'
               f"<office:body><office:text>{paras}</office:text></office:body></office:document-content>")
    return _zip({"content.xml": content}, stored_first="application/vnd.oasis.opendocument.text")


def ods(rows: list[list[str]], *, sheet: str = "Results", repeat: int | None = None) -> bytes:
    body = ""
    for row in rows:
        cells = "".join(f'<table:table-cell office:value-type="string"><text:p>{_esc(c)}</text:p>'
                        f"</table:table-cell>" for c in row)
        body += f"<table:table-row>{cells}</table:table-row>"
    if repeat:
        body += (f'<table:table-row table:number-rows-repeated="{repeat}">'
                 f'<table:table-cell table:number-columns-repeated="{repeat}"/></table:table-row>')
    content = (f'<?xml version="1.0"?><office:document-content xmlns:office="{O}" xmlns:text="{T}" '
               f'xmlns:table="{TB}"><office:body><office:spreadsheet><table:table table:name="{sheet}">'
               f"{body}</table:table></office:spreadsheet></office:body></office:document-content>")
    return _zip({"content.xml": content}, stored_first="application/vnd.oasis.opendocument.spreadsheet")


S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def xlsx(rows: list[list], *, sheet: str = "Labs", date_cells: dict[str, int] | None = None) -> bytes:
    """Strings go through the shared-strings table; numbers are written as
    numbers. `date_cells` maps a cell reference ("B2") to an Excel day number
    written with a date style."""
    shared: list[str] = []
    out_rows = ""
    for r, row in enumerate(rows, 1):
        cells = ""
        for c, value in enumerate(row):
            ref = chr(65 + c) + str(r)
            if date_cells and ref in date_cells:
                cells += f'<c r="{ref}" s="1"><v>{date_cells[ref]}</v></c>'
            elif isinstance(value, (int, float)):
                cells += f'<c r="{ref}"><v>{value}</v></c>'
            elif value != "":
                if value not in shared:
                    shared.append(value)
                cells += f'<c r="{ref}" t="s"><v>{shared.index(value)}</v></c>'
        out_rows += f'<row r="{r}">{cells}</row>'
    sst = "".join(f"<si><t>{_esc(s)}</t></si>" for s in shared)
    return _zip({
        "[Content_Types].xml": '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "xl/workbook.xml": (f'<?xml version="1.0"?><workbook xmlns="{S}" xmlns:r="{R}"><sheets>'
                            f'<sheet name="{sheet}" sheetId="1" r:id="rId1"/></sheets></workbook>'),
        "xl/_rels/workbook.xml.rels": ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/'
                                       'package/2006/relationships"><Relationship Id="rId1" Type="x" '
                                       'Target="worksheets/sheet1.xml"/></Relationships>'),
        "xl/styles.xml": (f'<?xml version="1.0"?><styleSheet xmlns="{S}"><cellXfs count="2"><xf numFmtId="0"/>'
                          f'<xf numFmtId="14"/></cellXfs></styleSheet>'),
        "xl/sharedStrings.xml": f'<?xml version="1.0"?><sst xmlns="{S}">{sst}</sst>',
        "xl/worksheets/sheet1.xml": (f'<?xml version="1.0"?><worksheet xmlns="{S}"><sheetData>{out_rows}'
                                     f"</sheetData></worksheet>"),
    })


def rtf(text: str) -> bytes:
    body = "\\par ".join(line.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
                         for line in text.strip().split("\n"))
    return ("{\\rtf1\\ansi\\ansicpg1252\\deff0{\\fonttbl{\\f0\\fswiss Helvetica;}}"
            "{\\colortbl;\\red0\\green0\\blue0;}{\\*\\generator Synthetic;}"
            "{\\pict\\pngblip 89504e470d0a1a0a}\\f0\\fs24 " + body + " Caf\\'e9 \\u8364? 5}").encode("ascii")


def html(text: str, *, script: str = "", table: list[list[str]] | None = None) -> bytes:
    paras = "".join(f"<p>{_esc(line)}</p>" for line in text.strip().split("\n") if line.strip())
    tbl = ""
    if table:
        tbl = "<table>" + "".join("<tr>" + "".join(f"<td>{_esc(c)}</td>" for c in row) + "</tr>"
                                  for row in table) + "</table>"
    return (f"<!DOCTYPE html><html><head><title>Synthetic record</title><style>p{{color:red}}</style>"
            f"<script>{script}</script></head><body>{paras}{tbl}"
            f'<img src="http://tracker.example.invalid/pixel.png"><iframe src="http://evil.example.invalid/">'
            f"</iframe></body></html>").encode()


def eml(body: str, *, subject: str = "Your visit summary (synthetic)", attachments=()) -> bytes:
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"] = "clinic@example.test"
    msg["To"] = "person@example.test"
    msg["Subject"] = subject
    msg["Date"] = "Wed, 04 Mar 2026 10:00:00 -0500"
    msg["Message-ID"] = "<synthetic-1@example.test>"
    msg.set_content(body)
    for name, data, mime in attachments:
        main, _, sub = mime.partition("/")
        msg.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return msg.as_bytes()


def ccda() -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <title>Continuity of Care Document (synthetic)</title>
  <effectiveTime value="20260314103000-0500"/>
  <recordTarget><patientRole><patient><name><given>Test</given><family>Person</family></name></patient></patientRole></recordTarget>
  <custodian><assignedCustodian><representedCustodianOrganization><name>Lakeside General Hospital (synthetic)</name></representedCustodianOrganization></assignedCustodian></custodian>
  <component><structuredBody>
    <component><section>
      <code code="48765-2" codeSystem="2.16.840.1.113883.6.1"/>
      <title>Allergies</title>
      <text><table><thead><tr><th>Substance</th><th>Reaction</th></tr></thead>
        <tbody><tr><td ID="alg1">Penicillin</td><td>Hives</td></tr></tbody></table></text>
      <entry><act classCode="ACT" moodCode="EVN"><entryRelationship typeCode="SUBJ">
        <observation classCode="OBS" moodCode="EVN">
          <effectiveTime><low value="20190501"/></effectiveTime>
          <participant typeCode="CSM"><participantRole classCode="MANU"><playingEntity classCode="MMAT">
            <code code="7980" codeSystem="2.16.840.1.113883.6.88" displayName="Penicillin">
              <originalText><reference value="#alg1"/></originalText></code>
          </playingEntity></participantRole></participant>
        </observation></entryRelationship></act></entry>
    </section></component>
    <component><section>
      <code code="10160-0" codeSystem="2.16.840.1.113883.6.1"/>
      <title>Medications</title>
      <text><list><item ID="med1">Lisinopril 10 mg tablet, once daily</item><item ID="med2">Aspirin 81 mg tablet (stopped)</item></list></text>
      <entry><substanceAdministration classCode="SBADM" moodCode="EVN">
        <statusCode code="active"/>
        <effectiveTime xsi:type="IVL_TS"><low value="20250110"/></effectiveTime>
        <consumable><manufacturedProduct><manufacturedMaterial>
          <code code="314076" codeSystem="2.16.840.1.113883.6.88" displayName="Lisinopril 10 MG Oral Tablet">
            <originalText><reference value="#med1"/></originalText></code>
        </manufacturedMaterial></manufacturedProduct></consumable>
      </substanceAdministration></entry>
      <entry><substanceAdministration classCode="SBADM" moodCode="EVN">
        <statusCode code="completed"/>
        <effectiveTime xsi:type="IVL_TS"><low value="20240101"/><high value="20240601"/></effectiveTime>
        <consumable><manufacturedProduct><manufacturedMaterial>
          <code code="243670" codeSystem="2.16.840.1.113883.6.88" displayName="Aspirin 81 MG Oral Tablet">
            <originalText><reference value="#med2"/></originalText></code>
        </manufacturedMaterial></manufacturedProduct></consumable>
      </substanceAdministration></entry>
    </section></component>
    <component><section>
      <code code="11450-4" codeSystem="2.16.840.1.113883.6.1"/>
      <title>Problems</title>
      <text><list><item ID="prob1">Essential hypertension</item></list></text>
      <entry><act classCode="ACT" moodCode="EVN"><entryRelationship typeCode="SUBJ">
        <observation classCode="OBS" moodCode="EVN">
          <effectiveTime><low value="20220315"/></effectiveTime>
          <value xsi:type="CD" code="59621000" codeSystem="2.16.840.1.113883.6.96" displayName="Essential hypertension"/>
        </observation></entryRelationship></act></entry>
    </section></component>
    <component><section>
      <code code="11369-6" codeSystem="2.16.840.1.113883.6.1"/>
      <title>Immunizations</title>
      <text><list><item>Influenza vaccine, 2025-10-02</item></list></text>
      <entry><substanceAdministration classCode="SBADM" moodCode="EVN">
        <statusCode code="completed"/>
        <effectiveTime value="20251002"/>
        <consumable><manufacturedProduct><manufacturedMaterial>
          <code code="140" codeSystem="2.16.840.1.113883.12.292" displayName="Influenza vaccine"/>
        </manufacturedMaterial></manufacturedProduct></consumable>
      </substanceAdministration></entry>
    </section></component>
    <component><section>
      <code code="47519-4" codeSystem="2.16.840.1.113883.6.1"/>
      <title>Procedures</title>
      <text><list><item>Colonoscopy, 2024-05-06</item></list></text>
      <entry><procedure classCode="PROC" moodCode="EVN">
        <code code="73761001" codeSystem="2.16.840.1.113883.6.96" displayName="Colonoscopy"/>
        <statusCode code="completed"/>
        <effectiveTime value="20240506"/>
      </procedure></entry>
    </section></component>
    <component><section>
      <code code="46240-8" codeSystem="2.16.840.1.113883.6.1"/>
      <title>Encounters</title>
      <text><list><item>Office visit, 2026-03-04, Northfield Family Clinic (synthetic)</item></list></text>
      <entry><encounter classCode="ENC" moodCode="EVN">
        <code code="99213" codeSystem="2.16.840.1.113883.6.12" displayName="Office visit"/>
        <effectiveTime value="20260304"/>
      </encounter></entry>
    </section></component>
  </structuredBody></component>
</ClinicalDocument>""".encode()


def fhir_bundle() -> bytes:
    return json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [
        {"resource": {"resourceType": "Patient", "id": "synth-1", "name": [{"text": "Test Person"}]}},
        {"resource": {"resourceType": "Condition", "clinicalStatus": {"coding": [{"code": "active"}]},
                      "code": {"coding": [{"system": "http://snomed.info/sct", "code": "195967001",
                                           "display": "Asthma (synthetic)"}]}, "onsetDateTime": "2019-05-01"}},
        {"resource": {"resourceType": "MedicationStatement", "status": "active",
                      "medicationCodeableConcept": {"text": "Salbutamol inhaler (synthetic)"},
                      "effectiveDateTime": "2020-01-15"}},
        {"resource": {"resourceType": "Encounter", "status": "finished",
                      "type": [{"text": "Office visit (synthetic)"}],
                      "period": {"start": "2026-03-04T09:00:00Z"}}},
    ]}).encode()


def archive(files: dict[str, bytes]) -> bytes:
    return _zip(files)


# ------------------------------------------------------------------ hostile documents
def billion_laughs() -> bytes:
    """Entity expansion: ten entities, each ten of the one before."""
    ents = '<!ENTITY a0 "aaaaaaaaaa">' + "".join(
        f'<!ENTITY a{i} "{("&a" + str(i - 1) + ";") * 10}">' for i in range(1, 10))
    return f'<?xml version="1.0"?><!DOCTYPE bomb [{ents}]><bomb>&a9;</bomb>'.encode()


def external_entity() -> bytes:
    return (b'<?xml version="1.0"?><!DOCTYPE note [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            b"<note>&xxe;</note>")


def docx_with_entities() -> bytes:
    body = (f'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x "expanded">]><w:document xmlns:w="{W}"><w:body>'
            f"<w:p><w:r><w:t>&x;</w:t></w:r></w:p></w:body></w:document>")
    return _zip({"word/document.xml": body})


def zip_bomb(megabytes: int = 64) -> bytes:
    """A small archive whose one entry unpacks to `megabytes` MB of zeros."""
    return _zip({"big.txt": b"\0" * (megabytes * 1024 * 1024)})


def lying_zip() -> bytes:
    """An archive whose entry states a small size and holds far more: the size
    fields of the entry are rewritten after the archive is built."""
    data = bytearray(_zip({"notes.txt": b"A" * (2 * 1024 * 1024)}))
    big = (2 * 1024 * 1024).to_bytes(4, "little")
    small = (10).to_bytes(4, "little")
    for marker, offset in ((b"PK\x03\x04", 22), (b"PK\x01\x02", 24)):
        at = data.find(marker)
        assert data[at + offset:at + offset + 4] == big
        data[at + offset:at + offset + 4] = small
    return bytes(data)


def deep_xml(depth: int = 5000) -> bytes:
    return ("<?xml version='1.0'?>" + "<a>" * depth + "x" + "</a>" * depth).encode()


def locked_pdf() -> bytes:
    """A PDF whose trailer names a standard security handler, so opening it
    needs a password nobody has."""
    import re

    base = pdf(["This page is behind a password"])
    body = base[:base.index(b"xref\n")]
    number = body.count(b" 0 obj\n") + 1
    body += (str(number).encode() + b" 0 obj\n<< /Filter /Standard /V 1 /R 2 /O <" + b"11" * 32 + b"> /U <"
             + b"22" * 32 + b"> /P -44 >>\nendobj\n")
    offsets = [m.start() for m in re.finditer(rb"(?m)^\d+ 0 obj\n", body)]
    out = bytearray(body)
    xref = len(out)
    out += b"xref\n0 " + str(len(offsets) + 1).encode() + b"\n0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (b"trailer\n<< /Size " + str(len(offsets) + 1).encode() + b" /Root 1 0 R /Encrypt "
            + str(number).encode() + b" 0 R /ID [<0123456789abcdef0123456789abcdef>"
            b"<0123456789abcdef0123456789abcdef>] >>\nstartxref\n" + str(xref).encode() + b"\n%%EOF\n")
    return bytes(out)


def huge_png(side: int = 50000) -> bytes:
    """A PNG header that states an enormous picture (nothing behind it)."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", side, side, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\0" * 64)) + chunk(b"IEND", b"")


def dicom(*, modality: str = "CR", day: str = "20260910",
          description: str = "Synthetic chest radiograph") -> bytes:
    """One invented greyscale picture as a DICOM file (64 x 64, 16 bit)."""
    import numpy as np
    from pydicom.dataset import Dataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, generate_uid

    sop_class, sop_uid = "1.2.840.10008.5.1.4.1.1.1", generate_uid(prefix="2.25.9100.")
    ds = Dataset()
    ds.file_meta = FileMetaDataset()
    ds.file_meta.MediaStorageSOPClassUID = sop_class
    ds.file_meta.MediaStorageSOPInstanceUID = sop_uid
    ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds.SOPClassUID, ds.SOPInstanceUID = sop_class, sop_uid
    ds.StudyInstanceUID = generate_uid(prefix="2.25.9200.")
    ds.SeriesInstanceUID = generate_uid(prefix="2.25.9300.")
    ds.Modality, ds.StudyDate, ds.SeriesDate = modality, day, day
    ds.BodyPartExamined = "CHEST"
    ds.StudyDescription = description
    ds.SeriesDescription = description
    ds.PatientName, ds.PatientID, ds.PatientBirthDate = "SYNTHETIC^RECORDS", "SYN-RECORDS", ""
    ds.SeriesNumber, ds.InstanceNumber = 1, 1
    ds.Rows, ds.Columns = 64, 64
    ds.PhotometricInterpretation, ds.SamplesPerPixel = "MONOCHROME2", 1
    ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation = 16, 16, 15, 0
    ds.PixelData = (np.arange(64 * 64, dtype=np.uint16) % 4096).tobytes()
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    return buf.getvalue()
