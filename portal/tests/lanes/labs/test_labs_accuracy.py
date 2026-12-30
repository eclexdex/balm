"""Extraction accuracy vs the SEALED key (acceptance gate).

Protocol (see corpus.py SEAL PROTOCOL): the gold key is written by the corpus
generator BEFORE any extraction runs and sealed with sha256 in
corpus_key.sha256; this test verifies the seal FIRST and refuses to score
against a modified key. Voter B (model) is scripted from the sealed gold via
conftest.model_script_from_gold — a clean transcription, so agreement failures
measure the deterministic parser + normalization, not the fake.
"""
from __future__ import annotations

import json

import pytest

from balm.lanes.labs.engine import analytes, csvread, modelvoter, parse, pdf_text
from balm.lanes.labs.engine.agree import agree
from balm.lanes.labs.engine.normalize import printed_decimals
from balm.testing import FakeAI

from .conftest import model_script_from_gold

PDFS = ["A-portal-cmp.pdf", "B-labcorp-cbc.pdf", "C-ehr-ua.pdf",
        "D-portal-trend.pdf", "E-si-molar.pdf", "F-corrected.pdf"]


def _extract_pdf(path, gold_rows):
    ai = FakeAI()
    ai.add_script(json.dumps(model_script_from_gold(gold_rows)))
    dt = pdf_text.to_doc_text(path.read_bytes())
    va, _ = parse.parse_pages(dt)
    vb = modelvoter.chat_rows(ai, "\n".join(ln for _p, _i, ln in dt.lines()),
                              purpose="labs.extraction", user_id="u-acc")
    return agree(va, vb, sex=None, age_years=None), va


def _extract_csv(path, gold_rows):
    ai = FakeAI()
    ai.add_script(json.dumps(model_script_from_gold(gold_rows)))
    va, _m = csvread.read_csv(path.read_bytes())
    vb = modelvoter.chat_rows(ai, csvread.rows_to_text(va),
                              purpose="labs.extraction", user_id="u-acc")
    return agree(va, vb, sex=None, age_years=None), va


def _num_eq(a, b, da=None):
    if a is None or b is None:
        return a is None and b is None
    a, b = float(a), float(b)
    if da is not None:
        return abs(a - b) <= 0.5 * 10 ** (-da) + 1e-9
    return abs(a - b) < 1e-6


def _is_number(s):
    try:
        float(str(s).lstrip("<>"))
        return True
    except (TypeError, ValueError):
        return False


def _score(facts, gold_rows):
    """Return per-field tp/fp/fn + the auto-acceptance safety check."""
    fields = ["analyte", "value", "unit", "flag", "range", "loinc", "date"]
    tp = {f: 0 for f in fields}
    fp = {f: 0 for f in fields}
    fn = {f: 0 for f in fields}
    matched_gold = set()
    auto_accepted_wrong = []
    for f in facts:
        # candidate gold rows: same group (+ same date when the row has one)
        cands = [g for g in gold_rows if g["group"] == f.group
                 and (g.get("collected") in (None, f.collected))]
        hit = None
        for g in cands:
            ok_v = (f.value_kind in ("qual", "range_value")
                    and str(g["value"]).lower() == (f.qual or f.value_raw).lower()) or (
                f.number is not None and _is_number(g["value"])
                and _num_eq(f.number, float(str(g["value"]).lstrip("<>")),
                            printed_decimals(str(g["value"]))))
            if ok_v:
                hit = g
                break
        if hit is None:
            for fld in fields:
                fp[fld] += 1
            if not f.needs_confirm:
                auto_accepted_wrong.append(f)
            continue
        matched_gold.add(id(hit))
        g = hit
        if g.get("canonical_value") is not None:
            val_ok = _num_eq(f.canonical_value, g["canonical_value"], 2)
        elif f.value_kind in ("qual", "range_value"):
            val_ok = str(g["value"]).lower() == (f.qual or f.value_raw).lower()
        else:
            val_ok = _num_eq(f.number, float(str(g["value"]).lstrip("<>")),
                             printed_decimals(str(g["value"])))
        from balm.lanes.labs.engine.units import lookup_unit
        checks = {
            "analyte": f.group == g["group"],
            "value": val_ok,
            "unit": (f.unit_ucum or None) == (lookup_unit(g["unit"]) if g["unit"] else None),
            "flag": (f.flag or None) == (g["flag"] or None),
            "range": (g["low"] is None and g["high"] is None) or (
                _num_eq(f.range_low, g["low"]) and _num_eq(f.range_high, g["high"])),
            "loinc": f.loinc is not None and f.loinc == analytes.BY_KEY[
                f.key].loinc if f.key in analytes.BY_KEY else f.loinc is None,
            "date": (g.get("collected") is None) or (f.collected == g["collected"]),
        }
        for fld in fields:
            if checks[fld]:
                tp[fld] += 1
            else:
                fp[fld] += 1
                if not f.needs_confirm and fld in ("value", "analyte"):
                    auto_accepted_wrong.append(f)
    for g in gold_rows:
        if id(g) not in matched_gold:
            for fld in fields:
                fn[fld] += 1
    return tp, fp, fn, auto_accepted_wrong


def test_seal_intact():
    from . import corpus
    d = corpus.verify_seal()
    assert len(d) == 64


def test_extraction_accuracy_vs_sealed_key(corpus_dir, key):
    totals = {}
    all_auto_wrong = []
    per_file = {}
    for name in PDFS + ["M-portal-export.csv"]:
        gold_rows = key["files"][name]["rows"]
        if name.endswith(".csv"):
            facts, _va = _extract_csv(corpus_dir / name, gold_rows)
        else:
            facts, _va = _extract_pdf(corpus_dir / name, gold_rows)
        tp, fp, fn, auto_wrong = _score(facts, gold_rows)
        all_auto_wrong += [(name, f) for f in auto_wrong]
        per_file[name] = {"n": len(gold_rows), "extracted": len(facts),
                          "tp": tp, "fp": fp, "fn": fn,
                          "needs_confirm": sum(1 for f in facts if f.needs_confirm)}
        for fld in tp:
            t = totals.setdefault(fld, {"tp": 0, "fp": 0, "fn": 0})
            t["tp"] += tp[fld]
            t["fp"] += fp[fld]
            t["fn"] += fn[fld]

    def pr(fld):
        t = totals[fld]
        p = t["tp"] / (t["tp"] + t["fp"]) if t["tp"] + t["fp"] else 1.0
        r = t["tp"] / (t["tp"] + t["fn"]) if t["tp"] + t["fn"] else 1.0
        return p, r

    report = {}
    for fld in ("analyte", "value", "unit", "flag", "range", "loinc", "date"):
        p, r = pr(fld)
        report[fld] = (round(p, 4), round(r, 4))
        print(f"FIELD {fld:8s} P={p:.4f} R={r:.4f}")
    for name, d in per_file.items():
        print(f"FILE {name}: gold={d['n']} extracted={d['extracted']} "
              f"needs_confirm={d['needs_confirm']} "
              f"fp_value={d['fp']['value']} fn_value={d['fn']['value']}")

    # gates
    for fld in ("analyte", "value", "loinc"):
        p, r = pr(fld)
        assert p >= 0.95, (fld, p)
        assert r >= 0.95, (fld, r)
    for fld in ("unit", "flag", "range", "date"):
        p, r = pr(fld)
        assert p >= 0.85, (fld, p, report)
        assert r >= 0.80, (fld, r, report)
    # nothing auto-accepted may contradict the sealed key (never silent)
    assert all_auto_wrong == [], [(n, f.name_raw, f.value_raw)
                                  for n, f in all_auto_wrong]


def test_needs_confirm_only_where_expected(corpus_dir, key):
    """Clean two-voter runs: needs_confirm must come only from genuinely
    uncertain rows (unmapped analytes, deprecated codes), never from voter
    disagreement on clean gold data."""
    facts, _ = _extract_pdf(corpus_dir / "A-portal-cmp.pdf",
                            key["files"]["A-portal-cmp.pdf"]["rows"])
    reasons = [r for f in facts for r in f.confirm_reasons]
    assert "voter_disagreement" not in reasons
    assert "single_voter" not in reasons
    facts_b, _ = _extract_pdf(corpus_dir / "B-labcorp-cbc.pdf",
                              key["files"]["B-labcorp-cbc.pdf"]["rows"])
    # RDW-SD maps to a deprecated LOINC -> mapping_uncertain, by design
    rdwsd = [f for f in facts_b if f.group == "rdw_sd"]
    assert rdwsd and rdwsd[0].needs_confirm
    assert "mapping_uncertain" in rdwsd[0].confirm_reasons
