"""balm.lanes.labs.engine.agree — two-voter agreement rules.

Doctrine (from RX2's numeric voting + RX3's confidence gate):
  - a value is auto-accepted only when BOTH voters saw it, the values agree at
    the coarser printed precision, and every mapping/unit check passed;
  - disagreement, single-voter rows, low confidence (< 0.80), unmapped analytes
    and missing/incompatible units -> needs_confirm with named reasons and, for
    disagreements, both candidate values;
  - nothing is ever silently dropped or silently accepted.
"""
from __future__ import annotations

from .loinc_table import WORD_RESULT, squash
from .normalize import Fact, finalize, numbers_agree, prepare, printed_decimals
from .values import VALUE_RE, parse_range

CONFIRM_AT = 0.80


def _mapping_reason(p) -> str | None:
    """The confirm reason a doubt about which test this is gives: a word result on a test
    that is a number says so; every other doubt is "mapping_uncertain"."""
    res = p.resolution
    if res is None or not res.needs_confirm:
        return None
    return WORD_RESULT if res.reason == WORD_RESULT else "mapping_uncertain"


def _row_key(p) -> tuple[str, str]:
    """Match voters on the resolved analyte key (or the raw name when unmapped). The raw
    name is compared with its spaces collapsed: the model reads the page with its columns
    padded apart and gave "Base  Excess" for the parser's "Base Excess"; the two were stored
    as two tests (and, once unknown parser-only rows were left out, only the model's)."""
    if p.entry is not None:
        return ("key", p.entry.key)
    return ("raw", " ".join(p.row.name_raw.split()).lower())


def _bare(p) -> bool:
    """A parser row with nothing of a result but a name and a value: no unit, no range, no
    flag (a header, legend or note line read as one has none of them). The words after a
    word value are its range only when they read as one ("Negative", "<5"): the rest of a
    sentence ("... as normal with no flag.") is not."""
    row = p.row
    if row.unit_raw or row.flag_raw or (row.range_raw and parse_range(row.range_raw)[1]):
        return False
    m = VALUE_RE.match((row.value_raw or "").strip())
    return not (m and m.group("flag"))


def lend_specimen(rows: list, others: list, pages: dict | None = None) -> None:
    """A model row that names no panel and no specimen takes the specimen of the other
    reader's row for the same printed line: the same cleaned name and an agreeing value on
    that page (and day and unit, when both carry one). The model often gives no panel (the
    real one gave none on every row of a blood gas report, and on one of two reads of a
    urinalysis photo); its "pH" was then the urine pH beside the other reader's arterial
    pH, its urine creatinine the serum one, and the one printed result was stored twice,
    under both tests. Done before the rows are resolved. A row that names a specimen keeps
    it, and so does one that names a panel of its own (the model's word against the other
    reader's heading: both are kept, to be checked). `pages`: {a model row's page: the
    pages read in one piece with it} (a model row carries the first page of its piece).
    Changes `rows` in place."""
    lenders = [(squash(q.name_raw), q, prepare(q)) for q in others if q.specimen_hint]
    if not lenders:
        return
    used: set[int] = set()
    for r in rows:
        if r.specimen_hint or r.panel_hint:
            continue
        name, p = squash(r.name_raw), None
        near = (pages or {}).get(r.page) or {r.page}
        fits = []
        for k, (q_name, q, pq) in enumerate(lenders):
            if q_name != name or q.page not in near or not _same_day_rows(r, q):
                continue
            p = p or prepare(r)
            if _agrees(p, pq) and not _unit_conflict(p, pq):
                fits.append(k)
        if fits:
            # each printed line lends once while another is free (two lines of one name and value)
            k = next((k for k in fits if k not in used), fits[0])
            used.add(k)
            r.specimen_hint = lenders[k][1].specimen_hint


def _same_day_rows(r, q) -> bool:
    return not r.collected or not q.collected or r.collected == q.collected


def _agrees(a, b) -> bool:
    if a.value_kind != b.value_kind:
        return False
    if a.value_kind in ("number", "comparator"):
        if a.number is None or b.number is None:
            return False
        if (a.cmp or "") != (b.cmp or ""):
            return False
        return numbers_agree(a.number, b.number,
                             printed_decimals(a.row.value_raw),
                             printed_decimals(b.row.value_raw))
    return (a.qual or "").strip().lower() == (b.qual or "").strip().lower()


def _unit_conflict(a, b) -> bool:
    au, bu = a.unit_ucum, b.unit_ucum
    if au is None or bu is None:
        return False
    return au != bu


def agree(va: list, vb: list, *, sex: str | None, age_years: int | None,
          panel_hint: str | None = None,
          voter_a: str = "parser", voter_b: str = "model",
          notes: list | None = None, drop_unknown_a: bool = False) -> list[Fact]:
    """va/vb: voter rows (parse.Row). Returns the finalized fact list. A row only voter B
    returned whose value is not printed in the text it read (Row.printed False) is not
    stored: it is said in `notes` instead. `drop_unknown_a`: voter B read every page of
    va's rows, so a row only voter A read whose name is no test BALM knows and that has no
    unit, no range and no flag (a header, legend or note line: the model is told to leave
    those out) is said in `notes`, not stored as a result to check. One with a unit, a
    range or a flag is a result the model left out, and is kept to be checked."""
    pa = [prepare(r) for r in va]
    pb = [prepare(r) for r in vb]
    by_key_a: dict[tuple, list] = {}
    for p in pa:
        by_key_a.setdefault(_row_key(p), []).append(p)
    by_key_b: dict[tuple, list] = {}
    for p in pb:
        by_key_b.setdefault(_row_key(p), []).append(p)

    facts: list[Fact] = []
    seen: set[tuple] = set()
    for key in list(by_key_a.keys()) + [k for k in by_key_b if k not in by_key_a]:
        if key in seen:
            continue
        seen.add(key)
        a_list = by_key_a.get(key, [])
        b_list = by_key_b.get(key, [])
        for p in a_list:
            reasons: list[str] = []
            cands: list[dict] = []
            conf = p.match_conf
            match = _find_match(p, b_list)
            if match is None and not b_list and drop_unknown_a and p.entry is None and _bare(p):
                if notes is not None:
                    notes.append({"page": p.row.page, "line": p.row.line_no, "kind": "not_a_result"})
                continue
            if match is None:
                if b_list:
                    # same analyte seen by voter B but this row did not match any
                    reasons.append("voter_row_mismatch")
                else:
                    reasons.append("single_voter")
                conf = min(conf, CONFIRM_AT - 0.01) if not b_list else conf
            else:
                if not _agrees(p, match):
                    reasons.append("voter_disagreement")
                    cands = [
                        {"voter": voter_a, "value": p.row.value_raw,
                         "unit": p.row.unit_raw},
                        {"voter": voter_b, "value": match.row.value_raw,
                         "unit": match.row.unit_raw},
                    ]
                if _unit_conflict(p, match):
                    reasons.append("unit_conflict")
                conf = min(conf, match.match_conf) * 0.98
            if conf < CONFIRM_AT and "low_confidence" not in reasons:
                reasons.append("low_confidence")
            why = _mapping_reason(p)
            if why and why not in reasons:
                reasons.append(why)
            facts.append(finalize(p, sex=sex, age_years=age_years,
                                  panel_hint=panel_hint, extra_reasons=reasons,
                                  extra_candidates=cands, conf=conf))
        # rows only voter B saw -> needs_confirm (never dropped, unless its value is
        # printed nowhere in what it read: then it is not a result of this report)
        for p in b_list:
            if _find_match(p, a_list) is None:
                if p.row.printed is False:
                    if notes is not None:
                        notes.append({"page": p.row.page, "line": p.row.line_no,
                                      "kind": "model_value_not_printed"})
                    continue
                reasons = ["single_voter", "model_only"]
                conf = min(p.match_conf, CONFIRM_AT - 0.01)
                if conf < CONFIRM_AT:
                    reasons.append("low_confidence")
                why = _mapping_reason(p)
                if why:
                    reasons.append(why)
                facts.append(finalize(p, sex=sex, age_years=age_years,
                                      panel_hint=panel_hint,
                                      extra_reasons=reasons, conf=conf))
    return facts


def single_voter_rows(va: list, *, sex: str | None, age_years: int | None,
                      panel_hint: str | None = None,
                      reason: str = "ai_unavailable_single_voter") -> list[Fact]:
    """Degraded path: only the deterministic parser ran. Nothing auto-accepted."""
    out: list[Fact] = []
    for r in va:
        p = prepare(r)
        reasons = [reason, "single_voter"]
        why = _mapping_reason(p)
        if why:
            reasons.append(why)
        out.append(finalize(p, sex=sex, age_years=age_years,
                            panel_hint=panel_hint, extra_reasons=reasons,
                            conf=min(p.match_conf, CONFIRM_AT - 0.01)))
    return out


def _same_day(p, q) -> bool:
    """Rows of a results table carry each value's own date: two values of one
    test on different dates are different results, never a match (E36). A
    row without a date can match either."""
    a, b = p.row.collected, q.row.collected
    return not a or not b or a == b


def _find_match(p, others):
    best = None
    for q in others:
        if _row_key(q) != _row_key(p) or not _same_day(p, q):
            continue
        if _agrees(p, q):
            return q
        if best is None:
            best = q
    return best if others else None
