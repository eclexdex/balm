"""E41 fixes in Insights (bug hunt of 24 November 2026), through the real routes.

Every value here is synthetic. The AI is the harness fake model: the tests
read the prompt it was sent and what the page is given back.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pytest

from balm.core import audit as audit_mod
from balm.core import crypto as crypto_mod
from balm.core import db as db_mod
from balm.core import timeline as timeline_mod
from balm.core import web
from balm.lanes.insights import LANE, engine

PNG = Path(__file__).resolve().parents[1] / "labs" / "corpus" / "P-photo-cbc.png"


def data(r):
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]


def manual(u, day, name, value, unit, rng=None):
    row = {"name": name, "value": str(value), "unit": unit}
    if rng is not None:
        row["range"] = rng
    r = u.post("/api/labs/manual", json={"collected_at": day, "rows": [row]})
    assert r.status_code == 201, r.text
    return r.json()["data"]["report_id"]


def explain_prompt(harness, u, group):
    harness.fake_ai.add_script("Synthetic note.")
    out = data(u.post("/api/insights/explain", json={"group": group}))
    call = [c for c in harness.fake_ai.calls if c["purpose"] == "insights.explain"][-1]
    return out, call["messages"][0]["content"], call["messages"][-1]["content"]


class _Rc:
    """The little of a RequestContext the lane's export hook uses."""

    def __init__(self, member):
        self.user = type("U", (), {"id": member.user["id"]})()
        self.db = db_mod.get_db()
        self.ukey = crypto_mod.keyring.for_user(member.user["id"])


def _revoke(u, scope):
    r = u.put("/api/account/consents", json={"consents": {scope: False}})
    assert r.status_code == 200, r.text


def group_of(u, starts):
    ov = data(u.get("/api/insights/overview"))
    return next(a["group"] for a in ov["analytes"] if a["name"].lower().startswith(starts))


HGB_STABLE = [("2026-05-01", 13.5), ("2026-06-01", 13.6), ("2026-07-01", 13.4), ("2026-08-01", 13.5)]


def seed_hgb(u, extra=()):
    ids = [manual(u, day, "Hemoglobin", v, "g/dL", "13.0-17.0") for day, v in HGB_STABLE]
    return ids + [manual(u, day, "Hemoglobin", v, "g/dL", "13.0-17.0") for day, v in extra]


# ---------------------------------------------------- 1. insights-merged-range
def seed_two_labs_a1c(u):
    """Battery case IN4: lab B prints 4.0-6.0, lab A prints 4.0-5.6 and marks
    5.8 and 5.9 High."""
    for day, v, rng in (("2026-02-01", 5.5, "4.0-6.0"), ("2026-04-01", 5.6, "4.0-6.0"),
                        ("2026-06-01", 5.8, "4.0-5.6"), ("2026-08-01", 5.9, "4.0-5.6")):
        manual(u, day, "Hemoglobin A1c", v, "%", rng)


def test_two_labs_two_ranges_no_merged_range_and_each_result_keeps_its_own(harness, member):
    seed_two_labs_a1c(member)
    g = group_of(member, "hemoglobin a1c")
    det = data(member.get(f"/api/insights/analytes/{g}"))
    assert [p["flag"] for p in det["points"]] == [None, None, "H", "H"]
    # no "Reference range (from the lab)" that no lab printed
    assert det["stats"]["range"] is None
    assert det["stats"]["ranges_differ"] is True
    ov = data(member.get("/api/insights/overview"))
    assert next(a for a in ov["analytes"] if a["group"] == g)["range"] is None

    _, system, prompt = explain_prompt(harness, member, g)
    assert "4.0–6.0" not in prompt and "4–6 %;" not in prompt
    lines = prompt.splitlines()
    assert "the reference range differs between results" in lines[0]
    assert "2026-02-01: 5.5 % (reference range 4–6 %)" in lines
    assert "2026-06-01: 5.8 % (reference range 4–5.6 %, marked High)" in lines
    assert "2026-08-01: 5.9 % (reference range 4–5.6 %, marked High)" in lines
    # the model is told what a mark means and to compare with each result's own range
    assert "marked" in system and "its own reference range" in system


def test_one_lab_one_range_is_still_given_once_with_each_mark(harness, member):
    seed_hgb(member, [("2026-09-01", 17.9)])
    det = data(member.get("/api/insights/analytes/hgb"))
    assert det["stats"]["range"] == [13.0, 17.0] and det["stats"]["ranges_differ"] is False
    _, _, prompt = explain_prompt(harness, member, "hgb")
    lines = prompt.splitlines()
    assert lines[0] == "Analyte: Hemoglobin (5 results; reference range 13–17 g/dL)."
    assert "2026-05-01: 13.5 g/dL" in lines
    assert "2026-09-01: 17.9 g/dL (marked High)" in lines


# ------------------------------------- 2. insights-unchecked-values-as-fact
def _wait_job(u, job_id, timeout_s=15.0):
    end = time.time() + timeout_s
    last = None
    while time.time() < end:
        last = data(u.get(f"/api/labs/jobs/{job_id}"))
        if last["status"] in ("done", "failed"):
            return last
        time.sleep(0.05)
    return last


def _photo_row(value):
    return {"name": "Hemoglobin", "value": value, "unit": "g/dL", "reference_range": "13.0-17.0",
            "flag": None, "panel": None, "collected": "2026-09-01", "note": None}


def test_a_value_labs_holds_to_check_raises_no_flag_and_never_reaches_the_ai(harness, member):
    if not PNG.exists():        # the lane's mutation kit copies this folder alone
        pytest.skip("the Labs test corpus is not next to this copy")
    seed_hgb(member)
    # a photographed report whose two reads disagree (7.9 and 17.9): Labs keeps 7.9 "To check"
    harness.fake_ai.add_script(json.dumps([_photo_row("7.9")]))
    harness.fake_ai.add_script(json.dumps([_photo_row("17.9")]))
    up = data(member.upload("/api/labs/upload",
                            files=[("files", ("photo.png", PNG.read_bytes(), "image/png"))]))[0]
    assert _wait_job(member, up["job_id"])["status"] == "done"
    fact = data(member.get(f"/api/labs/reports/{up['report_id']}"))["facts"][0]
    assert fact["value_raw"] == "7.9" and fact["needs_confirm"]

    run = data(member.post("/api/insights/run", json={}))
    assert run["flags"] == [], "no flag is raised from a value nobody has checked"
    det = data(member.get("/api/insights/analytes/hgb"))
    last = det["points"][-1]
    assert (last["value"], last["needs_confirm"], last["unit"]) == (7.9, True, "g/dL")
    assert [p["needs_confirm"] for p in det["points"][:-1]] == [False] * 4
    st = det["stats"]
    assert st["to_check"] == 1 and st["latest"]["value"] == 13.5 and st["z"] is not None
    assert abs(st["z"]) < 2

    out, _, prompt = explain_prompt(harness, member, "hgb")
    assert "7.9" not in prompt and "2026-09-01" not in prompt
    assert "1 more result is waiting to be checked in Labs and is left out" in prompt
    assert prompt.splitlines()[0].startswith("Analyte: Hemoglobin (4 results;")
    assert out["explain"]["n_points"] == 4

    # once the person confirms it in Labs it counts like any other result
    r = member.post(f"/api/labs/facts/{fact['fact_id']}/confirm", json={"action": "confirm"})
    assert r.status_code == 200, r.text
    assert data(member.get("/api/insights/overview"))["stale"] is True
    run = data(member.post("/api/insights/run", json={}))
    assert [f["kind"] for f in run["flags"]] == ["sigma"]


def test_a_value_in_a_unit_labs_could_not_convert_does_not_join_the_trend(harness, member):
    """The known unit mix: hemoglobin typed in mg/dL among g/dL results."""
    seed_hgb(member)
    manual(member, "2026-09-01", "Hemoglobin", 8.4, "mg/dL", "13.0-17.0")
    run = data(member.post("/api/insights/run", json={}))
    assert run["flags"] == [], "no 'Hemoglobin 8.4 mg/dL against a usual 13.5'"
    det = data(member.get("/api/insights/analytes/hgb"))
    assert det["unit"] == "g/dL", "the trend keeps the unit of its checked results"
    last = det["points"][-1]
    assert (last["value"], last["unit"], last["needs_confirm"]) == (8.4, "mg/dL", True)
    _, _, prompt = explain_prompt(harness, member, "hgb")
    assert "8.4" not in prompt and "mg/dL" not in prompt


def test_an_analyte_with_fewer_than_two_checked_results_is_not_explained(harness, member):
    manual(member, "2026-05-01", "Hemoglobin", 13.5, "g/dL", "13.0-17.0")
    manual(member, "2026-09-01", "Hemoglobin", 8.4, "mg/dL", "13.0-17.0")   # to check
    r = member.post("/api/insights/explain", json={"group": "hgb"})
    assert r.status_code == 400
    assert not [c for c in harness.fake_ai.calls if c["purpose"] == "insights.explain"]


def test_the_input_hash_of_a_record_with_nothing_to_check_is_unchanged(harness, member):
    """A run made before this fix is not shown as out of date for nothing."""
    seed_hgb(member, [("2026-09-01", 17.9)])
    rc = _Rc(member)
    sources, _ = engine.fetch_sources(rc.db, rc.ukey, rc.user.id)
    assert all(f["needs_confirm"] is False for f in sources["labs"])
    def num(v):
        return engine._num(v) if v is not None else None

    # the formula as it was before E41
    old = json.dumps({"labs": sorted(
        (f["group"], f["collected"], num(f["value"]), f["unit"],
         num(f["range_low"]), num(f["range_high"])) for f in sources["labs"]),
        "meds": [], "problems": []}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    assert engine.input_hash(sources) == hashlib.sha256(old.encode()).hexdigest()


# ------------------------------------- 3. insights-ai-notes-outlive-their-data
def _note(harness, u, text="Synthetic note: your hemoglobin rose sharply to 17.9 g/dL in September."):
    harness.fake_ai.add_script(text)
    return data(u.post("/api/insights/explain", json={"group": "hgb"}))["explain"]


def test_a_note_about_a_corrected_value_is_marked_out_of_date(harness, member):
    reports = seed_hgb(member, [("2026-09-01", 17.9)])
    note = _note(harness, member)
    notes = data(member.get("/api/insights/explains/hgb"))["explains"]
    assert [(n["id"], n["stale"]) for n in notes] == [(note["id"], False)]
    fact = data(member.get(f"/api/labs/reports/{reports[-1]}"))["facts"][0]
    r = member.post(f"/api/labs/facts/{fact['fact_id']}/confirm",
                    json={"action": "correct", "value": "13.9"})
    assert r.status_code == 200, r.text
    notes = data(member.get("/api/insights/explains/hgb"))["explains"]
    assert [(n["id"], n["stale"]) for n in notes] == [(note["id"], True)]
    # the account export says so too
    files = LANE.export(_Rc(member))
    exported = json.loads(files["explains.json"])
    assert [(e["id"], e["stale"]) for e in exported] == [(note["id"], True)]


def test_a_note_about_a_deleted_report_is_marked_and_the_person_can_delete_it(harness, member, other):
    reports = seed_hgb(member, [("2026-09-01", 17.9)])
    note = _note(harness, member)
    keep = _note(harness, member, "Synthetic second note.")
    seed_hgb(other, [("2026-09-01", 17.9)])
    theirs = _note(harness, other)
    assert member.delete(f"/api/labs/reports/{reports[-1]}").status_code == 200
    notes = data(member.get("/api/insights/explains/hgb"))["explains"]
    assert {n["id"]: n["stale"] for n in notes} == {note["id"]: True, keep["id"]: True}

    def entries(uid):
        return sorted(e["ref_id"] for e in timeline_mod.list(uid, cards=["insights"])
                      if e["ref_type"] == "insights_explain")

    assert entries(member.user["id"]) == sorted([note["id"], keep["id"]])
    # another member's note is a 404, never a 403, and is left alone
    assert member.delete(f"/api/insights/explain/{theirs['id']}").status_code == 404
    assert member.delete("/api/insights/explain/nope").status_code == 404
    # deleting one's own data needs no consent
    for scope in ("store", "ai_processing"):
        _revoke(member, scope)
    r = member.delete(f"/api/insights/explain/{note['id']}")
    assert r.status_code == 200, r.text
    assert r.json()["data"]["deleted"] == note["id"]
    assert [n["id"] for n in data(member.get("/api/insights/explains/hgb"))["explains"]] == [keep["id"]]
    assert entries(member.user["id"]) == [keep["id"]], "its Timeline entry goes with it"
    assert entries(other.user["id"]) == [theirs["id"]]
    assert member.delete(f"/api/insights/explain/{note['id']}").status_code == 404
    rows = [r for r in audit_mod.for_subject(member.user["id"], limit=50)
            if r["action"] == "insights.explain_delete"]
    assert len(rows) == 1 and rows[0]["target_id"] == note["id"]


# ------------------------------------------------- 6. insights-timeline-utc-day
def test_run_and_note_entries_are_on_the_persons_own_day(harness):
    """One of these two zones is always on another calendar day than UTC."""
    for zone in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):
        u = harness.login("member")
        seed_hgb(u, [("2026-09-01", 17.9)])
        before = web.local_today(zone)
        run = data(u.post("/api/insights/run", json={}, headers={"X-BALM-TZ": zone}))
        assert run["new_flags"] == 1
        harness.fake_ai.add_script("Synthetic note.")
        data(u.post("/api/insights/explain", json={"group": "hgb"}, headers={"X-BALM-TZ": zone}))
        after = web.local_today(zone)
        days = {e["kind"]: e["occurred_at"] for e in timeline_mod.list(u.user["id"], cards=["insights"])}
        assert set(days) == {"analysis", "ai_note"}
        assert days["analysis"] in (before, after), (zone, days)
        assert days["ai_note"] in (before, after), (zone, days)


# ------------------------------------- 7. unrounded-converted-values-in-prompts
def test_a_converted_value_reaches_the_ai_rounded_and_as_it_was_written(harness, member):
    manual(member, "2026-01-10", "Glucose", 5.4, "mmol/L")
    manual(member, "2026-02-10", "Glucose", 6.9, "mmol/L")
    manual(member, "2026-03-10", "Glucose", 131, "mg/dL", "70-99")
    g = group_of(member, "glucose")
    _, _, prompt = explain_prompt(harness, member, g)
    assert "97.2864" not in prompt and "124.31" not in prompt
    lines = prompt.splitlines()
    assert "2026-01-10: about 97.3 mg/dL (written as 5.4 mmol/L)" in lines
    assert "2026-02-10: about 124 mg/dL (written as 6.9 mmol/L, marked High)" in lines
    # second review: 70 to 99 is this result's range alone (the other two have none
    # here), so it is on its line, not in the first line as the range of all three
    assert "2026-03-10: 131 mg/dL (reference range 70–99 mg/dL, marked High)" in lines
    assert "reference range 70–99" not in lines[0]


def test_a_value_below_what_the_test_reads_keeps_its_sign(harness, member):
    for day, v in (("2026-01-15", "<0.1"), ("2026-04-15", "0.2"), ("2026-07-15", "0.4")):
        manual(member, day, "PSA", v, "ng/mL", "0-4")
    _, _, prompt = explain_prompt(harness, member, "psa")
    lines = prompt.splitlines()
    assert "2026-01-15: <0.1 ng/mL" in lines
    assert "2026-04-15: 0.2 ng/mL" in lines
