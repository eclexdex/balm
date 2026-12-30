"""ERRATA E41, imaging-ai: defects of the threaded image read found by the bug
hunt of 24 November 2026 (proofs under plans/20261124-balm-bughunt/proofs/imaging-ai/).

1. BALM's own location check read a side from any line of the record block: a
   visit about another complaint ("Right ankle sprain follow-up") or a note on an
   earlier study ("MRI KNEE RIGHT") made "Your record says the right side; the
   scan file says the left side." for a left ankle.
2. A sure feature was filed as "said absent" by its first or last words only.
3. An urgent how-soon answer in the model's own words ("Emergency", "today",
   "within 1-2 days") was stored as "cannot say", and the page then hid why.
4. Fits and conflicts given as objects were read as nothing.
5. A series named by its description took the T1/T2 digit; a list stopped the read.
6. An even split between reads was shown as agreed.
7. The words shown came from a read that disagreed with the agreed "Anything abnormal".

After the independent review of 3 December 2026 (the last four sections):
8. NOTHING SEEN MAY BECOME "SAID ABSENT". The first fix moved any sentence with
   an absence word unless it held a listed size, look or lesion word: "Bone
   marrow edema in the scaphoid, no fracture line." left the things seen.
9. On an even split of "Anything abnormal" the words shown came from a "no" read.
10. "Urgent - go to the emergency department today" was stored as "within days";
    "Emergency care isn't needed" as "emergency today".
11. The side check went silent on "Right ankle and forearm pain", on a radius
    fracture beside a ankle X-ray, and on a side written in the visit's summary.

Synthetic data and the fake AI client only."""
from __future__ import annotations

import json
import re

import numpy as np
import pytest
from pydicom.uid import generate_uid

import imaging_synthetic as synth
from balm.lanes.imaging.engine import airead
from imaging_conftest import upload_files, wait_job

AXIAL = [1, 0, 0, 0, 1, 0]
SAGITTAL = [0, 1, 0, 0, 0, -1]
VERDICT = {
    "abnormal": "yes", "where": "directly under the marker, between the skin and the bone",
    "features_sure": [{"feature": "A round area under the marker that is bright on the fluid-sensitive series.",
                       "series": 2, "pictures": [3]}],
    "most_likely": "a fluid-filled cyst", "alternatives": ["a solid lump"],
    "could_not_determine": ["whether it connects to the joint"],
    "fixed": {"contents": "fluid-like", "bright_on_fluid_sensitive_pictures": "yes",
              "enhancement_after_contrast": "not shown", "margins": "well defined",
              "swelling_or_fluid_around_it": "no", "leading_kind": "cyst-like"}}
RECONCILE = {"fits": ["a lump that came up over two weeks fits a fluid-filled cyst"],
             "conflicts": [], "how_soon": "within 1-2 weeks", "why_that_soon": "It is growing."}


# ------------------------------------------------------------------ helpers (as test_imaging_threaded.py)
def series_files(study_uid, *, desc="SAG T1", number=1, slices=6, orientation=None, body_part="ANKLE",
                 study_desc="MRI ANKLE W WO CONTRAST", study_date="20261001", tags=None, rows=24, cols=24):
    series_uid = generate_uid(prefix="2.25.7100.")
    out = []
    for i in range(slices):
        ds = synth._base("MR", study_uid, series_uid, generate_uid(prefix="2.25.7200."), rows, cols,
                         study_date=study_date, body_part=body_part, series_desc=desc, study_desc=study_desc,
                         patient_id="SYN-E41", series_number=number, instance_number=i + 1, bits=16,
                         window=(500, 1000), sop_class="1.2.840.10008.5.1.4.1.1.4")
        if orientation:
            normal = np.cross(orientation[:3], orientation[3:])
            ds.ImageOrientationPatient = orientation
            ds.ImagePositionPatient = [float(x) for x in normal * 3.0 * i]
        for key, value in (tags or {}).items():
            setattr(ds, key, value)
        img = synth._phantom(rows, cols, slice_i=i, base=600.0)
        out.append((f"s{number}-{i}.dcm", synth._encode(ds, np.clip(img, 0, 4095).astype(np.uint16))))
    return out


def upload_study(ac, series) -> dict:
    files = [f for s in series for f in s]
    job, _ = upload_files(ac, files)
    assert job["status"] == "done" and job["result"]["ok"] == len(files), job
    study_id = job["result"]["studies"][0]["study_id"]
    return ac.get(f"/api/imaging/studies/{study_id}").json()["data"]


def read(ac, study_id) -> dict:
    r = ac.post(f"/api/imaging/studies/{study_id}/ai-read")
    assert r.status_code == 200, r.text
    return wait_job(ac, r.json()["data"]["job_id"], timeout=120)


def draft_of(ac, study_id) -> dict:
    return ac.get(f"/api/imaging/studies/{study_id}").json()["data"]["ai_drafts"][0]["draft"]


def marker(*numbers) -> str:
    return json.dumps({"marker_pictures": list(numbers), "where_in_picture": "at the top edge"})


def choose(series, why="it would settle fluid against solid") -> str:
    return json.dumps({"series": series, "question": "Is it bright on this series?", "why": why}
                      if series is not None else {"series": None, "why": why})


def script(harness, *replies) -> None:
    for reply in replies:
        harness.fake_ai.add_script(reply if isinstance(reply, str) else json.dumps(reply))


@pytest.fixture()
def one_read(harness):
    """One read (one conversation) per draft; the install's default is three."""
    from balm.core import jobs as jobs_mod

    settings = jobs_mod._APP.state.settings
    before = settings.imaging_picture_reads
    object.__setattr__(settings, "imaging_picture_reads", 1)      # Settings is frozen
    yield
    object.__setattr__(settings, "imaging_picture_reads", before)


def left_ankle(ac, **kw) -> dict:
    """A left ankle MRI whose files say the side (Laterality L) and which way the pictures face."""
    uid = generate_uid(prefix="2.25.7000.")
    plain = dict(study_desc="MRI ANKLE W WO CONTRAST", tags={"Laterality": "L"}, **kw)
    return upload_study(ac, [series_files(uid, desc="SAG T1", number=1, orientation=SAGITTAL, **plain),
                             series_files(uid, desc="AX T2 FS", number=2, orientation=AXIAL, **plain)])


def visit(ac, day, reason, summary=""):
    assert ac.post("/api/visit/visits", json={"visit_date": day, "facility": "Example Clinic",
                                              "provider": "Dr. Example", "reason": reason,
                                              "summary": summary}).status_code == 200


def read_left_ankle(harness, ac, study, reconcile=RECONCILE) -> dict:
    script(harness, marker(3), "Dark.", choose(2), marker(3), "Bright.", VERDICT, reconcile)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    return draft_of(ac, study["id"])


# ------------------------------------------------------------------ 1. the location check reads this study only
ANKLE_STUDY = "This study: MRI ANKLE with and without CONTRAST (MRI; ankle), dated 2026-10-01."
SEEN_NOTHING = {"status": "ok", "where": "under the marker, next to the bone", "most_likely": "a fluid-filled cyst",
                "features_sure": [{"feature": "A round bright area under the marker."}], "said_absent": [],
                "alternatives": []}


def _check(record, laterality="left", files=True):
    return airead.location_check(record, SEEN_NOTHING, sides_from_file=files, laterality=laterality)


@pytest.mark.parametrize("record", [
    # a visit near the study about another complaint
    ANKLE_STUDY + "\nVisits near the study date:\n"
    "- 2026-09-01 (30 days before the study): reason: Right ankle sprain follow-up. Ankle healing well.\n"
    "- 2026-09-22 (9 days before the study): reason: Lump on the ankle. Firm, grew over two weeks.",
    # a note on an earlier study: its line starts with that study's own description
    ANKLE_STUDY + "\nThe person's own notes on this and earlier imaging:\n"
    "- On this study: the lump on my ankle is getting bigger\n"
    "- 2025-02-01, MRI KNEE RIGHT: the knee scan after my fall",
    ANKLE_STUDY + "\nThe person's own notes on this and earlier imaging:\n"
    "- 2025-02-01, MRI ANKLE RIGHT: the old scan of the other ankle",
    # one sentence about this study's body part and another one: it cannot be told which the side is of
    ANKLE_STUDY + "\nVisits near the study date:\n"
    "- 2026-09-22 (9 days before the study): reason: Right ankle sprain and a lump on the ankle.",
    ANKLE_STUDY + "\nVisits near the study date:\n- 2026-09-22 (9 days before the study): reason: Medial knee pain.",
    # what this study is of is not known: a visit cannot be tied to it
    "This study: no description recorded (MRI), dated 2026-10-01.\nVisits near the study date:\n"
    "- 2026-09-22 (9 days before the study): reason: Lump on the palm side of my right ankle.",
], ids=["visit-other-ankle", "note-earlier-knee", "note-earlier-same-part", "sentence-two-parts",
        "visit-other-knee-medial", "study-part-unknown"])
def test_what_the_record_says_about_another_complaint_or_another_study_places_nothing(record):
    for laterality, files in (("left", True), ("", True), ("", False)):
        got = _check(record, laterality, files)
        assert got["record"] == {} and got["notices"] == [], (laterality, files, got)


def test_a_visit_about_this_studys_body_part_still_places_the_problem():
    record = (ANKLE_STUDY + "\nVisits near the study date:\n"
              "- 2026-09-01 (30 days before the study): reason: Right ankle sprain follow-up. Ankle healing well.\n"
              "- 2026-09-22 (9 days before the study): reason: Lump on the palm side of my right ankle. "
              "Firm, grew over two weeks.")
    got = _check(record)
    assert got["record"] == {"side": "the right", "surface": "the palm side"}
    assert got["notices"] == ["Your record says the right side; the scan file says the left side.",
                              "Your record places the problem on the palm side; the pictures alone did not show "
                              "that."]
    # the hand, the ankle and their parts are one place: the record names places on them by those parts
    hand = ANKLE_STUDY + "\nMost recent visits:\n- 2026-09-22: reason: Numbness in the right thumb and index finger."
    assert _check(hand)["record"] == {"side": "the right"}
    # what is said about this study itself still counts, whatever the visits say
    own = (ANKLE_STUDY.replace("ANKLE", "ANKLE RT", 1) + "\nVisits near the study date:\n"
           "- 2026-09-01 (30 days before the study): reason: Left ankle sprain.")
    assert _check(own)["notices"][0] == "Your record says the right side; the scan file says the left side."
    note = (ANKLE_STUDY + "\nThe person's own notes on this and earlier imaging:\n"
            "- On this study: lump on my right ankle")
    assert _check(note)["record"] == {"side": "the right"}


def test_through_the_read_a_visit_about_the_other_ankle_and_a_note_on_an_old_knee_scan_say_nothing(
        harness, ac, one_read):
    study = left_ankle(ac)
    visit(ac, "2026-09-01", "Right ankle sprain follow-up", "Ankle healing well.")
    visit(ac, "2026-09-22", "Lump on the ankle", "Firm, grew over two weeks.")
    knee = upload_study(ac, [series_files(generate_uid(prefix="2.25.7300."), desc="SAG PD", number=1, slices=3,
                                          body_part="KNEE", study_desc="MRI KNEE RIGHT", study_date="20250201")])
    assert ac.post(f"/api/imaging/studies/{knee['id']}/notes",
                   json={"text": "the knee scan after my fall"}).status_code == 200
    draft = read_left_ankle(harness, ac, study)
    assert draft["orientation"]["laterality"] == "left" and draft["orientation"]["from_file"] == "all"
    text = draft["history"]["text"]
    assert "Right ankle sprain follow-up" in text and "MRI KNEE RIGHT" in text, "both are in the record block"
    assert draft["reconciliation"]["location_check"] == {"method": "words-1", "record": {}, "pictures": {},
                                                         "notices": []}
    # ... and a visit about this ankle still does
    other = harness.login("member")
    study = left_ankle(other)
    visit(other, "2026-09-22", "Lump on the back of my right ankle")
    check = read_left_ankle(harness, other, study)["reconciliation"]["location_check"]
    assert check["notices"] == [
        "Your record says the right side; the scan file says the left side.",
        "Your record places the problem on the back (dorsal) side; the pictures alone did not show that."]


# ------------------------------------------------------------------ 2. said absent, from the whole sentence
SHOWN = {1: {"series": "se-1", "name": "SAG T1", "refs": {n: {"instance": f"in-{n}", "frame": 0}
                                                          for n in range(1, 17)}}}
SEEN = [
    # the bug hunt's seen lesions, filed as "said absent" by their first or last words
    "A 12 mm fluid-bright cyst under the marker; the overlying cortex is intact.",
    "Normal-appearing tendon beside a 1 cm round fluid-bright lump.",
    "Intact skin over a 15 mm bright lump under the marker.",
    "Without fat suppression the lump is as dark as muscle.",
    "A round lump under the marker; the joint space appears normal.",
    # a seen thing with an absence beside it is still a thing seen
    "A lesion with no surrounding swelling.", "There is no stalk; the cyst measures 12 mm.",
    "No fracture; a 5 mm cyst in the scaphoid.", "Normal marrow signal except for a 6 mm bright focus.",
    "No stalk is seen, but the lump is lobulated.", "Rim enhancement only; the centre does not enhance.",
    "It is dark on the first series and does not enhance.", "There is a 9 mm round bright nodule; no others are seen.",
    "The lesion is round and has no stalk.", "Subcutaneous oval lesion with a thin enhancing rim and no internal "
    "enhancement.",
    # nothing denied at all
    "A round area under the marker.", "It is dark on the first series.", "Signal is higher than normal.",
    "Darker than normal muscle on T1.",
]
SAID_ABSENT = [
    # a sentence that opens with a denial, or closes with "is normal" or "not seen", and says nothing else
    "No stalk towards the joint is seen.", "The bone under it is intact.", "Stalk: not seen", "Cyst: not seen",
    "Fluid around the cyst, not seen.", "Swelling around the tendon is not seen.", "No evidence of a fracture.",
    "No bright area under the marker.", "No abnormality under the bright skin marker.", "Normal marrow signal.",
    "The tendons are intact.", "The area around it is normal.", "Without a visible stalk.",
    "No septations within the small cyst.", "No solid enhancing component is seen within the lesion.",
    # the reviewer's three
    "No fracture.", "The bone is intact.", "No lump under the marker.",
    # one denial over a list, and two denials joined: the first fix filed several of these as things seen
    "No fracture, dislocation or effusion.", "No fracture, dislocation, or joint effusion.", "No mass or cyst.",
    "No fracture or effusion.", "No mass, cyst or collection.", "No fracture or other lesion.",
    "No fracture or dislocation.", "No fracture and no dislocation.", "No fracture; no dislocation.",
    "No fracture. No dislocation.", "No fracture, no dislocation.", "No lesion with enhancement is seen.",
    "No fracture with displacement.", "No cyst with septations.", "No stalk or connection to the joint is visible.",
    "No visible stalk.", "There is no stalk.", "There are no erosions.", "A stalk is not seen.", "No acute fracture.",
    "No abnormality.", "Unremarkable.", "Normal.", "No effusion.",
    "No significant abnormality is seen in the bones or soft tissues.", "The tendons and ligaments are intact.",
    "Bones and joints are normal.", "Normal alignment and marrow signal.",
    "The cortex is intact and the marrow signal is normal.", "No joint effusion and the tendons are intact.",
    "Normal marrow signal with no fracture.", "No fracture is seen and the joint is normal.",
    "Intact tendons with normal marrow signal.", "No tear, the tendon is intact.",
    # a heading, a bracket, a dash; a look word in the name of a normal thing
    "Marrow: signal is normal.", "Marrow edema: not seen", "Stalk (not seen).", "No fracture - no dislocation.",
    "No abnormality (normal study).", "The growth plate is normal.", "The round ligament is intact.",
    "A fracture is not seen.", "The mass is not seen.", "No fracture, dislocation or effusion is seen.",
    "No fracture, dislocation or effusion has been identified.", "There is no fracture, dislocation or effusion.",
    "There is no lesion with a stalk.", "No tear of the flexor tendons, the ligaments or the cartilage.",
]
# An absence claim the live release kept with the things seen stays there: E41
# only takes sentences out of said absent. No wording tells "The lesion has no
# stalk" from "The mass has no clear margin", "The cyst does not connect to the
# joint" from "The fracture does not reach the joint", or "Stalk absent." from
# "Fat plane absent.", and nothing seen may become said absent.
AS_BEFORE = [
    "The lesion has no stalk connecting it to the joint.", "There was no fracture of the radius.",
    "The bone shows no erosion.", "Absent stalk towards the joint.", "The lesion shows no enhancement.",
    "Nothing abnormal is seen.", "Stalk absent.", "Stalk: none seen.",
    "Fracture of the radius is not seen on these pictures.", "Soft tissues unremarkable.",
    "Marrow signal within normal limits.", "The cyst does not connect to the joint.",
    "The lesion doesn't have a stalk.",
    "The lesion does not appear to communicate with the joint on the pictures shown.",
    "The bones are normal with preserved joint spaces.", "The tendon is intact, with no tear.", "Tendons intact.",
    "The lesion has no visible stalk.", "It does not enhance.",
]


def _filed(*features) -> dict:
    return airead.parse_verdict(json.dumps({"abnormal": "yes", "most_likely": "a ganglion cyst", "features_sure": [
        {"feature": f, "series": 1, "pictures": [8]} for f in features]}), SHOWN)


def test_a_sure_feature_is_said_absent_only_when_it_describes_nothing_seen():
    got = _filed(*SEEN[:8], *SAID_ABSENT[:8])
    assert [f["feature"] for f in got["features_sure"]] == SEEN[:8], "seen, and filed as said absent"
    assert [f["feature"] for f in got["said_absent"]] == SAID_ABSENT[:8], "said absent, and filed as seen"
    for one in SEEN + SAID_ABSENT + AS_BEFORE:
        kept = _filed(one)
        assert (kept["said_absent"] if one in SAID_ABSENT else kept["features_sure"])[0]["feature"] == one
        # the report check and the Swarm get what was seen, never what was said absent
        assert [f["finding"] for f in airead.draft_findings(kept)] == ([] if one in SAID_ABSENT else [one])


def test_through_the_read_a_seen_cyst_with_an_intact_cortex_stays_a_finding(harness, ac, one_read):
    study = left_ankle(ac)
    seen = "A 12 mm fluid-bright cyst under the marker; the overlying cortex is intact."
    absent = "No stalk connecting it to the joint is seen."
    script(harness, marker(3), "Dark.", choose(2), marker(3), "Bright.",
           {**VERDICT, "features_sure": [{"feature": seen, "series": 2, "pictures": [3]},
                                         {"feature": absent, "series": 2, "pictures": [3]}]}, RECONCILE)
    assert read(ac, study["id"])["status"] == "done"
    draft = draft_of(ac, study["id"])
    assert [f["feature"] for f in draft["pictures_only"]["features_sure"]] == [seen]
    assert [f["feature"] for f in draft["pictures_only"]["said_absent"]] == [absent]
    assert [f["finding"] for f in draft["findings"]] == [seen]


# ------------------------------------------------------------------ 3. how soon, in the model's own words
@pytest.mark.parametrize("said,stored", [
    ("Emergency", "emergency today"), ("Emergency - go now", "emergency today"), ("EMERGENCY!", "emergency today"),
    ("emergency, today", "emergency today"), ("today", "emergency today"),
    ("Today, as an emergency", "emergency today"),
    ("immediately", "emergency today"), ("within hours", "emergency today"), ("within 6 hours", "emergency today"),
    ("urgent - today", "emergency today"), ("Urgently: as an emergency", "emergency today"),
    ("within 12-24 hours", "emergency today"), ("within 48-72 hours", "within days"),
    ("within 10 days", "within 1-2 weeks"),
    ("within 30 days", "cannot say"), ("within 100 hours", "cannot say"),
    ("within 1-2 days", "within days"), ("within 2–3 days", "within days"), ("in a few days", "within days"),
    ("within the next few days", "within days"), ("within 24 hours", "emergency today"), ("48 hours", "within days"),
    ("in days", "within days"), ("tomorrow", "within days"),
    ("urgent", "within days"), ("Urgent.", "within days"), ("urgent referral", "within days"),
    ("urgent, within 1-2 weeks", "within 1-2 weeks"),
    ("within a week", "within 1-2 weeks"), ("within 2 weeks", "within 1-2 weeks"), ("in one week", "within 1-2 weeks"),
    ("1-2 weeks", "within 1-2 weeks"),
    # what was read before is read the same
    ("emergency today", "emergency today"), ("EMERGENCY TODAY: go now", "emergency today"),
    ("within days to weeks", "within days"), ("Routine", "routine, weeks to months"),
    # a denial, a condition or a reassurance in its own words is not an urgent answer
    ("not an emergency", "cannot say"), ("no emergency", "cannot say"), ("non-urgent", "cannot say"),
    ("not urgent", "cannot say"), ("emergency department not needed", "cannot say"),
    ("no need to go today", "cannot say"), ("routine or within days", "cannot say"),
    ("routine, but today if it bleeds", "cannot say"), ("within 3 weeks", "cannot say"), ("soon", "cannot say"),
    ("as soon as possible", "cannot say"), ("next Tuesday", "cannot say"), ("weeks", "cannot say"),
], ids=repr)
def test_an_urgent_answer_in_the_models_own_words_is_kept(said, stored):
    assert airead.how_soon_value(said) == stored
    got = airead.parse_reconciliation(json.dumps({"fits": [], "conflicts": [], "how_soon": said,
                                                  "why_that_soon": "It could be an abscess."}))
    assert (got["how_soon"], got["why_that_soon"]) == (stored, "It could be an abscess.")


def test_through_the_read_an_emergency_in_the_models_own_word_is_stored_as_one(harness, ac, one_read):
    study = left_ankle(ac)
    visit(ac, "2026-09-22", "Lump on the ankle", "Red, hot and getting bigger.")
    draft = read_left_ankle(harness, ac, study, {**RECONCILE, "how_soon": "Emergency",
                                                 "why_that_soon": "It could be an abscess."})
    rec = draft["reconciliation"]
    assert (rec["status"], rec["how_soon"], rec["why_that_soon"]) == ("ok", "emergency today",
                                                                     "It could be an abscess.")


# ------------------------------------------------------------------ 4. fits and conflicts given as objects
def test_fits_and_conflicts_given_as_objects_are_read_in_their_own_words():
    got = airead.parse_reconciliation(json.dumps({
        "fits": [{"point": "a lump that grew over two weeks", "why": "fits a cyst"}],
        "conflicts": [{"point": "record says palm side", "why": "the pictures did not show the side"},
                      {"point": "", "why": None}, {"x": 1}, "the record says it is hard"],
        "how_soon": "within 1-2 weeks", "why_that_soon": "It is growing."}))
    assert got == {"status": "ok", "fits": ["a lump that grew over two weeks: fits a cyst"],
                   "conflicts": ["record says palm side: the pictures did not show the side",
                                 "the record says it is hard"],
                   "how_soon": "within 1-2 weeks", "why_that_soon": "It is growing."}
    # what could not be settled and the other explanations, too
    verdict = airead.parse_verdict(json.dumps({"abnormal": "yes", "most_likely": "a cyst", "alternatives": [
        {"explanation": "a solid lump", "why": "it is firm"}], "could_not_determine": [{"item": "its stalk"}]}), {})
    assert verdict["alternatives"] == ["a solid lump: it is firm"] and verdict["could_not_determine"] == ["its stalk"]


# ------------------------------------------------------------------ 5. which series the model named
@pytest.mark.parametrize("said,series", [
    (4, 4), ("4", 4), (" 4. ", 4), ("[4]", 4), ("series 4", 4), ("Series #4", 4), ("COR T1 POST (series 4)", 4),
    ("[4] COR T1 POST - coronal plane, 8 slices", 4), ("4 (COR T1 POST)", 4), ("4 - COR T1 POST", 4), ([4], 4),
    (["4"], 4), (["COR T1 POST (series 4)"], 4),
    # named by a description alone, or more than one: asked again (-1), never the digit of "T1"
    ("COR T1 POST", -1), ("AX T2 FS", -1), ("3D T1 SPACE", -1), ("series 2 and 4", -1), ([2, 4], -1),
    # a decline is a decline
    (None, None), ("null", None), ("", None), ([], None),
], ids=repr)
def test_the_series_the_model_chose_is_its_number_never_a_digit_of_its_description(said, series):
    got = airead.parse_choice(json.dumps({"series": said, "question": "Does the rim enhance?",
                                          "why": "after contrast"}))
    assert (got["status"], got["series"]) == ("ok", series)


def test_a_feature_named_by_a_series_description_is_not_put_on_another_series():
    shown = {1: {"series": "se-1", "name": "SAG T1", "refs": {3: {"instance": "i13", "frame": 0}}},
             2: {"series": "se-2", "name": "AX T2 FS", "refs": {3: {"instance": "i23", "frame": 0}}},
             4: {"series": "se-4", "name": "COR T1 POST", "refs": {3: {"instance": "i43", "frame": 0}}}}
    features = [{"feature": f"Thin bright rim after contrast ({i}).", "series": said, "pictures": [3]}
                for i, said in enumerate(("COR T1 POST", "COR T1 POST (series 4)", "series 2 and 4", [4], "AX T2 FS"))]
    got = airead.parse_verdict(json.dumps({"abnormal": "yes", "most_likely": "x", "features_sure": features}), shown)
    assert [f["series_names"] for f in got["features_sure"]] == [[], ["COR T1 POST"], ["AX T2 FS", "COR T1 POST"],
                                                                 ["COR T1 POST"], []]
    assert "frame_ref" not in got["features_sure"][0], "no Show link to a series the feature was not seen on"
    assert got["features_sure"][1]["frame_ref"] == {"instance": "i43", "frame": 0, "series": "se-4"}


def test_through_the_read_a_choice_given_as_a_list_is_looked_at(harness, ac, one_read):
    study = left_ankle(ac)
    script(harness, marker(3), "Dark.", json.dumps({"series": [2], "question": "Is it bright?", "why": "fluid"}),
           marker(3), "Bright.", VERDICT, RECONCILE)
    assert read(ac, study["id"])["status"] == "done"
    draft = draft_of(ac, study["id"])
    assert [t["series_number"] for t in draft["turns"]] == [1, 2]
    assert not any("no further series" in n for n in draft["notes"])


# ------------------------------------------------------------------ 6 and 7. the agreed verdict
def _v(abnormal="yes", most_likely="a cyst", features=("A round fluid-bright lump.",), **fixed):
    return airead.parse_verdict(json.dumps({
        "abnormal": abnormal, "most_likely": most_likely, "where": "under the marker" if features else "",
        "features_sure": [{"feature": f} for f in features], "fixed": fixed}), {})


def test_an_even_split_between_reads_is_not_agreed():
    four = airead.agree([_v("yes", enhancement_after_contrast="thin rim only", contents="fluid-like"),
                         _v("no", enhancement_after_contrast="solid or centre", contents="solid"),
                         _v("yes", enhancement_after_contrast="solid or centre", contents="solid"),
                         _v("no", enhancement_after_contrast="thin rim only", contents="fluid-like")])
    by = {f["name"]: f for f in four["fields"]}
    for name in ("abnormal", "enhancement", "contents"):
        assert (by[name]["agreed"], by[name]["value"], by[name]["count"]) == (False, "", 0), by[name]
    assert by["abnormal"]["line"] == "Anything abnormal: the reads did not agree (yes: 2, no: 2)"
    assert four["abnormal"] == "cannot tell"
    # two of four with the other two split is still at least two reads agreeing, and more than any other value
    most = airead.agree([_v("yes"), _v("yes"), _v("no"), _v("cannot tell")])
    assert most["fields"][0]["line"] == "Anything abnormal: yes (2 of 4 reads; no: 1; cannot tell: 1)"
    # two of three, as before
    assert airead.agree([_v("yes"), _v("no"), _v("yes")])["fields"][0]["agreed"] is True
    failed = {"status": "failed", "reason": "the AI took too long to answer"}
    five = airead.agree([_v("yes", enhancement_after_contrast="none"),
                         _v("cannot tell", enhancement_after_contrast="none"),
                         _v("yes", enhancement_after_contrast="solid or centre"),
                         _v("cannot tell", enhancement_after_contrast="solid or centre"), failed])
    assert not any(f["agreed"] for f in five["fields"] if f["name"] in ("abnormal", "enhancement"))


def test_the_words_shown_come_from_a_read_that_agrees_on_whether_anything_is_abnormal():
    cyst = dict(contents="fluid-like", bright_on_fluid_sensitive_pictures="yes",
                enhancement_after_contrast="thin rim only", margins="well defined",
                swelling_or_fluid_around_it="no", leading_kind="cyst-like")
    r1 = _v("yes", "a ganglion cyst", ["A round fluid-bright lump under the marker."],
            **{**cyst, "margins": "cannot tell", "swelling_or_fluid_around_it": "cannot tell",
               "leading_kind": "cannot tell"})
    r2 = _v("yes", "a cyst", ["A small well-defined lump."],
            **{**cyst, "contents": "cannot tell", "bright_on_fluid_sensitive_pictures": "cannot tell",
               "enhancement_after_contrast": "cannot tell"})
    r3 = _v("no", "nothing abnormal seen", [], **cyst)       # matches the most agreed points, but says "no"
    got = airead.agree([r1, r2, r3])
    assert got["abnormal"] == "yes" and got["fields"][0]["agreed"] is True
    assert got["chosen_read"] in (1, 2) and got["most_likely"] != "nothing abnormal seen" and got["features_sure"]
    # when whether anything is abnormal is not agreed, the read that matches the most points is chosen, as before
    split = airead.agree([_v("yes", **cyst), _v("no", **cyst), _v("cannot tell", contents="solid")])
    assert split["fields"][0]["agreed"] is False and split["chosen_read"] == 1


# ------------------------------------------------------------------ 8. nothing seen may become "said absent"
# The rule the live release (a2a8009) sorted by, word for word, so that this
# test does not lean on the module it tests: a sentence it kept with the things
# seen is one this pattern does not match.
LIVE_SAID_ABSENT = re.compile(
    r"^\W*(?:no|normal|unremarkable|intact|preserved|negative|without|within normal)\b"
    r"|^\W*there (?:is|are) no\b"
    r"|\b(?:is|are|appears?|looks?|remains?) (?:normal|intact|unremarkable|preserved)\W*$"
    r"|\bnot (?:seen|identified|visualized|visualised|present|evident)\W*$", re.I)
# Sentences that describe an abnormality that was seen and hold an absence word.
SEEN_WITH_AN_ABSENCE_WORD = [
    # the review's examples, and the 41 sentences the reviewer tried
    "Bone marrow edema in the scaphoid, no fracture line.",
    "Marrow signal is abnormal in the distal radius, no fracture line.",
    "Joint space narrowing at the base of the thumb, no erosions.",
    "Moderate degenerative change at the first CMC joint. No acute fracture.",
    "The median nerve is flattened in the carpal tunnel; no mass.",
    "Tendinosis of the supraspinatus with no full-thickness tear.",
    "Fluid in the tendon sheath, no tendon rupture.",
    "Disc bulge at L4-L5 with no nerve root compression.",
    "A lump under the marker that does not enhance.",
    "A lump under the marker; no stalk.",
    "There is something under the marker that was not seen on the first series.",
    "An area of high signal under the marker, no surrounding edema.",
    "High signal in the bone under the marker; the cortex is intact.",
    "The tendon is torn; the bone is normal.",
    "The scapholunate ligament is not intact.",
    "The cortex is not intact under the marker.",
    "The marrow is not normal under the marker.",
    "Abnormal signal in the lunate with no collapse.",
    "Thick fluid around the tendon, nothing else.",
    "Widening of the scapholunate gap; no fracture.",
    "A stalk connects it to the joint; no septations.",
    "The lump displaces the tendon but does not invade it.",
    "The area under the marker is not dark on T2.",
    "Loss of the normal fat plane around the lump.",
    "The bone is broken; alignment is normal.",
    "There is fluid in the joint, more than normal.",
    "No normal marrow is left in the lunate.",
    "The marrow signal is not normal.",
    "The ligament is not intact.",
    "Joint space is not preserved.",
    "The tendon is not normal; it is torn.",
    "The lump is not seen on series 1 and is bright on series 2.",
    "Lump under the marker, no change from before.",
    "The lump sits on the tendon, no gap between them.",
    "Bone under the lump is eroded, no fracture.",
    "Something presses on the nerve; no other finding.",
    "The nerve is swollen with no mass.",
    "Bright fluid surrounds the tendon; no tear.",
    "Edema in the marrow of the radius; no fracture.",
    # "X with no Y", "X without Y"
    "Joint effusion with no loose body.",
    "Synovitis of the ankle with no erosion.",
    "A cyst with no solid component.",
    "Tenosynovitis of the extensor tendons without tendon tear.",
    "The effusion is large with no loose body.",
    "Partial tear of the tendon without retraction.",
    "Marrow edema of the lunate without collapse.",
    "Soft-tissue swelling over the dorsum with no underlying fracture.",
    "A lobulated mass with no calcification.",
    "Fracture of the scaphoid waist with no displacement.",
    "Thickened synovium without erosions of the bone.",
    "The lesion crosses the growth plate without a fracture line.",
    # "not intact", "not normal", "not preserved"
    "The triangular fibrocartilage is not intact.",
    "The anterior cruciate ligament is not intact; no joint effusion.",
    "Alignment of the carpal bones is not normal.",
    "The fat plane around the nerve is not preserved.",
    "Normal marrow elsewhere; the scaphoid cortex is not intact.",
    "No fracture, but the ligament is not intact.",
    "The joint space is no longer preserved.",
    "The disc height is not preserved at L4-L5.",
    "The tendon does not look normal.",
    "The cartilage isn't intact over the lunate.",
    "No joint effusion. The ligament is not intact.",
    "The ligament is not intact and the bone is normal.",
    "Normal bone, the tendon is not normal.",
    # "does not invade": a thing seen, and what it does not do or have
    "The mass does not invade the adjacent bone.",
    "The mass abuts the tendon but does not encase it.",
    "The fracture does not extend into the joint.",
    "The tear does not reach the articular surface.",
    "The collection does not communicate with the joint.",
    "The lump does not enhance.",
    "The cyst wall is thick and does not enhance.",
    "The lump has no clear margin.",
    "The mass shows no fat inside it.",
    "The swelling is not limited to the joint.",
    "The mass is otherwise unremarkable.",
    "Absent fat plane between the mass and the bone.",
    "The lump is not seen on series 1.",
    "There was no change in the mass.",
    "The cyst doesn't empty into the joint.",
    "The nerve is enlarged; no mass is seen.",
    # "no fracture line but marrow edema": the denial comes first
    "No fracture line but marrow edema in the lunate.",
    "No fracture line, but there is marrow edema in the lunate.",
    "No fracture; marrow edema in the distal radius.",
    "No fracture. Marrow edema in the distal radius.",
    "No fracture line, bone marrow edema in the scaphoid.",
    "No erosion, though the synovium is inflamed.",
    "No mass; the nerve is flattened in the tunnel.",
    "No joint effusion, however the tendon sheath is distended.",
    "No stalk is seen, although the lump lies against the joint capsule.",
    "No fracture, the tendon is torn or frayed.",
    "No fracture, the tendon or ligament is torn.",
    "No fracture, a cyst or ganglion under the marker.",
    "No fracture and a bulge is seen.",
    "No mass, cyst or collection; the nerve is flattened.",
    "Normal alignment with marrow edema in the scaphoid.",
    "Preserved joint spaces with marginal osteophytes.",
    "Intact cortex, marrow edema beneath it.",
    "Normal bones except for sclerosis of the lunate.",
    "Unremarkable apart from fluid in the tendon sheath.",
    "Normal marrow signal other than a stress reaction in the radius.",
    "Within normal limits apart from mild tendon sheath fluid.",
    "Without contrast the nodule is hard to tell from muscle.",
    "Negative for fracture; a joint effusion is present.",
    "Unremarkable tendons with fluid in the sheath.",
    # the thing seen comes first and the sentence closes with a denial
    "The scaphoid is fractured and the lunate is normal.",
    "There is fluid around the tendon and the bone is intact.",
    "A fracture line crosses the radius; the ulna is intact.",
    "The tendon is frayed, the sheath is normal.",
    "Marrow edema in the lunate. The scaphoid is normal.",
    "Disc protrusion at L5-S1; the other discs are unremarkable.",
    "The meniscus is torn. The ligaments are intact.",
    "Erosions at the ulnar styloid, the remaining bones are normal.",
    "A displaced fracture of the distal radius; the joint surface is preserved.",
    "The supraspinatus is torn, the other tendons appear intact.",
    "Fluid tracks along the tendon while the tendon itself is intact.",
    "The lunate is collapsed whereas the scaphoid is normal.",
    "Bulging of the disc, although the canal is preserved.",
    "A soft-tissue mass next to the tendon, which is intact.",
    "A soft-tissue mass beside the tendon which is intact.",
    "The tendon sheath is distended by fluid but the tendon is intact.",
    "Swelling of the soft tissues; fracture not seen.",
    "A joint effusion is present; loose bodies are not identified.",
    "The cyst is septated; a solid part is not seen.",
    "Abnormal signal in the tendon; the muscle is unremarkable.",
    "The lump is round and the bone is normal.",
    "The tendon is frayed and the bone is normal.",
    "No fracture - marrow edema in the scaphoid.",
    "No fracture (marrow edema in the scaphoid).",
    "No fracture: marrow edema only.",
    "Preserved joint space despite osteophytes.",
    "Findings: the tendon is frayed; the bone is normal.",
    # a lesion that is called intact or unremarkable is still a lesion
    "The cyst is intact.",
    "The lump is unremarkable.",
    "The collection appears intact.",
    "No joint effusion; the cyst wall is intact.",
    # ... and so is one that something is denied of
    "No dislocation. The fracture does not extend into the joint.",
    "No joint effusion; the mass does not invade the bone.",
    "Normal alignment; the lump has no clear margin.",
    "No fracture; the lesion has no stalk.",
    # more of what a read writes
    "A joint effusion without synovial thickening.",
    "Fluid in the tendon sheath but no tendon tear.",
    "The disc bulges backwards and no nerve root is compressed.",
    "Marrow edema of the scaphoid without a visible fracture line.",
    "The mass has no fat signal and displaces the nerve.",
    "A split tear of the tendon, not full thickness.",
    "Thinning of the cartilage with no bone erosion.",
    "The lump is separate from the tendon and does not move with it.",
    "Swelling around the joint that does not extend to the forearm.",
    "A fracture line through the scaphoid waist, no displacement.",
    "The nerve looks swollen, with no mass pressing on it.",
    "Fluid around the tendon and no tear.",
    "The cyst has a stalk; it is not septated.",
    "The bone under the lump is not smooth.",
    "A defect in the cartilage that does not reach the bone.",
    "There is a tear of the meniscus with no displaced fragment.",
    "The tendon is partly torn, not retracted.",
    "Bright signal in the marrow, none in the soft tissue.",
    "The abnormal area has no sharp edge.",
    "The lesion has no stalk but it lies on the joint capsule.",
    "The effusion is new; nothing like it on the earlier study.",
    # "nothing", "none", "absent", "unremarkable", "within normal limits"
    "A small effusion, nothing else abnormal.",
    "Two cysts in the lunate; none in the scaphoid.",
    "Fluid in the joint, otherwise unremarkable.",
    "Mild synovial thickening, otherwise within normal limits.",
    "The flow void is absent in the sinus and the vein is expanded.",
]
# Still filed as on the live release: one clause that opens or closes with a
# denial and puts the thing seen beside it in words no list knows. The live
# release filed these as said absent too, so nothing here became said absent.
STILL_AS_LIVE = [
    "Intact tendon surrounded by fluid.",
    "Intact cortex over marrow edema.",
    "Without fat suppression the marrow looks patchy.",
    "Normal alignment and marrow edema.",
    "The disc compresses the nerve root and the canal is normal.",
]
# The other side of the same rule: a list of normal things written with commas
# cannot be told from "Normal alignment, joint effusion.", so it stays with the
# things seen (the live release filed these three as said absent).
NORMAL_THINGS_IN_A_LIST = [
    "The tendons, ligaments and bones are normal.", "Normal tendons, ligaments and bones.",
    "The bone marrow, cortex and joint surfaces are normal.",
]
JOINED = (", ", "; ", ". ", " but ", ", but ", " while ", ", although ", ", however ")
SEEN_PARTS = ("Marrow edema in the lunate", "The nerve is flattened in the tunnel", "Fluid tracks along the tendon",
              "A stalk connects it to the joint", "The disc bulges backwards", "The tendon is frayed",
              "Something presses on the nerve", "Osteophytes at the joint margin")
ABSENT_PARTS = ("no fracture line", "the cortex is intact", "no mass is seen", "the bone is normal",
                "normal alignment", "a stalk is not seen", "unremarkable soft tissues", "without erosions",
                "there is no effusion", "the joint space is preserved")


def _sure(got: dict) -> list[str]:
    return [f["feature"] for f in got["features_sure"]]


def test_nothing_seen_becomes_said_absent():
    corpus = SEEN_WITH_AN_ABSENCE_WORD
    assert len(corpus) == len(set(corpus)) >= 120
    absence = re.compile(r"\b(?:no|not|none|nothing|absent|without|normal|intact|preserved|unremarkable|negative)\b"
                         r"|n't\b", re.I)
    assert all(absence.search(s) for s in corpus), "each one holds an absence word"
    kept_live = [s for s in corpus if not LIVE_SAID_ABSENT.search(s)]
    assert len(kept_live) >= 80, "the live release kept these with the things seen"
    # THE RULE: every one the live release kept is still a thing seen, alone and among others
    for one in kept_live:
        assert _sure(_filed(one)) == [one], one
    for at in range(0, len(kept_live), airead.MAX_FEATURES):
        some = kept_live[at:at + airead.MAX_FEATURES]
        got = _filed(*some)
        assert (_sure(got), got["said_absent"]) == (some, [])
    # ... and those the live release filed as said absent are things seen now
    for one in corpus:
        got = _filed(one)
        assert (_sure(got), got["said_absent"]) == ([one], []), one
        assert [f["finding"] for f in airead.draft_findings(got)] == [one], "what the report check and the Swarm get"
    for one in STILL_AS_LIVE:
        assert LIVE_SAID_ABSENT.search(one), "not one the live release kept"
    for one in NORMAL_THINGS_IN_A_LIST:
        assert _sure(_filed(one)) == [one]


def test_e41_only_takes_sentences_out_of_said_absent():
    """Whatever the sentence, said absent now means said absent before: so no
    sentence the live release kept with the things seen can leave them."""
    def sentence(first, j, second):
        second = second[0].upper() + second[1:] if j == ". " else second[0].lower() + second[1:]
        return first[0].upper() + first[1:] + j + second + "."

    joined = [sentence(*order) for a in SEEN_PARTS for b in ABSENT_PARTS for j in JOINED
              for order in ((a, j, b), (b, j, a))]
    assert len(joined) == len(SEEN_PARTS) * len(ABSENT_PARTS) * len(JOINED) * 2
    pool = (SEEN + SAID_ABSENT + AS_BEFORE + SEEN_WITH_AN_ABSENCE_WORD + STILL_AS_LIVE + NORMAL_THINGS_IN_A_LIST
            + joined)
    for one in pool:
        if _filed(one)["said_absent"]:
            assert LIVE_SAID_ABSENT.search(one), one
    # a seen thing and an absence, joined either way round: every clause has to deny, and one does not
    for one in joined:
        assert _sure(_filed(one)) == [one], one


@pytest.mark.parametrize("said", [
    "The scapholunate ligament is not intact.", "The marrow signal is not normal.", "Joint space is not preserved.",
    "No fracture, but the ligament is not intact.", "Normal marrow elsewhere; the scaphoid cortex is not intact.",
    "No normal marrow is left in the lunate.", "The cortex no longer looks intact.",
    "No effusion; the cartilage isn't intact.", "The tendon does not appear normal.",
    "No mass. Marrow signal is not entirely normal.", "The fat plane is not well preserved.",
])
def test_not_intact_not_normal_not_preserved_is_never_an_absence(said):
    got = _filed(said)
    assert (_sure(got), got["said_absent"]) == ([said], [])


# ------------------------------------------------------------------ 9. an even split: a read that saw something
def _fixed_v(abnormal, most_likely, features, **fixed):
    return {"status": "ok", "abnormal": abnormal, "where": "under the marker" if features else "",
            "most_likely": most_likely, "features_sure": [{"feature": f, "series": [], "series_names": [],
                                                           "pictures": []} for f in features],
            "said_absent": [], "alternatives": [], "could_not_determine": [],
            "fixed": {"contents": "cannot tell", "fluid_bright": "cannot tell", "enhancement": "cannot tell",
                      "margins": "cannot tell", "surrounding": "cannot tell", "leading_kind": "cannot tell",
                      **fixed, "abnormal": abnormal}}


def test_on_an_even_split_the_words_shown_are_those_of_a_read_that_saw_something():
    nothing = dict(fluid_bright="not shown", enhancement="not shown", surrounding="no")
    yes1 = _fixed_v("yes", "an abscess", ["A 2 cm lump with a thick bright rim."], contents="fluid-like",
                    fluid_bright="yes", enhancement="thin rim only", surrounding="yes",
                    leading_kind="infection or abscess")
    yes2 = _fixed_v("yes", "an abscess", ["A lump with swelling around it."], contents="mixed", fluid_bright="yes",
                    enhancement="solid or centre", surrounding="yes", leading_kind="infection or abscess")
    no1, no2 = (_fixed_v("no", "nothing abnormal seen", [], **nothing) for _ in range(2))
    cannot = _fixed_v("cannot tell", "", [], **nothing)
    for reads, chosen in (([yes1, yes2, no1, no2], (1, 2)), ([no1, no2, yes1, yes2], (3, 4)),
                          ([no1, yes1, no2, yes2], (2, 4)), ([no1, yes1, no2, yes2, cannot], (2, 4)),
                          ([no1, cannot, yes1], (3,)), ([no1, yes1], (2,))):
        got = airead.agree(reads)
        whether = got["fields"][0]
        assert whether["agreed"] is False and got["abnormal"] == "cannot tell"
        assert whether["line"].startswith("Anything abnormal: the reads did not agree (")
        assert got["chosen_read"] in chosen, (got["chosen_read"], chosen)
        assert got["most_likely"] == "an abscess" and got["features_sure"], "a 'no' read's words were shown"
        assert airead.draft_findings(got)[0]["finding"] == got["features_sure"][0]["feature"]
        assert "an abscess" in airead.agreed_text(got) and "nothing abnormal seen" not in airead.agreed_text(got)
    # no read said yes: the read that matches the most agreed points, as before
    got = airead.agree([no1, cannot, no2, cannot])
    assert got["fields"][0]["agreed"] is False and got["chosen_read"] == 1
    # an agreed "no" is still shown in the words of a read that said no
    got = airead.agree([yes1, no1, no2])
    assert got["abnormal"] == "no" and got["chosen_read"] == 2 and got["features_sure"] == []


# ------------------------------------------------------------------ 10. how soon: "urgent ... today", and denials
@pytest.mark.parametrize("said,stored", [
    # after "urgent", an emergency, today, now or immediately word anywhere is today
    ("Urgent - go to the emergency department today", "emergency today"),
    ("Urgent: see a doctor today", "emergency today"), ("Urgent - go to A&E now", "emergency today"),
    ("urgent, go to the emergency department", "emergency today"),
    ("Urgent: emergency department now", "emergency today"), ("urgent - same day review", "emergency today"),
    ("Urgent (same day)", "emergency today"), ("Urgently, today", "emergency today"),
    ("Urgent, be seen immediately", "emergency today"), ("Urgent - be seen tonight", "emergency today"),
    ("Urgent: go straight away", "emergency today"),
    # ... unless that word is denied or hangs on a condition: "urgent" alone is within days
    ("Urgent, but not an emergency", "within days"), ("Urgent - not today, but this week", "within days"),
    ("Urgent; go to the emergency department if you get a fever", "within days"),
    ("Urgent - no need to go today", "within days"), ("Urgent for now", "within days"),
    ("Urgent, though it isn't an emergency", "within days"), ("Urgent, review of today's pictures", "within days"),
    ("urgent, within 1-2 weeks", "within 1-2 weeks"), ("Urgent (within days)", "within days"),
    # a denial with a contraction, "unlikely", a reassurance or a question is no urgent answer
    ("Emergency care isn't needed", "cannot say"), ("Emergency care isn’t needed", "cannot say"),
    ("Emergency unlikely, routine follow-up", "cannot say"), ("Today is fine, nothing urgent", "cannot say"),
    ("Emergency? No.", "cannot say"), ("Emergency: no", "cannot say"), ("Emergency - not needed", "cannot say"),
    ("Urgent care isn't required", "cannot say"), ("Today wouldn't help", "cannot say"),
    ("Emergency department cannot help with this", "cannot say"), ("Today is okay but not needed", "cannot say"),
    ("Urgent?", "cannot say"), ("Emergency, unlikely", "cannot say"),
    # ... and an alarm is still not dropped over a remark
    ("Emergency, not routine", "emergency today"), ("Emergency - do not wait", "emergency today"),
    ("Today. Don't wait.", "emergency today"), ("emergency today?", "emergency today"),
    ("Emergency (abscess?)", "emergency today"), ("Urgent - go today, do not wait", "emergency today"),
    ("Urgent - go to the emergency department today without delay", "emergency today"),
    # under 24 hours is today: "within 24 hours" and "within a day" are
    ("within 24 hours", "emergency today"), ("Within 24 hours.", "emergency today"), ("24 hours", "emergency today"),
    ("within a day", "emergency today"), ("within one day", "emergency today"), ("within 1 day", "emergency today"),
    ("Within the next 24 hours", "emergency today"), ("within an hour", "emergency today"),
    ("within 24-48 hours", "within days"), ("within 1-2 days", "within days"), ("within 2 days", "within days"),
    ("within 25 hours", "within days"), ("tomorrow", "within days"),
], ids=repr)
def test_how_soon_keeps_an_alarm_and_does_not_make_one_of_a_denial(said, stored):
    assert airead.how_soon_value(said) == stored
    got = airead.parse_reconciliation(json.dumps({"fits": [], "conflicts": [], "how_soon": said,
                                                  "why_that_soon": "It could be an abscess."}))
    assert (got["how_soon"], got["why_that_soon"]) == (stored, "It could be an abscess.")


# ------------------------------------------------------------------ 11. the side check: a visit about this study's part
VISIT_SAYS = "\nVisits near the study date:\n- 2026-09-22 (9 days before the study): reason: "
XR_ANKLE = "This study: XR ANKLE 3 VIEWS (X-ray; ankle), dated 2026-10-01."
KNEE = "This study: MRI KNEE without CONTRAST (MRI; knee), dated 2026-10-01."
SHOULDER = "This study: MRI SHOULDER (MRI; shoulder), dated 2026-10-01."
ANKLE = "This study: MRI ANKLE (MRI; ankle), dated 2026-10-01."
HIP = "This study: MRI HIP (MRI; hip), dated 2026-10-01."
FINGER = "This study: XR FINGER (X-ray; finger), dated 2026-10-01."
RIGHT_NOT_LEFT = "Your record says the right side; the scan file says the left side."


@pytest.mark.parametrize("study,said", [
    # the side is tied to this study's body part, whatever else the sentence names
    (ANKLE_STUDY, "Right ankle and forearm pain after a fall."),
    (ANKLE_STUDY, "Right ankle pain radiating up the arm."),
    (ANKLE_STUDY, "Right ankle pain, no elbow pain."),
    (ANKLE_STUDY, "Hand surgery consult. Mass on the right ankle, also elbow pain, referred for MRI."),
    (ANKLE_STUDY, "Right ankle lump and left shoulder pain."),
    (ANKLE_STUDY, "Left ankle sprain, healing; lump on the ankle (R) since last week, and knee pain."),
    (KNEE, "Right knee pain, leg gives way."), (SHOULDER, "Right shoulder pain, cannot lift arm."),
    (ANKLE, "Right ankle and foot swelling."), (HIP, "Right hip and groin pain."),
    # the radius and the ulna count with the ankle
    (XR_ANKLE, "Fall. Right distal radius fracture, cast applied."), (XR_ANKLE, "Fracture of the right ulna."),
    (ANKLE_STUDY, "Fall onto the hand. Fracture of the distal radius, right."),
    # reason and summary are written as separate sentences, and are read together
    (ANKLE_STUDY, "Ankle lump. Right side, firm, grew over two weeks."),
    (ANKLE_STUDY, "Ankle pain. Right-sided swelling."),
    (XR_ANKLE, "Right-sided swelling after a fall. Ankle tender, cast applied."),
])
def test_a_visit_that_ties_the_side_to_this_studys_body_part_counts(study, said):
    got = _check(study + VISIT_SAYS + said)
    assert got["record"].get("side") == "the right" and got["notices"][0] == RIGHT_NOT_LEFT, got


@pytest.mark.parametrize("study,said", [
    # the side is tied to another body part: nothing is said, as the first fix had it
    (ANKLE_STUDY, "Right ankle sprain and a lump on the ankle."),
    (ANKLE_STUDY, "Right ankle sprain follow-up. Ankle healing well."),
    (ANKLE_STUDY, "Fell on outstretched right arm, ankle swollen."),
    (ANKLE_STUDY, "Ankle lump. Also right shoulder pain."),
    (ANKLE_STUDY, "Ankle lump. Right side, firm. Also knee pain since the spring."),
    (ANKLE_STUDY, "Pain in the right ankle and ankle."),
    (FINGER, "Fall. Right distal radius fracture, cast applied."),
    (KNEE, "Right distal radius fracture; knee bruised."),
    (HIP, "Right knee replacement last year. Hip pain since."),
    # which hand the person uses, and both sides named, place nothing
    (ANKLE_STUDY, "Right-handed. Lump on the ankle."), (ANKLE_STUDY, "Right hand dominant, ankle lump and elbow pain."),
    (ANKLE_STUDY, "Right ankle lump; left ankle normal."), (ANKLE_STUDY, "Right ankle worse than left, and arm pain."),
])
def test_a_side_tied_to_another_body_part_still_places_nothing(study, said):
    for laterality, files in (("left", True), ("", True), ("", False)):
        got = _check(study + VISIT_SAYS + said, laterality, files)
        assert "side" not in got["record"] and not any("side" in n for n in got["notices"]), (laterality, got)


def test_through_the_read_a_side_in_the_visits_summary_is_read_with_its_reason(harness, ac, one_read):
    study = left_ankle(ac)
    visit(ac, "2026-09-01", "Right ankle sprain follow-up", "Ankle healing well.")
    visit(ac, "2026-09-22", "Ankle lump", "Right side, firm, grew over two weeks.")
    draft = read_left_ankle(harness, ac, study)
    assert "reason: Ankle lump. Right side, firm, grew over two weeks." in draft["history"]["text"]
    assert draft["reconciliation"]["location_check"]["notices"] == [RIGHT_NOT_LEFT]
