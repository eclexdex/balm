"""An AI read the person reviewed is presented as reviewed (ERRATA E26).

The third real review: a study had seven AI reads and the person had marked
one (a threaded read) as reviewed. The study's block carried that read's
content and, for the six others, the fixed line "has not been reviewed, so it
was not used". Eleven claim quotes cited that line, none the label of the
reviewed read, and the answer said the computer read was not reviewed and not
used while resting on its content. For the swarm's seats a study's reads are
kept apart: the read the person reviewed under a heading that says what it is,
then one line, which cannot be taken to be about it, for the others.
Synthetic data only."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))
from swarmhelpers import content_lanes, create_run, referee_json, script_rounds, wait_run  # noqa: E402

from balm.core import timeline as tl  # noqa: E402
from balm.lanes.swarm import LANE  # noqa: E402
from balm.lanes.swarm.engine import run as R  # noqa: E402
from balm.lanes.swarm.engine import sources as S  # noqa: E402
from balm.testing import make_harness  # noqa: E402

PICTURES = "FROM THE PICTURES ALONE (fixed before the model was told anything about the person)"
HEAD = "AI READ OF THIS STUDY THAT THE PERSON HAS LOOKED AT AND ACCEPTED"
NOT_SAID = ("not used", "was not used", "not been reviewed, so", "exists but has not been reviewed")


def threaded(draft_id, created, reviewed, said="a dark round area under the marker (synthetic)"):
    return {"id": draft_id, "status": "draft", "model": "invented-vision", "reviewed": reviewed, "created": created,
            "draft": {"version": 3, "method": "threaded-1", "status": "ok",
                      "pictures_only": {"status": "ok", "reads": 3, "reads_ok": 3, "chosen_read": 2, "abnormal": "yes",
                                        "where": "under the marker", "most_likely": "a simple cyst (synthetic)",
                                        "features_sure": [{"feature": said}], "fields": []},
                      "findings": [{"region": "unspecified", "finding": said}],
                      "reconciliation": {"status": "ok", "fits": ["a lump was felt there"], "conflicts": [],
                                         "how_soon": "routine", "why_that_soon": "no warning sign"},
                      "coverage": {"series_total": 13, "series_read": 4}}}


def unreviewed(n, created):
    return threaded(f"ad_u{n}", created, False, said=f"INVENTED-UNREVIEWED-FINDING-{n}")


REVIEWED = threaded("ad_r", "2026-11-08T14:00:00+00:00", True)
# seven reads of one study, newest first as the imaging card exports them: the reviewed one is neither
# the newest nor the oldest
SEVEN = [unreviewed(1, "2026-11-10T09:00:00+00:00"), unreviewed(2, "2026-11-09T09:00:00+00:00"), REVIEWED,
         unreviewed(3, "2026-11-07T09:00:00+00:00"), unreviewed(4, "2026-11-06T09:00:00+00:00"),
         unreviewed(5, "2026-11-05T09:00:00+00:00"), unreviewed(6, "2026-11-04T09:00:00+00:00")]


def study_export(drafts, **more):
    files = {"imaging/st_mr/study.json": {"id": "st_mr", "modality": "MR", "body_part": "ANKLE", "study_date": "2026-09-20",
                                          "desc": "MRI ANKLE W WO CONTRAST", "series_count": 13, "notes": [],
                                          "ai_drafts": drafts, **more}}
    for d in drafts:   # the imaging card exports each read as its own file too
        files[f"imaging/st_mr/ai-draft-{d['id']}.json"] = d
    return {"imaging": files}


STUDY = S.RecordSummary(id="7", card="imaging", kind="study", title="MR study uploaded", occurred_at="2026-09-20",
                        ref_type="study", ref_id="st_mr")


def swarm_source(drafts, **more):
    return S.LaneContentSource(content_lanes(study_export(drafts, **more)), lambda card: None, S.WHOLE,
                               S.SWARM_NOT_RECORDS, strict=True)


def body(block):
    return block.split("\n")[1:]


def test_the_reviewed_read_has_its_own_heading_and_the_others_are_one_separate_line_after_it():
    source = swarm_source(SEVEN)
    blocks, missing = source.read([STUDY])
    assert missing == {} and source.exists == {}
    lines = body(blocks["7"])
    assert len(lines) == 3, "the study's own facts, the reviewed read, the line for the others"
    assert lines[0].startswith("  · ") and "MRI ANKLE with and without CONTRAST" in lines[0]
    assert lines[1].startswith(
        "  · AI READ OF THIS STUDY THAT THE PERSON HAS LOOKED AT AND ACCEPTED (an AI read of the pictures, made on "
        "2026-11-08; the person looked at it and accepted it; it is not a radiologist's report). What it says follows. ")
    assert PICTURES in lines[1] and "a dark round area under the marker (synthetic)" in lines[1]
    assert lines[2] == "  · 6 other AI reads of this study have not been reviewed and are not included."
    # the sentence that was taken to be about the reviewed read is nowhere in the block
    assert S.UNREVIEWED_DRAFT_LINE not in blocks["7"]
    for words in NOT_SAID:
        assert words not in blocks["7"], words
    for words in ("not been reviewed", "not included", "not reviewed", "other AI read"):
        assert words not in lines[0] and words not in lines[1], f"nothing near the reviewed read says {words!r}"
    assert "INVENTED-UNREVIEWED-FINDING" not in blocks["7"], "nothing of a read the person did not review"
    assert S.DEFAULT_READ_LABEL not in blocks["7"]
    assert blocks["7"].count(HEAD) == 1 and S.REVIEWED_READ_MARK == HEAD
    assert source.reviewed_reads == {"7": {"made": "2026-11-08", "accepted": "", "reviewed": 1, "unreviewed": 6}}


def test_the_heading_gives_the_day_it_was_accepted_when_the_export_says():
    accepted = dict(REVIEWED, reviewed_at="2026-11-09T18:30:00+00:00")
    source = swarm_source([unreviewed(1, "2026-11-10T09:00:00+00:00"), accepted])
    lines = body(source.read([STUDY])[0]["7"])
    assert lines[1].startswith(f"  · {HEAD} (an AI read of the pictures, made on 2026-11-08; the person looked at it and "
                               "accepted it on 2026-11-09; it is not a radiologist's report). What it says follows. ")
    assert lines[2] == "  · 1 other AI read of this study has not been reviewed and is not included."
    assert source.reviewed_reads["7"] == {"made": "2026-11-08", "accepted": "2026-11-09", "reviewed": 1, "unreviewed": 1}
    # a read with no usable date says none
    undated = swarm_source([dict(REVIEWED, created="c")])
    assert body(undated.read([STUDY])[0]["7"])[1].startswith(
        f"  · {HEAD} (an AI read of the pictures; the person looked at it and accepted it; it is not a radiologist's "
        "report). What it says follows. ")


def test_of_several_reviewed_reads_the_latest_is_presented_and_the_others_are_counted():
    older = threaded("ad_r0", "2026-11-06T10:00:00+00:00", True, said="OLDER-REVIEWED-READ")
    middle = threaded("ad_r1", "2026-11-07T10:00:00+00:00", True, said="MIDDLE-REVIEWED-READ")
    source = swarm_source([unreviewed(1, "2026-11-10T09:00:00+00:00"), REVIEWED, middle, older])
    blocks, missing = source.read([STUDY])
    lines = body(blocks["7"])
    assert len(lines) == 3
    assert lines[1].startswith(
        f"  · {HEAD} (an AI read of the pictures, made on 2026-11-08; the person looked at it and accepted it; it is "
        "not a radiologist's report). It is the latest of the 3 AI reads of this study that the person has accepted; "
        "the other 2 are not shown. What it says follows. ")
    assert "a dark round area under the marker (synthetic)" in lines[1]
    assert "OLDER-REVIEWED-READ" not in blocks["7"] and "MIDDLE-REVIEWED-READ" not in blocks["7"]
    assert lines[2] == "  · 1 other AI read of this study has not been reviewed and is not included."
    assert source.reviewed_reads["7"]["reviewed"] == 3 and source.reviewed_reads["7"]["unreviewed"] == 1
    # the latest is the latest whatever order the export lists them in; of two, "the other one"
    two = swarm_source([older, REVIEWED])
    line = body(two.read([STUDY])[0]["7"])[1]
    assert "It is the latest of the 2 AI reads of this study that the person has accepted; the other one is not shown." in line
    assert "a dark round area under the marker (synthetic)" in line and len(body(two.read([STUDY])[0]["7"])) == 2
    # accepted later counts as later than made later, when the export says when
    late = dict(older, reviewed_at="2026-11-10T08:00:00+00:00")
    assert "OLDER-REVIEWED-READ" in swarm_source([dict(REVIEWED, reviewed_at="2026-11-09T08:00:00+00:00"), late]).read(
        [STUDY])[0]["7"]


def test_a_study_whose_reads_are_all_unreviewed_and_every_other_caller_are_as_before():
    # none reviewed: the study exists and was not read (the existence rule), as before
    source = swarm_source([unreviewed(1, "2026-11-10T09:00:00+00:00"), unreviewed(2, "2026-11-09T09:00:00+00:00")])
    blocks, missing = source.read([STUDY])
    assert source.exists == {"7": "not_reviewed"} and source.reviewed_reads == {} and HEAD not in blocks["7"]
    # with a report on file the one line about an unreviewed read stays what it was
    reported = swarm_source([unreviewed(1, "2026-11-10T09:00:00+00:00")], report_text="Radiologist report: ganglion cyst.")
    block = reported.read([STUDY])[0]["7"]
    assert block.count(S.UNREVIEWED_DRAFT_LINE) == 1 and HEAD not in block
    # a caller that does not ask for the reads apart (Ask, the image read's own context) reads what it read
    plain = S.LaneContentSource(content_lanes(study_export(SEVEN)), lambda card: None)
    block = plain.read([STUDY])[0]["7"]
    assert S.DEFAULT_READ_LABEL in block and block.count(S.UNREVIEWED_DRAFT_LINE) == 1 and HEAD not in block
    assert plain.reviewed_reads == {}
    assert S.render_ai_draft(REVIEWED).startswith(S.DEFAULT_READ_LABEL + ".")
    assert S.ContentLimits().reads_apart is False and S.WHOLE.reads_apart is True


def test_what_the_reviewers_and_the_referee_are_told_of_a_reviewed_read():
    records = [STUDY, S.RecordSummary(id="8", card="visit", kind="visit", title="Clinic visit", occurred_at="2026-09-22",
                                      ref_type="visit", ref_id="v1")]
    rows = [{"id": "7", "made": "2026-11-08", "accepted": "", "reviewed": 1, "unreviewed": 6}, {"id": "404"}]
    note = R.reviewed_read_note(records, rows)
    assert note.startswith(f'Records with an AI read the person reviewed (under the heading {HEAD}): record 7 "MR study '
                           'uploaded". The person has looked at that read and accepted it: it WAS reviewed and it IS '
                           "part of what this review reads. ")
    for must in ("Never say that it was not reviewed, not used or not included",
                 "a line that says other AI reads were not reviewed is about different reads, never about this one",
                 "Weigh it as evidence about what the pictures show: weaker than a radiologist's report, and more than "
                 "no reading at all",
                 "a claim that does must say that it comes from an AI read the person reviewed"):
        assert must in note, must
    assert R.reviewed_read_note(records, []) == "" and R.reviewed_read_note(records, None) == ""
    assert R.reviewed_read_note(records, [{"id": "404"}]) == ""
    # the referee: the same rule, and what the answer must say
    referee = R._referee_prompt("What is the lump?", records, "[]",
                                content_stats={"records": 2, "with_content": 2, "reviewed_reads": rows})
    assert note in referee
    assert ("In the synthesis, say in plain words which part rests on an AI read the person reviewed, and that a "
            "radiologist's report of that study would confirm or correct it.") in referee
    assert HEAD not in R._referee_prompt("What is the lump?", records, "[]", content_stats={"records": 2, "with_content": 2})
    # a seat is told when it is shown that record's content, and not otherwise
    blocks = R.ContentBlocks({"7": "record 7 …", "8": "record 8 …"}, reviewed_reads=rows)
    assert note in R._seat_context("historian", "What is the lump?", records, blocks)
    assert note in R._seat_context("radiology", "What is the lump?", records, blocks)
    assert HEAD not in R._seat_context("visit", "What is the lump?", records, blocks)


def test_the_answers_own_sentence_about_a_reviewed_read():
    records = [STUDY]
    rows = [{"id": "7", "reviewed": 1, "unreviewed": 6}]
    said = ('Among what this review read is an AI read of "MR study uploaded" that you looked at and accepted. Whatever '
            "here rests on it rests on an AI read, not on a radiologist's report: a radiologist's report of that study "
            "would confirm or correct it.")
    assert R.reviewed_read_sentence(records, rows) == said
    assert R.reviewed_read_sentence(records, []) == "" and R.reviewed_read_sentence(records, [{"id": "404"}]) == ""
    # a write-up that calls the read unreviewed, or says nothing of it, does not stand in for the sentence
    for wrong in ("The computer read was not reviewed and was not used.",
                  "The AI read has not been reviewed; a radiologist should look.",
                  "The AI image read was unreviewed, so a radiologist's report is needed.",
                  "An unreviewed AI read suggests a cyst; a radiologist's report is needed.",
                  "The AI read was not used. You reviewed your medicines with a radiologist.",
                  "The lump is most likely a cyst.",
                  "A radiologist's report would settle it."):
        assert R.reviewed_read_sentence(records, rows, wrong) == said, wrong
    # one that says it in its own words is not repeated: the point is made once (the fourth real review
    # had it twice, once in the write-up's words and once in this sentence)
    for right in (
            "The lump is most likely a cyst. This rests on an AI read of the scan that you reviewed; a radiologist's "
            "report would confirm or correct it.",
            "This part rests on an AI read that you reviewed. A radiologist's report would confirm or correct it.",
            "That explanation rests on an AI read the person reviewed, not a radiologist's report.",
            "It rests on an AI read you reviewed, which has not been reviewed by a radiologist.",
            "This rests on the AI read you accepted (6 other AI reads were not reviewed and are not included); a "
            "radiologist's report would confirm it.",
            "The AI-generated reading of the MRI, which you looked at and accepted, points to a cyst; it is not a "
            "radiologist's report.",
            "You reviewed the AI read of the MRI; it is not a radiologist's report.",
            'The record "Document added: mri.v2.pdf" aside, the AI image read of the MRI was reviewed by you, and a '
            "radiologist has not reported it.",
            "The reading made by the AI, which you approved, suggests a cyst; ask for a radiologist's report."):
        assert R.reviewed_read_sentence(records, rows, right) == "", right
        assert R.says_read_was_reviewed(right) == (True, True)
    # the first half said and the second not: the second half alone
    half = "This part rests on an AI read that you reviewed."
    assert R.reviewed_read_sentence(records, rows, half) == (
        "A radiologist's report of that study would confirm or correct what rests on that AI read.")
    assert R.says_read_was_reviewed(half) == (True, False) and R.says_read_was_reviewed("") == (False, False)
    assert R.says_read_was_reviewed("The AI read was not used.") == (False, False)
    for sentence in (said, R.reviewed_read_sentence(records + [S.RecordSummary(
            id="9", card="imaging", kind="study", title="CT study uploaded", occurred_at="2026-09-01", ref_type="study",
            ref_id="st_ct")], rows + [{"id": "9"}])):
        for never in ("not reviewed", "not been reviewed", "unreviewed", "not used", "not read", "no reading"):
            assert never not in sentence, never
    assert "are AI reads of" in R.reviewed_read_sentence(
        records + [S.RecordSummary(id="9", card="imaging", kind="study", title="CT study uploaded",
                                   occurred_at="2026-09-01", ref_type="study", ref_id="st_ct")], rows + [{"id": "9"}])


VISIT = {"visit": {"visit.json": {"visits": [
    {"id": "v1", "reason": "ankle lump", "summary": "Synthetic record. A lump on the ankle for six months; not painful."}]}}}


def emit(uid, card, kind, title, ref_type, ref_id, when):
    return str(tl.emit(uid, card=card, kind=kind, occurred_at=when, title=title, ref_type=ref_type, ref_id=ref_id))


def test_a_review_over_a_study_with_one_reviewed_and_six_unreviewed_reads_never_calls_the_reviewed_read_unreviewed():
    harness = make_harness(lanes=[LANE, *content_lanes({**VISIT, **study_export(SEVEN)})])
    try:
        ac = harness.login(consents=("store", "ai_processing", "swarm"))
        uid = ac.user["id"]
        visit = emit(uid, "visit", "visit", "Synthetic clinic: ankle lump", "visit", "v1", "2026-09-22")
        mr = emit(uid, "imaging", "study", "MR study uploaded", "study", "st_mr", "2026-09-20")
        got = ac.get("/api/swarm/records?limit=200").json()["data"]
        assert {str(e["id"]): e.get("note") for e in got["events"]} == {visit: None, mr: None}, "offered, and read"
        script_rounds(harness.fake_ai, visit, readers=("historian", "visit", "radiology"), lit=False)
        d = wait_run(ac, create_run(ac, "What is the lump in my ankle?", [visit, mr]).json()["data"]["run_id"])
        assert d["status"] == "held", d.get("error")
        content = d["content"]
        assert (content["records"], content["with_content"], content["title_only"]) == (2, 2, [])
        assert "exists_only" not in content, "the study was read: it is not listed as not read"
        assert content["reviewed_reads"] == [{"id": mr, "made": "2026-11-08", "accepted": "", "reviewed": 1, "unreviewed": 6}]
        prompts = {c["purpose"]: c["messages"][1]["content"] for c in harness.fake_ai.calls}
        for purpose in ("swarm.agent.historian", "swarm.agent.radiology", "swarm.integrate", "swarm.check"):
            p = prompts[purpose]
            assert f"  · {HEAD} (an AI read of the pictures, made on 2026-11-08; the person looked at it and accepted it; " \
                   "it is not a radiologist's report). What it says follows. " in p, purpose
            assert "  · 6 other AI reads of this study have not been reviewed and are not included." in p
            assert p.index(HEAD + " (an AI read") < p.index("6 other AI reads of this study")
            assert S.UNREVIEWED_DRAFT_LINE not in p and "INVENTED-UNREVIEWED-FINDING" not in p, purpose
            assert "it WAS reviewed and it IS part of what this review reads" in p, purpose
        assert HEAD not in prompts["swarm.agent.visit"], "the visit reader is not shown the study"
        referee = prompts["swarm.referee"]
        assert "Weigh it as evidence about what the pictures show: weaker than a radiologist's report" in referee
        assert "say in plain words which part rests on an AI read the person reviewed" in referee
        assert "EXISTS, NOT READ" not in referee
        # the sentences the engine itself puts in the answer
        text = d["synthesis"]["text"]
        assert ('Among what this review read is an AI read of "MR study uploaded" that you looked at and accepted. '
                "Whatever here rests on it rests on an AI read, not on a radiologist's report: a radiologist's report "
                "of that study would confirm or correct it.") in text
        for never in ("did not read", "no reading on file", "not reviewed", "not been reviewed", "unreviewed",
                      "was not used", "not used"):
            assert never not in text, never
        assert ac.post(f"/api/swarm/runs/{d['id']}/release").status_code == 200
        for fmt in ("txt", "html"):
            sheet = ac.get(f"/api/swarm/runs/{d['id']}/export?format={fmt}").text
            assert "that you looked at and accepted" in sheet
            for never in ("no reading on file", "has not been reviewed", "was not used"):
                assert never not in sheet, never
    finally:
        harness.close()


def test_a_write_up_that_already_says_it_is_not_followed_by_the_same_point_again():
    """The fourth real review: the point stood in the answer twice, once in the
    write-up's own words and once in the sentence the engine adds."""
    own = ("The lump is most likely a simple cyst. That rests on an AI read of the scan that you reviewed, not on a "
           "radiologist's report; a radiologist's report would confirm or correct it.")
    harness = make_harness(lanes=[LANE, *content_lanes({**VISIT, **study_export(SEVEN)})])
    try:
        ac = harness.login(consents=("store", "ai_processing", "swarm"))
        uid = ac.user["id"]
        visit = emit(uid, "visit", "visit", "Synthetic clinic: ankle lump", "visit", "v1", "2026-09-22")
        mr = emit(uid, "imaging", "study", "MR study uploaded", "study", "st_mr", "2026-09-20")
        script_rounds(harness.fake_ai, visit, readers=("historian", "visit", "radiology"), lit=False,
                      referee=referee_json(text=own), referee_final=referee_json(text=own))
        d = wait_run(ac, create_run(ac, "What is the lump in my ankle?", [visit, mr]).json()["data"]["run_id"])
        assert d["status"] == "held", d.get("error")
        text = d["synthesis"]["text"]
        assert own in text
        assert text.count("AI read") == 1 and text.count("radiologist's report would confirm or correct") == 1
        assert "Among what this review read" not in text and "looked at and accepted" not in text
        assert d["content"]["reviewed_reads"][0]["id"] == mr
    finally:
        harness.close()
