"""ERRATA E41, group case-current: the case card and its doctor sheet after the
bug hunt of 24 November. Synthetic data only: every name, value and date
below is invented; the one model call (the wording pass) is scripted.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from balm.core import crypto
from balm.core import db as db_mod
from balm.lanes import load_lanes
from balm.lanes.case import engine
from balm.lanes.case import sheet as sheet_mod
from balm.testing import make_harness

import case_worlds as W

STAMP = "2026-09-25T10:00:00+00:00"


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


def patch(ac, path, body):
    return ac._c.patch(path, json=body, headers=ac._headers())


def day(n: int) -> str:
    """A day relative to today (never a fixed date)."""
    return (date.today() + timedelta(days=n)).isoformat()


def rc_for(ac):
    uid = ac.user["id"]
    return SimpleNamespace(user=SimpleNamespace(id=uid), db=db_mod.get_db(), ukey=crypto.keyring.for_user(uid))


def lines_of(sheet: dict, section: str) -> list[str]:
    return [l["text"] for l in sheet["payload"]["lines"] if l["section"] == section and not l.get("removed")]


def new_case(ac, title="Synthetic tiredness question") -> str:
    return d(ac.post("/api/case/cases", json={"title": title}))["case"]["id"]


# ------------------------------------------------ values never compared with a range
def test_values_labs_compared_with_no_range_are_listed_saying_so(full, member):
    rep = d(member.post("/api/labs/manual", json={
        "collected_at": "2026-11-02", "panel": "Synthetic blood count",
        "rows": [{"name": "Hemoglobin", "value": "7.5", "unit": "g/dL"},
                 {"name": "Creatinine", "value": "3.2", "unit": "mg/dL"}]}), 201)["report_id"]
    compared = {f["name_raw"]: f["compared"] for f in d(member.get(f"/api/labs/reports/{rep}"))["facts"]}
    assert set(compared.values()) <= {"no_range", "no_unit", "other_unit"}
    cid = new_case(member)
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{rep}"]}))
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic question?"]}))["sheet"]
    results = lines_of(sheet, "results")
    assert sorted(results) == ["Creatinine 3.2 mg/dL (no range to compare it with).",
                               "Hemoglobin 7.5 g/dL (no range to compare it with)."], results
    printed = member.get(f"/api/case/sheets/{sheet['id']}/print").text
    assert "Hemoglobin 7.5 g/dL" in printed and "Creatinine 3.2 mg/dL" in printed


def test_the_sheet_says_nothing_is_outside_only_of_values_that_were_compared():
    def results(facts):
        rec = W.lab(facts=facts)
        m = sheet_mod.assemble(W.CASE, W.steps(), W.links_for([rec]), [], [], [], state=W.state(),
                               world=W.world([rec]), generated_at=STAMP)
        return [l["text"] for l in m["lines"] if l["section"] == "results"]

    calm = [W.fact("f1", flag=""), W.fact("f2", "Sodium", "140", flag="")]
    assert results(calm) == ["No result in Metabolic Panel (September 8, 2026) is marked outside its range."]
    mixed = [W.fact("f1", flag=""), W.fact("f2", "Ferritin", "9", unit="ng/mL", rng="", flag="", compared="no_range")]
    assert results(mixed) == ["Ferritin 9 ng/mL (no range to compare it with).",
                              "No other result in Metabolic Panel (September 8, 2026) is marked outside its range."]
    words = [W.fact("f1", "Protein", "Negative", unit="", rng="Negative", flag="", compared="not_number")]
    assert results(words) == ["Protein Negative (not compared with a range; usual range Negative)."]
    flagged = [W.fact("f1"), W.fact("f2", "Ferritin", "9", unit="ng/mL", rng="", flag="", compared="no_unit")]
    assert results(flagged) == ["Glucose 112 mg/dL (high; usual range 70-99).",
                                "Ferritin 9 ng/mL (no unit, so not compared with a range)."]
    many = [W.fact(f"f{i}", f"Test {i}", str(i), rng="", flag="", compared="no_range") for i in range(14)]
    out = results(many)
    assert len(out) == 13 and out[-1] == ("2 more results of Metabolic Panel (September 8, 2026) were not "
                                          "compared with a range; see the report in Labs.")


def test_each_value_of_a_cumulative_report_is_dated_by_its_own_draw():
    rec = W.lab(day="2025-04-12", facts=[W.fact("f1", "Potassium", "4.1", collected="2025-04-12"),
                                         W.fact("f2", "Potassium", "4.2", collected="2025-10-01")])
    m = sheet_mod.assemble(W.CASE, W.steps(), W.links_for([rec]), [], [], [], state=W.state(),
                           world=W.world([rec]), generated_at=STAMP)
    assert [(l["date"], l["text"][:13]) for l in m["lines"] if l["section"] == "results"] == [
        ("2025-04-12", "Potassium 4.1"), ("2025-10-01", "Potassium 4.2")]


def test_a_sheet_built_before_the_new_fields_is_stale_only_where_its_words_would_change():
    calm = W.lab(facts=[W.fact("f1", flag=""), W.fact("f2", "Sodium", "140", flag="")])
    before = {**calm, "facts": [{k: v for k, v in f.items() if k not in ("compared", "collected")}
                                for f in calm["facts"]]}
    then = sheet_mod.inputs(W.CASE, W.steps(), W.links_for([before]), [], W.state(), W.world([before]))
    now = sheet_mod.inputs(W.CASE, W.steps(), W.links_for([calm]), [], W.state(), W.world([calm]))
    assert sheet_mod.changes(then, now) == []
    unjudged = {**calm, "facts": [dict(calm["facts"][0], compared="no_range"), calm["facts"][1]]}
    now = sheet_mod.inputs(W.CASE, W.steps(), W.links_for([unjudged]), [], W.state(), W.world([unjudged]))
    assert sheet_mod.changes(then, now) and "1 record changed" in sheet_mod.changes(then, now)[0]


# ------------------------------------------------ a finished course is not current
def test_a_finished_course_is_not_a_current_medicine_on_the_sheet_or_for_the_image_read(full, member):
    from balm.lanes.imaging.engine import context as img_ctx
    from balm.lanes.meds import LANE as MEDS

    for body in ({"name": "Synthamoxil", "dose": "500 mg", "start_day": day(-60), "end_day": day(-54)},
                 {"name": "Synthalol", "dose": "25 mg", "start_day": day(-90)}):
        d(member.post("/api/meds/meds", json=body))
    assert d(member.get("/api/meds/summary"))["active"] == 1        # the card's own count
    cid = new_case(member)
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic question?"]}))["sheet"]
    assert [t.split(":")[0] for t in lines_of(sheet, "medicines")] == ["Synthalol"]
    meds = json.loads(MEDS.export(rc_for(member))["medications.json"])
    assert {m["name"]: m["current"] for m in meds} == {"Synthamoxil": False, "Synthalol": True}
    assert img_ctx._medicine_lines(meds, [], date.today()) == ["Synthalol 25 mg"]
    during = date.today() - timedelta(days=57)       # a study taken while the course ran
    assert img_ctx._medicine_lines(meds, [], during) == ["Synthamoxil 500 mg (stopped since)", "Synthalol 25 mg"]


# ------------------------------------------------ new records are answered one by one
LONG_AGO = "2026-01-01T00:00:00+00:00"


def store_for(ac) -> engine.Store:
    uid = ac.user["id"]
    return engine.Store(uid, db_mod.get_db(), crypto.keyring.for_user(uid))


def backdate(ac, cid) -> None:
    """What was done in the case is older than what arrives next (timestamps
    have one-second resolution; a test does not wait)."""
    store = store_for(ac)
    if store.state(cid)["reviewed_at"]:
        store.save_state(cid, {"reviewed_at": LONG_AGO})
    con = db_mod.get_db()
    with db_mod.tx(con):
        con.execute("UPDATE case_cases SET created=? WHERE id=?", (LONG_AGO, cid))
        con.execute("UPDATE case_links SET created=? WHERE case_id=?", (LONG_AGO, cid))


def add_lab(ac, day_, value, panel=None) -> str:
    return d(ac.post("/api/labs/manual", json={
        "collected_at": day_, "panel": panel or f"Synthetic panel {day_}",
        "rows": [{"name": "Ferritin", "value": value, "unit": "ng/mL", "range": "15-150"}]}), 201)["report_id"]


def test_adding_one_new_record_leaves_the_others_new(full, member):
    first = add_lab(member, "2026-09-01", "20")
    cid = new_case(member, "Synthetic iron question")
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{first}"]}))
    backdate(member, cid)
    new = [add_lab(member, f"2026-10-0{i}", str(15 - i)) for i in (1, 2, 3)]

    def runtime_of():
        rt = d(member.get(f"/api/case/cases/{cid}"))["runtime"]
        return rt, next(s for s in rt["steps"] if s["n"] == 1)

    rt, s1 = runtime_of()
    assert len(rt["records"]["new"]) == 3 and s1["status"] == "in_progress"
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{new[0]}"]}))     # its own button
    rt, s1 = runtime_of()
    assert sorted(r["ref"] for r in rt["records"]["new"]) == sorted([f"labs:{new[1]}", f"labs:{new[2]}"])
    assert s1["status"] == "in_progress" and any(o["kind"] == "add_records" for o in rt["offers"])
    d(member.post(f"/api/case/cases/{cid}/records", json={"set_aside": [f"labs:{new[1]}"]}))
    rt, s1 = runtime_of()
    assert [r["ref"] for r in rt["records"]["new"]] == [f"labs:{new[2]}"] and s1["status"] == "in_progress"
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{new[2]}"]}))
    rt, s1 = runtime_of()
    assert rt["records"]["new"] == [] and s1["status"] == "done"
    assert store_for(member).state(cid)["reviewed_at"] > LONG_AGO


def test_a_record_that_arrives_while_the_page_is_open_stays_new(full, member):
    cid = new_case(member, "Synthetic iron question")
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{add_lab(member, '2026-09-01', '20')}"]}))
    backdate(member, cid)
    shown = add_lab(member, "2026-10-01", "14")
    offer = next(o for o in d(member.get(f"/api/case/cases/{cid}"))["runtime"]["offers"] if o["kind"] == "add_records")
    late = add_lab(member, "2026-10-02", "13")          # arrives before the person presses "Add"
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": offer["action"]["refs"]}))
    rt = d(member.get(f"/api/case/cases/{cid}"))["runtime"]
    assert offer["action"]["refs"] == [f"labs:{shown}"]
    assert [r["ref"] for r in rt["records"]["new"]] == [f"labs:{late}"]


# ------------------------------------------------ the wording pass and edits made meanwhile
def test_edits_made_while_the_wording_pass_waits_for_the_model_are_kept():
    import threading

    from balm.lanes.case import LANE as CASE
    from balm.testing import AIResult

    class SlowAI:
        """Answers the wording pass only when told to (a slow gateway)."""

        def __init__(self, reply):
            self.entered, self.go, self.reply = threading.Event(), threading.Event(), reply

        def chat(self, messages, **kw):
            self.entered.set()
            assert self.go.wait(20)
            return AIResult(text=self.reply(messages), model="chat-model", tokens_in=10, tokens_out=5)

    h = make_harness(lanes=[CASE])
    try:
        m = h.login("member", email="member1@synthetic.test")
        cid = new_case(m)
        for i, label in enumerate(("Synthetic panel one", "Synthetic panel two")):
            d(m.post(f"/api/case/cases/{cid}/links",
                     json={"step_n": 1, "kind": "labs", "ref_id": f"synthetic-report-{i}", "label": label}))
        sheet = d(m.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic question?"]}))["sheet"]
        lines = sheet["payload"]["lines"]
        rec = [l for l in lines if l["origin"] == "record"]
        question = next(l for l in lines if l["section"] == "question")
        kept, taken_off = rec[0], rec[1]

        def reply(messages):     # one filler word less on every line sent
            body = messages[-1]["content"]
            return "\n".join(x.replace(" this record", " record") for x in body.splitlines() if x.startswith("L"))

        slow = SlowAI(reply)
        h.app.state.ai = slow
        out = {}

        def tighten():
            r = m.post(f"/api/case/sheets/{sheet['id']}/tighten", json={})
            out["status"], out["body"] = r.status_code, r.json()

        t = threading.Thread(target=tighten)
        t.start()
        assert slow.entered.wait(10)
        d(patch(m, f"/api/case/sheets/{sheet['id']}/lines/{taken_off['id']}", {"removed": True}))
        d(patch(m, f"/api/case/sheets/{sheet['id']}/lines/{question['id']}",
                {"text": "My own wording of the synthetic question"}))
        slow.go.set()
        t.join(20)
        assert out["status"] == 200, out
        after = {l["id"]: l for l in d(m.get(f"/api/case/sheets/{sheet['id']}"))["sheet"]["payload"]["lines"]}
        assert after[taken_off["id"]].get("removed") is True
        assert not after[taken_off["id"]].get("tightened")
        assert after[question["id"]]["text"] == "My own wording of the synthetic question"
        assert after[kept["id"]].get("tightened") and "this record" not in after[kept["id"]]["text"]
        assert out["body"]["data"]["wording"]["tightened"] == 1
    finally:
        h.close()


def test_a_sheet_released_while_the_pass_waits_is_not_changed(full, member):
    from balm.core import consent as consent_mod
    from balm.lanes.case import wording

    cid = new_case(member)
    d(member.post(f"/api/case/cases/{cid}/links",
                  json={"step_n": 1, "kind": "labs", "ref_id": "synthetic-report-0", "label": "Synthetic panel"}))
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic question?"]}))["sheet"]
    store = store_for(member)
    proposal = {"rewrites": {l["id"]: l["text"][:-1] for l in wording.pick(sheet["payload"])},
                "sent": {l["id"]: l["text"] for l in wording.pick(sheet["payload"])}, "model": "m"}
    consent_mod.set_consent(member.user["id"], "share_clinician", True, actor_id=member.user["id"])
    d(member.post(f"/api/case/sheets/{sheet['id']}/release", json={"confirm": True}))
    with pytest.raises(engine.TransitionError):
        store.change_sheet(sheet["id"], lambda p: wording.apply(p, proposal))
    assert store.get_sheet(sheet["id"])["payload"] == sheet["payload"]


# ------------------------------------------------ the wording guard adds nothing, turns nothing round
@pytest.mark.parametrize("original,rewrite", [
    # a flag, a quantity, a judgement the line does not say
    ("2 lab values in Synthetic Panel (September 8, 2026) are not checked by you yet.",
     "2 lab values in Synthetic Panel (September 8, 2026) are not checked by you yet; both normal."),
    ("Lab results: Synthetic Panel. 6 results, 5 marked outside their range.",
     "Lab results: Synthetic Panel. 6 results, 5 marked outside their range; all high."),
    ("Glucose 112 mg/dL (high; usual range 70-99).", "Glucose 112 mg/dL, high, within normal range 70-99."),
    ("Glucose: 250 mg/dL (usual range 70-99).", "Glucose 250 mg/dL, normal; range 70-99."),
    # a sign dropped or a comparison turned round
    ("eGFR: >60 mL/min/1.73m2.", "eGFR under 60 mL/min/1.73m2."),
    ("T-score: -2.6 (low).", "T-score 2.6 (low)."),
    ("Base excess: -4 mmol/L (low; usual range -2-2).", "Base excess 4 mmol/L (low; range 2-2)."),
    ("Troponin I: <0.01 ng/mL.", "Troponin I above 0.01 ng/mL."),
    ("Bone density T-score -2.6 SD (low; usual range -1.0 - 1.0).", "Bone density T-score 2.6 SD (low; range 1.0 - 1.0)."),
    # a value swapped with a range bound (KNOWN.md section 5)
    ("Hemoglobin 11.2 g/dL (low; usual range 12.0-15.5).", "Hemoglobin 12.0 g/dL (low; usual range 11.2-15.5)."),
])
def test_a_rewrite_that_adds_a_judgement_or_turns_a_number_round_is_refused(original, rewrite):
    assert sheet_mod.trace_guard(rewrite, original)[0] == ""


def test_signs_and_dates_are_read_with_their_numbers():
    assert sheet_mod._numbers("Base excess: -4 mmol/L (usual range -2-2).") == ["-4", "-2", "2"]
    assert sheet_mod._numbers("eGFR >60, Troponin < 0.01, Ratio ≥ 6.5") == [">60", "<0.01", ">=6.5"]
    assert sheet_mod._numbers("70-99 and 1,000") == ["70", "99", "1000"]
    assert sheet_mod._numbers("since September 15, 2026") == sheet_mod._numbers("since 2026-09-15") == ["2026-09-15"]
    # a rewrite that only drops filler, keeps every sign in its place, is still kept
    assert sheet_mod.trace_guard("Base excess -4 mmol/L (low; range -2-2).",
                                 "Base excess: -4 mmol/L (low; usual range -2-2).")[0] == \
        "Base excess -4 mmol/L (low; range -2-2)."


def test_a_rewrite_is_never_kept_longer_than_its_line():
    assert sheet_mod.trace_guard("Glucose was 112 mg/dL, high. Usual range is 70-99.",
                                 "Glucose 112 mg/dL (high; usual range 70-99).")[0] == ""


def test_through_the_route_the_bad_rewrites_are_refused_and_the_history_says_so(full, member):
    from balm.lanes.case import wording

    rep = d(member.post("/api/labs/manual", json={"collected_at": "2026-09-08", "panel": "Synthetic Panel", "rows": [
        {"name": "Glucose", "value": "112", "unit": "mg/dL", "range": "70-99"},
        {"name": "Hemoglobin", "value": "11.2", "unit": "g/dL", "range": "12.0-15.5"},
        {"name": "Bone density T-score", "value": "-2.6", "unit": "SD", "range": "-1.0 - 1.0", "flag": "L"},
        {"name": "Sodium", "value": "140", "unit": "mmol/L", "range": "135-145"}]}), 201)["report_id"]
    cid = new_case(member, "Synthetic: sugar and bone results")
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{rep}"]}))
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic question?"]}))["sheet"]
    bad = {
        "Glucose 112 mg/dL (high; usual range 70-99).": "Glucose 112 mg/dL, high, within normal range 70-99.",
        "Hemoglobin 11.2 g/dL (low; usual range 12.0-15.5).": "Hemoglobin 12.0 g/dL (low; usual range 11.2-15.5).",
    }
    sent = wording.pick(sheet["payload"])
    reply = []
    for i, l in enumerate(sent, 1):
        text = bad.get(l["text"], l["text"])
        if "-2.6" in text:
            text = text.replace("-2.6", "2.6").replace("usual range -1.0", "range 1.0")
        reply.append(f"L{i}: {text}")
    full.fake_ai.add_script("\n".join(reply), purpose="case_sheet_wording")
    out = d(member.post(f"/api/case/sheets/{sheet['id']}/tighten", json={}))
    assert out["wording"]["tightened"] == 0 and out["wording"]["status"] == "unchanged"
    assert not any(l.get("tightened") for l in out["sheet"]["payload"]["lines"])
    printed = member.get(f"/api/case/sheets/{sheet['id']}/print").text
    assert "within normal range" not in printed and "Hemoglobin 12.0 g/dL" not in printed
    assert "T-score -2.6 SD" in printed


# ------------------------------------------------ a long sheet keeps its questions
def test_a_long_sheet_keeps_its_questions_in_the_text_copy_and_in_the_export(full, member):
    from balm.lanes.case.routes import account_export

    question = "Synthetic question for the doctor about the cough?"
    step = "Synthetic next step: book the follow-up"
    for i in range(50):
        d(member.post("/api/visit/visits", json={
            "visit_date": f"20{25 + i // 30}-{(i % 12) + 1:02d}-{(i % 27) + 1:02d}",
            "facility": f"Synthetic Community Clinic Number {i} " + "North Wing " * 8,
            "provider": "Synthetic Clinician " + "Example " * 10,
            "reason": "Cough and tiredness review, synthetic. " * 7,
            "summary": "Synthetic summary of the visit with advice and a plan. " * 12}))
    cid = new_case(member, "Synthetic cough question")
    others = d(member.get(f"/api/case/cases/{cid}"))["runtime"]["records"]["others"]
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [r["ref"] for r in others if r["kind"] == "visit"]}))
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": [question], "next_steps": [step]}))["sheet"]
    text = member.get(f"/api/case/sheets/{sheet['id']}/print").text
    assert len(text.encode()) > 60_000 and "TRUNCATED" not in text
    assert question in text and step in text
    files = account_export(rc_for(member))
    exported = json.loads(files["cases.json"])
    (stored,) = exported["sheets"]
    assert stored["payload"]["questions"] == [question] and stored["payload"]["next_steps"] == [step]
    assert stored["version"] == 1 and stored["released_at"] is None
    assert question in files[f"sheet-{cid}-v1.txt"].decode()


# ------------------------------------------------ a released review in plain words
def test_a_released_review_reaches_the_sheet_in_the_swarm_cards_own_words(full, member):
    import copy
    from pathlib import Path

    from balm.lanes.swarm.engine import sheet as swarm_sheet
    from balm.lanes.swarm.engine import store as swarm

    table = json.loads((Path(__file__).resolve().parents[1] / "swarm" / "fixtures" / "plain_words_cases.json")
                       .read_text(encoding="utf-8"))
    text = ("Not resolved — AI draft. This confirms issue I9; Q8 answered it; I1 settled it for D1. "
            "D2 says the opposite; D2 and D3 disagree. Supported by the report (claims 0, 1, and 2).")
    point = "Claims 0 and 5 confirm no later result."
    uid = member.user["id"]
    run = copy.deepcopy(table["run"])
    run["synthesis"]["text"], run["synthesis"]["points"] = text, [point]
    rid = swarm.new_run(uid, question=run["question"], records=run["records"], job_id=None)
    swarm.update_payload(uid, rid, {k: v for k, v in run.items() if k not in (
        "id", "status", "error", "job_id", "created", "updated", "released_at", "n_records", "n_claims", "n_dropped")})
    swarm.set_status(uid, rid, "held")
    swarm.set_status(uid, rid, "released", released=True)
    stored = swarm.get(uid, rid)
    cid = new_case(member, "Synthetic iron question")
    d(member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": rid}))
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic question?"]}))["sheet"]
    review = lines_of(sheet, "review")
    assert review == [swarm_sheet.plain(text, stored), swarm_sheet.plain(point, stored)]
    printed = member.get(f"/api/case/sheets/{sheet['id']}/print").text
    for label in ("I9", "Q8", "D2 and D3", "claims 0, 1, and 2", "Claims 0 and 5"):
        assert label not in printed, label


# ------------------------------------------------ an old linked record is offered to a review
@pytest.mark.parametrize("newer", [600, 1000])
def test_an_old_linked_record_is_offered_to_a_review_and_the_swarm_finds_it(full, member, newer):
    from balm.core import timeline as tl
    from balm.lanes.swarm.engine.sources import TimelineSource

    uid = member.user["id"]
    old = add_lab(member, "2019-03-01", "9", panel="Synthetic panel 2019")
    new = add_lab(member, "2026-11-01", "11", panel="Synthetic panel 2026")
    for i in range(newer):   # a year of Watch entries, all after 2019
        tl.emit(uid, card="watch", kind="done", occurred_at="2026-10-01", title=f"Synthetic entry {i}",
                ref_type="watch_item", ref_id=f"w{i}")
    cid = new_case(member, "Synthetic iron question")
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{old}", f"labs:{new}"]}))
    offer = next(o for o in d(member.get(f"/api/case/cases/{cid}"))["runtime"]["offers"] if o["kind"] == "start_review")
    assert len(offer["action"]["records"]) == 2 and offer["action"]["left_out"] == []
    assert "Not on your timeline" not in offer["body"]
    found = TimelineSource().fetch(uid, offer["action"]["records"])     # what POST /api/swarm/runs resolves
    assert sorted(r.ref_id for r in found) == sorted([old, new])


# ------------------------------------------------ days are the person's own
def test_release_days_are_named_where_the_person_is(full, member):
    from balm.core import consent as consent_mod
    from balm.lanes.swarm.engine import store as swarm

    ny = {"X-BALM-TZ": "America/New_York"}
    evening = "2026-11-25T03:30:00+00:00"          # 22:30 on 24 November in New York
    uid = member.user["id"]
    rid = swarm.new_run(uid, question="Synthetic question", records=[], job_id=None)
    body = {k: v for k, v in swarm.get(uid, rid).items() if k in ("question", "records", "roster", "claims",
                                                                   "groups", "dropped")}
    body["synthesis"] = {"text": "Not resolved — AI draft. Synthetic answer.", "points": [], "questions": []}
    swarm.update_payload(uid, rid, body)
    swarm.set_status(uid, rid, "held")
    swarm.set_status(uid, rid, "released", released=True)
    con = db_mod.get_db()
    with db_mod.tx(con):
        con.execute("UPDATE swarm_runs SET released_at=? WHERE id=?", (evening, rid))
    cid = d(member.post("/api/case/cases", json={"title": "Synthetic question"}, headers=ny))["case"]["id"]
    d(member.post(f"/api/case/cases/{cid}/reviews", json={"run_id": rid}, headers=ny))
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic?"]}, headers=ny))["sheet"]
    line = next(l for l in sheet["payload"]["lines"] if l["section"] == "review")
    assert line["status"] == "AI draft that you released on November 24, 2026" and line["date"] == "2026-11-24"
    consent_mod.set_consent(uid, "share_clinician", True, actor_id=uid)
    d(member.post(f"/api/case/sheets/{sheet['id']}/release", json={"confirm": True}, headers=ny))
    with db_mod.tx(con):
        con.execute("UPDATE case_sheets SET released_at=? WHERE id=?", (evening, sheet["id"]))
    rt = d(member.get(f"/api/case/cases/{cid}", headers=ny))["runtime"]
    by = {s["n"]: s for s in rt["steps"]}
    assert "November 24, 2026" in by[7]["evidence"][0]["text"]
    assert "released on November 24, 2026" in by[8]["evidence"][0]["text"]
    utc = d(member.get(f"/api/case/cases/{cid}"))["runtime"]          # no zone given: the UTC day
    assert "November 25, 2026" in {s["n"]: s for s in utc["steps"]}[8]["evidence"][0]["text"]


def test_local_day_names_a_moment_on_the_persons_calendar():
    from balm.lanes.case import runtime

    assert runtime.local_day("2026-11-25T03:30:00+00:00", "America/New_York") == "2026-11-24"
    assert runtime.local_day("2026-11-25T03:30:00+00:00", "UTC") == "2026-11-25"
    assert runtime.local_day("2026-11-25", "America/New_York") == "2026-11-25"     # a day stays a day
    assert runtime.local_day("", "America/New_York") == ""
    assert runtime.local_day("2026-11-25T03:30:00+00:00", "Not/AZone") == "2026-11-25"


# ------------------------------------------------ saving a note on a waiting step
def test_saving_the_note_of_a_waiting_step_adds_no_timeline_entry(full, member):
    from balm.core import timeline as tl

    cid = new_case(member, "Synthetic knee question")
    d(member.post(f"/api/case/cases/{cid}/steps/3", json={"state": "needs", "manual": True}))
    for i in range(3):
        d(member.post(f"/api/case/cases/{cid}/steps/3", json={"state": "needs", "note": f"Synthetic note {i}"}))
    waiting = [e for e in tl.list(member.user["id"], limit=100) if e["title"].startswith("Case waiting")]
    assert len(waiting) == 1
    d(member.post(f"/api/case/cases/{cid}/steps/3", json={"state": "active"}))
    d(member.post(f"/api/case/cases/{cid}/steps/3", json={"state": "needs"}))       # waiting again: said again
    assert len([e for e in tl.list(member.user["id"], limit=100) if e["title"].startswith("Case waiting")]) == 2


# ------------------------------------------------ one case's name for a visit is its own
def test_a_name_one_case_gives_a_visit_does_not_change_another_case_in_the_list(full, member):
    vid = d(member.post("/api/visit/visits", json={"visit_date": "2026-10-14", "facility": "Synthetic Clinic",
                                                   "reason": "Cough", "summary": "Synthetic advice."}))["visit"]["id"]
    b = new_case(member, "Synthetic case B")
    d(member.post(f"/api/case/cases/{b}/links", json={"step_n": 1, "kind": "visit", "ref_id": vid}))
    d(member.post(f"/api/case/cases/{b}/sheet", json={"questions": ["Synthetic?"]}))
    a = new_case(member, "Synthetic case A")
    d(member.post(f"/api/case/cases/{a}/links", json={"step_n": 1, "kind": "visit", "ref_id": vid,
                                                       "label": "Cough visit, October"}))
    con = db_mod.get_db()
    with db_mod.tx(con):    # the list reads A first (newest first), then B
        con.execute("UPDATE case_cases SET updated=? WHERE id=?", (LONG_AGO, b))
    alone = d(member.get(f"/api/case/cases/{b}"))["runtime"]["standing"]
    listed = {c["id"]: c["standing"] for c in d(member.get("/api/case/cases"))["cases"]}
    assert listed[b]["headline"] == alone["headline"]
    assert not listed[b]["headline"].startswith("Something changed")


# ------------------------------------------------ a document's words are the records', not yours
def test_a_visit_records_made_from_a_letter_is_from_the_records_and_cites_the_letter():
    import sys
    import time
    from pathlib import Path

    from balm.lanes.case import LANE as CASE
    from balm.lanes.records import LANE as RECORDS
    from balm.lanes.visit import LANE as VISIT

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "records"))
    import records_synth as S  # noqa: PLC0415

    h = make_harness(lanes=[RECORDS, VISIT, CASE])
    try:
        m = h.login("member", consents=("store",))
        docs = "/api/records/documents"
        (up,) = d(m.upload(docs, [("file", ("visit.txt", S.CLINIC_NOTE.encode(), "application/octet-stream"))]))
        doc = up["document"]
        asked = d(m.post(f"{docs}/{doc['id']}/read", json=None))
        for _ in range(1500):
            if d(m.get(f"/api/records/jobs/{asked['job_id']}"))["status"] in ("done", "failed"):
                break
            time.sleep(0.02)
        visit = next(p for p in d(m.get("/api/records/proposals"))["proposals"] if p["kind"] == "visit")
        d(m.post(f"/api/records/proposals/{visit['id']}/confirm", json={}))
        (made,) = d(m.get("/api/visit/visits"))["visits"]
        typed = d(m.post("/api/visit/visits", json={"visit_date": "2026-10-14", "facility": "Synthetic Clinic",
                                                    "reason": "Cough", "summary": "Synthetic advice."}))["visit"]
        cid = new_case(m, "Synthetic cough question")
        for vid in (made["id"], typed["id"]):
            d(m.post(f"/api/case/cases/{cid}/links", json={"step_n": 1, "kind": "visit", "ref_id": vid}))
        sheet = d(m.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic?"]}))["sheet"]
        lines = {l["sources"][0]["ref"]: l for l in sheet["payload"]["lines"] if l["section"] == "happened"}
        letter = lines[f"visit:{made['id']}"]
        assert letter["origin"] == "record" and letter["status"] == "read from a document in Records"
        assert [s["ref"] for s in letter["sources"]] == [f"visit:{made['id']}", f"records:{doc['id']}"]
        own = lines[f"visit:{typed['id']}"]
        assert own["origin"] == "you" and own["status"] == "written by you in Visits"
    finally:
        h.close()


def test_a_report_records_put_on_a_study_is_not_called_your_note():
    head = 'Radiologist\'s report (from the document "synthetic-report.pdf" in Records): Impression: no fracture.'
    rec = W.study(notes=(head, "It hurts when I kneel."))
    m = sheet_mod.assemble(W.CASE, W.steps(), W.links_for([rec]), [], [], [], state=W.state(),
                           world=W.world([rec]), generated_at=STAMP)
    notes = [(l["text"], l["origin"], l["status"]) for l in m["lines"]
             if l["section"] == "results" and l["text"].startswith(("Radiologist", "Your note"))]
    assert notes == [
        ("Radiologist's report on Chest radiograph (September 10, 2026): Impression: no fracture.", "record",
         "copied from a document in Records"),
        ("Your note on Chest radiograph (September 10, 2026): It hurts when I kneel.", "you",
         "written by you in Imaging")]
    assert "synthetic-report.pdf" not in json.dumps(m["lines"])


# ------------------------------------------------ the released version stays reachable
def test_the_case_read_lists_every_sheet_version_newest_first(full, member):
    from balm.core import consent as consent_mod

    consent_mod.set_consent(member.user["id"], "share_clinician", True, actor_id=member.user["id"])
    cid = new_case(member, "Synthetic knee question")
    v1 = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["What I asked the doctor?"]}))["sheet"]
    d(member.post(f"/api/case/sheets/{v1['id']}/release", json={"confirm": True}))
    d(member.post(f"/api/case/cases/{cid}/notes", json={"body": "Synthetic later note", "on_sheet": True}))
    v2 = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["A new question?"]}))["sheet"]
    case = d(member.get(f"/api/case/cases/{cid}"))
    assert case["sheet"]["id"] == v2["id"]
    assert [(v["id"], v["version"], bool(v["released_at"])) for v in case["versions"]] == [
        (v2["id"], 2, False), (v1["id"], 1, True)]
    assert all(set(v) == {"id", "version", "released_at", "created"} for v in case["versions"])
    old = d(member.get(f"/api/case/sheets/{v1['id']}"))["sheet"]
    assert old["payload"]["questions"] == ["What I asked the doctor?"]
    assert "What I asked the doctor?" in member.get(f"/api/case/sheets/{v1['id']}/print").text


# ------------------------------------------------ what is deleted is gone
def test_a_report_deleted_in_labs_leaves_the_case_with_a_new_version_and_the_draft_can_go(full, member):
    from balm.lanes.case.routes import account_export

    rep = d(member.post("/api/labs/manual", json={
        "collected_at": "2026-11-02", "panel": "Synthetic panel of somebody else",
        "rows": [{"name": "Ferritin", "value": "7", "unit": "ng/mL", "range": "15-150", "flag": "L"}]}),
        201)["report_id"]
    cid = new_case(member, "Synthetic iron question")
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{rep}"]}))
    first = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic?"]}))["sheet"]
    d(member.delete(f"/api/labs/reports/{rep}"))
    rt = d(member.get(f"/api/case/cases/{cid}"))["runtime"]
    stale = " ".join({s["n"]: s for s in rt["steps"]}[8]["stale"])
    assert "no longer in BALM: Synthetic panel of somebody else" in stale and "(a value checked" not in stale
    second = d(member.post(f"/api/case/cases/{cid}/sheet", json={}))["sheet"]
    assert second["version"] == 2 and not any("Ferritin 7" in l["text"] for l in second["payload"]["lines"])
    d(member.delete(f"/api/case/sheets/{first['id']}"))
    assert member.get(f"/api/case/sheets/{first['id']}").status_code == 404
    exported = b"".join(account_export(rc_for(member)).values())
    assert b"Ferritin 7" not in exported
    history = [e["text"] for e in d(member.get(f"/api/case/cases/{cid}/history"))["events"]]
    assert history[0] == "You deleted draft sheet version 1."
    third = d(member.post(f"/api/case/cases/{cid}/sheet", json={}))["sheet"]
    assert third["version"] == 3, "a deleted version's number is not handed out again"


def test_deleting_a_case_removes_everything_in_it_and_its_timeline_entries(full, member):
    from balm.core import consent as consent_mod
    from balm.core import timeline as tl
    from balm.lanes.case.routes import account_export

    uid = member.user["id"]
    consent_mod.set_consent(uid, "share_clinician", True, actor_id=uid)
    rep = add_lab(member, "2026-11-02", "7")
    cid = new_case(member, "Synthetic iron question")
    keep = new_case(member, "Synthetic other question")
    d(member.post(f"/api/case/cases/{cid}/records", json={"add": [f"labs:{rep}"]}))
    d(member.post(f"/api/case/cases/{cid}/notes", json={"body": "Synthetic private note", "on_sheet": True}))
    sheet = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic?"]}))["sheet"]
    d(member.post(f"/api/case/sheets/{sheet['id']}/release", json={"confirm": True}))
    assert member.delete(f"/api/case/sheets/{sheet['id']}").status_code == 409     # released: stays as shared
    d(member.post(f"/api/case/cases/{cid}/status", json={"status": "closed"}))
    other = full.login("member")
    assert other.delete(f"/api/case/cases/{cid}").status_code == 404
    out = d(member.delete(f"/api/case/cases/{cid}"))
    assert out == {"deleted": cid, "sheets": 1}
    assert member.get(f"/api/case/cases/{cid}").status_code == 404
    assert member.get(f"/api/case/sheets/{sheet['id']}").status_code == 404
    con = db_mod.get_db()
    for table in ("case_cases", "case_steps", "case_links", "case_notes", "case_sheets"):
        column = "id" if table == "case_cases" else "case_id"
        assert con.execute(f"SELECT COUNT(*) FROM {table} WHERE {column}=?", (cid,)).fetchone()[0] == 0, table
    left = [e for e in tl.list(uid, cards=["case"], limit=-1) if e["ref_id"] in (cid, sheet["id"])]
    assert left == []
    exported = json.loads(account_export(rc_for(member))["cases.json"])
    assert [c["id"] for c in exported["cases"]] == [keep] and exported["sheets"] == []
    assert d(member.get(f"/api/labs/reports/{rep}"))["report"]["id"] == rep    # the records stay


def test_a_halted_case_is_resumed_before_its_draft_is_deleted(full, member):
    # the case itself can be deleted while halted: test_e41_case_current_review.py
    cid = new_case(member)
    draft = d(member.post(f"/api/case/cases/{cid}/sheet", json={"questions": ["Synthetic?"]}))["sheet"]
    d(member.post(f"/api/case/cases/{cid}/status", json={"status": "halted", "reason": "Synthetic"}))
    r = member.delete(f"/api/case/sheets/{draft['id']}")
    assert r.status_code == 409 and "resume it" in r.json()["error"]["message"]
    d(member.post(f"/api/case/cases/{cid}/status", json={"status": "active"}))
    d(member.delete(f"/api/case/sheets/{draft['id']}"))
    d(member.delete(f"/api/case/cases/{cid}"))
