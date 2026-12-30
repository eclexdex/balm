"""Deterministic parser over the six sealed corpus layouts (PDF text layer)."""
from __future__ import annotations

import pytest

from balm.lanes.labs.engine import parse, pdf_text
from balm.lanes.labs.engine.rows import DocText

from .conftest import corpus  # noqa: F401


def _rows(pdf_path):
    dt = pdf_text.to_doc_text(pdf_path.read_bytes())
    rows, notes = parse.parse_pages(dt)
    return rows, notes, dt


def _by_name(rows, name):
    return [r for r in rows if r.name_raw.lower().startswith(name.lower())]


def test_layout_a_portal_columns(corpus_dir, key):  # noqa: F811
    rows, notes, dt = _rows(corpus_dir / "A-portal-cmp.pdf")
    gold = key["files"]["A-portal-cmp.pdf"]["rows"]
    got = {r.name_raw: r for r in rows}
    assert len(rows) == len(gold), [r.name_raw for r in rows]
    g = got["Glucose"]
    assert g.value_raw == "102" and g.unit_raw == "mg/dL" and g.flag_raw == "H"
    assert g.range_raw == "70-99"
    assert got["Sodium"].value_raw == "140"
    ldl = got["LDL Cholesterol"]
    assert ldl.value_raw == "<40"
    assert dt.collected_hint == "2026-03-14"


def test_layout_b_two_page_cbc(corpus_dir, key):
    rows, notes, dt = _rows(corpus_dir / "B-labcorp-cbc.pdf")
    got = {r.name_raw: r for r in rows}
    assert got["WBC"].value_raw == "6.1"
    assert got["Hemoglobin"].value_raw == "14.2"
    assert got["Platelets"].value_raw == "247"
    assert got["Neutrophils"].value_raw == "45"  # page 2 reached
    rdw = got["RDW"]
    assert rdw.value_raw == "12.4"  # footnote marker stripped


def test_layout_c_ehr_unit_in_name_and_urine(corpus_dir, key):
    rows, notes, dt = _rows(corpus_dir / "C-ehr-ua.pdf")
    got = {r.name_raw: r for r in rows}
    g = got["Glucose"]
    assert g.value_raw == "98"
    assert g.unit_raw == "mg/dL"  # recovered from "(mg/dL)" in the name
    sg = got["Specific Gravity"]
    assert sg.value_raw == "1.015"
    neg = [r for r in rows if r.value_raw.lower() == "negative"
           and r.specimen_hint == "urine"]
    assert len(neg) == 2
    assert neg[0].name_raw == "Glucose, Urine"  # specimen suffix kept, hint set


def test_layout_d_trend_dates_attributed(corpus_dir, key):
    rows, notes, dt = _rows(corpus_dir / "D-portal-trend.pdf")
    gold_rows = key["files"]["D-portal-trend.pdf"]["rows"]
    glu = [r for r in rows if r.name_raw == "Glucose"]
    assert len(glu) == 3
    by_date = {r.collected: r.value_raw for r in glu}
    assert by_date == {"2026-03-14": "102", "2026-06-15": "95",
                       "2026-09-28": "88"}
    assert len(rows) == len(gold_rows)


def test_layout_e_si_molar_units(corpus_dir, key):
    rows, notes, dt = _rows(corpus_dir / "E-si-molar.pdf")
    got = {r.name_raw: r for r in rows}
    assert got["Glucose"].value_raw == "5.6"
    assert got["Glucose"].unit_raw == "mmol/L"
    assert got["Creatinine"].unit_raw == "umol/L"
    assert got["Cholesterol, Total"].value_raw == "4.8"


def test_layout_f_correction_notes_attached(corpus_dir, key):
    rows, notes, dt = _rows(corpus_dir / "F-corrected.pdf")
    got = {r.name_raw: r for r in rows}
    cr = got["Creatinine"]
    assert cr.value_raw == "1.42"
    assert cr.note and "previously reported 1.12" in cr.note
    assert any(n["kind"] == "previous_value" for n in notes)


def test_cancelled_row_never_a_fact(corpus_dir):
    rows, _, _ = _rows(corpus_dir / "A-portal-cmp.pdf")
    assert not any("bilirubin" in r.name_raw.lower() for r in rows)


def test_trend_count_mismatch_abstains():
    pages = [["Test 03/14/26 06/15/26", "Glucose 102 mg/dL"]]
    rows, notes = parse.parse_pages(DocText(pages=pages))
    assert rows == []
    assert any(n["kind"] == "trend_count_mismatch" for n in notes)


def test_legend_and_footer_lines_skipped():
    pages = [["METABOLIC PANEL",
              "Glucose 102 mg/dL 70-99",
              "H = High   L = Low",
              "Page 1 of 2",
              "* = Abnormal",
              "PATIENT: SYNTHIA A. PATIENT"]]
    rows, _ = parse.parse_pages(DocText(pages=pages))
    assert len(rows) == 1 and rows[0].name_raw == "Glucose"


def test_quality_flag_row_confidence_lower_for_unmapped():
    pages = [["METABOLIC PANEL", "Zzrombulin 42 mg/dL 10-50"]]
    rows, _ = parse.parse_pages(DocText(pages=pages))
    assert len(rows) == 1
    assert rows[0].conf <= 0.6  # unmapped label -> low parse confidence
