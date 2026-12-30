"""Four mechanisms that make the team more than its seats (ERRATA E26, second part):
questions one seat puts to another, kept on a ledger and closed in code; a
pairwise comparison of the explanations by a second model; a fingerprint of
the record text the seats read; and the records no seat drew on. And one
regression: a seat with no usable reply did not report, and nothing is ever
written on its behalf. Synthetic text only; no network."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from swarmhelpers import (advocate_json, checks_json, claim, grader_json, plan_json, referee_json,  # noqa: E402
                          response_json, table_json, table_update_json)

from balm.lanes.swarm.engine import deliberation as D  # noqa: E402
from balm.lanes.swarm.engine import limits as L  # noqa: E402
from balm.lanes.swarm.engine import run as R  # noqa: E402
from balm.lanes.swarm.engine import sheet as SH  # noqa: E402
from balm.lanes.swarm.engine import tournament as T  # noqa: E402
from balm.lanes.swarm.engine.sources import RecordSummary  # noqa: E402
from balm.testing import FakeAI, FakeLit  # noqa: E402

READERS = ("historian", "radiology")
QUESTION = "Is the nodule stable?"


class Source:
    name = "stub"

    def __init__(self, records):
        self._records = {r.id: r for r in records}

    def fetch(self, user_id, ids):
        return [self._records[str(i)] for i in ids if str(i) in self._records]


class Content:
    """Record id -> the text a seat is given for it."""
    name = "stub-content"

    def __init__(self, blocks):
        self._blocks = dict(blocks)

    def read(self, records):
        return {r.id: self._blocks[r.id] for r in records if r.id in self._blocks}, {}

    def blocks(self, records):
        return self.read(records)[0]


def rec(i, card="imaging", kind="study", title="CT chest"):
    return RecordSummary(id=str(i), card=card, kind=kind, title=title, occurred_at="2026-10-01",
                         ref_type=f"{card}_ref", ref_id=f"x{i}")


def runner_for(records=None, *, rows=0, content=None, **limits):
    ai = FakeAI()
    limits = L.Limits(parallel_chat=1, parallel_reason=1, referee_runs=1, tournament_rows=rows, **limits)
    runner = R.SwarmRunner(ai=ai, lit=FakeLit(), sources=[Source(records or [rec(1)])], content=content,
                           is_allowed=lambda u, s: s != "literature", limits=limits)
    return runner, ai


def read(ai, role, rec_id="1", **extra):
    ai.add_script(json.dumps({"claims": [claim(f"{role} reads the size as stable", [f"record:{rec_id}"], 0.7)],
                              "memo": f"synthetic memo of the {role}", "could_not_determine": [], **extra}),
                  purpose=f"swarm.agent.{role}")


def close(ai, kept, final=True):
    """Check, skeptic, grader and one write-up for a run with `kept` claims before the skeptic."""
    ai.add_script(checks_json(kept + 2), purpose="swarm.check")
    ai.add_script(json.dumps({"claims": []}), purpose="swarm.critique.skeptic")
    ai.add_script(grader_json(kept + 2), purpose="swarm.critique.grader")
    if final:
        ai.add_script(referee_json(), purpose="swarm.referee")


def prompts_of(ai, purpose):
    return [c["messages"][1]["content"] for c in ai.calls if c["purpose"] == purpose]


# ------------------------------------------------------------------ 1. questions between seats
def test_the_ledger_takes_two_questions_a_turn_and_drops_the_rest_by_reason_without_rerouting():
    ledger, dropped = [], {}
    asked = [{"to": "labs", "question": "Was the ferritin repeated?", "about": 3},
             {"to": "triage", "question": "Who should see this?", "about": None},      # no such seat
             {"to": "genetics", "question": "Any variant on file?", "about": None},     # a seat, but it sits out
             {"to": "historian", "question": "Did I miss a visit?", "about": None},     # itself
             {"to": "visit", "question": "What did the last note plan?", "about": "D2"},
             {"to": "labs", "question": "And the transferrin?", "about": None}]        # a third: over the limit
    known = {"historian", "labs", "visit", "genetics", "skeptic"}
    added = D.ask_questions(ledger, dropped, asked, "historian", 0, known, {"historian", "labs", "visit"})
    assert added == 2 and [(q["id"], q["from"], q["to"], q["about"], q["status"]) for q in ledger] == [
        ("Q1", "historian", "labs", 3, "open"), ("Q2", "historian", "visit", "D2", "open")]
    assert dropped == {"unknown_seat": 1, "not_answering": 1, "self": 1, "over_limit": 1}
    assert not [q for q in ledger if q["to"] in ("triage", "genetics")], "an unknown seat is never sent elsewhere"
    # the same question again, and a question when no round is left to answer it
    assert D.ask_questions(ledger, dropped, [{"to": "labs", "question": "was the ferritin repeated?", "about": None}],
                           "visit", 1, known, {"labs", "visit"}) == 0 and dropped["repeat"] == 1
    assert D.ask_questions(ledger, dropped, [{"to": "labs", "question": "New one?", "about": None}], "visit", 3,
                           known, {"labs", "visit"}, open_to_new=False) == 0 and dropped["no_round"] == 1
    # only the seat it was put to closes it, once; what is still open at the end is left open
    assert D.close_question(ledger, "Q1", "visit", 7, False, 1) is False
    assert D.close_question(ledger, "Q1", "labs", 7, True, 1) is True and D.close_question(ledger, "Q1", "labs", 8, False, 2) is False
    assert (ledger[0]["status"], ledger[0]["answer"], ledger[0]["answered_pass"]) == ("cannot_tell", 7, 1)
    assert [q["id"] for q in D.open_questions(ledger)] == ["Q2"] and D.open_questions(ledger, "labs") == []
    assert D.leave_questions_open(ledger) == 1 and ledger[1]["status"] == "left_open"
    assert set(D.DROP_REASONS) == set(SH.DROP_WORDS) and D.MAX_QUESTIONS_PER_TURN == 2


def test_questions_and_answers_are_read_from_the_json_contract_only():
    reply = D.parse_reply(json.dumps({
        "claims": [], "memo": "QUESTION FOR labs: is this answered? ANSWER TO Q9: yes",   # prose asks and answers nothing
        "questions": [{"to": " Labs ", "question": "Was it  repeated?", "about": 2}, {"to": "labs"}, "junk",
                      {"question": "to nobody"}],
        "answers": [{"id": "q1", "text": "The report of 3 March gives 5.", "cites": ["record:1"], "quote": "ferritin 5"},
                    {"id": "Q2", "cannot_tell": True, "cites": ["record:1"], "would_tell": "a repeat blood count"},
                    {"text": "no id"}, {"id": "Q3", "text": ""}]}), "labs", "respond", ("labs", "visit"))
    assert reply.questions == [{"to": "labs", "question": "Was it repeated?", "about": 2}]
    assert [(qid, c.text, c.cites, c.answers, cannot) for qid, c, cannot in reply.answers] == [
        ("Q1", "The report of 3 March gives 5.", ["record:1"], "Q1", False),
        ("Q2", "The records cannot tell. What would tell: a repeat blood count", ["record:1"], "Q2", True)]
    assert reply.answers[0][1].as_dict()["answers"] == "Q1"
    assert "answers" not in D.parse_reply(json.dumps({"claims": [claim("x", ["record:1"])]}), "labs", "read").claims[0].as_dict()


def question_run(*, first_answer, second_answer=None, max_rounds=3, rounds=1):
    """Historian asks radiology one question (and three that cannot be put);
    radiology answers in round 1 with `first_answer` and, when the question is
    still open and a round is left, again with `second_answer`."""
    runner, ai = runner_for(max_rounds=max_rounds)
    ai.add_script(plan_json(READERS, rounds=rounds), purpose="swarm.plan")
    read(ai, "historian", questions=[
        {"to": "radiology", "question": "Was the nodule measured on both studies?", "about": 0},
        {"to": "cardiology", "question": "Any echo?"}, {"to": "skeptic", "question": "Do you doubt it?"},
        {"to": "historian", "question": "Did I read it all?"}])
    read(ai, "radiology")
    ai.add_script(table_json(), purpose="swarm.integrate")
    ai.add_script(response_json(1, "1", "radiology"), purpose="swarm.respond.historian")
    answer = json.loads(response_json(0, "1", "historian"))
    answer["answers"] = [first_answer]
    ai.add_script(json.dumps(answer), purpose="swarm.respond.radiology")
    ai.add_script(advocate_json("1"), purpose="swarm.advocate")
    ai.add_script(table_update_json(), purpose="swarm.integrate")
    kept = 5
    if second_answer is not None:
        ai.add_script(json.dumps({"claims": [], "responses": [], "answers": [second_answer]}),
                      purpose="swarm.respond.radiology")
        ai.add_script(json.dumps({"claims": [], "differential": [], "issues": []}), purpose="swarm.integrate")
    close(ai, kept)
    return runner.run("u1", "sr_x", QUESTION, ["1"]), ai


def test_a_question_is_put_to_its_seat_and_closed_only_by_an_answer_that_survives_the_guard():
    uncited = {"id": "Q1", "text": "Yes, I answered it: it was measured."}          # the model's word, no citation
    cited = {"id": "Q1", "cannot_tell": True, "cites": ["record:1"], "would_tell": "a report that gives both sizes"}
    payload, ai = question_run(first_answer=uncited, second_answer=cited)
    asked = payload["seat_questions"]
    assert asked["dropped"] == {"unknown_seat": 1, "not_answering": 1, "self": 1}
    (q,) = asked["asked"]
    assert (q["id"], q["from"], q["to"], q["asked_pass"], q["about"]) == ("Q1", "historian", "radiology", 0, 0)
    assert (q["status"], q["answered_pass"], q["tries"]) == ("cannot_tell", 2, 1), "the uncited answer did not close it"
    answer = payload["claims"][q["answer"]]
    assert answer["answers"] == "Q1" and answer["agent"] == "radiology" and answer["cites"] == ["record:1"]
    assert answer["text"] == "The records cannot tell. What would tell: a report that gives both sizes"
    # the first read offered the question and named the seats that can be asked
    first = prompts_of(ai, "swarm.agent.historian")[0]
    assert '"questions": [{"to": <seat>' in first and "Seats you may ask: radiology." in first
    # round 1: the question is put to radiology by name, and to nobody else
    r1 = prompts_of(ai, "swarm.respond.radiology")[0]
    assert "Questions addressed to you by other seats" in r1 and '"id": "Q1", "from": "historian"' in r1
    assert "Was the nodule measured on both studies?" in r1 and '"answers": [{"id": <question id>' in r1
    assert "Questions addressed to you" not in prompts_of(ai, "swarm.respond.historian")[0]
    assert not [c for c in ai.calls if "cardiology" in c["purpose"] or "Any echo?" in c["messages"][1]["content"]]
    # an extra round, inside the ceiling, in which only the seat that was asked speaks, then the integrator
    assert payload["deliberation"]["planned"] == 1 and payload["deliberation"]["ran"] == 2
    second = payload["deliberation"]["passes"][1]
    assert (second["only_answers"], second["speakers"], second["answered"], second["asked"]) == (True, 1, 1, 0)
    assert len(prompts_of(ai, "swarm.respond.radiology")) == 2 and len(prompts_of(ai, "swarm.respond.historian")) == 1
    r2 = prompts_of(ai, "swarm.respond.radiology")[1]
    assert "held only for the questions above" in r2 and "do not add \"questions\"" in r2
    steps = [s["label"] for s in payload["rounds"][1]["steps"]]
    assert "Round 2: the reviewers who were asked a question answer it" in steps
    # the integrator and the referee see the ledger; the sheet lists it
    assert '"id": "Q1"' in prompts_of(ai, "swarm.integrate")[1] and '"status": "open"' in prompts_of(ai, "swarm.integrate")[1]
    referee = prompts_of(ai, "swarm.referee")[0]
    assert "Questions the reviewers put to each other and what became of each" in referee
    assert '"status": "cannot_tell", "answer_claim": %d' % q["answer"] in referee
    lines = SH.question_lines(payload)
    assert lines[0] == ("  - Record historian asked Radiology reviewer: Was the nodule measured on both studies? — "
                        "answered: the records cannot tell")
    assert "  - 1 question not put to anyone: named a seat that does not exist (a question is never passed to a different seat)" in lines
    assert "QUESTIONS BETWEEN REVIEWERS" in SH.build_sheet_text(dict(payload, id="sr_x", n_records=1))


def test_a_question_nobody_answered_is_left_open_and_said():
    # the ceiling is the planned round: no extra round, so the unanswered question is left open
    payload, ai = question_run(first_answer={"id": "Q9", "text": "an answer to a question nobody put",
                                             "cites": ["record:1"]}, max_rounds=1)
    (q,) = payload["seat_questions"]["asked"]
    assert (q["status"], q["answer"]) == ("left_open", None) and payload["deliberation"]["ran"] == 1
    assert not [c for c in payload["claims"] if c.get("answers")], "an answer to no open question is not kept as one"
    assert "1 question between reviewers was not answered and is marked left open" in payload["rounds"][1]["reason"]
    assert "do not add \"questions\"" in prompts_of(ai, "swarm.respond.historian")[0], "the last round asks nothing new"
    assert SH.question_lines(payload)[0].endswith("— left open: it was not answered")
    assert '"status": "left_open"' in prompts_of(ai, "swarm.referee")[0]


def test_an_answer_whose_quoted_words_are_not_in_the_record_does_not_close_the_question():
    runner, ai = runner_for(content=Content({"1": "record 1 CT chest: the nodule measures 6 mm on both studies"}),
                            max_rounds=1)
    ai.add_script(plan_json(READERS, rounds=1), purpose="swarm.plan")
    read(ai, "historian", questions=[{"to": "radiology", "question": "What size is it?"}])
    read(ai, "radiology")
    ai.add_script(table_json(), purpose="swarm.integrate")
    ai.add_script(response_json(1, "1", "radiology"), purpose="swarm.respond.historian")
    made_up = json.loads(response_json(0, "1", "historian"))
    made_up["answers"] = [{"id": "Q1", "text": "It grew to 9 mm.", "cites": ["record:1"], "quote": "grew to 9 mm since March"}]
    ai.add_script(json.dumps(made_up), purpose="swarm.respond.radiology")
    ai.add_script(advocate_json("1"), purpose="swarm.advocate")
    ai.add_script(table_update_json(), purpose="swarm.integrate")
    close(ai, 6)
    payload = runner.run("u1", "sr_x", QUESTION, ["1"])
    (q,) = payload["seat_questions"]["asked"]
    assert q["status"] == "left_open" and q["tries"] == 1
    kept = [c for c in payload["claims"] if c.get("answers") == "Q1"]
    assert kept and kept[0]["quote_check"] == "not_found", "the claim stays on the board, marked; the question stays open"


def test_deliberation_stops_when_no_issue_and_no_question_is_open():
    runner, ai = runner_for()
    ai.add_script(plan_json(READERS, rounds=3), purpose="swarm.plan")
    for role in READERS:
        read(ai, role)
    ai.add_script(table_json(), purpose="swarm.integrate")
    ai.add_script(response_json(1, "1", "radiology"), purpose="swarm.respond.historian")
    ai.add_script(response_json(0, "1", "historian"), purpose="swarm.respond.radiology")
    ai.add_script(advocate_json("1"), purpose="swarm.advocate")
    ai.add_script(table_update_json(resolve=True), purpose="swarm.integrate")
    close(ai, 5)
    payload = runner.run("u1", "sr_x", QUESTION, ["1"])
    assert payload["deliberation"]["planned"] == 3 and payload["deliberation"]["ran"] == 1
    assert payload["rounds"][1]["reason"] == "stopped after round 1 of 3: no issue and no question was left open"
    assert [i["status"] for i in payload["issues"]] == ["resolved"]


# ------------------------------------------------------------------ 2. the pairwise comparison
def row(i, standing="possible", **kw):
    return {"id": f"D{i}", "explanation": f"Explanation {i}", "standing": standing, "for": "", "against": "",
            "for_claims": [], "against_claims": [], **kw}


def test_entrants_are_the_rows_still_standing_leading_first_and_at_most_the_cap():
    rows = [row(1), row(2, "leading"), row(3, "unlikely"), row(4, "excluded"), row(5)]
    assert [r["id"] for r in T.entrants(rows, 6)] == ["D2", "D1", "D5", "D3"], "an unlikely row joins when all still fit"
    assert [r["id"] for r in T.entrants(rows, 3)] == ["D2", "D1", "D5"]
    assert [r["id"] for r in T.entrants(rows, 2)] == ["D2", "D1"]
    many = [row(i) for i in range(1, 9)] + [row(9, "unlikely")]
    assert [r["id"] for r in T.entrants(many, 99)] == [f"D{i}" for i in range(1, 7)], "never more than six"
    assert T.entrants(rows, 0) == [] and T.entrants([row(1, "excluded")], 6) == []
    assert T.orders(["D1", "D2", "D3"]) == [("D1", "D2"), ("D2", "D1"), ("D1", "D3"), ("D3", "D1"), ("D2", "D3"), ("D3", "D2")]


def test_a_verdict_is_read_strictly_and_there_is_no_default_winner():
    assert T.parse_verdict('{"prefer": "a", "why": " the  note says so ", "decisive": [0, "x", 3, -1]}') == {
        "prefer": "A", "why": "the note says so", "decisive": [0, 3]}
    assert T.parse_verdict('```json\n{"prefer": "Neither", "why": ""}\n```')["prefer"] == "neither"
    for bad in ("", "A", "I prefer A because it is listed first.", '{"prefer": "C"}', '{"prefer": ""}', '{"why": "A"}',
                '{"prefer": ["A"]}', "[1, 2]", "502 Bad Gateway"):
        assert T.parse_verdict(bad) is None, bad


def test_the_fit_recovers_a_known_order():
    ids = ["a", "b", "c", "d"]
    wins = {(hi, lo): 2.0 for n, hi in enumerate(ids) for lo in ids[n + 1:]}   # each beat everything below it twice
    p = T.btl_strengths(ids, wins)
    assert sorted(ids, key=lambda i: -p[i]) == ids and abs(sum(p.values()) / 4 - 1.0) < 1e-6
    assert p["a"] > 2 * p["d"]
    # an upset or two does not hide the order
    noisy = dict(wins)
    noisy[("a", "b")], noisy[("b", "a")] = 1.0, 1.0
    noisy[("d", "c")], noisy[("c", "d")] = 0.5, 1.5
    q = T.btl_strengths(ids, noisy)
    assert q["a"] > q["c"] > q["d"] and q["b"] > q["c"]
    assert T.btl_strengths([], {}) == {} and T.btl_strengths(["x"], {}) == {"x": 1.0}


def test_the_fit_stands_with_missing_verdicts_and_ties():
    ids = ["a", "b", "c"]
    # a beat b twice, b beat c twice, a and c were never compared
    p = T.btl_strengths(ids, {("a", "b"): 2.0, ("b", "c"): 2.0})
    assert p["a"] > p["b"] > p["c"] and all(v > 0 for v in p.values())
    # nothing but ties: nobody is ahead
    t = T.btl_strengths(ids, {(i, j): 1.0 for i in ids for j in ids if i != j})
    assert max(t.values()) - min(t.values()) < 1e-6
    # no verdict at all: every strength is the same, and finite
    assert set(round(v, 6) for v in T.btl_strengths(ids, {}).values()) == {1.0}


def verdict(prefer):
    return {"prefer": prefer, "why": "synthetic", "decisive": []}


def test_the_tally_counts_wins_ties_pairs_that_changed_with_the_order_and_missing_verdicts():
    rows = [row(1, "leading"), row(2), row(3)]
    result = T.tally(rows, {
        ("D1", "D2"): verdict("A"), ("D2", "D1"): verdict("B"),      # D1 both times
        ("D1", "D3"): verdict("A"), ("D3", "D1"): verdict("A"),      # whichever was shown first: order-dependent
        ("D2", "D3"): verdict("neither"), ("D3", "D2"): None}, "D1")  # a tie and a missing verdict
    by = {r["id"]: r for r in result["rows"]}
    assert (by["D1"]["won"], by["D1"]["tied"], by["D1"]["of"], by["D1"]["rank"]) == (2, 2, 4, 1)
    assert (by["D2"]["won"], by["D2"]["tied"], by["D2"]["of"]) == (0, 1, 3)
    assert (by["D3"]["won"], by["D3"]["tied"], by["D3"]["of"]) == (0, 3, 3)
    assert (result["pairs"], result["comparisons"], result["verdicts"], result["no_verdict"]) == (3, 6, 5, 1)
    assert result["order_dependent"] == 1
    assert (result["top"], result["agrees"], result["close"], result["contested"]) == ("D1", True, False, False)
    assert T.words(by["D1"]) == "won 2 of 4 comparisons, 2 tied" and T.words(by["D2"]) == "won 0 of 3 comparisons, 1 tied"
    assert [j["winner"] for j in result["judgements"]] == ["D1", "D1", "D1", "D3", None, None]
    assert not any(k in r for r in result["rows"] for k in ("strength", "score", "probability")), "never a number that reads as a likelihood"
    # no verdict at all: nothing is ranked and nothing is contested
    empty = T.tally(rows, {}, "D1")
    assert empty["verdicts"] == 0 and empty["top"] is None and empty["contested"] is False
    assert [r["rank"] for r in empty["rows"]] == [None] * 3 and T.words(empty["rows"][0]) == "no comparison gave a verdict"


def test_a_comparison_that_does_not_single_out_the_leading_row_is_contested():
    rows = [row(1, "leading"), row(2), row(3)]
    beats = {("D2", "D1"): verdict("A"), ("D1", "D2"): verdict("B"), ("D2", "D3"): verdict("A"), ("D3", "D2"): verdict("B"),
             ("D1", "D3"): verdict("A"), ("D3", "D1"): verdict("B")}
    differs = T.tally(rows, beats, "D1")
    assert (differs["top"], differs["agrees"], differs["contested"]) == ("D2", False, True)
    assert T.other_row(differs) == "D1", "the table's leading row is the one named beside the comparison's top"
    # the top is the leading row, but only one win ahead of the next
    close = T.tally(rows[:2], {("D1", "D2"): verdict("A"), ("D2", "D1"): verdict("neither")}, "D1")
    assert close["order_dependent"] == 1 and close["close"] is True and close["contested"] is True
    assert T.other_row(close) == "D2"
    # a table with no leading row: the comparison cannot disagree with it
    assert T.tally(rows, beats, None)["agrees"] is None


def test_the_judge_is_shown_both_explanations_their_claims_and_quotes_and_nothing_the_check_refuted():
    claims = [{"agent": "labs", "text": "Ferritin was 5", "cites": ["record:2"], "quote": "ferritin 5", "quote_check": "found", "check": "supported"},
              {"agent": "visit", "text": "The note says heavy periods", "cites": ["record:1"], "quote": "", "quote_check": "", "check": "partly"},
              {"agent": "visit", "text": "A scan showed bleeding", "cites": ["record:1"], "quote": "", "quote_check": "", "check": "contradicted"},
              {"agent": "labs", "text": "B12 was in range", "cites": ["record:2"], "quote": "B12 410", "quote_check": "found", "check": "supported"}]
    a = row(1, "leading", explanation="Low iron from heavy periods", **{"for": "low ferritin, heavy periods"})
    a.update(for_claims=[0, 1, 2], against="no gut test on file")
    b = row(2, explanation="Low vitamin B12", against="B12 was in range")
    b.update(against_claims=[3, 99])
    prompt = T.pair_prompt("Why am I tired?", a, b, claims)
    assert "EXPLANATION A: Low iron from heavy periods" in prompt and "EXPLANATION B: Low vitamin B12" in prompt
    assert "Evidence listed for A: low ferritin, heavy periods" in prompt and "Evidence listed against B: B12 was in range" in prompt
    assert '"i": 0' in prompt and '"quote": "ferritin 5"' in prompt and '"i": 3' in prompt
    assert "A scan showed bleeding" not in prompt, "a claim the record check refuted is not put to the judge"
    assert prompt.endswith(T.CONTRACT) and "neither can be preferred from these records" in prompt
    assert "listed first" in T.JUDGE_SYSTEM and "probab" not in (T.JUDGE_SYSTEM + T.CONTRACT).lower()
    assert "cannot catch a mistake that every reviewer shares" in T.CANNOT and "cannot catch a mistake every seat shares" in " ".join(T.__doc__.split())


def compared_run(replies, *, rows=6, table=None):
    runner, ai = runner_for(rows=rows)
    ai.add_script(plan_json(READERS, rounds=0), purpose="swarm.plan")
    for role in READERS:
        read(ai, role)
    ai.add_script(table if table is not None else table_json(for_claims=(0, 1)), purpose="swarm.integrate")
    for text in replies:
        ai.add_script(text, purpose="swarm.tournament")
    close(ai, 2)
    return runner.run("u1", "sr_x", QUESTION, ["1"]), ai


def test_the_explanations_are_compared_by_the_other_model_and_a_different_top_row_is_stated_not_hidden():
    # D1 leads the table; the judge prefers D2 whichever side it is shown on
    payload, ai = compared_run([json.dumps(verdict("B")), json.dumps(verdict("A"))])
    calls = [c for c in ai.calls if c["purpose"] == "swarm.tournament"]
    assert len(calls) == 2 and {c["role"] for c in calls} == {"chat"}, "the integrator wrote the table on the reasoning model"
    assert [c["purpose"] for c in ai.calls][-2:] == ["swarm.tournament", "swarm.referee"], "after the checks, before the write-up"
    assert "EXPLANATION A: The nodule is unchanged" in calls[0]["messages"][1]["content"]
    assert "EXPLANATION A: The nodule changed a little" in calls[1]["messages"][1]["content"], "the order is swapped"
    assert calls[0]["messages"][0]["content"].endswith(T.JUDGE_SYSTEM)
    t = payload["tournament"]
    assert (t["status"], t["top"], t["leading"], t["agrees"], t["contested"], t["order_dependent"]) == ("done", "D2", "D1", False, True, 0)
    assert [(r["id"], r["won"], r["of"], r["rank"]) for r in t["rows"]] == [("D2", 2, 2, 1), ("D1", 0, 2, 2)]
    assert (t["judge_model"], t["table_model"], t["same_model"]) == ("chat-model", "reasoning-model", False)
    assert t["calls"] == 2 and t["tokens"] == 36 and t["note"] == T.CANNOT
    # no row's standing is changed; each row carries what it won
    rows = {r["id"]: r for r in payload["differential"]["rows"]}
    assert (rows["D1"]["standing"], rows["D2"]["standing"]) == ("leading", "possible")
    assert rows["D2"]["compared"] == {"won": 2, "tied": 0, "of": 2, "rank": 1}
    # an issue is recorded, the referee is told, and the answer names both
    issue = [i for i in payload["issues"] if i["id"] == t["issue"]][0]
    assert issue["title"] == "The comparison of the explanations does not single one out" and issue["status"] == "left_open"
    # its question names the two rows in the words meant for the person, never by their ids (22 November 2026:
    # it read "... support better: D2 or D1?", and a person reads it on the page and on the sheet)
    assert issue["question"] == ('Which do the records support better: "The nodule changed a little" or '
                                 '"The nodule is unchanged"?')
    assert "      Question: " + issue["question"] in SH.issue_lines(payload)
    referee = prompts_of(ai, "swarm.referee")[0]
    # the referee is shown the issue by the same names; it tells the rows apart by their ids in the comparison
    # note and in the table of the same prompt
    assert json.dumps(issue["question"]) in referee
    assert '"id": "D1", "explanation": "The nodule is unchanged"' in referee
    assert '"id": "D2", "explanation": "The nodule changed a little"' in referee
    assert "D2 won 2 of 2 comparisons; D1 won 0 of 2 comparisons" in referee
    assert "does NOT single out one explanation (its top row is not the table's leading row): D2 and D1" in referee
    assert T.CANNOT in referee
    syn = payload["synthesis"]
    assert syn["contested"] == {"rows": ["D2", "D1"], "why": "differs"}
    assert ("An independent comparison of the possible explanations did not single one out. Two remain on these "
            "records: The nodule changed a little; and The nodule is unchanged. This review does not settle between "
            "them.") in syn["text"]
    assert payload["rounds"][2]["steps"][-1]["id"] == "tournament"
    lines = SH.comparison_lines(payload)
    assert lines[0] == "  2. The nodule changed a little: won 2 of 2 comparisons"
    assert any("a different model from the one that wrote the table" in line for line in lines)
    assert any("did not single out one explanation: its top explanation is not the one the table leads with" in line
               for line in lines)
    assert lines[-1] == "  " + T.CANNOT


def test_the_question_of_a_comparison_that_did_not_settle_names_the_rows_in_plain_words_and_fits():
    rows = [dict(row(1, "leading", explanation="Iron deficiency anaemia"), plain="Too little iron in the blood."),
            dict(row(2, explanation="Anaemia of chronic disease")),
            dict(row(3, explanation="Vitamin D3 excess"), plain="Too little iron in the blood"),
            dict(row(4, explanation="A long name " * 30), plain='He said "wait" ' * 30)]
    ask = R.contested_question
    assert ask(rows, "D2", "D1") == ('Which do the records support better: "Anaemia of chronic disease" or '
                                    '"Too little iron in the blood"?'), "the plain wording where the integrator gave one"
    # two rows that would read the same are named by their explanations: a person, and the referee, can tell them apart
    assert ask(rows, "D1", "D3") == 'Which do the records support better: "Iron deficiency anaemia" or "Vitamin D3 excess"?'
    long = ask(rows, "D4", "D1")
    assert len(long) <= 300 and long.count('"') == 4 and "…" in long and long.endswith('"Too little iron in the blood"?')
    assert ask(rows, "D9", None).count("an explanation that is no longer in the table") == 2
    for question in (ask(rows, "D2", "D1"), long, ask(rows, "D1", "D2")):
        assert not re.search(r"\bD\d+\b", question), "no row id in a sentence a person reads"
    # on a sheet the names stay as written even where they hold what looks like a label
    run = {"records": [], "claims": [], "differential": {"rows": rows},
           "issues": [{"id": "I1", "title": "t", "status": "left_open", "question": ask(rows, "D1", "D3")}]}
    assert '      Question: Which do the records support better: "Iron deficiency anaemia" or "Vitamin D3 excess"?' in SH.issue_lines(run)
    # a review stored before this still reads in words: its ids are rows of its own table
    run["issues"][0]["question"] = "Which do the records support better: D2 or D1?"
    assert "      Question: Which do the records support better: explanation 2 or explanation 1?" in SH.issue_lines(run)


def test_a_comparison_that_agrees_with_the_table_adds_no_issue_and_no_sentence():
    payload, ai = compared_run([json.dumps(verdict("A")), json.dumps(verdict("B"))])
    t = payload["tournament"]
    assert (t["top"], t["agrees"], t["contested"], t["issue"]) == ("D1", True, False, None)
    assert payload["synthesis"]["contested"] is None and "did not single one out" not in payload["synthesis"]["text"]
    assert "Its top row is the table's leading row." in prompts_of(ai, "swarm.referee")[0]
    assert len(payload["issues"]) == 1


def test_a_reply_that_cannot_be_read_is_asked_for_once_more_and_then_counts_as_no_verdict():
    # the first comparison: unreadable, then readable on the second try; the second: unreadable twice
    payload, ai = compared_run(["I think the first one.", json.dumps(verdict("A")), "502 Bad Gateway", "still not JSON"])
    assert len([c for c in ai.calls if c["purpose"] == "swarm.tournament"]) == 4
    t = payload["tournament"]
    assert (t["verdicts"], t["no_verdict"], t["status"]) == (1, 1, "done")
    assert [(r["id"], r["won"], r["of"]) for r in t["rows"]] == [("D1", 1, 1), ("D2", 0, 1)], "one verdict, and no winner made up for the other"
    # nothing readable at all: no ranking, no issue, and the step says so
    payload, ai = compared_run(["no"] * 4)
    t = payload["tournament"]
    assert (t["status"], t["top"], t["contested"], t["reason"]) == ("no_verdict", None, False, "No comparison gave a usable verdict.")
    assert payload["rounds"][2]["steps"][-1]["status"] == "failed" and "compared" not in payload["differential"]["rows"][0]
    assert SH.comparison_lines(payload) == ["  Not made: No comparison gave a usable verdict."]
    assert "independent comparison" not in prompts_of(ai, "swarm.referee")[0]


def test_the_comparison_can_be_switched_off_and_is_skipped_with_one_explanation():
    payload, ai = compared_run([], rows=0)
    assert payload["tournament"] == {"status": "off", "reason": "The comparison of explanations is switched off on this server."}
    assert not [c for c in ai.calls if c["purpose"] == "swarm.tournament"] and payload["limits"]["tournament_rows"] == 0
    one = json.dumps({"claims": [], "differential": [{"explanation": "The nodule is unchanged", "standing": "leading",
                                                      "for_claims": [0], "urgency_if_true": "routine"}], "issues": []})
    payload, ai = compared_run([], table=one)
    assert payload["tournament"]["status"] == "skipped" and "nothing to compare" in payload["tournament"]["reason"]
    assert not [c for c in ai.calls if c["purpose"] == "swarm.tournament"]
    assert L.Limits().tournament_rows == 6 and L.from_settings(object()).tournament_rows == 6


# ------------------------------------------------------------------ 3. what the seats read
def test_the_text_the_seats_read_is_fingerprinted_one_per_distinct_set_of_records():
    records = [rec(1), rec(2, "labs", "panel", "Lab report")]
    blocks = {"1": "record 1 CT chest: nodule 6 mm", "2": "record 2 labs: ferritin 5"}
    runner, ai = runner_for(records, content=Content(blocks))
    ai.add_script(plan_json(("historian", "labs"), rounds=0), purpose="swarm.plan")
    read(ai, "historian")
    read(ai, "labs", rec_id="2")
    ai.add_script(table_json(issue=False), purpose="swarm.integrate")
    close(ai, 2)
    payload = runner.run("u1", "sr_x", QUESTION, ["1", "2"])
    reading = payload["reading"]
    whole, labs = reading["subsets"]
    text = blocks["1"] + "\n" + blocks["2"]
    assert whole == {"sha256": hashlib.sha256(text.encode()).hexdigest(), "records": 2, "chars": len(text),
                     "seats": ["historian", "integrator", "advocate", "skeptic", "grader"]}
    assert labs == {"sha256": hashlib.sha256(blocks["2"].encode()).hexdigest(), "records": 1, "chars": len(blocks["2"]),
                    "seats": ["labs"]}
    assert reading["same_for_all"] is False and reading["algorithm"] == "sha256"
    assert all(blocks["2"] in p for p in prompts_of(ai, "swarm.agent.labs")) and blocks["1"] not in prompts_of(ai, "swarm.agent.labs")[0]
    line = SH.reading_line(payload)
    assert line.startswith("The seats did not all read the same record text (a lane reader reads its own lane): ")
    assert f"fingerprint {whole['sha256'][:12]}" in line and f"{SH.agent_label('labs')} read 1 record, {len(blocks['2'])} characters" in line
    # one lane only: one fingerprint, and the sheet says every seat read the same text
    runner, ai = runner_for([rec(1)], content=Content({"1": blocks["1"]}))
    ai.add_script(plan_json(READERS, rounds=0), purpose="swarm.plan")
    for role in READERS:
        read(ai, role)
    ai.add_script(table_json(issue=False), purpose="swarm.integrate")
    close(ai, 2)
    same = runner.run("u1", "sr_y", QUESTION, ["1"])
    assert same["reading"]["same_for_all"] is True and len(same["reading"]["subsets"]) == 1
    digest = hashlib.sha256(blocks["1"].encode()).hexdigest()
    assert SH.reading_line(same) == (f"Every seat read the same record text (1 record, {len(blocks['1'])} characters, "
                                     f"fingerprint {digest[:12]}; SHA-256, first 12 characters).")
    assert f"  - {SH.reading_line(same)}" in SH.build_sheet_text(dict(same, id="sr_y", n_records=1))
    assert SH.reading_line({}) == "" and SH.reading_line({"reading": {"subsets": "junk"}}) == ""


# ------------------------------------------------------------------ 4. records nobody used
def unused_run(sweep_reply):
    records = [rec(1), rec(2, "labs", "panel", "Lab report"), rec(3, "visit", "visit", "Clinic visit")]
    blocks = {"1": "record 1 CT chest: nodule 6 mm", "2": "record 2 labs: ferritin 5"}   # record 3: title only
    runner, ai = runner_for(records, content=Content(blocks))
    ai.add_script(plan_json(READERS, rounds=0), purpose="swarm.plan")
    for role in READERS:
        read(ai, role)
    ai.add_script(table_json(issue=False), purpose="swarm.integrate")
    # the planner's 0 is one round: the integrator's update after it says nothing changed (E41: an update
    # that is not the table asked for is asked once more, then the integrator is not asked again)
    ai.add_script(json.dumps({"claims": [], "differential": [], "issues": []}), purpose="swarm.integrate")
    ai.add_script(sweep_reply, purpose="swarm.sweep")
    close(ai, 3)
    return runner.run("u1", "sr_x", QUESTION, ["1", "2", "3"]), ai


def test_records_no_claim_cites_are_listed_swept_once_and_named_to_the_referee():
    payload, ai = unused_run(json.dumps({"claims": [], "memo": "The lab report does not bear on the nodule."}))
    assert payload["unused_records"] == [{"id": "2", "title": "Lab report", "card": "labs", "content": True},
                                         {"id": "3", "title": "Clinic visit", "card": "visit", "content": False}]
    assert payload["sweep"] == {"records": ["2"], "claims": 0, "note": "The lab report does not bear on the nodule.",
                                "read": True}
    (sweep,) = prompts_of(ai, "swarm.sweep")
    assert "record 2 labs: ferritin 5" in sweep and "record 1 CT chest" not in sweep, "only the records nobody cited"
    assert "No claim on the board cites the records shown above" in sweep and "The nodule is unchanged" in sweep
    assert [c["purpose"] for c in ai.calls].index("swarm.sweep") < [c["purpose"] for c in ai.calls].index("swarm.check")
    referee = prompts_of(ai, "swarm.referee")[0]
    assert ('Records NO kept claim cites (no reviewer drew on them): record 2 "Lab report"; record 3 "Clinic visit" '
            "(read by title only).") in referee and "Say in the answer whether that matters" in referee
    lines = SH.unused_lines(payload)
    assert lines[:2] == ["  - Lab report", "  - Clinic visit (not read: see above)"]
    assert lines[2].startswith("  The integrator read 1 of them again against the table: 0 claims came of it.")
    assert "RECORDS NO REVIEWER DREW ON" in SH.build_sheet_text(dict(payload, id="sr_x", n_records=3))


def test_what_the_sweep_finds_is_a_claim_like_any_other_and_the_record_is_then_drawn_on():
    found = json.dumps({"claims": [claim("The lab report of the same week shows a raised white count", ["record:2"], 0.6,
                                         quote="ferritin 5")], "memo": "One result bears on it."})
    payload, ai = unused_run(found)
    swept = [c for c in payload["claims"] if c["round"] == "sweep"]
    assert len(swept) == 1 and swept[0]["agent"] == "integrator" and swept[0]["quote_check"] == "found"
    assert swept[0]["check"] == "supported", "it went through the check against the record like every claim"
    assert [u["id"] for u in payload["unused_records"]] == ["3"] and payload["sweep"]["claims"] == 1
    # every record cited: nothing is listed and nothing is swept
    runner, ai = runner_for()
    ai.add_script(plan_json(READERS, rounds=0), purpose="swarm.plan")
    for role in READERS:
        read(ai, role)
    ai.add_script(table_json(issue=False), purpose="swarm.integrate")
    close(ai, 2)
    payload = runner.run("u1", "sr_y", QUESTION, ["1"])
    assert payload["unused_records"] == [] and payload["sweep"] is None and SH.unused_lines(payload) == []
    assert "Records NO kept claim cites" not in prompts_of(ai, "swarm.referee")[0]
    assert not [c for c in ai.calls if c["purpose"] == "swarm.sweep"]


# ------------------------------------------------------------------ a seat that did not report
def test_a_seat_with_no_usable_reply_did_not_report_and_nothing_is_written_for_it():
    """Old traces of an earlier multi-agent system showed a synthesizer writing
    "expert responses" for agents that had returned nothing, and the text of an
    API error being summarized as if it were an answer."""
    records = [rec(1), rec(2, "labs", "panel", "Lab report")]
    runner, ai = runner_for(records, rows=6)
    ai.add_script(plan_json(("historian", "radiology", "labs"), rounds=1), purpose="swarm.plan")
    error_page = "<html>502 Bad Gateway: upstream connect error SECRET-UPSTREAM-TEXT</html>"
    ai.add_script(error_page, purpose="swarm.agent.historian")                 # a reply, and nothing usable in it
    read(ai, "radiology")
    ai.add_script("gate refused: SECRET-ERROR-TEXT at 10.0.0.7", fail=True, purpose="swarm.agent.labs")   # no reply at all
    ai.add_script(table_json(), purpose="swarm.integrate")
    ai.add_script(json.dumps({"claims": [], "responses": [], "memo": "nothing to add"}), purpose="swarm.respond.radiology")
    ai.add_script(advocate_json("1"), purpose="swarm.advocate")
    ai.add_script(table_update_json(), purpose="swarm.integrate")
    ai.add_script("judge down: SECRET-JUDGE-TEXT", fail=True, purpose="swarm.tournament")
    close(ai, 2)
    # two of three readers did not report: with most of the first round gone the run stops and says why
    with pytest.raises(R.NotEnoughReviewers):
        runner.run("u1", "sr_x", QUESTION, ["1", "2"])

    # one of three: the run goes on, and says which seat did not report
    runner, ai = runner_for(records, rows=6)
    ai.add_script(plan_json(("historian", "radiology", "labs"), rounds=1), purpose="swarm.plan")
    ai.add_script(error_page, purpose="swarm.agent.historian")
    read(ai, "radiology")
    read(ai, "labs", rec_id="2")
    ai.add_script(table_json(), purpose="swarm.integrate")
    for role, to in (("radiology", 1), ("labs", 0)):
        ai.add_script(response_json(to, "1", "the other reader"), purpose=f"swarm.respond.{role}")
    ai.add_script(advocate_json("1"), purpose="swarm.advocate")
    ai.add_script(table_update_json(), purpose="swarm.integrate")
    ai.add_script("judge down: SECRET-JUDGE-TEXT", fail=True, purpose="swarm.tournament")
    ai.add_script("judge down again: SECRET-JUDGE-TEXT", fail=True, purpose="swarm.tournament")
    close(ai, 5)
    payload = runner.run("u1", "sr_x", QUESTION, ["1", "2"])
    hist = {e["role"]: e for e in payload["roster"]}["historian"]
    assert (hist["stage"], hist["error_code"], hist["claims"]) == ("failed", "no_usable_reply", 0)
    assert hist["error"] == "This reviewer gave no usable reply, so it did not report."
    assert payload["seats_failed"] == 1 and not [c for c in payload["claims"] if c["agent"] == "historian"]
    assert not [m for m in payload["memos"] if m["role"] == "historian"]
    assert not prompts_of(ai, "swarm.respond.historian"), "a seat that did not report takes no further turn"
    later = [c for c in ai.calls[2:]]
    for call in later:   # no error text and no error page ever enters a prompt as content
        text = json.dumps(call["messages"])
        assert "SECRET" not in text and "502 Bad Gateway" not in text and "upstream connect error" not in text, call["purpose"]
    for purpose in ("swarm.referee",):
        (prompt,) = prompts_of(ai, purpose)
        assert ("Seats that DID NOT REPORT (seated, but gave no usable reply; their reading is missing from the claims "
                "below; say so plainly, name it under gaps, and never supply what such a seat might have said): "
                "historian: This reviewer gave no usable reply, so it did not report.") in prompt
        assert prompt.count("historian") == 1, "it is named once, there, and has no section anywhere in the write-up prompt"
    assert payload["tournament"]["status"] in ("no_verdict", "done")
    assert "SECRET" not in json.dumps(payload)


# ------------------------------------------------------------------ a call lost for no reason of the model's
class FlakyAI(FakeAI):
    """Raises something that is not a model error on the first `times` calls made for `purpose`."""

    def __init__(self, purpose, times):
        super().__init__()
        self._purpose, self._left = purpose, times

    def chat(self, messages, **kw):
        if kw.get("purpose") == self._purpose and self._left > 0:
            self._left -= 1
            raise RuntimeError("something around the call: SECRET-INNER-TEXT")
        return super().chat(messages, **kw)


def flaky_run(times, caplog):
    ai = FlakyAI("swarm.agent.radiology", times)
    runner = R.SwarmRunner(ai=ai, lit=FakeLit(), sources=[Source([rec(1)])], is_allowed=lambda u, s: s != "literature",
                           limits=L.Limits(parallel_chat=1, parallel_reason=1, referee_runs=1, tournament_rows=0))
    ai.add_script(plan_json(("historian", "radiology", "labs"), rounds=0), purpose="swarm.plan")
    for role in ("historian", "radiology", "labs"):
        read(ai, role)
    ai.add_script(table_json(issue=False), purpose="swarm.integrate")
    close(ai, 3)
    with caplog.at_level("ERROR", logger="balm.error"):
        payload = runner.run("u1", "sr_x", QUESTION, ["1"])
    return payload, [r.getMessage() for r in caplog.records]


def test_a_call_lost_to_something_that_is_not_a_model_error_is_logged_and_made_once_more(caplog):
    payload, logged = flaky_run(1, caplog)
    rad = {e["role"]: e for e in payload["roster"]}["radiology"]
    assert (rad["stage"], rad["claims"], rad["error"]) == ("done", 1, None) and payload["seats_failed"] == 0
    assert len(logged) == 1 and logged[0].startswith("swarm_content_read_failed lane=seat:radiology error=RuntimeError at=")
    assert "SECRET" not in logged[0], "the class and the place, never the text"


def test_a_call_lost_twice_that_way_fails_the_seat_with_a_plain_reason_and_a_trace(caplog):
    payload, logged = flaky_run(2, caplog)
    rad = {e["role"]: e for e in payload["roster"]}["radiology"]
    assert (rad["stage"], rad["error_code"], rad["error"]) == ("failed", "error", "This reviewer stopped on an unexpected problem.")
    assert [m.split(" error=")[0] for m in logged] == ["swarm_content_read_failed lane=seat:radiology",
                                                      "swarm_content_read_failed lane=seat-failed:radiology"]
    assert "SECRET" not in json.dumps(payload) + " ".join(logged)


def test_a_busy_database_is_asked_again_for_the_consents_and_never_assumed():
    import sqlite3
    answers = []

    def is_allowed(user, scope):
        answers.append(scope)
        if len(answers) <= 2:
            raise sqlite3.OperationalError("database is locked")
        return scope != "literature"

    runner = R.SwarmRunner(ai=FakeAI(), lit=FakeLit(), sources=[Source([rec(1)])], is_allowed=is_allowed)
    run = R._Run(runner, "u1", "sr_x", QUESTION, ["1"], None, None)
    run.check()   # two busy answers, then the three consents
    assert answers == ["store", "store", "store", "swarm", "ai_processing"]
    runner = R.SwarmRunner(ai=FakeAI(), lit=FakeLit(), sources=[Source([rec(1)])],
                           is_allowed=lambda u, s: (_ for _ in ()).throw(sqlite3.OperationalError("database is locked")))
    with pytest.raises(sqlite3.OperationalError):
        R._Run(runner, "u1", "sr_x", QUESTION, ["1"], None, None).check()
