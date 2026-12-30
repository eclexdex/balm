"""Insights engine unit tests (pure library, no Starlette)."""
from __future__ import annotations

import math

import pytest

from balm.lanes.insights import engine


def fact(day, value, *, group="hgb", name="Hemoglobin", unit="g/dL",
         lo=13.0, hi=17.0, flag=None, created="2026-01-01T00:00:00+00:00",
         fact_id=None):
    return {"fact_id": fact_id or f"f{day}", "report_id": "r1",
            "group": group, "name": name, "collected": day,
            "created": created, "value": value, "unit": unit,
            "raw_unit": unit, "range_low": lo, "range_high": hi,
            "flag": flag, "panel": ""}


# ------------------------------------------------------------- statistics
def test_mean_and_sample_std():
    assert engine.mean([1.0, 2.0, 3.0]) == 2.0
    assert engine.sample_std([1.0]) == 0.0
    sd = engine.sample_std([2.0, 4.0])
    assert math.isclose(sd, math.sqrt(2.0))


# ------------------------------------------------------------- sigma flags
def test_sigma_flag_on_jump_vs_own_history():
    pts = [fact("2026-05-01", 13.5), fact("2026-06-01", 13.6),
           fact("2026-07-01", 13.4), fact("2026-08-01", 13.5),
           fact("2026-09-01", 17.9)]
    st = engine.analyze_series({"group": "hgb", "name": "Hemoglobin",
                                "unit": "g/dL", "points": pts})
    sigma = [f for f in st["flags"] if f["kind"] == "sigma"]
    assert len(sigma) == 1
    ev = sigma[0]["evidence"]
    assert ev["direction"] == "up"
    assert ev["z"] > 2
    assert ev["baseline_n"] == 4
    assert st["z"] == pytest.approx(ev["z"], abs=0.01)
    assert "own history" in sigma[0]["message"]


def test_no_sigma_flag_when_stable():
    pts = [fact("2026-05-01", 13.5), fact("2026-06-01", 13.5),
           fact("2026-07-01", 13.5), fact("2026-08-01", 13.6)]
    st = engine.analyze_series({"group": "hgb", "name": "Hemoglobin",
                                "unit": "g/dL", "points": pts})
    assert [f for f in st["flags"] if f["kind"] == "sigma"] == []


def test_sigma_needs_three_prior_points():
    pts = [fact("2026-05-01", 13.5), fact("2026-06-01", 13.5),
           fact("2026-07-01", 19.0)]
    st = engine.analyze_series({"group": "hgb", "name": "Hemoglobin",
                                "unit": "g/dL", "points": pts})
    assert [f for f in st["flags"] if f["kind"] == "sigma"] == []


def test_sigma_down_direction():
    pts = [fact(d, v) for d, v in
           [("2026-05-01", 15.0), ("2026-06-01", 15.1),
            ("2026-07-01", 14.9), ("2026-08-01", 15.0),
            ("2026-09-01", 10.0)]]
    st = engine.analyze_series({"group": "hgb", "name": "Hemoglobin",
                                "unit": "g/dL", "points": pts})
    sigma = [f for f in st["flags"] if f["kind"] == "sigma"]
    assert len(sigma) == 1 and sigma[0]["evidence"]["direction"] == "down"


def test_zero_variance_history_never_divides_by_zero():
    pts = [fact("2026-05-01", 13.5), fact("2026-06-01", 13.5),
           fact("2026-07-01", 13.5), fact("2026-08-01", 18.0)]
    st = engine.analyze_series({"group": "hgb", "name": "Hemoglobin",
                                "unit": "g/dL", "points": pts})
    # sd == 0 -> z undefined -> no sigma flag (honest, no crash)
    assert [f for f in st["flags"] if f["kind"] == "sigma"] == []


# --------------------------------------------------------- range_persist
def test_range_persist_uses_lab_flags_same_direction():
    pts = [fact("2026-05-01", 13.5, flag=None),
           fact("2026-06-01", 17.6, flag="H"),
           fact("2026-07-01", 17.8, flag="H")]
    st = engine.analyze_series({"group": "hgb", "name": "Hemoglobin",
                                "unit": "g/dL", "points": pts})
    rp = [f for f in st["flags"] if f["kind"] == "range_persist"]
    assert len(rp) == 1
    assert rp[0]["evidence"]["direction"] == "H"
    assert "reference range" in rp[0]["message"]


def test_range_persist_rejects_direction_flip():
    pts = [fact("2026-05-01", 13.5, flag=None),
           fact("2026-06-01", 12.0, flag="L"),
           fact("2026-07-01", 17.8, flag="H")]
    st = engine.analyze_series({"group": "hgb", "name": "Hemoglobin",
                                "unit": "g/dL", "points": pts})
    assert [f for f in st["flags"] if f["kind"] == "range_persist"] == []


def test_range_persist_needs_earlier_in_range_point():
    pts = [fact("2026-05-01", 18.0, flag="H"),
           fact("2026-06-01", 18.1, flag="H")]
    st = engine.analyze_series({"group": "hgb", "name": "Hemoglobin",
                                "unit": "g/dL", "points": pts})
    assert [f for f in st["flags"] if f["kind"] == "range_persist"] == []


# -------------------------------------------------------------- grouping
def test_series_by_analyte_groups_and_sorts():
    labs = [fact("2026-07-01", 13.4), fact("2026-05-01", 13.5),
            fact("2026-06-01", 13.6, group="glu", name="Glucose")]
    out = engine.series_by_analyte(labs)
    assert set(out) == {"hgb", "glu"}
    assert [p["collected"] for p in out["hgb"]["points"]] == \
        ["2026-05-01", "2026-07-01"]


def test_analyze_sorts_flags_deterministically():
    labs = ([fact(f"2026-0{i}-01", v, flag=("H" if i >= 4 else None))
             for i, v in enumerate([13.5, 13.6, 13.4, 17.6], start=1)]
            + [fact("2026-05-01", 17.9, group="glu", name="Glucose",
                    flag="H"),
               fact("2026-06-01", 18.1, group="glu", name="Glucose",
                    flag="H"),
               fact("2026-07-01", 18.2, group="glu", name="Glucose",
                    flag="H")])
    res = engine.analyze({"labs": labs, "meds": [], "problems": []})
    kinds = [(f["kind"], f["group"]) for f in res["flags"]]
    assert kinds == sorted(kinds, key=lambda t: (
        {"sigma": 0, "range_persist": 1}[t[0]], t[1]))


# ------------------------------------------------------------- input hash
def _sources():
    labs = [fact("2026-05-01", 13.5), fact("2026-06-01", 13.6)]
    meds = [{"name": "Syntheticamine", "code": "123456", "active": True,
             "start_day": "2026-06-15", "end_day": None}]
    problems = [{"code": "12345678", "display": "Synthetic fatigue",
                 "status": "active", "effective_dt": "2026-07-05",
                 "created": "2026-07-06T00:00:00+00:00"}]
    return {"labs": labs, "meds": meds, "problems": problems}


def test_input_hash_stable_and_sensitive():
    s = _sources()
    h0 = engine.input_hash(s)
    assert engine.input_hash(s) == h0  # deterministic
    assert len(h0) == 64

    s2 = _sources()
    s2["labs"][1]["value"] = 13.7
    assert engine.input_hash(s2) != h0  # a changed value flips staleness

    s3 = _sources()
    s3["labs"][1]["fact_id"] = "OTHER-ID"
    s3["labs"][1]["name"] = "Hemoglobin, whole blood"
    assert engine.input_hash(s3) == h0  # ids/labels never flip staleness

    s4 = _sources()
    s4["meds"][0]["end_day"] = "2026-09-01"
    assert engine.input_hash(s4) != h0  # med window change -> stale

    s5 = _sources()
    s5["problems"] = []
    assert engine.input_hash(s5) != h0


def test_input_hash_float_noise_rounded():
    s = _sources()
    s2 = _sources()
    s2["labs"][0]["value"] = 13.5 + 1e-12
    assert engine.input_hash(s2) == engine.input_hash(s)


# ---------------------------------------------------------- cooccurrence
def test_cooccurrence_window_rules():
    meds = [{"name": "MedA", "code": "1", "active": True,
             "start_day": "2026-06-15", "end_day": "2026-08-15"},
            {"name": "MedB", "code": "2", "active": True,
             "start_day": "2026-01-01", "end_day": None}]
    problems = [
        {"code": "111111", "display": "Inside A", "status": "active",
         "effective_dt": "2026-07-01", "created": "2026-07-02T00:00:00Z"},
        {"code": "222222", "display": "Before A", "status": "active",
         "effective_dt": "2026-01-05", "created": "2026-01-06T00:00:00Z"},
        {"code": "333333", "display": "Edge of A", "status": "active",
         "effective_dt": "2026-08-15", "created": ""},
        {"code": "444444", "display": "Open-ended B", "status": "resolved",
         "effective_dt": "2026-09-30", "created": ""},
    ]
    rows = engine.cooccurrence(meds, problems)
    pairs = {(r["med"], r["problem"]) for r in rows}
    assert pairs == {("MedA", "Inside A"), ("MedA", "Edge of A"),
                     ("MedB", "Open-ended B"), ("MedB", "Before A"),
                     ("MedB", "Inside A"), ("MedB", "Edge of A")}


def test_cooccurrence_falls_back_to_created_date():
    meds = [{"name": "MedA", "code": "1", "active": True,
             "start_day": "2026-01-01", "end_day": None}]
    problems = [{"code": "9", "display": "No effective date",
                 "status": "active", "effective_dt": "",
                 "created": "2026-03-01T10:00:00+00:00"}]
    rows = engine.cooccurrence(meds, problems)
    assert len(rows) == 1 and rows[0]["problem_date"] == "2026-03-01"


def test_cooccurrence_skips_meds_without_start():
    meds = [{"name": "NoStart", "code": "1", "active": True,
             "start_day": "", "end_day": None}]
    rows = engine.cooccurrence(meds, [{"code": "9", "display": "P",
                                       "status": "active",
                                       "effective_dt": "2026-01-01",
                                       "created": ""}])
    assert rows == []


# ------------------------------------------------------------- validators
def test_check_group_charset():
    assert engine.check_group("hgb") == "hgb"
    assert engine.check_group("unmapped:creatinine_rat") == \
        "unmapped:creatinine_rat"
    for bad in ("HGB", "hgb x", "../etc", "", "x" * 81, 7, None):
        with pytest.raises(engine.BadParam):
            engine.check_group(bad)


def test_flag_key_identity_rules():
    f1 = {"kind": "sigma", "group": "hgb", "opened_at": "2026-09-01",
          "evidence": {"value": 17.9}}
    f2 = {"kind": "sigma", "group": "hgb", "opened_at": "2026-09-01",
          "evidence": {"value": 17.9000000001}}  # rounded -> same key
    f3 = {"kind": "sigma", "group": "hgb", "opened_at": "2026-09-01",
          "evidence": {"value": 17.8}}
    assert engine.flag_key(f1) == engine.flag_key(f2)
    assert engine.flag_key(f1) != engine.flag_key(f3)


def test_series_hash_covers_dates_values_units():
    pts = [fact("2026-05-01", 13.5), fact("2026-06-01", 13.6)]
    h = engine.series_hash(pts)
    assert len(h) == 64
    assert engine.series_hash(list(reversed(pts))) != h  # order matters
    pts2 = [fact("2026-05-01", 13.5), fact("2026-06-01", 13.7)]
    assert engine.series_hash(pts2) != h


def test_timeline_titles_capped():
    t = engine.timeline_title_run(3, 4)
    assert t == "Insights run: 3 new flags"
    assert engine.timeline_title_run(0, 0) == "Insights run: no new flags"
    assert engine.timeline_title_run(1, 1) == "Insights run: 1 new flag"
    long = engine.timeline_title_explain("X" * 300)
    assert len(long) <= engine.TITLE_MAX


def test_banner_constant_is_the_visible_one():
    assert engine.BANNER == "AI-generated — verify with your clinician"


# ------------------------------------------- QA 2026-11-09: plain messages
def test_flag_messages_are_plain_words():
    """Flag text is read by patients (page, timeline, export): it says higher
    or lower and above or below, with the numbers, and carries no sigma / z= /
    n= / (H) shorthand."""
    up = [fact("2026-05-01", 13.5), fact("2026-06-01", 13.6),
          fact("2026-07-01", 13.4), fact("2026-08-01", 13.5),
          fact("2026-09-01", 17.9)]
    st = engine.analyze_series({"group": "hgb", "name": "Hemoglobin",
                                "unit": "g/dL", "points": up})
    msg = next(f["message"] for f in st["flags"] if f["kind"] == "sigma")
    assert msg == ("Hemoglobin is much higher than your own history: 17.9 g/dL "
                   "against a usual 13.5 g/dL (from 4 earlier results).")
    down = [fact("2026-05-01", 13.5), fact("2026-06-01", 13.6),
            fact("2026-07-01", 13.4), fact("2026-08-01", 13.5),
            fact("2026-09-01", 9.0)]
    st = engine.analyze_series({"group": "hgb", "name": "Hemoglobin",
                                "unit": "", "points": down})
    msg = next(f["message"] for f in st["flags"] if f["kind"] == "sigma")
    assert "much lower than your own history: 9 against a usual 13.5 (" in msg
    low = [fact("2026-05-01", 13.5, flag=None),
           fact("2026-06-01", 11.0, flag="L"),
           fact("2026-07-01", 10.8, flag="L")]
    st = engine.analyze_series({"group": "hgb", "name": "Hemoglobin",
                                "unit": "g/dL", "points": low})
    rp = next(f["message"] for f in st["flags"] if f["kind"] == "range_persist")
    assert rp == f"Hemoglobin has been below the reference range for the last {engine.PERSIST_MIN} results."
    for text in (msg, rp):
        assert not any(tok in text for tok in ("σ", "z=", "n=", "(H)", "(L)"))
