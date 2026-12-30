"""E14 (adaptive swarm, Phase B): record CONTENT for the seats, through the
lanes' E1 export hooks. Synthetic data only; fake lanes stand in for real
export hooks so the adapter's shape rules are tested on their own."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from swarmhelpers import (checks_json, claim, grader_json, plan_json, referee_json,  # noqa: E402
                          script_simple, table_json)

from balm.lanes.swarm.engine import claims as C  # noqa: E402
from balm.lanes.swarm.engine import run as R  # noqa: E402
from balm.lanes.swarm.engine import sources as S  # noqa: E402
from balm.lanes.swarm.engine.sources import RecordSummary  # noqa: E402
from balm.testing import FakeAI, FakeLit  # noqa: E402


def rec(i, card, kind, ref_type, ref_id, title="synthetic"):
    return RecordSummary(id=str(i), card=card, kind=kind, title=title,
                         occurred_at="2026-10-0%d" % (i % 9 + 1), ref_type=ref_type, ref_id=ref_id)


LABS_EXPORT = {
    "labs.json": json.dumps({
        "reports": [{"id": "rep1", "kind": "pdf", "status": "done", "created": "x",
                     "panel": "CMP", "collected_at": "2026-10-03", "n_facts": 2}],
        "facts": [
            {"fact_id": "f1", "report_id": "rep1", "name": "Potassium", "value": "5.6",
             "unit": "mmol/L", "ref_low": 3.5, "ref_high": 5.1, "flag": "H", "collected": "2026-10-03"},
            {"fact_id": "f2", "report_id": "rep1", "name": "Sodium", "value": "140", "unit": "mmol/L",
             "flag": None, "collected": "2026-10-03"},
            {"fact_id": "f9", "report_id": "rep9", "name": "Glucose", "value": "999",
             "unit": "mg/dL", "flag": "HH", "collected": "2026-01-01"},
        ],
    }).encode(),
    "labs-fhir-bundle.json": b"{\"resourceType\": \"Bundle\", \"entry\": []}",
}
IMAGING_EXPORT = {
    "imaging/st_1/study.json": json.dumps({"id": "st_1", "study_uid": "1.2.3", "study_date": "2026-10-01",
                                           "body_part": "CHEST", "modality": "CT",
                                           "report_text": "Stable 6 mm nodule RUL. No new findings."}).encode(),
    "imaging/st_1/notes.json": json.dumps([{"id": "n1", "text": "ask about follow-up interval"}]).encode(),
    "imaging/st_2/study.json": json.dumps({"id": "st_2", "modality": "MR", "report_text": "OTHER STUDY"}).encode(),
    "imaging/index.json": json.dumps([{"id": "st_1", "study_date": "2026-10-01", "series": []},
                                      {"id": "st_2", "study_date": "2026-09-01", "series": []}]).encode(),
    "imaging/readme.txt": b"not json",
}
MEDS_EXPORT = {
    "medications.json": json.dumps([
        {"id": "m1", "name": "Lisinopril", "dose": "10 mg", "route": "oral", "schedule": "daily",
         "active": True, "start_day": "2026-09-01", "end_day": None, "notes": "evil\x07control\x1bchars"},
        {"id": "m2", "name": "Metformin", "dose": "500 mg", "active": True, "start_day": "2026-01-01"},
    ]).encode(),
    "adherence.csv": b"med_id,day,taken\n",
}


def lane(lane_id, export):
    return SimpleNamespace(id=lane_id, export=export)


def fake_lanes(calls=None):
    calls = calls if calls is not None else []

    def exp(files):
        def hook(ctx):
            calls.append(getattr(ctx, "lane_id", None))
            return files
        return hook

    return [lane("labs", exp(LABS_EXPORT)), lane("imaging", exp(IMAGING_EXPORT)),
            lane("meds", exp(MEDS_EXPORT)), SimpleNamespace(id="visit", export=None)]


def factory(lane_id):
    return SimpleNamespace(lane_id=lane_id)


# ----------------------------------------------------------- adapter rules
def test_blocks_keep_only_what_the_run_points_at():
    src = S.LaneContentSource(fake_lanes(), factory)
    records = [rec(1, "labs", "panel", "labs_report", "rep1", "CMP panel"),
               rec(2, "imaging", "study", "study", "st_1", "CT chest"),
               rec(3, "meds", "start", "med", "m1", "Lisinopril started")]
    blocks = src.blocks(records)
    assert set(blocks) == {"1", "2", "3"}
    labs = blocks["1"]
    assert "Potassium" in labs and "5.6" in labs and "flag: H" in labs
    assert "Sodium" in labs, "facts of the same report ride along via report_id"
    assert "Glucose" not in labs and "999" not in labs, "another report's facts stay out"
    img = blocks["2"]
    assert "Stable 6 mm nodule" in img and "ask about follow-up interval" in img
    assert "OTHER STUDY" not in img
    assert "1.2.3" not in img, "uids are noise, skipped"
    meds = blocks["3"]
    assert "Lisinopril" in meds and "10 mg" in meds
    assert "Metformin" not in meds
    assert "\x07" not in meds and "\x1b" not in meds, "control characters are stripped"
    assert "evil control chars" in meds


def test_missing_lane_or_export_or_bad_json_leaves_titles_only():
    def boom(ctx):
        raise RuntimeError("synthetic export failure")
    lanes = [lane("labs", boom), SimpleNamespace(id="visit", export=None),
             lane("records", lambda ctx: {"items.json": b"not json at all"})]
    src = S.LaneContentSource(lanes, factory)
    records = [rec(1, "labs", "panel", "labs_report", "rep1"),
               rec(2, "visit", "visit", "visit", "v1"),
               rec(3, "records", "item", "records_item", "it1"),
               rec(4, "genomics", "variant", "variant", "v77")]
    assert src.blocks(records) == {}
    assert S.build_content(records, {}, None) == ""


def test_export_is_called_once_per_lane_with_the_lane_id():
    calls: list = []
    src = S.LaneContentSource(fake_lanes(calls), factory)
    records = [rec(1, "labs", "panel", "labs_report", "rep1"),
               rec(2, "labs", "fact", "labs_fact", "f2"),
               rec(3, "meds", "start", "med", "m2")]
    blocks = src.blocks(records)
    assert sorted(calls) == ["labs", "meds"]
    assert "Metformin" in blocks["3"]
    # E17: the fact already sits under its report (record 1), so record 2 names it, not repeats it
    assert blocks["1"].count("Sodium") == 1 and "Potassium" in blocks["1"]
    assert "Sodium" not in blocks["2"] and "Potassium" not in blocks["2"]
    assert "1 item already listed under record 1" in blocks["2"]
    alone = src.blocks([rec(2, "labs", "fact", "labs_fact", "f2")])["2"]
    assert "Sodium" in alone and "Potassium" not in alone, "a fact ref matches that fact only"
    # the other order: the fact first, then its report, which says what it does not repeat
    flipped = src.blocks([rec(2, "labs", "fact", "labs_fact", "f2"), rec(1, "labs", "panel", "labs_report", "rep1")])
    assert "Sodium" in flipped["2"] and "Sodium" not in flipped["1"] and "Potassium" in flipped["1"]
    assert "1 item already listed under record 2" in flipped["1"]


def test_blocks_and_items_are_bounded():
    many = [{"id": f"x{i}", "report_id": "big", "name": f"Analyte{i}", "value": "1" * (S.MAX_FIELD_CHARS + 300)}
            for i in range(40)]
    src = S.LaneContentSource([lane("labs", lambda ctx: {"labs.json": json.dumps({"facts": many}).encode()})], factory)
    block = src.blocks([rec(1, "labs", "panel", "labs_report", "big")])["1"]
    assert len(block) <= S.MAX_BLOCK_CHARS + 1
    assert block.endswith("…")
    item = S.render_item({"id": "q", "name": "Long", "value": "z" * (S.MAX_FIELD_CHARS * 5)})
    assert len(item) <= S.MAX_ITEM_CHARS + 1
    assert item.count("z") == S.MAX_FIELD_CHARS, "one field is cut at the field cap"
    wide = S.render_item({"id": "q", **{f"field{i}": "w" * S.MAX_FIELD_CHARS for i in range(6)}})
    assert len(wide) == S.MAX_ITEM_CHARS + 1 and wide.endswith("…"), "many long fields are cut at the item cap"
    few = [{"id": f"y{i}", "report_id": "more", "name": f"Analyte{i}", "value": "1"} for i in range(15)]
    src = S.LaneContentSource([lane("labs", lambda ctx: {"labs.json": json.dumps({"facts": few}).encode()})], factory)
    assert "… 3 more items not shown" in src.blocks([rec(1, "labs", "panel", "labs_report", "more")])["1"]


def test_build_content_filters_by_card_and_respects_the_prompt_budget():
    records = [rec(1, "labs", "panel", "labs_report", "rep1"), rec(2, "imaging", "study", "study", "st_1"),
               rec(3, "meds", "start", "med", "m1")]
    blocks = {"1": "record 1 LABS", "2": "record 2 IMAGING", "3": "record 3 MEDS"}
    everything = S.build_content(records, blocks, None)
    assert "LABS" in everything and "IMAGING" in everything and "MEDS" in everything
    assert everything.startswith("Record content")
    only_imaging = S.build_content(records, blocks, {"imaging"})
    assert "IMAGING" in only_imaging and "LABS" not in only_imaging and "MEDS" not in only_imaging
    big = {str(i): "x" * (S.MAX_CONTENT_CHARS // 2 - 5000) for i in range(1, 4)}
    bounded = S.build_content(records, big, None)
    assert len(bounded) <= S.MAX_CONTENT_CHARS + 120
    assert "(1 more records with content were not shown" in bounded


# ------------------------------------------------------ E17: what seats can read
def test_caps_carry_whole_free_text_fields_not_their_opening_words():
    assert S.MAX_FIELD_CHARS == 4000
    assert S.MAX_FIELD_CHARS <= S.MAX_ITEM_CHARS <= S.MAX_BLOCK_CHARS <= S.MAX_CONTENT_CHARS
    history = ("Synthetic history: twisted the knee stepping off a kerb. " * 60).strip()  # ~3,500 chars
    assert 3000 < len(history) < S.MAX_FIELD_CHARS
    visit = {"visits.json": json.dumps([{"id": "v1", "reason": "knee pain", "notes": history,
                                         "plan": "brace, review in two weeks"}]).encode()}
    src = S.LaneContentSource([lane("visit", lambda ctx: visit)], factory)
    block = src.blocks([rec(1, "visit", "visit", "visit", "v1", "Clinic visit")])["1"]
    assert history in block, "the whole note reaches the seat (it used to stop at 160 characters)"
    assert "plan: brace, review in two weeks" in block


IMAGING_FULL_EXPORT = {
    "imaging/st_1/study.json": json.dumps({
        "id": "st_1", "study_uid": "1.2.3", "study_date": "2026-10-01", "body_part": "KNEE",
        "desc": "MRI KNEE RT W WO CONTRAST",
        "notes": [{"id": "n1", "text": "synthetic note: ask whether the swelling was seen before", "created": "c", "updated": "u"}],
        "ai_drafts": [{"id": "ad_1", "status": "draft", "model": "synthetic-vision", "reviewed": False, "created": "c",
                       "draft": {"study_uid": "1.2.3", "label": "aiDraft", "status": "ok",
                                 "findings": [{"region": "distal femur", "finding": "possible cortical irregularity",
                                               "confidence": 0.97, "frames": [3],
                                               "frame_ref": {"instance": "i1", "frame": 0, "series": "se_1"}},
                                              {"region": "unspecified", "finding": "no joint effusion seen",
                                               "confidence": 0.9, "frames": []}],
                                 "key_frames": [{"instance": "i1", "frame": 0, "series": "se_1", "modality": "MR",
                                                 "parse_status": "ok"}]}}],
        "concordances": []}).encode(),
    "imaging/st_1/notes.json": json.dumps([{"id": "n1", "text": "synthetic note: ask whether the swelling was seen before",
                                            "created": "c", "updated": "u"}]).encode(),
    "imaging/st_1/ai-draft-ad_1.json": json.dumps(
        {"id": "ad_1", "status": "draft", "model": "synthetic-vision", "reviewed": False, "created": "c",
         "draft": {"study_uid": "1.2.3", "label": "aiDraft", "status": "ok",
                   "findings": [{"region": "distal femur", "finding": "possible cortical irregularity",
                                 "confidence": 0.97, "frames": [3],
                                 "frame_ref": {"instance": "i1", "frame": 0, "series": "se_1"}},
                                {"region": "unspecified", "finding": "no joint effusion seen",
                                 "confidence": 0.9, "frames": []}],
                   "key_frames": [{"instance": "i1", "frame": 0, "series": "se_1", "modality": "MR",
                                   "parse_status": "ok"}]}}).encode(),
    "imaging/index.json": json.dumps([{"id": "st_1", "study_date": "2026-10-01", "series": []}]).encode(),
}
NOTE = "synthetic note: ask whether the swelling was seen before"


def imaging_source():
    return S.LaneContentSource([lane("imaging", lambda ctx: IMAGING_FULL_EXPORT)], factory)


def reviewed_export():
    """IMAGING_FULL_EXPORT with its AI draft marked reviewed by the person."""
    out = dict(IMAGING_FULL_EXPORT)
    for path in ("imaging/st_1/study.json", "imaging/st_1/ai-draft-ad_1.json"):
        doc = json.loads(out[path])
        for draft in (doc["ai_drafts"] if "ai_drafts" in doc else [doc]):
            draft["reviewed"] = True
        out[path] = json.dumps(doc).encode()
    return out


def reviewed_imaging_source():
    files = reviewed_export()
    return S.LaneContentSource([lane("imaging", lambda ctx: files)], factory)


NOT_USED = "An AI image read of this study exists but has not been reviewed, so it was not used."


def test_an_unreviewed_imaging_ai_draft_is_one_line_and_its_findings_stay_out():
    block = imaging_source().blocks([rec(1, "imaging", "study", "study", "st_1", "MR study uploaded")])["1"]
    assert block.count(NOT_USED) == 1, "exported nested and as its own file: one line"
    assert "possible cortical irregularity" not in block and "no joint effusion seen" not in block
    assert "distal femur" not in block and "0.97" not in block and "status: draft" not in block
    assert NOTE in block, "the person's own note on the study is still read"
    assert S.render_ai_draft({"draft": {"findings": []}}) == NOT_USED


def test_a_reviewed_imaging_ai_draft_is_included_and_labelled():
    block = reviewed_imaging_source().blocks([rec(1, "imaging", "study", "study", "st_1", "MR study uploaded")])["1"]
    assert "AI draft (marked as looked at by the person; not a radiologist's report)" in block
    assert "unreviewed" not in block and NOT_USED not in block
    assert "distal femur: possible cortical irregularity" in block
    assert "no joint effusion seen" in block and "unspecified:" not in block
    assert block.count("possible cortical irregularity") == 1, "exported nested and as its own file: rendered once"
    assert "0.97" not in block and "confidence" not in block, "the draft's own percentages are not evidence"
    assert "status: draft" not in block, "the draft is its findings, not a status line"
    assert S.render_ai_draft({"reviewed": True, "draft": {"findings": []}}).endswith("no findings recorded")
    many = {"reviewed": True,
            "draft": {"findings": [{"finding": f"synthetic finding {i}"} for i in range(S.MAX_DRAFT_FINDINGS + 5)]}}
    assert "5 more findings not shown" in S.render_ai_draft(many)


def test_a_study_note_reaches_the_seat_exactly_once():
    src = reviewed_imaging_source()
    study = rec(1, "imaging", "study", "study", "st_1", "MR study uploaded")
    assert src.blocks([study])["1"].count(NOTE) == 1, "study.json and notes.json both export it"
    # the person also picked the timeline entry for the note: same study, so nothing is repeated
    note_event = rec(2, "imaging", "note", "study", "st_1", "Imaging note added")
    blocks = src.blocks([study, note_event])
    content = S.build_content([study, note_event], blocks, None)
    assert content.count(NOTE) == 1 and content.count("possible cortical irregularity") == 1
    assert "already listed under record 1" in blocks["2"] and blocks["2"].startswith("record 2 [imaging/note]")
    # and the picked AI-draft entry points at the study's block too
    draft_event = rec(3, "imaging", "ai_draft", "draft", "ad_1", "AI draft ready for review")
    blocks = src.blocks([study, draft_event])
    assert S.build_content([study, draft_event], blocks, None).count("possible cortical irregularity") == 1
    assert "AI draft (marked as looked at" in src.blocks([draft_event])["3"], "picked alone, a reviewed draft is readable"
    # the same picks over the unreviewed draft: the note once, the findings never
    unreviewed = imaging_source()
    blocks = unreviewed.blocks([study, note_event, draft_event])
    content = S.build_content([study, note_event, draft_event], blocks, None)
    assert content.count(NOTE) == 1 and content.count(NOT_USED) == 1
    assert "possible cortical irregularity" not in content
    assert "3" not in unreviewed.blocks([draft_event]), "picked alone, an unreviewed draft is not content"


@pytest.mark.parametrize("raw,expanded", [
    ("MRI KNEE RT W WO CONTRAST", "MRI KNEE RT with and without CONTRAST"),
    ("MRI BRAIN W/WO CONTRAST", "MRI BRAIN with and without CONTRAST"),
    ("MR BRAIN W & W/O CONTRAST", "MR BRAIN with and without CONTRAST"),
    ("CT HEAD WO CONTRAST", "CT HEAD without CONTRAST"),
    ("CT CHEST W/O CONTRAST", "CT CHEST without CONTRAST"),
    ("CT ABD PELVIS W CONTRAST", "CT ABD PELVIS with CONTRAST"),
    ("MRI KNEE W/ CONTRAST", "MRI KNEE with CONTRAST"),
    ("MRI SPINE W/CONTRAST", "MRI SPINE with CONTRAST"),
    ("ct chest w contrast", "ct chest with contrast"),
    ("MR T2W AXIAL DWI", "MR T2W AXIAL DWI"),
    ("W/L 400/40 TWO VIEW WOUND", "W/L 400/40 TWO VIEW WOUND"),
])
def test_imaging_shorthand_is_spelled_out(raw, expanded):
    assert S.expand_imaging_shorthand(raw) == expanded


def test_shorthand_is_expanded_in_imaging_descriptions_only():
    block = imaging_source().blocks([rec(1, "imaging", "study", "study", "st_1", "MR study uploaded")])["1"]
    assert "desc: MRI KNEE RT with and without CONTRAST" in block and "W WO" not in block
    # another lane's field with the same name, and an imaging free-text note, are left as written
    assert S.render_item({"id": "m", "desc": "take W food, WO alcohol"}, "meds") == "desc: take W food, WO alcohol"
    assert S.render_item({"id": "n", "text": "W WO"}, "imaging") == "text: W WO"
    assert S.render_item({"id": "s", "desc": "CT HEAD WO CONTRAST"}) == "desc: CT HEAD WO CONTRAST"


# ------------------------------------------------------------- the runner
class StubSource:
    name = "stub"

    def __init__(self, records):
        self._records = {r.id: r for r in records}

    def fetch(self, user_id, ids):
        return [self._records[str(i)] for i in ids if str(i) in self._records]


class StubContent:
    name = "stub-content"

    def __init__(self, blocks):
        self._blocks = blocks
        self.seen = []

    def blocks(self, records):
        self.seen.append([r.id for r in records])
        return dict(self._blocks)


def test_seats_read_their_own_lane_content_and_the_historian_reads_all():
    records = [rec(1, "imaging", "study", "study", "st_1", "CT chest"),
               rec(2, "labs", "panel", "labs_report", "rep1", "CMP")]
    content = StubContent({"1": "record 1 IMAGING-CONTENT nodule 6 mm", "2": "record 2 LABS-CONTENT potassium 5.6"})
    ai, lit = FakeAI(), FakeLit()
    runner = R.SwarmRunner(ai=ai, lit=lit, sources=[StubSource(records)], content=content)
    readers = ("historian", "radiology", "labs", "literature")
    script_simple(ai, readers, cites=lambda role: ["pmid:00000001"] if role == "literature" else ["record:1"])
    snapshots = []
    payload = runner.run("u1", "sr_x", "Is the nodule stable and is potassium a concern?", ["1", "2"],
                         on_agent_done=lambda snap: snapshots.append(snap))
    assert snapshots and all(s["content"]["with_content"] == 2 for s in snapshots), "live snapshots carry content stats too"
    prompts = {c["purpose"].split(".")[-1]: c["messages"][1]["content"]
               for c in ai.calls if c["method"] == "chat"
               and (c["purpose"].startswith("swarm.agent.") or c["purpose"].startswith("swarm.critique.")
                    or c["purpose"] in ("swarm.integrate", "swarm.advocate", "swarm.check"))}
    assert "IMAGING-CONTENT" in prompts["radiology"] and "LABS-CONTENT" not in prompts["radiology"]
    assert "LABS-CONTENT" in prompts["labs"] and "IMAGING-CONTENT" not in prompts["labs"]
    # the historian, the scout, the integrator, the advocate and both critics read everything
    for role in ("historian", "literature", "integrate", "advocate", "check", "skeptic", "grader"):
        assert "IMAGING-CONTENT" in prompts[role] and "LABS-CONTENT" in prompts[role], role
    assert all('"kind": "observation" | "inference"' in p for role, p in prompts.items()
               if role not in ("grader", "check"))
    assert "Grade every claim listed" in prompts["grader"]
    assert content.seen == [["1", "2"]]
    assert payload["content"] == {"records": 2, "with_content": 2, "chars": len("record 1 IMAGING-CONTENT nodule 6 mm") + len("record 2 LABS-CONTENT potassium 5.6"),
                                  "title_only": []}
    # the content also reaches the deliberation rounds
    respond = [c for c in ai.calls if c["purpose"] == "swarm.respond.labs"][0]["messages"][1]["content"]
    assert "LABS-CONTENT" in respond and "IMAGING-CONTENT" not in respond


def test_without_a_content_source_the_engine_reads_titles_and_reports_nothing_unreadable():
    """`content=None` is the engine on its own (no source to ask): nothing is read,
    nothing is called unreadable. The job always supplies a source; what happens
    when that source yields nothing is in test_swarm_title_only.py."""
    records = [rec(1, "imaging", "study", "study", "st_1")]
    ai, lit = FakeAI(), FakeLit()
    runner = R.SwarmRunner(ai=ai, lit=lit, sources=[StubSource(records)])
    script_simple(ai, ("historian", "radiology", "literature"))
    payload = runner.run("u1", "sr_x", "question about the study?", ["1"])
    assert payload["content"] == {"records": 1, "with_content": 0, "chars": 0, "title_only": []}
    first_read = [c for c in ai.calls if c["method"] == "chat" and c["purpose"].startswith("swarm.agent.")][0]
    assert "Record content" not in first_read["messages"][1]["content"]
    assert "TITLE ONLY" not in first_read["messages"][1]["content"]


# ------------------------------------------- whole documents, read in pieces (E26)
LONG_NOTE = " ".join(f"Sentence {i} of a long synthetic visit note says something plain." for i in range(1, 1201))


def long_visit(buried=""):
    summary = LONG_NOTE.replace("Sentence 900 of", buried + " Sentence 900 of") if buried else LONG_NOTE
    return {"visit.json": json.dumps({"visits": [{"id": "v1", "visit_date": "2026-10-06", "reason": "back pain",
                                                  "summary": summary}]}).encode()}


def test_a_long_document_reaches_the_swarms_seats_whole_and_other_callers_as_before():
    """ERRATA E26: a field was cut at 4,000 characters. The swarm's own source
    carries documents whole; a source built without limits is exactly as it was."""
    record = rec(1, "visit", "visit", "visit", "v1", "Clinic visit")
    flag = "NEW NUMBNESS AROUND THE BACK PASSAGE SINCE YESTERDAY."
    lanes = [SimpleNamespace(id="visit", export=lambda rc: long_visit(flag))]
    before, _ = S.LaneContentSource(lanes, lambda lane: None).read([record])
    assert flag not in before["1"] and len(before["1"]) < S.MAX_FIELD_CHARS + 300, "the default caps are unchanged"
    whole, _ = S.LaneContentSource(lanes, lambda lane: None, S.WHOLE).read([record])
    assert flag in whole["1"] and "Sentence 1200 of" in whole["1"]
    assert (S.WHOLE.field, S.WHOLE.item, S.WHOLE.items, S.WHOLE.block) == (120_000, 160_000, 400, 240_000)
    assert S.ContentLimits() == S.ContentLimits(S.MAX_FIELD_CHARS, S.MAX_ITEM_CHARS, S.MAX_ITEMS_PER_RECORD, S.MAX_BLOCK_CHARS)
    # a lab report with more results than twelve keeps them all
    facts = [{"fact_id": f"f{i}", "report_id": "rep1", "name": f"Analyte {i}", "value": str(i)} for i in range(30)]
    labs = [SimpleNamespace(id="labs", export=lambda rc: {"labs.json": json.dumps(
        {"reports": [{"id": "rep1", "panel": "big panel"}], "facts": facts}).encode()})]
    lab_record = rec(2, "labs", "panel", "labs_report", "rep1")
    assert "more items not shown" in S.LaneContentSource(labs, lambda lane: None).read([lab_record])[0]["2"]
    all_results = S.LaneContentSource(labs, lambda lane: None, S.WHOLE).read([lab_record])[0]["2"]
    assert "Analyte 29" in all_results and "not shown" not in all_results


def test_content_is_split_into_reading_pieces_with_nothing_left_out():
    record = rec(1, "visit", "visit", "visit", "v1", "Clinic visit")
    other = rec(2, "meds", "start", "med", "m1", "Started a synthetic medicine")
    block = S.render_block(record, [{"id": "v1", "summary": LONG_NOTE, "reason": "back pain"}], limits=S.WHOLE)
    blocks = {"1": block, "2": "record 2 [meds/start] (2026-10-03): Started a synthetic medicine\n  · name: Synthetic"}
    assert S.content_pieces([other], blocks) == [S.build_content([other], blocks)], "short content is one piece, as before"
    assert S.content_pieces([record], {}) == []
    pieces = S.content_pieces([record, other], blocks)
    assert len(pieces) == 4 and all(len(p) <= S.PIECE_CHARS + 600 for p in pieces)
    assert [p.split("\n")[0] for p in pieces] == [
        f"Record content (decrypted for this run; cite the record id) - reading piece {n} of 4:" for n in range(1, 5)]
    joined = "\n".join(pieces)
    assert all(f"Sentence {i} of a long" in joined for i in range(1, 1201)), "every sentence is in some piece"
    assert "reason: back pain" in pieces[-1] and "name: Synthetic" in pieces[-1]
    # each part of the split record names the record again and says which part it is
    assert all(f"record 1 [visit/visit] (2026-10-02): Clinic visit (part {n} of 4 of this record)" in pieces[n - 1]
               for n in range(1, 5))
    assert "(this passage continues from the part before)" in pieces[1]
    assert S.split_block("short block") == ["short block"]


def test_a_seat_with_long_records_reads_every_piece_and_then_writes_one_memo():
    record = rec(1, "visit", "visit", "visit", "v1", "Clinic visit")
    flag = "NEW NUMBNESS AROUND THE BACK PASSAGE SINCE YESTERDAY."
    lanes = [SimpleNamespace(id="visit", export=lambda rc: long_visit(flag))]
    ai, lit = FakeAI(), FakeLit()
    runner = R.SwarmRunner(ai=ai, lit=lit, sources=[StubSource([record])],
                           content=S.LaneContentSource(lanes, lambda lane: None, S.WHOLE),
                           is_allowed=lambda u, s: s != "literature")
    readers = ("historian", "visit")
    ai.add_script(plan_json(readers, rounds=0), purpose="swarm.plan")
    for role in readers:
        for n in range(1, 5):  # four pieces each; the warning sign is in the third
            ai.add_script(json.dumps({"claims": [claim(f"{role} piece statement", ["record:1"], 0.6)],
                                      "memo": f"{role} notes on a piece", "could_not_determine": ["the next visit"]}),
                          purpose=f"swarm.agent.{role}")
        ai.add_script(json.dumps({"claims": [claim(f"{role} sees a pattern across the pieces", ["record:1"], 0.5,
                                                   kind="inference")],
                                  "memo": f"{role}: one memo over all four pieces", "could_not_determine": []}),
                      purpose=f"swarm.memo.{role}")
    ai.add_script(table_json(issue=False), purpose="swarm.integrate")
    ai.add_script(checks_json(10), purpose="swarm.check")
    ai.add_script(json.dumps({"claims": []}), purpose="swarm.critique.skeptic")
    ai.add_script(grader_json(10), purpose="swarm.critique.grader")
    for _ in range(3):
        ai.add_script(referee_json(), purpose="swarm.referee")
    ai.add_script(referee_json(), purpose="swarm.referee.final")
    payload = runner.run("u1", "sr_x", "What did my last visit say about my back pain?", ["1"])
    reads = [c["messages"][1]["content"] for c in ai.calls if c["purpose"] == "swarm.agent.visit"]
    assert len(reads) == 4
    assert sorted(int(r.split("This is reading piece ")[1].split(" ")[0]) for r in reads) == [1, 2, 3, 4]
    assert sum(flag in r for r in reads) == 1, "the warning sign is in exactly one piece, and that piece is read"
    assert all("read it closely to its last line" in r and "First round: your own independent read" not in r for r in reads)
    merge = [c["messages"][1]["content"] for c in ai.calls if c["purpose"] == "swarm.memo.visit"][0]
    assert "You read your records in 4 pieces" in merge and "visit notes on a piece" in merge
    assert LONG_NOTE[:200] not in merge, "the memo is written from the piece reports, not from the text again"
    by_role = {e["role"]: e for e in payload["roster"]}
    assert by_role["visit"]["pieces"] == 4 and by_role["visit"]["claims"] == 5 and by_role["visit"]["stage"] == "done"
    memo = [m for m in payload["memos"] if m["role"] == "visit"][0]
    assert memo["memo"] == "visit: one memo over all four pieces" and memo["could_not_determine"] == ["the next visit"]
    assert [s["id"] for s in payload["rounds"][0]["steps"]] == ["read", "memo"]
    assert payload["rounds"][0]["calls"] == 10
    # later calls are given the whole document at once
    table = [c["messages"][1]["content"] for c in ai.calls if c["purpose"] == "swarm.integrate"][0]
    assert flag in table and "Sentence 1200 of" in table


def test_a_piece_that_cannot_be_read_is_said_and_the_rest_stands():
    record = rec(1, "visit", "visit", "visit", "v1", "Clinic visit")
    lanes = [SimpleNamespace(id="visit", export=lambda rc: long_visit())]
    ai, lit = FakeAI(), FakeLit()
    runner = R.SwarmRunner(ai=ai, lit=lit, sources=[StubSource([record])],
                           content=S.LaneContentSource(lanes, lambda lane: None, S.WHOLE),
                           is_allowed=lambda u, s: s != "literature")
    ai.add_script(plan_json(("historian",), rounds=0), purpose="swarm.plan")
    ai.add_script("gate down for one piece", fail=True, purpose="swarm.agent.historian")
    for n in range(3):
        ai.add_script(json.dumps({"claims": [claim("historian piece statement", ["record:1"], 0.6)],
                                  "memo": f"notes {n}"}), purpose="swarm.agent.historian")
    ai.add_script("gate down for the memo", fail=True, purpose="swarm.memo.historian")
    ai.add_script(table_json(issue=False), purpose="swarm.integrate")
    ai.add_script(checks_json(3), purpose="swarm.check")
    ai.add_script(json.dumps({"claims": []}), purpose="swarm.critique.skeptic")
    ai.add_script(grader_json(3), purpose="swarm.critique.grader")
    for _ in range(3):
        ai.add_script(referee_json(), purpose="swarm.referee")
    ai.add_script(referee_json(), purpose="swarm.referee.final")
    payload = runner.run("u1", "sr_x", "What did my last visit say?", ["1"])
    hist = {e["role"]: e for e in payload["roster"]}["historian"]
    assert hist["stage"] == "done" and hist["claims"] == 3 and hist["error_code"] == "ai_unavailable"
    assert hist["error"] == ("Could not read 1 of 4 pieces of its records: The AI service did not give a "
                             "usable answer.")
    memo = [m for m in payload["memos"] if m["role"] == "historian"][0]
    assert memo["memo"] == "notes 0 notes 1 notes 2", "the piece notes stand in for the memo that failed"
    assert payload["seats_failed"] == 0


def test_claim_kind_is_parsed_and_defaults_safely():
    parsed = C.parse_agent_output(json.dumps({"claims": [
        {"text": "K 5.6 is above range", "cites": ["record:2"], "confidence": 0.9, "kind": "observation"},
        {"text": "likely dietary", "cites": ["record:2"], "confidence": 0.4, "kind": "inference"},
        {"text": "no kind given", "cites": ["record:2"], "confidence": 0.4},
        {"text": "nonsense kind", "cites": ["record:2"], "confidence": 0.4, "kind": "<script>"},
    ]}), "labs")
    assert [c.kind for c in parsed] == ["observation", "inference", "unspecified", "unspecified"]
    assert parsed[0].as_dict()["kind"] == "observation"


def test_a_lane_reader_is_told_that_it_sees_its_own_lane_only():
    """On a first real run the medication reviewer, shown the visit records by
    title only, reported that those records "contain only a title"."""
    records = [rec(1, "visit", "visit", "visit", "v1", "Clinic visit"), rec(2, "meds", "start", "med", "m1", "Started a medicine")]
    blocks = R.ContentBlocks({"1": "record 1 VISIT-WORDS", "2": "record 2 MEDS-WORDS"})
    meds = R._seat_context("meds", "What did the visit say?", records, blocks)
    assert "MEDS-WORDS" in meds and "VISIT-WORDS" not in meds
    assert ("You are shown the content of the meds records only. The other records are listed above by their "
            "titles; other reviewers read what is in them.") in meds
    assert "Do not say that they are empty or that their content is missing" in meds
    # a seat that reads everything, or a run with one lane only, gets no such line
    assert "You are shown the content of" not in R._seat_context("historian", "q about it?", records, blocks)
    assert "You are shown the content of" not in R._seat_context("meds", "q about it?", records[1:], blocks)
    # it is said in the first read and in every later round
    assert "You are shown the content of the meds records only" in R._agent_prompt("meds", "q about it?", records, [], blocks)
    assert "You are shown the content of the meds records only" in R._respond_prompt(
        "meds", "q about it?", records, [], blocks, [], memos=[], rows=[], issues=[])


def test_the_job_gives_the_seats_the_whole_document_through_the_lanes_own_export():
    """The whole path a real run takes: the visit lane's export hook, the job's
    content source, the seat's prompt. The warning sign sits past character
    4,000 of the note, where the earlier caps cut it."""
    from balm.core import timeline as tl
    from balm.lanes.swarm import LANE
    from balm.testing import make_harness
    from swarmhelpers import content_lanes, create_run, script_rounds, wait_run

    flag = "NEW NUMBNESS AROUND THE BACK PASSAGE SINCE YESTERDAY."
    note = LONG_NOTE[:6000].replace("Sentence 80 of", flag + " Sentence 80 of")
    assert note.index(flag) > S.MAX_FIELD_CHARS + 500
    lanes = content_lanes({"visit": {"visit.json": {"visits": [{"id": "v1", "reason": "back pain", "summary": note}]}}})
    harness = make_harness(lanes=[LANE, *lanes])
    try:
        ac = harness.login(consents=("store", "ai_processing", "swarm"))
        rid = tl.emit(ac.user["id"], card="visit", kind="visit", occurred_at="2026-10-06",
                      title="Synthetic clinic: back pain", ref_type="visit", ref_id="v1")
        script_rounds(harness.fake_ai, rid, readers=("historian", "visit"), lit=False)
        d = wait_run(ac, create_run(ac, "What did my last visit say about my back pain?", [rid]).json()["data"]["run_id"])
        assert d["status"] == "held"
        assert d["content"]["chars"] > 6000, "the whole note was read, not its first 4,000 characters"
        for purpose in ("swarm.agent.historian", "swarm.agent.visit", "swarm.integrate", "swarm.check"):
            prompt = [c for c in harness.fake_ai.calls if c.get("purpose") == purpose][0]["messages"][1]["content"]
            assert flag in prompt and "Sentence 85 of a long" in prompt, purpose
    finally:
        harness.close()


# ------------------------- the Records card's documents (their text: E22; read whole: E26)
def document_export(parts):
    """What the Records card exports for one document it has read: its row, and
    under it the document's text in parts of at most 3,800 characters."""
    def text(n):
        return (f"Part {n} begins. " + f"Synthetic line of part {n}. " * 150)[:3700] + f" Part {n} ends."

    return {"documents.json": json.dumps([{
        "id": "d1", "doc_kind": "text", "mime": "text/plain", "filename": "summary.txt",
        "kind_of_document": "a discharge summary", "document_date": "2026-10-06", "read_by": "text",
        "text_parts": [{"document_id": "d1", "part": f"{n} of {parts}", "text": text(n)} for n in range(1, parts + 1)],
        "entries_read": [{"entry": "allergy", "answer": "pending", "name": "Synthetic allergen"}]}]).encode(),
        "items.json": b"[]"}


def document_source(parts, limits=S.WHOLE):
    lanes = [SimpleNamespace(id="records", export=lambda rc: document_export(parts))]
    return S.LaneContentSource(lanes, lambda lane: None, limits) if limits else S.LaneContentSource(lanes, lambda lane: None)


DOCUMENT = ("records", "document", "records_item", "d1", "Document added: summary.txt")


def test_a_stored_documents_text_reaches_the_seats_whole_in_reading_pieces():
    record = rec(1, *DOCUMENT)
    source = document_source(40)  # some 150,000 characters: forty pages of a document
    blocks, missing = source.read([record])
    assert missing == {} and source.cut == {}
    block = blocks["1"]
    assert "kind_of_document: a discharge summary" in block and "filename: summary.txt" in block
    assert all(f"Part {n} begins." in block and f"Part {n} ends." in block for n in range(1, 41))
    assert S.CUT_WORDS not in block and "not shown" not in block
    assert "Synthetic allergen" not in block, "an unanswered proposal is not passed off as a record"
    pieces = S.content_pieces([record], blocks)
    assert len(pieces) >= 6 and all(len(p) <= S.PIECE_CHARS + 600 for p in pieces)
    joined = "\n".join(pieces)
    assert all(f"Part {n} begins." in joined and f"Part {n} ends." in joined for n in range(1, 41))
    assert not any("(this passage continues from the part before)" in p for p in pieces), "a part is never split"
    # a caller that asked for no more than before gets what it got before
    plain = document_source(40, limits=None)
    before = plain.read([record])[0]["1"]
    assert "Part 10 ends." in before and "Part 12 begins." not in before, "twelve items, 40,000 characters"
    assert len(before) == S.MAX_BLOCK_CHARS + 1 and before.endswith("…")
    assert S.CUT_WORDS not in before and plain.cut == {}


def test_a_record_longer_than_one_review_reads_ends_on_a_whole_part_and_says_what_was_not_read():
    record = rec(1, *DOCUMENT)
    source = document_source(90)  # some 340,000 characters
    blocks, missing = source.read([record])
    block = blocks["1"]
    assert missing == {} and len(block) <= S.WHOLE.block
    cut = source.cut["1"]
    shown = [n for n in range(1, 91) if f"Part {n} begins." in block]
    assert shown == list(range(1, len(shown) + 1)) and 55 < len(shown) < 70
    assert all(f"Part {n} ends." in block for n in shown), "the last part shown is whole"
    assert cut["of"] > 90 * 3700 and S.WHOLE.block - 8000 < cut["read"] < S.WHOLE.block
    assert block.split("\n")[-1] == (
        f"  · {S.CUT_WORDS}: it is longer than one review reads. The first {cut['read']:,} of its {cut['of']:,} "
        f"characters are shown above ({len(shown) + 1} of 91 parts). What the rest says is unknown to this review: "
        "do not take it for absent or for normal.")
    # the fact belongs to one read: a later read of records that fit reports none
    short = rec(2, "records", "document", "records_item", "nope", "Another document")
    assert source.read([short]) == ({}, {"2": "no_match"}) and source.cut == {}
    # render_block is what it was for every other caller: text only, the old cut
    matched = [{"document_id": "d1", "part": f"{n} of 90", "text": "x" * 3700} for n in range(1, 91)]
    assert S.render_block(record, matched, limits=S.ContentLimits(items=400)).endswith("…")
    assert S.CUT_WORDS in S.render_block(record, matched, limits=S.WHOLE)


def test_a_record_read_in_part_is_named_to_the_seats_the_referee_and_the_run():
    record = rec(1, *DOCUMENT)
    source = document_source(90)
    n_pieces = len(S.content_pieces([record], source.read([record])[0]))
    ai, lit = FakeAI(), FakeLit()
    runner = R.SwarmRunner(ai=ai, lit=lit, sources=[StubSource([record])], content=source,
                           is_allowed=lambda u, s: s != "literature")
    ai.add_script(plan_json(("historian",), rounds=0), purpose="swarm.plan")
    for n in range(n_pieces):
        ai.add_script(json.dumps({"claims": [claim(f"piece {n} statement", ["record:1"], 0.6)], "memo": f"notes {n}"}),
                      purpose="swarm.agent.historian")
    ai.add_script(json.dumps({"claims": [], "memo": "one memo", "could_not_determine": ["the end of the document"]}),
                  purpose="swarm.memo.historian")
    ai.add_script(table_json(issue=False), purpose="swarm.integrate")
    for _ in range(-(-n_pieces // R.CHECK_BATCH)):
        ai.add_script(checks_json(n_pieces), purpose="swarm.check")
    ai.add_script(json.dumps({"claims": []}), purpose="swarm.critique.skeptic")
    ai.add_script(grader_json(n_pieces), purpose="swarm.critique.grader")
    for _ in range(3):
        ai.add_script(referee_json(), purpose="swarm.referee")
    ai.add_script(referee_json(), purpose="swarm.referee.final")
    payload = runner.run("u1", "sr_x", "What does my discharge summary say about follow-up?", ["1"])
    cut = source.cut["1"]
    assert payload["content"]["cut"] == [{"id": "1", "read": cut["read"], "of": cut["of"]}]
    reads = [c["messages"][1]["content"] for c in ai.calls if c["purpose"] == "swarm.agent.historian"]
    assert len(reads) == n_pieces >= 10
    last = [r for r in reads if f"This is reading piece {n_pieces} of {n_pieces}" in r]
    assert len(last) == 1 and S.CUT_WORDS in last[0], "the seat that reads the last piece is told where the reading stopped"
    assert sum(S.CUT_WORDS in r for r in reads) == 1
    for purpose in ("swarm.referee", "swarm.referee.final"):
        prompt = [c["messages"][1]["content"] for c in ai.calls if c["purpose"] == purpose][0]
        assert ('Records read only IN PART, because they are longer than one review reads: record 1 "Document added: '
                f'summary.txt" (the first {cut["read"]:,} of {cut["of"]:,} characters).') in prompt, purpose
        assert "too long to read to its end, and name it under gaps" in prompt
    # a run whose records were all read whole says nothing of the kind
    assert R.read_in_part_note([record], []) == "" and R.read_in_part_note([record], [{"id": "404", "read": 1, "of": 2}]) == ""


def test_the_job_reads_a_document_the_records_card_stored_to_its_last_line():
    """The whole path: a file stored with the Records card, read by it, and the
    text it read handed to the swarm's seats through the Records export."""
    from balm.lanes.records import LANE as RECORDS
    from balm.lanes.swarm import LANE
    from balm.testing import make_harness
    from swarmhelpers import create_run, script_rounds, wait_run

    flag = "NEW NUMBNESS AROUND THE BACK PASSAGE SINCE YESTERDAY."
    lines = [f"Synthetic line {n} of a long discharge summary says something plain." for n in range(1, 701)]
    lines.insert(640, flag)
    text = "Synthetic record. Discharge summary.\n" + "\n".join(lines) + "\nLast line of the synthetic summary."
    assert text.index(flag) > 40_000
    harness = make_harness(lanes=[LANE, RECORDS])
    try:
        ac = harness.login(consents=("store", "ai_processing", "swarm"))
        up = ac.upload("/api/records/documents", [("file", ("summary.txt", text.encode(), "text/plain"))])
        assert up.status_code == 200, up.text
        doc = up.json()["data"][0]["document"]
        asked = ac.post(f"/api/records/documents/{doc['id']}/read", json={"ai": False})
        assert asked.status_code == 200, asked.text
        job_id = asked.json()["data"]["job_id"]
        for _ in range(600):
            job = ac.get(f"/api/records/jobs/{job_id}").json()["data"]
            if job["status"] in ("done", "failed"):
                break
            time.sleep(0.02)
        assert job["status"] == "done", job
        events = ac.get("/api/swarm/records?limit=50").json()["data"]["events"]
        (rid,) = [str(e["id"]) for e in events if e.get("card") == "records" and e.get("kind") == "document"]
        script_rounds(harness.fake_ai, rid, readers=("historian",), lit=False, plan=plan_json(("historian",), rounds=0),
                      respond=False, checks=False)
        # the document is read in pieces: the same scripted reply serves each extra piece, then the memo
        for _ in range(4):
            harness.fake_ai.add_script(json.dumps({"claims": [claim("a later piece says", [f"record:{rid}"], 0.6)],
                                                   "memo": "notes"}), purpose="swarm.agent.historian")
        harness.fake_ai.add_script(json.dumps({"claims": [], "memo": "one memo"}), purpose="swarm.memo.historian")
        harness.fake_ai.add_script(checks_json(8), purpose="swarm.check")
        d = wait_run(ac, create_run(ac, "What does my discharge summary say I should watch for?", [rid]).json()["data"]["run_id"])
        assert d["status"] == "held", d.get("error")
        assert d["content"]["with_content"] == 1 and d["content"]["chars"] > len(text) and "cut" not in d["content"]
        reads = [c["messages"][1]["content"] for c in harness.fake_ai.calls if c.get("purpose") == "swarm.agent.historian"]
        assert len(reads) >= 2, "a document this long is read in pieces"
        joined = "\n".join(reads)
        assert sum(flag in r for r in reads) == 1 and "Last line of the synthetic summary." in joined
        assert all(f"Synthetic line {n} of a long" in joined for n in (1, 350, 700))
        table = [c for c in harness.fake_ai.calls if c.get("purpose") == "swarm.integrate"][0]["messages"][1]["content"]
        assert flag in table and "Last line of the synthetic summary." in table, "later calls are given it whole"
    finally:
        harness.close()
