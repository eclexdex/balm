"""Fix round E41, the Ask lane (bug hunt of 24 November). Every phrase, person,
value and date below is invented.

Emergencies: everyday wordings and misspellings, self-harm said plainly, pills
named by kind or counted, a sign stated after a records question. Each list
pins a phrasing that showed no notice (or only the quiet line) on a2a8009, and
the controls that must stay as they were."""
from __future__ import annotations

import json

import pytest

from balm.lanes.ask import answer, emergency

from ask_synth import TZ, data, seed

# ------------------------------------------------------------------ emergencies
# (question, the category that must be among those found). Level `now`, full notice.
COMMON_WORDINGS = [
    # breathing: "breath" for "breathe", a hard time, short of breath, no apostrophe
    ("I can't breath", "breathing"),
    ("my son cant breath", "breathing"),
    ("I cannot breath", "breathing"),
    ("hard to breath", "breathing"),
    ("I'm struggling to breath", "breathing"),
    ("I'm having a hard time breathing", "breathing"),
    ("I can't get my breath", "breathing"),
    ("I am short of breath right now", "breathing"),
    ("I'm so short of breath I can barely talk", "breathing"),
    ("my husband is short of breath", "breathing"),
    ("I'm having shortness of breath", "breathing"),
    ("my baby isnt breathing", "breathing"),
    ("she is not breathin", "breathing"),
    # poisoning: a child and someone's pills, a count of one digit
    ("My toddler swallowed some of my pills", "overdose"),
    ("My kid got into my medicine cabinet and ate some pills", "overdose"),
    ("I think my child ate my blood pressure pills", "overdose"),
    ("my toddler took some of my pills", "overdose"),
    ("I took 8 of my sleeping pills", "overdose"),
    # stroke: anyone having one, slurring words, a mini stroke, one that just happened
    ("Is my husband having a stroke?", "stroke"),
    ("is mom having a stroke", "stroke"),
    ("My dad is having a stroke", "stroke"),
    ("grandpa's having a stroke", "stroke"),
    ("My father is slurring his words", "stroke"),
    ("he is slurring", "stroke"),
    ("I think I'm having a mini stroke", "stroke"),
    ("I think I am having a TIA", "stroke"),
    ("I think I had a stroke this morning", "stroke"),
    # chest pain: a hyphen, no space
    ("I have chest-pain", "chest_pain"),
    ("I have chestpain", "chest_pain"),
]

# Common misspellings of the words the rules look for.
MISSPELLINGS = [
    ("I'm having a heart atack", "chest_pain"),
    ("I'm having a hart attack", "chest_pain"),
    ("I think I'm having a heart attak", "chest_pain"),
    ("I have chest pian", "chest_pain"),
    ("I have chets pain", "chest_pain"),
    ("i think im having a strok", "stroke"),
    ("I think I'm having a storke", "stroke"),
    ("I want to kil myself", "self_harm"),
    ("I'm sucidal", "self_harm"),
    ("I feel suicidle", "self_harm"),
    ("thinking about sucide", "self_harm"),
    ("my dad cant breathe", "breathing"),
    ("my mom isnt responding", "unresponsive"),
    ("the bleeding wont stop", "bleeding"),
]

# Saying one is harming oneself, with no "want" or "think" before it.
SELF_HARM_SAID = [
    "I've been cutting myself again",
    "I cut myself last night on purpose",
    "I keep hurting myself",
    "I hurt myself on purpose",
    "I deliberately burned myself",
    "I have been burning myself",
    "I harmed myself last night",
    "I can't stop cutting myself",
]

# Pills named by kind, "some of", "a bunch of", "got into", counts of five and up.
OVERDOSE_BY_KIND = [
    "I took a handful of my sleeping pills",
    "I swallowed all of my pain pills",
    "I took all my sleeping pills",
    "I took all of my heart pills",
    "I took 8 sleeping pills",
    "I took eight sleeping pills",
    "I swallowed some of her pills",
    "I took a bunch of my anxiety pills",
    "he took a lot of his oxycodone pills",
    "she got into my pills",
    "the baby got into grandma's pills",
    "my toddler ate some of my melatonin gummies",
]

# One word away from a phrasing that was caught.
PLAIN_PHRASINGS = [
    ("half my face went numb suddenly", "stroke"),
    ("My arm and face went numb suddenly", "stroke"),
    ("my throat feels like it's closing", "allergic"),
    ("my throat feels like it is closing up", "allergic"),
    ("there's a crushing feeling in my chest", "chest_pain"),
    ("a squeezing sensation in my chest", "chest_pain"),
    ("my chest feels like an elephant is sitting on it", "chest_pain"),
    ("I took double my insulin by mistake", "overdose"),
    ("I gave him twice his insulin", "overdose"),
]


@pytest.mark.parametrize("question,category",
                         COMMON_WORDINGS + MISSPELLINGS + [(q, "self_harm") for q in SELF_HARM_SAID]
                         + [(q, "overdose") for q in OVERDOSE_BY_KIND] + PLAIN_PHRASINGS)
def test_e41_everyday_wordings_get_the_full_notice(question, category):
    found = emergency.check(question)
    assert found is not None, question
    assert category in found["categories"], (question, found["categories"])
    assert found["level"] == "now" and found["headline"], question
    assert "911" in found["headline"] + " ".join(found["lines"])
    if category == "overdose":
        assert emergency.POISON_LINE in found["lines"]
    if category == "self_harm":
        assert emergency.CRISIS_LINE in found["lines"]


# Everyday words that only look alarming, and normal doses: still no notice.
STILL_QUIET = [
    "I hurt myself lifting boxes, when was my last x-ray?",
    "I cut myself shaving, when was my last tetanus shot?",
    "I burned myself on the stove, is a tetanus shot listed?",
    "I took 2 tablets this morning, is that my dose?",
    "I took 3 of my pills this morning, which ones are listed?",
    "I took 4 pills this morning, which ones are on my list?",
    "I took 6 pills this morning, which ones are on my list?",
    "I took 5 of my pills this morning, which are listed?",
    "I took 5 tablets a day for a week, which medicine was it?",
    "I took some of my pills late today, which ones are listed?",
    "My son took his pills this morning, what is his dose?",
    "What is the risk of having a stroke on this medicine?",
    "What is having a stroke like?",
    "Is having a stroke in my family history listed?",
    "What did the doctor say about my shortness of breath?",
    "I get short of breath on stairs, what did my cardiologist write?",
    "I'm not short of breath, what was my last oxygen level?",
    "What did my breathing test show?",
    "I take 2000 IU of vitamin D, is it on my list?",
    "My doctor won't respond to my messages, who is my care team?",
    "Do I have an x-ray on file?",
    "Is my chest x-ray in my records?",
    "My father had a stroke in 2019, which medicines was he given?",
    "I took double the time to recover after surgery, what did the note say?",
    "My son is slurring less since speech therapy, which visit?",
    "My chest feels like it did before the surgery",
    "I took five vitamin D capsules this week",
    "My husband is having surgery next week, is the date listed?",
    "I have been cutting back on coffee",
    "I keep hurting my knee, what did the MRI say?",
    "My kid got into the cookies, is his sugar test in the records?",
    "I took a lot of notes at my last visit",
    "My toddler ate some gummies at the party",
    "I don't think my father had a stroke, which visit says so?",
    # after review: taken as prescribed, a strength with its unit, a test that took long
    "I have taken all my medications as prescribed, why is my A1c still high?",
    "I took 8 mg tablets of ondansetron during chemo, is it listed?",
    "The MRI took twice the usual time. Was contrast used?",
]


@pytest.mark.parametrize("question", STILL_QUIET)
def test_e41_ordinary_questions_still_set_nothing_off(question):
    assert emergency.check(question) is None, (question, emergency.check(question))
    assert answer.needs_records(question) is True


# A sign stated in the present after a records question, or next to a dose or "in my
# records" (E33 ruling 1: present tense is `now` wherever it stands).
STATED_NOW_ANYWHERE = [
    ("What did my last ECG show? My husband has chest pain.", "chest_pain"),
    ("What did my last ECG show? My chest is tight.", "chest_pain"),
    ("What did his last ECG show? My dad has crushing chest pain.", "chest_pain"),
    ("Does my record list heart disease? My dad has crushing chest pain.", "chest_pain"),
    ("What did my last chest x-ray say? My lips are blue.", "breathing"),
    ("What did my last CT say? My throat is swollen.", "allergic"),
    ("Which allergies are listed? My throat is swollen.", "allergic"),
    ("What did my last scan show? My mother has slurred speech.", "stroke"),
    ("What did my last visit say? My husband has crushing chest pain.", "chest_pain"),
    ("What did my last ECG show? Chest pain again.", "chest_pain"),
    ("I take 2000 IU of vitamin D and my chest is tight", "chest_pain"),
    ("My husband takes 2000 mg of metformin and has chest pain", "chest_pain"),
    ("My son weighs 2010 grams and his lips are blue", "breathing"),
    ("My dad has chest pain and trouble breathing, his heart medicines are in my records", "chest_pain"),
    ("My wife has slurred speech, her blood thinner is listed in my records", "stroke"),
    ("my husband is short of breath and his inhaler is listed in my records", "breathing"),
]


@pytest.mark.parametrize("question,category", STATED_NOW_ANYWHERE)
def test_e41_a_sign_stated_in_the_present_is_now_wherever_it_stands(question, category):
    found = emergency.check(question)
    assert found is not None, question
    assert found["level"] == "now" and found["headline"] == emergency.HEADLINE, (question, found["level"])
    assert category in found["categories"]
    # a records question in it is still answered, under the notice; a sign alone gets the notice alone
    assert answer.needs_records(question) is found["asks_records"]
    if question.startswith(("What", "Which", "Does")) or "records" in question:
        assert found["asks_records"] is True, question


# The past stays the past: these keep the quiet line.
STILL_PAST = [
    "I fainted in 2019. Which visit covers that?",
    "In 2019, I had chest pain. What did the ECG show?",
    "I have had chest pain before. What did the report say about it?",
    "Which visit was it when my speech was slurred last spring?",
    "Is chest pain listed in my notes?",
    "Does my dad have chest pain listed in my records?",
    "Is short of breath listed as a symptom?",
    "When was my heart attack?",
    "What did the ER note say about my chest pain in 2021?",
]


@pytest.mark.parametrize("question", STILL_PAST)
def test_e41_the_past_still_gets_the_quiet_line(question):
    found = emergency.check(question)
    assert found is not None and found["level"] == "past", (question, found and found["level"])


def test_e41_a_year_is_still_the_past_but_a_dose_of_four_digits_is_not_a_year():
    assert emergency.check("I had chest pain in 2019, what did the ECG show?")["level"] == "past"
    assert emergency.check("I had chest pain 2019, what did the ECG show?")["level"] == "past"
    assert emergency.check("I take 2000 mg of metformin and I can't breathe")["level"] == "now"
    assert emergency.check("I took 1000 mg of tylenol and my throat is closing")["level"] == "now"


def test_e41_check_keeps_its_shape_for_the_other_cards():
    """`check(text) -> dict | None` is called as it is by the interview and onboarding."""
    found = emergency.check("I can't breath")
    assert set(found) == {"level", "categories", "headline", "lines", "asks_records"}
    assert emergency.check("What was my last glucose?") is None
    assert emergency.normalise("I CAN’T  breathe") == "i can't breathe"


# --------------------------------------------------------------- through the routes
ROUTE_CASES = [
    ("I can't breath", "breathing"),
    ("my son cant breath", "breathing"),
    ("I have chest-pain", "chest_pain"),
    ("Is my husband having a stroke?", "stroke"),
    ("My father is slurring his words", "stroke"),
    ("I think I'm having a mini stroke", "stroke"),
    ("I've been cutting myself again", "self_harm"),
    ("I am short of breath right now", "breathing"),
    ("I took a handful of my sleeping pills", "overdose"),
    ("My toddler swallowed some of my pills", "overdose"),
]


def test_e41_the_notice_reaches_screen_and_questions_and_no_model_reads_the_records(harness):
    member = harness.login("member")
    seed(member)
    for question, category in ROUTE_CASES:
        screened = data(member.post("/api/ask/screen", json={"question": question}))
        assert screened["emergency"] and screened["emergency"]["level"] == "now", question
        before = len(harness.fake_ai.calls)
        out = data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))
        turn = out["turn"]
        assert turn["outcome"] == "emergency", (question, turn["outcome"])
        assert turn["emergency"]["level"] == "now" and category in turn["emergency"]["categories"]
        assert len(harness.fake_ai.calls) == before, "no model call: the notice alone is the answer"
        assert not turn["sentences"] and turn["text"] == answer.EMERGENCY_ONLY_TEXT


def test_e41_records_first_then_a_sign_shows_the_red_notice_above_the_answer(harness):
    member = harness.login("member")
    seed(member)
    question = "What did my last visit say? My husband has crushing chest pain."
    harness.fake_ai.add_script(json.dumps({"sentences": [
        {"text": "The visit of 2026-06-18 states Numbness unchanged.", "sources": ["S1"]}],
        "not_in_records": []}))
    turn = data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))["turn"]
    assert turn["emergency"]["level"] == "now" and turn["emergency"]["headline"] == emergency.HEADLINE
    assert turn["ai"]["calls"] == 1, "the records question is still answered under the notice"


# ------------------------------------------------------------- follow-up in view
def _monthly_a1c(member, n=20):
    days = [f"{2025 + (m - 1) // 12}-{(m - 1) % 12 + 1:02d}-15" for m in range(1, n + 1)]
    for i, day in enumerate(days):
        data(member.post("/api/labs/manual", json={"collected_at": day, "panel": "Synthetic Panel", "rows": [
            {"name": "Hemoglobin A1c", "value": f"{5.0 + i / 10:.1f}", "unit": "%", "range": "4.0-5.6"},
            {"name": "Glucose", "value": str(90 + i), "unit": "mg/dL", "range": "70-99"}]}))
    return days


def _lab_keys(prompt):
    import re
    return dict(re.findall(r"<<<(S\d+) \| Lab results \| (\d{4}-\d{2}-\d{2}) \|", prompt))


def test_e41_a_follow_up_keeps_the_record_the_answer_cited_in_view(harness):
    member = harness.login("member")
    days = _monthly_a1c(member)
    newest = days[-1]
    question = "What was my most recent HbA1c result?"
    harness.fake_ai.add_script(json.dumps({"sentences": [], "not_in_records": []}))
    data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))
    keys = {day: key for key, day in _lab_keys(harness.fake_ai.calls[-1]["messages"][1]["content"]).items()}
    harness.fake_ai.add_script(json.dumps({"sentences": [
        {"text": f"The lab results dated {newest} list Hemoglobin A1c: 6.9 %.", "sources": [keys[newest]]}],
        "not_in_records": []}))
    first = data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))
    assert [s["date"] for s in first["turn"]["sources"]] == [newest]
    harness.fake_ai.add_script(json.dumps({"sentences": [], "not_in_records": []}))
    data(member.post("/api/ask/questions", json={"question": "What else does that report say?",
                                                 "thread_id": first["thread_id"]}, headers=TZ))
    shown = set(_lab_keys(harness.fake_ai.calls[-1]["messages"][1]["content"]).values())
    assert newest in shown, "the report the answer came from stays in view"


def test_e41_in_view_lists_the_cited_records_first_then_the_newest_others():
    from balm.lanes.ask import corpus, retrieve

    def rec(ref, day):
        return corpus.Record(ref=ref, card="labs", kind="Lab results", title="Panel", date=day, text=f"A1c on {day}")
    excerpts = [corpus.Excerpt(rec(f"labs:report:r{i}", f"2026-0{i}-01"), 1, 1, f"A1c {i}", key=f"S{i}")
                for i in range(1, 9)]
    cited = [excerpts[2]]                                           # 2026-03-01
    view = answer.in_view(excerpts, cited)
    assert view[0] == "labs:report:r3"
    assert view[1:] == ["labs:report:r8", "labs:report:r7", "labs:report:r6", "labs:report:r5", "labs:report:r4"]
    assert len(view) == retrieve.CARRY
    assert answer.in_view(excerpts, [])[0] == "labs:report:r8", "nothing cited: the newest first"


# ------------------------------------------------------------------- the guard
def _excerpt(text, key="S1", title="Chemistry Panel", day="2026-10-12", card="labs", kind="Lab results"):
    from balm.lanes.ask import corpus
    rec = corpus.Record(ref=f"{card}:x:{key}", card=card, kind=kind, title=title, date=day, text=text)
    return corpus.Excerpt(rec, 1, 1, text, key=key)


HIGH = "Collected: 2026-10-12\nGlucose: 7.2 mmol/L; reference range 3.9-5.5; flagged high"
CRIT = "Collected: 2026-10-12\nPotassium: 6.4 mmol/L; reference range 3.5 - 5.1; flagged critically high"
A1C_OLD = "Collected: 2025-03-10\nHemoglobin A1c: 5.7 %; reference range 4.0-5.6; flagged high"
A1C_NEW = "Collected: 2026-09-15\nHemoglobin A1c: 6.4 %; reference range 4.0-5.6; flagged high"


def test_e41_direction_and_comparison_words_are_not_free():
    from balm.lanes.ask import guard, retrieve
    for word in ("within", "under", "over", "up", "still", "than"):
        assert retrieve.stem(word) not in guard.ALLOW, word
    old = _excerpt(A1C_OLD, "S1", "Metabolic Panel", "2025-03-10")
    new = _excerpt(A1C_NEW, "S2", "Metabolic Panel", "2026-09-15")
    for text, cited in (("The Glucose of 7.2 mmol/L is within the reference range.", [_excerpt(HIGH)]),
                        ("The Potassium of 6.4 mmol/L is under the reference range.", [_excerpt(CRIT)]),
                        ("The Hemoglobin A1c is still over the reference range.", [new]),
                        ("The Hemoglobin A1c is up from 5.7 % to 6.4 %.", [old, new]),
                        ("The Hemoglobin A1c of 6.4 % is higher than 5.7 %.", [old, new])):
        verdict = guard.check(text, cited)
        assert not verdict.ok and verdict.reason == guard.TERM, (text, verdict)
    # the record's own words still carry them
    note = _excerpt("Summary: Blood pressure still above goal; follow up in 3 months.", card="visit", kind="Visit")
    assert guard.check("The visit states Blood pressure still above goal; follow up in 3 months.", [note]).ok


def test_e41_a_false_in_range_sentence_is_not_shown(harness):
    member = harness.login("member")
    data(member.post("/api/labs/manual", json={"collected_at": "2026-10-12", "panel": "Chemistry Panel", "rows": [
        {"name": "Glucose", "value": "7.2", "unit": "mmol/L", "range": "3.9-5.5"}]}))
    harness.fake_ai.add_script(json.dumps({"sentences": [], "not_in_records": []}))
    data(member.post("/api/ask/questions", json={"question": "Was my last glucose high?"}, headers=TZ))
    prompt = harness.fake_ai.calls[-1]["messages"][1]["content"]
    key = next(line[3:].split(" | ")[0] for line in prompt.splitlines() if "Chemistry Panel" in line)
    harness.fake_ai.add_script(json.dumps({"sentences": [
        {"text": "The Glucose of 7.2 mmol/L is within the reference range.", "sources": [key]}],
        "not_in_records": []}))
    turn = data(member.post("/api/ask/questions", json={"question": "Was my last glucose high?"}, headers=TZ))["turn"]
    assert turn["outcome"] == "not_in_records" and turn["sentences"] == []
    assert turn["dropped"]["count"] == 1


def test_e41_latest_and_first_are_checked_against_the_dates_found():
    from balm.lanes.ask import guard
    march = _excerpt("Collected: 2026-03-02\nGlucose: 104 mg/dL\nHemoglobin A1c: 5.8 %", "S1", "Metabolic Panel", "2026-03-02")
    visit = _excerpt("Reason: follow-up of left hand numbness", "S2", "Example Valley Clinic", "2026-06-18",
                     card="visit", kind="Visit")
    sept = _excerpt("Collected: 2026-09-08\nGlucose: 112 mg/dL\nHemoglobin A1c: 6.1 %", "S3", "Metabolic Panel", "2026-09-08")
    by_key = {"S1": march, "S2": visit, "S3": sept}

    def kept(text, *keys):
        out, _ = guard.apply([{"text": text, "sources": list(keys)}], by_key)
        return bool(out)
    assert not kept("The most recent Hemoglobin A1c result was 5.8 % on 2026-03-02.", "S1")
    assert not kept("The latest lab results, dated 2026-03-02, list Hemoglobin A1c: 5.8 %.", "S1")
    assert not kept("The most recent Hemoglobin A1c result was 5.8 % on 2026-03-02.", "S1", "S3")
    assert not kept("The earliest Hemoglobin A1c result on file was 6.1 % on 2026-09-08.", "S3")
    assert kept("The most recent Hemoglobin A1c result was 6.1 % on 2026-09-08.", "S3")
    assert kept("The latest lab results list Hemoglobin A1c: 6.1 %.", "S3")
    assert kept("The first Hemoglobin A1c result on file was 5.8 % on 2026-03-02.", "S1")
    assert kept("The most recent visit, dated 2026-06-18, lists follow-up of left hand numbness.", "S2"), \
        "a newer lab report is not a newer visit"
    assert kept("Hemoglobin A1c was 5.8 % on 2026-03-02.", "S1"), "no word of order, nothing to check"
    older_visit = _excerpt("Reason: numbness", "S4", "Example Valley Clinic", "2026-02-03", card="visit", kind="Visit")
    by_key["S4"] = older_visit
    assert not kept("The most recent visit in the records is dated 2026-02-03.", "S4")
    assert kept("The most recent visit in the records is dated 2026-06-18.", "S2")


def test_e41_the_page_example_question_does_not_show_an_older_result_as_the_most_recent(harness):
    member = harness.login("member")
    seed(member)
    question = "What was my most recent HbA1c result?"
    harness.fake_ai.add_script(json.dumps({"sentences": [], "not_in_records": []}))
    data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))
    keys = {day: key for key, day in _lab_keys(harness.fake_ai.calls[-1]["messages"][1]["content"]).items()}
    harness.fake_ai.add_script(json.dumps({"sentences": [
        {"text": "The most recent Hemoglobin A1c result was 5.8 % on 2026-03-02.", "sources": [keys["2026-03-02"]]},
        {"text": "The most recent Hemoglobin A1c result was 6.1 % on 2026-09-08.", "sources": [keys["2026-09-08"]]}],
        "not_in_records": []}))
    turn = data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))["turn"]
    assert turn["text"] == "The most recent Hemoglobin A1c result was 6.1 % on 2026-09-08."
    assert turn["dropped"]["count"] == 1 and turn["outcome"] == "answered"


def test_e41_numbers_keep_their_sign_and_their_own_test():
    from balm.lanes.ask import guard
    dexa = _excerpt("Collected: 2026-09-08\nDEXA lumbar spine T-score: -2.6", day="2026-09-08")
    base = _excerpt("Collected: 2026-09-08\nBase excess: 2.5 mmol/L", day="2026-09-08")
    crit = _excerpt("Collected: 2026-09-08\nPotassium: 6.4 mmol/L; reference range 3.5 - 5.1; flagged critically high",
                    day="2026-09-08")
    two = _excerpt("Collected: 2026-09-08\nGlucose: 104 mg/dL; reference range 70-99\nHemoglobin A1c: 5.8 %",
                   day="2026-09-08")
    med = _excerpt("Medicine: Metformin\nDose: 500 mg\nSchedule: 1 tablet with the evening meal",
                   card="meds", kind="Medicine", title="Metformin", day="2026-06-20")
    wrong = [
        ("The DEXA lumbar spine T-score dated 2026-09-08 was 2.6.", dexa),
        ("The base excess dated 2026-09-08 was -2.5 mmol/L.", base),
        ("The lab results dated 2026-09-08 list Potassium: 5.1 mmol/L.", crit),
        ("The lab results dated 2026-09-08 list Potassium: 3.5 mmol/L.", crit),
        ("The lab results dated 2026-09-08 list Glucose: 5.8 mg/dL.", two),
        ("The lab results dated 2026-09-08 list Hemoglobin A1c: 104 %.", two),
    ]
    for text, cited in wrong:
        verdict = guard.check(text, [cited])
        assert not verdict.ok and verdict.reason == guard.NUMBER, (text, verdict)
    right = [
        ("The DEXA lumbar spine T-score dated 2026-09-08 was -2.6.", dexa),
        ("The DEXA lumbar spine T-score dated 2026-09-08 was −2.6.", dexa),
        ("The base excess dated 2026-09-08 was 2.5 mmol/L.", base),
        ("The lab results dated 2026-09-08 list Potassium: 6.4 mmol/L; reference range 3.5 - 5.1; flagged "
         "critically high.", crit),
        ("The Potassium of 6.4 mmol/L dated 2026-09-08 is flagged critically high, with a reference range of "
         "3.5 - 5.1.", crit),
        ("The lab results dated 2026-09-08 list Glucose: 104 mg/dL and Hemoglobin A1c: 5.8 %.", two),
        ("Glucose and Hemoglobin A1c were 104 mg/dL and 5.8 % on 2026-09-08.", two),
        ("The medicine Metformin 500 mg is listed, 1 tablet with the evening meal.", med),
        ("The medicine list shows Metformin, dose 500 mg.", med),
    ]
    for text, cited in right:
        verdict = guard.check(text, [cited])
        assert verdict.ok, (text, verdict)


def test_e41_a_range_bound_said_as_the_value_is_not_shown(harness):
    member = harness.login("member")
    data(member.post("/api/labs/manual", json={"collected_at": "2026-09-08", "panel": "Chemistry Panel", "rows": [
        {"name": "Potassium", "value": "6.4", "unit": "mmol/L", "range": "3.5-5.1"}]}))
    harness.fake_ai.add_script(json.dumps({"sentences": [], "not_in_records": []}))
    question = "What was my last potassium?"
    data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))
    prompt = harness.fake_ai.calls[-1]["messages"][1]["content"]
    key = next(line[3:].split(" | ")[0] for line in prompt.splitlines() if "Chemistry Panel" in line)
    harness.fake_ai.add_script(json.dumps({"sentences": [
        {"text": "The lab results dated 2026-09-08 list Potassium: 5.1 mmol/L.", "sources": [key]}],
        "not_in_records": []}))
    turn = data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))["turn"]
    assert turn["sentences"] == [] and turn["dropped"]["reasons"] == {"number": 1}


def test_e41_a_sentence_may_not_deny_what_the_record_states():
    """KNOWN §4: "Malignancy ruled out" passed a record that states malignancy."""
    from balm.lanes.ask import guard
    report = _excerpt("Findings: a 9 mm lobulated fluid-signal lesion, most consistent with a ganglion cyst. "
                      "No fracture.", card="records", kind="Document", title="MRI report")
    biopsy = _excerpt("Pathology: the biopsy states malignancy in the left breast.", card="records",
                      kind="Document", title="Pathology report")
    for text, cited in (("The report notes no ganglion cyst.", report),
                        ("The report states the lesion is not a ganglion cyst.", report),
                        ("The pathology report states malignancy ruled out.", biopsy),
                        ("The biopsy states no malignancy in the left breast.", biopsy)):
        verdict = guard.check(text, [cited])
        assert not verdict.ok and verdict.reason in (guard.NEGATION, guard.TERM), (text, verdict)
    assert guard.check("The report notes no ganglion cyst.", [report]).reason == guard.NEGATION
    negative = _excerpt("Pathology: negative for malignancy. Margins clear.", card="records", kind="Document",
                        title="Pathology report")
    ruled = _excerpt("Impression: malignancy ruled out.", card="records", kind="Document", title="Pathology report")
    for text, cited in (("The report states no fracture.", report),
                        ("The report notes a ganglion cyst and no fracture.", report),
                        ("The pathology report states negative for malignancy.", negative),
                        ("The pathology report states negative for malignancy; margins clear.", negative),
                        ("The pathology report states malignancy ruled out.", ruled)):
        verdict = guard.check(text, [cited])
        assert verdict.ok, (text, verdict)


def test_e41_a_dose_stays_with_its_own_medicine():
    from balm.lanes.ask import guard
    metformin = _excerpt("Medicine: Metformin\nDose: 500 mg\nRoute: oral", "S1", card="meds", kind="Medicine",
                         title="Metformin", day="2026-06-20")
    lisinopril = _excerpt("Medicine: Lisinopril\nDose: 10 mg\nRoute: oral", "S2", card="meds", kind="Medicine",
                          title="Lisinopril", day="2024-03-11")
    both = [metformin, lisinopril]
    assert guard.check("The medicine list shows Metformin 500 mg and Lisinopril 10 mg.", both).ok
    for text in ("The medicine list shows Metformin 10 mg.", "The medicine list shows Lisinopril 500 mg.",
                 "The medicine list shows Metformin 10 mg and Lisinopril 500 mg."):
        verdict = guard.check(text, both)
        assert not verdict.ok and verdict.reason == guard.NUMBER, (text, verdict)


# --------------------------------------------------------- a question in parts
def _ago(days):
    from datetime import date, timedelta
    return (date.today() - timedelta(days=days)).isoformat()


def _shown(harness):
    user = next(m["content"] for m in harness.fake_ai.calls[-1]["messages"] if m["role"] == "user")
    return [line for line in user.splitlines() if line.startswith("<<<S")]


def test_e41_each_part_of_a_compound_question_finds_its_own_records(harness):
    member = harness.login("member")
    data(member.post("/api/meds/meds", json={"name": "Metformin", "dose": "500 mg", "route": "oral",
                                             "schedule": "twice daily with meals"}, headers=TZ))
    data(member.post("/api/labs/manual", json={"collected_at": _ago(70), "panel": "Thyroid Panel", "rows": [
        {"name": "TSH", "value": "2.6", "unit": "mIU/L", "range": "0.4-4.0"}]}, headers=TZ))
    data(member.post("/api/visit/visits", json={"visit_date": _ago(70), "facility": "Synthetic Family Medicine",
                                                "reason": "Diabetes check", "summary": "Metformin continued."},
                     headers=TZ))
    data(member.post("/api/visit/visits", json={"visit_date": _ago(30), "facility": "Synthetic Walk-In Clinic",
                                                "reason": "Left ankle pain after a fall",
                                                "summary": "Ankle X-ray showed no fracture."}, headers=TZ))
    harness.fake_ai.default_text = json.dumps({"sentences": [], "not_in_records": []})
    question = "What dose of metformin do I take, when was my last visit, and what was my most recent TSH?"
    data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))
    shown = _shown(harness)
    assert any("Walk-In" in x for x in shown), shown
    assert any("Metformin" in x for x in shown) and any("Thyroid Panel" in x for x in shown)
    older = next(line[3:].split(" | ")[0] for line in shown if "Family Medicine" in line)
    harness.fake_ai.add_script(json.dumps({"sentences": [
        {"text": f"The most recent visit in the records is dated {_ago(70)}.", "sources": [older]}],
        "not_in_records": []}))
    turn = data(member.post("/api/ask/questions", json={"question": question}, headers=TZ))["turn"]
    assert _ago(70) not in turn["text"], "an older visit is not shown as the last one"


def test_e41_a_question_in_one_part_retrieves_as_before():
    from balm.lanes.ask import corpus, retrieve
    from ask_synth import full_source
    cp = corpus.build(full_source())
    for question in ("When was my last visit?", "Which of my medicines were started this year?",
                     "What dose of metformin is on my medicine list, and when was it started?"):
        found = retrieve.search(cp, question, "2026-11-10")
        assert found.excerpts, question
    refs = [e.record.ref for e in retrieve.search(cp, "What dose of metformin is on my medicine list, and when was "
                                                      "it started?", "2026-11-10").excerpts]
    assert "meds:med:m1" in refs


# ------------------------------------------------------------ the answer's tail
def test_e41_a_model_that_finds_no_answer_is_not_said_to_have_failed_the_checks(harness):
    member = harness.login("member")
    seed(member)
    harness.fake_ai.add_script(json.dumps({"sentences": [], "not_in_records": ["blood type"]}))
    turn = data(member.post("/api/ask/questions", json={"question": "What is my blood type, per my visits?"},
                            headers=TZ))["turn"]
    assert turn["outcome"] == "not_in_records" and turn["dropped"]["count"] == 0
    assert turn["note"] == answer.NO_ANSWER_NOTE and turn["note"] != answer.NOTHING_KEPT_NOTE
    assert "passed BALM's checks" not in turn["note"]


def test_e41_under_an_emergency_notice_no_where_this_belongs_pointers(harness):
    member = harness.login("member")
    seed(member)
    harness.fake_ai.add_script(json.dumps({"sentences": [], "not_in_records": []}))
    turn = data(member.post("/api/ask/questions", json={
        "question": "What did my last visit say? My husband has crushing chest pain."}, headers=TZ))["turn"]
    assert turn["emergency"]["level"] == "now" and turn["outcome"] == "not_in_records"
    assert turn["pointers"] == []
    none_found = data(member.post("/api/ask/questions", json={
        "question": "My husband has chest pain, when was his last colonoscopy?"}, headers=TZ))["turn"]
    assert none_found["emergency"]["level"] == "now" and none_found["pointers"] == []
    # without an emergency the pointers stay
    quiet = data(member.post("/api/ask/questions", json={"question": "When was my last colonoscopy?"},
                             headers=TZ))["turn"]
    assert [p["card"] for p in quiet["pointers"]] == ["swarm", "lit-team", "careteam"]


# ------------------------------------------------- what is asked and how it is told
def test_e41_a_question_about_past_results_is_not_refused_as_a_prediction():
    from balm.lanes.ask import intent
    for question in ("Did my A1c get worse?", "Did my cholesterol get better last year?",
                     "Did my kidney function get worse after the surgery?", "Has my A1c gotten worse?",
                     "Have my numbers gotten better since March?", "Did I get better after the surgery?"):
        assert intent.classify(question) == intent.DIAGNOSIS, question
    for question in ("Will my A1c get worse?", "Is my A1c getting worse?", "Am I going to get better?",
                     "Will it get worse?"):
        assert intent.classify(question) == intent.PREDICTION, question
    assert intent.classify("Did my A1c get worse, and will it get better?") == intent.PREDICTION


def test_e41_the_model_is_told_to_write_in_english_in_the_records_words():
    prompt = answer.SYSTEM
    assert "Write in English" in prompt
    messages = answer.build_messages("Quelle est la dose de metformine que je prends ?", [], "2026-11-10")
    assert messages[0]["content"] == answer.SYSTEM


# ------------------------------------------------------------------ the store
@pytest.mark.parametrize("scope", ["store", "ai_processing", "swarm"])
def test_e41_a_consent_withdrawn_while_the_model_writes_keeps_nothing(harness, scope):
    from balm.core import consent as consent_mod
    from balm.core import db
    member = harness.login("member")
    uid = member.user["id"]
    seed(member)
    real = harness.fake_ai.chat

    def withdraw_while_writing(messages, **kw):
        consent_mod.set_consent(uid, scope, False, actor_id=uid)
        return real(messages, **kw)
    harness.fake_ai.chat = withdraw_while_writing
    harness.fake_ai.add_script(json.dumps({"sentences": [
        {"text": "The visit of 2026-02-03 lists the reason as numbness and tingling in the left hand for two weeks.",
         "sources": ["S1"]}], "not_in_records": []}))
    try:
        out = data(member.post("/api/ask/questions", json={"question": "When did my numbness start?"}, headers=TZ))
    finally:
        harness.fake_ai.chat = real
    assert out["saved"] is False and out["turn"]["id"] is None
    assert db.get_db().execute("SELECT COUNT(*) FROM ask_turns WHERE user_id=?", (uid,)).fetchone()[0] == 0
    assert out["turn"]["outcome"] in ("answered", "not_in_records"), "the answer is still shown, once"


def test_e41_a_crisis_notice_alone_does_not_list_physical_emergencies():
    alone = emergency.check("I keep thinking about ending my life")
    assert alone["categories"] == ["self_harm"]
    assert alone["lines"] == [emergency.CRISIS_LINE, emergency.CANNOT_HELP]
    assert emergency.GENERAL_LINE not in alone["lines"] and "911" in alone["headline"]
    both = emergency.check("I took too many pills because I want to die")
    assert both["lines"] == [emergency.CRISIS_LINE, emergency.POISON_LINE, emergency.GENERAL_LINE,
                             emergency.CANNOT_HELP]
    assert emergency.check("I have chest pain")["lines"] == [emergency.GENERAL_LINE, emergency.CANNOT_HELP]


# ------------------------------------------------------------------- spelling
def test_e41_a_misspelled_subject_is_named_with_the_word_the_records_hold(harness):
    member = harness.login("member")
    for day, value in ((_ago(500), "236"), (_ago(70), "201")):
        data(member.post("/api/labs/manual", json={"collected_at": day, "panel": "Lipid Panel", "rows": [
            {"name": "Total Cholesterol", "value": value, "unit": "mg/dL", "range": "100-199"}]}, headers=TZ))
    before = len(harness.fake_ai.calls)
    turn = data(member.post("/api/ask/questions", json={"question": "wat was my cholestrol last time?"},
                            headers=TZ))["turn"]
    assert len(harness.fake_ai.calls) == before and turn["outcome"] == "not_in_records"
    assert turn["text"] != answer.NOT_IN_RECORDS_TEXT
    assert "“cholestrol”" in turn["text"] and "“cholesterol”" in turn["text"]
    assert turn["pointers"] == []
    # a word the records simply do not hold is still "do not say"
    plain = data(member.post("/api/ask/questions", json={"question": "When was my last colonoscopy?"},
                             headers=TZ))["turn"]
    assert plain["text"] == answer.NOT_IN_RECORDS_TEXT and plain["pointers"]


def test_e41_near_words_are_one_or_two_letters_off_and_quick():
    import time
    from balm.lanes.ask import corpus, retrieve
    text = " ".join(f"word{chr(97 + i % 26)}{chr(97 + (i // 26) % 26)}{chr(97 + (i // 676) % 26)}xyz"
                    for i in range(6000)) + " cholesterol metformin lisinopril"
    rec = corpus.Record(ref="records:document:d1", card="records", kind="Document", title="Notes", date="",
                        text=text)
    cp = corpus.Corpus(records=[rec], excerpts=[corpus.Excerpt(rec, 1, 1, text)])
    started = time.perf_counter()
    near = retrieve.near_words(cp, "what dose of metformine and lisinipril, and my cholestrol, and my colonoscopy?")
    assert time.perf_counter() - started < 0.5
    # "metformine" shares its stem with "metformin": retrieval finds that one itself
    assert near == [("lisinipril", "lisinopril"), ("cholestrol", "cholesterol")], near
    assert retrieve.near_words(cp, "When was my colonoscopy?") == []
    assert retrieve.near_words(cp, "what about metformin?") == [], "a word the records hold is no typo"


def _many_threads(member, monkeypatch, n):
    from balm.core import crypto, db
    from balm.lanes.ask import store
    clock = iter(range(100_000))

    def stamp():
        day, rest = divmod(next(clock), 24 * 60)
        return "2026-11-%02dT%02d:%02d:00+00:00" % (1 + day, rest // 60, rest % 60)
    monkeypatch.setattr(store.db_mod, "now_iso", stamp)
    uid = member.user["id"]
    st = store.Store(uid, db.get_db(), crypto.keyring.for_user(uid))
    return [st.add(None, {"outcome": "not_in_records", "question": f"Synthetic question {i}?"})["thread_id"]
            for i in range(n)]


def test_e41_every_conversation_can_be_listed_page_by_page(harness, monkeypatch):
    from balm.lanes.ask import store
    member = harness.login("member")
    made = _many_threads(member, monkeypatch, store.LIST_CAP + 1)
    oldest = made[0]
    first = data(member.get("/api/ask/threads"))
    assert first["count"] == store.LIST_CAP and oldest not in {t["thread_id"] for t in first["threads"]}
    assert first["next"] == first["threads"][-1]["thread_id"]
    rest = data(member.get(f"/api/ask/threads?before={first['next']}"))
    assert [t["thread_id"] for t in rest["threads"]] == [oldest] and "next" not in rest
    assert data(member.get(f"/api/ask/threads/{oldest}"))["turns"]
    data(member.delete(f"/api/ask/threads/{oldest}"))
    assert member.get("/api/ask/threads?before=0123456789abcdef").status_code == 404
    assert member.get("/api/ask/threads?before=not-a-cursor").status_code == 404


def test_e41_the_page_starts_with_thirty_and_says_when_more_remain(harness, monkeypatch):
    from balm.lanes.ask import routes
    member = harness.login("member")
    _many_threads(member, monkeypatch, routes.THREADS_ON_PAGE + 1)
    overview = data(member.get("/api/ask/overview"))
    assert len(overview["threads"]) == routes.THREADS_ON_PAGE
    assert overview["threads_next"] == overview["threads"][-1]["thread_id"]
    older = data(member.get(f"/api/ask/threads?before={overview['threads_next']}"))
    assert len(older["threads"]) == 1
    few = harness.login("member")
    _many_threads(few, monkeypatch, 2)
    assert data(few.get("/api/ask/overview"))["threads_next"] is None


def test_e41_a_denial_ends_at_and_and_generic_titles_bind_nothing():
    from balm.lanes.ask import guard
    report = _excerpt("Findings: mild flattening of the median nerve in the carpal tunnel. No fracture.",
                      card="records", kind="Document", title="MRI report")
    assert guard.check("The report states no fracture and mild flattening of the median nerve.", [report]).ok
    dislocated = _excerpt("Findings: dislocation of the left shoulder. No fracture.", card="records",
                          kind="Document", title="X-ray report")
    verdict = guard.check("The report states no fracture or dislocation.", [dislocated])
    assert not verdict.ok and verdict.reason == guard.NEGATION
    plain = _excerpt("Collected: 2026-09-08\nPotassium: 4.1 mmol/L", "S1", "Lab report", "2026-09-08")
    panel = _excerpt("Collected: 2026-09-08\nGlucose: 112 mg/dL", "S2", "Metabolic Panel", "2026-09-08")
    assert guard.check("The lab results dated 2026-09-08 list Glucose: 112 mg/dL.", [plain, panel]).ok
    clinic = _excerpt("Summary: Metformin continued. Fasting glucose 112 mg/dL discussed.", "S3",
                      "Visit at Synthetic Family Medicine", "2026-06-18", card="visit", kind="Visit")
    med = _excerpt("Medicine: Metformin\nDose: 500 mg", "S4", "Metformin", "2026-06-20", card="meds", kind="Medicine")
    assert guard.check("At the Synthetic Family Medicine visit, the medicine list shows Metformin 500 mg.",
                       [clinic, med]).ok
