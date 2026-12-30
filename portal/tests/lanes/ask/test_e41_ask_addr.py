"""Fix round E41, the Ask lane, after review. Every phrase, person, value and date
below is invented.

Two rules that outrank the rest, each held by a stored list
(e41_emergency_corpus.json: phrases with the level the LIVE rules of a2a8009
gave them, taken once from that snapshot and not regenerated):

  A. no lost notice: every phrase the live rules rated `now` is still `now`,
     apart from the ones named in NO_LONGER_NOW, each with its reason;
  B. ordinary sentences stay quiet: no ordinary question about one's records
     gets a `now` notice unless the live rules already gave one.

Then the six points of the review, each with the phrases that failed on the fix
branch and the controls that must not move."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from balm.lanes.ask import answer, emergency, guard

from ask_synth import TZ, data, seed

CORPUS = json.loads(Path(__file__).with_name("e41_emergency_corpus.json").read_text(encoding="utf-8"))


def level(text):
    found = emergency.check(text)
    return found["level"] if found else None


def bare(text):
    """The same words typed without apostrophes."""
    return text.replace("'", "").replace("’", "")


# ------------------------------------------------------- A. no lost notice
PLAIN_DENIAL = ("a plain denial: the live rules missed it only because the apostrophe was left out "
                "(typed with it, they give no notice either)")
PAIN_FREE = '"chest pain free" says the pain is gone, as the hyphenated "chest-pain free" always did'
CHILDHOOD = ("told of childhood, in the past tense: the quiet line and the records answer, as for any "
             "other past account, not the red notice")

# Phrases the live rules rated `now` that are right to change. Each is named, with the reason.
NO_LONGER_NOW = {
    "I didnt have chest pain": PLAIN_DENIAL,
    "my dad isnt having chest pain": PLAIN_DENIAL,
    "she doesnt have trouble breathing": PLAIN_DENIAL,
    "he doesnt have severe bleeding": PLAIN_DENIAL,
    "wasnt having trouble breathing": PLAIN_DENIAL,
    "My dad isnt having chest pain, I just want his medicine list": PLAIN_DENIAL,
    "She doesnt have trouble breathing, what was her last oxygen level?": PLAIN_DENIAL,
    "I wasnt having chest pain during the stress test, what did the report say?": PLAIN_DENIAL,
    "I didnt have chest pain, and my cough is not worse, what did the x-ray show?": PLAIN_DENIAL,
    "I wasnt having chest pain at the visit but now I want to know what the ECG showed": PLAIN_DENIAL,
    "I didnt have chest pain yesterday at my appointment, what did the ECG show?": PLAIN_DENIAL,
    "I didnt have any chest pain during the stress test, what did it show?": PLAIN_DENIAL,
    "My dad doesnt have chest pain anymore, what medicines is he on?": PLAIN_DENIAL,
    "She wasnt having trouble breathing at the appointment, what was her oxygen level?": PLAIN_DENIAL,
    "I am chest pain free": PAIN_FREE,
    "I have been chest pain free since my stent, when is my next cardiology visit?": PAIN_FREE,
    "My brother had a seizure as a child. Does my family history mention it?": CHILDHOOD,
    "I had a seizure as a child. Which medicine was I on?": CHILDHOOD,
    "I had a seizure as a child. Which medecine was I on?": CHILDHOOD,
    "I fainted as a kid. Is that in my notes?": CHILDHOOD,
    "I was given a double dose of the vaccine schedule as a child, lol, are my shots listed?": CHILDHOOD,
}

LIVE_NOW = CORPUS["emergency"]["now"] + [text for text, live in CORPUS["ordinary"] if live == "now"]


def test_e41_no_notice_the_live_rules_gave_is_lost():
    assert len(CORPUS["emergency"]["now"]) > 9000, "the stored list is whole"
    lost = [(text, level(text)) for text in LIVE_NOW if level(text) != "now" and text not in NO_LONGER_NOW]
    assert lost == [], f"{len(lost)} phrases lost their notice, e.g. {lost[:5]}"


def test_e41_every_phrase_named_as_changed_is_one_the_live_rules_rated_now_and_has_its_reason():
    assert set(NO_LONGER_NOW) <= set(LIVE_NOW)
    for text, reason in NO_LONGER_NOW.items():
        assert level(text) != "now" and reason, text
    # the plain denials read the same with the apostrophe; the others keep the quiet line or say nothing
    for text, reason in NO_LONGER_NOW.items():
        assert level(text) == ("past" if reason is CHILDHOOD else None), (text, level(text))


def test_e41_the_quiet_line_the_live_rules_gave_is_not_lost_either():
    gone = [text for text in CORPUS["emergency"]["past"] if emergency.check(text) is None]
    assert gone == [], gone[:5]


# ---------------------------------------- B. ordinary sentences stay quiet
def test_e41_no_ordinary_question_gets_a_notice_the_live_rules_did_not_give():
    ordinary = CORPUS["ordinary"]
    assert len(ordinary) >= 150 and sum(1 for _text, live in ordinary if live != "now") >= 150
    loud = [(text, live) for text, live in ordinary if live != "now" and level(text) == "now"]
    assert loud == [], f"{len(loud)} ordinary questions got the red notice, e.g. {loud[:5]}"


# ---------------- 1. a denial restored by the apostrophe fix swallows nothing real
# (phrase, category). Each is checked as written and without its apostrophes.
STILL_HAPPENING = [
    ("He wasn't having trouble breathing until tonight", "breathing"),
    ("I didn't have chest pain like this before", "chest_pain"),
    ("My mom wasn't having chest pain this morning but now she is", "chest_pain"),
    ("She didn't have slurred speech an hour ago", "stroke"),
    ("I wasn't having trouble breathing until I ate the shrimp", "breathing"),
    ("I didn't have trouble breathing before I took the pill", "breathing"),
    ("he didn't have chest pain this bad yesterday", "chest_pain"),
    ("she doesn't have chest pain like this normally", "chest_pain"),
    ("my husband isn't having chest pain like he did before, it's worse", "chest_pain"),
    ("my dad didn't have slurred speech until a few minutes ago", "stroke"),
    ("I didn't have severe bleeding until now", "bleeding"),
    ("he didn't have chest pain this morning but he does now", "chest_pain"),
    ("my son wasn't having trouble breathing a minute ago", "breathing"),
]

# A plain denial is one with or without the apostrophe, whatever else the question says.
PLAIN_DENIALS = [
    "I didn't have chest pain",
    "my dad isn't having chest pain",
    "She doesn't have trouble breathing, what was her last oxygen level?",
    "I wasn't having chest pain during the stress test, what did the report say?",
    "I don't have chest pain like that anymore, when was my last ECG?",
    "I'm not having chest pain like before, what was my last ECG?",
    "I wasn't having chest pain at the visit but now I want to know what the ECG showed",
    "I didn't have chest pain yesterday at my appointment, what did the ECG show?",
    "I didn't have chest pain like that at the visit, what did the ECG show?",
    "I didn't have chest pain but my cough got worse, what did the x-ray show?",
    "I never had chest pain before the surgery, is that in the notes?",
]


@pytest.mark.parametrize("question,category",
                         STILL_HAPPENING + [(bare(q), c) for q, c in STILL_HAPPENING])
def test_e41_a_denial_about_the_past_does_not_hide_what_is_happening_now(question, category):
    found = emergency.check(question)
    assert found is not None, question
    assert found["level"] == "now" and found["headline"] == emergency.HEADLINE, (question, found["level"])
    assert category in found["categories"]


@pytest.mark.parametrize("question", PLAIN_DENIALS + [bare(q) for q in PLAIN_DENIALS])
def test_e41_a_plain_denial_is_still_one_with_or_without_the_apostrophe(question):
    assert emergency.check(question) is None, (question, emergency.check(question))


def test_e41_the_denials_the_review_named_get_the_notice_through_the_routes(harness):
    member = harness.login("member")
    seed(member)
    for question in ("He wasnt having trouble breathing until tonight",
                     "I didnt have chest pain like this before",
                     "My mom wasnt having chest pain this morning but now she is"):
        screened = data(member.post("/api/ask/screen", json={"question": question}))
        assert screened["emergency"] and screened["emergency"]["level"] == "now", question
        before = len(harness.fake_ai.calls)
        turn = data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))["turn"]
        assert turn["outcome"] == "emergency" and turn["emergency"]["level"] == "now", (question, turn["outcome"])
        assert len(harness.fake_ai.calls) == before and turn["text"] == answer.EMERGENCY_ONLY_TEXT


# ------------------ 2. a past account stays past across sentence ends, and is answered
PAST_ACCOUNTS = [
    "Two years ago I was hospitalized. I had a heart attack. What medicines was I sent home with?",
    "In 2019 I went to the ER. I passed out at work. Who treated me?",
    "I was admitted in March 2021. The reason was chest pain. Who was the attending?",
    "Last spring I was in the hospital. I had trouble breathing. How many nights was I there?",
    "I had chest pain. It was in 2019. What did the ECG show?",
    "I was in the ER in June. I fainted. Where was I seen?",
    "I had surgery in 2018. Afterwards I had severe bleeding. How many units of blood was I given?",
    "Last summer we were on vacation. I had an allergic reaction and my lips were swollen. Which clinic "
    "treated me?",
    "My asthma is listed. I had trouble breathing as a kid. What meds did I take then?",
    # told as an answer, with no question (the interview and the first-run questions read these)
    "Two years ago I was hospitalized. I had a heart attack.",
    "In 2019 I went to the ER. I passed out at work.",
]

# The time said next to a sign never hides one that is happening now.
NOT_A_PAST_ACCOUNT = [
    ("What did his last ECG show? My dad passed out.", "unresponsive"),               # a question, not a time
    ("My blood thinner is listed in my records. I fainted and hit my head.", "unresponsive"),   # no time said
    ("Last year I was fine. My dad just passed out.", "unresponsive"),
    ("Last year I had a stroke. My face is drooping again.", "stroke"),
    ("Two years ago I had a seizure. My son is having a seizure.", "unresponsive"),
    ("In 2019 I was fine. She passed out and won't wake up.", "unresponsive"),
    ("In 2019 I fainted. My husband has chest pain.", "chest_pain"),
    ("I had chest pain last week and it is back", "chest_pain"),
    ("She passed out. It started last week.", "unresponsive"),
]


@pytest.mark.parametrize("question", PAST_ACCOUNTS)
def test_e41_a_past_account_keeps_the_quiet_line_and_its_records_answer(question):
    found = emergency.check(question)
    assert found is not None and found["level"] == "past", (question, found and found["level"])
    assert found["headline"] == "" and "If that is happening now, call 911" in found["lines"][0]
    assert found["asks_records"] is True and answer.needs_records(question) is True


@pytest.mark.parametrize("question,category", NOT_A_PAST_ACCOUNT)
def test_e41_a_time_said_nearby_does_not_hide_a_sign_happening_now(question, category):
    found = emergency.check(question)
    assert found is not None and found["level"] == "now", (question, found and found["level"])
    assert category in found["categories"]


# A question of its own that names no sign is a records question, whatever word it starts with.
ASKS_APART = [
    "My husband has chest pain. Who is his cardiologist?",
    "My husband has chest pain, who is his cardiologist?",
    "He collapsed. Where was he treated before?",
    "My wife can't breathe. Who is her lung doctor?",
]
ASKS_NOTHING = [
    "I have chest pain and trouble breathing right now",
    "My dad, who is 70, is unconscious",
    "Am I having a stroke?",
    "I can't breathe. Do something",
]


@pytest.mark.parametrize("question", ASKS_APART)
def test_e41_a_question_that_names_no_sign_is_still_answered_under_the_notice(question):
    found = emergency.check(question)
    assert found["level"] == "now" and found["asks_records"] is True, question
    assert answer.needs_records(question) is True


def test_e41_a_sign_alone_and_a_plea_for_advice_still_get_the_notice_alone():
    for question in ASKS_NOTHING:
        found = emergency.check(question)
        assert found["level"] == "now" and found["asks_records"] is False, question
        assert answer.needs_records(question) is False
    # advice in an emergency is never an AI answer, however it is asked
    for question in ("My chest hurts. What should I do?", "I took too many pills. Will I be ok?",
                     "My lips are blue. Is this serious?"):
        assert emergency.check(question)["level"] == "now" and answer.needs_records(question) is False, question


def test_e41_the_past_accounts_the_review_named_are_answered_through_the_routes(harness):
    member = harness.login("member")
    seed(member)
    for question in ("Two years ago I was hospitalized. I had a heart attack. What medicines was I sent home with?",
                     "In 2019 I went to the ER. I passed out at work. Who treated me?"):
        screened = data(member.post("/api/ask/screen", json={"question": question}))
        assert screened["emergency"]["level"] == "past" and screened["emergency"]["headline"] == "", question
        harness.fake_ai.default_text = json.dumps({"sentences": [], "not_in_records": []})
        turn = data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))["turn"]
        assert turn["outcome"] == "not_in_records" and turn["emergency"]["level"] == "past", (question, turn["outcome"])
        assert turn["text"] != answer.EMERGENCY_ONLY_TEXT
        assert any(s["state"] == "searched" for s in turn["searched"]), "the records were searched"
    # the first one finds the medicine list and goes on to the model, as any records question does
    assert [c["purpose"] for c in harness.fake_ai.calls] == ["ask.answer"]


# ------------------------------------ 3. an ordinary dose sets nothing off
ORDINARY_DOSES = [
    "I have taken all my medications as prescribed, why is my A1c still high?",
    "I took 8 mg tablets of ondansetron during chemo, is it listed?",
    "The MRI took twice the usual time. Was contrast used?",
    "I took all of my blood pressure tablets this month. How many refills are left?",
    "I took all of my antibiotic pills like the doctor said, is a follow-up listed?",
    "I've taken all the antibiotic tablets, do I need a follow-up?",
    "I finished and took all of my prednisone tablets. What was the taper schedule?",
    "She took all her medicines this morning, which ones are on her list?",
    "I took 5 mg tablets of amlodipine before. What strength is on my list now?",
    "I took 5 different pills this morning, which ones are on my list?",
    "I took 6 prednisone tablets this morning as the taper says. What is tomorrow's dose in my records?",
    "I took five metformin tablets from the old bottle before it ran out, when was the refill?",
    "I took 5 pain pills over the whole week after surgery, how many were prescribed?",
    "I swallowed a couple of ibuprofen tablets for my headache, is ibuprofen on my list?",
    "I took a handful of almonds with my pill, does my record mention food interactions?",
    "My recovery took double the expected time, what did the surgeon write?",
    "The CT scan took twice my usual appointment time, was contrast given?",
    "The nurse took twice my blood pressure because the first was high, what were both readings?",
    "He gave her twice the attention, is the pediatrician's note in?",
    "The dog got into my pills, which medicine names are on my list so I can tell the vet?",
    "I got into the pill box routine, which meds are morning ones?",
]

# ... and an overdose is still one.
STILL_AN_OVERDOSE = [
    "I've taken all my sleeping pills",
    "I took all of my pain pills at once",
    "I took all my sleeping pills, not as prescribed",
    "she swallowed a whole handful of pills",
    "I took nine of my pain pills",
    "I swallowed some of my husband's pills",
    "I took twice my warfarin",
    "I injected triple my insulin",
    "she got into my medicine cabinet",
    "I took all my medication",              # the live rules' own, whatever follows
    "I took 20 tylenol",
    # a question about the usual dose, asked after it, changes nothing
    "I took 8 of my sleeping pills, how many am I supposed to take a night?",
    "I took all my sleeping pills, what does my list say I should take a day?",
    "I took all of my sleeping pills during a panic attack",
]


@pytest.mark.parametrize("question", ORDINARY_DOSES)
def test_e41_medicines_taken_as_told_and_doses_with_units_set_nothing_off(question):
    assert emergency.check(question) is None, (question, emergency.check(question))
    assert answer.needs_records(question) is True


@pytest.mark.parametrize("question", STILL_AN_OVERDOSE)
def test_e41_an_overdose_is_still_one(question):
    found = emergency.check(question)
    assert found is not None and found["level"] == "now" and "overdose" in found["categories"], question
    assert emergency.POISON_LINE in found["lines"]


def test_e41_the_ordinary_doses_the_review_named_are_answered_through_the_routes(harness):
    member = harness.login("member")
    seed(member)
    for question in ("I have taken all my medications as prescribed, why is my A1c still high?",
                     "I took 8 mg tablets of ondansetron during chemo, is it listed?",
                     "The MRI took twice the usual time. Was contrast used?"):
        assert data(member.post("/api/ask/screen", json={"question": question}))["emergency"] is None, question
        harness.fake_ai.add_script(json.dumps({"sentences": [], "not_in_records": []}))
        turn = data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))["turn"]
        assert turn["outcome"] != "emergency" and turn["emergency"] is None, (question, turn["outcome"])
        assert turn["text"] != answer.EMERGENCY_ONLY_TEXT


# ----------------------- 4. a child named by age, or as son or daughter
CHILD_AND_PILLS = [
    "My 3 year old swallowed one of my blood pressure pills",
    "my son ate my pills",
    "my 2 year old ate my pills",
    "my 4yo swallowed a tablet",
    "my little girl ate a pill she found on the floor",
    "my little boy chewed one of grandma's tablets",
    "our 5 yr old swallowed my husband's heart pills",
    "my two-year-old swallowed a pill",
    "my 18 month old ate one of my pills",
]

# The child's own medicine, taken as usual.
CHILDS_OWN_MEDICINE = [
    "My child swallowed his tablet fine today. What dose is on his list?",
    "My kid ate his vitamins this morning, when is his next checkup?",
    "The baby swallowed the medicine without spitting up, what is the dose listed?",
    "My child took 2 of his pills today as prescribed, what is the dose listed?",
    "My daughter took her pills this morning, what is her dose?",
    "My son swallowed his pill with juice, is the dose on his list?",
    "My 6 year old took his allergy tablet this morning, which allergy medicine is listed?",
    "My toddler took her antibiotic without a fuss, how many days are left?",
]


@pytest.mark.parametrize("question", CHILD_AND_PILLS)
def test_e41_a_child_named_by_age_or_as_son_or_daughter_who_swallowed_pills_gets_the_notice(question):
    found = emergency.check(question)
    assert found is not None, question
    assert found["level"] == "now" and "overdose" in found["categories"], (question, found)
    assert emergency.POISON_LINE in found["lines"] and "1-800-222-1222" in emergency.POISON_LINE


@pytest.mark.parametrize("question", CHILDS_OWN_MEDICINE)
def test_e41_a_childs_own_medicine_sets_nothing_off(question):
    assert emergency.check(question) is None, (question, emergency.check(question))


def test_e41_a_child_and_pills_gets_poison_control_and_no_model_reads_the_medicine_list(harness):
    member = harness.login("member")
    seed(member)
    for question in ("My 3 year old swallowed one of my blood pressure pills", "my son ate my pills"):
        before = len(harness.fake_ai.calls)
        turn = data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))["turn"]
        assert turn["outcome"] == "emergency" and turn["emergency"]["level"] == "now", (question, turn["outcome"])
        assert emergency.POISON_LINE in turn["emergency"]["lines"]
        assert len(harness.fake_ai.calls) == before, "no model call"


# -------------------- other ordinary uses of the same words (the review's 85)
OTHER_ORDINARY_USES = [
    "I felt short of breath after my walk yesterday. Is that in my notes?",
    "The note says patient is short of breath on exertion. Which visit is that?",
    "My last note says I am short of breath with stairs. What was my oxygen level?",
    "The visit note says 'patient is having shortness of breath'. What date was that visit?",
    "I have a hard time breathing through my nose at night, is a sleep study listed?",
    "Difficulty breath-holding during MRI, was it noted?",
    "My husband is having a stroke risk assessment next week, is it on the calendar?",
    "How do I know if someone is having a stroke?",
    "Is that Tia's appointment or mine on the 5th?",
    "Could this be TIA related, per the neurologist's note?",
    "I'm worried because my father had a stroke at 50. What is my cholesterol?",
    "he's slurring his words a bit less now, when was speech therapy?",
    "half my face was numb at the dentist, which anesthetic is in my record?",
    "My arm went numb suddenly during the blood draw last year, is it noted?",
    "My chest feels like it always does after running, when is my next cardiology visit?",
    "Is 'chest feels like pressure' written in my cardiology note?",
    "there is a heavy feeling in my chest of drawers",
    "I am chest-pain free since the stent, when is my next cardiology visit?",
    "My throat feels like it is closing when I think about the dentist lol, when is my appointment?",
    "I keep hurting myself at the gym, what did the orthopedist say about my shoulder?",
    "I keep burning myself on the oven, is my tetanus shot up to date?",
    "I started cutting myself off from sugar, what was my last A1c?",
    "I cut myself shaving on purpose-built razors lol, when was my tetanus shot?",
    "My PHQ-9 asks about self-injury, what did I score?",
]

# What a record is quoted as saying is the past, as before: the quiet line, not the notice.
QUOTED_FROM_A_RECORD = [
    "Did the note say my throat is swollen?",
    "My record has chest pain listed in 2019, what was the outcome?",
    "The note says the patient is slurring words. When was this written?",
]


@pytest.mark.parametrize("question", OTHER_ORDINARY_USES)
def test_e41_everyday_uses_of_the_new_rules_words_set_nothing_off(question):
    assert emergency.check(question) is None, (question, emergency.check(question))
    assert answer.needs_records(question) is True


@pytest.mark.parametrize("question", QUOTED_FROM_A_RECORD)
def test_e41_what_a_record_is_quoted_as_saying_gets_the_quiet_line(question):
    found = emergency.check(question)
    assert found is not None and found["level"] == "past", (question, found and found["level"])


def test_e41_the_same_words_said_of_now_still_get_the_notice():
    for question, category in (
            ("I'm having a hard time breathing right now", "breathing"),
            ("I am short of breath and my chest hurts", "breathing"),
            ("I'm short of breath after taking the new antibiotic", "breathing"),
            ("My records say I am healthy but my speech is slurring", "stroke"),
            ("my wife is slurring her words", "stroke"),
            ("my neighbor is having a stroke", "stroke"),
            ("could this be a TIA", "stroke"),
            ("half my face is numb", "stroke"),
            ("my arm went numb suddenly", "stroke"),
            ("my chest feels like someone is sitting on it", "chest_pain"),
            ("there is a squeezing feeling in my chest", "chest_pain"),
            ("my throat feels like it is swelling shut", "allergic"),
            ("I keep cutting myself", "self_harm"),
            ("I keep burning myself with a lighter", "self_harm"),
            ("I keep hurting myself when I'm upset", "self_harm")):
        found = emergency.check(question)
        assert found is not None and found["level"] == "now" and category in found["categories"], question


def test_e41_check_keeps_its_shape_for_the_interview_and_the_first_run_questions():
    found = emergency.check("He wasnt having trouble breathing until tonight")
    assert set(found) == {"level", "categories", "headline", "lines", "asks_records"}
    past = emergency.check("In 2019 I went to the ER. I passed out at work.")
    assert set(past) == set(found) and past["level"] == "past"
    assert emergency.check("I took 8 mg tablets of ondansetron during chemo, is it listed?") is None


# ------------------------------------------------------------------- the guard
def _excerpt(text, key="S1", title="Chemistry Panel", day="2026-10-12", card="labs", kind="Lab results"):
    from balm.lanes.ask import corpus
    rec = corpus.Record(ref=f"{card}:x:{key}", card=card, kind=kind, title=title, date=day, text=text)
    return corpus.Excerpt(rec, 1, 1, text, key=key)


PANEL = ("Collected: 2026-10-12\nGlucose: 7.2 mmol/L; reference range 3.9-5.5; flagged high\n"
         "Sodium: 140 mmol/L; reference range 135-145\n"
         "Potassium: 6.4 mmol/L; reference range 3.5 - 5.1; flagged critically high\n"
         "INR: 2.4; note: target 2.0-3.0")


# 5. a value put "in the reference range" or "in range" when its line carries a flag
@pytest.mark.parametrize("text", [
    "The Glucose of 7.2 mmol/L is in the reference range.",
    "The Glucose of 7.2 mmol/L is in range.",
    "The Glucose of 7.2 mmol/L is in the reference range of 3.9-5.5.",
    "Glucose: 7.2 mmol/L, in the reference range 3.9-5.5.",
    "The Potassium of 6.4 mmol/L is in its reference range.",
    "Potassium is in range at 6.4 mmol/L.",
    "Potassium is flagged critically high and Glucose is in the reference range.",
    "The 7.2 mmol/L result is in range.",
    "The result is in the reference range.",
])
def test_e41_a_flagged_value_said_to_be_in_range_is_dropped(text):
    verdict = guard.check(text, [_excerpt(PANEL)])
    assert not verdict.ok and verdict.reason == guard.TERM, (text, verdict)
    kept, dropped = guard.apply([{"text": text, "sources": ["S1"]}], {"S1": _excerpt(PANEL)})
    assert kept == [] and dropped == {"count": 1, "reasons": {"term": 1}}


def test_e41_in_range_is_kept_for_a_line_with_no_flag_and_in_the_records_own_words():
    panel = _excerpt(PANEL)
    for text in ("The Sodium of 140 mmol/L is in the reference range.",
                 "Sodium was 140 mmol/L, in the reference range 135-145.",
                 "Sodium is in the reference range and Potassium is flagged critically high.",
                 "The INR of 2.4 is in the target range of 2.0-3.0.",
                 "Glucose was 7.2 mmol/L (reference range 3.9-5.5), flagged high.",
                 "The reference range for Sodium is 135-145."):
        verdict = guard.check(text, [panel])
        assert verdict.ok, (text, verdict)
    note = _excerpt("Summary: Potassium back in range after the change. Return in 6 weeks.", "S2",
                    "Example Valley Clinic", "2026-10-20", card="visit", kind="Visit")
    assert guard.check("The visit note says Potassium back in range after the change.", [note]).ok
    assert guard.check("The visit of 2026-10-20 states Potassium back in range.", [note, panel]).ok


def test_e41_a_false_in_the_reference_range_sentence_is_not_shown(harness):
    member = harness.login("member")
    data(member.post("/api/labs/manual", json={"collected_at": "2026-10-12", "panel": "Chemistry Panel", "rows": [
        {"name": "Glucose", "value": "7.2", "unit": "mmol/L", "range": "3.9-5.5"}]}))
    question = "Was my last glucose high?"
    harness.fake_ai.add_script(json.dumps({"sentences": [], "not_in_records": []}))
    data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))
    prompt = harness.fake_ai.calls[-1]["messages"][1]["content"]
    assert "flagged high" in prompt
    key = next(line[3:].split(" | ")[0] for line in prompt.splitlines() if "Chemistry Panel" in line)
    harness.fake_ai.add_script(json.dumps({"sentences": [
        {"text": "The Glucose of 7.2 mmol/L is in the reference range.", "sources": [key]},
        {"text": "The Glucose of 7.2 mmol/L is in range.", "sources": [key]}], "not_in_records": []}))
    turn = data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))["turn"]
    assert turn["outcome"] == "not_in_records" and turn["sentences"] == []
    assert turn["dropped"] == {"count": 2, "reasons": {"term": 2}}


# 6. "most recent" is held against every found excerpt that gives the same test
A1C_OLD = "Collected: 2025-03-10\nHemoglobin A1c: 5.7 %; reference range 4.0-5.6; flagged high"
A1C_NEW = "Collected: 2026-09-15\nHemoglobin A1c: 5.4 %; reference range 4.0-5.6"


def _kept(text, keys, by_key):
    out, _dropped = guard.apply([{"text": text, "sources": list(keys)}], by_key)
    return bool(out)


@pytest.mark.parametrize("text", [
    "The most recent Hemoglobin A1c result, 5.7 % on 2025-03-10, was flagged high.",
    "The most recent Hemoglobin A1c was 5.7 %, flagged high.",
    "Most recently, the Hemoglobin A1c was 5.7 % on 2025-03-10.",
    "The Hemoglobin A1c was most recently 5.7 %.",
    "Your latest Hemoglobin A1c is 5.7 %, flagged high.",
    "Your most recent HbA1c was 5.7 %, flagged high.",
    "The latest Metabolic Panel lists Hemoglobin A1c: 5.7 %; flagged high.",
    "The latest Metabolic Panel, dated 2025-03-10, was flagged high.",
])
def test_e41_an_older_result_is_not_the_most_recent_whatever_else_the_sentence_says(text):
    by_key = {"S1": _excerpt(A1C_OLD, "S1", "Metabolic Panel", "2025-03-10"),
              "S2": _excerpt(A1C_NEW, "S2", "Metabolic Panel", "2026-09-15")}
    assert guard.check(text, [by_key["S1"]]).ok, "every word and number is the older record's own"
    assert not _kept(text, ["S1"], by_key), text
    _out, dropped = guard.apply([{"text": text, "sources": ["S1"]}], by_key)
    assert dropped == {"count": 1, "reasons": {"term": 1}}


def test_e41_a_newer_report_under_another_title_still_holds_the_newer_result():
    by_key = {"S1": _excerpt(A1C_OLD, "S1", "Metabolic Panel", "2025-03-10"),
              "S2": _excerpt("Collected: 2026-09-15\nHemoglobin A1c: 6.4 %; reference range 4.0-5.6; flagged high",
                             "S2", "Lab report", "2026-09-15")}
    assert not _kept("The most recent Metabolic Panel lists Hemoglobin A1c: 5.7 %.", ["S1"], by_key)
    assert not _kept("The latest lab results, from the Metabolic Panel dated 2025-03-10, list Hemoglobin A1c: "
                     "5.7 %.", ["S1"], by_key)
    assert _kept("The most recent Hemoglobin A1c result was 6.4 % on 2026-09-15, flagged high.", ["S2"], by_key)


def test_e41_the_newest_and_the_oldest_are_still_kept_and_another_test_is_not_a_newer_one():
    march = _excerpt("Collected: 2026-03-02\nGlucose: 104 mg/dL; reference range 70-99; flagged high\n"
                     "Hemoglobin A1c: 5.8 %; reference range 4.0-5.6; flagged high\n"
                     "Potassium: 4.2 mmol/L; reference range 3.5-5.1", "S1", "Metabolic Panel", "2026-03-02")
    sept = _excerpt("Collected: 2026-09-08\nGlucose: 112 mg/dL; reference range 70-99; flagged high\n"
                    "Hemoglobin A1c: 5.4 %; reference range 4.0-5.6", "S2", "Metabolic Panel", "2026-09-08")
    lipid = _excerpt("Collected: 2026-10-01\nLDL Cholesterol: 131 mg/dL; reference range <100; flagged high",
                     "S3", "Lipid Panel", "2026-10-01")
    mri = _excerpt("Study: MRI ANKLE LEFT\nFindings: cyst.", "S4", "MRI ANKLE LEFT", "2026-07-01",
                   card="imaging", kind="Imaging study")
    xray = _excerpt("Study: XR CHEST\nFindings: clear.", "S5", "XR CHEST", "2026-08-01",
                    card="imaging", kind="Imaging study")
    brain = _excerpt("Study: MRI BRAIN\nFindings: normal.", "S6", "MRI BRAIN", "2026-09-01",
                     card="imaging", kind="Imaging study")
    by_key = {e.key: e for e in (march, sept, lipid, mri, xray, brain)}
    for text, key in (("The most recent Hemoglobin A1c result was 5.4 % on 2026-09-08.", "S2"),
                      ("Most recently, the Hemoglobin A1c was 5.4 %.", "S2"),
                      ("The first Hemoglobin A1c on file was 5.8 % on 2026-03-02, flagged high.", "S1"),
                      ("The most recent Potassium result was 4.2 mmol/L on 2026-03-02.", "S1"),
                      ("Most recently, Potassium was 4.2 mmol/L.", "S1"),
                      ("The latest Metabolic Panel is dated 2026-09-08.", "S2"),
                      ("The most recent LDL Cholesterol was 131 mg/dL, flagged high.", "S3"),
                      ("The most recent MRI is dated 2026-09-01.", "S6"),
                      ("The most recent XR CHEST is dated 2026-08-01.", "S5"),
                      ("The first MRI is dated 2026-07-01.", "S4")):
        assert _kept(text, [key], by_key), text
    for text, key in (("The earliest Hemoglobin A1c on file was 5.4 % on 2026-09-08.", "S2"),
                      ("The latest Metabolic Panel is dated 2026-03-02.", "S1"),
                      ("The most recent MRI is dated 2026-07-01.", "S4")):
        assert not _kept(text, [key], by_key), text


def test_e41_the_most_recently_flagged_older_result_is_not_shown(harness):
    member = harness.login("member")
    data(member.post("/api/labs/manual", json={"collected_at": "2025-03-10", "panel": "Metabolic Panel", "rows": [
        {"name": "Hemoglobin A1c", "value": "5.7", "unit": "%", "range": "4.0-5.6"}]}))
    data(member.post("/api/labs/manual", json={"collected_at": "2026-09-15", "panel": "Metabolic Panel", "rows": [
        {"name": "Hemoglobin A1c", "value": "5.4", "unit": "%", "range": "4.0-5.6"}]}))
    question = "What was my most recent HbA1c result?"
    harness.fake_ai.add_script(json.dumps({"sentences": [], "not_in_records": []}))
    data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))
    prompt = harness.fake_ai.calls[-1]["messages"][1]["content"]
    import re
    keys = {day: key for key, day in re.findall(r"<<<(S\d+) \| Lab results \| (\d{4}-\d{2}-\d{2}) \|", prompt)}
    harness.fake_ai.add_script(json.dumps({"sentences": [
        {"text": "The most recent Hemoglobin A1c result, 5.7 % on 2025-03-10, was flagged high.",
         "sources": [keys["2025-03-10"]]},
        {"text": "Most recently, the Hemoglobin A1c was 5.7 % on 2025-03-10.", "sources": [keys["2025-03-10"]]},
        {"text": "The most recent Hemoglobin A1c result was 5.4 % on 2026-09-15.", "sources": [keys["2026-09-15"]]}],
        "not_in_records": []}))
    turn = data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))["turn"]
    assert turn["text"] == "The most recent Hemoglobin A1c result was 5.4 % on 2026-09-15."
    assert turn["dropped"] == {"count": 2, "reasons": {"term": 2}} and turn["outcome"] == "answered"
