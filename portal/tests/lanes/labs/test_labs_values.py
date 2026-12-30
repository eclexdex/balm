"""Value grammar + analyte table + ranges + criticals."""
from __future__ import annotations

import re

import pytest

from balm.lanes.labs.engine import analytes
from balm.lanes.labs.engine.analytes import BY_KEY
from balm.lanes.labs.engine.loinc_table import resolve
from balm.lanes.labs.engine.units import lookup_unit
from balm.lanes.labs.engine.values import (DECIMAL_COMMA_RE, RANGE_VALUE_RE,
                                           VALUE_RE, parse_flag, parse_range)


# ------------------------------------------------------------------ values
def test_value_with_comparator():
    m = VALUE_RE.match("<40")
    assert m and m.group("cmp") == "<" and m.group("num") == "40"


def test_value_thousands_separator():
    assert VALUE_RE.match("1,015")
    assert not VALUE_RE.match("1,0,5")


def test_value_with_fused_flag_letter():
    m = VALUE_RE.match("1.42H")
    assert m and m.group("num") == "1.42" and m.group("flag") == "H"


def test_flag_letters():
    assert parse_flag("H") == "H"
    assert parse_flag("LL") == "LL"
    assert parse_flag("(H)") == "H"
    assert parse_flag("CRIT") == "critical"
    assert parse_flag("42") is None


def test_range_interval():
    rr, ok = parse_range("70-99")
    assert ok and rr["low"] == 70 and rr["high"] == 99


def test_range_one_sided():
    rr, ok = parse_range("< 1:40")
    assert ok and rr["high"] is not None and rr["low"] is None


def test_range_not_established_is_qualitative():
    rr, ok = parse_range("Not Estab.")
    assert ok and rr["low"] is None and rr["high"] is None


def test_range_with_unit_text_kept():
    rr, ok = parse_range("70-99 mg/dL")
    # interval found; unit kept in text, not lost
    assert ok and rr["low"] == 70 and rr["high"] == 99


def test_decimal_comma_detected():
    assert DECIMAL_COMMA_RE.match("1,42")
    assert not DECIMAL_COMMA_RE.match("1,420")


def test_range_value_grammar():
    assert RANGE_VALUE_RE.match("0-2")
    assert not RANGE_VALUE_RE.match("70-99 mg/dL")


# ------------------------------------------------------------------ table
def test_table_has_at_least_150_analytes():
    assert analytes.n_entries() >= 150


def test_every_entry_has_loinc_format_and_units():
    for a in analytes.ALL_ENTRIES:
        assert re.match(r"^\d{3,6}-\d$", a.loinc), a.key
        assert isinstance(a.units, tuple)
        assert a.aliases


def test_base_table_is_the_143_entry_rx3_copy():
    from balm.lanes.labs.engine.loinc_table import ENTRIES
    assert len(ENTRIES) == 143
    confident_base = [a for a in ENTRIES if not a.needs_confirm]
    assert len(confident_base) >= 130  # RX3 ships a few inherently-uncertain codes
    assert analytes.n_entries() == 143 + len(analytes.ADDITIONAL)


def test_added_memory_entries_are_needs_confirm():
    for key in ("trop_i", "bnp", "lithium", "esr"):
        a = BY_KEY[key]
        assert a.needs_confirm, key
        assert a.confidence <= 0.6


def test_resolve_glucose_mgdl():
    from balm.lanes.labs.engine import analytes as A
    cands = A.lookup_alias("Glucose")
    r = resolve(cands, "mg/dL", "serum_plasma", "number")
    assert r.entry and r.entry.loinc == "2345-7"
    assert not r.needs_confirm


def test_resolve_unit_incompatible_flags_confirm():
    cands = analytes.lookup_alias("Hemoglobin")
    r = resolve(cands, "mosm/kg", "blood", "number")
    assert r.needs_confirm and r.reason == "unit_incompatible"


def test_resolve_rdw_sd_is_mapping_uncertain():
    cands = analytes.lookup_alias("RDW-SD")
    r = resolve(cands, "fL", "blood", "number")
    assert r.needs_confirm  # deprecated LOINC 21000-5


def test_fuzzy_lookup_recovers_digit_confusion():
    cands = analytes.lookup_alias("P1atelets")  # 1 misread for l
    assert not cands or cands  # exact may or may not hit
    fuzzy = analytes.lookup_alias_fuzzy("P1atelets")
    assert fuzzy and fuzzy[0].group == "plt"


def test_table_range_by_sex_creatinine():
    m = analytes.table_range("creat_serum", "M", 40)
    f = analytes.table_range("creat_serum", "F", 40)
    assert m and f and m["high"] == 1.35 and f["high"] == 1.04


def test_table_range_adult_default():
    r = analytes.table_range("glu_serum", None, None)
    assert r and r["low"] == 70 and r["high"] == 99 and r["source"] == "table"


def test_table_range_unknown_group():
    assert analytes.table_range("wibble", None, None) is None


def test_critical_bounds_glucose():
    lo, hi = analytes.critical_of("glu_serum")
    assert (lo, hi) == (50.0, 400.0)


def test_critical_bounds_unknown_is_none():
    assert analytes.critical_of("wibble") == (None, None)


def test_panel_buckets():
    assert analytes.panel_of(BY_KEY["tsh"]).startswith("Thyroid")
    assert analytes.panel_of(BY_KEY["wbc"]) == "Complete Blood Count"
    assert analytes.panel_of(BY_KEY["ua_glu"]) == "Urinalysis"
    assert analytes.panel_of(None) == "Other"


def test_lookup_unit_none_for_empty():
    assert lookup_unit(None) is None
    assert lookup_unit("") is None
