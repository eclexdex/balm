"""balm.lanes.labs.engine.csvread — CSV intake with column mapping.

Header detection is fuzzy over common spellings; an explicit mapping can be
supplied (the page sends one after asking the person). Values go through the
same downstream two-voter + normalization path as PDF text.
"""
from __future__ import annotations

import csv
import io
import re

from . import analytes
from .loinc_table import clean_label
from .rows import DocText, Row

_FIELD_HINTS = {
    "name": ("name", "test", "analyte", "test name", "component", "description",
             "analysis", "parameter", "observation"),
    "value": ("value", "result", "results", "value/result", "numeric", "amount"),
    "unit": ("unit", "units", "uom", "unit of measure"),
    "range": ("range", "reference range", "ref range", "reference_interval",
              "ref interval", "normal range", "limits", "biological reference"),
    "flag": ("flag", "flags", "interpretation", "abnormal flag", "status flag"),
    "panel": ("panel", "group", "category", "section"),
    "collected": ("collected", "collection date", "date", "datetime", "date collected",
                  "drawn", "observation date", "effective"),
}
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
US_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$")


def sniff_mapping(header: list[str]) -> dict[str, int]:
    m: dict[str, int] = {}
    low = [h.strip().lower() for h in header]
    for field, hints in _FIELD_HINTS.items():
        for hint in hints:                       # exact match first
            for i, h in enumerate(low):
                if h == hint and i not in m.values():
                    m[field] = i
                    break
            if field in m:
                break
        if field in m:
            continue
        for hint in hints:                       # then substring
            for i, h in enumerate(low):
                if i in m.values():
                    continue
                if hint in h:
                    m[field] = i
                    break
            if field in m:
                break
    return m


def _to_iso(s: str) -> str | None:
    s = s.strip()
    if ISO_DATE_RE.match(s):
        return s
    m = US_DATE_RE.match(s)
    if m:
        mo, d, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        return f"{y:04d}-{mo:02d}-{d:02d}"
    return None


def read_csv(data: bytes, mapping: dict[str, int] | None = None
             ) -> tuple[list[Row], dict[str, int]]:
    text = file_text(data)
    reader = csv.reader(io.StringIO(text), delimiter=_delimiter(text))
    rows_in = [r for r in reader if any(c.strip() for c in r)]
    if not rows_in:
        return [], {}
    header = rows_in[0]
    m = mapping or sniff_mapping(header)
    if "name" not in m or "value" not in m:
        # maybe headerless: name,value(,unit,range) positional
        m = {"name": 0, "value": 1}
        data_rows = rows_in
    else:
        data_rows = rows_in[1:]
    out: list[Row] = []
    for r in data_rows:
        if len(r) <= max(m.values()):
            continue
        name = r[m["name"]].strip()
        value = r[m["value"]].strip()
        if not name or not value:
            continue
        cl = clean_label(name)
        unit = r[m["unit"]].strip() if "unit" in m else ""
        unit = unit or None
        if cl.unit_ucum and not unit:
            unit = cl.unit_raw
        rng = r[m["range"]].strip() if "range" in m else ""
        flag = r[m["flag"]].strip() if "flag" in m else ""
        panel = r[m["panel"]].strip() if "panel" in m else None
        collected = _to_iso(r[m["collected"]]) if "collected" in m else None
        cands = analytes.lookup_alias(cl.clean) or analytes.lookup_alias_fuzzy(cl.clean)
        conf = 0.97 if cands else 0.6
        out.append(Row(name_raw=cl.clean, value_raw=value, unit_raw=unit,
                       range_raw=rng or None, flag_raw=flag or None, conf=conf,
                       panel_hint=panel, collected=collected))
    return out, m


def file_text(data: bytes) -> str:
    """The spreadsheet file as text: what the CSV reader reads and what the model voter is
    given to read on its own (it was given the reader's rows, so it could only agree)."""
    return data.decode("utf-8-sig", errors="replace")


def _delimiter(text: str) -> str:
    """The separator the file's first line uses: a tab (a .tsv, or an export saved with
    tabs) or a semicolon (European exports, where the comma is the decimal sign), else a
    comma. A tab-separated file read with commas gave no rows and '0 results added.'"""
    head = next((ln for ln in text.splitlines() if ln.strip()), "")
    if head.count("\t") > head.count(","):
        return "\t"
    if head.count(";") > head.count(","):
        return ";"
    return ","


def rows_to_text(rows: list[Row]) -> str:
    """Render CSV rows as pipe-table text for the model voter."""
    lines = ["name | value | unit | reference_range | flag | panel | collected"]
    for r in rows:
        lines.append(" | ".join([
            r.name_raw, r.value_raw, r.unit_raw or "", r.range_raw or "",
            r.flag_raw or "", r.panel_hint or "", r.collected or ""]))
    return "\n".join(lines)
