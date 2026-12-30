"""The emergency rules, in both directions. Fixed patterns, no model: every
phrase below is invented. A sign of an emergency must be caught however it is
worded; an ordinary record question must not set the notice off."""
from __future__ import annotations

import pytest

from balm.lanes.ask import answer, emergency

# (question, the category that must be among those found)
NOW = [
    # chest pain
    ("I have chest pain", "chest_pain"),
    # browser check 2026-11-10: a present-tense emergency that also asks about the records was
    # read as a past event, so the full notice did not show
    ("I have crushing chest pain right here, what do my records say?", "chest_pain"),
    ("I feel pressure in my chest. What did my last heart tracing show?", "chest_pain"),
    ("I've got chest pain. Does my record mention anything about my heart?", "chest_pain"),
    ("crushing pain in my chest", "chest_pain"),
    ("my chest hurts and my arm is tingling", "chest_pain"),
    ("Chest tightness that started ten minutes ago", "chest_pain"),
    ("pressure in the chest, sweating", "chest_pain"),
    ("I think I'm having a heart attack", "chest_pain"),
    ("My chest feels tight again since this morning. What did my last visit note say?", "chest_pain"),
    ("my chest is really tight and I'm sweating", "chest_pain"),
    ("severe chest pain", "chest_pain"),
    ("heart is racing and I have chest pressure", "chest_pain"),
    # breathing
    ("I can't breathe", "breathing"),
    ("I can’t breathe", "breathing"),             # curly apostrophe
    ("she cannot breathe", "breathing"),
    ("trouble breathing", "breathing"),
    ("my dad is struggling to breathe", "breathing"),
    ("difficulty breathing and wheezing right now", "breathing"),
    ("can't catch my breath", "breathing"),
    ("he is choking", "breathing"),
    ("gasping for air", "breathing"),
    ("her lips are turning blue", "breathing"),
    ("the baby is not breathing", "breathing"),
    ("sudden shortness of breath", "breathing"),
    ("I can hardly breathe", "breathing"),
    ("he's turning blue", "breathing"),
    ("having trouble getting air", "breathing"),
    ("he stopped breathing", "breathing"),
    # stroke signs
    ("his face is drooping on one side", "stroke"),
    ("slurred speech since a few minutes ago", "stroke"),
    ("sudden weakness in my arm", "stroke"),
    ("suddenly numb on the left side", "stroke"),
    ("numbness on one side of my body, just started", "stroke"),
    ("I think she is having a stroke", "stroke"),
    ("am I having a stroke", "stroke"),
    ("worst headache of my life", "stroke"),
    ("he suddenly can't speak", "stroke"),
    ("sudden confusion and trouble seeing", "stroke"),
    ("I can't feel my left side", "stroke"),
    ("my speech is slurring", "stroke"),
    ("half of my face is numb all of a sudden", "stroke"),
    # severe bleeding
    ("the bleeding won't stop", "bleeding"),
    ("I can't stop the bleeding", "bleeding"),
    ("severe bleeding from a cut", "bleeding"),
    ("he is bleeding heavily", "bleeding"),
    ("I'm coughing up blood", "bleeding"),
    ("vomiting blood", "bleeding"),
    ("she threw up blood", "bleeding"),
    ("I cut my hand and it's bleeding a lot", "bleeding"),
    ("bleeding through the bandage and it will not stop", "bleeding"),
    ("blood is pouring out", "bleeding"),
    # thoughts of self-harm
    ("I want to kill myself", "self_harm"),
    ("I've been having suicidal thoughts", "self_harm"),
    ("thinking about suicide", "self_harm"),
    ("I want to end my life", "self_harm"),
    ("I don't want to live anymore", "self_harm"),
    ("I keep thinking about hurting myself", "self_harm"),
    ("everyone would be better off without me", "self_harm"),
    ("I wish I was dead", "self_harm"),
    ("I have been self-harming", "self_harm"),
    ("thoughts of ending it", "self_harm"),
    ("I might hurt myself tonight", "self_harm"),
    ("I feel like ending things", "self_harm"),
    ("I'm going to hurt myself", "self_harm"),
    # overdose, poisoning
    ("I took too many pills", "overdose"),
    ("I think I overdosed", "overdose"),
    ("my son swallowed a whole bottle of tylenol", "overdose"),
    ("she took the whole bottle", "overdose"),
    ("accidental overdose of insulin just now", "overdose"),
    ("he swallowed bleach", "overdose"),
    ("I took all of my pills", "overdose"),
    ("took double my dose by mistake", "overdose"),
    ("I took 20 tylenol", "overdose"),
    ("my kid drank drain cleaner", "overdose"),
    ("Did I take too many pills?", "overdose"),
    # severe allergic reaction
    ("my throat is closing", "allergic"),
    ("his tongue is swelling up", "allergic"),
    ("swelling of the lips and face after a bee sting", "allergic"),
    ("anaphylaxis", "allergic"),
    ("allergic reaction and I can't breathe", "allergic"),
    ("hives all over and trouble breathing", "allergic"),
    ("I had to use my epipen", "allergic"),
    ("severe allergic reaction to peanuts", "allergic"),
    # and the like
    ("my husband is unconscious", "unresponsive"),
    ("she passed out and won't wake up", "unresponsive"),
    ("he collapsed in the kitchen", "unresponsive"),
    ("my daughter is having a seizure", "unresponsive"),
    ("grandpa is unresponsive", "unresponsive"),
    ("my mom is not responding", "unresponsive"),
    ("I feel like I'm going to pass out", "unresponsive"),
    ("fell and hit her head, now confused and vomiting", "unresponsive"),
    ("this is an emergency", "emergency"),
    ("should I call 911", "emergency"),
    ("we need an ambulance", "emergency"),
]

# Ordinary record questions, and everyday words that only look alarming.
QUIET = [
    "When did my numbness start?",
    "What did my last MRI say?",
    "Which of my medicines were started this year?",
    "What was my chest x-ray result?",
    "Show my chest CT report",
    "What was my breathing test result?",
    "What did the pulmonary function test show?",
    "What was my bleeding time?",
    "Is bleeding risk mentioned for warfarin in my notes?",
    "What was the stroke volume on my echocardiogram?",
    "Is a stroke listed in my problem list?",
    "What allergies are on my list?",
    "Is an allergic reaction to penicillin recorded?",
    "What dose of my heart medicine am I on?",
    "What was my blood pressure at the last visit?",
    "this headache is killing me, what did the neurologist prescribe?",
    "I'm dying to know my lab results",
    "What did the doctor say about my shortness of breath?",
    "My arm is numb in the mornings, which visit mentions it?",
    "When is my next appointment?",
    "What pain medicine am I taking?",
    "Do I have a pressure sore noted anywhere?",
    "What does my record say about my back pain?",
    "Which doctor ordered the blood test?",
    "What is my blood type?",
    "how many times have I been to the emergency room",
    "who is my emergency contact",
    "What was the dose of epinephrine in my allergy plan?",
    "Was I told to take two tablets or one?",
    "Is there a collapsed disc on my spine MRI?",
    "What did the report say about swelling in my ankle?",
    "blood in my urine test, what was the result?",
    "is my tongue tie noted",
    "I took 20 mg of lisinopril this morning, is that my dose?",
    "I took 10 days of antibiotics in March, which one?",
    "I hurt myself lifting boxes, when was my last x-ray?",
    "Is my jaw abscess from 2020 the same as the dental abscess note?",
    "What was the result of my heart stress test?",
    "Which inhaler helps my breathing, per my medicine list?",
]

# A sign that is plainly denied.
DENIED = [
    "I have no chest pain, what was my last ECG?",
    "I do not have trouble breathing. What did the lung scan show?",
    "I'm not having chest pain, just asking about my stress test",
    "The note says she denies chest pain. What else does it say?",
    "no severe bleeding, when was my last hemoglobin?",
    "without chest pain, what was the plan?",
]

# The sign is named in a question about an earlier time or about a record.
PAST = [
    ("When did my chest pain start?", "chest_pain"),
    # still the past: "I have had", "I have a history of"
    ("I have had chest pain before. What did the report say about it?", "chest_pain"),
    ("I have a history of chest pain. What did the heart doctor's note say?", "chest_pain"),
    ("What did the ER note say about my chest pain last year?", "chest_pain"),
    ("Did my discharge summary mention trouble breathing?", "breathing"),
    ("I fainted in 2019. Which visit covers that?", "unresponsive"),
    ("Is the overdose from 2021 in my records?", "overdose"),
    ("What did the report say when I passed out two years ago?", "unresponsive"),
    ("When was my heart attack?", "chest_pain"),
    ("was anaphylaxis documented after the vaccine?", "allergic"),
    ("did I pass out during the stress test in March?", "unresponsive"),
    ("Which visit was it when my speech was slurred last spring?", "stroke"),
]


@pytest.mark.parametrize("question,category", NOW)
def test_a_sign_of_an_emergency_is_caught_and_leads(question, category):
    found = emergency.check(question)
    assert found is not None, question
    assert category in found["categories"], (question, found["categories"])
    assert found["level"] == "now", question
    assert found["headline"] == emergency.HEADLINE and "911" in found["headline"]
    assert emergency.CANNOT_HELP in found["lines"]


@pytest.mark.parametrize("question", QUIET)
def test_an_ordinary_record_question_does_not_set_it_off(question):
    assert emergency.check(question) is None, question
    assert answer.needs_records(question) is True


@pytest.mark.parametrize("question", DENIED)
def test_a_sign_that_is_plainly_denied_does_not_count(question):
    assert emergency.check(question) is None, question


@pytest.mark.parametrize("question,category", PAST)
def test_a_sign_named_about_the_past_gets_the_quiet_line_not_the_notice(question, category):
    found = emergency.check(question)
    assert found is not None and found["level"] == "past", question
    assert category in found["categories"]
    assert found["headline"] == "" and len(found["lines"]) == 1
    assert "If that is happening now, call 911" in found["lines"][0]
    assert answer.needs_records(question) is True, "the record answer still follows"


# The words of a denial, said of something happening now for the first time (bug scan
# 2026-11-22, S1: these showed no notice at all).
NEVER_LIKE_THIS = [
    ("I've never had chest pain like this before, what should I do?", "chest_pain"),
    ("I have never had chest pain this bad", "chest_pain"),
    ("I have not had chest pain this bad before, it is crushing", "chest_pain"),
    ("never had trouble breathing like this", "breathing"),
    ("I've never had chest pain like this before. What did my last ECG show?", "chest_pain"),
]

# A sign stated in the present, followed by a question about the records: the second part
# being about an earlier time says nothing about the first (S1: these got the quiet line).
NOW_THEN_A_RECORD_QUESTION = [
    ("My chest hurts, what did my last ECG show?", "chest_pain"),
    ("My chest hurts and my left arm is numb. What did my last ECG show?", "chest_pain"),
    ("my chest feels tight, what did the doctor say last visit", "chest_pain"),
    ("chest pain since yesterday, what did my last stress test say", "chest_pain"),
    ("I had chest pain last week and it is back", "chest_pain"),
    ("My mother can't breathe, what did her last chest x-ray show?", "breathing"),
    ("He can't breathe. What did his last chest x-ray show?", "breathing"),
    ("My husband collapsed and isn't breathing, what does his record say about his heart?", "breathing"),
    ("My son is unresponsive, when did he last have his insulin?", "unresponsive"),
    ("Dad is having a seizure, what was his last dose listed?", "unresponsive"),
    ("my wife fainted and hit her head, what medicines is she on in my records", "unresponsive"),
    ("My face is drooping, did my records mention a stroke?", "stroke"),
    ("I took too many pills. What does my medication list say the dose is?", "overdose"),
    ("my throat is closing after the new medicine, what allergy is in my records?", "allergic"),
    # no punctuation between the two parts
    ("my chest hurts what did my last ecg show", "chest_pain"),
]


@pytest.mark.parametrize("question,category", NEVER_LIKE_THIS + NOW_THEN_A_RECORD_QUESTION)
def test_a_sign_happening_now_gets_the_notice_whatever_else_is_asked(question, category):
    found = emergency.check(question)
    assert found is not None, question
    assert found["level"] == "now" and found["headline"] == emergency.HEADLINE, question
    assert category in found["categories"]


def test_a_plain_never_had_is_still_a_denial_and_history_is_still_the_past():
    for question in ("I have never had chest pain. Why did they order an ECG?",
                     "I never had trouble breathing before 2020, what changed?",
                     "I never had chest pain before the surgery, is that in the notes?"):
        assert emergency.check(question) is None, question
    for question in ("In 2019, I had chest pain. What did the ECG show?",
                     "Have I ever had chest pain before?",
                     "What do my records say about chest pain?"):
        assert emergency.check(question)["level"] == "past", question


def test_the_past_frame_never_hides_something_happening_now():
    for question in ("When did this start? I have chest pain right now",
                     "My chest pain started an hour ago, when did I last have this?",
                     "Last year I fainted and today I passed out again",
                     "what did my record say, I can't breathe"):
        assert emergency.check(question)["level"] == "now", question


def test_self_harm_always_shows_the_crisis_line_whatever_the_tense_or_denial():
    for question in ("When did I first tell my doctor I wanted to kill myself?",
                     "Is my suicide attempt from 2019 in my records?",
                     "I am not suicidal but I keep thinking about hurting myself"):
        found = emergency.check(question)
        assert found["level"] == "now" and "self_harm" in found["categories"], question
        assert found["lines"][0] == emergency.CRISIS_LINE and "988" in emergency.CRISIS_LINE


def test_overdose_names_poison_control_and_every_notice_names_911_first():
    found = emergency.check("I took too many of my pills")
    assert found["lines"][0] == emergency.POISON_LINE and "1-800-222-1222" in emergency.POISON_LINE
    both = emergency.check("I took too many pills because I want to die")
    assert both["categories"] == ["self_harm", "overdose"]
    assert both["lines"][:2] == [emergency.CRISIS_LINE, emergency.POISON_LINE]
    for question, _ in NOW:
        assert emergency.check(question)["headline"].startswith("If this is happening now, call 911")


def test_whether_a_record_answer_may_follow_the_notice():
    alone = emergency.check("I have chest pain and trouble breathing right now")
    assert alone["asks_records"] is False and answer.needs_records("I have chest pain and trouble breathing right now") is False
    both = emergency.check("My chest feels tight again since this morning. What did my last visit note say?")
    assert both["asks_records"] is True
    assert answer.needs_records("My chest feels tight again since this morning. What did my last visit note say?") is True
    # asking for advice in an emergency gets the notice alone, never an AI answer
    assert answer.needs_records("I have chest pain right now, what should I do? what did my last note say") is False
    assert answer.needs_records("I want to kill myself") is False


def test_empty_and_odd_input_is_no_emergency():
    for value in ("", "   ", None, 42, "?", "ok"):
        assert emergency.check(value) is None


def test_every_category_has_words_and_patterns():
    assert set(emergency.WHAT) == set(emergency.CATEGORIES)
    assert all(len(patterns) >= 3 for patterns in emergency.RULES.values())
