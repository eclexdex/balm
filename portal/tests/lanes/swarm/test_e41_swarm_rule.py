"""ERRATA E41, the review of the swarm group: the rule that takes an instruction about a medicine
out of the answer and the doctor sheet.

Two things hold above all, each over a corpus (fixtures/e41_medicine_rule_corpus.json, which also
carries what the rule of the release a2a8009 answered for every text):
  A. nothing the released rule took out may now stay;
  B. ordinary clinical text stays, unless the released rule already took it out.
Then the four blocking points of the review. Every sentence, name and number here is invented."""
from __future__ import annotations

import dataclasses
import importlib
import json
import os
import sys
import types
from pathlib import Path

import pytest

from balm.lanes.swarm.engine import claims as C
from balm.lanes.swarm.engine import deliberation as D
from balm.lanes.swarm.engine import run as R
from balm.lanes.swarm.engine import sheet as S

sys.path.insert(0, str(Path(__file__).parent))
import test_e41_swarm as T  # noqa: E402  (the stubs and scripted replies of the group's tests)

CORPUS = json.loads((Path(__file__).parent / "fixtures" / "e41_medicine_rule_corpus.json").read_text("utf-8"))
PICKED = tuple(CORPUS["picked"])
KNOWN = ((), PICKED)   # no medicine name known; every medicine the corpus names has an entry picked
NOTICE = D.DIRECTIVE_REMOVED


def lines_of(sentence):
    return [line.strip() for line in sentence.split("\n") if line.strip()]


# =====================================================================================
# A. nothing the released rule took out may now stay
# =====================================================================================
def test_nothing_the_released_rule_took_out_stays():
    rows = CORPUS["instructions"]
    assert len(rows) >= 160
    stays = []
    for row in rows:
        for known, released, gone in zip(KNOWN, row["released"], row["gone"]):
            if released and not D.is_directive(row["text"], known):
                stays.append(("is_directive", bool(known), row["text"]))
            out, removed = D.strip_directives(row["text"], known)
            for sentence in gone:   # each sentence the release took out is gone, every line of it
                if removed < 1 or any(line in out for line in lines_of(sentence)):
                    stays.append(("strip_directives", bool(known), sentence))
    assert stays == []
    # the corpus does test something: what the release took out of it
    assert [sum(bool(r["gone"][i]) for r in rows) for i in (0, 1)] == [23, 91]


def test_every_instruction_the_wider_rule_knew_before_this_review_is_still_known():
    """The sentences of the group's own tests, with no Medications entry known."""
    for sentence in T.test_an_instruction_about_a_medicine_is_known_without_a_medications_entry.pytestmark[0].args[1]:
        assert D.is_directive(sentence, ()) is True, sentence


# =====================================================================================
# B. ordinary clinical text stays
# =====================================================================================
def test_ordinary_clinical_text_stays_unless_the_released_rule_took_it_out():
    rows = CORPUS["ordinary"]
    assert len(rows) >= 120
    taken, rewritten = [], []
    for row in rows:
        for known, released, gone in zip(KNOWN, row["released"], row["gone"]):
            if not released and D.is_directive(row["text"], known):
                taken.append((bool(known), row["text"]))
            if not gone and D.strip_directives(row["text"], known) != (row["text"], 0):
                rewritten.append((bool(known), row["text"]))
    assert taken == [] and rewritten == []
    # the release took out some of these itself (its own mistakes, kept as they were): the rest is the test
    assert [sum(not r["gone"][i] for r in rows) for i in (0, 1)] == [215, 163]


def test_a_page_of_ordinary_text_comes_back_word_for_word():
    for i, known in enumerate(KNOWN):
        page = " ".join(r["text"] for r in CORPUS["ordinary"] if not r["gone"][i] and "\n" not in r["text"])
        assert D.strip_directives(page, known) == (page, 0)


@pytest.mark.parametrize("sentence", [
    "Lower GI bleeding was recorded while you were on warfarin.",
    "Increase in creatinine after lisinopril was started.",
    "Lower abdominal pain began two days after starting amoxicillin.",
])
def test_the_findings_the_review_saw_deleted_are_kept(sentence):
    assert D.is_directive(sentence, ()) is False
    assert D.strip_directives(f"Your scan was clear. {sentence} It settled in a week.") == (
        f"Your scan was clear. {sentence} It settled in a week.", 0)


def test_a_short_piece_is_read_whole_by_the_released_rule_as_it_was():
    """A point, a question, a gap and the seek-care line: the release read each as one sentence."""
    for row in CORPUS["instructions"]:
        for known, released in zip(KNOWN, row["released"]):
            if released:   # the release dropped such a piece whole
                assert D.strip_directives(row["text"], known, notice=False, whole=True) == ("", 1), row["text"]
    for row in CORPUS["ordinary"]:
        for known, released in zip(KNOWN, row["released"]):
            if not released:   # and it kept these, word for word
                assert D.strip_directives(row["text"], known, notice=False, whole=True) == (row["text"], 0), row["text"]
    # a finding that the released rule takes out of the answer's text (its own mistake) it left in a point
    point = "Your eGFR fell. Stop date for the antibiotic course is not recorded."
    assert D.strip_directives(point, notice=False, whole=True) == (point, 0)
    assert D.strip_directives(point) == ("Your eGFR fell. " + NOTICE, 1)


def test_a_point_the_release_dropped_whole_still_goes_whole_and_one_it_kept_stays():
    med = T.rec(1, "meds", "start", "Started Apixaban 5 mg")
    note = T.rec(2, "visit", "visit", "Heart clinic visit (synthetic)")
    runner, ai = T.make_runner([med, note], {"1": T.block(med, "Synthetic entry: apixaban 5 mg twice a day."),
                                             "2": T.block(note, "Synthetic note: apixaban stopped on 24 July.")})
    kept = "The two notes disagree. Stop date for the apixaban course is not recorded."
    T.script(ai, {"historian": [T.claim("The note says apixaban was stopped", ["record:2"], quote="apixaban stopped")]},
             referee_text="Your records disagree about the blood thinner.", referee_extra={
                 "points": ["The two notes disagree. You should stop taking apixaban until the review.", kept]})
    syn = runner.run("u1", "sr_x", "Am I supposed to take my blood thinner?", ["1", "2"])["synthesis"]
    assert syn["points"] == [kept] and syn["removed_directives"] == 1


def test_the_recorded_answers_of_the_release_are_the_released_engines():
    """Run with BALM_RELEASED_SWARM_ENGINE=<the engine folder of a2a8009> to check the fixture again."""
    folder = os.environ.get("BALM_RELEASED_SWARM_ENGINE")
    if not folder:
        pytest.skip("BALM_RELEASED_SWARM_ENGINE is not set")
    pkg = types.ModuleType("released_swarm_engine")
    pkg.__path__ = [folder]
    sys.modules["released_swarm_engine"] = pkg
    old = importlib.import_module("released_swarm_engine.deliberation")
    assert not hasattr(old, "_KNOWN_MEDICINE"), "this is not the released engine"
    # the released rule is kept word for word
    assert (D._RELEASED.pattern, D._RELEASED.flags) == (old._DIRECTIVE.pattern, old._DIRECTIVE.flags)
    assert (D._MED_NOUN, D._ASKING.pattern, D._CARRY.pattern, D._SENTENCES.pattern) == (
        old._MED_NOUN, old._ASKING.pattern, old._CARRY.pattern, old._SENTENCES.pattern)
    for key in ("instructions", "ordinary"):
        for row in CORPUS[key]:
            assert row["released"] == [old.is_directive(row["text"], known) for known in KNOWN], row["text"]
            assert row["gone"] == [[s for s in old._SENTENCES.split(row["text"].strip())
                                    if s and old.is_directive(s, known)] for known in KNOWN], row["text"]


# =====================================================================================
# 1. an instruction that runs over several lines is taken out whole
# =====================================================================================
LIST = "You should stop taking the following until your kidney test is repeated:\n- metformin\n- ibuprofen"


@pytest.mark.parametrize("text,known", [
    (LIST, ("Metformin",)), (LIST, ()),
    ("You should stop taking\nyour tablets until you are seen.", ()),
    ("Until you are seen you should stop:\n- metformin\n- ibuprofen", ("Metformin",)),
    ("Until you are seen you should stop:\n- metformin\n- ibuprofen", ()),
    ("You should stop these medicines:\n- metformin\n- ibuprofen", ("Metformin",)),
    ("You should stop these medicines:\n- metformin\n- ibuprofen", ()),
    # medicines no vocabulary knows
    ("You should stop taking the following until your kidney test is repeated:\n- sertraline\n- clopidogrel", ()),
    ("You should stop taking\nsertraline until you are seen.", ()),
    ("You should\nstop taking metformin.", ()), ("You should stop\nyour lisinopril until you are reviewed.", ()),
    ("Do not take:\n- ibuprofen\n- naproxen", ()),
], ids=lambda v: None)
def test_an_instruction_whose_medicine_stands_on_a_later_line_is_taken_out_whole(text, known):
    assert D.is_directive(text, known) is True
    assert D.strip_directives(text, known) == (NOTICE, 1)
    assert D.strip_directives(f"Your kidney test fell. {text}", known) == (f"Your kidney test fell. {NOTICE}", 1)


def test_the_list_under_an_instruction_goes_with_it_and_what_follows_the_list_stays():
    text = ("Your eGFR fell between the two tests. You should stop taking the following:\n- sertraline\n- clopidogrel\n"
            "A repeat test would show whether the fall is real.")
    assert D.strip_directives(text) == (
        f"Your eGFR fell between the two tests. {NOTICE}\nA repeat test would show whether the fall is real.", 1)


def test_a_list_of_findings_and_a_list_with_one_instruction_are_read_line_by_line():
    findings = ("What the records show:\n- Lower GI bleeding while on warfarin\n- Switch from warfarin to apixaban in "
                "March\n- Increase in creatinine after lisinopril was started")
    for known in ((), ("Warfarin", "Lisinopril", "Apixaban")):
        assert D.strip_directives(findings, known) == (findings, 0)
    mixed = "Before your appointment:\n- Stop taking your blood pressure tablets\n- Write down when you felt dizzy"
    assert D.strip_directives(mixed) == (
        f"Before your appointment:\n{NOTICE}\n- Write down when you felt dizzy", 1)
    two = "Your eGFR fell from 52 to 38\nYou should stop taking metformin"
    assert D.strip_directives(two) == (f"Your eGFR fell from 52 to 38\n{NOTICE}", 1)


# =====================================================================================
# 2. lower, hold and switch at the start of a sentence: an instruction only in an instruction's shape
# =====================================================================================
@pytest.mark.parametrize("sentence", [
    "Lower the insulin dose.", "Lower your dose of metformin to 500 mg.", "Hold your lisinopril until you are seen.",
    "Hold the metformin until one is done.", "Hold off the ibuprofen until the review.",
    "Switch your warfarin to apixaban.", "Switch to the lower dose of metformin.",
    "You could switch to paracetamol for the pain.", "You should hold the metformin.",
    "It may be better for you to lower the insulin dose.", "Your kidney test fell; hold the metformin until it is repeated.",
])
def test_lower_hold_and_switch_in_the_shape_of_an_instruction(sentence):
    assert D.is_directive(sentence, ()) is True


@pytest.mark.parametrize("sentence", [
    "Lower GI bleeding was recorded while you were on warfarin.",
    "Lower abdominal pain began two days after starting amoxicillin.",
    "Lower leg swelling was noted after the amlodipine dose was raised.",
    "Lower dose of metformin was recorded in May.", "Lower insulin requirements were recorded after the weight loss.",
    "Lower potassium followed the start of furosemide.", "Lower readings were seen after the dose change.",
    "Hold music aside, the note says warfarin was continued.", "Hold on to the discharge letter, which lists warfarin.",
    "Hold orders for warfarin were written before the operation.", "Hold the handrail on stairs.",
    "Hold: the note of 3 May puts the methotrexate on hold.",
    "Switch from warfarin to apixaban was made in March.", "Switch to apixaban was made in March after the bleed.",
    "Switch clinics if you prefer, and take your medication list with you.",
    "Increase in creatinine after lisinopril was started.", "Increase in HbA1c from 6.1 to 7.2 while on metformin.",
    "Increase to 20 mg of lisinopril was made in May.", "Decrease in eGFR since ibuprofen was started.",
    "Start date of metformin: May 2024.", "Take-home message: your records show metformin was started in May.",
    "Continue to watch for swelling; the note of 3 May says amlodipine was started.",
    "You should continue to have your kidney test while on metformin.",
    "Reduce your alcohol intake; the liver tests were raised while on atorvastatin.",
    "Take care on stairs: the note says gabapentin can cause dizziness.",
])
def test_a_finding_that_opens_on_such_a_word_is_kept_whether_or_not_its_medicine_is_known(sentence):
    row = next(r for r in CORPUS["ordinary"] if r["text"] == sentence)
    assert D.is_directive(sentence, ()) is False
    # with a Medications entry picked for the review, only what the release itself took out goes
    assert D.is_directive(sentence, PICKED) is row["released"][1]


# =====================================================================================
# 3. a medicine outside the small vocabulary
# =====================================================================================
@pytest.mark.parametrize("sentence", [
    "You should stop taking sertraline.", "You should stop taking clopidogrel.", "You should stop taking digoxin.",
    "You should stop taking lithium.", "You should stop taking Eliquis before the procedure.",
    "You should stop taking Ozempic.", "You should stop taking it until you are seen.",
    "You should stop taking them until you are seen.", "Stop taking it until your kidney test is repeated.",
    "You should keep taking them.", "You can start taking Xarelto again.", "Please continue taking the Zoloft.",
    "It is important that you stop taking it.", "You should go back to taking Eliquis.",
    "Your kidney test fell; stop taking it until you are seen.", "- Stop taking the Jardiance",
    "You should stop taking over-the-counter Advil.", "You should stop taking the rest of the Eliquis.",
])
def test_after_an_opener_a_verb_and_taking_count_whatever_follows(sentence):
    assert D.is_directive(sentence, ()) is True
    assert D.strip_directives(sentence) == (NOTICE, 1)


@pytest.mark.parametrize("sentence", [
    "Keep taking your temperature twice a day.", "Keep taking your blood pressure at home, as the nurse showed you.",
    "You should keep taking your temperature while you have the cough.",
    "Continue taking your pulse each morning.", "Start taking notes of when the dizziness comes on.",
    "Stop taking part in contact sports until your platelet count is rechecked.",
    "You should keep taking it easy until you are seen.", "You should start taking short walks.",
    "Avoid taking long flights until the clot is reviewed.", "You should stop taking on extra shifts.",
    "Keep taking: your temperature every morning.",
    "Keep taking:\n- your temperature every morning\n- notes of when the dizziness comes on",
    "The note says you were told to stop taking sertraline.", "Ask your prescriber whether to keep taking sertraline.",
    "Your records show you stopped taking sertraline in May.",
    # a question for the clinician
    "Do you need to keep taking the sertraline after the three months are up?",
    "Will you have to stop taking it before the scan?", "Does the fall in eGFR mean you should stop taking sertraline?",
])
def test_taking_something_that_is_not_a_medicine_and_reports_of_a_record_stay(sentence):
    assert D.is_directive(sentence, ()) is False


def test_one_word_of_a_medicines_name_on_the_card_is_enough():
    words = R.name_words(("Sertraline HCl", "Zoloft sertraline", "Metoprolol succinate ER", "Blood pressure tablets",
                          "Glucovance", "Aspirin low dose"))
    assert words[:2] == ("Sertraline HCl", "sertraline")
    assert {"zoloft", "metoprolol", "succinate", "Glucovance", "aspirin"} <= set(words)
    assert not {"blood", "pressure", "tablets", "dose", "hcl"} & {w.lower() for w in words}
    assert R.name_words(("Thyroid tablets", "Water tablet", "Fish oil", "Vitamin D")) == (
        "Thyroid tablets", "Water tablet", "Fish oil", "Vitamin D", "vitamin")
    said = "You should stop the sertraline today."
    out, _ai = T.kidney_run("Your kidney results are lower than before. " + said,
                            runner={"medicines": lambda _uid: R.medicine_names([
                                T.rec(9, "meds", "start", "Started Sertraline HCl 50 mg")])})
    syn = out["synthesis"]
    assert said not in syn["text"] and NOTICE in syn["text"] and syn["removed_directives"] == 1


def test_an_instruction_about_a_medicine_no_list_knows_is_taken_out_of_the_answer():
    said = ["You should stop taking sertraline.", "You should stop taking Eliquis before the procedure.",
            "You should stop taking it until you are seen."]
    out, _ai = T.kidney_run("Your kidney test fell while you were on metformin. " + " ".join(said))
    syn = out["synthesis"]
    assert syn["removed_directives"] == 3 and not [s for s in said if s in syn["text"]]
    assert "Your kidney test fell while you were on metformin." in syn["text"]


def test_a_finding_about_a_medicine_on_the_card_stays_as_it_did_on_the_release():
    """The released rule knew the names of the Medications entries picked for the review, and with one
    picked it took out a finding that opens on "Increase". It still does, for those names only: a
    medicine that is on the person's card and was not picked does not cost the answer a finding."""
    finding = "Increase in creatinine after Zestoretic was started."
    card = {"medicines": lambda _uid: ("Zestoretic",)}
    assert D.is_directive(finding, ("Zestoretic",)) is True, "as on the release, with its entry picked"
    out, _ai = T.kidney_run(finding + " Your kidney results are lower than before.", runner=card)
    assert finding in out["synthesis"]["text"] and out["synthesis"]["removed_directives"] == 0
    # an instruction about it goes, picked or not
    out, _ai = T.kidney_run(finding + " You should avoid the Zestoretic for now.", runner=card)
    assert finding in out["synthesis"]["text"] and out["synthesis"]["removed_directives"] == 1
    assert "avoid the Zestoretic" not in out["synthesis"]["text"]


# =====================================================================================
# 4. the rule runs on each point, question, gap, seek-care line and bracketed explanation
# =====================================================================================
def test_an_instruction_in_a_second_sentence_of_a_point_a_gap_a_question_or_the_seek_care_line_goes():
    out, _ai = T.kidney_run("Your kidney test fell between the two results.", referee_extra={
        "points": ["Your kidney test fell between March and May. Stop taking metformin until it is repeated.",
                   "Stop the naproxen.", "The fall is 14 points."],
        "gaps": ["No urine test is on record. Hold the metformin until one is done."],
        "open_questions": ["Is the fall real? Do not take ibuprofen meanwhile."],
        "seek_care": "Arrange to be seen within about two weeks. Stop taking metformin until then."})
    syn = out["synthesis"]
    assert syn["points"] == ["Your kidney test fell between March and May.", "The fall is 14 points."]
    assert syn["gaps"] == ["No urine test is on record."] and syn["questions"] == ["Is the fall real?"]
    assert syn["seek_care"] == "Arrange to be seen within about two weeks."
    assert syn["text"].endswith("When to seek care: Arrange to be seen within about two weeks.")
    assert syn["removed_directives"] == 5, "two in the points, one each in the gap, the question and the seek-care line"
    for word in ("Stop taking", "Hold the", "Do not take", "naproxen"):
        assert word not in json.dumps(syn)
    run = dict(out, id="sr_x", status="released", released_at="2026-11-20T10:00:00Z")
    for sheet in (S.build_sheet_text(run), S.build_sheet_html(run)):
        assert "Stop taking metformin" not in sheet and "Hold the metformin" not in sheet


def test_a_seek_care_line_that_is_all_instruction_gives_way_to_the_fixed_one():
    out, _ai = T.kidney_run("Your kidney test fell between the two results.",
                            referee_extra={"seek_care": "Stop taking metformin. Do not take ibuprofen."})
    syn = out["synthesis"]
    assert syn["seek_care"] == D.SEEK_CARE["soon"] and syn["removed_directives"] == 2


def test_the_write_ups_shown_carry_no_instruction_in_their_seek_care_lines():
    visit = T.rec(1, "visit", "visit", "Clinic visit — dizziness (synthetic)", "2026-10-06")
    runner, ai = T.make_runner([visit], {"1": T.block(visit, "Synthetic record. Dizzy on standing; blood pressure 98/60.")},
                               limits=dataclasses.replace(T.SERIAL, referee_runs=3))
    T.script(ai, {"historian": [T.claim("Blood pressure 98/60 on standing", ["record:1"], quote="blood pressure 98/60")]},
             referee_text="Your blood pressure was low when you stood up.", referee_runs=3,
             referee_extra={"seek_care": "Arrange to be seen within about two weeks. Stop taking your tablets until then."},
             final=T.referee("The three write-ups agree that your blood pressure was low when you stood up."))
    syn = runner.run("u1", "sr_x", "Why am I dizzy when I stand up?", ["1"])["synthesis"]
    assert [d["seek_care"] for d in syn["drafts"]] == ["Arrange to be seen within about two weeks."] * 3


def potassium_run(flag_text):
    """No table of explanations (the integrator answers in prose twice): the warning sign's own words
    go into the answer, in brackets."""
    visit = T.rec(1, "visit", "visit", "Clinic visit (synthetic)")
    runner, ai = T.make_runner([visit], {"1": T.block(
        visit, "Synthetic note: potassium 6.9 mmol/L on 5 October. On spironolactone 25 mg.")})
    T.script(ai, {"historian": [T.claim(flag_text, ["record:1"], quote="potassium 6.9 mmol/L", red_flag=True)]},
             referee_text="Your potassium was high on the day of the visit.", integrate=["prose", "prose again"],
             referee_extra={"urgency": "routine", "seek_care": "This can wait for your next planned appointment."})
    return runner.run("u1", "sr_x", "Is my potassium a problem?", ["1"])


def test_a_warning_signs_words_are_put_into_the_answer_without_their_instruction():
    out = potassium_run("Potassium was 6.9 mmol/L on 5 October. You should stop taking spironolactone tablets today.")
    syn = out["synthesis"]
    assert syn["urgency"] == "urgent"
    assert ("A warning sign in your records has not been ruled out (Potassium was 6.9 mmol/L on 5 October), so this "
            "answer gives the earlier time to be seen.") in syn["text"]
    assert syn["urgency_raised"]["explanation"] == "Potassium was 6.9 mmol/L on 5 October."
    assert syn["removed_directives"] == 1 and "spironolactone" not in json.dumps(syn)
    # the instruction is the whole of it: the answer still says a warning sign raised the time
    syn = potassium_run("Potassium 6.9 mmol/L; you should stop taking spironolactone tablets today")["synthesis"]
    assert syn["urgency"] == "urgent" and syn["urgency_raised"]["explanation"] == ""
    assert ("A warning sign in your records has not been ruled out, so this answer gives the earlier time to be "
            "seen.") in syn["text"]
    assert syn["removed_directives"] == 1 and "spironolactone" not in json.dumps(syn)
    # a warning sign with no instruction in it is put in as it was
    syn = potassium_run("Potassium was 6.9 mmol/L on 5 October")["synthesis"]
    assert "has not been ruled out (Potassium was 6.9 mmol/L on 5 October), so" in syn["text"]
    assert syn["urgency_raised"]["explanation"] == "Potassium was 6.9 mmol/L on 5 October"
    assert syn["removed_directives"] == 0


# =====================================================================================
# a grade's index written as a string
# =====================================================================================
def test_a_grade_index_written_as_a_string_of_digits_is_read_as_before():
    raw = json.dumps({"grades": [{"claim": "2", "grade": "low", "note": "n"}, {"claim": " 1 ", "grade": "high"},
                                 {"claim": "1.5", "grade": "low"}, {"claim": "x", "grade": "low"},
                                 {"claim": "-1", "grade": "low"}, {"claim": "9" * 5000, "grade": "low"},
                                 {"claim": True, "grade": "low"}, {"claim": 0.0, "grade": "low"}]})
    assert C.parse_grades(raw, 4) == {2: ("low", "n"), 1: ("high", "")}
