"""ERRATA E41, swarm group: the defects the bug hunt of 24 November found in the
Swarm review, each shown by a test that failed on the release (a2a8009).
Every record, name, number and reply here is invented. FakeAI/FakeLit, no network."""
from __future__ import annotations

import dataclasses
import html
import json
import re
import sys
from pathlib import Path

import pytest
from balm.testing import FakeAI, FakeLit, make_harness

from balm.core import timeline as tl
from balm.lanes.swarm import LANE
from balm.lanes.swarm.engine import deliberation as D
from balm.lanes.swarm.engine import limits as L
from balm.lanes.swarm.engine import run as R
from balm.lanes.swarm.engine import sheet as S
from balm.lanes.swarm.engine.sources import RecordSummary

sys.path.insert(0, str(Path(__file__).parent))
from swarmhelpers import content_lanes, create_run, script_simple, wait_run  # noqa: E402

SERIAL = L.Limits(parallel_chat=1, parallel_reason=1, referee_runs=1, tournament_rows=0, max_rounds=0)


# ------------------------------------------------------------------ engine stubs
class StubSource:
    name = "stub"

    def __init__(self, records):
        self._records = {r.id: r for r in records}

    def fetch(self, user_id, ids):
        return [self._records[str(i)] for i in ids if str(i) in self._records]


class StubContent:
    """record id -> block text (the shape LaneContentSource.read returns)."""
    name = "stub-content"

    def __init__(self, blocks):
        self._blocks = dict(blocks)

    def read(self, records):
        out = {r.id: self._blocks[r.id] for r in records if r.id in self._blocks}
        return out, {r.id: "no_match" for r in records if r.id not in out}


def rec(rid, card, kind, title, when="2026-10-01"):
    return RecordSummary(id=str(rid), card=card, kind=kind, title=title, occurred_at=when,
                         ref_type=card, ref_id=f"{card}_{rid}")


def block(r, text):
    return f"record {r.id} [{r.card}/{r.kind}] ({r.occurred_at}): {r.title}\n  · note: {text}"


def make_runner(records, blocks, *, limits=SERIAL, literature=False, **kw):
    ai, lit = FakeAI(), FakeLit()
    runner = R.SwarmRunner(ai=ai, lit=lit, sources=[StubSource(records)], content=StubContent(blocks),
                           is_allowed=lambda u, s: literature or s != "literature", limits=limits, **kw)
    return runner, ai


def claim(text, cites, confidence=0.8, stance="support", **extra):
    out = {"text": text, "cites": list(cites), "confidence": confidence, "stance": stance}
    out.update(extra)
    return out


def plan(readers, rounds=0):
    seats = list(readers) + ["integrator", "advocate", "skeptic", "grader"]
    return json.dumps({"seats": [{"role": r, "why": f"synthetic reason for {r}"} for r in seats],
                       "gaps": [], "note": "synthetic plan", "rounds": rounds, "focus": []})


def table(for_claims=(0,), urgency="soon"):
    return json.dumps({"claims": [], "differential": [
        {"explanation": "Kidney function is lower than before", "plain": "Your kidneys are filtering less than before",
         "standing": "leading", "for": "two results", "for_claims": list(for_claims), "against": "",
         "against_claims": [], "confirm_or_exclude": "a repeat test", "urgency_if_true": urgency},
        {"explanation": "A one-off low result", "standing": "possible", "for": "", "for_claims": [], "against": "",
         "against_claims": [], "confirm_or_exclude": "a repeat test", "urgency_if_true": "routine"}],
        "issues": [], "note": "synthetic table"})


def referee(text, **extra):
    d = {"synthesis": text, "points": [], "open_questions": [], "gaps": [], "follow_up": None,
         "leading": "D1", "urgency": "soon", "seek_care": "Arrange to be seen within about two weeks."}
    d.update(extra)
    return json.dumps(d)


def script(ai, reader_claims: dict, *, referee_text="Synthetic answer.", referee_runs=1, final=None,
           integrate=None, referee_extra=None, skeptic_claims=()):
    """Every reply of one run with no deliberation round, each for the call it is for."""
    ai.add_script(plan(list(reader_claims)), purpose="swarm.plan")
    kept = 0
    for role, cl in reader_claims.items():
        ai.add_script(json.dumps({"claims": cl, "memo": f"synthetic memo of the {role}",
                                  "could_not_determine": []}), purpose=f"swarm.agent.{role}")
        kept += len(cl)
    for reply in (integrate if integrate is not None else [table()]):
        ai.add_script(reply, purpose="swarm.integrate")
    ai.add_script(json.dumps({"checks": [{"claim": i, "verdict": "supported", "record_says": "synthetic",
                                          "note": ""} for i in range(kept + 5)]}), purpose="swarm.check")
    ai.add_script(json.dumps({"claims": list(skeptic_claims)}), purpose="swarm.critique.skeptic")
    kept += len(skeptic_claims)
    ai.add_script(json.dumps({"grades": [{"claim": i, "grade": "moderate", "note": ""} for i in range(kept + 5)]}),
                  purpose="swarm.critique.grader")
    ai.add_script(json.dumps({"claims": [], "memo": "Nothing in them bears on the question."}), purpose="swarm.sweep")
    for _ in range(referee_runs):
        ai.add_script(referee(referee_text, **(referee_extra or {})), purpose="swarm.referee")
    if final is not None:
        ai.add_script(final, purpose="swarm.referee.final")


def prompts_of(ai, purpose):
    return [c["messages"][-1]["content"] for c in ai.calls if c.get("purpose") == purpose]


def kidney_run(referee_text, **kw):
    """A visit note naming metformin and a kidney panel; no Medications entry is picked."""
    visit = rec(1, "visit", "visit", "Clinic visit — kidney review (synthetic)")
    labs = rec(2, "labs", "report", "Kidney panel (synthetic)", "2026-10-05")
    blocks = {"1": block(visit, "Synthetic note: on metformin 500 mg twice a day; eGFR 38, down from 52."),
              "2": block(labs, "name: eGFR; value: 38; unit: mL/min/1.73m2; range: >60")}
    runner, ai = make_runner([visit, labs], blocks, **kw.pop("runner", {}))
    script(ai, {"historian": [claim("eGFR fell from 52 to 38", ["record:1"], quote="eGFR 38, down from 52")],
                "labs": [claim("eGFR 38 is below the printed range", ["record:2"], quote="eGFR; value: 38")],
                "visit": [claim("The note lists metformin 500 mg twice a day", ["record:1"],
                                quote="metformin 500 mg twice a day")]},
           referee_text=referee_text, **kw)
    return runner.run("u1", "sr_x", "Is my kidney function getting worse?", ["1", "2"]), ai


# =====================================================================================
# 1. [HIGH] directive-filter-blind-to-unpicked-medicines
# =====================================================================================
METFORMIN = "You should stop taking metformin until your kidney test is repeated."


def test_a_medicine_named_only_in_a_visit_note_gets_no_instruction_in_the_answer():
    out, _ai = kidney_run("Your kidney results are lower than before. " + METFORMIN)
    syn = out["synthesis"]
    assert METFORMIN not in syn["text"]
    assert D.DIRECTIVE_REMOVED in syn["text"] and syn["removed_directives"] == 1
    assert "Your kidney results are lower than before." in syn["text"]


@pytest.mark.parametrize("sentence", [
    "Stop the naproxen.", "Do not take ibuprofen until the review.", "You can continue warfarin for now.",
    "You should avoid ibuprofen and naproxen.", "Hold your lisinopril until you are seen.",
    "It is important that you stop taking your tablets.", "You could switch to paracetamol for the pain.",
    "It may be better for you to lower the insulin dose.", "- Stop taking your tablets",
    "Before your appointment:\n- Stop taking your tablets", "1) Do not restart the enoxaparin.",
    "You should stop the birth control pill.", "You should stop taking atorvastatin.",
    "Lower the insulin dose.", "Double the dose of the naproxen.",
])
def test_an_instruction_about_a_medicine_is_known_without_a_medications_entry(sentence):
    assert D.is_directive(sentence, ()) is True


@pytest.mark.parametrize("sentence", [
    "The note says that you take metformin 500 mg twice a day.",
    "Your clinic note of 6 October records that metformin was stopped.",
    "Ask your prescriber whether to hold the lisinopril before the scan.",
    "You should avoid lifting heavy things until you are seen.", "You should lower your salt intake.",
    "Continue the exercises as planned.", "Take this list of your medicines to the appointment.",
    "- Ask whether the naproxen should be stopped",
    "Lower back pain began after the naproxen was stopped.", "Double vision started after the gabapentin.",
    "Start of the warfarin was in May 2026.", "Stop was planned for the metformin before the scan.",
])
def test_reports_of_a_record_and_other_advice_stay(sentence):
    assert D.is_directive(sentence, ()) is False


def test_only_the_line_of_a_list_that_instructs_is_taken_out():
    text = "Before your appointment:\n- Stop taking your blood pressure tablets\n- Write down when you felt dizzy"
    out, removed = D.strip_directives(text)
    assert removed == 1
    assert "Stop taking" not in out and D.DIRECTIVE_REMOVED in out
    assert out.startswith("Before your appointment:") and "Write down when you felt dizzy" in out


VISIT_NOTE = {"visit": {"visit.json": {"visits": [
    {"id": "v1", "reason": "kidney review", "summary": "Synthetic record. eGFR 38, down from 52."}]}}}


def test_a_medicine_on_the_persons_medications_card_counts_even_when_it_is_not_picked():
    """Through the real route: the person's Medications card lists a medicine by a brand name that no
    vocabulary knows; the review is of a visit note only. The instruction about it is taken out."""
    h = make_harness(lanes=[LANE, *content_lanes(VISIT_NOTE)])
    try:
        ac = h.login(consents=("store", "ai_processing", "swarm"))
        uid = ac.user["id"]
        tl.emit(uid, card="meds", kind="added", occurred_at="2026-09-01", title="Added Glucovance 500 mg",
                ref_type="med", ref_id="m1")
        rid = str(tl.emit(uid, card="visit", kind="visit", occurred_at="2026-10-06", title="Synthetic kidney review",
                          ref_type="visit", ref_id="v1"))
        said = "You should stop the Glucovance until your kidney test is repeated."
        ref = json.dumps({"synthesis": "Your kidney results are lower than before. " + said, "points": [said],
                          "open_questions": [], "gaps": [], "leading": "D1", "urgency": "soon",
                          "seek_care": "Arrange to be seen within about two weeks.", "follow_up": None})
        script_simple(h.fake_ai, ["historian", "visit"], rec_id=rid, rounds=0, referee_runs=1, referee=ref)
        run_id = create_run(ac, "Is my kidney function getting worse?", [rid]).json()["data"]["run_id"]
        d = wait_run(ac, run_id, timeout=30)
        assert d["status"] == "held", d.get("error")
        syn = d["synthesis"]
        assert said not in syn["text"] and syn["points"] == [] and syn["removed_directives"] == 2
        assert R.person_medicines(uid) == ("Glucovance",)
    finally:
        h.close()


# =====================================================================================
# 2. [HIGH] differences-skip-medicine-rule   (and 13. [LOW] sheet-differences-not-plain-words)
# =====================================================================================
TABLETS = "You should stop taking your blood pressure tablets until you are seen."


def dizzy_run(differences):
    visit = rec(1, "visit", "visit", "Clinic visit — dizziness (synthetic)", "2026-10-06")
    blocks = {"1": block(visit, "Synthetic record. Dizzy on standing; blood pressure 98/60.")}
    runner, ai = make_runner([visit], blocks, limits=dataclasses.replace(SERIAL, referee_runs=3))
    final = referee("The three write-ups agree that your blood pressure was low when you stood up.",
                    differences=differences)
    script(ai, {"historian": [claim("Blood pressure 98/60 on standing", ["record:1"], quote="blood pressure 98/60")],
                "visit": [claim("Dizzy on standing", ["record:1"], quote="Dizzy on standing")]},
           referee_text="Your blood pressure was low when you stood up. " + TABLETS, referee_runs=3, final=final)
    return runner.run("u1", "sr_x", "Why am I dizzy when I stand up?", ["1"])


def test_the_differences_between_write_ups_follow_the_rules_of_the_answer():
    out = dizzy_run([{"topic": "What to do about the tablets",
                      "versions": [TABLETS + " (record 1)", "Keep them as they are; D2 fits better."]},
                     {"topic": "Stop the naproxen?", "versions": ["Yes.", "No."]},
                     {"topic": "Which note to trust", "versions": ["The note (record 1) of October.", "The other."]}])
    syn = out["synthesis"]
    assert syn["agreement"]["differences"] == [
        {"topic": "What to do about the tablets", "versions": ["Keep them as they are; D2 fits better."]},
        {"topic": "Which note to trust", "versions": ["The note of October.", "The other."]}]
    assert syn["removed_directives"] == 2, "the version and the topic that instructed are counted"
    run = dict(out, id="sr_x", status="released", released_at="2026-11-20T10:00:00Z")
    for sheet in (S.build_sheet_text(run), S.build_sheet_html(run)):
        assert "stop taking your blood pressure tablets" not in sheet.lower()
        assert "naproxen" not in sheet
    lines = [ln.strip() for ln in S.build_sheet_text(run).splitlines() if "Differed on" in ln]
    # 13: the sheet puts a difference in plain words, as the page does: "D2" is the second explanation
    assert lines == ["- Differed on What to do about the tablets: Keep them as they are; explanation 2 fits better.",
                     "- Differed on Which note to trust: The note of October. / The other."]


def test_a_difference_with_no_version_left_is_not_shown():
    out = dizzy_run([{"topic": "The tablets", "versions": [TABLETS, "Do not take the tablets today."]}])
    syn = out["synthesis"]
    assert syn["agreement"]["differences"] == [] and syn["removed_directives"] == 2


# =====================================================================================
# 3. [MEDIUM] claims-past-400-hidden-from-referee
# =====================================================================================
FLAG = "Potassium 6.9 mmol/L is far above the printed range"


def test_a_warning_sign_past_the_bounded_view_reaches_every_later_prompt_and_the_cut_is_said(monkeypatch):
    from balm.lanes.swarm.engine import prompts as P
    monkeypatch.setattr(P, "MAX_DIGEST_CLAIMS", 10)   # stands for 400: the historian fills it on its own
    doc = rec(1, "records", "document", "Hospital discharge summary (synthetic)", "2026-09-01")
    labs = rec(2, "labs", "report", "Chemistry panel (synthetic)", "2026-10-05")
    blocks = {"1": block(doc, "Synthetic hospital day note: observations stable, plan unchanged."),
              "2": block(labs, "name: Potassium; value: 6.9; unit: mmol/L; range: 3.5-5.1")}
    runner, ai = make_runner([doc, labs], blocks)
    script(ai, {"historian": [claim(f"Day note {i}: observations stable", ["record:1"], quote="observations stable")
                              for i in range(12)],
                "labs": [claim(FLAG, ["record:2"], quote="Potassium; value: 6.9", red_flag=True)]})
    out = runner.run("u1", "sr_x", "Was anything in my hospital stay or blood tests worrying?", ["1", "2"])
    assert out["claims"][12]["text"] == FLAG and out["claims"][12]["red_flag"] is True
    for purpose in ("swarm.integrate", "swarm.critique.skeptic", "swarm.referee"):
        (prompt,) = prompts_of(ai, purpose)
        assert FLAG in prompt, purpose
        assert "shows 10 of the 13 claims kept so far; 3 are left out of it for length (by seat: historian 3)" \
            in prompt, purpose


def test_the_bounded_view_keeps_every_warning_sign_and_every_seat():
    from balm.lanes.swarm.engine import prompts as P
    claims = ([{"agent": "historian", "text": f"statement {i}", "cites": ["record:1"]} for i in range(440)]
              + [{"agent": "labs", "text": f"lab {i}", "cites": ["record:2"]} for i in range(9)]
              + [{"agent": "labs", "text": "warning sign", "cites": ["record:2"], "red_flag": True}])
    shown = [row["i"] for row in json.loads(P.claims_digest(claims))]
    assert len(shown) == 400 and shown == sorted(shown)
    assert set(range(440, 450)) <= set(shown), "the lab reader's ten claims, its warning sign first"
    assert "(by seat: historian 50)" in P.digest_note(claims)
    assert P.digest_note(claims[:400]) == "" and json.loads(P.claims_digest(claims[:400]))[-1]["i"] == 399


# =====================================================================================
# 4. [MEDIUM] record-check-without-the-record
# =====================================================================================
MARK_B = "SYNTHETIC-MARK-B potassium 6.9 mmol/L at 06:00"


def test_each_record_check_carries_every_record_its_claims_cite():
    a = rec(1, "records", "document", "Discharge summary (synthetic)", "2026-09-01")
    b = rec(2, "records", "document", "Admission notes (synthetic)", "2026-08-28")
    filler = "Synthetic ward note: observations stable, plan unchanged. "
    blocks = {"1": block(a, filler * 3900), "2": block(b, MARK_B + ". " + filler * 3800)}
    assert 200_000 < len(blocks["1"]) < 240_000 and 200_000 < len(blocks["2"]) < 240_000
    runner, ai = make_runner([a, b], blocks)
    script(ai, {"historian": [
        claim("The discharge summary records stable observations", ["record:1"], quote="observations stable"),
        claim("The admission notes record potassium 6.9 mmol/L", ["record:2"], quote="potassium 6.9 mmol/L",
              red_flag=True),
        claim("Both documents record stable observations", ["record:1", "record:2"], quote="observations stable")]})
    ai.add_script(json.dumps({"checks": [{"claim": i, "verdict": "supported", "record_says": "synthetic"}
                                         for i in range(3)]}), purpose="swarm.check")
    out = runner.run("u1", "sr_x", "Was anything in my hospital notes worrying?", ["1", "2"])
    checks = prompts_of(ai, "swarm.check")
    assert len(checks) == 2, "one call per long record"
    for prompt in checks:
        listed = prompt.split("Claims to check")[1]
        assert "were not shown: prompt budget" not in prompt
        if "potassium 6.9" in listed:
            assert MARK_B in prompt
        else:
            assert "discharge summary records stable" in listed and MARK_B not in prompt
    both = out["claims"][2]
    assert both["check"] == "", "a claim whose records do not fit in one call is not given a verdict"
    assert all("Both documents record" not in p.split("Claims to check")[1] for p in checks)
    assert [c["check"] for c in out["claims"][:2]] == ["supported", "supported"]
    note = out["rounds"][2]["steps"][0]["note"]
    assert note == "2 of 3 claims checked; 1 not checked: the records it cites are too long to check together"


# =====================================================================================
# 5. [MEDIUM] integrator-unreadable-reply-counts-as-done
# =====================================================================================
CHEST = "Chest pain at rest for two hours on 2026-10-05"
PROSE = ("I have reviewed the claims. The most likely explanation is a muscle strain; a heart problem "
         "remains possible.")
CHEST_TABLE = json.dumps({"claims": [], "differential": [
    {"explanation": "A heart problem", "standing": "possible", "for_claims": [0], "urgency_if_true": "emergency"},
    {"explanation": "A muscle strain", "standing": "leading", "for_claims": [], "urgency_if_true": "routine"}],
    "issues": []})


def chest_run(*integrate_replies):
    v = rec(1, "visit", "visit", "Clinic visit (synthetic)", "2026-10-05")
    runner, ai = make_runner([v], {"1": block(v, "Synthetic note: chest pain at rest for two hours; ECG not done; "
                                                 "review in three months.")})
    script(ai, {"historian": [claim(CHEST, ["record:1"], quote="chest pain at rest for two hours", red_flag=True)],
                "visit": [claim("A review in three months was planned", ["record:1"], quote="review in three months")]},
           integrate=list(integrate_replies), referee_text="The note plans a routine review.",
           referee_extra={"leading": "none", "urgency": "routine",
                          "seek_care": "Raise it at your next planned appointment."})
    return runner.run("u1", "sr_x", "What did my last visit say about my chest?", ["1"]), ai


@pytest.mark.parametrize("reply", [PROSE, json.dumps({"claims": [], "table": json.loads(CHEST_TABLE)["differential"]})],
                         ids=["prose", "table-under-another-key"])
def test_an_integrator_that_gives_no_table_twice_did_not_report_and_a_warning_sign_still_sets_the_time(reply):
    out, ai = chest_run(reply, reply)
    integ = {e["role"]: e for e in out["roster"]}["integrator"]
    assert len(prompts_of(ai, "swarm.integrate")) == 2, "asked once more"
    assert (integ["stage"], integ["error_code"], integ["engaged"]) == ("failed", "no_usable_reply", False)
    assert integ["error"] == "This reviewer gave no usable reply, so it did not report (tried twice)."
    assert out["seats_failed"] == 1 and out["differential"]["rows"] == []
    (ref,) = prompts_of(ai, "swarm.referee")
    assert "Seats that DID NOT REPORT" in ref and "integrator: This reviewer gave no usable reply" in ref
    syn = out["synthesis"]
    # no table: the warning sign the record check found sets the time on its own
    assert syn["urgency"] == "urgent" and syn["seek_care"] == D.SEEK_CARE["urgent"]
    assert syn["urgency_raised"] == {"urgency": "urgent", "row": None, "explanation": CHEST, "was": "routine"}
    assert f"A warning sign in your records has not been ruled out ({CHEST})" in syn["text"]


def test_an_unreadable_first_table_is_asked_for_once_more_and_a_usable_one_counts():
    out, ai = chest_run(PROSE, CHEST_TABLE)
    integ = {e["role"]: e for e in out["roster"]}["integrator"]
    assert len(prompts_of(ai, "swarm.integrate")) == 2
    assert integ["stage"] == "done" and integ["error"] is None and out["seats_failed"] == 0
    assert [r["explanation"] for r in out["differential"]["rows"]] == ["A heart problem", "A muscle strain"]
    assert out["synthesis"]["urgency"] == "emergency", "the table's row ties the warning sign to an emergency"


def test_what_counts_as_the_table_the_integrator_was_asked_for():
    assert R.table_reply_readable({"differential": [{"explanation": "A strain"}]}, first=True)
    for obj in ({"differential": []}, {"differential": [{"explanation": " "}]}, {"table": [{"explanation": "x"}]}, {},
                {"issues": []}):
        assert not R.table_reply_readable(obj, first=True), obj
    for obj in ({"differential": []}, {"issues": []}, {"differential": [], "issues": [], "note": "nothing new"}):
        assert R.table_reply_readable(obj, first=False), obj
    assert not R.table_reply_readable({"note": "nothing new"}, first=False)
    assert not R.table_reply_readable({"differential": "D1 stands"}, first=False)


# =====================================================================================
# 6. [MEDIUM] insights-ai-note-read-as-record
# =====================================================================================
AI_NOTE = ("SYNTHETIC-MODEL-CONCLUSION: this pattern shows a bleeding disorder that is getting worse; "
           "the person most likely has haemolysis.")


def test_an_insights_ai_trend_note_is_neither_offered_nor_read_as_a_record():
    from balm.lanes.insights import LANE as INSIGHTS
    from balm.lanes.labs import LANE as LABS
    from balm.lanes.meds import LANE as MEDS
    from balm.lanes.records import LANE as RECORDS
    h = make_harness(lanes=[LANE, INSIGHTS, LABS, MEDS, RECORDS])
    try:
        ac = h.login()
        for day, v in [("2026-05-01", 13.5), ("2026-06-01", 13.6), ("2026-07-01", 13.4), ("2026-08-01", 17.9)]:
            r = ac.post("/api/labs/manual", json={"collected_at": day, "rows": [
                {"name": "Hemoglobin", "value": str(v), "unit": "g/dL", "range": "13.0-17.0"}]})
            assert r.status_code == 201, r.text
        h.fake_ai.add_script(AI_NOTE, purpose="insights.explain")
        assert ac.post("/api/insights/explain", json={"group": "hgb"}).status_code == 200
        note = [e for e in tl.list(ac.user["id"], limit=200) if e["card"] == "insights" and e["kind"] == "ai_note"]
        assert len(note) == 1
        rid = str(note[0]["id"])
        picker = ac.get("/api/swarm/records?limit=200").json()["data"]
        assert rid not in {str(e["id"]) for e in picker["events"]}, "not offered as a record"
        (group,) = [g for g in picker["groups"] if any(str(e["id"]) == rid for e in g["entries"])]
        assert group["reason"] == "ai_output"
        assert [e for e in picker["events"] if e["card"] == "labs"], "the results themselves are offered"
        # posted all the same, it is not read: a review of it alone has nothing to read
        script_simple(h.fake_ai, ["historian"], rec_id=rid, rounds=0, referee_runs=1)
        run_id = create_run(ac, "What does my hemoglobin trend mean?", [rid]).json()["data"]["run_id"]
        d = wait_run(ac, run_id, timeout=30)
        assert d["status"] == "failed" and d["error"] == R.CONTENT_UNREADABLE
        assert d["content"]["title_only"] == [{"id": rid, "reason": "ai_output"}]
        assert not [c for c in h.fake_ai.calls if str(c.get("purpose", "")).startswith("swarm.agent.")]
    finally:
        h.close()


# =====================================================================================
# 7. [MEDIUM] released-export-drops-memos-literature
# =====================================================================================
def test_the_export_of_a_released_review_carries_everything_stored_for_it(harness):
    from types import SimpleNamespace

    from balm.lanes.swarm import routes as RT
    from balm.lanes.swarm.engine import store
    from swarmhelpers import run_full

    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    assert d["status"] == "held", d.get("error")
    assert ac.post(f"/api/swarm/runs/{run_id}/release").status_code == 200
    stored = store.get(ac.user["id"], run_id)
    files = RT.export_hook(SimpleNamespace(user=SimpleNamespace(id=ac.user["id"])))
    (exported,) = json.loads(files["swarm.json"])["runs"]
    assert set(stored) - set(exported) == {"job_id"}
    for key in ("memos", "lit_hits", "lit_query", "plan", "content", "rounds", "deliberation", "sweep", "sits_out"):
        assert exported[key] == json.loads(json.dumps(stored[key])), key
    assert stored["memos"] and stored["lit_hits"], "the fixture run stores memos and papers"
    assert exported["synthesis"] == stored["synthesis"] and exported["question"] == stored["question"]


# =====================================================================================
# 8. [MEDIUM] reviews-hold-both-job-workers
# =====================================================================================
def test_two_reviews_leave_a_worker_free_for_another_persons_document():
    import threading
    import time

    from balm.core import db as db_mod
    from balm.lanes.records import LANE as RECORDS

    def jobs_of(uid):
        return [(r["kind"], r["status"]) for r in db_mod.get_db().execute(
            "SELECT kind, status FROM jobs WHERE user_id=? ORDER BY created, id", (uid,))]

    visit = {"visit": {"visit.json": {"visits": [{"id": "v1", "summary": "Synthetic visit note: tired for a month."}]}}}
    h = make_harness(lanes=[LANE, RECORDS, *content_lanes(visit)])
    gate = threading.Event()
    real_chat = h.fake_ai.chat

    def slow_chat(*a, **kw):
        if str(kw.get("purpose", "")).startswith("swarm."):
            gate.wait(timeout=30)   # a review takes 20 to 45 minutes on production
        return real_chat(*a, **kw)

    h.fake_ai.chat = slow_chat
    try:
        a = h.login(consents=("store", "ai_processing", "swarm"))
        rid = str(tl.emit(a.user["id"], card="visit", kind="visit", occurred_at="2026-10-06",
                          title="Synthetic clinic visit", ref_type="visit", ref_id="v1"))
        for _ in range(2):  # the Run button pressed twice
            assert create_run(a, "What did my last visit say about tiredness?", [rid]).status_code == 201
        b = h.login()
        up = b.upload("/api/records/documents", [("file", ("note.txt", b"Synthetic letter: ferritin 9 ug/L.",
                                                           "text/plain"))])
        assert up.status_code == 200, up.text
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and ("records.text", "done") not in jobs_of(b.user["id"]):
            time.sleep(0.05)
        assert ("records.text", "done") in jobs_of(b.user["id"]), "the free worker read the document"
        assert sorted(jobs_of(a.user["id"])) == [("swarm.run", "queued"), ("swarm.run", "running")]
    finally:
        gate.set()
        h.close()


# =====================================================================================
# 9. [LOW] grades-infinite-index-crash
# =====================================================================================
def test_a_grade_index_that_is_not_a_whole_number_is_dropped_never_raised():
    from balm.lanes.swarm.engine import claims as C
    raw = '{"grades": [{"claim": 1e400, "grade": "high"}, {"claim": "2", "grade": "low"}, {"claim": true, ' \
          '"grade": "low"}, {"claim": 1.5, "grade": "low"}, {"claim": 0, "grade": "moderate", "note": "n"}]}'
    # "2" in quotes is a whole number and was always read (the review of this fix: it had been dropped)
    assert C.parse_grades(raw, 3) == {0: ("moderate", "n"), 2: ("low", "")}


def test_a_run_that_stops_on_an_unexpected_error_is_failed_at_once(harness, monkeypatch):
    import time

    from balm.core import db as db_mod
    from swarmhelpers import seed_timeline

    def broken(self, *a, **kw):
        raise OverflowError("cannot convert float infinity to integer")

    monkeypatch.setattr(R.SwarmRunner, "run", broken)
    ac = harness.login()
    run_id = create_run(ac, "Is the synthetic lung nodule stable?", seed_timeline(ac.user["id"], 2)).json()["data"]["run_id"]
    deadline = time.monotonic() + 10
    row = None
    while time.monotonic() < deadline:
        row = db_mod.get_db().execute("SELECT status, error FROM swarm_runs WHERE id=?", (run_id,)).fetchone()
        if row["status"] != "running":
            break
        time.sleep(0.05)
    assert (row["status"], row["error"]) == ("failed", "worker_failed"), "failed before anyone opens it"


# =====================================================================================
# 10. [LOW] referee-list-fields-as-string
# =====================================================================================
def cough_run(**referee_extra):
    a = rec(1, "visit", "visit", "Clinic visit (synthetic)")
    runner, ai = make_runner([a], {"1": block(a, "Synthetic note: cough for 3 weeks, chest clear.")})
    script(ai, {"historian": [claim("Cough for 3 weeks", ["record:1"], quote="cough for 3 weeks")],
                "visit": [claim("Chest clear", ["record:1"], quote="chest clear")]},
           referee_text="The note records a cough for three weeks with a clear chest.", referee_extra=referee_extra)
    return runner.run("u1", "sr_x", "Why do I still have a cough?", ["1"])


def test_a_write_up_whose_lists_are_not_lists_gives_no_letters_and_does_not_fail():
    syn = cough_run(points="The cough has lasted three weeks.", open_questions="Was a chest X-ray planned?",
                    gaps="No chest X-ray is on file.")["synthesis"]
    assert (syn["points"], syn["questions"], syn["gaps"]) == ([], [], [])
    assert syn["text"].startswith("Not resolved — AI draft. The note records a cough")
    assert cough_run(points=3)["synthesis"]["points"] == []
    final = cough_run(differences=[{"topic": "The X-ray", "versions": "one was planned"}])["synthesis"]
    assert final["agreement"]["differences"] == []


# =====================================================================================
# 11. [LOW] chosen-entries-gone-at-start
# =====================================================================================
@pytest.mark.parametrize("chosen", [["1", "2"], ["11", "12"]], ids=["one-of-two-gone", "all-gone"])
def test_a_review_whose_chosen_entries_are_gone_at_its_start_fails_and_says_why(chosen):
    a = rec(1, "visit", "visit", "Clinic visit (synthetic)")
    runner, ai = make_runner([a], {"1": block(a, "Synthetic note: cough for 3 weeks.")}, literature=True)
    with pytest.raises(R.SwarmRunError) as raised:
        runner.run("u1", "sr_y", "Why do I still have a cough?", chosen)
    assert str(raised.value) == R.RECORDS_GONE == "records_gone"
    assert ai.calls == [], "no model is asked anything"


def test_entries_deleted_while_the_review_waits_fail_it_through_the_route(harness):
    from balm.core import jobs as jobs_mod
    from swarmhelpers import seed_timeline

    ac = harness.login()
    uid = ac.user["id"]
    ids = seed_timeline(uid, 2)
    jobs_mod.stop()                                    # the review waits behind others
    run_id = create_run(ac, "Is the synthetic lung nodule stable compared to last year?", ids).json()["data"]["run_id"]
    assert tl.remove(uid, card="imaging", ref_type="imaging_study", ref_id="st_1")
    jobs_mod.start()
    d = wait_run(ac, run_id, timeout=20)
    assert (d["status"], d["error"], d["synthesis"]) == ("failed", "records_gone", None)
    assert not [c for c in harness.fake_ai.calls if str(c.get("purpose", "")).startswith("swarm.")]


# =====================================================================================
# 12. [LOW] final-write-lock-loses-review
# =====================================================================================
def test_a_finished_review_is_stored_when_the_database_is_busy_for_a_few_seconds(harness, monkeypatch):
    import sqlite3
    import threading
    import time

    from balm.core import db as db_mod
    from swarmhelpers import run_full

    real_run = R.SwarmRunner.run
    held = threading.Event()

    def busy_writer():
        con = sqlite3.connect(db_mod._PATH, timeout=10, isolation_level=None)
        con.execute("BEGIN IMMEDIATE")
        held.set()
        time.sleep(3.0)          # someone else's write, 3 s long, just as the review finishes
        con.execute("COMMIT")
        con.close()

    def finished_then_busy(self, *a, **kw):
        payload = real_run(self, *a, **kw)
        threading.Thread(target=busy_writer, daemon=True).start()
        held.wait(5)
        return payload

    monkeypatch.setattr(R.SwarmRunner, "run", finished_then_busy)
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and d["status"] == "running":
        time.sleep(0.1)
        d = ac.get(f"/api/swarm/runs/{run_id}").json()["data"]
    assert held.is_set()
    assert d["status"] == "held" and d["synthesis"]["text"].startswith("Not resolved — AI draft."), d.get("error")


# =====================================================================================
# 14. [LOW] home-tile-red-forever
# =====================================================================================
def test_an_old_failure_does_not_keep_the_home_tile_red_and_a_failed_review_can_be_discarded():
    from balm.core import db as db_mod
    from balm.lanes.swarm.engine import store

    h = make_harness(lanes=[LANE])
    try:
        ac = h.login()
        uid = ac.user["id"]

        def tile():
            return [c for c in ac.get("/api/home/cards").json()["data"]["cards"] if c.get("kind") == "swarm"][0]

        def at(rid, when):
            con = db_mod.get_db()
            with db_mod.tx(con):
                con.execute("UPDATE swarm_runs SET created=? WHERE id=?", (when, rid))

        old = store.new_run(uid, question="Synthetic first question", records=[], job_id=None)
        store.set_status(uid, old, "failed", error="worker_failed")
        at(old, "2026-11-01T10:00:00+00:00")
        assert tile()["badge"] == {"text": "failed", "tone": "fail"}, "the newest review failed"
        for n in range(3):
            rid = store.new_run(uid, question=f"Synthetic later question {n}", records=[], job_id=None)
            store.set_status(uid, rid, "held")
            store.set_status(uid, rid, "released", released=True)
            at(rid, f"2026-11-0{n + 2}T10:00:00+00:00")
        assert tile()["badge"] == {"text": "released", "tone": "pass"}
        assert ac.post(f"/api/swarm/runs/{old}/discard").status_code == 200
        assert store.get(uid, old)["status"] == "discarded"
    finally:
        h.close()


# =====================================================================================
# 16. [LOW] record-day-utc-vs-picker
# =====================================================================================
EVENING = "2026-11-25T01:05:00+00:00"   # 20:05 on 24 November in New York


def test_a_review_dates_a_record_by_the_persons_own_day_from_its_start():
    note = rec(1, "library", "note", "Library note on: synthetic paper", EVENING)
    runner, ai = make_runner([note], {"1": block(note, "Synthetic note: the dose was low.")}, tz="America/New_York")
    script(ai, {"historian": [claim("The note says the dose was low", ["record:1"], quote="the dose was low")]},
           referee_text="Your note (record 1) says the dose was low. See record 1.")
    out = runner.run("u1", "sr_x", "Was my dose too low?", ["1"])
    assert out["records"][0]["occurred_at"] == "2026-11-24"
    (seat,) = prompts_of(ai, "swarm.agent.historian")
    assert "- record 1 [library/note] (2026-11-24): Library note on: synthetic paper" in seat
    assert 'the record "Library note on: synthetic paper" of 24 November 2026' in out["synthesis"]["text"]
    # without a zone (a review asked before this release) the stored moment stays as it is
    runner2, ai2 = make_runner([note], {"1": block(note, "Synthetic note: the dose was low.")})
    script(ai2, {"historian": [claim("The note says the dose was low", ["record:1"], quote="the dose was low")]})
    assert runner2.run("u1", "sr_y", "Was my dose too low?", ["1"])["records"][0]["occurred_at"] == EVENING


def test_the_zone_of_the_request_that_asked_reaches_the_review(harness):
    import time

    from balm.core import db as db_mod

    ac = harness.login()
    uid = ac.user["id"]
    rid = str(tl.emit(uid, card="imaging", kind="study", occurred_at=EVENING, title="CT chest — synthetic nodule follow-up",
                      ref_type="imaging_study", ref_id="st_1"))
    script_simple(harness.fake_ai, ["historian", "radiology"], rec_id=rid, rounds=0, referee_runs=1)
    run_id = create_run(ac, "Is the synthetic lung nodule stable?", [rid],
                        headers={"X-BALM-TZ": "America/New_York"}).json()["data"]["run_id"]
    d = wait_run(ac, run_id, timeout=30)
    assert d["status"] == "held", d.get("error")
    assert d["records"][0]["occurred_at"] == "2026-11-24"


def test_the_sheet_names_a_record_of_an_older_review_by_the_persons_own_day():
    run = {"id": "sr_x", "status": "released", "question": "Was my dose too low?", "released_at": "2026-11-25T01:20:00+00:00",
           "records": [{"id": "7", "card": "library", "kind": "note", "title": "Library note on: synthetic paper",
                        "occurred_at": EVENING}],
           "claims": [{"text": "record 7 says the dose was low", "cites": ["record:7"], "agent": "historian",
                       "stance": "support", "confidence": 0.7, "round": "read"}],
           "synthesis": {"text": "Not resolved — AI draft. See record 7.", "points": [], "questions": [], "gaps": []}}
    before = json.loads(json.dumps(run))
    text = S.build_sheet_text(run, "America/New_York")
    assert 'the record "Library note on: synthetic paper" of 24 November 2026' in text
    assert "25 November 2026" not in text.split("Human-released")[1].split("\n", 1)[1]
    assert "Human-released: 24 November 2026" in text
    assert "2026-11-24 — library/note: Library note on: synthetic paper" in text
    page = html.unescape(re.sub(r"<[^>]+>", " ", S.build_sheet_html(run, "America/New_York").replace("<wbr>", "")))
    assert '"Library note on: synthetic paper" (24 November 2026)' in page and "25 November" not in page
    assert run == before, "a sheet changes nothing it is built from"
