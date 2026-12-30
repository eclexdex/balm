"""Words the image read turns into stored values and notices (bug scan of
2026-11-22, S6 and S7; ERRATA E19).

S6. A model's answer to a fixed point counts only when it IS one of the listed
values. Read by its first letters, "not sure", "not determined" and
"non-diagnostic" were stored as "no", and three such reads became "Anything
abnormal: no (3 of 3 reads)".

S7. "Left" and "right" in the record count as the side of the problem only
where the text ties them to the body. Read as bare words, "is right-handed",
"she left before the scan" and "feels all right" each made the notice "Your
record says the right side; the scan file says the left side", shown as
checked by BALM.

Synthetic data and the fake AI client only."""
from __future__ import annotations

import json
import re

import pytest

import imaging_synthetic as synth
from balm.lanes.imaging.engine import airead, threaded
from imaging_conftest import upload_files, wait_job

LOOK, VERDICT, RECORD = "imaging_read_look", "imaging_read_verdict", "imaging_read_record"


# ------------------------------------------------------------------ S6: only a plain answer counts
# What the model wrote for "abnormal" -> what is stored. Every case of the
# scan's proof (proofs/C/test_t7_ai.py) is here.
PLAIN_YES = ["yes", "Yes", "YES", " yes ", "yes.", "Yes!", '"yes"', "Yes, clearly", "yes, definitely",
             "yes - very clearly"]
PLAIN_NO = ["no", "No", "NO", "No.", "no!", "No, clearly", "No abnormality", "no abnormality seen",
            "No abnormalities.", "no abnormal findings", "No abnormality is seen", "no abnormality detected"]
NOT_AN_ANSWER = [
    # begin like "no"
    "not sure", "not determined", "not clear", "not applicable", "non-diagnostic", "nondiagnostic", "none",
    "none seen clearly", "nothing definite", "normal", "no clear answer", "no idea", "no way to tell",
    "no, cannot tell", "no, not sure", "No. But I cannot be sure.", "no clear abnormality",
    "no definite abnormality", "no abnormality, but the pictures are limited", "no abnormality seen clearly",
    "no - apart from the round area", "no?", "nope", "noted", "not really",
    # begin like "yes"
    "yes, probably", "yes, possibly", "yes but unclear", "yes or no", "yes/no", "yes | no | cannot tell", "yes?",
    "yesterday's pictures were clearer", "yes, unless it is the marker",
    # say so themselves, or say nothing
    "cannot tell", "Cannot tell.", "unclear", "unknown", "maybe", "probably", "n/a", "", "   ",
    # not text: only the listed words are an answer
    "true", "false", True, False, None, 0, 1, ["no"], {"answer": "no"},
]


def _abnormal(said):
    got = airead.parse_verdict(json.dumps({"abnormal": said, "most_likely": "x"}), {})
    assert got["status"] == "ok" and got["fixed"]["abnormal"] == got["abnormal"]
    return got["abnormal"]


@pytest.mark.parametrize("said,stored", [(s, "yes") for s in PLAIN_YES] + [(s, "no") for s in PLAIN_NO]
                         + [(s, "cannot tell") for s in NOT_AN_ANSWER], ids=repr)
def test_anything_abnormal_is_yes_or_no_only_when_the_answer_is_a_plain_yes_or_no(said, stored):
    assert _abnormal(said) == stored


def _lookalikes(value: str, values) -> list[str]:
    """Answers that begin like `value` (or carry it) and say something else."""
    others = [v for v in values if v != value]
    return ([f"{value} or {other}" for other in others] + [f"{value}, {other}" for other in others]
            + [f"{value}?", f"{value} unclear", f"{value} but not sure", f"{value} seen clearly",
               f"{value}, probably", f"{value} - cannot be sure", f"{value}. But I am not sure.", f"{value}x",
               f"not {value}", f"probably {value}", f"possibly {value}", " | ".join(values)])


def test_no_fixed_point_is_read_by_how_the_answer_begins():
    """Every listed value of every fixed point, so a point added later is held
    to the same rule: the value itself is read; nothing that merely starts
    like it is."""
    for name, _label, key, values in airead.FIXED_FIELDS:
        for value in values:
            for written in (value, value.upper(), f" {value}. ", value.replace("-", " ").replace(" ", "_"),
                            f"{value}, clearly"):
                assert airead.fixed_value(name, written) == value, (name, written)
            if value == "cannot tell":
                continue
            for written in _lookalikes(value, values):
                assert written.lower() not in values, "the table must not hold a listed value"
                assert airead.fixed_value(name, written) == "cannot tell", (name, written)
        # ... and through the reply's own parser, under the name the model answers with
        if name != "abnormal":
            reply = {"abnormal": "yes", "fixed": {key: f"{values[0]} or {values[1]}"}}
            assert airead.parse_verdict(json.dumps(reply), {})["fixed"][name] == "cannot tell"
    # the cases that were stored wrongly before
    for name, written in (("fluid_bright", "no fluid-sensitive pictures were shown"),
                          ("surrounding", "no clear swelling"),
                          ("contents", "solid or cystic"), ("enhancement", "none seen clearly"),
                          ("enhancement", "not shown clearly enough to say"), ("margins", "well defined in part"),
                          ("leading_kind", "other, cannot tell"), ("leading_kind", "solid mass or cyst")):
        assert airead.fixed_value(name, written) == "cannot tell", (name, written)
    # spelling and case are not a different answer
    assert airead.fixed_value("enhancement", "Solid or center, strongly") == "solid or centre"
    assert airead.fixed_value("contents", "Fluid-Like.") == "fluid-like"


def test_every_listed_answer_a_prompt_offers_is_one_the_code_reads_whole():
    """A reply shape that offers "a | b | c" has to be read by `fixed_value` or
    `how_soon_value`. A new listed answer written into a prompt without being
    registered with them fails here."""
    import inspect

    known = {key: " | ".join(values) for _name, _label, key, values in airead.FIXED_FIELDS}
    known["how_soon"] = " | ".join(airead.HOW_SOON)
    offered = re.compile(r'"(\w+)\\?": \\?"([^"|\\]+(?: \| [^"|\\]+)+)\\?"')
    prompts = [airead.verdict_question("none"), airead.verdict_question("file", False), airead.record_question("x"),
               airead.record_question("x", "agreed", 3), airead.RECORD_AGAIN, airead.JSON_AGAIN,
               airead.choose_question(3), airead.mark_question(2), airead.LOCATE_QUESTION,
               inspect.getsource(airead), inspect.getsource(threaded)]
    found = [(m.group(1), m.group(2)) for text in prompts for m in offered.finditer(text)]
    assert {key for key, _values in found} >= set(known), "the check itself still finds every list"
    for key, values in found:
        assert known.get(key) == values, f"{key!r} offers listed answers that no whole-word reader knows"


@pytest.mark.parametrize("said,stored", [
    *[(v, v) for v in airead.HOW_SOON],
    ("Routine", "routine, weeks to months"), ("routine (weeks to months)", "routine, weeks to months"),
    ("Routine, weeks to months.", "routine, weeks to months"), ("No follow up needed.", "no follow-up needed"),
    ("Within 1–2 weeks.", "within 1-2 weeks"), ("WITHIN DAYS", "within days"),
    # an answer that sends the person to be seen stands whatever is added to it
    ("EMERGENCY TODAY: go now", "emergency today"),
    ("emergency today, go to the emergency department", "emergency today"), ("within days to weeks", "within days"),
    ("within 1-2 weeks, sooner if it grows", "within 1-2 weeks"), ("within days (it is growing)", "within days"),
    # a reassuring answer counts only alone: a condition is not reassurance
    ("no follow-up needed unless it grows", "cannot say"), ("no follow-up needed if it is a cyst", "cannot say"),
    ("No follow-up needed, but see a doctor if it hurts", "cannot say"), ("routine if it stays small", "cannot say"),
    ("routine, unless the pain gets worse", "cannot say"), ("routine or within days", "cannot say"),
    ("routine: cannot say for sure", "cannot say"), ("routinely", "cannot say"), ("no follow-up", "cannot say"),
    ("no", "cannot say"), ("not routine", "cannot say"), ("not an emergency today", "cannot say"),
    ("probably routine", "cannot say"), ("next Tuesday", "cannot say"), ("", "cannot say"), (None, "cannot say"),
    (3, "cannot say"), (True, "cannot say"), (["routine"], "cannot say"),
], ids=repr)
def test_how_soon_is_read_whole_and_never_made_more_reassuring_than_it_was(said, stored):
    assert airead.how_soon_value(said) == stored
    assert airead.parse_reconciliation(json.dumps({"fits": [], "how_soon": said}))["how_soon"] == stored


def test_a_condition_never_reads_as_reassurance_and_an_alarm_is_never_dropped():
    urgent, calm = airead.HOW_SOON[:3], ("routine, weeks to months", "routine", "no follow-up needed")
    assert set(urgent) == {"emergency today", "within days", "within 1-2 weeks"}
    for tail in (" unless it grows", " if it stays the same", ", but sooner if it hurts", " or within days",
                 ": cannot say for sure", " (probably)", " is my guess"):
        for value in calm:
            assert airead.how_soon_value(value + tail) == "cannot say", value + tail
        for value in urgent:
            assert airead.how_soon_value(value + tail) == value, value + tail


# ------------------------------------------------------------------ S6 through the job
@pytest.fixture()
def reads(harness):
    """Set how many independent reads a draft is built from; put back after."""
    from balm.core import jobs as jobs_mod

    settings = jobs_mod._APP.state.settings
    before = settings.imaging_picture_reads

    def set_reads(n: int) -> None:
        object.__setattr__(settings, "imaging_picture_reads", n)      # Settings is frozen
    yield set_reads
    set_reads(before)


def _xray(ac, **tags) -> str:
    """One synthetic X-ray picture as a study -> its id."""
    data = synth.make_cr_monochrome1()[0]
    job, _ = upload_files(ac, [("cr.dcm", synth.edited(data, **tags) if tags else data)])
    assert job["status"] == "done", job
    return job["result"]["studies"][0]["study_id"]


def _read(ac, study_id) -> dict:
    r = ac.post(f"/api/imaging/studies/{study_id}/ai-read")
    assert r.status_code == 200, r.text
    return wait_job(ac, r.json()["data"]["job_id"], timeout=120)


def _draft(ac, study_id) -> dict:
    return ac.get(f"/api/imaging/studies/{study_id}").json()["data"]["ai_drafts"][0]["draft"]


@pytest.mark.parametrize("said", ["not sure", "not determined", "non-diagnostic", "none seen clearly"])
def test_three_reads_that_could_not_tell_are_not_stored_as_nothing_abnormal(harness, ac, reads, said):
    reads(3)
    study = _xray(ac)
    for _ in range(3):
        harness.fake_ai.add_script("A picture of a bone.", purpose=LOOK)
        harness.fake_ai.add_script(json.dumps({"abnormal": said, "where": "", "features_sure": [], "most_likely": "",
                                               "alternatives": [], "could_not_determine": ["whether it is normal"]}),
                                   purpose=VERDICT)
    job = _read(ac, study)
    assert job["status"] == "done", job
    draft = _draft(ac, study)
    verdict = draft["pictures_only"]
    assert (verdict["reads"], verdict["reads_ok"]) == (3, 3)
    assert verdict["abnormal"] == "cannot tell"
    assert verdict["fields"][0]["line"] == "Anything abnormal: cannot tell (3 of 3 reads)"
    assert [r["fixed"]["abnormal"] for r in draft["reads"]] == ["cannot tell"] * 3
    assert "Anything abnormal: no" not in json.dumps(draft)


def test_three_plain_noes_are_still_nothing_abnormal(harness, ac, reads):
    reads(3)
    study = _xray(ac)
    for said in ("no", "No.", "No abnormality seen"):
        harness.fake_ai.add_script("A picture of a bone.", purpose=LOOK)
        harness.fake_ai.add_script(json.dumps({"abnormal": said, "features_sure": [],
                                               "most_likely": "nothing abnormal seen"}), purpose=VERDICT)
    assert _read(ac, study)["status"] == "done"
    verdict = _draft(ac, study)["pictures_only"]
    assert verdict["abnormal"] == "no" and verdict["fields"][0]["line"] == "Anything abnormal: no (3 of 3 reads)"


# ------------------------------------------------------------------ S7: a side tied to the body
# Sentences a record holds that say "left" or "right" and place nothing.
NOT_A_SIDE = [
    # the scan's proof (proofs/C/test_t11_location.py)
    "reason: ankle pain after a fall. Test Member One is right-handed; swelling over the ankle.",
    "reason: knee pain. She left before the splint was fitted.",
    "reason: knee pain. Says she feels all right at rest.",
    "reason: headache that began right after a fall.",
    "pain came back of late, worse at night",
    # handedness
    "Right-hand dominant. Lump on the ankle.", "Dominant hand: right. Ankle pain for two weeks.",
    "Dominant hand is the right. Ankle pain.", "Her dominant hand (right) is weak.", "Right hand dominant; ankle pain.",
    "The right hand is dominant.", "Left-handed, works as a carpenter.", "Writes with her left hand.",
    "Handedness: left. Swelling over the ankle.", "Pain in the non-dominant left hand.",
    # the verb, and what remains
    "He left the clinic before the X-ray.", "Nothing left to try; referred on.", "The splint was left on overnight.",
    "Her ankle left her unable to work.", "She left hand therapy after two sessions.",
    "She has only one kidney left.", "No strength left in the arm.", "She left side effects unreported.",
    "Patient left arm sling at home.", "Randomised to the left arm of the trial.",
    # the adverb and the idiom
    "Seen right away; pain right now 4 of 10.", "The pain is right over the ankle.",
    "Tender right above the ankle joint.", "Injured the knee right after the game.", "Came right back with ankle pain.",
    "Took the right dose at the right time.", "It is the knee, right?", "Feels all right. Knee is stiff.",
    "The hand felt right again after a week.", "Signed in the top right-hand corner of the form.",
    # the same in the capitals a scan's own reason line is often written in
    "PAIN IN KNEE RIGHT AFTER SURGERY", "ANKLE LEFT IN SPLINT OVERNIGHT", "PT LEFT BEFORE EXAM. ANKLE PAIN.",
    # other things written "left", "right", "LT", "RT", "(R)"
    "Left ventricular hypertrophy on an old ECG; right bundle branch block.", "The right coronary artery is clear.",
    "RT-PCR negative. Completed breast RT last year. Tylenol(R) as needed.", "s/p RT head and neck in 2019.",
    "CHEST RT COMPLETED 2019",
    "Stands upright; ankle held stiff.",
    # where it is in a picture is not a side of the body
    "It lies to the left of the marker.", "A bright area on the left side of the picture.",
    "The bright area on the right.",
    # both ankles hurt: neither is the side of this study
    "Bilateral ankle pain, left worse than right.",
]
# Sentences that do tie the left side to the body (each is also tried mirrored).
A_SIDE = [
    "pain in the left ankle", "Lump on the back of my left ankle", "She has left ankle pain.", "LEFT ANKLE",
    "left index finger numb", "left distal radius fracture", "swelling of the left lower leg", "pain in my left hand",
    "ankle, left", "Ankle (left)", "Ankle: left.", "pain on the left side of the neck", "left-sided weakness",
    "on the left-hand side of the neck", "MRI ANKLE LT with and without CONTRAST", "XR KNEE LEFT 3 VIEWS",
    "MRI LT ANKLE", "ANKLE, LT", "knee (L) swollen", "(L) ankle ganglion", "XR ANKLE LEFT AP LAT",
    "This study: MRI ANKLE LEFT (MRI; ankle), dated 2026-10-01.", "PAIN AND SWELLING LEFT ANKLE",
    "Grade II left ankle sprain", "numbness of the left 5th finger", "left second toe",
    # a side stated beside handedness or the verb still counts
    "Right-handed woman with a lump on the left ankle.", "Dominant hand injured; left ankle swollen.",
    "She left early; the left knee was not examined.", "Feels all right apart from the left ankle.",
    "Pain in the left ankle, right after the fall.", "Swelling of the left ankle and right away it went numb.",
    "the left ankle, not the right",
]
BOTH_SIDES = [
    "- reason: pain in the left ankle\n- reason: old injury of the right ankle", "pain in the left and right ankles",
    "left > right knee pain", "left more than right ankle swelling", "right or left hand", "knee, right; ankle, left",
    "left knee > right", "right knee worse than the left", "left not right ankle",
]
_MIRROR = {"left": "right", "Left": "Right", "LEFT": "RIGHT", "LT": "RT", "(L)": "(R)",
           "right": "left", "Right": "Left", "RIGHT": "LEFT", "RT": "LT", "(R)": "(L)"}


def _mirrored(text: str) -> str:
    return re.sub(r"left|Left|LEFT|right|Right|RIGHT|\bLT\b|\bRT\b|\(L\)|\(R\)", lambda m: _MIRROR[m.group(0)], text)


def _check(record, files=False, laterality="", where="under the marker, next to the bone"):
    return airead.location_check(record, {"where": where, "features_sure": []}, sides_from_file=files,
                                 laterality=laterality)


@pytest.mark.parametrize("sentence", NOT_A_SIDE)
def test_an_everyday_left_or_right_is_not_the_side_of_the_problem(sentence):
    for text in (sentence, _mirrored(sentence)):
        assert airead.places_in(text) == {}, text
        # whatever the scan file says, nothing is held against it and nothing is said
        for file_side in ("left", "right", ""):
            got = _check(f"This study: MRI ankle.\nVisits near the study date:\n- 2026-03-01: {text}",
                         files=bool(file_side), laterality=file_side)
            assert got["record"] == {} and got["notices"] == [], (text, got)


@pytest.mark.parametrize("sentence", A_SIDE)
def test_a_side_beside_a_body_part_is_the_side_of_the_problem(sentence):
    assert airead.places_in(sentence)["side"] == ["the left"], sentence
    assert airead.places_in(_mirrored(sentence))["side"] == ["the right"], _mirrored(sentence)
    record = f"Visits near the study date:\n- 2026-03-01: {sentence}"
    assert not any("scan file says" in n for n in _check(record, files=True, laterality="left")["notices"])
    assert "Your record says the left side; the scan file says the right side." in \
        _check(record, files=True, laterality="right")["notices"]
    assert "Your record says the right side; the scan file says the left side." in \
        _check(_mirrored(record), files=True, laterality="left")["notices"]


def test_in_the_persons_own_words_i_left_is_the_verb_and_grade_i_is_a_number():
    assert airead.places_in("I left hand therapy early because of the pain.") == {}
    assert airead.places_in("Grade I right ankle sprain") == {"side": ["the right"]}
    # "grade I left ankle" cannot be told from "I left ...": nothing is said
    assert airead.places_in("Grade I left ankle sprain") == {}


@pytest.mark.parametrize("record", BOTH_SIDES)
def test_a_record_that_names_both_sides_does_not_say_which_one_this_study_is_of(record):
    assert airead.places_in(record)["side"] == ["the left", "the right"]
    for file_side in ("left", "right"):
        got = _check(record, files=True, laterality=file_side)
        assert "side" not in got["record"] and got["notices"] == []


def test_the_sentences_of_the_scan_no_longer_make_a_notice():
    """proofs/C/test_t11_location.py, as it was run: the record, the file's side, the verdict."""
    verdict = {"status": "ok", "where": "under the marker, next to the bone", "most_likely": "a fluid-filled cyst",
               "features_sure": [{"feature": "A round bright area under the marker."}], "said_absent": [],
               "alternatives": []}
    cases = [
        ("This study: MRI ankle.\nVisits near the study date:\n- 2026-03-01: reason: ankle pain after a fall. "
         "Test Member One is right-handed; swelling over the ankle.", "left"),
        ("This study: MRI knee.\nVisits near the study date:\n- 2026-03-01: reason: knee pain. She left before the "
         "splint was fitted.", "right"),
        ("This study: MRI knee.\nVisits near the study date:\n- 2026-03-01: reason: knee pain. Says she feels all "
         "right at rest.", ""),
        ("This study: CT head.\nVisits near the study date:\n- 2026-03-01: reason: headache that began right after "
         "a fall.", ""),
    ]
    for record, file_side in cases:
        got = airead.location_check(record, verdict, sides_from_file=bool(file_side), laterality=file_side)
        assert got == {"method": "words-1", "record": {}, "pictures": {}, "notices": []}, record
    # "back of": the phrase counts only before a body part, so "came back of
    # late" never did; "the back of my head" is a place on the body and does.
    assert airead.places_in("pain came back of late, worse at night") == {}
    assert airead.places_in("lump on the back of my head years ago") == {"surface": ["the back (dorsal) side"]}


def test_names_and_everyday_uses_of_the_other_position_words_place_nothing():
    for text in ("Radial pulse strong and equal.", "Pain on radial deviation; ulnar variance neutral.",
                 "Lateral flow test negative.", "Lay in the lateral decubitus position.",
                 "Anterior drawer test negative.", "The posterior fossa is clear.", "Avoids palm oil.",
                 "Flew back from Palm Springs.", "Knows the ward like the back of her hand.", "Palmar plate injury.",
                 "along the ulnar nerve, near the radial styloid and the lateral view"):
        assert airead.places_in(text) == {}, text
    # the same words as a place still count
    for text, axis, label in (
            ("lump on the palm side of the ankle", "surface", "the palm side"),
            ("lump in the palm", "surface", "the palm side"),
            ("lump on the volar ankle", "surface", "the palm side"),
            ("on the back of my hand", "surface", "the back (dorsal) side"),
            ("dorsum of the hand", "surface", "the back (dorsal) side"),
            ("tender radially", "edge", "the thumb (radial) side"),
            ("on the ulnar side", "edge", "the little-finger (ulnar) side"),
            ("just lateral to the tendon", "midline", "the outer (lateral) side"),
            ("medial to the joint line", "midline", "the inner (medial) side"),
            ("anterior to the joint", "depth", "the front (anterior)"),
            ("posterior to the joint", "depth", "the back (posterior)")):
        assert airead.places_in(text) == {axis: [label]}, text


# ------------------------------------------------------------------ S7 through the job
def _visit(ac, reason, summary):
    assert ac.post("/api/visit/visits", json={
        "visit_date": "2026-01-18", "facility": "Example Hand Clinic", "provider": "Dr. Ada Fake",
        "reason": reason, "summary": summary}).status_code == 200


_SEEN = {"abnormal": "yes", "where": "next to the bone", "features_sure": [{"feature": "A round bright area."}],
         "most_likely": "a fluid-filled cyst", "alternatives": [], "could_not_determine": []}
_FITS = {"fits": ["swelling fits a cyst"], "conflicts": [], "how_soon": "within 1-2 weeks",
         "why_that_soon": "It hurts."}


def _read_with_record(harness, ac, reason, summary) -> dict:
    study = _xray(ac, ImageLaterality="L", StudyDescription="XR ANKLE 2 VIEWS", BodyPartExamined="ANKLE")
    _visit(ac, reason, summary)
    harness.fake_ai.add_script("A picture of a ankle.", purpose=LOOK)
    harness.fake_ai.add_script(json.dumps(_SEEN), purpose=VERDICT)
    harness.fake_ai.add_script(json.dumps(_FITS), purpose=RECORD)
    assert _read(ac, study)["status"] == "done"
    draft = _draft(ac, study)
    assert draft["orientation"]["laterality"] == "left" and draft["history"]["attached"] is True
    assert reason in draft["history"]["text"]
    return draft["reconciliation"]


def test_a_right_handed_person_with_a_left_side_scan_gets_no_side_notice(harness, ac, reads):
    reads(1)
    rec = _read_with_record(harness, ac, "Ankle pain that began right after a fall",
                            "Test Member One is right-handed and feels all right at rest.")
    assert rec["status"] == "ok"
    assert rec["location_check"] == {"method": "words-1", "record": {}, "pictures": {}, "notices": []}


def test_a_record_that_says_the_right_ankle_with_a_left_side_scan_still_gets_the_notice(harness, ac, reads):
    reads(1)
    rec = _read_with_record(harness, ac, "Pain in the right ankle after a fall", "Test Member One is left-handed.")
    assert rec["location_check"]["record"] == {"side": "the right"}
    assert rec["location_check"]["notices"] == ["Your record says the right side; the scan file says the left side."]
