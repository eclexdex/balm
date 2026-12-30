"""The guard: a sentence is shown only when the excerpts it cites carry it.
Supported, unsupported and partly supported sentences. Synthetic data only."""
from __future__ import annotations

import pytest

from balm.lanes.ask import corpus, guard, retrieve

from ask_synth import TODAY, full_source


@pytest.fixture(scope="module")
def keyed():
    """Every excerpt of the synthetic person, keyed by its record ref."""
    cp = corpus.build(full_source())
    return {e.record.ref: e for e in cp.excerpts}


def check(keyed, text, *refs):
    return guard.check(text, [keyed[r] for r in refs])


VISIT, VISIT2, MED, LAB, STUDY, REPORT = (
    "visit:visit:v1", "visit:visit:v2", "meds:med:m1", "labs:report:r2", "imaging:study:s1", "records:document:d1")

SUPPORTED = [
    ("The visit of 2026-02-03 lists the reason as numbness and tingling in the left hand for two weeks.", [VISIT]),
    ("At the visit on 2026-02-03, the record states the reason for the visit was \"numbness and tingling in "
     "the left hand for two weeks.\"", [VISIT]),
    ("Your visit on February 3, 2026 at Example Valley Clinic mentions numbness in the thumb and index finger.", [VISIT]),
    ("A ankle splint was advised at the visit dated 3 February 2026.", [VISIT]),
    ("Metformin was started on 2026-06-20.", [MED]),
    ("Metformin is listed as 500 mg, oral, 1 tablet with the evening meal, started 2026-06-20, status: current.", [MED]),
    ("Your Hemoglobin A1c was 6.1 %, collected on 2026-09-08, with a reference range of 4.0-5.6 and flagged high.", [LAB]),
    ("Your most recent HbA1c result was 6.1 % on 2026-09-08.", [LAB]),              # an abbreviation of the record's own name
    ("Glucose was 112 mg/dL on 2026-09-08, flagged high; the reference range is 70-99.", [LAB]),
    ("The MRI report says there is a 9 mm lobulated fluid-signal lesion at the volar ankle, most consistent "
     "with a ganglion cyst.", [REPORT]),
    ("The report states no fracture.", [REPORT]),                                    # a negation the record itself makes
    ("Your last MRI was dated 2026-10-02, an MRI ANKLE LEFT with and without CONTRAST.", [STUDY]),
    ("Your note on this study says the radiologist told you by phone it is probably a cyst.", [STUDY]),
    ("The visit in February 2026 mentions numbness, and the visit on 2026-06-18 says numbness unchanged.", [VISIT, VISIT2]),
    ("In 2026 a visit lists numbness in the left hand.", [VISIT]),
    ("The findings noted a 9 mm lesion at the volar ankle, mild flattening of the median nerve in the carpal "
     "tunnel, and no fracture.", [REPORT]),                                           # the record's "no" is kept
    ("The follow-up for a nerve conduction study, due 2026-03-03, is not marked done.", [VISIT]),
    ("The Hemoglobin A1c of 6.1 % is flagged high; the reading is not yet confirmed.", [LAB]),
    ("You have a visit on 2026-02-03 at Example Valley Clinic.", [VISIT]),            # about a record, not a condition
]

UNSUPPORTED = [
    # (sentence, cited refs, reason)
    ("You have carpal tunnel syndrome.", [VISIT], guard.ABOUT_YOU),                  # a diagnosis in its own voice
    ("The visit lists carpal tunnel syndrome.", [VISIT], guard.TERM),                # a diagnosis the record does not make
    ("You have a ganglion cyst.", [REPORT], guard.ABOUT_YOU),                        # even when the record names it
    ("You are diabetic.", [LAB], guard.ABOUT_YOU),
    ("You had numbness in the left hand.", [VISIT], guard.ABOUT_YOU),
    ("The report says there is a fracture.", [REPORT], guard.NEGATION),              # the record says "No fracture"
    ("The MRI found a fracture of the ankle.", [REPORT], guard.NEGATION),
    ("The nerve conduction study was done.", [VISIT], guard.NEGATION),               # "(not marked done)"
    ("The Hemoglobin A1c reading of 6.1 % is confirmed.", [LAB], guard.NEGATION),    # "reading not yet confirmed"
    ("The numbness is caused by diabetes.", [VISIT], guard.TERM),
    ("The numbness started on 2026-01-15.", [VISIT], guard.DATE),                    # a date that is not in the record
    ("The visit was in April 2026.", [VISIT], guard.DATE),
    ("The visit was in 2025.", [VISIT], guard.DATE),
    ("Metformin 850 mg was started on 2026-06-20.", [MED], guard.NUMBER),            # a wrong dose
    ("Your Hemoglobin A1c was 7.2 % on 2026-09-08.", [LAB], guard.NUMBER),
    ("Glucose was 112 mg/dL, which is 13 above the range.", [LAB], guard.NUMBER),    # arithmetic of its own
    ("Your glucose is normal.", [LAB], guard.TERM),                                  # a judgement the record does not make
    ("Your glucose is abnormal.", [LAB], guard.TERM),                                # "abnormal" is not "flagged high"
    ("The lesion is malignant.", [REPORT], guard.TERM),
    ("The lesion is likely benign.", [REPORT], guard.TERM),
    ("The MRI shows a tear of the ligament.", [REPORT], guard.TERM),
    ("There is no cyst.", [VISIT], guard.TERM),                                      # an absence the record does not state
    ("The numbness will improve with the splint.", [VISIT], guard.TERM),             # a prediction
    ("Metformin should be taken with the evening meal.", [MED], guard.TERM),         # "should" is not in the record
    ("You should wear the ankle splint at night.", [VISIT], guard.ADVICE),
    ("I recommend asking about a nerve conduction study.", [VISIT], guard.ADVICE),
    ("Talk to your doctor about the numbness.", [VISIT], guard.ADVICE),
    ("You do not have a fracture.", [REPORT], guard.ABOUT_YOU),
    ("You may have a ganglion cyst.", [REPORT], guard.ABOUT_YOU),
    ("The lesion is 9 mm, which means it is a ganglion cyst.", [REPORT], guard.ABOUT_YOU),
    ("The visit of 2026-02-03 lists numbness.", [], guard.NO_SOURCE),                # true, but it names no record
    ("Metformin was started on 2026-06-20.", [VISIT], guard.DATE),                   # true, but not in the record it names
    ("Metformin is on the list.", [VISIT], guard.TERM),
    ("The cyst is 9 mm, and that is probably harmless.", [REPORT], guard.ABOUT_YOU),  # its own reading, not a quote
    ("", [VISIT], guard.SHAPE),
    ("word " * 200, [VISIT], guard.SHAPE),
]

PARTLY = [
    # right record and subject, one thing of its own added
    ("The visit of 2026-02-03 lists numbness and tingling in the left hand, and weakness of grip.", [VISIT], guard.TERM),
    ("Metformin 500 mg was started on 2026-06-20 and stopped on 2026-08-01.", [MED], guard.DATE),
    ("Hemoglobin A1c was 6.1 % and glucose was 118 mg/dL on 2026-09-08.", [LAB], guard.NUMBER),
    ("The report describes a 9 mm lesion at the volar ankle that needs surgery.", [REPORT], guard.TERM),
    ("Numbness was noted on 2026-02-03 and again on 2026-06-18.", [VISIT], guard.DATE),  # second fact from a record not cited
]


@pytest.mark.parametrize("text,refs", SUPPORTED)
def test_a_sentence_the_cited_record_carries_is_kept(keyed, text, refs):
    verdict = check(keyed, text, *refs)
    assert verdict.ok, (text, verdict.reason, verdict.missing)


@pytest.mark.parametrize("text,refs,reason", UNSUPPORTED)
def test_a_sentence_the_cited_record_does_not_carry_is_dropped(keyed, text, refs, reason):
    verdict = check(keyed, text, *refs)
    assert not verdict.ok and verdict.reason == reason, (text, verdict.reason, verdict.missing)


@pytest.mark.parametrize("text,refs,reason", PARTLY)
def test_a_partly_supported_sentence_is_dropped_whole(keyed, text, refs, reason):
    verdict = check(keyed, text, *refs)
    assert not verdict.ok and verdict.reason == reason, (text, verdict.reason, verdict.missing)


def test_the_second_half_is_kept_once_its_own_record_is_cited(keyed):
    text = "Numbness was noted on 2026-02-03 and again on 2026-06-18."
    assert not check(keyed, text, VISIT).ok
    assert check(keyed, text, VISIT, VISIT2).ok


def by_key(keyed, *refs):
    out = {}
    for n, ref in enumerate(refs, 1):
        keyed[ref].key = f"S{n}"
        out[f"S{n}"] = keyed[ref]
    return out


def test_apply_keeps_supported_sentences_and_counts_the_rest_without_keeping_their_text(keyed):
    excerpts = by_key(keyed, VISIT, MED, LAB)
    kept, dropped = guard.apply([
        {"text": "The visit of 2026-02-03 lists numbness and tingling in the left hand. [S1]", "sources": []},
        {"text": "Metformin was started on 2026-06-20.", "sources": ["S2", "S9"]},        # one key is not an excerpt
        {"text": "Hemoglobin A1c was 6.1 % on 2026-09-08 (S3).", "sources": "S3"},
        {"text": "You have carpal tunnel syndrome.", "sources": ["S1"]},
        {"text": "Glucose was 140 mg/dL.", "sources": ["S3"]},
        {"text": "This sentence names nothing.", "sources": []},
        {"text": "It names an excerpt that was never retrieved.", "sources": ["S7"]},
        {"no_text": True},
        "A bare string with no source",
        {"text": "Metformin was started on 2026-06-20.", "sources": ["S2"]},              # a repeat
    ], excerpts)
    assert kept == [
        {"text": "The visit of 2026-02-03 lists numbness and tingling in the left hand.", "sources": ["S1"]},
        {"text": "Metformin was started on 2026-06-20.", "sources": ["S2"]},
        {"text": "Hemoglobin A1c was 6.1 % on 2026-09-08.", "sources": ["S3"]},
    ]
    assert dropped == {"count": 6, "reasons": {guard.ABOUT_YOU: 1, guard.NUMBER: 1, guard.NO_SOURCE: 3, guard.SHAPE: 1}}
    assert "carpal" not in str(dropped) and "140" not in str(dropped)


def test_apply_bounds_the_answer_and_survives_junk(keyed):
    excerpts = by_key(keyed, MED)
    many = [{"text": f"Metformin was started on 2026-06-20{'.' * (n + 1)}", "sources": ["S1"]} for n in range(10)]
    kept, dropped = guard.apply(many, excerpts)
    assert len(kept) == guard.MAX_SENTENCES and dropped["count"] == 10 - guard.MAX_SENTENCES
    for junk in (None, "text", 7, {"sentences": []}, [None, 3, [], {}]):
        kept, dropped = guard.apply(junk, excerpts)
        assert kept == []


def test_inline_marks_are_read_as_sources_and_taken_out_of_the_text():
    assert guard.split_keys("Metformin was started [S2].") == ("Metformin was started.", ["S2"])
    assert guard.split_keys("Both visits (S1, S3) mention it [S4]")[1] == ["S1", "S3", "S4"]
    assert guard.split_keys("A dose of 5 mg [see note]") == ("A dose of 5 mg [see note]", [])


def test_dates_are_compared_as_dates_whatever_their_spelling():
    assert guard.dates_in("on 2026-02-03")[0] == [(2026, 2, 3)]
    assert guard.dates_in("February 3, 2026")[0] == [(2026, 2, 3)]
    assert guard.dates_in("3 Feb 2026")[0] == [(2026, 2, 3)]
    assert guard.dates_in("02/03/2026")[0] == [(2026, 2, 3)]
    assert guard.dates_in("in February 2026")[0] == [(2026, 2, None)]
    assert guard.dates_in("in 2026")[0] == [(2026, None, None)]
    assert guard.dates_in("in February")[0] == [(None, 2, None)]
    assert guard.dates_in("it may help")[0] == [], "'may' alone is a word, not a month"
    assert guard.dates_in("a dose of 2000 units")[0] == [(2000, None, None)], "a year-shaped number is held as one, both sides"
    found, rest = guard.dates_in("Seen on 2026-02-03 for 2 weeks")
    assert found == [(2026, 2, 3)] and "2026" not in rest and "2" in rest


def test_a_day_of_the_month_is_not_a_dose(keyed):
    # the record is dated 2026-06-20; "20 mg" must not be carried by that 20
    assert check(keyed, "Metformin 20 mg is listed.", MED).reason == guard.NUMBER
    assert check(keyed, "Metformin 500 mg is listed.", MED).ok
    assert check(keyed, "Metformin 500mg is listed.", MED).ok, "a number glued to its unit"
    assert check(keyed, "Metformin 0500 mg is listed.", MED).ok and check(keyed, "A reference range of 4-5.6.", LAB).ok


def test_only_the_same_word_carries_a_word(keyed):
    assert guard._same("diagnosis", "diagnos") and guard._same("fractur", "fractur")
    assert not guard._same("normal", "abnormal") and not guard._same("hypoglycemia", "hyperglycemia")
    assert not guard._same("metformin", "metoprolol") and not guard._same("positive", "position")
    support = guard.Support([keyed[LAB]])
    assert support.has_word("flagged") and support.has_word("high") and support.has_word("hba1c")
    assert not support.has_word("low") and not support.has_word("normal") and not support.has_word("diabetes")
    assert support.has_word("mg/dl") and not support.has_word("mmol/l")
    assert not guard.Support([keyed[VISIT]]).has_word("hba1c"), "an abbreviation needs the record to hold the thing"


def test_the_free_words_hold_no_negation_modal_judgement_or_comparison():
    for word in ("no", "not", "never", "without", "none", "done", "should", "must", "will", "may", "might", "could", "can",
                 "normal", "abnormal", "likely", "probably", "serious", "safe", "because", "due", "more", "less",
                 "higher", "lower", "better", "worse", "all", "every", "only", "always", "two", "three"):
        assert retrieve.stem(word) not in guard.ALLOW, word
    for word in ("your", "record", "shows", "dated", "earliest", "mentions", "the", "on", "and"):
        assert retrieve.stem(word) in guard.ALLOW, word


def test_what_the_model_calls_missing_may_only_repeat_the_question():
    question = "When did my numbness start, and what is my blood type?"
    assert guard.missing_parts(["when the numbness started", "blood type", "What is my blood type?"], question) == [
        "when the numbness started", "blood type", "What is my blood type?"][:guard.MAX_MISSING]
    assert guard.missing_parts(["whether you have multiple sclerosis", "the cause, which is likely diabetes",
                                "you should see a neurologist", 7, None, "x" * 500], question) == []
    assert guard.missing_parts(["blood type", "Blood type."], question) == ["blood type"]
    assert guard.missing_parts(None, question) == [] and guard.missing_parts("blood type", question) == []
    assert TODAY  # fixtures loaded


def test_every_reason_has_plain_words():
    assert set(guard.REASON_WORDS) == {guard.NO_SOURCE, guard.NUMBER, guard.DATE, guard.TERM, guard.NEGATION,
                                       guard.ADVICE, guard.ABOUT_YOU, guard.SHAPE, "context"}


def test_a_denial_reaches_only_its_own_clause(keyed):
    """"No fracture" denies the fracture, not the cyst named after the full stop."""
    support = guard.Support([keyed[REPORT]])
    assert support.only_denied("fracture") and not support.only_denied("cyst") and not support.only_denied("lesion")
    assert not support.only_denied("absent-word")
    assert guard.Support([keyed[STUDY]]).only_denied("contrast"), "'with and without contrast' as the record writes it"
    assert check(keyed, "It was an MRI of the ankle with and without contrast.", STUDY).ok
    assert check(keyed, "The MRI was done with contrast only.", STUDY).reason in (guard.NEGATION, guard.TERM)
