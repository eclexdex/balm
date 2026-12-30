"""balm.lanes.labs.engine.normalize — LOINC mapping, UCUM conversion, ranges,
flags, deltas. Pure functions; no I/O.

Precedence rules (CONTRACT §8 + RX3/RX8 doctrine):
  reference range: report-provided first, else the local table by sex/age;
  flags: printed flag wins, else computed from the effective range
         (value == bound is IN range; strictly outside -> H/L);
  critical: value strictly beyond a critical bound -> HH/LL + critical=True.

Units (2026-11-22, one rule in `judge`): a number is only ever compared with
a bound in its own unit. The report's range is compared with the number as
printed; the table's range and critical bounds only with a number BALM could
put into the table's unit. A value with no unit, or a unit the table has no
conversion for, is not compared with the table and does not have the table's
range listed beside it (`compared` says why). The range stored with a fact is
always in the unit of the value as shown, or it is not stored.

What the report printed and what BALM worked out are kept apart:
`flag_printed` is the report's own flag and nothing else; `flag` is what is
shown (the printed one, else the computed one, else a critical mark).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import analytes
from .loinc_table import Analyte, resolve, to_canonical
from .units import lookup_unit
from .values import (COMPARATORS, DECIMAL_COMMA_RE, NUM_ONLY_RE, RANGE_VALUE_RE, VALUE_RE,
                     decimals, parse_range, to_number)

FLAG_MAP = {"H": "H", "L": "L", "HH": "HH", "LL": "LL", "A": "A",
            "critical": "HH", "CH": "HH", "CL": "LL"}


@dataclass
class Prepared:
    """A voter row after label/unit/value analysis (pre-agreement)."""
    row: object
    name: str
    entry: Analyte | None = None
    value_kind: str = "unknown"        # number|comparator|qual|range_value|status|unknown
    number: float | None = None
    cmp: str | None = None
    qual: str | None = None
    unit_raw: str | None = None
    unit_ucum: str | None = None
    resolution: object | None = None   # loinc_table.Resolution
    match_conf: float = 0.0


def prepare(row) -> Prepared:
    from .loinc_table import clean_label  # noqa: F401  (row.name_raw is pre-cleaned)
    p = Prepared(row=row, name=row.name_raw)
    v = (row.value_raw or "").strip()
    # value kind
    if VALUE_RE.match(v):
        m = VALUE_RE.match(v)
        # one spelling of each sign ("≤" and "=<" are "<="), so two readings compare
        p.cmp = COMPARATORS.get(m.group("cmp")) if m.group("cmp") else None
        p.number = to_number(m.group("num"))
        p.value_kind = "comparator" if p.cmp else "number"
    elif NUM_ONLY_RE.match(v):
        p.number = to_number(v)
        p.value_kind = "number"
    elif DECIMAL_COMMA_RE.match(v):
        # "4,3" is 4.3 (it was kept as a word, and the range bounds garbled); the reader
        # still holds it to be checked (parse._mk_row: an ambiguous separator)
        m = DECIMAL_COMMA_RE.match(v)
        p.cmp = COMPARATORS.get(m.group("cmp")) if m.group("cmp") else None
        p.number = float(m.group("num").replace(",", "."))
        p.value_kind = "comparator" if p.cmp else "number"
    elif RANGE_VALUE_RE.match(v):
        p.value_kind = "range_value"
    elif re.match(r"^\d{1,2}:\d{1,3}$", v):
        p.value_kind = "qual"           # titer ratio kept verbatim
        p.qual = v
    else:
        p.value_kind = "qual"
        p.qual = v
    # unit
    p.unit_raw = row.unit_raw
    p.unit_ucum = lookup_unit(row.unit_raw)
    # LOINC resolution (never guesses)
    from . import analytes as A
    spec = row.specimen_hint
    cands = A.lookup_alias(row.name_raw, specimen=spec) or A.lookup_alias_fuzzy(row.name_raw)
    p.resolution = resolve(cands, p.unit_ucum, spec, p.value_kind)
    p.entry = p.resolution.entry
    if p.entry is None and cands:
        p.entry = cands[0]
    # effective confidence = LOINC-mapping confidence gated by parse confidence
    p.match_conf = min(p.resolution.confidence if p.entry else 0.0, float(row.conf or 0.0))
    if not cands:
        p.match_conf = min(p.match_conf, 0.3)
    return p


def numbers_agree(a: float, b: float, da: int, db: int) -> bool:
    """Equal within the coarser printed precision (RX3 same_as rule).

    Each printed value is a rounding of the true value, so agreement means
    |a-b| <= half a step of the coarser precision. round() alone is unsafe
    (round(1.15, 1) == 1.1 in binary floats).
    """
    import math
    d = min(da, db)
    tol = 0.5 * (10 ** -d) + 1e-9
    return math.isclose(a, b, rel_tol=0.0, abs_tol=tol)


def printed_decimals(s: str) -> int:
    return decimals(s)


# ------------------------------------------------------------------ finalize
@dataclass
class Fact:
    """A normalized, stored lab result (what the store persists)."""
    key: str                        # entry.key or 'unmapped:<squash>'
    group: str
    name: str
    name_raw: str
    loinc: str | None
    loinc_display: str | None
    panel: str
    value_raw: str
    value_kind: str
    number: float | None
    cmp: str | None
    qual: str | None
    unit_raw: str | None
    unit_ucum: str | None
    canonical_value: float | None
    canonical_unit: str | None
    conv_rule: str | None
    range_raw: str | None
    range_low: float | None
    range_high: float | None
    range_text: str | None
    range_source: str | None        # report|table|null
    flag: str | None                # H L HH LL A None
    critical: bool = False
    needs_confirm: bool = False
    confirm_reasons: list = field(default_factory=list)
    candidates: list = field(default_factory=list)   # voter disagreement options
    conf: float = 1.0
    page: int = 1
    line_no: int = 0
    collected: str | None = None
    note: str | None = None
    original: dict | None = None    # set on human correction
    delta: dict | None = None       # set by delta() against previous
    # (added 2026-11-22, at the end so every earlier field keeps its place)
    flag_printed: str | None = None  # the flag the report itself printed; never one BALM computed
    range_unit: str | None = None    # the unit (UCUM) range_low / range_high / range_text are in, when known
    compared: str | None = None      # how the value stands to a range: COMPARED_RANGE, NO_RANGE, NO_UNIT,
    #                                  OTHER_UNIT or NOT_NUMBER; None only on a value stored before these fields

    def to_payload(self) -> dict:
        import dataclasses
        return dataclasses.asdict(self)


def flag_for_number(num: float, low: float | None, high: float | None,
                    crit: tuple[float | None, float | None]) -> tuple[str | None, bool]:
    """v == bound is IN range; strictly outside -> H/L; beyond critical -> HH/LL."""
    cl, ch = crit
    if cl is not None and num < cl:
        return "LL", True
    if ch is not None and num > ch:
        return "HH", True
    if high is not None and num > high:
        return "H", False
    if low is not None and num < low:
        return "L", False
    return None, False


# How a value stands to a range (Fact.compared). Only COMPARED_RANGE lets a
# value with no flag be called "in range"; every other code is a reason why
# nothing was compared, and the page says it in words.
COMPARED_RANGE = "range"    # the number was compared, in one unit, with range_low / range_high
NO_RANGE = "no_range"       # no usual range is known for this test (none printed, none in the table)
NO_UNIT = "no_unit"         # the table has a range, but the value has no unit
OTHER_UNIT = "other_unit"   # the table has a range, in a unit this value cannot be converted to
NOT_NUMBER = "not_number"   # a word, or a span of numbers: never compared


def _unitless(entry: Analyte) -> bool:
    """A test printed with no unit (INR, pH, specific gravity, ratios)."""
    return entry.unitless or not entry.units


def _made_text(low: float | None, high: float | None, unit: str | None) -> str | None:
    """A range BALM converted, as it is shown: four significant figures (a
    converted bound is no more exact than that) and the unit it is now in."""
    def short(v):
        return None if v is None else float(f"{v:.4g}")
    text = analytes._range_text(short(low), short(high))
    return f"{text} {unit}" if text and unit else text


def judge(entry: Analyte | None, value_kind: str, number: float | None,
          unit_ucum: str | None, unit_given: bool, range_raw: str | None,
          table: dict | None, flag_printed: str | None) -> dict:
    """The range to show beside a value, its flag, its critical mark and how
    it was compared. The one place a number meets a bound.

    `table` is the table's range for this test and person ({low, high, text}
    in the test's canonical unit) or None. Returns the Fact fields range_low,
    range_high, range_text, range_source, range_unit, flag, critical and
    compared.
    """
    numeric = value_kind in ("number", "comparator") and number is not None
    # the number in the unit the table speaks, when BALM can stand behind one
    conv = to_canonical(entry, number, unit_ucum) if (entry is not None and numeric and unit_ucum) else None
    bare = entry is not None and numeric and unit_ucum is None and _unitless(entry)
    if conv:
        in_table = conv[0]
    elif bare:
        in_table = number            # a test that is not measured in a unit
    else:
        in_table = None
    converted = bool(conv) and conv[2] != "identity"

    low = high = text = source = range_unit = None
    p_low = p_high = None
    computed = None
    compared = NO_RANGE if numeric else NOT_NUMBER

    if range_raw:
        rr, ok = parse_range(range_raw)
        source = "report"
        if ok:
            p_low, p_high = rr["low"], rr["high"]
        p_text = (rr["text"] or range_raw) if ok else range_raw
        if p_low is not None or p_high is not None:
            if numeric:
                # the report's range against the number as the report printed it
                computed, _ = flag_for_number(number, p_low, p_high, (None, None))
                compared = COMPARED_RANGE
            if numeric and converted:
                # listed beside the converted value, so converted the same way
                ends = [to_canonical(entry, v, unit_ucum)[0] if v is not None else None
                        for v in (p_low, p_high)]
                if None not in ends and ends[0] > ends[1]:
                    ends.reverse()
                low, high = (None if v is None else round(v, 6) for v in ends)
                text, range_unit = _made_text(low, high, conv[1]), conv[1]
            else:
                low, high, text, range_unit = p_low, p_high, p_text, unit_ucum
        elif numeric and converted and re.search(r"\d", p_text or ""):
            text = None   # numbers BALM cannot convert are not listed beside a converted value
        else:
            text = p_text  # words only ("Negative", "Not estab.")

    if p_low is None and p_high is None and table:
        if not numeric:
            # listed beside a word result as before; nothing is compared
            low, high, text, source = table["low"], table["high"], table["text"], "table"
            range_unit = entry.canonical if entry is not None else None
        elif in_table is not None:
            low, high, source = table["low"], table["high"], "table"
            range_unit = conv[1] if conv else None   # a test with no unit has none to state
            text = f"{table['text']} {range_unit}" if (converted and table["text"]) else table["text"]
            computed, _ = flag_for_number(in_table, low, high, (None, None))
            compared = COMPARED_RANGE
        else:
            # the table's range is in a unit this value is not in: it is
            # neither compared with the value nor listed beside it
            compared = OTHER_UNIT if unit_given else NO_UNIT

    flag = flag_printed or computed
    critical = False
    crit = analytes.critical_of(entry.group) if entry is not None else (None, None)
    if numeric and in_table is not None and crit != (None, None):
        # critical bounds are in the canonical unit: only a number in it is held against them
        cf, critical = flag_for_number(in_table, None, None, crit)
        if critical:
            flag = cf
    return {"range_low": low, "range_high": high, "range_text": text, "range_source": source,
            "range_unit": range_unit, "flag": flag, "critical": critical, "compared": compared}


def _printed_flag_of_stored(fact: "Fact") -> str | None:
    """What the report printed, for a value stored when printed and computed
    flags shared one field. The stored flag was printed when the rules of the
    time could not have computed it. A value that was corrected under those
    rules carried its old computed flag along as if printed, and a critical
    mark replaced whatever was there, so for both the answer is: not known."""
    if not fact.flag or fact.original is not None or fact.critical:
        return None
    if fact.value_kind not in ("number", "comparator") or fact.number is None:
        return fact.flag         # a word result never had a computed flag
    held = fact.number
    if fact.range_source == "table" and fact.canonical_value is not None:
        held = fact.canonical_value
    computed = None
    if fact.range_low is not None or fact.range_high is not None:
        computed, _ = flag_for_number(held, fact.range_low, fact.range_high, (None, None))
    return fact.flag if fact.flag != computed else None


def settle_stored(fact: "Fact") -> "Fact":
    """A value stored before 2026-11-22 (it has no `compared`) is judged by
    today's rules from what was stored with it: the number, its unit, the
    range the report printed or the table range it was given then. A flag or
    critical mark that came from a bound in another unit goes, and a printed
    range is converted to the unit the value is shown in. Nothing is written:
    the stored row changes only when the person next confirms or corrects it.
    A value stored since is returned as it is."""
    if fact.compared is not None:
        return fact
    table = None
    if fact.range_source == "table" and (fact.range_low is not None or fact.range_high is not None):
        table = {"low": fact.range_low, "high": fact.range_high, "text": fact.range_text}
    fact.flag_printed = _printed_flag_of_stored(fact)
    judged = judge(analytes.BY_KEY.get(fact.key), fact.value_kind, fact.number, fact.unit_ucum,
                   bool(fact.unit_raw), fact.range_raw if isinstance(fact.range_raw, str) else None,
                   table, fact.flag_printed)
    for name, value in judged.items():
        setattr(fact, name, value)
    return fact


def finalize(p: Prepared, *, sex: str | None, age_years: int | None,
             panel_hint: str | None, extra_reasons: list | None = None,
             extra_candidates: list | None = None, conf: float | None = None
             ) -> Fact:
    row = p.row
    entry = p.entry
    group = entry.group if entry else "unmapped"
    key = entry.key if entry else "unmapped:" + re.sub(r"[^a-z0-9]+", "_", row.name_raw.lower())
    panel = panel_hint or row.panel_hint or analytes.panel_of(entry)
    reasons: list[str] = list(extra_reasons or [])
    cands: list[dict] = list(extra_candidates or [])

    range_raw = row.range_raw

    # canonical conversion
    canon_v, canon_u, conv_rule = None, None, None
    if entry is not None and p.number is not None and p.unit_ucum:
        c = to_canonical(entry, p.number, p.unit_ucum)
        if c:
            canon_v, canon_u, conv_rule = c
        else:
            canon_v, canon_u = p.number, p.unit_ucum
            if p.unit_ucum not in entry.units:
                reasons.append("unit_incompatible")
    elif entry is not None and p.number is not None and _unitless(entry):
        # INR, pH, specific gravity are printed with no unit: the number is the value (as
        # judge holds it against the table), with no unit to state; it had no value here,
        # so it was never charted and no change was worked out
        canon_v = p.number

    # range, flag, critical: report range first, then the table; a number is
    # only ever held against a bound in its own unit (judge)
    flag_printed = FLAG_MAP.get((row.flag_raw or "").strip().upper()) if row.flag_raw else None
    if not row.flag_raw:
        # a flag printed against the value with no space ("7.4LL", "131L"; how pdfium often
        # gives a flag column) is the printed flag: it was read as a computed L, not critical
        m = VALUE_RE.match((row.value_raw or "").strip())
        if m and m.group("flag"):
            flag_printed = FLAG_MAP.get(m.group("flag"))
    judged = judge(entry, p.value_kind, p.number, p.unit_ucum, bool(row.unit_raw), range_raw,
                   analytes.table_range(entry.group, sex, age_years) if entry is not None else None,
                   flag_printed)
    low, high, range_text, rsource = (judged["range_low"], judged["range_high"],
                                      judged["range_text"], judged["range_source"])
    flag, critical = judged["flag"], judged["critical"]

    needs_confirm = bool(reasons)
    loinc = entry.loinc if entry else None
    display = entry.display if entry else None
    f = Fact(
        key=key, group=group, name=(entry.display.split("[")[0].strip() if entry
                                    else row.name_raw),
        name_raw=row.name_raw, loinc=loinc, loinc_display=display, panel=panel,
        value_raw=row.value_raw, value_kind=p.value_kind, number=p.number,
        cmp=p.cmp, qual=p.qual, unit_raw=p.unit_raw, unit_ucum=p.unit_ucum,
        canonical_value=canon_v, canonical_unit=canon_u, conv_rule=conv_rule,
        range_raw=range_raw, range_low=low, range_high=high, range_text=range_text,
        range_source=rsource, flag=flag, critical=critical,
        needs_confirm=needs_confirm, confirm_reasons=reasons, candidates=cands,
        conf=conf if conf is not None else p.match_conf,
        page=row.page, line_no=row.line_no, collected=row.collected,
        note=row.note, flag_printed=flag_printed, range_unit=judged["range_unit"],
        compared=judged["compared"])
    if entry is not None and entry.needs_confirm and "mapping_uncertain" not in f.confirm_reasons:
        f.needs_confirm = True
        f.confirm_reasons.append("mapping_uncertain")
    if entry is None and "unmapped_analyte" not in f.confirm_reasons:
        f.needs_confirm = True
        f.confirm_reasons.insert(0, "unmapped_analyte")
    if p.unit_ucum is None and entry is not None and entry.units and not entry.unitless \
            and p.value_kind == "number" and "unit_missing" not in f.confirm_reasons:
        f.needs_confirm = True
        f.confirm_reasons.append("unit_missing")
    return f


def delta_of(current: Fact, previous: Fact | None) -> dict | None:
    """Delta vs previous confirmed value of the same group (canonical unit)."""
    if previous is None or current.canonical_value is None or previous.canonical_value is None:
        return None
    if current.canonical_unit != previous.canonical_unit:
        return None
    cur, prev = current.canonical_value, previous.canonical_value
    pct = None if prev == 0 else round((cur - prev) / abs(prev) * 100.0, 1)
    return {"prev_value": prev, "abs": round(cur - prev, 6),
            "pct": pct, "direction": "up" if cur > prev else
            ("down" if cur < prev else "flat"),
            "prev_collected": previous.collected,
            "prev_fact_id": None}
