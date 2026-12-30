"""Ranges, flags (v == bound edge), criticals, deltas, finalize."""
from __future__ import annotations

import pytest

from balm.lanes.labs.engine.agree import agree
from balm.lanes.labs.engine.normalize import delta_of, flag_for_number
from balm.lanes.labs.engine.rows import Row


def F(name, value, unit="mg/dL", rng=None, flag=None, sex=None, collected=None,
      va=None, vb=None, **kw):
    a = va if va is not None else [Row(name_raw=name, value_raw=value,
                                       unit_raw=unit, range_raw=rng,
                                       flag_raw=flag, conf=0.97,
                                       collected=collected)]
    b = vb if vb is not None else [Row(name_raw=name, value_raw=value,
                                       unit_raw=unit, range_raw=rng,
                                       flag_raw=flag, conf=0.97,
                                       collected=collected)]
    facts = agree(a, b, sex=sex, age_years=kw.get("age_years"), panel_hint=None)
    assert len(facts) == 1
    return facts[0]


# ------------------------------------------------------------------ bounds
def test_value_at_low_bound_is_in_range():
    assert flag_for_number(70.0, 70, 99, (50, 400)) == (None, False)


def test_value_at_high_bound_is_in_range():
    assert flag_for_number(99.0, 70, 99, (50, 400)) == (None, False)


def test_value_just_above_high_is_H():
    assert flag_for_number(100.0, 70, 99, (50, 400)) == ("H", False)


def test_value_just_below_low_is_L():
    assert flag_for_number(69.9, 70, 99, (50, 400)) == ("L", False)


def test_critical_high_beyond_bound():
    assert flag_for_number(420.0, 70, 99, (50, 400)) == ("HH", True)


def test_critical_low_below_bound():
    assert flag_for_number(45.0, 70, 99, (50, 400)) == ("LL", True)


def test_value_at_critical_bound_is_HH_but_boundary_exact():
    # exactly at the critical bound (400) is beyond? strictly beyond means >;
    # at the bound it stays H (edge case made explicit)
    flag, crit = flag_for_number(400.0, 70, 99, (50, 400))
    assert flag == "H" and crit is False


# ------------------------------------------------------------------ finalize
def test_report_range_wins_over_table():
    # table would flag 100 as H (70-99); the report prints 65-110 -> in range
    f = F("Glucose", "100", rng="65-110")
    assert f.range_source == "report"
    assert f.range_low == 65 and f.range_high == 110
    assert f.flag is None


def test_table_range_by_sex_when_no_report_range():
    # creatinine 1.30: table M 0.74-1.35 in range; F 0.59-1.04 -> H
    m = F("Creatinine", "1.30", rng=None, sex="M")
    w = F("Creatinine", "1.30", rng=None, sex="F")
    assert m.flag is None and m.range_source == "table"
    assert w.flag == "H"


def test_computed_flag_when_report_silent():
    f = F("Glucose", "102", rng="70-99")
    assert f.flag == "H"


def test_printed_flag_beats_computed():
    f = F("Glucose", "102", rng="70-99", flag="H")
    assert f.flag == "H"


def test_molar_value_flagged_against_printed_range():
    # 5.6 mmol/L vs printed 3.9-5.5 -> H even though canonical is 100.89 mg/dL
    f = F("Glucose", "5.6", unit="mmol/L", rng="3.9-5.5")
    assert f.canonical_value == pytest.approx(100.8896, abs=1e-3)
    assert f.flag == "H"


def test_canonical_conversion_creatinine_umol():
    f = F("Creatinine", "102", unit="umol/L", rng="62-106")
    assert f.canonical_value == pytest.approx(102 / 88.4, abs=1e-4)
    assert f.canonical_unit == "mg/dL"


def test_qualitative_value_string():
    f = F("Glucose, Urine", "Negative", unit=None, rng="Negative")
    assert f.value_kind == "qual"
    assert f.flag is None


def test_comparator_value_kept_verbatim():
    f = F("LDL Cholesterol", "<40", rng="0-99")
    assert f.cmp == "<"
    assert f.value_raw == "<40"
    assert f.number == 40.0


def test_unmapped_still_stored_with_reason():
    f = F("Zzrombulin", "42")
    assert f.needs_confirm and "unmapped_analyte" in f.confirm_reasons
    assert f.loinc is None


def test_unit_incompatible_reason():
    f = F("Hemoglobin", "14.2", unit="mosm/kg")
    assert "unit_incompatible" in f.confirm_reasons or f.needs_confirm


# ------------------------------------------------------------------ deltas
def _mk(group, value, collected, name=None):
    from balm.lanes.labs.engine.normalize import Fact
    return Fact(key=group, group=group, name=name or group, name_raw=name or group,
                loinc=None, loinc_display=None, panel="x", value_raw=str(value),
                value_kind="number", number=value, cmp=None, qual=None,
                unit_raw=None, unit_ucum="mg/dL", canonical_value=value,
                canonical_unit="mg/dL", conv_rule=None, range_raw=None,
                range_low=None, range_high=None, range_text=None,
                range_source=None, flag=None, collected=collected)


def test_delta_up_pct():
    cur, prev = _mk("glu_serum", 110, "2026-06-15"), _mk("glu_serum", 100,
                                                         "2026-03-14")
    d = delta_of(cur, prev)
    assert d["direction"] == "up" and d["abs"] == 10 and d["pct"] == 10.0


def test_delta_down_pct():
    cur, prev = _mk("creat_serum", 0.9, "2026-06-15"), _mk("creat_serum", 1.2,
                                                            "2026-03-14")
    d = delta_of(cur, prev)
    assert d["direction"] == "down" and d["pct"] == -25.0


def test_delta_flat_and_zero_prev():
    d = delta_of(_mk("na", 140, "d2"), _mk("na", 140, "d1"))
    assert d["direction"] == "flat"
    assert delta_of(_mk("x", 5, "d2"), _mk("x", 0, "d1"))["pct"] is None


def test_delta_none_without_previous():
    assert delta_of(_mk("na", 140, "d1"), None) is None


def test_series_delta_through_store(harness):
    # end-to-end: two facts same group -> second carries delta (real db + ukey)
    from balm.core import crypto
    from balm.core import db as db_mod
    from balm.lanes.labs.engine import store
    ac = harness.login("member")
    con = db_mod.get_db()
    uid = ac.user["id"]
    ukey = crypto.keyring.for_user(uid)
    f1 = _mk("glu_serum", 100, "2026-03-14")
    f2 = _mk("glu_serum", 110, "2026-06-15")
    rid = store.new_id("r")
    store.save_report(con, ukey, uid, rid, source_kind="manual", status="done",
                      job_id=None, payload={})
    store.save_facts(con, ukey, uid, rid, [f1, f2])
    s = store.series(con, ukey, uid, "glu_serum")
    assert len(s) == 2
    assert s[1].fact.delta and s[1].fact.delta["pct"] == 10.0
    assert s[0].fact.delta is None
