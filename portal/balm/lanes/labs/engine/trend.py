"""balm.lanes.labs.engine.trend — reading a results table by where things sit.

A cumulative results table prints one test per block and one column per date:

    Component        Apr 12, 2025   Aug 3, 2025   Oct 1, 2025
    Sodium           140 mmol/L     146 mmol/L    141 mmol/L
    Normal Range:                   High
    136 - 145 mmol/L

(Epic MyChart's "Result Trends" printout; hospital cumulative reports print the
same table.) Its text layer comes out of pdfium cell by cell: the name, the
range and the unit on lines of their own, the values of a row broken over
several lines, and the High/Low words gathered at the foot of the page. Read
line by line it is a list of fragments (voter A found 245 rows in an 11-page
printout and not one test). So this reader works from each word's position
(pdf_text.Word): the header row gives each date's column, a test's block runs
from its name down to the next name, and a value belongs to the date whose
column it sits in. A cell nothing can be read from, or that holds two values,
is left out with a note (never guessed). A column without a value is a date
the test was not done.

layout_text() renders a page the same way for the model voter: rows by
position, columns kept apart by spaces, as a person sees the page.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import analytes, parse
from .loinc_table import PANEL_RE, clean_label
from .pdf_text import MONTHS, Word
from .rows import DocText, Row
from .units import lookup_unit
from .values import match_phrase, parse_flag, parse_range

_RANGE_START_RE = re.compile(
    r"(?i)^(?:normal|standard|reference|ref\.?|your)?\s*(?:range|interval|ranges)\s*:?\s*")
_DATE_WORD_RE = re.compile(r"^\d{1,2}/\d{1,2}/(?:\d{2}|\d{4})$|^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"(?i)^\d{1,2}:\d{2}(?::\d{2})?(?:am|pm)?$|^(?:am|pm)$")
_HEADER_LEFT_RE = re.compile(r"(?i)^(component|test|test name|analyte|lab|result|results)$")


@dataclass
class _Col:
    iso: str | None
    x0: float
    x1: float
    # "date", or a "unit" / "range" column printed right of the dates (a hospital
    # cumulative report: "10/12/26 10/13/26 10/14/26 Units Ref Range")
    kind: str = "date"

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class _Block:
    name: list[str] = field(default_factory=list)
    range_parts: list[str] = field(default_factory=list)
    unit: str | None = None
    top: float = 0.0
    row_index: int = 0
    in_range: bool = False
    cells: dict[int, list[Word]] = field(default_factory=dict)

    def has_values(self) -> bool:
        return any(self.cells.values())


# ------------------------------------------------------------------ geometry
def rows_of(words: list[Word]) -> list[list[Word]]:
    """The page's words grouped into printed rows, top to bottom, each row
    left to right. Words whose middles are within half a line of each other
    share a row."""
    if not words:
        return []
    heights = sorted(w.height for w in words if w.height > 0) or [8.0]
    tol = max(heights[len(heights) // 2] * 0.5, 1.5)
    rows: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (w.cy, w.x0)):
        if rows and abs(w.cy - sum(x.cy for x in rows[-1]) / len(rows[-1])) <= tol:
            rows[-1].append(w)
        else:
            rows.append([w])
    for r in rows:
        r.sort(key=lambda w: w.x0)
    return rows


def _dates_in(row: list[Word]) -> list[_Col]:
    """The dates printed in a row, with the span each one covers: "Apr 12,
    2025" (three words), "4/12/2025" or "2025-04-12" (one)."""
    out: list[_Col] = []
    i = 0
    while i < len(row):
        w = row[i]
        if _DATE_WORD_RE.match(w.text):
            iso = _slash_iso(w.text)
            if iso:
                out.append(_Col(iso, w.x0, w.x1))
            i += 1
            continue
        mon = MONTHS.get(w.text.lower().rstrip(".")[:3]) if w.text[:1].isalpha() else None
        if (mon and len(w.text.rstrip(".")) <= 9 and i + 2 < len(row)
                and re.match(r"^\d{1,2},?$", row[i + 1].text) and re.match(r"^\d{4}$", row[i + 2].text)):
            d, y = int(row[i + 1].text.rstrip(",")), int(row[i + 2].text)
            if 1 <= d <= 31:
                out.append(_Col(f"{y:04d}-{mon:02d}-{d:02d}", w.x0, row[i + 2].x1))
                i += 3
                continue
        i += 1
    return out


def _slash_iso(t: str) -> str | None:
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", t)
    if m:
        return t
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$", t)
    if not m:
        return None
    mo, d, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if y < 100:
        y += 2000
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return f"{y:04d}-{mo:02d}-{d:02d}"


def _header(row: list[Word]) -> list[_Col] | None:
    """The date columns when `row` is a table's header row: two or more dates,
    with nothing but a header word ("Component", "Test") to their left."""
    cols = _dates_in(row)
    if not cols:
        return None
    left = [w for w in row if w.x1 <= cols[0].x0 + 0.5]
    named = bool(left) and bool(_HEADER_LEFT_RE.match(" ".join(w.text for w in left).strip()))
    if left and not named:
        return None
    if len(cols) < 2 and not named:  # one date needs the "Component" heading to be a table
        return None
    if any(b.x0 < a.x1 for a, b in zip(cols, cols[1:])):
        return None
    return cols + _side_columns([w for w in row if w.x0 >= cols[-1].x1 - 0.5])


_UNIT_HEAD_RE = re.compile(r"(?i)^units?$")
_RANGE_HEAD_RE = re.compile(r"(?i)^(?:ref\.?|reference|normal)?\s*(?:range|interval)s?$")


def _side_columns(right: list[Word]) -> list[_Col]:
    """The Units and reference-range columns a header prints right of its dates. Their
    words used to fall into the last date's cell: every earlier date's value had no unit,
    no printed range was kept, and a one-sided range ('<0.04') made the last cell two values
    (bug hunt 24 November). Only when every word there is such a heading."""
    out: list[_Col] = []
    i = 0
    while i < len(right):
        w = right[i]
        two = f"{w.text} {right[i + 1].text}" if i + 1 < len(right) else None
        if two and _RANGE_HEAD_RE.match(two):
            out.append(_Col(None, w.x0, right[i + 1].x1, "range"))
            i += 2
        elif _RANGE_HEAD_RE.match(w.text):
            out.append(_Col(None, w.x0, w.x1, "range"))
            i += 1
        elif _UNIT_HEAD_RE.match(w.text):
            out.append(_Col(None, w.x0, w.x1, "unit"))
            i += 1
        else:
            return []
    return out


def _column_of(w: Word, cols: list[_Col], left_edge: float) -> int | None:
    """Which date column a word is printed in (None: the name column)."""
    if w.x1 <= left_edge or w.cx < left_edge:
        return None
    best, dist = None, None
    for j, c in enumerate(cols):
        d = abs(w.cx - c.cx) if not (c.x0 - 1 <= w.cx <= c.x1 + 1) else 0.0
        if dist is None or d < dist:
            best, dist = j, d
    return best


# ------------------------------------------------------------------ reading
def read_tables(dt: DocText) -> tuple[list[Row], set[int], list[dict]]:
    """(rows, pages read as a table, notes). Pages without a dated header row
    are left to the line parser."""
    rows: list[Row] = []
    pages: set[int] = set()
    notes: list[dict] = []
    for pno, words in enumerate(dt.words or [], start=1):
        page_notes: list[dict] = []
        got = _read_page(pno, words, page_notes)
        if got:
            pages.add(pno)
            rows.extend(got)
            notes.extend(page_notes)
        # a page with a row of dates but no result read under them (a report's header box:
        # "Date Collected / Date Received / Date Reported" over three dates) is left to the
        # line parser; it used to be claimed, and nothing on it was read
    return rows, pages, notes


def _read_page(pno: int, words: list[Word], notes: list[dict]) -> list[Row] | None:
    page_rows = rows_of(words)
    out: list[Row] = []
    cols: list[_Col] | None = None
    left_edge = 0.0
    block: _Block | None = None
    panel: str | None = None
    found = False

    def close():
        nonlocal block, panel
        if block is None:
            return
        name = " ".join(block.name).strip()
        if block.has_values() and not block.range_parts and not _maps(name):
            # no range and no test this lane knows: a line printed across the
            # table (a footer, a note), not a result
            notes.append({"page": pno, "line": block.row_index, "kind": "trend_block_not_a_test"})
        elif block.has_values():
            out.extend(_block_rows(block, name, cols, pno, panel, notes))
        elif name and not block.range_parts:
            panel = name[:60]  # a heading inside the table, not a test
        block = None

    for ri, row in enumerate(page_rows):
        hdr = _header(row)
        if hdr is not None:
            close()
            cols, found = hdr, True
            left_edge = hdr[0].x0 - 6.0  # the name column ends where the first date's begins
            continue
        if cols is None:
            continue
        name_words = [w for w in row if _column_of(w, cols, left_edge) is None]
        value_words = [w for w in row if _column_of(w, cols, left_edge) is not None]
        text = " ".join(w.text for w in name_words).strip()
        # (a test's range line is looked for first: "Reference Range:" is one of the labels
        # this table prints, and also a legend line the line parser skips; skipped here, the
        # test lost its range and its values joined the next test's)
        if text and not _is_range_line(text) and (
                parse.SKIP_RE.match(text) or parse.SKIP_SEARCH_RE.search(text)):
            continue  # page header or footer printed inside the table area
        if not text and value_words and all(_TIME_RE.match(w.text) for w in value_words):
            continue  # a row of draw times under the dates
        if text:
            kind = _name_cell_kind(text, block)
            if kind == "range":
                if block is None:
                    block = _Block(top=row[0].top, row_index=ri)
                block.in_range = True
                rest = _RANGE_START_RE.sub("", text, count=1).strip()
                if rest:
                    block.range_parts.append(rest)
            elif kind == "range_more":
                block.range_parts.append(text)
            elif kind == "unit":
                block.unit = text
            else:  # a name: a new test, or the next line of a long name
                if (block is None or block.in_range or block.has_values()
                        or _maps(" ".join(block.name)) or _maps(text)):
                    close()
                    block = _Block(top=row[0].top, row_index=ri)
                    if _is_heading(text):
                        panel = text[:60]
                        block = None
                        continue
                block.name.append(text)
        if value_words:
            if block is None:
                notes.append({"page": pno, "line": ri, "kind": "trend_value_without_test"})
                continue
            for w in value_words:
                block.cells.setdefault(_column_of(w, cols, left_edge), []).append(w)
    close()
    return out if found else None


def _maps(name: str) -> bool:
    cl = clean_label(name).clean
    return bool(cl and (analytes.lookup_alias(cl) or analytes.lookup_alias_fuzzy(cl)))


def _is_heading(text: str) -> bool:
    return bool(PANEL_RE.search(text)) and text.upper() == text and not _maps(text)


def _is_range_line(text: str) -> bool:
    """The line a test's block prints its range on: "Normal Range:", "Reference Range:",
    "Standard Range:", "Ref. Range:", "Range:" (with or without the range after it)."""
    return bool(_RANGE_START_RE.match(text)
                and re.match(r"(?i)^(normal|standard|reference|ref|your|range)", text))


def _name_cell_kind(text: str, block: _Block | None) -> str:
    if _is_range_line(text):
        return "range"
    if block is not None and lookup_unit(text):
        return "unit"
    if block is not None and block.in_range and (
            re.match(r"^[<>≤≥=\-–\d.(]", text) or parse_range(text)[1]
            or re.match(r"(?i)^(negative|not detected|none|normal|clear|yellow|see|nonreactive|non-reactive)\b", text)):
        return "range_more"
    return "name"


def _range_and_unit(block: _Block) -> tuple[str | None, str | None]:
    """The block's reference range and the unit printed with it ("136 - 145
    mmol/L" over two lines, or a unit on a line of its own)."""
    toks = " ".join(block.range_parts).split()
    unit = block.unit
    if toks and unit is None:
        for k in range(len(toks) - 1, 0, -1):
            tail = " ".join(toks[k:])
            if lookup_unit(tail) and parse_range(" ".join(toks[:k]))[1]:
                unit, toks = tail, toks[:k]
                break
    rng = " ".join(toks).strip() or None
    return rng, unit


def _block_rows(block: _Block, name: str, cols, pno: int, panel, notes: list[dict]) -> list[Row]:
    rng, block_unit = _range_and_unit(block)
    # the row's own Units and Ref Range cells hold for every date's value
    side = {cols[j].kind: " ".join(w.text for line in rows_of(ws) for w in line).strip() or None
            for j, ws in block.cells.items() if cols[j].kind != "date"}
    block_unit = side.get("unit") or block_unit
    rng = side.get("range") or rng
    out: list[Row] = []
    for j, ws in sorted(block.cells.items()):
        if cols[j].kind != "date":
            continue
        ws = [w for line in rows_of(ws) for w in line]  # the cell's lines, each left to right
        flag = None
        toks: list[str] = []
        for w in ws:
            f = parse_flag(w.text)
            glued = re.match(r"^([<>]?=?\d[\d.,]*)(HH|LL|H|L)$", w.text)
            if f and not parse._is_num(w.text):
                flag = flag or f
            elif glued:  # "146H"
                toks.append(glued.group(1))
                flag = flag or glued.group(2)
            else:
                toks.append(w.text)
        if not toks:
            continue
        toks = _glue_unit(toks)
        nums = [t for t in toks if parse._is_num(t.rstrip(",;"))]
        if len(nums) > 1:
            notes.append({"page": pno, "line": block.row_index, "kind": "trend_cell_two_values"})
            continue
        if nums and parse._is_num(toks[0].rstrip(",;")):
            value = toks[0].rstrip(",;")
            unit = _unit_of(toks[1:]) or block_unit
        else:
            q = match_phrase([parse._T(t) for t in toks], 0, kind="qual")
            if not q:
                notes.append({"page": pno, "line": block.row_index, "kind": "trend_cell_unread"})
                continue
            value, unit = q[1], None
        made = parse._mk_row(name, value, unit, rng, flag, pno, block.row_index, panel, None, None)
        if made is None:
            continue
        row, _ = made
        row.collected = cols[j].iso
        out.append(row)
    return out


def _glue_unit(toks: list[str]) -> list[str]:
    """A unit wrapped inside its cell ("mL/min/" over "1.73 m2") is one unit:
    a word after one that ends in "/" belongs to it, number or not."""
    out: list[str] = []
    for t in toks:
        if out and out[-1].endswith("/") and len(out) > 1:
            out[-1] += t
        else:
            out.append(t)
    return out


def _unit_of(toks: list[str]) -> str | None:
    """The unit printed after a value: the longest leading run of its words
    that is a unit this lane knows ("mL/min/1.73 m2" -> the whole, "mmol/L"),
    else the words as printed (the unit check then asks the person)."""
    if not toks:
        return None
    for k in range(len(toks), 0, -1):
        for cand in (" ".join(toks[:k]), "".join(toks[:k])):
            if lookup_unit(cand):
                return cand
    return " ".join(toks)


# ------------------------------------------------------------- model text
def layout_text(words: list[Word]) -> str:
    """One page as it is printed: a line per row, words placed by where they
    start, so the columns of a table stay columns."""
    rows = rows_of(words)
    if not rows:
        return ""
    widths = sorted((w.x1 - w.x0) / max(len(w.text), 1) for r in rows for w in r if w.text)
    cw = max(widths[len(widths) // 2], 2.0) if widths else 5.0
    x_min = min(w.x0 for r in rows for w in r)
    lines = []
    for r in rows:
        line = ""
        for w in r:
            at = int((w.x0 - x_min) / cw)
            if line:
                at = max(at, len(line) + 1)
                if w.x0 - prev.x1 > 2.5 * cw:
                    at = max(at, len(line) + 3)
            line += " " * (at - len(line)) + w.text
            prev = w
        lines.append(line.rstrip())
    return "\n".join(lines)
