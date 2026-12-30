"""parse.py — table-aware text extraction (wave 1: text layer only).

PDF: pdfminer.six extract_pages -> LTTextLineHorizontal clustering by
y-center (tolerance 3pt) -> rows sorted by x -> cells joined with " | ".
Text: passthrough with newline normalization.

No OCR here. Wave-2 OCR goes through ocr_backend.OcrBackend only.
"""
from __future__ import annotations

import io
import re
from pdfminer.high_level import extract_pages
from pdfminer.layout import LTTextContainer, LTTextLineHorizontal

ROW_TOL = 3.0


def _pdf_rows(data: bytes) -> tuple[list[str], int]:
    lines: list[tuple[float, float, str]] = []  # (y, x0, text)
    pages = 0
    for page_layout in extract_pages(io.BytesIO(data)):
        pages += 1
        for element in page_layout:
            if isinstance(element, LTTextContainer):
                for obj in element:
                    if isinstance(obj, LTTextLineHorizontal):
                        txt = obj.get_text().strip()
                        if txt:
                            lines.append((round(obj.y1, 1), obj.x0, txt))
            elif isinstance(element, LTTextLineHorizontal):
                txt = element.get_text().strip()
                if txt:
                    lines.append((round(element.y1, 1), element.x0, txt))
    if not lines:
        return [], pages
    # cluster by y (descending = top of page first)
    lines.sort(key=lambda t: (-t[0], t[1]))
    rows: list[str] = []
    cur_band: list[tuple[float, str]] = []
    cur_y = None
    for y, x, txt in lines:
        if cur_y is None or abs(y - cur_y) <= ROW_TOL:
            cur_band.append((x, txt))
            cur_y = y if cur_y is None else (cur_y + y) / 2
        else:
            cur_band.sort()
            rows.append(" | ".join(t for _, t in cur_band))
            cur_band = [(x, txt)]
            cur_y = y
    if cur_band:
        cur_band.sort()
        rows.append(" | ".join(t for _, t in cur_band))
    return rows, pages


def normalize_text(raw: str) -> str:
    txt = raw.replace("\r\n", "\n").replace("\r", "\n")
    txt = re.sub(r"[ \t]+\n", "\n", txt)
    return txt.strip() + "\n"


def parse_document(data: bytes, filename: str = "") -> dict:
    """Return {text, pages, has_text_layer, mode}."""
    if filename.lower().endswith(".pdf") or data[:5] == b"%PDF-":
        rows, pages = _pdf_rows(data)
        if rows:
            return {"text": "\n".join(rows) + "\n", "pages": pages,
                    "has_text_layer": True, "mode": "pdf-textlayer"}
        # no text layer: wave-1 refuses, wave-2 OCR via ocr_backend
        from ocr_backend import get_ocr_backend
        backend = get_ocr_backend()
        if backend.available():
            txt = backend.extract(data)
            return {"text": normalize_text(txt), "pages": pages,
                    "has_text_layer": False, "mode": "ocr:" + backend.name}
        return {"text": "", "pages": pages, "has_text_layer": False, "mode": "no-text-layer"}
    return {"text": normalize_text(data.decode("utf-8", errors="replace")),
            "pages": 1, "has_text_layer": True, "mode": "text"}


def find_span(text: str, name: str, value: str) -> dict | None:
    """Locate {line, value_start, value_end} for name/value on the same line."""
    for i, line in enumerate(text.splitlines()):
        if name.lower() not in line.lower():
            continue
        idx = line.find(value)
        if idx >= 0:
            # absolute offsets in text
            start = sum(len(l) + 1 for l in text.splitlines()[:i]) + idx
            return {"line_no": i, "line": line.strip(),
                    "value_start": start, "value_end": start + len(value)}
        # tolerant: search value case-insensitive
        m = re.search(re.escape(value), line, re.IGNORECASE)
        if m:
            start = sum(len(l) + 1 for l in text.splitlines()[:i]) + m.start()
            return {"line_no": i, "line": line.strip(),
                    "value_start": start, "value_end": start + m.end()}
    return None


def detect_row_conflicts(text: str) -> list[str]:
    """Deterministic table-conflict detector: pipe-delimited rows that share
    the same first cell but carry a DIFFERENT second cell (value) are a
    document-internal numeric conflict -> must go to review (never silently
    guess). Independent of any model."""
    import re as _re
    seen: dict[str, str] = {}
    conflicts: list[str] = []
    for line in text.splitlines():
        cells = [c.strip() for c in line.split("|")]
        if len(cells) < 2 or not cells[0]:
            continue
        # same normalization as fuse.norm_name so forced names match fuse keys
        name = _re.sub(r"\s+", " ", _re.sub(r"[^a-z0-9 ]+", " ", cells[0].lower())).strip()
        value = cells[1]
        if not _re.search(r"\d", value):
            continue
        if name in seen and seen[name] != value:
            if name not in conflicts:
                conflicts.append(name)
        elif name not in seen:
            seen[name] = value
    return conflicts


_URGENCY_LINE_RE = re.compile(r"(?im)^\s*(?:urgency|priority)\s*[:\-]\s*([a-z][a-z\- ]{0,40})")
_FOLLOWUP_LINE_RE = re.compile(r"(?im)^\s*follow-?\s*up\s*[:\-]\s*(.{3,200})$")
_FU_INTERVAL_RE = re.compile(r"(?i)\b(\d+(?:\.\d+)?)\s*(day|week|month|year)s?\b")
_FU_PRIORITY_RE = re.compile(r"(?i)\b(routine|urgent|semi-urgent|stat|asap)\b")
_JOINT_RE = re.compile(
    r"(?i)\b(left|right|bilateral)[\s-]+(ankle|elbow|knee|shoulder|hip|ankle|"
    r"foot|hand|distal radius|proximal radius|distal femur|proximal tibia)\b")
_FU_UNIT = {"day": "d", "week": "wk", "month": "mo", "year": "y"}


def detect_radiology_axes(text: str) -> list[dict]:
    """RECORDS-FIX B2/B3 deterministic backstop: direct reads of PRINTED
    radiology-axis statements (an URGENCY: line, a FOLLOW-UP: line with
    interval + routine/urgent word, an explicit laterality phrase like
    'left ankle'). These are reads of the printed word, not model output;
    fuse uses them ONLY when both voters are silent on that axis (then
    they ride the provisional bucket, flagged, never confirmed, never
    dropped). General patterns — no fixture strings."""
    out: list[dict] = []
    m = _URGENCY_LINE_RE.search(text)
    if m:
        word = m.group(1).strip().rstrip(".,;")
        out.append({"type": "urgency", "name": "Urgency", "value": word,
                    "unit": None, "ref_range": None, "flag": None,
                    "stated": word, "derived": None})
    m = _FOLLOWUP_LINE_RE.search(text)
    if m:
        line = m.group(1).strip()
        iv = _FU_INTERVAL_RE.search(line)
        pr = _FU_PRIORITY_RE.search(line)
        if iv or pr:
            it = {"type": "follow_up_interval", "name": "Follow-up interval",
                  "value": line, "unit": None, "ref_range": None, "flag": None}
            if iv:
                it["interval"] = iv.group(1)
                it["interval_unit"] = _FU_UNIT.get(iv.group(2).lower(), "mo")
            if pr:
                p = pr.group(1).lower()
                it["routine_urgent"] = ("routine" if p == "routine" else "urgent")
            out.append(it)
    seen_lat: set[tuple[str, str]] = set()
    for jm in _JOINT_RE.finditer(text):
        side, part = jm.group(1).lower(), jm.group(2).lower()
        if (side, part) in seen_lat:
            continue
        seen_lat.add((side, part))
        out.append({"type": "laterality",
                    "name": f"Laterality ({part})", "value": side,
                    "unit": None, "ref_range": None, "flag": None,
                    "laterality": side})
    return out


def detect_collected_datetime(text: str) -> str | None:
    """Effective time as a FHIR UTC INSTANT (Z required). FIX-APP-1
    (close-out completion): DocumentReference.date is type `instant` —
    Medplum rejects bare dates AND naive "T07:15:00" (proven on :18800:
    400 "Invalid instant format" / 400 / 201-with-Z). Sibling seat fixed the
    Collected branch; the date-only fallback still returned a bare date and
    would 400 the same way. Synthetic print times recorded as UTC; never
    silently shifted."""
    m = re.search(r"Collected:\s*(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})", text)
    if m:
        return f"{m.group(1)}T{m.group(2)}:00Z"
    m = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    return f"{m.group(1)}T00:00:00Z" if m else None
