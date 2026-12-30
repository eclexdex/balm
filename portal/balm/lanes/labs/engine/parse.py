"""balm.lanes.labs.engine.parse — voter A: the deterministic row parser.

Layouts covered (mirrors the six synthetic report styles in tests):
  A "portal/Quest-like": NAME VALUE FLAG RANGE UNIT (flag before range, unit
     inside/after the range column; pdfium collapses columns to single spaces)
  B "LabCorp-like":      NAME [footnote#] VALUE UNIT RANGE (+ Not Estab., 2 pages)
  C "EHR printout":      NAME (unit) VALUE RANGE single-spaced; urine qualitative
  D "portal trend":      header row of N dates; then NAME v1 v2 ... [UNIT]
  E "reference-lab SI":  same shapes with mmol/L/umol/L values
  F "corrected":         any of the above + "Previously reported: X" lines

Never guesses: a row that does not fully parse is skipped (noted), never
emitted with invented fields. Trend rows are only attributed to dates when the
cell count matches the header (RX3 lesson).
"""
from __future__ import annotations

import re

from . import analytes
from .loinc_table import clean_label, PANEL_RE, URINE_SECTION_RE, section_specimen  # noqa: F401
from .rows import DocText, Row
from .units import lookup_unit
from .values import (
    BLANK_CELLS, DECIMAL_COMMA_RE, NUM_ONLY_RE, RANGE_VALUE_RE, VALUE_RE,
    match_phrase, parse_flag, parse_range, to_number,
)

SKIP_RE = re.compile(
    r"(?i)^(page \d+(\s*of\s*\d+)?|\*+ *=|[-=]{3,}|patient[:\s]|dob[:\s]|mrn[:\s]|"
    r"accession|physician|provider|client[:\s]|collected by|received by|reported by|"
    r"requisition|ordering|location[:\s]|phone|fax|\d{3}[.-]\d{3}[.-]\d{4}|"
    r"clia|laboratory director| submitted |specimen id|source[:\s]|site[:\s]|"
    r"(abc|hcp|ppo)[0-9 ]{6,}|^\s*.{0,4}(lab|quest|labcorp|mayo|arup|bio|north|cobalt)[\s,.:]*$|"
    # the person, the report's own dates and its notes, never results (the name was stored
    # as a "test" waiting to be checked, bug hunt 24 November)
    r"name:|gender[:\s]|sex:|age\s*[(:]|dob/|result date|date (collected|received|entered|reported)|"
    r"(collected|received|reported) date|comments?:|notes?:|please note|reference range:|"
    r"desirable range|performing site)")
SKIP_SEARCH_RE = re.compile(r"(?i)page \d+\s*(of|/)\s*\d+|test not performed|"
                            r"quantity not sufficient|specimen rejected|"
                            r"corrected result\s*[:.]")
PANEL_LINE_RE = re.compile(r"^[^A-Za-z0-9]*([A-Z][A-Z0-9 ,'()/&+.-]{3,60})$")
TREND_DATE_RE = re.compile(r"^\d{1,2}/\d{1,2}/(\d{2}|\d{4})$")
FOOTNOTE_RE = re.compile(r"^\s*(?:\d{1,2}|[¹²³⁴⁵⁶⁷⁸⁹⁰]|[a-h])\s+")
PREV_RE = re.compile(r"(?i)(?:previously reported|previous result|prior result|"
                     r"corrected from)\s*[:.]?\s*(?:<=|>=|<|>)?\s*[\d.,]+")
CORRECTED_RE = re.compile(r"(?i)\b(corrected|amended|revised)\b")
DATE_TOKEN_RE = re.compile(r"^\d{1,2}/\d{1,2}/\d{2,4}$")
PANEL_DATE_RE = re.compile(r"\s+\d{1,2}/\d{1,2}/\d{2,4}\s*$")


def parse_pages(dt: DocText, skip_pages: set[int] | frozenset = frozenset()) -> tuple[list[Row], list[dict]]:
    """Voter A over the text lines. `skip_pages`: pages another reader has
    read (a results table read by position, trend.py)."""
    rows: list[Row] = []
    notes: list[dict] = []
    panel: str | None = dt.panel_hint
    specimen: str | None = None
    trend_dates: list[str] | None = None

    lines = list(dt.lines())
    for at, (pno, i, raw) in enumerate(lines):
        if pno in skip_pages:
            continue
        line = raw.strip()
        # a table's row of dates is looked for before the lines to skip: "Date Collected
        # 03/14/26 06/15/26 09/20/26" over rows of three values is the table's header, not
        # the report's own "Date collected:" line
        header = _trend_header(line, lines, at, pno) if line else None
        if (not line or (header is None and SKIP_RE.match(line)) or FOOTNOTE_RE.match(line)
                or SKIP_SEARCH_RE.search(line)):
            continue
        m = PREV_RE.search(line)
        if m:
            before = line[:m.start()]
            if not re.search(r"\d", before):
                # standalone "Previously reported: X": annotate the last row
                v = m.group(0).split(":")[-1].strip()
                notes.append({"page": pno, "line": i, "kind": "previous_value",
                              "text": line[:90], "value": v})
                if rows:
                    rows[-1].note = (rows[-1].note + "; " if rows[-1].note
                                     else "") + f"previously reported {v}"
                continue
        if _is_panel_header(line):
            # each heading names its section's specimen: a urinalysis (and its parts) urine,
            # a blood gas blood; any other heading ends a urinalysis (the chemistry printed
            # after one was filed as urine)
            specimen = section_specimen(line, specimen)
            panel = _title_panel(line)
            trend_dates = None
            continue
        if header is not None:
            trend_dates = header
            continue
        if trend_dates:
            trow = _parse_trend_row(line, trend_dates, pno, i, panel, specimen)
            if trow is not None:
                new_rows, note = trow
                if note:
                    notes.append(note)
                rows.extend(new_rows)
                continue  # trend context active: cell-count mismatch abstains
        r = _parse_result_row(line, pno, i, panel, specimen)
        if r is not None:
            row, note = r
            if note:
                notes.append(note)
            rows.append(row)
        elif CORRECTED_RE.search(line) and rows:
            rows[-1].note = (rows[-1].note + "; " if rows[-1].note else "") + "corrected"

    return rows, notes


# ------------------------------------------------------------------ helpers
def _is_num(tok: str) -> bool:
    # a decimal comma ("4,3") is a number too (European reports; it was skipped as a word)
    return bool(NUM_ONLY_RE.match(tok) or VALUE_RE.match(tok) or DECIMAL_COMMA_RE.match(tok))


def _is_panel_header(line: str) -> bool:
    if PANEL_RE.search(line) and not any(_is_num(t) for t in line.split()):
        return bool(PANEL_LINE_RE.match(line))
    return False


def _title_panel(line: str) -> str:
    # PANEL_LINE_RE is only a shape check; the title is the full line (its
    # greedy group can otherwise collapse to a tail like "ANEL")
    s = re.sub(r"^[^A-Za-z]+", "", line).strip()
    s = PANEL_DATE_RE.sub("", s).strip()
    return s[:60]


def _n_date_tokens(line: str) -> int:
    return sum(1 for t in line.split() if DATE_TOKEN_RE.match(t))


# what may stand beside the dates of a results table's header row ("Test 03/14/26 06/15/26 Units")
_TREND_NAME_WORDS = {"test", "tests", "name", "component", "components", "analyte", "result", "results"}
_TREND_HEAD_WORDS = _TREND_NAME_WORDS | {"units", "unit", "reference", "range", "ref", "flag", "lab"}
# what a row of dates may be headed instead ("Date 03/14/26 06/15/26 09/20/26", "Collected
# ..."): these words also stand on a report's own date line, so they never make a header
# by themselves; the rows under it must have a number for each date
_TREND_DATE_WORDS = {"date", "dates", "collected", "collection", "drawn"}


def _trend_header(line: str, lines: list, at: int, pno: int) -> list[str] | None:
    """The dates of a results table's header row when `line` (lines[at], on page pno) is
    one, else None."""
    if _n_date_tokens(line) < 2:
        return None
    dates = _trend_dates(line)
    if dates and _is_trend_header(line, dates, [ln for p, _j, ln in lines[at + 1:at + 7] if p == pno]):
        return dates
    return None


def _is_trend_header(line: str, dates: list[str], following: list[str]) -> bool:
    """A line of dates heads a table with one column per date only when nothing but heading
    words stand beside its dates, and it names its first column ("Test", "Component") or
    the next row with numbers has one for each date. A header line such as 'Date Collected:
    04/12/2025 Date Reported: 04/14/2025' is not one: it switched the page into table mode,
    rows with one number were dropped, and a one-sided range was taken as the second date's
    value (bug hunt 24 November, P1). A row of dates headed "Date" or "Collected" is one
    when the rows under it have a number for each date (it was read as no table: only each
    row's first value was stored, undated and without its unit)."""
    toks = line.split()
    words = [t.rstrip(":").lower() for t in toks if not DATE_TOKEN_RE.match(t)]
    if any(w not in _TREND_HEAD_WORDS and w not in _TREND_DATE_WORDS for w in words):
        return False
    dated = any(w in _TREND_DATE_WORDS for w in words)
    if dated:
        # "Date" / "Collected" only as the row's heading, before its first date: "Collected:
        # 04/12/2025 Drawn: 04/13/2025" labels each date and is a report's header line
        first = next(k for k, t in enumerate(toks) if DATE_TOKEN_RE.match(t))
        if any(t.rstrip(":").lower() in _TREND_DATE_WORDS for t in toks[first:]):
            return False
    if any(w in _TREND_NAME_WORDS for w in words) and not dated:
        return True
    for nxt in following:
        n = sum(1 for t in nxt.split() if _is_num(t.rstrip(".,;:")))
        if n:
            return n >= len(dates)
    return False


def _trend_dates(line: str) -> list[str] | None:
    dates = [t for t in line.split() if DATE_TOKEN_RE.match(t)]
    if len(dates) < 2:
        return None
    out = []
    for d in dates:
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$", d)
        mo, dd, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        out.append(f"{y:04d}-{mo:02d}-{dd:02d}")
    return out


def _match_conf(name: str) -> float:
    cands = analytes.lookup_alias(name)
    if cands:
        return 0.97
    cands = analytes.lookup_alias_fuzzy(name)
    return 0.78 if cands else 0.55


def _parse_trend_row(line, dates, pno, i, panel, specimen):
    toks = line.split()
    if len(toks) < len(dates) + 1:
        return None
    name_toks: list[str] = []
    idx = 0
    while idx < len(toks) and not _is_num(toks[idx]):
        name_toks.append(toks[idx])
        idx += 1
        if idx > 6:
            return None
    if not name_toks:
        return None
    name = " ".join(name_toks)
    rest = toks[idx:]
    nums = [t for t in rest if _is_num(t)]
    others = [t for t in rest if t not in nums]
    unit = None
    for t in others:
        if lookup_unit(t) and not parse_range(t)[1]:
            unit = t
    if len(nums) < len(dates):
        # count mismatch: abstain (RX3: never attribute cells by guesswork)
        return [], {"page": pno, "line": i, "kind": "trend_count_mismatch",
                    "text": line[:90]}
    used = min(len(nums), len(dates))
    rows = []
    for d, v in zip(dates[:used], nums[:used]):
        rows.append(Row(name_raw=name, value_raw=v, unit_raw=unit, page=pno,
                        line_no=i, collected=d, panel_hint=panel,
                        specimen_hint=specimen, conf=0.9))
    return rows, None


def _parse_result_row(line, pno, i, panel, specimen):
    cols = re.split(r"\s{2,}", line.strip())
    if len(cols) >= 2:
        parsed = _parse_columns(cols, pno, i, panel, specimen)
        if parsed is not None:
            return parsed
        cols = [" ".join(cols)]  # fall through to single-space grammar
    return _parse_flat(cols[0], pno, i, panel, specimen)


def _strip_footnote(name: str) -> str:
    """'RDW 1' -> 'RDW' when the stripped form is a known analyte."""
    m = re.match(r"^(.*?\S)\s+\d{1,2}$", name)
    if m and analytes.lookup_alias(m.group(1)):
        return m.group(1)
    return name


def _split_tail(rest: list[str]) -> tuple[str | None, str | None, str | None]:
    """Assign trailing tokens to (flag, unit, range) without guessing.

    Handles both orders: VALUE UNIT RANGE (LabCorp) and VALUE FLAG RANGE UNIT
    (portal/Quest where the unit rides inside the range column).
    """
    flag = None
    if rest and parse_flag(rest[0]):
        flag = parse_flag(rest[0])
        rest = rest[1:]
    elif _is_trailing_flag(rest):
        # a flag column printed after the range ("6,4 mmol/L 3,9 - 5,5 H", "70 - 99 Alto"):
        # the flag, not the end of the range
        flag = parse_flag(rest[-1])
        rest = rest[:-1]
    if not rest:
        return flag, None, None
    got = _unit_and_range(rest)
    if got is None and len(rest) >= 3 and _SITE_CODE_RE.match(rest[-1]) \
            and not lookup_unit(rest[-1]) and not parse_flag(rest[-1]):
        # Quest prints the performing site's code after the range ("65-99 mg/dL SY"):
        # it is not part of the range, and it hid the unit
        got = _unit_and_range(rest[:-1])
    if got is not None:
        return flag, got[0], got[1]
    # single blob: range or unit alone
    blob = " ".join(rest)
    if parse_range(blob)[1]:
        return flag, None, blob
    if len(rest) == 1 and lookup_unit(blob):
        return flag, blob, None
    return flag, None, None


_SITE_CODE_RE = re.compile(r"^[A-Z][A-Z0-9]{1,3}$")
_RANGE_WORD_RE = re.compile(r"(?i)\b(?:to|or)\b")


def _is_trailing_flag(rest: list[str]) -> bool:
    """Is the last word of a result's tail its flag? Only a High or Low, directly after a
    number or a unit, and only when the words before it are nothing but the unit and the
    range. The "High" that ends a legend ("<200 Desirable; 200-239 Borderline High") is not
    the result's flag; a letter code there ("A", "CL", "CH") may be the performing site's
    code, not an abnormal or critical mark (they were taken as the printed flag: an in-range
    result was marked abnormal or critical). Those stay in the range text, as before."""
    if len(rest) < 2 or not _is_flag_word(rest[-1]) or rest[-1].strip("()[],;") in ("CL", "CH") \
            or parse_flag(rest[-1]) not in ("H", "L", "HH", "LL"):
        return False
    before = rest[-2].rstrip(".,;:)]")
    if not (before[-1:].isdigit() or lookup_unit(rest[-2])):
        return False
    return all(lookup_unit(t) or not re.search(r"[A-Za-zµμ]", _RANGE_WORD_RE.sub("", t))
               for t in rest[:-1]) or _unit_and_range_plain(rest[:-1])


def _unit_and_range_plain(rest: list[str]) -> bool:
    """A unit written as several words ("mmol / L") beside a range of numbers only."""
    got = _unit_and_range(rest)
    return got is not None and not re.search(r"[A-Za-zµμ]", _RANGE_WORD_RE.sub("", got[1]))


def _unit_and_range(rest: list[str]) -> tuple[str, str] | None:
    """(unit, range) when the tokens split into a unit and a range, either way round."""
    # try unit+range splits (unit first)
    for k in range(1, len(rest)):
        unit = " ".join(rest[:k])
        rng = " ".join(rest[k:])
        if lookup_unit(unit) and parse_range(rng)[1]:
            return unit, rng
    # try range+unit splits (portal style: "70-99 mg/dL")
    for k in range(len(rest) - 1, 0, -1):
        rng = " ".join(rest[:k])
        unit = " ".join(rest[k:])
        if parse_range(rng)[1] and lookup_unit(unit):
            return unit, rng
    return None


def _value_ok(v: str) -> bool:
    v = v.strip()
    return bool(VALUE_RE.match(v) or NUM_ONLY_RE.match(v) or DECIMAL_COMMA_RE.match(v)
                or RANGE_VALUE_RE.match(v) or match_phrase([_T(v)], 0))


class _T:
    def __init__(self, text):
        self.text = text
        self.s = 0
        self.e = len(text)

    def __repr__(self):
        return self.text


def _parse_columns(cols, pno, i, panel, specimen):
    name = _strip_footnote(cols[0].strip())
    if not name or not re.search(r"[A-Za-z]", name):
        return None
    tail = cols[1:]
    if not tail:
        return None
    # optional trailing flag column
    flag = None
    if tail and parse_flag(tail[-1]):
        flag = parse_flag(tail[-1])
        tail = tail[:-1]
    if not tail:
        return None
    value = tail[0].strip()
    rest = " ".join(tail[1:]).split()
    u_flag, unit, rng = _split_tail(rest)
    flag = flag or u_flag
    if not _value_ok(value):
        return None
    m = re.match(r"^(\S+?)\s*([HL]{1,2}|\*|!)$", value)
    if m and not _value_ok(value):
        value, flag = m.group(1), m.group(2)
    return _mk_row(name, value, unit, rng, flag, pno, i, panel, specimen, None)


def _is_flag_word(tok: str) -> bool:
    return bool(parse_flag(tok)) and not _is_num(tok.rstrip(".,;:"))


def _drop_previous_result(toks: list[str]) -> list[str]:
    """LabCorp prints "Current Result and Flag | Previous Result and Date":
    'BUN 01 19 15 03/02/2026 mg/dL 6-24'. The previous value and its date are another
    day's result, not this report's: they are left out so the current one is read (a
    two-digit current value used to be skipped as a footnote marker and the previous
    value taken in its place). Only the shape NAME .. CURRENT [flag] PREVIOUS [flag] DATE."""
    for d in range(3, len(toks)):
        if not DATE_TOKEN_RE.match(toks[d]):
            continue
        k = d - 1
        if _is_flag_word(toks[k]):
            k -= 1
        if k < 2 or not _is_num(toks[k].rstrip(".,;:")):
            return toks
        c = k - 1
        if _is_flag_word(toks[c]):
            c -= 1
        if c < 1 or not _is_num(toks[c].rstrip(".,;:")) or re.match(r"^0\d$", toks[c]):
            return toks
        return toks[:k] + toks[d + 1:]
    return toks


# a footnote marker between a name and its value: "RDW 1 12.4", LabCorp's "Glucose 01 112";
# never a two-digit number like "61" (that is a value)
_MARKER_RE = re.compile(r"^(?:\d|0\d)$")


def _join_signs(toks: list[str]) -> list[str]:
    """'< 0.01' is one value: the sign and the number after it ('Troponin I < 0.01' was the
    test 'Troponin I <' with the exact value 0.01)."""
    out: list[str] = []
    for t in toks:
        if out and out[-1] in ("<", ">", "<=", ">=", "=<", "=>", "≤", "≥") and _is_num(t):
            out[-1] += t
        else:
            out.append(t)
    return out


def _parse_flat(line, pno, i, panel, specimen):
    toks = _drop_previous_result(_join_signs(line.split()))
    # a test whose name holds a number ("CA 125", "CA 27.29", "eGFR CKD-EPI 2021"): the
    # value is looked for after the longest leading run of words that is a known name
    # (the name's own number was taken as the value, and "CA" alone is Calcium)
    first = 1
    for m in range(min(len(toks) - 1, 6), 1, -1):
        if any(_is_num(t) for t in toks[1:m]) and analytes.lookup_alias(" ".join(toks[:m])):
            first = m
            break
    # find the value start: first numeric/qualitative token after the name,
    # skipping one standalone footnote marker glued to the name
    start = None
    marker = None
    for j in range(first, len(toks)):
        t = toks[j].rstrip(".,;:")
        if _is_num(t):
            if (marker is None and _MARKER_RE.match(t) and j + 1 < len(toks)
                    and _is_num(toks[j + 1].rstrip(".,;:"))):
                marker = t  # footnote marker between name and value
                continue
            start = j
            break
        if match_phrase([_T(t) for t in toks[j:j + 3]], 0):
            start = j
            break
        if (RANGE_VALUE_RE.match(t) and j + 1 < len(toks) and (
                specimen == "urine" or lookup_unit(toks[j + 1]) in ("/[HPF]", "/[LPF]"))):
            # a urine count printed as a span, with its unit or range after it ("WBC 6-10
            # H /HPF 0-5"); a span alone at the end of the line is a range, not a value
            start = j
            break
    if start is None:
        return None
    name = " ".join(toks[:start - 1 if marker else start])
    value_toks = toks[start:]
    # status phrases (See note, Pending, Cancelled) -> not a fact
    if match_phrase([_T(t) for t in value_toks], 0, kind="status"):
        return None
    q = match_phrase([_T(t) for t in value_toks], 0, kind="qual")
    if q:
        n, phrase, _ = q
        # the rest of the line read as the numeric branch reads it, flag first: a printed
        # "A" (abnormal) beside a word result is its flag, not part of its range
        flag, unit, rng = _split_tail(value_toks[n:])
        if unit is None and rng is None:
            rng = " ".join(value_toks[n + (1 if flag else 0):]) or None
        return _mk_row(name, phrase, unit, rng, flag, pno, i, panel,
                       specimen, None)
    value = value_toks[0].rstrip(".,;:")
    if not _value_ok(value):
        return None
    flag, unit, rng = _split_tail(value_toks[1:])
    m = re.match(r"^(\S+?)\s*([HL]{1,2}|\*|!)$", " ".join(value_toks[:2]))
    if m and _value_ok(m.group(1)) and parse_flag(m.group(2)) and flag is None \
            and not unit and not rng:
        value, flag = m.group(1), parse_flag(m.group(2))
        flag2, unit, rng = _split_tail(value_toks[2:])
        flag = flag or flag2
    return _mk_row(name, value, unit, rng, flag, pno, i, panel, specimen, None)


def _mk_row(name, value, unit, rng, flag, pno, i, panel, specimen, note):
    cl = clean_label(name)
    if cl.unit_ucum and not unit:
        unit = cl.unit_raw
    if cl.specimen_hint:
        specimen = specimen or cl.specimen_hint
    name_clean = cl.clean
    conf = _match_conf(name_clean)
    if DECIMAL_COMMA_RE.match(value):
        conf = min(conf, 0.5)  # ambiguous decimal separator: flag it
    r = Row(name_raw=name_clean, value_raw=value, unit_raw=unit, range_raw=rng,
            flag_raw=flag, page=pno, line_no=i, panel_hint=panel,
            specimen_hint=specimen, conf=conf, note=note)
    return r, None


def blank_cell(tok: str) -> bool:
    return tok.strip().strip("|") in BLANK_CELLS
