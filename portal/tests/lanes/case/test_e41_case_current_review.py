"""ERRATA E41, group case-current, after the review of the branch: the doctor
sheet at its line cap, a medicine that was restarted, a halted case that is
deleted, a question chosen in an earlier wording. Synthetic data only: every
name, value and date below is invented.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from balm.core import consent as consent_mod
from balm.core import timeline as tl
from balm.lanes import load_lanes
from balm.lanes.case import sheet as sheet_mod
from balm.testing import make_harness

import case_worlds as W

STAMP = "2026-09-25T10:00:00+00:00"
CAP = sheet_mod.LINES_MAX
UA = ["Color", "Clarity", "Glucose", "Bilirubin", "Ketones", "Blood", "Protein", "Nitrite",
      "Leukocyte esterase", "Urobilinogen", "Bacteria", "Mucus", "Casts"]


@pytest.fixture()
def full():
    h = make_harness(lanes=load_lanes())
    yield h
    h.close()


@pytest.fixture()
def member(full):
    return full.login("member", email="member1@synthetic.test")


def d(r, status=200):
    assert r.status_code == status, (r.status_code, r.text[:600])
    return r.json()["data"]


def day_of(i: int) -> str:
    """A day of its own for report number `i`, in order."""
    return f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}"


def urinalysis(i: int) -> dict:
    rid = f"u{i:03d}"
    return W.lab(rid, day_of(i), label=f"Synthetic urinalysis {i + 1}", facts=[
        W.fact(f"{rid}-f{j}", name, "Negative", unit="", rng="Negative", flag="", compared="not_number")
        for j, name in enumerate(UA)])


def unranged(i: int, n: int = 12) -> dict:
    """A report of `n` numbers with no range: each is listed, none can be folded."""
    rid = f"p{i:03d}"
    return W.lab(rid, day_of(i), label=f"Synthetic panel {i + 1}", facts=[
        W.fact(f"{rid}-f{j}", f"Synthetic test {j + 1}", str(10 + j), rng="", flag="", compared="no_range")
        for j in range(n)])


def flagged(i: int, n: int = 1) -> dict:
    rid = f"h{i:03d}"
    return W.lab(rid, day_of(i), label=f"Synthetic chemistry {i + 1}", facts=[
        W.fact(f"{rid}-f{j}", f"Synthetic marker {j + 1}", str(200 + j), flag="H") for j in range(n)])


def build(recs, *, runs=(), notes=(), meds=(), questions=("Is it rising?",), previous=None) -> dict:
    return sheet_mod.assemble(W.CASE, W.steps(), W.links_for(recs, runs), list(notes), list(questions), [],
                              state=W.state(), world=W.world(recs, runs=runs, meds=meds), generated_at=STAMP,
                              previous=previous)


def texts(model: dict, section: str) -> list[str]:
    return [l["text"] for l in model["lines"] if l["section"] == section]


def printed(model: dict) -> str:
    return sheet_mod.render_text(model, version=1).decode()


# ------------------------------------------------ word results that repeat their range
def test_word_results_that_only_repeat_their_printed_range_are_one_line_per_report():
    rec = urinalysis(0)
    out = texts(build([rec]), "results")
    assert len(out) == 1, out
    assert out[0].startswith("13 results of Synthetic urinalysis 1 (January 1, 2026) read the same as the "
                             "usual result printed beside them and were not compared with a range: "
                             "Color Negative; Clarity Negative; ")
    assert "; and 1 more. See the report in Labs." in out[0]
    assert "is marked outside" not in out[0] and "in range" not in out[0]
    # one such value alone keeps the line it had
    one = W.lab(facts=[W.fact("f1", "Protein", "Negative", unit="", rng="Negative", flag="", compared="not_number")])
    assert texts(build([one]), "results") == ["Protein Negative (not compared with a range; usual range Negative)."]
    # a word that is NOT its printed range, and one that is not checked yet, keep a line of their own
    mixed = W.lab(facts=[
        W.fact("f1", "Nitrite", "Positive", unit="", rng="Negative", flag="", compared="not_number"),
        W.fact("f2", "Blood", "Negative", unit="", rng="Negative", flag="", compared="not_number", needs_confirm=True),
        W.fact("f3", "Protein", "negative", unit="", rng="Negative", flag="", compared="not_number"),
        W.fact("f4", "Ketones", "Negative", unit="", rng="Negative.", flag="", compared="not_number")])
    assert texts(build([mixed]), "results") == [
        "Blood Negative (not compared with a range; usual range Negative).",
        "Nitrite Positive (not compared with a range; usual range Negative).",
        "2 results of Metabolic Panel (September 8, 2026) read the same as the usual result printed beside "
        "them and were not compared with a range: Protein negative; Ketones Negative."]


def test_a_flagged_value_of_a_late_report_is_on_a_sheet_of_many_word_results():
    """The reviewer's case: 17 urinalysis reports of 13 word results, then one
    report with a potassium marked very high."""
    recs = [urinalysis(i) for i in range(17)]
    recs.append(W.lab("rlast", "2026-09-20", label="Synthetic chemistry", facts=[
        W.fact("rlast-k", "Potassium", "6.8", unit="mmol/L", rng="3.5-5.1", flag="HH")]))
    model = build(recs)
    results = texts(model, "results")
    assert results[0] == "Potassium 6.8 mmol/L (very high; usual range 3.5-5.1)."      # marked values come first
    assert len(results) == 18 and len(model["lines"]) < 60
    assert "Potassium 6.8" in printed(model)
    assert not model["section_notes"].get("results")


# ------------------------------------------------ at the cap
def test_at_the_cap_only_unmarked_record_lines_are_left_out_and_the_sheet_says_so():
    recs = [unranged(i) for i in range(25)]                         # 300 values with no range
    recs.append(W.lab("rlast", "2026-09-20", label="Synthetic chemistry", facts=[
        W.fact("k1", "Potassium", "6.8", unit="mmol/L", rng="3.5-5.1", flag="HH"),
        W.fact("k2", "Sodium", "140", unit="mmol/L", rng="135-145", flag="", needs_confirm=True),
        W.fact("k3", "Chloride", "101", unit="mmol/L", rng="98-107", flag="", confirm_status="corrected")]))
    run = W.run(records=[r["ref"] for r in recs])
    notes = [{"id": f"n{k}", "body": f"Synthetic note {k} for the doctor.", "on_sheet": True,
              "created": "2026-09-18T10:00:00+00:00"} for k in range(3)]
    meds = [{"id": f"m{k}", "name": f"Synthalol {k}", "dose": "25 mg", "route": "", "schedule": "",
             "start_day": "2026-01-05"} for k in range(2)]
    model = build(recs, runs=[run], notes=notes, meds=meds)
    # 2 question + 26 records + 2 medicines + 303 results + 2 review + 1 missing (the value to
    # check) + 3 notes = 339: 99 too many
    assert len(model["lines"]) == CAP
    results = texts(model, "results")
    assert results[:3] == ["Potassium 6.8 mmol/L (very high; usual range 3.5-5.1).",
                           "Sodium 140 mmol/L (usual range 135-145).",
                           "Chloride 101 mmol/L (usual range 98-107)."]
    assert len(texts(model, "review")) == 2 and len(texts(model, "own")) == 3
    assert len(texts(model, "medicines")) == 2 and len(texts(model, "happened")) == 26
    assert texts(model, "missing") == ["1 lab value in Synthetic chemistry (September 20, 2026) is not "
                                       "checked by you yet."]
    assert len(results) == 303 - 99
    note = model["section_notes"]["results"]
    assert note == ("99 lines about results that are not marked were left out to keep this sheet to 240 lines, "
                    "the oldest first. None of them is marked outside its range, waits for your check or "
                    "was corrected by you. Labs holds every value.")
    assert "happened" not in model["section_notes"]
    # the oldest go first: 8 whole reports and 3 values of the ninth
    kept = [l["date"] for l in model["lines"] if l["section"] == "results" and "no range" in l["text"]]
    assert min(kept) == day_of(8) and kept.count(day_of(8)) == 9 and kept.count(day_of(24)) == 12
    text = printed(model)
    assert note in text and "Potassium 6.8" in text and "Synthetic note 0" in text
    assert "The glucose value rose between the two results." in text
    assert model["counts"]["lines"] == CAP


def test_the_cap_is_exact():
    exact = [unranged(i, 1) for i in range(119)]                    # 2 + 119 + 119 = 240
    model = build(exact)
    assert len(model["lines"]) == CAP and not model["section_notes"].get("results")
    one_more = exact[:-1] + [unranged(118, 2)]                      # 241
    model = build(one_more)
    assert len(model["lines"]) == CAP
    assert model["section_notes"]["results"].startswith(
        "1 line about results that are not marked was left out to keep this sheet to 240 lines")
    assert [l for l in model["lines"] if l["section"] == "results" and l["date"] == day_of(0)] == []
    assert len([l for l in model["lines"] if l["section"] == "results" and l["date"] == day_of(118)]) == 2


def test_marked_values_are_never_left_out_and_the_oldest_records_go_before_them():
    recs = [flagged(i) for i in range(130)]                         # 2 + 130 + 130 = 262
    model = build(recs)
    assert len(model["lines"]) == CAP
    assert len(texts(model, "results")) == 130
    happened = [l for l in model["lines"] if l["section"] == "happened"]
    assert len(happened) == 108 and happened[0]["date"] == day_of(22)
    assert model["section_notes"]["happened"] == (
        "22 lines about the oldest records were left out to keep this sheet to 240 lines. "
        "The case in BALM lists every record.")
    assert model["section_notes"]["happened"] in printed(model)
    # more marked values than the cap holds: every one is on the sheet, which is then longer
    many = [flagged(i, 12) for i in range(25)]                      # 300 marked values
    model = build(many)
    assert len(texts(model, "results")) == 300 and len(model["lines"]) == 302
    assert texts(model, "happened") == [] and model["section_notes"]["happened"].startswith("25 lines about")


def test_words_of_the_person_are_never_left_out():
    """A visit the person wrote up and a line they rewrote stay; record lines go."""
    visits = [W.visit(f"v{i:03d}", day_of(i)) for i in range(20)]
    recs = visits + [unranged(20 + i) for i in range(20)]           # 2 + 40 + 240 = 282
    first = build(recs)
    assert len(first["lines"]) == CAP and len([t for t in texts(first, "happened") if t.startswith("Visit")]) == 20
    oldest = next(l for l in first["lines"] if l["section"] == "results" and l["date"] == day_of(24))
    sheet_mod.edit_line(first, oldest["id"], "Synthetic rewrite of this line by the person.")
    more = recs + [unranged(40 + i) for i in range(4)]              # 48 more values: day 24 would go
    second = build(more, previous=first)
    assert len(second["lines"]) == CAP
    assert "Synthetic rewrite of this line by the person." in texts(second, "results")
    assert [l["date"] for l in second["lines"] if l["section"] == "results" and l["date"] == day_of(24)] \
        == [day_of(24)]


# ------------------------------------------------ a medicine restarted after a stop
def test_the_sheet_says_when_a_restarted_medicine_was_taken_earlier():
    meds = [{"id": "m1", "name": "Synthalol", "dose": "25 mg", "route": "", "schedule": "",
             "start_day": "2026-12-03", "earlier": [{"start_day": "2021-06-11", "end_day": "2026-08-24"}]},
            {"id": "m2", "name": "Synthamine", "dose": "", "route": "", "schedule": "", "start_day": "2026-01-05"}]
    model = build([W.lab()], meds=meds)
    assert texts(model, "medicines") == [
        "Synthalol: 25 mg (since December 3, 2026; taken earlier June 11, 2021 to August 24, 2026).",
        "Synthamine (since January 5, 2026)."]
    twice = [dict(meds[0], earlier=[{"start_day": "2019-01-02", "end_day": "2019-03-04"},
                                    {"start_day": "2021-06-11", "end_day": "2026-08-24"}])]
    assert texts(build([W.lab()], meds=twice), "medicines") == [
        "Synthalol: 25 mg (since December 3, 2026; taken earlier January 2, 2019 to March 4, 2019 and "
        "June 11, 2021 to August 24, 2026)."]


def test_through_the_cards_the_sheet_line_of_a_restarted_medicine_names_the_earlier_period(full, member):
    from datetime import date, timedelta

    from balm.lanes.case import runtime

    def rel(n):
        return (date.today() + timedelta(days=n)).isoformat()

    med = d(member.post("/api/meds/meds", json={"name": "Synthalol", "dose": "25 mg", "start_day": rel(-2000)}))["med"]
    url = f"/api/meds/meds/{med['id']}"
    assert member._c.patch(url, json={"active": False, "end_day": rel(-100)}, headers=member._headers()).status_code == 200
    back = d(member._c.patch(url, json={"active": True}, headers=member._headers()))["med"]
    cid = d(member.post("/api/case/cases", json={"title": "Synthetic tiredness question"}))["case"]["id"]
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic question?"]}))["sheet"]
    (line,) = [l["text"] for l in sheet["payload"]["lines"] if l["section"] == "medicines"]
    assert line == (f"Synthalol: 25 mg (since {runtime.plain_day(back['start_day'])}; taken earlier "
                    f"{runtime.plain_day(rel(-2000))} to {runtime.plain_day(rel(-100))}).")


# ------------------------------------------------ deleting a halted case needs no consent
def test_a_halted_case_is_deleted_with_no_consent(full, member):
    uid = member.user["id"]
    cid = d(member.post("/api/case/cases", json={"title": "Synthetic private question"}))["case"]["id"]
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic?"]}))["sheet"]
    d(member.post(f"/api/case/cases/{cid}/status", json={"status": "halted", "reason": "Synthetic pause"}))
    consent_mod.set_consent(uid, "store", False, actor_id=uid)
    assert member.post(f"/api/case/cases/{cid}/status", json={"status": "active"}).status_code == 409   # no way back
    assert d(member.delete(f"/api/case/cases/{cid}")) == {"deleted": cid, "sheets": 1}
    assert member.get(f"/api/case/cases/{cid}").status_code == 404
    assert member.get(f"/api/case/sheets/{sheet['id']}").status_code == 404
    assert [e for e in tl.list(uid, cards=["case"], limit=-1) if e["ref_id"] in (cid, sheet["id"])] == []


def test_a_halted_case_still_refuses_every_other_change(full, member):
    cid = d(member.post("/api/case/cases", json={"title": "Synthetic private question"}))["case"]["id"]
    draft = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic?"]}))["sheet"]
    d(member.post(f"/api/case/cases/{cid}/status", json={"status": "halted", "reason": "Synthetic"}))
    assert member.delete(f"/api/case/sheets/{draft['id']}").status_code == 409
    assert member.post(f"/api/case/cases/{cid}/notes", json={"body": "Synthetic"}).status_code == 409
    other = full.login("member")
    assert other.delete(f"/api/case/cases/{cid}").status_code == 404
    d(member.delete(f"/api/case/cases/{cid}"))


# ------------------------------------------------ a question chosen in the old wording
OLD = "Should issue I9 be looked at again?"


def test_a_question_chosen_in_either_wording_keeps_its_origin_and_is_not_suggested_again():
    recs = [W.lab()]
    new = "Should an issue be looked at again?"
    run = W.run(records=[r["ref"] for r in recs], questions=(new, "Should the test be repeated?"))
    run["questions_stored"] = [OLD, "Should the test be repeated?"]
    for chosen in (OLD, new):
        model = build(recs, runs=[run], questions=(chosen, "Is it rising?"))
        assert model["question_origins"] == ["ai", "you"], chosen
        assert [s["text"] for s in model["suggested_questions"]] == ["Should the test be repeated?"], chosen
        assert f"{chosen}  [suggested by the AI review; you chose to ask it]" in printed(model)
    # a world from before the stored wording was carried reads as it did
    del run["questions_stored"]
    model = build(recs, runs=[run], questions=(new,))
    assert model["question_origins"] == ["ai"] and len(model["suggested_questions"]) == 1


def test_through_the_cards_a_question_chosen_before_the_rewording_stays_the_reviews(full, member):
    from balm.lanes.swarm.engine import sheet as swarm_sheet
    from balm.lanes.swarm.engine import store as swarm

    table = json.loads((Path(__file__).resolve().parents[1] / "swarm" / "fixtures" / "plain_words_cases.json")
                       .read_text(encoding="utf-8"))
    uid = member.user["id"]
    run = copy.deepcopy(table["run"])
    run["synthesis"]["questions"] = [OLD]
    rid = swarm.new_run(uid, question=run["question"], records=run["records"], job_id=None)
    swarm.update_payload(uid, rid, {k: v for k, v in run.items() if k not in (
        "id", "status", "error", "job_id", "created", "updated", "released_at", "n_records", "n_claims", "n_dropped")})
    swarm.set_status(uid, rid, "held")
    swarm.set_status(uid, rid, "released", released=True)
    said = swarm_sheet.plain(OLD, swarm.get(uid, rid))
    assert said != OLD and "I9" not in said
    cid = d(member.post("/api/case/cases", json={"title": "Synthetic iron question"}))["case"]["id"]
    d(member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": rid}))
    # nothing chosen yet: the question is offered in the Swarm card's own words
    offered = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic question?"]}))["sheet"]
    assert [s["text"] for s in offered["payload"]["suggested_questions"]] == [said]
    # chosen before the rewording, so stored in the old wording
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": [OLD]}))["sheet"]
    assert sheet["payload"]["question_origins"] == ["ai"]
    assert sheet["payload"]["suggested_questions"] == []
    assert f"{OLD}  [suggested by the AI review; you chose to ask it]" in \
        member.get(f"/api/case/sheets/{sheet['id']}/print").text
