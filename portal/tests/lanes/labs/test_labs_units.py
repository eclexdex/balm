"""Unit conversions with hand-checked numbers (CONTRACT gate)."""
from __future__ import annotations

import pytest

from balm.lanes.labs.engine import analytes
from balm.lanes.labs.engine.analytes import BY_KEY
from balm.lanes.labs.engine.loinc_table import resolve, to_canonical
from balm.lanes.labs.engine.units import lookup_unit, unit_key


def conv(key, value, unit):
    return to_canonical(BY_KEY[key], value, unit)


def test_glucose_mmol_to_mgdl_hand_checked():
    # 5.6 mmol/L x 18.016 = 100.8896 mg/dL
    v, u, rule = conv("glu_molar", 5.6, "mmol/L")
    assert u == "mg/dL"
    assert v == pytest.approx(100.8896, abs=1e-6)


def test_glucose_identity_mgdl():
    v, u, _ = conv("glu", 102.0, "mg/dL")
    assert (v, u) == (102.0, "mg/dL")


def test_cholesterol_mmol_to_mgdl_hand_checked():
    # 4.8 mmol/L x 38.67 = 185.616 mg/dL
    v, u, _ = conv("chol_molar", 4.8, "mmol/L")
    assert u == "mg/dL"
    assert v == pytest.approx(185.616, abs=1e-6)


def test_creatinine_umol_to_mgdl_hand_checked():
    # 102 umol/L / 88.4 = 1.153846... mg/dL
    v, u, _ = conv("creat_molar", 102.0, "umol/L")
    assert u == "mg/dL"
    assert v == pytest.approx(102 / 88.4, abs=1e-9)


def test_hemoglobin_mmol_to_gdl_hand_checked():
    # 8.8 mmol/L x 1.6114 = 14.18032 g/dL
    v, u, _ = conv("hgb_molar", 8.8, "mmol/L")
    assert u == "g/dL"
    assert v == pytest.approx(14.18032, abs=1e-6)


def test_hemoglobin_gL_to_gdl():
    # 140 g/L x 0.1 = 14.0 g/dL
    v, u, _ = conv("hgb", 140.0, "g/L")
    assert (v, u) == (pytest.approx(14.0), "g/dL")


def test_wbc_10e9L_identity_family():
    # 6.1 x10^9/L == 6.1 10*3/uL
    v, u, _ = conv("wbc", 6.1, "10*9/L")
    assert (v, u) == (6.1, "10*3/uL")


def test_platelets_per_ul_to_10e3():
    v, u, _ = conv("plt", 247000.0, "/uL")
    assert (v, u) == (pytest.approx(247.0), "10*3/uL")


def test_hematocrit_L_per_L_to_pct():
    v, u, _ = conv("hct", 0.421, "L/L")
    assert (v, u) == (pytest.approx(42.1), "%")


def test_conversion_identity_when_canonical():
    assert to_canonical(BY_KEY["na"], 140.0, "mmol/L") is not None
    v, u, rule = to_canonical(BY_KEY["na"], 140.0, "mmol/L")
    assert rule == "identity"


def test_no_crossunit_guess_for_unlisted_unit():
    # meq/L Na maps via conv (1.0); an unlisted unit returns None, never a guess
    assert to_canonical(BY_KEY["plt"], 5.0, "fL") is None


def test_unit_key_normalization():
    assert unit_key("mg/dL") == "mg/dl"
    assert unit_key("(µmol/L)") == "umol/l"
    assert unit_key("x10^3/µL") == "x10^3/ul"
    assert unit_key("mcg/dL") == "ug/dl"


def test_lookup_unit_variants():
    assert lookup_unit("10^3/uL") == "10*3/uL"
    assert lookup_unit("K/uL") == "10*3/uL"
    assert lookup_unit("mmol/L") == "mmol/L"
    assert lookup_unit("banana") is None


def test_added_ionized_calcium_conversion():
    # ionized calcium 1.25 mmol/L x 4.008 = 5.01 mg/dL
    v, u, _ = conv("ca_ion", 1.25, "mmol/L")
    assert u == "mg/dL"
    assert v == pytest.approx(5.01, abs=1e-6)


def test_added_troponin_ng_l():
    # trop T 14 ng/L x 0.001 = 0.014 ng/mL
    v, u, _ = conv("trop_t", 14.0, "ng/L")
    assert u == "ng/mL"
    assert v == pytest.approx(0.014, abs=1e-9)


def test_added_ethanol_gdl():
    v, u, _ = conv("ethanol", 0.08, "g/dL")
    assert u == "mg/dL"
    assert v == pytest.approx(8.0)
