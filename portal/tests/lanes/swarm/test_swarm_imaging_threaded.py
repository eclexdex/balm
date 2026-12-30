"""ERRATA E19: a threaded imaging read reaches the seats as two labelled parts,
in this order: the verdict from the pictures alone (what at least two of its
independent reads agreed on, each value with how many reads gave it; frozen
before the model was told anything about the person), then its reconciliation
with the person's record. What the software itself worked out (where record and pictures
part) is labelled as such. Only a draft the person has marked reviewed reaches
the seats; an unreviewed one is one line. Invented content; a fake lane stands
in for the imaging export hook."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from balm.lanes.swarm.engine import sources as S
from balm.lanes.swarm.engine.sources import RecordSummary

REVIEWED_LABEL = "AI draft (marked as looked at by the person; not a radiologist's report)"
PICTURES = "FROM THE PICTURES ALONE (fixed before the model was told anything about the person)"
RECORD = "AGAINST THE PERSON'S RECORD"
SOFTWARE = "RECORD AND PICTURES COMPARED BY THE SOFTWARE, NOT THE MODEL"
NO_SIDE = ("Side could not be determined from these pictures: the scan files do not record which way the "
           "pictures face, so the AI was told not to name left or right, thumb side or little-finger side, "
           "palm side or back.")
def _field(name, label, votes, of=3):
    """One fixed field of an agreed verdict, as the imaging lane stores it."""
    (top, count), rest = votes[0], votes[1:]
    agreed = count >= 2
    if agreed:
        others = "; ".join(f"{v}: {n}" for v, n in rest)
        line = f"{label}: {top} ({count} of {of} reads" + (f"; {others}" if others else "") + ")"
    elif of == 1:
        line = f"{label}: {top} (one read)"
    else:
        line = f"{label}: the reads did not agree (" + ", ".join(f"{v}: {n}" for v, n in votes) + ")"
    return {"name": name, "label": label, "value": top if agreed or of == 1 else "",
            "count": count if agreed or of == 1 else 0, "of": of, "agreed": agreed,
            "votes": [{"value": v, "count": n} for v, n in votes], "line": line}


FIELDS = [
    _field("abnormal", "Anything abnormal", [("yes", 3)]),
    _field("contents", "Contents", [("fluid-like", 2), ("solid", 1)]),
    _field("fluid_bright", "Bright on fluid-sensitive pictures", [("yes", 3)]),
    _field("enhancement", "Enhancement after contrast", [("thin rim only", 2), ("solid or centre", 1)]),
    _field("margins", "Margins", [("well defined", 1), ("ill defined", 1), ("cannot tell", 1)]),
    _field("surrounding", "Swelling or fluid in the surrounding tissue", [("yes", 2), ("cannot tell", 1)]),
    _field("leading_kind", "Leading kind", [("cyst-like", 2), ("solid mass", 1)]),
]
VERDICT = {
    "status": "ok", "reads": 3, "reads_ok": 3, "chosen_read": 2, "fields": FIELDS, "failed_reads": [],
    "abnormal": "yes", "where": "directly under the marker, between the skin and the bone",
    "features_sure": [
        {"feature": "A round area that is bright on the fluid-sensitive series.", "series": ["se_2"],
         "series_names": ["COR STIR"], "pictures": [3], "frame_ref": {"instance": "in_3", "frame": 0, "series": "se_2"}},
        {"feature": "A thin rim that is brighter after contrast.", "series": ["se_4"],
         "series_names": ["COR T1 POST"], "pictures": []}],
    "said_absent": [{"feature": "No stalk towards the joint is seen.", "series": ["se_2"],
                     "series_names": ["COR STIR"], "pictures": []}],
    "most_likely": "a fluid-filled cyst", "alternatives": ["a solid lump", "an inflamed tendon sheath"],
    "could_not_determine": ["whether it connects to the joint"],
    "frozen": {"sha256": "0" * 64, "before_record": True}}
RECONCILIATION = {
    "status": "ok", "reason": "", "fits": ["a lump that came up over two weeks fits a fluid-filled cyst"],
    "conflicts": ["the record places it on the palm side"], "how_soon": "within 1-2 weeks",
    "why_that_soon": "It is growing and it hurts.",
    "location_check": {"method": "words-1", "record": {"surface": "the palm side"}, "pictures": {},
                       "notices": ["Your record places the problem on the palm side; the pictures alone did "
                                   "not show that."]}}


def _draft(reviewed=True, **over):
    draft = {"version": 3, "method": "threaded-1", "label": "aiDraft", "status": "ok",
             "pictures_only": json.loads(json.dumps(VERDICT)),
             "findings": [{"region": "unspecified", "finding": f["feature"]} for f in VERDICT["features_sure"]],
             "orientation": {"from_file": "none", "laterality": "", "note": NO_SIDE},
             "history": {"attached": True, "why_not": "", "text": "This study: MRI ANKLE. Reason: lump on the palm side."},
             "reconciliation": json.loads(json.dumps(RECONCILIATION)),
             "turns": [{"n": 1, "series_number": 1, "name": "SAG T1", "question": "What lies under the marker?",
                        "answer": "A dark round area, working note.", "status": "answered"}],
             "coverage": {"series_total": 13, "series_read": 4, "pictures_total": 358, "pictures_read": 51},
             "cost": {"calls": 15, "seconds": 160.5, "tokens_in": 380000, "tokens_out": 9000}}
    draft.update(over)
    return {"id": "ad_1", "status": "draft", "model": "invented-vision", "reviewed": reviewed, "created": "c",
            "draft": draft}


def test_the_frozen_verdict_comes_first_and_the_reconciliation_second_each_labelled():
    text = S.render_ai_draft(_draft())
    assert text.startswith(REVIEWED_LABEL + ". The model read the pictures 3 times, each read a conversation of "
                           "its own. Between them the reads looked at 4 of the study's 13 series")
    assert text.index(PICTURES) < text.index(RECORD) < text.index(SOFTWARE)
    pictures = text[text.index(PICTURES):text.index(RECORD)]
    record = text[text.index(RECORD):text.index(SOFTWARE)]
    for said in ("Where: directly under the marker, between the skin and the bone",
                 "Sure it saw: A round area that is bright on the fluid-sensitive series. | A thin rim that is "
                 "brighter after contrast", "Most likely: a fluid-filled cyst",
                 "Alternatives: a solid lump; an inflamed tendon sheath",
                 "Could not determine: whether it connects to the joint"):
        assert said in pictures, said
    # nothing from the record sits in the pictures part, and no finding sits in the record part
    assert "palm" not in pictures.replace(NO_SIDE, "") and "two weeks" not in pictures
    assert "Sure it saw" not in record and "bright on the fluid-sensitive" not in record
    assert "it does not change the verdict above" in record
    assert "Fits: a lump that came up over two weeks fits a fluid-filled cyst" in record
    assert "Conflicts or not shown by the pictures: the record places it on the palm side" in record
    assert "How soon the model suggests being seen: within 1-2 weeks (It is growing and it hurts)" in record
    assert text.endswith(SOFTWARE + ": The person's record places the problem on the palm side; the pictures "
                         "alone did not show that.")
    # words only: no ids, picture references, working notes, costs or the attached record itself
    for raw in ("se_2", "in_3", "frame_ref", "sha256", "working note", "380000", "Reason: lump", "threaded-1",
                "confidence", "%"):
        assert raw not in text, raw


def test_the_agreed_values_reach_the_seats_with_their_counts_and_what_varied_is_set_apart():
    text = S.render_ai_draft(_draft())
    pictures = text[text.index(PICTURES):text.index(RECORD)]
    assert ("Agreed by at least two reads: Anything abnormal: yes (3 of 3 reads) | Contents: fluid-like (2 of 3 "
            "reads; solid: 1) | Bright on fluid-sensitive pictures: yes (3 of 3 reads) | Enhancement after "
            "contrast: thin rim only (2 of 3 reads; solid or centre: 1) | Swelling or fluid in the surrounding "
            "tissue: yes (2 of 3 reads; cannot tell: 1) | Leading kind: cyst-like (2 of 3 reads; solid mass: 1).") \
        in pictures
    assert ("Varied between reads (not agreed; disagreement between reads means the pictures were hard for the "
            "model to read on that point): Margins: the reads did not agree (well defined: 1, ill defined: 1, "
            "cannot tell: 1).") in pictures
    assert pictures.index("Agreed by at least two reads") < pictures.index("Varied between reads") \
        < pictures.index("The words that follow are those of read 2, the read that matched the others on the "
                         "most points") < pictures.index("Where:")
    assert "Margins" not in pictures[:pictures.index("Varied between reads")]
    assert "Abnormal: yes" not in pictures, "the agreed line says it, with its count"
    for raw in ("fluid_bright", "leading_kind", "votes", "chosen_read", "reads_ok"):
        assert raw not in text


def test_fewer_than_three_successful_reads_are_said_to_the_seats():
    two = _draft()
    two["draft"]["pictures_only"].update(reads_ok=2, chosen_read=1, fields=[
        _field("abnormal", "Anything abnormal", [("yes", 2)], of=2),
        _field("enhancement", "Enhancement after contrast", [("thin rim only", 1), ("solid or centre", 1)], of=2)],
        failed_reads=[{"read": 3, "reason": "the AI took too long to answer"}])
    text = S.render_ai_draft(two)
    assert "The model read the pictures 3 times, each read a conversation of its own; 2 of them gave a verdict." in text
    assert "Agreed by at least two reads: Anything abnormal: yes (2 of 2 reads)." in text
    assert "Enhancement after contrast: the reads did not agree (thin rim only: 1, solid or centre: 1)" in text
    one = _draft()
    one["draft"]["pictures_only"].update(reads_ok=1, chosen_read=3, fields=[
        _field("abnormal", "Anything abnormal", [("yes", 1)], of=1),
        _field("leading_kind", "Leading kind", [("solid mass", 1)], of=1)])
    text = S.render_ai_draft(one)
    assert "; 1 of them gave a verdict." in text
    assert ("Only one read gave a verdict, so nothing was confirmed by a second read. It gave: Anything abnormal: "
            "yes (one read) | Leading kind: solid mass (one read). The words that follow are those of read 3, "
            "the one read that gave a verdict.") in text
    assert "Agreed by at least two reads" not in text and "Varied between reads" not in text
    # an install set to one read per draft says so, without the "only"
    single = _draft()
    single["draft"]["pictures_only"].update(reads=1, reads_ok=1, chosen_read=1, fields=[
        _field("abnormal", "Anything abnormal", [("yes", 1)], of=1)])
    text = S.render_ai_draft(single)
    assert "One read was made, so nothing was confirmed by a second read. It gave: Anything abnormal: yes (one read)." \
        in text and "read the pictures" not in text and "The words that follow" not in text


def test_a_threaded_draft_without_fixed_fields_says_what_its_one_read_saw():
    """The first drafts of this method carried one read and no fixed fields."""
    old = _draft()
    for key in ("reads", "reads_ok", "chosen_read", "fields", "failed_reads"):
        old["draft"]["pictures_only"].pop(key)
    text = S.render_ai_draft(old)
    assert text.startswith(REVIEWED_LABEL + ". The model looked at 4 of the study's 13 series in one conversation;")
    assert PICTURES + ": Abnormal: yes. Where: directly under the marker" in text
    assert "Agreed by" not in text and "Varied" not in text and "Most likely: a fluid-filled cyst" in text


def test_what_the_model_said_was_absent_is_marked_as_less_reliable():
    text = S.render_ai_draft(_draft())
    assert ("Said to be absent or normal (less reliable: the model saw only part of each series, and it often "
            "says a structure is absent that it was not shown): No stalk towards the joint is seen") in text
    assert "No stalk" not in text[text.index("Sure it saw"):text.index("Most likely")]
    plain = _draft()
    plain["draft"]["pictures_only"]["said_absent"] = []
    assert "Said to be absent" not in S.render_ai_draft(plain)


def test_sides_the_pictures_cannot_support_are_said_to_the_seats():
    text = S.render_ai_draft(_draft())
    assert NO_SIDE in text and "still used these side" not in text
    named = _draft()
    named["draft"]["pictures_only"]["direction_words"] = ["dorsal", "ulnar"]
    assert ("The model still used these side or direction words, which the pictures cannot support: "
            "dorsal, ulnar.") in S.render_ai_draft(named)
    from_file = _draft(orientation={"from_file": "all", "laterality": "left",
                                    "note": "Directions come from the scan files, not from the AI."})
    assert "Directions come from the scan files, not from the AI." in S.render_ai_draft(from_file)
    assert "could not be determined" not in S.render_ai_draft(from_file)


@pytest.mark.parametrize("section,words", [
    ({"status": "not_run", "reason": "Your record was not compared with the pictures: reading across cards "
                                     "needs the Swarm review consent, which is off.", "location_check": None},
     "none. The person's record was not compared with the pictures: reading across cards needs the Swarm "
     "review consent, which is off."),
    ({"status": "failed", "reason": "The AI did not answer when shown your record: the AI took too long to "
                                    "answer.", "location_check": RECONCILIATION["location_check"]},
     "none. The AI did not answer when shown the person's record: the AI took too long to answer."),
])
def test_a_draft_without_a_reconciliation_says_so_and_keeps_the_verdict(section, words):
    text = S.render_ai_draft(_draft(reconciliation=section))
    assert PICTURES in text and "Most likely: a fluid-filled cyst" in text
    assert text[text.index(RECORD):].split(": ", 1)[1].startswith(words)
    assert "Fits:" not in text and "How soon" not in text
    # what the software worked out does not need the model's reconciliation
    assert (SOFTWARE in text) is bool(section["location_check"])


def test_a_read_that_gave_no_verdict_offers_nothing_to_use():
    text = S.render_ai_draft(_draft(status="empty", findings=[], pictures_only={
        "status": "failed", "reason": "the AI's answer was cut off before it finished"}))
    assert text == (REVIEWED_LABEL + ". The model looked at 4 of the study's 13 series in one conversation; of a "
                    "series of slices it sees one batch, not every slice. " + PICTURES + ": the model gave no "
                    "verdict (the AI's answer was cut off before it finished), so there is nothing from this "
                    "read to use.")
    none_of_three = S.render_ai_draft(_draft(status="empty", findings=[], pictures_only={
        "status": "failed", "reason": "the AI took too long to answer", "reads": 3, "reads_ok": 0}))
    assert ("The model read the pictures 3 times, each read a conversation of its own; 0 of them gave a verdict. "
            "Between them the reads looked at 4 of the study's 13 series") in none_of_three
    assert "the model gave no verdict (the AI took too long to answer)" in none_of_three
    assert RECORD not in text and "palm" not in text


@pytest.mark.parametrize("flag", [False, None, 0, "true", "yes"])
def test_an_unreviewed_threaded_draft_is_one_line_with_nothing_from_it(flag):
    text = S.render_ai_draft(_draft(reviewed=flag))
    assert text == S.UNREVIEWED_DRAFT_LINE
    for leaked in ("cyst", "marker", "palm", "two weeks", "1-2 weeks", PICTURES, RECORD):
        assert leaked not in text


def _source(draft):
    export = {
        "imaging/st_1/study.json": json.dumps({"id": "st_1", "study_date": "2026-10-01", "desc": "MRI ANKLE W WO",
                                               "notes": [], "ai_drafts": [draft], "concordances": []}).encode(),
        "imaging/st_1/ai-draft-ad_1.json": json.dumps(draft).encode(),
    }
    lane = SimpleNamespace(id="imaging", export=lambda ctx: export)
    return S.LaneContentSource([lane], lambda lane_id: SimpleNamespace(lane=lane_id))


STUDY = RecordSummary(id="1", card="imaging", kind="study", title="MR study uploaded",
                      occurred_at="2026-10-01", ref_type="study", ref_id="st_1")
ENTRY = RecordSummary(id="2", card="imaging", kind="ai_draft", title="AI draft ready for review (2 findings)",
                      occurred_at="2026-10-01", ref_type="draft", ref_id="ad_1")


def test_a_reviewed_threaded_draft_reaches_a_seat_through_the_imaging_export_once():
    block = _source(_draft()).blocks([STUDY])["1"]
    assert block.count(PICTURES) == 1 and block.count(RECORD) == 1, "nested and as its own file: once"
    assert block.index(PICTURES) < block.index(RECORD)
    assert "desc: MRI ANKLE with and without" in block
    for raw in ("working note", "What lies under the marker?", "Reason: lump"):
        assert raw not in block, "turns, questions and the attached record are not passed piece by piece"


def test_an_unreviewed_threaded_draft_reaches_a_seat_as_one_line_and_is_not_content_on_its_own():
    source = _source(_draft(reviewed=False))
    block = source.blocks([STUDY])["1"]
    assert block.count(S.UNREVIEWED_DRAFT_LINE) == 1
    for leaked in ("cyst", "under the marker", "palm side", "1-2 weeks", "No stalk", PICTURES, RECORD, SOFTWARE):
        assert leaked not in block, leaked
    blocks, missing = source.read([ENTRY])
    assert blocks == {} and missing == {"2": "not_reviewed"}


def test_earlier_drafts_are_rendered_as_before():
    two_read = {"id": "ad_0", "reviewed": True, "draft": {"version": 2, "findings": [
        {"region": "distal radius", "finding": "Bright lesion", "basis": "both"}],
        "coverage": {"series_total": 3, "series_read": 3, "series_compared": 3}}}
    text = S.render_ai_draft(two_read)
    assert "The model read each series twice" in text and "Reported by both reads (1)" in text
    assert PICTURES not in text and RECORD not in text
    oldest = {"id": "ad_00", "reviewed": True, "draft": {"findings": [
        {"region": "distal femur", "finding": "possible cortical irregularity", "confidence": 0.97}]}}
    assert "How each finding was arrived at was not recorded" in S.render_ai_draft(oldest)
