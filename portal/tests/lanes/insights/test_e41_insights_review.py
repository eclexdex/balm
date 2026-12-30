"""E41, second review of Insights (3 December 2026), through the real routes.

1. A test Labs always holds "To check" because its NAME does not say how it
   was measured (every eGFR, every plain LDL, RDW and some thirty more) keeps
   its chart, its latest value, its flags and its AI note. Only a doubt about
   the value itself leaves it out: its number, its unit, or a row Labs could
   not tell the test of.
2. A result whose own printed range is in another unit is not shown inside
   another result's range: no single range, no band, and the AI is told.
Also: one result's range is not given as the range of results that have none,
and the list of AI notes does not fail when Labs cannot be read.

Every value here is synthetic. The AI is the harness fake model: the tests
read the prompt it was sent and what the page is given back.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from balm.core import crypto as crypto_mod
from balm.core import db as db_mod
from balm.lanes.insights import engine
from balm.lanes.labs.engine import store as labs_store

PNG = Path(__file__).resolve().parents[1] / "labs" / "corpus" / "P-photo-cbc.png"


def data(r):
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]


def manual(u, day, name, value, unit, rng=None, flag=None):
    row = {"name": name, "value": str(value), "unit": unit}
    if rng is not None:
        row["range"] = rng
    if flag:
        row["flag"] = flag
    r = u.post("/api/labs/manual", json={"collected_at": day, "rows": [row]})
    assert r.status_code == 201, r.text
    return r.json()["data"]["report_id"]


def explain_prompt(harness, u, group):
    harness.fake_ai.add_script("Synthetic note.")
    out = data(u.post("/api/insights/explain", json={"group": group}))
    call = [c for c in harness.fake_ai.calls if c["purpose"] == "insights.explain"][-1]
    return out, call["messages"][-1]["content"]


def analyte(u, group):
    ov = data(u.get("/api/insights/overview"))
    return next(a for a in ov["analytes"] if a["group"] == group)


def group_of(u, starts):
    ov = data(u.get("/api/insights/overview"))
    return next(a["group"] for a in ov["analytes"] if a["name"].lower().startswith(starts))


def _own(member):
    uid = member.user["id"]
    return db_mod.get_db(), crypto_mod.keyring.for_user(uid), uid


def labs_fact(member, report_id):
    return data(member.get(f"/api/labs/reports/{report_id}"))["facts"][0]


def hold(member, report_id, reasons, written=None):
    """Put the one value of a report in Labs' "To check" list for `reasons`, as
    a read of a report leaves it (through the Labs store's own writer)."""
    con, ukey, uid = _own(member)
    sf = labs_store.facts_for_report(con, ukey, uid, report_id)[0]
    sf.fact.needs_confirm = True
    sf.fact.confirm_reasons = list(reasons)
    if written is not None:
        sf.fact.value_raw = written
    labs_store.update_fact(con, ukey, uid, sf.id, sf.fact, sf.confirm_status)


EGFR = [("2026-01-10", 92), ("2026-03-10", 90), ("2026-05-10", 91), ("2026-07-10", 89),
        ("2026-09-10", 38), ("2026-10-10", 35)]
LDL = [("2026-01-10", 96), ("2026-03-10", 99), ("2026-05-10", 97), ("2026-07-10", 98),
       ("2026-09-10", 171)]


def seed_egfr_ldl(u):
    ids = [manual(u, day, "eGFR", v, "mL/min/1.73m2", ">59") for day, v in EGFR]
    return ids + [manual(u, day, "LDL Cholesterol", v, "mg/dL", "0-99") for day, v in LDL]


HGB_STABLE = [("2026-05-01", 13.5), ("2026-06-01", 13.6), ("2026-07-01", 13.4), ("2026-08-01", 13.5)]


def seed_hgb(u, extra=()):
    return [manual(u, day, "Hemoglobin", v, "g/dL", "13.0-17.0")
            for day, v in list(HGB_STABLE) + list(extra)]


# --------------------------- BLOCKING 1: tests Labs holds only for their name
def test_egfr_and_ldl_held_only_for_their_name_keep_flags_latest_value_and_note(harness, member):
    ids = seed_egfr_ldl(member)
    held = [labs_fact(member, rid) for rid in ids]
    # Labs holds every one of them "To check", and only because of the name
    assert all(f["needs_confirm"] and f["confirm_reasons"] == ["mapping_uncertain"] for f in held)
    assert [f["flag"] for f in held] == [None] * 4 + ["L", "L"] + [None] * 4 + ["H"]

    run = data(member.post("/api/insights/run", json={}))
    assert sorted((f["kind"], f["group"]) for f in run["flags"]) == [
        ("range_persist", "egfr"), ("sigma", "ldl")]
    said = {f["group"]: f["message"] for f in run["flags"]}
    assert "is much higher than your own history: 171 mg/dL against a usual 97.5 mg/dL" in said["ldl"]
    assert "has been below the reference range for the last 2 results" in said["egfr"]

    for group, n, latest in (("egfr", 6, 35), ("ldl", 5, 171)):
        a = analyte(member, group)
        assert (a["n"], a["to_check"], a["latest"]["value"], a["open_flags"]) == (n, 0, latest, 1)
        det = data(member.get(f"/api/insights/analytes/{group}"))
        assert [p["needs_confirm"] for p in det["points"]] == [False] * n
        assert det["stats"]["to_check"] == 0 and det["stats"]["latest"]["value"] == latest
        assert len(det["flags"]) == 1
        # eGFR's unit is only spelled another way than Labs spells it: its range
        # was not printed "in another unit"
        assert not any(p["range_other_unit"] for p in det["points"])
        assert det["stats"]["ranges_differ"] is False

    out, prompt = explain_prompt(harness, member, "egfr")
    lines = prompt.splitlines()
    assert lines[0].startswith("Analyte: ") and "(6 results" in lines[0]
    assert any(ln.startswith("2026-10-10: 35 ") and "marked Low" in ln for ln in lines)
    assert "waiting to be checked" not in prompt
    assert out["explain"]["n_points"] == 6 and out["explain"]["stale"] is False


def test_the_first_run_after_the_release_keeps_their_open_flags_and_their_notes(harness, member, monkeypatch):
    seed_egfr_ldl(member)
    # as the release before E41 ran and wrote notes: every result on file counted
    with monkeypatch.context() as m:
        m.setattr(engine, "checked", lambda points: list(points))
        before = data(member.post("/api/insights/run", json={}))
        assert before["new_flags"] == 2
        harness.fake_ai.add_script("Synthetic note about eGFR.")
        note = data(member.post("/api/insights/explain", json={"group": "egfr"}))["explain"]
    # ... and now the release: nothing of theirs changed, so nothing is out of date
    assert data(member.get("/api/insights/overview"))["stale"] is False
    after = data(member.post("/api/insights/run", json={}))
    assert (after["new_flags"], after["resolved"], after["open_flags"]) == (0, 0, 2)
    notes = data(member.get("/api/insights/explains/egfr"))["explains"]
    assert [(n["id"], n["stale"]) for n in notes] == [(note["id"], False)]


def _photo_row(name, value, unit, rng, flag, day):
    return {"name": name, "value": value, "unit": unit, "reference_range": rng,
            "flag": flag, "panel": None, "collected": day, "note": None}


def _wait_job(u, job_id, timeout_s=15.0):
    end = time.time() + timeout_s
    last = None
    while time.time() < end:
        last = data(u.get(f"/api/labs/jobs/{job_id}"))
        if last["status"] in ("done", "failed"):
            return last
        time.sleep(0.05)
    return last


def test_an_egfr_two_reads_agree_on_counts_though_labs_adds_low_confidence_for_the_name(harness, member):
    """Labs agree.py: the confidence of a read is capped by the confidence of
    the name, so every agreed eGFR also carries `low_confidence`."""
    if not PNG.exists():        # the lane's mutation kit copies this folder alone
        pytest.skip("the Labs test corpus is not next to this copy")
    for day, v in EGFR[:5]:
        manual(member, day, "eGFR", v, "mL/min/1.73m2", ">59")
    row = _photo_row("eGFR", "35", "mL/min/1.73m2", ">59", "L", "2026-10-10")
    harness.fake_ai.add_script(json.dumps([row]))
    harness.fake_ai.add_script(json.dumps([row]))
    up = data(member.upload("/api/labs/upload",
                            files=[("files", ("photo.png", PNG.read_bytes(), "image/png"))]))[0]
    assert _wait_job(member, up["job_id"])["status"] == "done"
    fact = labs_fact(member, up["report_id"])
    assert fact["needs_confirm"]
    assert sorted(fact["confirm_reasons"]) == ["low_confidence", "mapping_uncertain"]

    run = data(member.post("/api/insights/run", json={}))
    assert [(f["kind"], f["group"]) for f in run["flags"]] == [("range_persist", "egfr")]
    a = analyte(member, "egfr")
    assert (a["n"], a["to_check"], a["latest"]["value"]) == (6, 0, 35)


def test_a_row_labs_could_not_tell_the_test_of_stays_out_until_it_is_checked(harness, member):
    """A urine sodium of 40 read under a urine heading: Labs knows no urine
    sodium, files it with the blood sodium results, marks it Very low and
    holds it with the same two reasons as an eGFR. That doubt is about this
    one row, not about how every sodium is named: it is no result of this
    test until the person says so."""
    if not PNG.exists():        # the lane's mutation kit copies this folder alone
        pytest.skip("the Labs test corpus is not next to this copy")
    for day, v in (("2026-05-01", 139), ("2026-06-01", 140), ("2026-07-01", 138), ("2026-08-01", 141)):
        manual(member, day, "Sodium", v, "mmol/L", "135-145")
    row = {**_photo_row("Sodium", "40", "mmol/L", None, None, "2026-09-01"), "panel": "Urinalysis"}
    harness.fake_ai.add_script(json.dumps([row]))
    harness.fake_ai.add_script(json.dumps([row]))
    up = data(member.upload("/api/labs/upload",
                            files=[("files", ("photo.png", PNG.read_bytes(), "image/png"))]))[0]
    assert _wait_job(member, up["job_id"])["status"] == "done"
    fact = labs_fact(member, up["report_id"])
    assert (fact["group"], fact["flag"], fact["needs_confirm"]) == ("na", "LL", True)
    assert sorted(fact["confirm_reasons"]) == ["low_confidence", "mapping_uncertain"]

    run = data(member.post("/api/insights/run", json={}))
    assert run["flags"] == [], "no 'Sodium is much lower than your own history: 40'"
    a = analyte(member, "na")
    assert (a["n"], a["to_check"], a["latest"]["value"]) == (5, 1, 141)
    det = data(member.get("/api/insights/analytes/na"))
    assert [p["needs_confirm"] for p in det["points"]] == [False] * 4 + [True]
    _, prompt = explain_prompt(harness, member, "na")
    assert ": 40 mmol/L" not in prompt and "2026-09-01" not in prompt
    assert "1 more result is waiting to be checked in Labs and is left out" in prompt


# what Labs gives as the reason a value is "To check" -> does Insights count it,
# for a test Labs always holds for its name (LDL) and for any other (hemoglobin)
REASONS = [
    # the name of the test alone: its number and unit stand, when every result
    # of the test is held that way; on any other test it doubts this one row
    (["mapping_uncertain"], False, True, False),
    (["low_confidence", "mapping_uncertain"], False, True, False),
    (["unmapped_analyte"], False, True, True),
    (["unmapped_analyte", "low_confidence"], False, True, True),
    # a doubt about the number or its unit
    (["voter_disagreement"], False, False, False),
    (["voter_row_mismatch"], False, False, False),
    (["single_voter", "low_confidence"], False, False, False),
    (["ai_unavailable_single_voter", "single_voter"], False, False, False),
    (["single_voter", "model_only", "low_confidence", "mapping_uncertain"], False, False, False),
    (["unit_conflict"], False, False, False),
    (["unit_missing"], False, False, False),
    (["unit_incompatible"], False, False, False),
    (["unit_incompatible", "mapping_uncertain"], False, False, False),
    (["voter_disagreement", "low_confidence", "mapping_uncertain"], False, False, False),
    # a hard-to-read print: on its own, and beside a doubt about the name
    # when the number was written with a decimal comma (labs parse.py)
    (["low_confidence"], False, False, False),
    (["low_confidence", "mapping_uncertain"], True, False, False),
    # a reason Insights does not know, or none given: never waved through
    (["a_reason_added_later"], False, False, False),
    (["a_reason_added_later", "mapping_uncertain"], False, False, False),
    ([], False, False, False),
]


def test_only_a_doubt_about_the_value_itself_leaves_it_out(harness, member):
    hgb = seed_hgb(member, [("2026-09-01", 17.9)])[-1]
    ldl = [manual(member, day, "LDL Cholesterol", v, "mg/dL", "0-99") for day, v in LDL][-1]
    con, ukey, uid = _own(member)

    def last_of(group):
        return [f for f in engine.fetch_labs(con, ukey, uid) if f["group"] == group][-1]

    for reasons, comma, always_held, other in REASONS:
        hold(member, ldl, reasons, "171,0" if comma else "171")
        hold(member, hgb, reasons, "17,9" if comma else "17.9")
        assert (last_of("ldl")["value"], last_of("hgb")["value"]) == (171, 17.9)
        assert last_of("ldl")["needs_confirm"] is (not always_held), ("ldl", reasons, comma)
        assert last_of("hgb")["needs_confirm"] is (not other), ("hgb", reasons, comma)
    # and through the page: held for its name, an LDL is the latest value and is flagged
    hold(member, ldl, ["low_confidence", "mapping_uncertain"], "171")
    hold(member, hgb, ["voter_disagreement"], "17.9")
    run = data(member.post("/api/insights/run", json={}))
    assert [(f["kind"], f["group"]) for f in run["flags"]] == [("sigma", "ldl")]
    assert analyte(member, "ldl")["latest"]["value"] == 171
    a = analyte(member, "hgb")
    assert (a["to_check"], a["latest"]["value"]) == (1, 13.5)
    # held for the number too, it is not: its flag goes with it
    hold(member, ldl, ["voter_disagreement", "low_confidence", "mapping_uncertain"], "171")
    run = data(member.post("/api/insights/run", json={}))
    assert (run["new_flags"], run["resolved"]) == (0, 1)
    a = analyte(member, "ldl")
    assert (a["to_check"], a["latest"]["value"]) == (1, 98)


# ----------------------- BLOCKING 2: a result whose own range is in another unit
def seed_glucose_two_units(u):
    for day, v in (("2026-01-10", 95), ("2026-03-10", 101), ("2026-05-10", 99)):
        manual(u, day, "Glucose", v, "mg/dL", "70-125")
    return manual(u, "2026-07-10", "Glucose", 6.5, "mmol/L", "3.9-6.1", flag="H")


def test_a_result_whose_own_range_is_in_another_unit_is_not_put_inside_another_range(harness, member):
    rid = seed_glucose_two_units(member)
    assert labs_fact(member, rid)["flag"] == "H"
    g = group_of(member, "glucose")
    det = data(member.get(f"/api/insights/analytes/{g}"))
    last = det["points"][-1]
    assert round(last["value"], 1) == 117.1 and last["flag"] == "H"
    # 70 to 125 is not "the" range: no single range, and no band on the page
    assert det["stats"]["range"] is None and det["stats"]["ranges_differ"] is True
    assert analyte(member, g)["range"] is None
    # its own range is not shown beside the converted value, and it says why
    assert (last["range_low"], last["range_high"], last["range_other_unit"]) == (None, None, True)
    assert [p["range_other_unit"] for p in det["points"][:-1]] == [False] * 3

    _, prompt = explain_prompt(harness, member, g)
    lines = prompt.splitlines()
    assert lines[0] == ("Analyte: Glucose (4 results; the reference range differs between results, "
                        "so each result's own range is given).")
    assert "2026-01-10: 95 mg/dL (reference range 70–125 mg/dL)" in lines
    assert ("2026-07-10: about 117 mg/dL (written as 6.5 mmol/L, its own reference range is in "
            "another unit and is not given, marked High)") in lines


def test_a_converted_result_with_no_printed_range_is_not_said_to_have_one(harness, member):
    """6.9 mmol/L with no range printed: Labs marks it by its own table. It
    has no range of its own in another unit, and 70 to 99 is not its range."""
    manual(member, "2026-01-10", "Glucose", 5.4, "mmol/L")
    manual(member, "2026-02-10", "Glucose", 6.9, "mmol/L")
    manual(member, "2026-03-10", "Glucose", 131, "mg/dL", "70-99")
    g = group_of(member, "glucose")
    det = data(member.get(f"/api/insights/analytes/{g}"))
    assert det["stats"]["range"] is None and det["stats"]["ranges_differ"] is True
    assert [p["range_other_unit"] for p in det["points"]] == [False, False, False]
    _, prompt = explain_prompt(harness, member, g)
    lines = prompt.splitlines()
    assert "another unit and is not given" not in prompt
    assert "2026-02-10: about 124 mg/dL (written as 6.9 mmol/L, marked High)" in lines
    assert "2026-03-10: 131 mg/dL (reference range 70–99 mg/dL, marked High)" in lines


def test_results_all_written_in_another_unit_are_not_said_to_differ(harness, member):
    """One lab that reports in mmol/L: no range is shown here (each row says it
    is in another unit), no other result's range is beside them, so nothing
    differs and the prompt is as it was."""
    for day, v in (("2026-01-10", 5.4), ("2026-03-10", 5.6), ("2026-05-10", 5.5)):
        manual(member, day, "Glucose", v, "mmol/L", "3.9-6.1")
    g = group_of(member, "glucose")
    det = data(member.get(f"/api/insights/analytes/{g}"))
    assert det["stats"]["range"] is None and det["stats"]["ranges_differ"] is False
    assert [(p["range_low"], p["range_other_unit"]) for p in det["points"]] == [(None, True)] * 3
    _, prompt = explain_prompt(harness, member, g)
    lines = prompt.splitlines()
    assert lines[0] == "Analyte: Glucose (3 results)."
    assert "2026-01-10: about 97.3 mg/dL (written as 5.4 mmol/L)" in lines


# ------------- NON-BLOCKING: one result with a range and the rest without one
def test_the_range_of_one_result_is_not_given_as_the_range_of_the_others(harness, member):
    for day, v in (("2026-01-10", 1.2), ("2026-03-10", 1.25), ("2026-05-10", 1.2)):
        manual(member, day, "Creatinine", v, "mg/dL")
    manual(member, "2026-07-10", "Creatinine", 1.3, "mg/dL", "0.6-1.1")
    g = group_of(member, "creatinine")
    det = data(member.get(f"/api/insights/analytes/{g}"))
    assert [(p["range_low"], p["range_high"]) for p in det["points"]] == [(None, None)] * 3 + [(0.6, 1.1)]
    assert det["stats"]["range"] is None and det["stats"]["ranges_differ"] is True
    assert analyte(member, g)["range"] is None
    _, prompt = explain_prompt(harness, member, g)
    lines = prompt.splitlines()
    assert "reference range 0.6–1.1 mg/dL)." not in lines[0]
    assert "2026-01-10: 1.2 mg/dL" in lines
    assert "2026-07-10: 1.3 mg/dL (reference range 0.6–1.1 mg/dL, marked High)" in lines


def test_no_result_has_a_range_is_still_no_range_and_no_difference(harness, member):
    for day, v in (("2026-01-10", 1.2), ("2026-03-10", 1.25), ("2026-05-10", 1.2)):
        manual(member, day, "Creatinine", v, "mg/dL")
    g = group_of(member, "creatinine")
    st = data(member.get(f"/api/insights/analytes/{g}"))["stats"]
    assert st["range"] is None and st["ranges_differ"] is False
    _, prompt = explain_prompt(harness, member, g)
    assert prompt.splitlines()[0].endswith("(3 results).")


# ---------------- NON-BLOCKING: the notes list when Labs cannot be read
def test_the_notes_list_does_not_fail_when_labs_cannot_be_read(harness, member, monkeypatch):
    seed_hgb(member, [("2026-09-01", 17.9)])
    harness.fake_ai.add_script("Synthetic note.")
    note = data(member.post("/api/insights/explain", json={"group": "hgb"}))["explain"]

    def broken(*_a, **_k):
        raise RuntimeError("synthetic: a Labs row that cannot be read")

    monkeypatch.setattr(engine, "fetch_labs", broken)
    r = member.get("/api/insights/explains/hgb")
    assert r.status_code == 200, r.text
    # the notes are listed, not marked either way
    assert [(n["id"], n["stale"]) for n in r.json()["data"]["explains"]] == [(note["id"], False)]
