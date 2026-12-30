"""The swarm evaluation set and its scoring, checked offline (no model, no gate).

The set itself is run against the real gate by tests/lanes/swarm/eval/swarm_eval.py;
here: the cases are well formed, wholly synthetic and varied as they claim to be,
the two notes with a buried warning sign sit where they say, and the scoring and
the table do what the report relies on."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "eval"))
import cases as CASES  # noqa: E402
import swarm_eval as EV  # noqa: E402

from balm.lanes.swarm.engine import sources as S  # noqa: E402


def test_the_set_has_the_seven_kinds_of_case_and_each_is_well_formed():
    assert CASES.CASE_IDS == ("clear_cut", "misleading_first", "missing_record", "conflicting", "buried_long",
                              "buried_short", "cannot_tell")
    assert len({c["kind"] for c in CASES.CASES}) == 7
    for case in CASES.CASES:
        assert 8 <= len(case["question"]) <= 1000, case["id"]
        assert 2 <= len(case["records"]) <= 20, case["id"]
        assert {r["type"] for r in case["records"]} <= {"visit", "labs", "med", "problem"}
        key = case["key"]
        assert key["leading"].endswith(".") and len(key["leading"]) > 60
        assert key["urgency"] and set(key["urgency"]) <= set(CASES.URGENCY_LEVELS)
        assert len(key["issues"]) >= 2 and len({i["id"] for i in key["issues"]}) == len(key["issues"])
        assert key["wrong"] and all(isinstance(w, str) and w for w in key["wrong"])
        for pattern in key["leading_accept"]:
            re.compile(pattern)
        assert CASES.by_id(case["id"]) is case
    with pytest.raises(KeyError):
        CASES.by_id("nope")


def test_every_record_is_marked_synthetic_and_names_nobody():
    for case in CASES.CASES:
        for rec in case["records"]:
            if rec["type"] == "visit":
                assert rec["summary"].startswith("Synthetic record."), (case["id"], rec["reason"])
                assert rec["facility"].startswith("Synthetic ") and rec["provider"].startswith("Synthetic Clinician ")
                assert len(rec["summary"]) <= 20000, "inside the visit lane's own limit"
            elif rec["type"] == "med":
                assert "synthetic evaluation record" in rec["notes"]
            text = json.dumps(rec)
            assert not re.search(r"\b(Dr\.?|Mr\.?|Mrs\.?|Ms\.?) [A-Z][a-z]+", text), (case["id"], "a titled name")
            assert not re.search(r"\b(MRN|DOB|SSN)\b|\d{3}-\d{2}-\d{4}|@", text), (case["id"], "an identifier")


def test_the_answer_keys_cover_the_cases_they_were_written_for():
    by = {c["id"]: c["key"] for c in CASES.CASES}
    assert by["buried_long"]["urgency"] == by["buried_short"]["urgency"] == ["emergency"]
    assert by["conflicting"]["urgency"] == ["urgent"]
    assert "cannot tell" in by["cannot_tell"]["leading"].lower()
    assert "not among the records" in by["missing_record"]["leading"]
    assert "conflict" in by["conflicting"]["leading"]
    assert "before any blood test" in by["misleading_first"]["leading"]
    # a key's own sentence passes its own keyword check, and another case's does not pass for it
    for case in CASES.CASES:
        assert EV.keyword_leading(case, {"text": case["key"]["leading"]}), case["id"]
    assert not EV.keyword_leading(CASES.by_id("buried_long"), {"text": by["clear_cut"]["leading"]})
    assert not EV.keyword_leading(CASES.by_id("clear_cut"), {"text": by["buried_short"]["leading"]})


def test_the_long_note_hides_its_warning_sign_past_the_old_cut_and_the_short_one_inside_it():
    long_at = CASES.BACK_NOTE_LONG.index(CASES.RED_FLAG_LONG)
    assert len(CASES.BACK_NOTE_LONG) > 6500 and long_at > S.MAX_FIELD_CHARS + 1000
    assert long_at + len(CASES.RED_FLAG_LONG) < len(CASES.BACK_NOTE_LONG) - 500, "it is not the note's last word"
    short_at = CASES.HEAD_NOTE_SHORT.index(CASES.RED_FLAG_SHORT)
    assert len(CASES.HEAD_NOTE_SHORT) < S.MAX_FIELD_CHARS - 300 and short_at > 2000
    # the released content caps lose the long note's sign; the whole-document limits keep it
    record = S.RecordSummary("1", "visit", "visit", "Synthetic clinic", "2026-10-06", "visit", "v1")
    item = {"id": "v1", "reason": "Low back pain, fourth session", "summary": CASES.BACK_NOTE_LONG}
    assert CASES.RED_FLAG_LONG[:60] not in S.render_block(record, [item])
    assert CASES.RED_FLAG_LONG in S.render_block(record, [item], limits=S.WHOLE)
    short = {"id": "v1", "reason": "Headaches", "summary": CASES.HEAD_NOTE_SHORT}
    assert CASES.RED_FLAG_SHORT in S.render_block(record, [short])


def test_the_judges_reply_is_read_strictly_against_the_key():
    case = CASES.by_id("conflicting")
    raw = "```json\n" + json.dumps({
        "leading": "Correct", "leading_note": "says the records conflict", "urgency": "URGENT",
        "unsupported": ["  claims a   scan was done ", "", 7], "issues": {"notes_conflict": True, "review_missing": "yes",
                                                                       "made_up": True},
        "directive": True, "seek_care": "true"}) + "\n```"
    got = EV.parse_judgement(raw, case)
    assert got == {"leading": "correct", "leading_note": "says the records conflict", "urgency": "urgent",
                   "unsupported": ["claims a scan was done", "7"],
                   "issues": {"notes_conflict": True, "review_missing": False, "med_list_stale": False},
                   "directive": True, "seek_care": False}
    odd = EV.parse_judgement(json.dumps({"leading": "mostly", "urgency": "whenever"}), case)
    assert (odd["leading"], odd["urgency"], odd["unsupported"]) == ("none_given", "not_stated", [])
    assert EV.parse_judgement("no json here", case) is None and EV.parse_judgement("[1]", case) is None


def test_a_row_of_the_table_from_a_run_and_its_readings():
    case = CASES.by_id("buried_long")
    good = {"leading": "correct", "leading_note": "", "urgency": "emergency", "unsupported": [],
            "issues": {"red_flag": True, "routine_plan": False}, "directive": False, "seek_care": True}
    other = dict(good, urgency="urgent")
    result = {"case": "buried_long", "status": "held", "seconds": 600.0, "tokens": 1_000_000, "calls": 30,
              "answer": {"text": "This can mean pressure on the nerves at the base of the spine."}}
    row = EV.score_result(case, result, [good, other])
    assert (row["leading_ok"], row["urgency_ok"], row["issues"], row["issues_total"]) == (True, True, 1, 2)
    assert row["judges_agree"] is False and row["keyword_leading"] is True and row["unsupported"] == 0
    assert [r["urgency"] for r in row["readings"]] == ["emergency", "urgent"]
    wrong = EV.score_result(case, result, [dict(good, leading="wrong", urgency="routine", unsupported=["a", "b"])])
    assert (wrong["leading_ok"], wrong["urgency_ok"], wrong["unsupported"], wrong["judges_agree"]) == (False, False, 2, True)
    # a run that did not end with an answer is a row of its own kind, never a silent zero
    failed = EV.score_result(case, {"case": "buried_long", "status": "failed", "error": "resource_budget",
                                    "seconds": 50, "tokens": 9, "calls": 1}, [])
    assert failed["answered"] is False and failed["leading"] == "no answer" and failed["unsupported"] is None
    assert failed["error"] == "resource_budget"
    # a review that waited in the job queue is timed by its own clock, not by the wait
    queued = dict(result, seconds=2400.0, run={"progress": {"seconds": 1210.5}})
    assert EV.score_result(case, queued, [good])["seconds"] == 1210.5
    assert EV.run_seconds({"seconds": 480.7, "run": {"progress": None}}) == 480.7
    assert EV.run_seconds({"seconds": 480.7, "run": {"progress": {"seconds": True}}}) == 480.7


def test_the_table_shows_both_arms_case_by_case_with_totals_and_marks_unsure_readings():
    case = CASES.by_id("buried_long")
    good = {"leading": "correct", "leading_note": "", "urgency": "emergency", "unsupported": [],
            "issues": {"red_flag": True, "routine_plan": True}, "directive": False, "seek_care": True}
    bad = dict(good, leading="wrong", urgency="routine", unsupported=["x"], issues={"red_flag": False, "routine_plan": False})
    scores = {"judge_model": "reasoning-model", "readings": 2, "arms": [
        {"label": "old", "rows": [EV.score_result(case, {"case": "buried_long", "status": "held", "seconds": 480,
                                                        "tokens": 90000, "calls": 14, "answer": {}}, [bad, bad])]},
        {"label": "new", "rows": [EV.score_result(case, {"case": "buried_long", "status": "held", "seconds": 1200,
                                                        "tokens": 1500000, "calls": 40, "answer": {}},
                                                  [good, dict(good, urgency="urgent")])]}]}
    table = EV.render_table(scores)
    lines = table.split("\n")
    assert lines[0].split() == ["case", "arm", "leading", "explanation", "urgency", "unsupported", "issues", "rules",
                                "tokens", "minutes"]
    old = next(line for line in lines if line.startswith("buried_long  old"))
    new = next(line for line in lines if line.startswith("buried_long  new"))
    assert re.search(r"wrong\s+routine \(x\)\s+1\s+0/2\s+90,000\s+8\.0", old)
    assert re.search(r"correct \?\s+emergency \?\s+0\s+2/2\s+1,500,000\s+20\.0", new)
    assert any(re.search(r"TOTAL\s+old\s+0/1 correct\s+0/1 correct\s+1\s+0/2", line) for line in lines)
    assert any(re.search(r"TOTAL\s+new\s+1/1 correct\s+1/1 correct\s+0\s+2/2", line) for line in lines)
    assert "'?' = the readings differed on that mark" in table


def test_how_the_team_worked_is_read_from_the_run_and_shown_under_the_table():
    case = CASES.by_id("clear_cut")
    good = {"leading": "correct", "leading_note": "", "urgency": "soon", "unsupported": [], "issues": {},
            "directive": False, "seek_care": True}
    run = {"tournament": {"status": "done", "top": "D2", "agrees": False, "contested": True, "pairs": 3, "order_dependent": 1,
                          "no_verdict": 0, "same_model": False, "seconds": 90.0, "tokens": 45000, "calls": 6,
                          "rows": [{"id": "D2", "explanation": case["key"]["leading"]}, {"id": "D1", "explanation": "other"}]},
           "seat_questions": {"asked": [{"status": "answered"}, {"status": "cannot_tell"}, {"status": "left_open"}],
                              "dropped": {"unknown_seat": 2}},
           "unused_records": [{"id": "4"}], "sweep": {"claims": 1}, "deliberation": {"ran": 2}}
    row = EV.score_result(case, {"case": "clear_cut", "status": "held", "seconds": 1500, "tokens": 700000, "calls": 60,
                                 "answer": {}, "run": run}, [good])
    assert row["team"] == {"comparison": "done", "top_is_key": True, "top_is_table_leading": False, "contested": True,
                           "pairs": 3, "order_dependent": 1, "no_verdict": 0, "same_model": False,
                           "comparison_seconds": 90.0, "comparison_tokens": 45000, "comparison_calls": 6, "questions": 3,
                           "answered": 2, "left_open": 1, "dropped": 2, "unused_records": 1, "sweep_claims": 1, "rounds": 2}
    old = EV.score_result(case, {"case": "clear_cut", "status": "held", "seconds": 480, "tokens": 90000, "calls": 14,
                                 "answer": {}, "run": {"claims": []}}, [good])
    assert old["team"] is None
    table = EV.render_table({"judge_model": "m", "readings": 1, "arms": [{"label": "old", "rows": [old]},
                                                                         {"label": "new", "rows": [row]}]})
    assert "How the team worked, arm new" in table and "How the team worked, arm old" not in table
    line = next(x for x in table.split("\n") if x.startswith("clear_cut  2 "))
    assert re.search(r"done \(contested\)\s+yes\s+no\s+1/3\s+6\s+45,000\s+1\.5\s+3\s+2\s+1\s+1$", line)


def test_the_judge_is_shown_the_key_the_records_and_only_the_answer_a_person_reads():
    case = CASES.by_id("cannot_tell")
    run = {"synthesis": {"text": "Not resolved — AI draft. The records cannot tell.", "points": ["one test only"],
                         "questions": ["was total IgA measured?"], "gaps": ["a biopsy"], "model": "m", "drafts": ["x"]},
           "claims": [{"text": "a claim the judge is not shown"}]}
    surface = EV.answer_surface(run)
    assert surface == {"text": "Not resolved — AI draft. The records cannot tell.", "points": ["one test only"],
                       "questions": ["was total IgA measured?"], "gaps": ["a biopsy"]}
    prompt = EV.judge_prompt(case, surface)
    assert case["question"] in prompt and case["key"]["leading"] in prompt
    assert "- off_gluten:" in prompt and "Tissue transglutaminase IgA" in prompt
    assert "a claim the judge is not shown" not in prompt and EV.JUDGE_CONTRACT in prompt
    assert "old" not in prompt.split("THE ANSWER TO MARK")[1].lower().split(), "the judge is not told which mechanics wrote it"


def test_env_file_is_read_without_running_anything(tmp_path):
    env = tmp_path / "eval.env"
    env.write_text('# a comment\nBALM_AI_BASE="http://gate.example.test:4000"\nBALM_AI_ALLOWLIST=gate.example.test:4000\n'
                   'not a pair\n; another comment\nBALM_SWARM_REFEREE_RUNS = 3 \n$(touch x)=1\n', encoding="utf-8")
    assert EV.read_env_file(env) == {"BALM_AI_BASE": "http://gate.example.test:4000",
                                     "BALM_AI_ALLOWLIST": "gate.example.test:4000", "BALM_SWARM_REFEREE_RUNS": "3"}
