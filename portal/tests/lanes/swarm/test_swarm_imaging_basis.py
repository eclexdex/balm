"""ERRATA E18: the imaging read stores on each AI-draft finding which of its
two reads reported it (the basis). Seats get that in plain words next to the
finding, so the skeptic can weigh "only with the history attached" differently
from "with and without it". Invented findings; a fake lane stands in for the
imaging export hook.

Only a draft the person has marked reviewed reaches the seats: every basis test
below renders a reviewed draft. An unreviewed draft is one line, no findings
(the last section)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from balm.lanes.swarm.engine import sources as S
from balm.lanes.swarm.engine.sources import RecordSummary


REVIEWED_LABEL = "AI draft (marked as looked at by the person; not a radiologist's report)"


def _draft(findings, **over):
    return {"id": "ad_1", "status": "draft", "model": "invented-vision", "reviewed": True, "created": "c",
            "draft": {"version": 2, "label": "aiDraft", "status": "ok", "findings": findings,
                      "coverage": {"series_total": 13, "series_read": 13},
                      "history": {"attached": True, "text": "This study: MRI ANKLE. Reason: lump."}}, **over}


FINDINGS = [
    {"region": "distal radius", "finding": "Bright lesion with a sharp margin", "basis": "both",
     "with_history": "Lesion as described in the history", "slices": [12, 13], "series": "se_1",
     "series_name": "COR STIR", "frame_ref": {"instance": "in_1", "frame": 0, "series": "se_1"}},
    {"region": "scaphoid", "finding": "Mass at the site named in the history", "basis": "history_only",
     "other_read_said": "Normal marrow signal", "also_without_history": ["COR STIR", "AX T2"],
     "slices": [20], "series": "se_2", "series_name": "AX T1"},
    {"region": "triquetrum", "finding": "Tiny cyst", "basis": "pictures_only", "slices": [5]},
    {"region": "unspecified", "finding": "Joint fluid", "basis": "not_compared", "slices": []},
]


def test_each_finding_carries_its_basis_in_plain_words():
    text = S.render_ai_draft(_draft(FINDINGS))
    assert text.startswith(REVIEWED_LABEL) and "unreviewed" not in text
    assert "The model read each series twice" in text
    assert "may be the history repeated back, not something seen in the pictures" in text
    assert ("distal radius: Bright lesion with a sharp margin [reported with and without the history "
            "attached; with the history attached the model wrote: Lesion as described in the history]") in text
    assert ("scaphoid: Mass at the site named in the history [reported ONLY when the history was attached, "
            "not from the pictures alone; about the same place the other read wrote: Normal marrow signal; "
            "the same area was reported from the pictures alone in: COR STIR, AX T2]") in text
    assert ("triquetrum: Tiny cyst [reported ONLY from the pictures alone, not when the history was "
            "attached]") in text
    assert "Joint fluid [one read, from the pictures alone; there was no second read to compare with]" in text
    # words only: no machine values, ids, picture references or the attached record itself
    for raw in ("history_only", "pictures_only", "not_compared", "se_1", "in_1", "frame_ref", "slices",
                "Reason: lump", "confidence"):
        assert raw not in text


def test_a_draft_from_before_the_basis_existed_says_it_was_not_recorded():
    old = {"id": "ad_0", "reviewed": True, "draft": {"findings": [
        {"region": "distal femur", "finding": "possible cortical irregularity", "confidence": 0.97, "frames": [3]}]}}
    text = S.render_ai_draft(old)
    assert "distal femur: possible cortical irregularity" in text
    assert "How each finding was arrived at was not recorded" in text
    assert "[" not in text and "0.97" not in text and "read each series twice" not in text
    assert S.finding_basis(old["draft"]["findings"][0]) == ""
    # a finding without a basis inside a draft that records them is marked, not passed off
    mixed = S.render_ai_draft(_draft([FINDINGS[0], {"region": "ulna", "finding": "Spur"}]))
    assert "ulna: Spur [basis not recorded]" in mixed


def test_an_unknown_basis_value_is_not_given_words():
    assert S.finding_basis({"basis": "certain"}) == ""
    assert S.finding_basis({"basis": None}) == "" and S.finding_basis({}) == ""


def test_the_basis_reaches_a_seat_through_the_imaging_export_once():
    draft = _draft(FINDINGS)
    export = {
        "imaging/st_1/study.json": json.dumps({"id": "st_1", "study_date": "2026-10-01", "desc": "MRI ANKLE",
                                               "notes": [], "ai_drafts": [draft], "concordances": []}).encode(),
        "imaging/st_1/ai-draft-ad_1.json": json.dumps(draft).encode(),
    }
    lane = SimpleNamespace(id="imaging", export=lambda ctx: export)
    source = S.LaneContentSource([lane], lambda lane_id: SimpleNamespace(lane=lane_id))
    record = RecordSummary(id="1", card="imaging", kind="study", title="MR study uploaded",
                           occurred_at="2026-10-01", ref_type="study", ref_id="st_1")
    block = source.blocks([record])["1"]
    assert block.count("reported ONLY when the history was attached") == 1, "nested and as its own file: once"
    assert block.count("Mass at the site named in the history") == 1
    assert "Reason: lump" not in block, "the record block attached to the read is not a finding"


# ---- E18 follow-up: agreement between the two reads is the useful signal, so a
# seat reads the agreed findings first and only a few of the rest, with a count.
def _mixed(n_history: int, n_pictures: int, both_at=()):
    """An invented draft in the order a real one comes in: series by series, the
    findings both reads reported scattered among the ones only one read reported."""
    kinds = []
    while n_history or n_pictures:
        if n_history:
            kinds.append("history_only")
            n_history -= 1
        if n_pictures:
            kinds.append("pictures_only")
            n_pictures -= 1
    out = [{"region": f"invented site {i}", "finding": f"unconfirmed finding {i}", "basis": basis}
           for i, basis in enumerate(kinds)]
    for n, at in enumerate(both_at):
        out.insert(at, {"region": f"agreed site {n}", "finding": f"agreed finding {n}", "basis": "both"})
    return out


def test_findings_both_reads_reported_come_first_then_at_most_eight_of_the_rest():
    findings = _mixed(19, 18, both_at=(3, 11, 20, 40))
    assert len(findings) == 41 and [f["basis"] for f in findings].count("both") == 4
    text = S.render_ai_draft(_draft(findings))
    assert text.startswith(REVIEWED_LABEL) and "The model read each series twice" in text
    assert "Reported by both reads (4): agreed site 0: agreed finding 0 [" in text
    assert "Not confirmed between the two reads (37; less reliable: the model often reports things " \
           "that are not there): " in text
    # every agreed finding is there, in the draft's order, before any unconfirmed one
    agreed_at = [text.index(f"agreed finding {n} [") for n in range(4)]
    assert agreed_at == sorted(agreed_at)
    unconfirmed = [f["finding"] for f in findings if f["basis"] != "both"]
    shown = [u for u in unconfirmed if u + " [" in text]
    assert shown == unconfirmed[:S.MAX_UNCONFIRMED_FINDINGS] and len(shown) == 8, "the first eight, in order"
    assert max(agreed_at) < min(text.index(u + " [") for u in shown)
    assert text.endswith("and 29 more unconfirmed findings not shown")
    assert "more findings not shown" not in text, "the cut is named as unconfirmed findings"
    # each one shown still carries its basis in plain words
    assert text.count("[reported with and without the history attached]") == 4
    assert (text.count("[reported ONLY when the history was attached, not from the pictures alone]")
            + text.count("[reported ONLY from the pictures alone, not when the history was attached]")) == 8
    for raw in ("history_only", "pictures_only", "confidence"):
        assert raw not in text


def test_no_count_line_when_the_unconfirmed_findings_fit_and_one_more_is_singular():
    text = S.render_ai_draft(_draft(_mixed(4, 4, both_at=(0,))))
    assert "Not confirmed between the two reads (8; " in text and "not shown" not in text
    assert text.count("unconfirmed finding ") == 8
    nine = S.render_ai_draft(_draft(_mixed(5, 4, both_at=(0,))))
    assert nine.endswith("and 1 more unconfirmed finding not shown")
    only_agreed = S.render_ai_draft(_draft([FINDINGS[0]]))
    assert "Reported by both reads (1): distal radius: Bright lesion" in only_agreed
    assert "Not confirmed" not in only_agreed and "not shown" not in only_agreed


def test_a_draft_whose_reads_agreed_on_nothing_says_so_plainly():
    text = S.render_ai_draft(_draft(_mixed(1, 6)))     # like the 3-view X-ray: 6 pictures-only, 1 history-only
    assert "The two reads did not agree on any finding. Not confirmed between the two reads (7; " in text
    assert "Reported by both reads" not in text
    assert text.count("unconfirmed finding ") == 7 and "not shown" not in text


def test_a_draft_that_got_one_read_does_not_claim_two_reads_disagreed():
    once = [{"region": f"invented site {i}", "finding": f"single-read finding {i}", "basis": "not_compared"}
            for i in range(10)]
    item = _draft(once)
    item["draft"]["coverage"] = {"series_total": 3, "series_read": 3, "series_compared": 0}
    item["draft"]["history"] = {"attached": False, "why_not": "consent"}
    text = S.render_ai_draft(item)
    assert "The model read each series once, from the pictures alone" in text
    assert "read each series twice" not in text and "did not agree" not in text
    assert "Not confirmed by a second read (10; " in text
    assert text.count("single-read finding ") == 8 and text.endswith("and 2 more unconfirmed findings not shown")
    # other series WERE compared and found nothing: the two reads ran, and agreed on no finding
    item["draft"]["coverage"]["series_compared"] = 2
    compared = S.render_ai_draft(item)
    assert "The model read each series twice" in compared
    assert "The two reads did not agree on any finding. Not confirmed between the two reads (10; " in compared


def test_an_earlier_draft_without_a_basis_is_still_listed_whole():
    old = {"id": "ad_0", "reviewed": True, "draft": {"findings": [
        {"region": f"invented site {i}", "finding": f"earlier finding {i}"} for i in range(12)]}}
    text = S.render_ai_draft(old)
    assert text.count("earlier finding ") == 12, "no cap of eight: nothing says which were confirmed"
    assert "Findings: invented site 0: earlier finding 0 | " in text
    assert "Not confirmed" not in text and "Reported by both reads" not in text and "[" not in text


def test_many_agreed_findings_are_bounded_and_the_cut_is_named():
    findings = [{"region": f"agreed site {i}", "finding": f"agreed finding {i}", "basis": "both"}
                for i in range(S.MAX_DRAFT_FINDINGS + 3)]
    text = S.render_ai_draft(_draft(findings + [FINDINGS[2]]))
    assert f"Reported by both reads ({S.MAX_DRAFT_FINDINGS + 3}): " in text
    assert text.count("agreed finding ") == S.MAX_DRAFT_FINDINGS
    assert "and 3 more findings reported by both reads not shown. Not confirmed between the two reads (1; " in text
    assert "triquetrum: Tiny cyst [reported ONLY from the pictures alone" in text


def test_the_order_and_cap_reach_a_seat_through_the_imaging_export():
    draft = _draft(_mixed(19, 18, both_at=(3, 11, 20, 40)))
    export = {"imaging/st_1/ai-draft-ad_1.json": json.dumps(draft).encode()}
    lane = SimpleNamespace(id="imaging", export=lambda ctx: export)
    source = S.LaneContentSource([lane], lambda lane_id: SimpleNamespace(lane=lane_id))
    record = RecordSummary(id="1", card="imaging", kind="study", title="MR study uploaded",
                           occurred_at="2026-10-01", ref_type="study", ref_id="st_1")
    block = source.blocks([record])["1"]
    assert block.count("agreed finding ") == 4 and block.count("unconfirmed finding ") == 8
    assert block.index("agreed finding 3 [") < block.index("unconfirmed finding 0 [")
    assert "and 29 more unconfirmed findings not shown" in block and REVIEWED_LABEL in block


# ---- An AI image read the person has not reviewed does not reach the seats.
# Four real verification runs showed the swarm's answer follows whatever image
# read it is given, and an unreviewed read made the answer worse than no imaging.
NOT_USED = "An AI image read of this study exists but has not been reviewed, so it was not used."


@pytest.mark.parametrize("flag", [False, None, 0, 1, "true", "yes", "missing"])
def test_an_unreviewed_draft_is_one_line_with_no_findings(flag):
    item = _draft(FINDINGS)
    if flag == "missing":
        del item["reviewed"]
    else:
        item["reviewed"] = flag  # only the stored boolean true counts as reviewed
    text = S.render_ai_draft(item)
    assert text == NOT_USED == S.UNREVIEWED_DRAFT_LINE
    for leaked in ("Bright lesion", "distal radius", "scaphoid", "Tiny cyst", "Joint fluid", "history",
                   "Reported by", "Not confirmed", "findings"):
        assert leaked not in text


def test_a_reviewed_draft_keeps_its_findings_and_basis_wording():
    text = S.render_ai_draft(_draft(FINDINGS, reviewed=True))
    assert text.startswith(REVIEWED_LABEL)
    assert "Reported by both reads (1): distal radius: Bright lesion with a sharp margin [reported with and " \
           "without the history attached; with the history attached the model wrote: Lesion as described " \
           "in the history]" in text
    assert "scaphoid: Mass at the site named in the history [reported ONLY when the history was attached" in text
    assert NOT_USED not in text


def _study_export(draft, with_own_file=True):
    study = {"id": "st_1", "study_date": "2026-10-01", "desc": "MRI ANKLE W WO CONTRAST",
             "report_text": "Radiologist report: benign ganglion cyst, 8 mm.",
             "notes": [{"id": "no_1", "text": "my note: the lump is tender"}],
             "ai_drafts": [draft], "concordances": []}
    export = {"imaging/st_1/study.json": json.dumps(study).encode(),
              "imaging/st_1/notes.json": json.dumps(study["notes"]).encode()}
    if with_own_file:
        export["imaging/st_1/ai-draft-ad_1.json"] = json.dumps(draft).encode()
    return export


def _source(export):
    lane = SimpleNamespace(id="imaging", export=lambda ctx: export)
    return S.LaneContentSource([lane], lambda lane_id: SimpleNamespace(lane=lane_id))


STUDY = RecordSummary(id="1", card="imaging", kind="study", title="MR study uploaded",
                      occurred_at="2026-10-01", ref_type="study", ref_id="st_1")
DRAFT_ENTRY = RecordSummary(id="2", card="imaging", kind="ai_draft", title="AI draft ready for review (4 findings)",
                            occurred_at="2026-10-01", ref_type="draft", ref_id="ad_1")


def test_an_unreviewed_draft_reaches_a_seat_as_that_one_line_and_the_rest_of_the_study_is_unaffected():
    block = _source(_study_export(_draft(FINDINGS, reviewed=False))).blocks([STUDY])["1"]
    assert block.count(NOT_USED) == 1, "nested in study.json and as its own file: one line"
    for leaked in ("Bright lesion", "scaphoid", "Tiny cyst", "Joint fluid", "Lesion as described",
                   "Normal marrow signal", "Reason: lump", "Reported by both reads", "Not confirmed"):
        assert leaked not in block, leaked
    # what the person typed and what a radiologist wrote are still read
    assert "my note: the lump is tender" in block
    assert "report_text: Radiologist report: benign ganglion cyst, 8 mm." in block
    assert "desc: MRI ANKLE with and without CONTRAST" in block


def test_the_same_study_with_the_draft_reviewed_carries_its_findings():
    block = _source(_study_export(_draft(FINDINGS, reviewed=True))).blocks([STUDY])["1"]
    assert NOT_USED not in block and REVIEWED_LABEL in block
    assert block.count("Bright lesion with a sharp margin") == 1
    assert "my note: the lump is tender" in block and "benign ganglion cyst" in block


def test_nothing_inside_an_unreviewed_draft_is_picked_up_piece_by_piece():
    """A part of a draft that carries an id of its own must not become an item."""
    draft = _draft([{**FINDINGS[0], "id": "f_1"}, {**FINDINGS[1], "study_id": "st_1"}], reviewed=False)
    draft["draft"]["series"] = [{"id": "se_1", "name": "COR STIR", "findings": 1, "limits": "motion on the lesion"}]
    block = _source(_study_export(draft)).blocks([STUDY])["1"]
    assert block.count(NOT_USED) == 1
    for leaked in ("Bright lesion", "Mass at the site", "motion on the lesion", "COR STIR"):
        assert leaked not in block, leaked


def test_an_unreviewed_draft_picked_on_its_own_is_not_content():
    source = _source(_study_export(_draft(FINDINGS, reviewed=False)))
    blocks, missing = source.read([DRAFT_ENTRY])
    assert blocks == {} and missing == {"2": "not_reviewed"}
    # picked next to its study, the study carries the line and the entry points at it
    blocks, missing = source.read([STUDY, DRAFT_ENTRY])
    assert missing == {} and blocks["1"].count(NOT_USED) == 1
    assert NOT_USED not in blocks["2"] and "already listed under record 1" in blocks["2"]
    # the entry first: it has nothing of its own, and the study still says the read exists
    blocks, missing = source.read([DRAFT_ENTRY, STUDY])
    assert missing == {"2": "not_reviewed"} and blocks["1"].count(NOT_USED) == 1
    # once reviewed, the same entry is readable on its own
    reviewed = _source(_study_export(_draft(FINDINGS, reviewed=True)))
    blocks, missing = reviewed.read([DRAFT_ENTRY])
    assert missing == {} and "Bright lesion with a sharp margin" in blocks["2"]
