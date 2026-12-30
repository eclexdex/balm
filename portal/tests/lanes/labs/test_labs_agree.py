"""Two-voter agreement + needs_confirm gates (the never-silent-accept rules)."""
from __future__ import annotations

from balm.lanes.labs.engine.agree import agree, single_voter_rows
from balm.lanes.labs.engine.rows import Row


def R(name, value, unit="mg/dL", conf=0.97, **kw):
    return Row(name_raw=name, value_raw=value, unit_raw=unit, conf=conf, **kw)


def test_both_voters_agree_accepted():
    facts = agree([R("Glucose", "102")], [R("Glucose", "102")], sex=None,
                  age_years=None)
    assert len(facts) == 1
    f = facts[0]
    assert not f.needs_confirm and f.confirm_reasons == []
    assert f.canonical_value == 102.0


def test_disagreement_needs_confirm_with_both_candidates():
    facts = agree([R("Glucose", "102")], [R("Glucose", "107")], sex=None,
                  age_years=None)
    f = facts[0]
    assert f.needs_confirm
    assert "voter_disagreement" in f.confirm_reasons
    vals = sorted(c["value"] for c in f.candidates)
    assert vals == ["102", "107"]
    # the parser's value is kept as primary, the other never discarded
    assert f.value_raw == "102"


def test_model_only_row_needs_confirm():
    facts = agree([], [R("Sodium", "140", "mmol/L")], sex=None, age_years=None)
    assert len(facts) == 1
    assert facts[0].needs_confirm
    assert "single_voter" in facts[0].confirm_reasons


def test_parser_only_row_needs_confirm():
    facts = agree([R("Sodium", "140", "mmol/L")], [], sex=None, age_years=None)
    assert facts[0].needs_confirm
    assert "single_voter" in facts[0].confirm_reasons


def test_low_confidence_parser_row_gated():
    facts = agree([R("Glucose", "102", conf=0.7)], [R("Glucose", "102", conf=0.9)],
                  sex=None, age_years=None)
    assert facts[0].needs_confirm
    assert "low_confidence" in facts[0].confirm_reasons


def test_unit_conflict_between_voters():
    # same analyte key (Hemoglobin), printed in different units
    facts = agree([R("Hemoglobin", "14.2", "g/dL")], [R("Hemoglobin", "142", "g/L")],
                  sex=None, age_years=None)
    reasons = facts[0].confirm_reasons
    assert "unit_conflict" in reasons


def test_cross_unit_voters_land_as_two_single_voter_facts():
    # mg/dL vs mmol/L resolve to different LOINC codes: nothing is merged, both
    # rows surface as needs_confirm (never silently unified or dropped)
    facts = agree([R("Glucose", "102", "mg/dL")], [R("Glucose", "5.6", "mmol/L")],
                  sex=None, age_years=None)
    assert len(facts) == 2
    assert all(f.needs_confirm for f in facts)
    assert {f.group for f in facts} == {"glu_serum"}


def test_agreement_at_coarser_precision():
    facts = agree([R("Creatinine", "1.15")], [R("Creatinine", "1.2")],
                  sex=None, age_years=None)
    # 1.2 vs 1.15: coarser printed precision is 1 decimal -> 1.2 == 1.2 agree
    assert not facts[0].needs_confirm or "voter_disagreement" not in facts[0].confirm_reasons


def test_qualitative_agreement():
    rows_a = [Row(name_raw="Glucose, Urine", value_raw="Negative", conf=0.95)]
    rows_b = [Row(name_raw="Glucose, Urine", value_raw="negative", conf=0.9)]
    facts = agree(rows_a, rows_b, sex=None, age_years=None)
    assert not facts[0].needs_confirm


def test_qualitative_disagreement():
    rows_a = [Row(name_raw="Glucose, Urine", value_raw="Negative", conf=0.95)]
    rows_b = [Row(name_raw="Glucose, Urine", value_raw="Trace", conf=0.9)]
    facts = agree(rows_a, rows_b, sex=None, age_years=None)
    assert facts[0].needs_confirm


def test_unmapped_analyte_needs_confirm():
    facts = agree([R("Zzrombulin", "42")], [R("Zzrombulin", "42")], sex=None,
                  age_years=None)
    f = facts[0]
    assert f.needs_confirm and "unmapped_analyte" in f.confirm_reasons
    assert f.loinc is None


def test_unit_missing_needs_confirm():
    facts = agree([R("Glucose", "102", unit=None)], [R("Glucose", "102", unit=None)],
                  sex=None, age_years=None)
    assert "unit_missing" in facts[0].confirm_reasons


def test_degraded_single_voter_path_marks_everything():
    rows = [R("Glucose", "102"), R("Sodium", "140", "mmol/L")]
    facts = single_voter_rows(rows, sex=None, age_years=None)
    assert len(facts) == 2
    assert all(f.needs_confirm for f in facts)
    assert all("ai_unavailable_single_voter" in f.confirm_reasons for f in facts)


def test_never_silent_when_all_rows_disagree():
    a = [R("Glucose", "102"), R("Sodium", "140", "mmol/L"), R("Calcium", "9.4")]
    b = [R("Glucose", "88"), R("Sodium", "155", "mmol/L"), R("Calcium", "7.1")]
    facts = agree(a, b, sex=None, age_years=None)
    assert len(facts) == 3
    assert all(f.needs_confirm for f in facts)
    assert all(f.candidates for f in facts)
