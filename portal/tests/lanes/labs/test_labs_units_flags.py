"""Bug scan 2026-11-22, S3 and S10: what a flag is worked out from.

S3   a corrected value gets its flag and critical mark worked out again; what
     the report printed (`flag_printed`) is kept apart from what BALM computed.
S10  a number is only compared with a range in its own unit; the range listed
     beside a value is in the unit the value is shown in; a value with no
     flag is "in range" only when it was compared with one (`compared`).

Synthetic data only.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from balm.lanes.labs.engine import analytes, normalize
from balm.lanes.labs.engine.agree import agree, single_voter_rows
from balm.lanes.labs.engine.normalize import Fact, flag_for_number
from balm.lanes.labs.engine.rows import Row

# `compared`, as the page, the export and the other cards read it (the words
# themselves are pinned here: they are part of what Labs hands out)
COMPARED_RANGE, NO_RANGE, NO_UNIT, OTHER_UNIT, NOT_NUMBER = "range", "no_range", "no_unit", "other_unit", "not_number"

CORPUS = Path(__file__).parent / "corpus"
JUDGED = ("flag", "critical", "compared", "range_low", "range_high", "range_text",
          "range_source", "range_unit", "flag_printed", "canonical_value", "canonical_unit")


def _fact(name, value, unit=None, rng=None, flag=None, sex=None, specimen=None):
    rows = [Row(name_raw=name, value_raw=value, unit_raw=unit, range_raw=rng, flag_raw=flag,
                conf=0.97, specimen_hint=specimen) for _ in range(2)]
    (f,) = agree(rows[:1], rows[1:], sex=sex, age_years=None)
    return f


def _manual(ac, rows, day="2026-11-01"):
    r = ac.post("/api/labs/manual", json={"collected_at": day, "rows": rows})
    assert r.status_code == 201, r.text
    rid = r.json()["data"]["report_id"]
    return rid, ac.get(f"/api/labs/reports/{rid}").json()["data"]["facts"]


def _correct(ac, fact, value, **more):
    r = ac.post(f"/api/labs/facts/{fact['fact_id']}/confirm",
                json={"action": "correct", "value": value, **more})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _confirm(ac, fact):
    r = ac.post(f"/api/labs/facts/{fact['fact_id']}/confirm", json={"action": "confirm"})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _summary(ac):
    return ac.get("/api/labs/summary").json()["data"]


# ====================================================================== S3
def test_a_corrected_value_gets_its_flag_and_critical_mark_worked_out_again(harness):
    """The proof (labs_probe part A): potassium 41 corrected to 4.1 stayed
    "very high"; glucose 250 corrected to 85 stayed "high"."""
    ac = harness.login("member")
    _rid, (k,) = _manual(ac, [{"name": "Potassium", "value": "41", "unit": "mmol/L"}])
    assert (k["flag"], k["critical"]) == ("HH", True)
    assert _summary(ac)["critical"] == 1
    fixed = _correct(ac, k, "4.1")
    assert (fixed["flag"], fixed["critical"], fixed["compared"]) == (None, False, COMPARED_RANGE)
    assert fixed["flag_printed"] is None
    _rid, (g,) = _manual(ac, [{"name": "Glucose", "value": "250", "unit": "mg/dL"}])
    assert g["flag"] == "H"
    assert _correct(ac, g, "85")["flag"] is None
    s = _summary(ac)
    assert (s["out_of_range"], s["critical"], s["in_range"]) == (0, 0, 2)
    # and the other way: a value corrected out of range gets the flag it lacked
    _rid, (n,) = _manual(ac, [{"name": "Sodium", "value": "140", "unit": "mmol/L"}])
    assert n["flag"] is None
    low = _correct(ac, n, "118")
    assert (low["flag"], low["critical"]) == ("LL", True)
    # a second correction starts from the report again, not from the last flag
    assert _correct(ac, low, "139")["flag"] is None


def test_what_the_report_printed_is_kept_apart_from_what_balm_computed(harness):
    """A flag the report printed still counts after a correction; a flag BALM
    computed never comes back as if it had been printed."""
    ac = harness.login("member")
    _rid, facts = _manual(ac, [
        {"name": "Glucose", "value": "102", "unit": "mg/dL", "range": "70-99"},              # computed H
        {"name": "Sodium", "value": "141", "unit": "mmol/L", "range": "135-145", "flag": "H"},  # printed H
        {"name": "Chloride", "value": "101", "unit": "mmol/L", "flag": "A"}])               # printed A
    by = {f["group"]: f for f in facts}
    assert (by["glu_serum"]["flag"], by["glu_serum"]["flag_printed"]) == ("H", None)
    assert (by["na"]["flag"], by["na"]["flag_printed"]) == ("H", "H")
    assert (by["cl"]["flag"], by["cl"]["flag_printed"]) == ("A", "A")
    glu = _correct(ac, by["glu_serum"], "95")
    assert (glu["flag"], glu["flag_printed"]) == (None, None)
    na = _correct(ac, by["na"], "140")           # inside 135-145, but the report printed H
    assert (na["flag"], na["flag_printed"]) == ("H", "H")
    cl = _correct(ac, by["cl"], "102")
    assert (cl["flag"], cl["flag_printed"]) == ("A", "A")
    # the person can say what the report prints; that is a printed flag from then on
    again = _correct(ac, glu, "180", flag="H")
    assert (again["flag"], again["flag_printed"]) == ("H", "H")
    # confirming ("It is correct") changes neither
    done = _confirm(ac, na)
    assert (done["flag"], done["flag_printed"], done["needs_confirm"]) == ("H", "H", False)


CORRECTIONS = [
    # name, first value, unit, printed range, printed flag, corrected value
    ("Potassium", "41", "mmol/L", None, None, "4.1"),
    ("Potassium", "4.1", "mmol/L", None, None, "7.4"),
    ("Glucose", "250", "mg/dL", None, None, "85"),
    ("Glucose", "85", "mg/dL", "70-99", None, "120"),
    ("Glucose", "5.6", "mmol/L", "3.9-5.5", None, "4.8"),
    ("Glucose", "4.8", "mmol/L", None, None, "31"),
    ("Glucose", "5.5", None, None, None, "55"),
    ("Hemoglobin", "14.1", "g/dL", None, None, "6.2"),
    ("Hemoglobin", "8.8", "mmol/L", "8.4-10.9", None, "7.0"),
    ("LDL Cholesterol", "4.9", "mmol/L", None, None, "2.1"),
    ("Creatinine", "1.30", "mg/dL", None, None, "0.80"),
    ("Sodium", "141", "mmol/L", "135-145", "H", "140"),
    ("Troponin I", "0.02", "ng/mL", None, None, "0.9"),
    ("TSH", "2.1", "uIU/mL", "0.45-4.50", None, "9.9"),
    ("Zzrombulin", "42", "mg/dL", "10-50", None, "70"),
]


@pytest.mark.parametrize("name,first,unit,rng,printed,second", CORRECTIONS)
def test_correcting_to_a_value_judges_it_as_entering_that_value_does(harness, name, first, unit, rng,
                                                                       printed, second):
    """The rule behind S3, for every kind of row: a value corrected to X has
    the flag, critical mark, range and comparison that X has when it is
    entered directly. (Both members have the same sex on file, so both get
    the same table ranges.)"""
    def row(value):
        out = {"name": name, "value": value}
        for k, v in (("unit", unit), ("range", rng), ("flag", printed)):
            if v:
                out[k] = v
        return out

    a, b = harness.login("member"), harness.login("member")
    for ac in (a, b):
        assert ac.put("/api/labs/prefs", json={"sex": "F", "birth_year": 1980}).status_code == 200
    _rid, (wrong,) = _manual(a, [row(first)])
    corrected = _correct(a, wrong, second)
    _rid, (direct,) = _manual(b, [row(second)])
    assert {k: corrected[k] for k in JUDGED} == {k: direct[k] for k in JUDGED}
    assert corrected["confirm_status"] == "corrected" and corrected["original"]["value_raw"] == first
    # confirming it afterwards changes nothing that was judged
    assert {k: _confirm(a, corrected)[k] for k in JUDGED} == {k: direct[k] for k in JUDGED}


def test_a_correction_uses_the_persons_own_table_range(harness):
    """The correction used to look the table up with no sex or age, so a test
    whose range depends on them lost its range (and so its flag)."""
    ac = harness.login("member")
    assert ac.put("/api/labs/prefs", json={"sex": "F", "birth_year": 1980}).status_code == 200
    _rid, (hgb,) = _manual(ac, [{"name": "Hemoglobin", "value": "14.0", "unit": "g/dL"}])
    assert (hgb["range_low"], hgb["range_high"], hgb["flag"]) == (12.0, 15.5, None)
    low = _correct(ac, hgb, "10.5")
    assert (low["range_low"], low["range_high"], low["flag"], low["compared"]) == (12.0, 15.5, "L", COMPARED_RANGE)


def test_a_correction_never_moves_a_result_to_another_test(harness):
    """Urine glucose read under a URINALYSIS heading is "Glucose" by name. With
    the heading gone the name alone resolves to blood glucose, whose range and
    critical bounds the corrected urine value was then held to."""
    from balm.core import crypto, db as db_mod
    from balm.lanes.labs.engine import store
    ac = harness.login("member")
    uid = ac.user["id"]
    fact = _fact("Glucose", "30", "mg/dL", specimen="urine")
    assert fact.key == "ua_glu" and fact.flag is None
    fact.collected = "2026-11-01"
    con, ukey = db_mod.get_db(), crypto.keyring.for_user(uid)
    rid = store.new_id("r")
    store.save_report(con, ukey, uid, rid, source_kind="file", status="done", job_id=None, payload={})
    (fid,) = store.save_facts(con, ukey, uid, rid, [fact])
    fixed = _correct(ac, {"fact_id": fid}, "500")
    assert (fixed["key"], fixed["group"]) == ("ua_glu", "ua_glu")
    assert (fixed["flag"], fixed["critical"], fixed["range_low"], fixed["range_high"]) == (None, False, None, None)
    # a change of unit may still move it within the same test (mg/dL <-> mmol/L of one group)
    _rid, (glu,) = _manual(ac, [{"name": "Glucose", "value": "100", "unit": "mg/dL"}])
    molar = _correct(ac, glu, "5.0", unit="mmol/L")
    assert (molar["group"], molar["key"], molar["canonical_unit"]) == ("glu_serum", "glu_molar", "mg/dL")


def test_a_unit_given_with_a_correction_clears_the_unit_doubt(harness):
    """The doubts about the unit are worked out again too: they used to be
    carried over from the uncorrected value (and listed twice)."""
    ac = harness.login("member")
    _rid, (g,) = _manual(ac, [{"name": "Glucose", "value": "5.5"}])
    assert g["confirm_reasons"] == ["unit_missing"] and g["compared"] == NO_UNIT
    fixed = _correct(ac, g, "5.5", unit="mmol/L")
    assert fixed["confirm_reasons"] == [] and fixed["needs_confirm"] is False
    assert fixed["canonical_value"] == pytest.approx(99.088) and fixed["compared"] == COMPARED_RANGE
    _rid, (ldl,) = _manual(ac, [{"name": "BUN", "value": "5", "unit": "mmol/L"}])
    assert ldl["confirm_reasons"] == ["unit_incompatible"]
    assert _correct(ac, ldl, "6")["confirm_reasons"] == ["unit_incompatible"]


def test_reading_a_report_again_judges_its_values_afresh(harness):
    """Retry and a job picked up after a restart replace the values: nothing
    of an earlier flag, printed or computed, is carried into the new ones."""
    from balm.core import crypto, db as db_mod
    from balm.lanes.labs.engine import store
    from .conftest import wait_job
    ac = harness.login("member")
    uid = ac.user["id"]
    rows = [{"name": "Glucose", "value": "102", "unit": "mg/dL", "reference_range": "70-99", "flag": None,
             "panel": None, "collected": "2026-03-14", "note": None}]
    data = b"Test,Result,Units,Reference Range\nGlucose,102,mg/dL,70-99\n"
    harness.fake_ai.add_script(json.dumps(rows))
    r = ac.upload("/api/labs/upload", files=[("files", ("m.csv", data, "text/csv"))])
    rid = r.json()["data"][0]["report_id"]
    assert wait_job(ac, r.json()["data"][0]["job_id"])["result"]["status"] == "done"
    (first,) = ac.get(f"/api/labs/reports/{rid}").json()["data"]["facts"]
    assert (first["flag"], first["flag_printed"]) == ("H", None)
    assert _correct(ac, first, "85")["flag"] is None
    store.set_report_status(db_mod.get_db(), crypto.keyring.for_user(uid), uid, rid, "failed", {"error": "synthetic"})
    harness.fake_ai.add_script(json.dumps(rows))
    again = ac.post("/api/labs/retry", json={"report_id": rid})
    assert wait_job(ac, again.json()["data"]["job_id"])["result"]["status"] == "done"
    (second,) = ac.get(f"/api/labs/reports/{rid}").json()["data"]["facts"]
    assert second["fact_id"] != first["fact_id"]
    assert (second["value_raw"], second["flag"], second["flag_printed"], second["compared"]) == (
        "102", "H", None, COMPARED_RANGE)


# ================================================================== S10 (a)
def test_a_value_without_a_usable_unit_is_not_held_to_the_table_range(harness):
    """The proof (labs_probe part D): glucose 5.5 with no unit was "very low,
    critical"; LDL 4.9 mmol/L and triglycerides 12 mmol/L were in range of a
    mg/dL range; BUN 5 mmol/L was "low". Before and after "It is correct"."""
    ac = harness.login("member")
    _rid, facts = _manual(ac, [
        {"name": "Glucose", "value": "5.5"},
        {"name": "LDL", "value": "4.9", "unit": "mmol/L"},
        {"name": "Triglycerides", "value": "12", "unit": "mmol/L"},
        {"name": "BUN", "value": "5", "unit": "mmol/L"},
        {"name": "Potassium", "value": "41", "unit": "furlongs"}])
    why = {"glu_serum": NO_UNIT, "ldl": OTHER_UNIT, "trig": OTHER_UNIT, "bun": OTHER_UNIT, "k": OTHER_UNIT}
    assert {f["group"] for f in facts} == set(why)
    for f in facts:
        for seen in (f, _confirm(ac, f)):
            assert (seen["flag"], seen["critical"], seen["compared"]) == (None, False, why[f["group"]]), seen["name"]
            # the table's range is in another unit: it is not listed beside this value either
            assert (seen["range_low"], seen["range_high"], seen["range_text"], seen["range_source"]) == (
                None, None, None, None), seen["name"]
    s = _summary(ac)
    assert (s["out_of_range"], s["critical"], s["in_range"], s["not_compared"]) == (0, 0, 0, 5)


def test_a_report_range_is_compared_in_the_reports_own_unit_whatever_it_is():
    """The report prints value and range in one unit, so those two can always
    be compared, also when BALM does not know or cannot convert the unit. The
    table's critical bounds (another unit) stay out of it."""
    none = _fact("Glucose", "5.6", None, "3.9-5.5")
    assert (none.flag, none.critical, none.compared, none.range_source) == ("H", False, COMPARED_RANGE, "report")
    assert (none.range_low, none.range_high, none.range_unit) == (3.9, 5.5, None)
    other = _fact("LDL Cholesterol", "2.1", "mmol/L", "0-3.0")
    assert (other.flag, other.compared, other.range_unit, other.canonical_unit) == (
        None, COMPARED_RANGE, "mmol/L", "mmol/L")
    low = _fact("Glucose", "2.0", None, "3.9-5.5")      # 2.0 of what? not "critical" by the mg/dL bound
    assert (low.flag, low.critical) == ("L", False)


def test_a_printed_flag_still_counts_where_nothing_can_be_compared():
    f = _fact("Glucose", "5.5", None, None, "H")
    assert (f.flag, f.flag_printed, f.critical, f.compared, f.range_low) == ("H", "H", False, NO_UNIT, None)


def test_a_test_that_has_no_unit_is_compared_as_before():
    """Arterial pH is not measured in a unit: no unit is not a missing unit."""
    f = _fact("pH, Arterial", "7.10")
    assert f.key == "ph_art"
    assert (f.flag, f.critical, f.compared, f.range_low, f.range_high) == ("LL", True, COMPARED_RANGE, 7.35, 7.45)
    assert _fact("pH, Arterial", "7.40").flag is None


def test_the_critical_bound_of_the_neutrophil_count_is_in_the_counts_own_unit():
    """Found with S10: the bound was 500 (cells/uL) against a count kept in
    10*3/uL, so every normal count was "very low, critical"."""
    for value, unit in (("3.5", "10*3/uL"), ("3500", "/uL"), ("4.2", "K/uL"), ("0.5", "10*3/uL")):
        f = _fact("Absolute Neutrophils", value, unit)
        assert (f.group, f.flag, f.critical) == ("neut_abs", None, False), (value, unit)
    for value, unit in (("0.3", "10*3/uL"), ("300", "/uL")):
        f = _fact("Absolute Neutrophils", value, unit)
        assert (f.flag, f.critical) == ("LL", True), (value, unit)


def test_critical_bounds_lie_outside_the_usual_range_in_the_same_unit():
    """A critical bound inside the table's own usual range is a bound in the
    wrong unit (or a typo): both are stated in the group's canonical unit."""
    for group, (crit_low, crit_high) in analytes.CRITICALS.items():
        for r in analytes.RANGES.get(group, []):
            if crit_low is not None and r.get("low") is not None:
                assert crit_low <= r["low"], group
            if crit_high is not None and r.get("high") is not None:
                assert crit_high >= r["high"], group


# ================================================================== S10 (b)
def _si_facts():
    from balm.lanes.labs.engine import parse, pdf_text
    rows, _notes = parse.parse_pages(pdf_text.to_doc_text((CORPUS / "E-si-molar.pdf").read_bytes()))
    return single_voter_rows(rows, sex=None, age_years=None)


def test_a_report_in_si_units_has_its_range_converted_with_its_value():
    """The proof (si_report_probe): "Glucose 100.89 mg/dL, usual range
    3.9-5.5". The range listed beside a converted value is converted too."""
    by = {f.name: f for f in _si_facts()}
    glu = by["Glucose"]
    assert (glu.value_raw, glu.unit_raw, glu.range_raw) == ("5.6", "mmol/L", "3.9-5.5")   # as printed, kept
    assert glu.canonical_value == pytest.approx(100.8896) and glu.canonical_unit == "mg/dL"
    assert (glu.range_low, glu.range_high) == (pytest.approx(3.9 * 18.016), pytest.approx(5.5 * 18.016))
    assert (glu.range_unit, glu.range_source, glu.range_text) == ("mg/dL", "report", "70.26 - 99.09 mg/dL")
    assert (glu.flag, glu.compared) == ("H", COMPARED_RANGE)
    chol = by["Cholesterol"]                      # a one-sided range
    assert (chol.range_raw, chol.range_low, chol.range_text) == ("<5.2", None, "< 201.1 mg/dL")
    assert chol.range_high == pytest.approx(5.2 * 38.67) and chol.flag is None
    creat = by["Creatinine"]
    assert (creat.range_low, creat.range_high) == (pytest.approx(62 / 88.4), pytest.approx(106 / 88.4))
    assert creat.range_text == "0.7014 - 1.199 mg/dL"
    converted = [f for f in by.values() if f.conv_rule not in (None, "identity")]
    assert len(converted) >= 4
    for f in converted:
        assert f.range_unit == f.canonical_unit, f.name
        assert f.range_low is None or f.range_low <= f.canonical_value <= f.range_high or f.flag, f.name


def test_a_range_that_cannot_be_converted_is_not_listed_beside_a_converted_value():
    words = _fact("Cholesterol", "4.8", "mmol/L", "Not Estab.", sex="M")     # the table's range takes over
    assert (words.range_source, words.range_text, words.range_unit) == ("table", "0 - 200 mg/dL", "mg/dL")
    spans = _fact("Hemoglobin", "8.8", "mmol/L", "<7.4 low; 7.4-9.9 usual")   # no table range without a sex
    assert spans.canonical_unit == "g/dL" and spans.range_raw == "<7.4 low; 7.4-9.9 usual"
    assert (spans.range_low, spans.range_high, spans.range_text, spans.compared, spans.flag) == (
        None, None, None, NO_RANGE, None)
    same_unit = _fact("Hemoglobin", "14.1", "g/dL", "<12 low; 12-16 usual")   # not converted: listed as printed
    assert same_unit.range_text == "<12 low; 12-16 usual"


def test_a_table_range_beside_a_converted_value_names_its_unit():
    """Ask and Case print the value as the report printed it with `range_raw
    or range_text`. A table range against a value printed in another unit
    carries its unit, so their line stays true without a change of theirs."""
    f = _fact("Glucose", "5.0", "mmol/L")
    assert (f.range_text, f.range_unit, f.range_low, f.range_high) == ("70 - 99 mg/dL", "mg/dL", 70.0, 99.0)
    assert _fact("Glucose", "90", "mg/dL").range_text == "70 - 99"            # unchanged where nothing is converted


def _unit_spelling(ucum):
    from balm.lanes.labs.engine.units import UNIT_MAP
    return next((raw for raw, code in UNIT_MAP.items() if code == ucum), None)


def _every_shape_of_row():
    """Every test of the analyte table, in every unit it accepts and in none,
    with and without a printed range and flag, low, usual and high."""
    for entry in analytes.ALL_ENTRIES:
        spellings = [_unit_spelling(u) for u in entry.units] + [None, "furlongs", "mosm/kg"]
        for unit in dict.fromkeys(spellings):
            for value in ("0.02", "4.2", "97", "260", "31000"):
                for rng in (None, "3.5-5.0", "<100", "> or = 60", "Negative"):
                    for flag in (None, "H"):
                        yield entry, unit, value, rng, flag


def test_no_row_of_any_test_is_ever_held_to_a_bound_in_another_unit():
    """The S10 rule as a property of every row finalize can produce. A new
    path that compares across units, or lists a range in one unit beside a
    value in another, fails here."""
    seen = 0
    for entry, unit, value, rng, flag in _every_shape_of_row():
        row = Row(name_raw=entry.aliases[0], value_raw=value, unit_raw=unit, range_raw=rng, flag_raw=flag, conf=0.97)
        p = normalize.prepare(row)
        p.entry = entry
        f = normalize.finalize(p, sex="F", age_years=40, panel_hint=None)
        where = (entry.key, unit, value, rng, flag)
        number = float(value)
        shown = f.canonical_value if f.canonical_value is not None else number
        shown_unit = f.canonical_unit if f.canonical_value is not None else f.unit_ucum
        in_table_unit = (f.conv_rule is not None) or (f.unit_ucum is None and (entry.unitless or not entry.units))
        assert f.flag_printed == flag, where
        # 1. bounds stored with the value are in the unit the value is shown in
        if f.range_low is not None or f.range_high is not None:
            assert f.range_unit == shown_unit, where
            assert f.range_source in ("report", "table"), where
            if f.range_source == "table":
                assert in_table_unit, where
                assert f.range_unit == (entry.canonical if f.conv_rule is not None else None), where
        # 2. "compared" is said exactly when there are such bounds, and then
        #    the computed flag is what the shown value and those bounds give
        assert (f.compared == COMPARED_RANGE) == (f.range_low is not None or f.range_high is not None), where
        if f.compared == COMPARED_RANGE and not f.critical and flag is None:
            printed_bounds = f.range_source == "report"
            lo, hi = f.range_low, f.range_high
            edge = any(b is not None and abs(shown - b) <= 1e-6 * max(1.0, abs(b)) for b in (lo, hi))
            if not (printed_bounds and edge):     # a converted bound is not exact to the last digit
                assert f.flag == flag_for_number(shown, lo, hi, (None, None))[0], where
        # 3. nothing compared: no computed flag, and the reason is one of the four
        if f.compared != COMPARED_RANGE:
            assert f.compared in (NO_RANGE, NO_UNIT, OTHER_UNIT), where
            if not f.critical:
                assert f.flag == flag, where
            if f.compared in (NO_UNIT, OTHER_UNIT):
                assert not in_table_unit and analytes.table_range(entry.group, "F", 40), where
                assert f.compared == (OTHER_UNIT if unit else NO_UNIT), where
        # 4. a critical mark needs the number in the table's unit and beyond the table's bound
        if f.critical:
            cl, ch = analytes.critical_of(entry.group)
            assert in_table_unit, where
            held = f.canonical_value if f.conv_rule is not None else number
            assert (cl is not None and held < cl) or (ch is not None and held > ch), where
            assert f.flag in ("HH", "LL"), where
        seen += 1
    assert seen > 5000


def test_the_codes_of_compared_are_the_ones_the_page_reads():
    assert (normalize.COMPARED_RANGE, normalize.NO_RANGE, normalize.NO_UNIT, normalize.OTHER_UNIT,
            normalize.NOT_NUMBER) == (COMPARED_RANGE, NO_RANGE, NO_UNIT, OTHER_UNIT, NOT_NUMBER)
    viz = (Path(__file__).resolve().parents[3] / "static/lanes/labs/viz.js").read_text()
    assert 'return compared === "range";' in viz
    for code in (NO_RANGE, NO_UNIT, OTHER_UNIT, NOT_NUMBER):
        assert f"\n  {code}: \"" in viz, code


def test_word_results_are_never_called_compared():
    for name, value, rng in (("Nitrite", "Negative", "Negative"), ("Glucose, Urine", "Negative", "Negative"),
                             ("Glucose", "See report", None), ("WBC, Urine", "0-2", "0-5")):
        f = _fact(name, value, None, rng)
        assert f.value_kind not in ("number", "comparator")
        assert (f.compared, f.flag, f.critical) == (NOT_NUMBER, None, False), name
    assert _fact("Nitrite", "Positive", None, "Negative", "A").flag == "A"       # the report's own flag


def test_the_fhir_range_is_stated_in_the_unit_of_the_fhir_value(harness):
    from balm.lanes.labs.engine import fhir
    for f in _si_facts() + [_fact("Glucose", "5.6", None, "3.9-5.5"), _fact("LDL Cholesterol", "2.1", "mmol/L", "0-3.0"),
                            _fact("Glucose", "5.5"), _fact("Glucose", "90", "mg/dL")]:
        obs = fhir.observation(f)
        quantity = obs.get("valueQuantity")
        for rr in obs.get("referenceRange", []):
            for end in ("low", "high"):
                if end in rr:
                    assert quantity is not None or "unit" not in rr[end], f.name
                    if quantity is not None:
                        assert rr[end].get("unit") == quantity["unit"], f.name
    glu = fhir.observation(next(f for f in _si_facts() if f.name == "Glucose"))
    assert glu["valueQuantity"]["unit"] == "mg/dL"
    assert glu["referenceRange"][0]["low"] == {"value": 70.2624, "unit": "mg/dL",
                                               "system": fhir.UCUM_SYS, "code": "mg/dL"}


def test_what_the_export_and_the_other_cards_read_is_in_one_unit(harness):
    """labs.json (the account export, which Ask and the Swarm read) is made of
    these same public facts; Insights and Case read store.all_facts."""
    from balm.core import crypto, db as db_mod
    from balm.lanes.labs import routes
    from balm.lanes.labs.engine import store
    ac = harness.login("member")
    uid = ac.user["id"]
    con, ukey = db_mod.get_db(), crypto.keyring.for_user(uid)
    rid = store.new_id("r")
    store.save_report(con, ukey, uid, rid, source_kind="file", status="done", job_id=None, payload={})
    store.save_facts(con, ukey, uid, rid, _si_facts())
    _manual(ac, [{"name": "LDL", "value": "4.9", "unit": "mmol/L"}, {"name": "Glucose", "value": "5.5"}])
    public = [routes._fact_public(sf) for sf in store.all_facts(con, ukey, uid)]
    assert len(public) >= 6
    for d in public:
        assert {"flag_printed", "range_unit", "compared"} <= set(d)
        if d["range_low"] is not None or d["range_high"] is not None:
            assert d["range_unit"] == (d["canonical_unit"] if d["canonical_value"] is not None else d["unit_ucum"])
    glu = next(d for d in public if d["name"] == "Glucose" and d["unit_raw"] == "mmol/L")
    assert (glu["range_raw"], glu["range_text"], glu["range_unit"]) == ("3.9-5.5", "70.26 - 99.09 mg/dL", "mg/dL")
    # every field the other cards read by name is still there
    for key in ("name", "name_raw", "value_raw", "unit_raw", "unit_ucum", "range_raw", "range_text", "flag",
                "needs_confirm", "note", "report_id", "fact_id", "panel", "collected", "canonical_value",
                "canonical_unit", "range_low", "range_high", "group", "confirm_status", "updated"):
        assert key in glu, key


# ================================================================== S10 (c)
def test_no_known_range_is_counted_as_not_compared_never_as_in_range(harness):
    """The proof (labs_probe part E): hemoglobin 7.5 typed by hand, no range
    known (its range depends on sex), showed green "In range"."""
    ac = harness.login("member")
    _rid, facts = _manual(ac, [
        {"name": "Creatinine", "value": "9.0", "unit": "mg/dL"},
        {"name": "Hemoglobin", "value": "7.5", "unit": "g/dL"},
        {"name": "Ferritin", "value": "2", "unit": "ng/mL"},
        {"name": "Zzrombulin", "value": "42", "unit": "mg/dL"}], day="2026-11-03")
    for f in facts:
        assert (f["flag"], f["compared"], f["range_low"], f["range_high"]) == (None, NO_RANGE, None, None), f["name"]
    for f in ac.get("/api/labs/results").json()["data"]:
        assert f["compared"] == NO_RANGE
    s = _summary(ac)
    assert (s["analytes_tracked"], s["out_of_range"], s["in_range"], s["not_compared"]) == (4, 0, 0, 4)
    tile = next(c for c in ac.get("/api/home/cards").json()["data"]["cards"] if c["kind"] == "labs")
    rows = {r["label"]: r["value"] for r in tile["rows"]}
    assert rows["Outside usual range"] == "0" and rows["Not compared with a range"] == "4"
    # one compared and in range, one compared and out: counted as that
    _manual(ac, [{"name": "Glucose", "value": "90", "unit": "mg/dL"},
                 {"name": "Sodium", "value": "150", "unit": "mmol/L"}], day="2026-11-04")
    s = _summary(ac)
    assert (s["analytes_tracked"], s["out_of_range"], s["in_range"], s["not_compared"]) == (6, 1, 1, 4)


def test_the_home_tile_has_no_not_compared_row_when_everything_was_compared(harness):
    ac = harness.login("member")
    _manual(ac, [{"name": "Glucose", "value": "90", "unit": "mg/dL"}])
    tile = next(c for c in ac.get("/api/home/cards").json()["data"]["cards"] if c["kind"] == "labs")
    assert [r["label"] for r in tile["rows"]] == ["Latest results", "Tests tracked", "Outside usual range"]
    assert (_summary(ac)["in_range"], _summary(ac)["not_compared"]) == (1, 0)


def test_the_explanation_is_not_told_normal_about_a_value_that_was_not_compared(harness):
    ac = harness.login("member")
    _rid, facts = _manual(ac, [{"name": "Hemoglobin", "value": "7.5", "unit": "g/dL"},
                               {"name": "Glucose", "value": "90", "unit": "mg/dL"},
                               {"name": "Sodium", "value": "150", "unit": "mmol/L"}])
    asked = {}
    for f in facts:
        assert ac.post("/api/labs/explain", json={"fact_id": f["fact_id"]}).status_code == 200
        asked[f["group"]] = harness.fake_ai.calls[-1]["messages"][0]["content"]
    assert "Flag: none, and BALM did not compare this value with a reference range." in asked["hgb"]
    assert "Reference range: not provided." in asked["hgb"]
    assert "Flag: none, within the reference range." in asked["glu_serum"]
    assert "Flag: H." in asked["na"]
    assert not any("normal" in text.split("Write 3-5")[0] for text in asked.values())


# ================================================== values stored before
def _stored_before(**over) -> Fact:
    """A fact as the release before 2026-11-22 stored it: one `flag`, no
    `compared`, the report's range in the report's unit."""
    base = dict(key="glu", group="glu_serum", name="Glucose", name_raw="Glucose", loinc="2345-7",
                loinc_display="Glucose [Mass/volume] in Serum or Plasma", panel="Metabolic Panel",
                value_raw="90", value_kind="number", number=90.0, cmp=None, qual=None, unit_raw="mg/dL",
                unit_ucum="mg/dL", canonical_value=90.0, canonical_unit="mg/dL", conv_rule="identity",
                range_raw=None, range_low=70.0, range_high=99.0, range_text="70 - 99", range_source="table",
                flag=None, collected="2026-10-01")
    base.update(over)
    return Fact(**base)


def test_values_stored_before_the_fix_are_judged_by_todays_rules_when_read(harness):
    from balm.core import crypto, db as db_mod
    from balm.lanes.labs.engine import store
    ac = harness.login("member")
    uid = ac.user["id"]
    con, ukey = db_mod.get_db(), crypto.keyring.for_user(uid)
    old = {
        # glucose 5.5, no unit: was "very low, critical" by the mg/dL table
        "no_unit": _stored_before(value_raw="5.5", number=5.5, unit_raw=None, unit_ucum=None, canonical_value=None,
                                  canonical_unit=None, conv_rule=None, flag="LL", critical=True,
                                  needs_confirm=True, confirm_reasons=["unit_missing"]),
        # an SI report: value converted, range not
        "si": _stored_before(key="glu_molar", value_raw="5.6", number=5.6, unit_raw="mmol/L", unit_ucum="mmol/L",
                             canonical_value=100.8896, conv_rule="glu_serum:mmol/L->mg/dL x18.016",
                             range_raw="3.9-5.5", range_low=3.9, range_high=5.5, range_text="3.9-5.5",
                             range_source="report", flag="H", collected="2026-10-02"),
        # a value corrected under the old rules: its stale computed flag came along
        "stale": _stored_before(key="k", group="k", name="Potassium", name_raw="Potassium", value_raw="4.1",
                                number=4.1, unit_raw="mmol/L", unit_ucum="mmol/L", canonical_value=4.1,
                                canonical_unit="mmol/L", range_low=3.5, range_high=5.1, range_text="3.5 - 5.1",
                                flag="HH", original={"value_raw": "41", "unit_raw": "mmol/L", "number": 41.0,
                                                     "canonical_value": 41.0}),
        # flags the old rules could not have computed were printed by the report: kept
        "printed": _stored_before(key="na", group="na", name="Sodium", name_raw="Sodium", value_raw="140",
                                  number=140.0, unit_raw="mmol/L", unit_ucum="mmol/L", canonical_value=140.0,
                                  canonical_unit="mmol/L", range_low=135.0, range_high=145.0,
                                  range_text="135 - 145", flag="H"),
        "word": _stored_before(key="ua_nitrite", group="ua_nitrite", name="Nitrite", name_raw="Nitrite",
                               value_raw="Positive", value_kind="qual", number=None, qual="Positive", unit_raw=None,
                               unit_ucum=None, canonical_value=None, canonical_unit=None, conv_rule=None,
                               range_raw="Negative", range_low=None, range_high=None, range_text="Negative",
                               range_source="report", flag="A"),
        # an ordinary one changes in nothing but the new fields
        "plain": _stored_before(key="cl", group="cl", name="Chloride", name_raw="Chloride", value_raw="110",
                                number=110.0, unit_raw="mmol/L", unit_ucum="mmol/L", canonical_value=110.0,
                                canonical_unit="mmol/L", range_low=98.0, range_high=107.0, range_text="98 - 107",
                                flag="H"),
    }
    assert all(f.compared is None for f in old.values())
    rid = store.new_id("r")
    store.save_report(con, ukey, uid, rid, source_kind="file", status="done", job_id=None, payload={})
    ids = dict(zip(old, store.save_facts(con, ukey, uid, rid, list(old.values()))))
    got = {f["fact_id"]: f for f in ac.get(f"/api/labs/reports/{rid}").json()["data"]["facts"]}
    seen = {name: got[fid] for name, fid in ids.items()}

    f = seen["no_unit"]
    assert (f["flag"], f["critical"], f["compared"], f["range_low"], f["range_text"]) == (
        None, False, NO_UNIT, None, None)
    f = seen["si"]
    assert (f["flag"], f["compared"], f["range_unit"], f["range_text"]) == (
        "H", COMPARED_RANGE, "mg/dL", "70.26 - 99.09 mg/dL")
    assert f["range_low"] == pytest.approx(70.2624) and f["range_raw"] == "3.9-5.5"
    f = seen["stale"]
    assert (f["flag"], f["flag_printed"], f["critical"], f["compared"]) == (None, None, False, COMPARED_RANGE)
    f = seen["printed"]
    assert (f["flag"], f["flag_printed"], f["compared"]) == ("H", "H", COMPARED_RANGE)
    f = seen["word"]
    assert (f["flag"], f["flag_printed"], f["compared"], f["range_text"]) == ("A", "A", NOT_NUMBER, "Negative")
    f = seen["plain"]
    assert (f["flag"], f["flag_printed"], f["critical"], f["compared"], f["range_low"], f["range_high"],
            f["range_text"], f["range_source"], f["range_unit"]) == (
        "H", None, False, COMPARED_RANGE, 98.0, 107.0, "98 - 107", "table", "mmol/L")

    s = _summary(ac)
    assert (s["critical"], s["out_of_range"]) == (0, 3)        # si glucose (newest glucose), sodium, chloride
    # nothing was rewritten by reading; confirming one stores it as it is now shown
    row = con.execute("SELECT payload_enc FROM labs_facts WHERE id=?", (ids["no_unit"],)).fetchone()
    assert ukey.open_json(row["payload_enc"], f"labs:fact:{uid}:{ids['no_unit']}")["flag"] == "LL"
    done = _confirm(ac, seen["no_unit"])
    assert (done["flag"], done["critical"], done["compared"], done["needs_confirm"]) == (None, False, NO_UNIT, False)
    row = con.execute("SELECT payload_enc FROM labs_facts WHERE id=?", (ids["no_unit"],)).fetchone()
    stored = ukey.open_json(row["payload_enc"], f"labs:fact:{uid}:{ids['no_unit']}")
    assert (stored["flag"], stored["critical"], stored["compared"]) == (None, False, NO_UNIT)
    # and a value stored since is returned as stored: the read does not judge it twice
    assert normalize.settle_stored(_fact("Glucose", "5.6", "mmol/L", "3.9-5.5")).range_text == "70.26 - 99.09 mg/dL"
