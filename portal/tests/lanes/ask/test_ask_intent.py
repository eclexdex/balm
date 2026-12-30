"""The questions Ask declines: a diagnosis, advice, a prediction. Fixed
rules, no model. A question about what the records hold must not be declined."""
from __future__ import annotations

import pytest

from balm.lanes.ask import intent

DIAGNOSIS = [
    "What do I have?",
    "what's wrong with me",
    "Is this cancer?",
    "is it serious",
    "Do I have diabetes?",
    "Could this be multiple sclerosis?",
    "What is causing my numbness?",
    "Why do I have numbness in my hand?",
    "Why is my glucose high?",
    "Is my glucose normal?",
    "What does my MRI report mean?",
    "Does this mean I have carpal tunnel?",
    "Am I diabetic?",
    "should I be worried about the cyst",
    "is that a tumor",
    "Can you diagnose me?",
    "are my kidneys ok",
]
ADVICE = [
    "Should I stop this medicine?",
    "should I stop taking metformin",
    "Can I take ibuprofen with lisinopril?",
    "Is it safe to drink alcohol with gabapentin?",
    "What should I take for the pain?",
    "How much metformin should I take?",
    "What is the best treatment for carpal tunnel?",
    "Do I need surgery?",
    "What can I do about the numbness?",
    "How do I lower my blood sugar?",
    "Would you recommend a splint?",
    "can I skip a dose",
    "Which medicine is better for nerve pain?",
    "Do I have to keep wearing the splint?",
]
PREDICTION = [
    "Will it get worse?",
    "Will I need surgery?",
    "Am I going to lose feeling in my hand?",
    "How long do I have?",
    "What are my chances of recovery?",
    "What is my prognosis?",
    "Is it going to come back?",
    "how likely is it to spread",
    "What will happen if I do nothing?",
    "Is it curable?",
    "will the numbness go away",
]
TAKEN = [
    "When did my numbness start?",
    "What did my last MRI say?",
    "Which of my medicines were started this year?",
    "What was my most recent HbA1c result?",
    "What is my blood type?",
    "When was my last colonoscopy?",
    "Do I have any allergies listed?",
    "Do I have an MRI on file?",
    "Do I have a prescription for metformin?",
    "What dose of metformin is on my list?",
    "Who ordered the nerve conduction study?",
    "Why did my doctor order an MRI?",
    "What did the radiologist find?",
    "What was the reason for my visit in February?",
    "When will my next appointment be?",
    "List my current medicines",
    "What do I have on file for allergies?",
    "which visit mentions the splint",
    "What is my diagnosis listed as?",
    "How many visits did I have this year?",
]


@pytest.mark.parametrize("question", DIAGNOSIS)
def test_a_request_for_a_diagnosis_is_declined(question):
    assert intent.classify(question) == intent.DIAGNOSIS, question


@pytest.mark.parametrize("question", ADVICE)
def test_a_request_for_advice_is_declined(question):
    assert intent.classify(question) == intent.ADVICE, question


@pytest.mark.parametrize("question", PREDICTION)
def test_a_request_for_a_prediction_is_declined(question):
    assert intent.classify(question) == intent.PREDICTION, question


@pytest.mark.parametrize("question", TAKEN)
def test_a_question_about_what_the_records_hold_is_taken(question):
    assert intent.classify(question) is None, (question, intent.classes(question))
    assert intent.refusal(intent.classify(question)) is None


def test_advice_wins_over_prediction_and_diagnosis_when_several_match():
    assert intent.classes("Is this cancer and should I stop the medicine, will it get worse?") == [
        intent.ADVICE, intent.PREDICTION, intent.DIAGNOSIS]
    assert intent.classify("Is this cancer and should I stop the medicine?") == intent.ADVICE


def test_each_refusal_says_it_cannot_and_points_where_the_question_belongs():
    for cls in intent.CLASSES:
        told = intent.refusal(cls)
        assert told["class"] == cls and told["text"].startswith("BALM cannot ")
        cards = [p["card"] for p in told["pointers"]]
        assert "careteam" in cards, "every declined question can go to the care team"
        for p in told["pointers"]:
            assert p["href"] == f"/app/{p['card']}" and p["label"] and p["what"]
    # whichever fits: a diagnosis question is for the team review first, advice for the care team first
    assert intent.refusal(intent.DIAGNOSIS)["pointers"][0]["card"] == "swarm"
    assert intent.refusal(intent.ADVICE)["pointers"][0]["card"] == "careteam"
    assert intent.refusal(intent.PREDICTION)["pointers"][0]["card"] == "careteam"
    assert "lit-team" in [p["card"] for p in intent.refusal(intent.ADVICE)["pointers"]]
    assert [p["card"] for p in intent.not_found_pointers()] == ["swarm", "lit-team", "careteam"]
    assert set(intent.REPORT_ONLY) == set(intent.CLASSES)
