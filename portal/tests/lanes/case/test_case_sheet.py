"""The doctor sheet that writes itself: assembly from a hand-made world, the
person's edits, what carries over to the next version, the guard on a model's
rewrite, the wording pass with a scripted model, and the printed text.
Every record, value and name is invented."""
from __future__ import annotations

import copy

import pytest

import case_worlds as W

from balm.lanes.case import engine, sheet as sheet_mod, wording
from balm.lanes.case.sheet import AI, RECORD, YOU

STAMP = "2026-10-01T09:00:00+00:00"
MEDS = [{"id": "m1", "name": "Metformin", "dose": "500 mg", "route": "oral",
         "schedule": "1 tablet with the evening meal", "start_day": "2026-09-15"}]


def rich():
    """A case with a bit of everything."""
    recs = [
        W.lab("r1", "2026-06-02", facts=[W.fact("a1", value="104"), W.fact("a2", "Sodium", "140", flag="")]),
        W.lab("r2", "2026-09-08", facts=[W.fact("b1", needs_confirm=True),
                                         W.fact("b2", "Creatinine", "0.92", rng="0.57-1.00", flag="",
                                                confirm_status="corrected")]),
        W.study("s1", "2026-09-10", notes=["The picture was taken standing."], has_report=True),
        W.study("s2", "2026-09-12", read_state="pending_review", label="Knee radiograph"),
        W.visit(),
        W.doc(items=[("procedure", "Colonoscopy")]),
    ]
    review = W.run(records=[r["ref"] for r in recs])
    gaps = {"gaps": [W.gap(), W.gap("lab:cccccccc", what="Lab results", day="2026-09-20", status="requested",
                                    sent_on="2026-09-22", due_on="2026-10-22"),
                     W.gap("old:dddddddd", what="An old letter", day="2026-01-05")],
            "dismissed": [], "received": []}
    w = W.world(recs, meds=MEDS, gaps=gaps, runs=[review])
    links = W.links_for(recs, [review]) + [W.link("imaging:s1", 5, lid="l-step5")]
    notes = [{"id": "n1", "body": "I get tired in the afternoon.", "on_sheet": True, "created": STAMP},
             {"id": "n2", "body": "Private, not for the sheet.", "on_sheet": False, "created": STAMP}]
    rows = W.steps(notes={5: "The sugar is a little higher each time.", 7: "I think it is the diet."})
    return recs, w, links, notes, rows


def build(questions=("Is my sugar going up?",), next_steps=("Book a follow-up.",), previous=None, **over):
    recs, w, links, notes, rows = rich()
    return sheet_mod.assemble(W.CASE, over.get("rows", rows), over.get("links", links),
                              over.get("notes", notes),
                              None if questions is None else list(questions),
                              None if next_steps is None else list(next_steps),
                              state=over.get("st", W.state()), world=over.get("w", w),
                              generated_at=STAMP, previous=previous)


def section(model, name):
    return [l for l in sheet_mod.shown(model) if l["section"] == name]


def text_of(model, name):
    return [l["text"] for l in section(model, name)]


# ---------------------------------------------------------------- assembly
def test_the_sheet_is_written_from_the_case_section_by_section():
    m = build()
    assert m["schema"] == 2 and m["title"] == "Is my sugar going up?" and m["generated_ts"] == STAMP
    assert text_of(m, "question") == ["Is my sugar going up?", "Condition being followed: prediabetes."]
    assert text_of(m, "happened") == [
        "Lab results: Metabolic Panel. 2 results, 1 marked outside its range.",
        "Document: Clinic letter.",
        "Procedure: Colonoscopy (active).",
        "Lab results: Metabolic Panel. 2 results, 1 marked outside its range.",
        "Imaging: Chest radiograph.",
        "Imaging: Knee radiograph.",
        "Visit at Synthetic Clinic with Synthetic Clinician. Reason: Cough for three weeks. Diet advice given.",
    ]
    assert [l["date"] for l in section(m, "happened")] == sorted(l["date"] for l in section(m, "happened"))
    assert text_of(m, "medicines") == [
        "Metformin: 500 mg, oral, 1 tablet with the evening meal (since September 15, 2026)."]
    assert text_of(m, "results") == [
        "Glucose 104 mg/dL (high; usual range 70-99).",
        "Glucose 112 mg/dL (high; usual range 70-99).",
        "Creatinine 0.92 mg/dL (usual range 0.57-1.00).",
        "AI read of Chest radiograph (September 10, 2026): Most likely: a rounded opacity.",
        "A radiologist's report was checked against Chest radiograph (September 10, 2026) in Imaging.",
        "Your note on Chest radiograph (September 10, 2026): The picture was taken standing.",
    ]
    assert text_of(m, "review") == [
        "Not resolved — AI draft. The glucose value rose between the two results.",
        "Glucose was above its range on both tests."]
    assert text_of(m, "missing") == [
        "Visit note and after-visit summary (Synthetic Clinic): not asked for yet.",
        "Lab results (Synthetic Clinic): asked for on September 22, 2026; an answer is due by October 22, 2026.",
        "1 lab value in Metabolic Panel (September 8, 2026) is not checked by you yet.",
        "Knee radiograph (September 12, 2026) has an AI read you have not marked as looked at.",
    ]
    assert text_of(m, "own") == ["The sugar is a little higher each time.", "I think it is the diet.",
                                 "I get tired in the afternoon."]
    assert m["questions"] == ["Is my sugar going up?"] and m["next_steps"] == ["Book a follow-up."]
    assert "not medical advice" in m["not_medical_advice"]
    assert "Private, not for the sheet." not in str(m)
    assert "An old letter" not in str(m), "a gap from before the case's period is not this case's"


def test_every_line_says_whose_words_it_is_and_cites_its_source():
    m = build()
    origins = {l["text"]: l["origin"] for l in sheet_mod.shown(m)}
    assert origins["Is my sugar going up?"] == YOU
    assert origins["Glucose 112 mg/dL (high; usual range 70-99)."] == RECORD
    assert origins["Metformin: 500 mg, oral, 1 tablet with the evening meal (since September 15, 2026)."] == RECORD
    assert origins["Visit at Synthetic Clinic with Synthetic Clinician. Reason: Cough for three weeks. Diet advice given."] == YOU
    assert origins["Your note on Chest radiograph (September 10, 2026): The picture was taken standing."] == YOU
    assert origins["AI read of Chest radiograph (September 10, 2026): Most likely: a rounded opacity."] == AI
    assert origins["Not resolved — AI draft. The glucose value rose between the two results."] == AI
    assert origins["I get tired in the afternoon."] == YOU
    for l in sheet_mod.shown(m):
        assert l["sources"], l["text"]
        assert all(s["ref"] and s["label"] for s in l["sources"]), l["text"]
    by_text = {l["text"]: l for l in sheet_mod.shown(m)}
    lab = by_text["Glucose 112 mg/dL (high; usual range 70-99)."]
    assert lab["sources"] == [{"ref": "labs:r2", "label": "Metabolic Panel (September 8, 2026)", "href": "/app/labs"}]
    assert lab["status"] == "not checked by you yet"
    assert by_text["Creatinine 0.92 mg/dL (usual range 0.57-1.00)."]["status"] == "corrected by you"
    review = by_text["Not resolved — AI draft. The glucose value rose between the two results."]
    assert review["status"] == "AI draft that you released on September 20, 2026"
    assert review["sources"][0]["ref"] == "swarm:sr_1"
    read = by_text["AI read of Chest radiograph (September 10, 2026): Most likely: a rounded opacity."]
    assert read["status"] == "AI draft you marked as looked at; not a radiologist's report"
    assert by_text["Imaging: Knee radiograph."]["status"] == "AI read not looked at yet"
    assert by_text["Imaging: Chest radiograph."]["status"] == "AI read looked at by you"
    assert by_text["The sugar is a little higher each time."]["sources"][0]["ref"] == "imaging:s1"
    # the review is linked to step 7, so the person's note on step 7 cites it
    assert by_text["I think it is the diet."]["sources"][0]["ref"] == "swarm:sr_1"
    assert by_text["I think it is the diet."]["status"] == "your note on step 7"


def test_a_step_note_with_no_linked_record_says_so_instead_of_citing_one():
    recs = [W.lab()]
    m = sheet_mod.assemble(W.CASE, W.steps(notes={7: "I think it is the diet."}), W.links_for(recs), [],
                           [], [], state=W.state(), world=W.world(recs), generated_at=STAMP)
    line = next(l for l in sheet_mod.shown(m) if l["text"] == "I think it is the diet.")
    assert line["sources"] == [] and line["origin"] == YOU
    assert line["status"] == "your note on step 7; no record is linked to that step"
    assert m["uncited"] == [{"text": "I think it is the diet.", "refs": [], "confidence": "no-evidence"}]
    assert all(l["sources"] for l in sheet_mod.shown(m) if l is not line), "every other line cites a source"


def test_the_same_case_gives_the_same_sheet():
    assert build() == build()


def test_assembly_does_not_change_what_it_reads():
    recs, w, links, notes, rows = rich()
    before = copy.deepcopy((w, links, notes, rows))
    sheet_mod.assemble(W.CASE, rows, links, notes, [], [], state=W.state(), world=w, generated_at=STAMP)
    assert (w, links, notes, rows) == before


def test_a_review_that_is_not_released_is_not_on_the_sheet():
    recs, w, links, notes, rows = rich()
    held = W.run(status="held", records=[r["ref"] for r in recs])
    m = build(w=W.world(recs, meds=MEDS, runs=[held]))
    assert section(m, "review") == []
    assert m["section_notes"]["review"].startswith("A Swarm review of this case exists, but you have not released it")
    assert "glucose value rose" not in str(m)
    assert m["suggested_questions"] == []


def test_a_released_review_that_no_longer_covers_the_case_says_so():
    recs, w, links, notes, rows = rich()
    partial = W.run(records=["labs:r1"])
    m = build(w=W.world(recs, meds=MEDS, runs=[partial]))
    note = m["section_notes"]["review"]
    assert note.startswith("This review was written before the case reached its present state: 5 records in this case were not part of the review")


def test_a_question_the_review_suggested_is_marked_as_ai_drafted_when_the_person_asks_it():
    m = build(questions=("Is my sugar going up?", "Should the test be repeated?"))
    assert m["question_origins"] == [YOU, AI]
    assert m["suggested_questions"] == []
    assert build()["suggested_questions"] == [
        {"text": "Should the test be repeated?", "origin": AI, "from": "the AI review you released"}]


def test_what_balm_cannot_read_is_said_not_left_blank():
    recs, w, links, notes, rows = rich()
    blind = W.world(recs, meds=None, gaps=None, runs=[])
    m = build(w=blind)
    assert m["section_notes"]["medicines"] == "BALM could not read your medicine list here."
    assert m["section_notes"]["missing"] == "BALM could not check for missing records here."
    assert "BALM could not check for missing records here." in m["missing"]
    empty = build(w=W.world(recs, meds=[], runs=[]))
    assert empty["section_notes"]["medicines"] == "No current medicine is listed in Medications."


def test_a_link_that_points_at_nothing_and_a_plain_file_are_listed_as_what_they_are():
    w = W.world([], lost=["imaging:gone1"])
    w["linked"]["blob:b1"] = {"kind": "blob", "ref_id": "b1", "ref": "blob:b1", "label": "Scan from the clinic",
                              "date": "2026-09-15", "added": STAMP, "href": "/app/records", "changed": STAMP}
    links = [W.link("imaging:gone1", label="Old study"), W.link("blob:b1")]
    m = sheet_mod.assemble(W.CASE, W.steps(), links, [], [], [], state=W.state(), world=w, generated_at=STAMP)
    lines = {l["text"]: l for l in section(m, "happened")}
    assert lines["Stored file: Scan from the clinic."]["status"] == "kept as a file; not read"
    assert lines["Imaging study “Old study”: this record could not be opened."]["status"] == "not found"


def test_typed_in_values_are_records_that_say_they_were_typed():
    typed = W.lab(typed=True)
    m = sheet_mod.assemble(W.CASE, W.steps(), W.links_for([typed]), [], [], [], state=W.state(),
                           world=W.world([typed]), generated_at=STAMP)
    rows = {l["text"]: l for l in sheet_mod.shown(m)}
    assert rows["Glucose 112 mg/dL (high; usual range 70-99)."]["origin"] == RECORD
    assert rows["Glucose 112 mg/dL (high; usual range 70-99)."]["status"] == "typed in by you"
    assert rows["Lab results: Metabolic Panel. 2 results, 1 marked outside its range."]["status"] == "typed in by you"


def test_a_report_with_nothing_marked_says_so_and_a_long_one_is_cut_with_a_count():
    calm = W.lab(facts=[W.fact("f1", flag=""), W.fact("f2", "Sodium", "140", flag="")])
    m = sheet_mod.assemble(W.CASE, W.steps(), W.links_for([calm]), [], [], [], state=W.state(),
                           world=W.world([calm]), generated_at=STAMP)
    assert text_of(m, "results") == ["No result in Metabolic Panel (September 8, 2026) is marked outside its range."]
    busy = W.lab(facts=[W.fact(f"f{i}", f"Test {i}", str(100 + i)) for i in range(15)])
    m = sheet_mod.assemble(W.CASE, W.steps(), W.links_for([busy]), [], [], [], state=W.state(),
                           world=W.world([busy]), generated_at=STAMP)
    assert len(section(m, "results")) == 13
    assert text_of(m, "results")[-1] == ("3 more results of Metabolic Panel (September 8, 2026) are marked; "
                                         "see the report in Labs.")


def test_the_first_sheets_fields_keep_their_meaning():
    m = build()
    confidences = {f["text"]: f["confidence"] for f in m["cited"]}
    assert confidences["I get tired in the afternoon."] == "patient-verified"
    assert confidences["Glucose 112 mg/dL (high; usual range 70-99)."] == "records-backed"
    assert confidences["The sugar is a little higher each time."] == "records-backed"
    assert confidences["Not resolved — AI draft. The glucose value rose between the two results."] == "ai-draft"
    assert m["uncited"] == []
    assert "labs:r2" in m["evidence_refs"] and "note:n1" in m["evidence_refs"] and "swarm:sr_1" in m["evidence_refs"]
    assert m["evidence_refs"] == sorted(m["evidence_refs"])
    assert len(m["missing"]) == 4
    c = m["counts"]
    assert c["findings"] == c["cited"] + c["uncited"] and c["questions"] == 1 and c["next_steps"] == 1
    assert c["sources"] == len(m["evidence_refs"])
    assert c["lines"] == len(sheet_mod.shown(m)) == c["yours"] + c["records"] + c["ai"]
    assert m["reading_grade"] is not None and m["reading_grade"] <= 8.0


def test_questions_left_out_are_kept_from_the_version_before_and_a_sent_list_replaces_them():
    first = build(questions=("First question?",), next_steps=("Do this.",))
    again = build(questions=None, next_steps=None, previous=first)
    assert again["questions"] == ["First question?"] and again["next_steps"] == ["Do this."]
    emptied = build(questions=(), next_steps=None, previous=first)
    assert emptied["questions"] == [] and emptied["next_steps"] == ["Do this."]
    assert build(questions=None, next_steps=None)["questions"] == []


# ---------------------------------------------------------------- inputs
def _inputs(recs, **kw):
    w = kw.pop("w", None) or W.world(recs, meds=kw.pop("meds", MEDS), gaps=kw.pop("gaps", W.NO_GAPS),
                                     runs=kw.pop("runs", ()))
    return sheet_mod.inputs(kw.pop("case", W.CASE), kw.pop("rows", W.steps()), kw.pop("links", W.links_for(recs)),
                            kw.pop("notes", []), kw.pop("st", W.state()), w)


def test_changes_between_a_sheet_and_the_case_now_are_said_in_plain_words():
    base = [W.lab(), W.visit()]
    old = _inputs(base)
    assert sheet_mod.changes(old, _inputs(base)) == []
    more = base + [W.lab("r2", "2026-09-29")]
    assert sheet_mod.changes(old, _inputs(more)) == [
        "1 record was added to the case: Metabolic Panel (September 29, 2026)."]
    assert sheet_mod.changes(old, _inputs(base[:1])) == [
        "1 record was taken out of the case: Visit: Synthetic Clinic (September 14, 2026)."]
    confirmed = [W.lab(facts=[W.fact("r1-f1", confirm_status="confirmed")]), W.visit()]
    assert sheet_mod.changes(old, _inputs(confirmed)) == [
        "1 record changed (a value checked, a read looked at, an entry edited): Metabolic Panel (September 8, 2026)."]
    assert sheet_mod.changes(old, _inputs(base, meds=[])) == ["Your medicine list changed."]
    gaps = {"gaps": [W.gap()], "dismissed": [], "received": []}
    assert sheet_mod.changes(old, _inputs(base, gaps=gaps)) == ["The list of missing records changed."]
    review = W.run(records=["labs:r1", "visit:v1"])
    assert sheet_mod.changes(old, _inputs(base, runs=[review], links=W.links_for(base, [review]))) == [
        "A Swarm review of this case was released."]
    note = [{"id": "n1", "body": "A new note.", "on_sheet": True}]
    assert sheet_mod.changes(old, _inputs(base, notes=note)) == ["Your notes for the sheet changed."]
    assert sheet_mod.changes(old, _inputs(base, st=W.state(question="Another question?"))) == [
        "The question or the condition changed."]


def test_what_does_not_touch_the_sheet_does_not_make_it_stale():
    base = [W.lab()]
    old = _inputs(base)
    held = W.run(status="held", records=["labs:r1"])
    assert sheet_mod.changes(old, _inputs(base, runs=[held], links=W.links_for(base, [held]))) == [], \
        "a review that is not released is not on the sheet"
    assert sheet_mod.changes(old, _inputs(base, notes=[{"id": "n9", "body": "Private.", "on_sheet": False}])) == []
    assert sheet_mod.changes(old, _inputs(base, rows=W.steps({3: "done"}, notes={3: "A note on step 3."}))) == []
    # a record linked to step 5 or 7 matters to the sheet only when that step has a note to cite it
    on_five = W.links_for(base) + [W.link("imaging:s9", 5)]
    world_five = W.world(base + [W.study("s9")], meds=MEDS)
    with_link = sheet_mod.inputs(W.CASE, W.steps(), on_five, [], W.state(), world_five)
    noted = sheet_mod.inputs(W.CASE, W.steps(notes={5: "It looks swollen."}), on_five, [], W.state(), world_five)
    bare = sheet_mod.inputs(W.CASE, W.steps(notes={5: "It looks swollen."}), W.links_for(base) + [W.link("imaging:s9", 1)],
                            [], W.state(), world_five)
    assert with_link["own"] == _inputs(base)["own"]
    assert noted["own"] != bare["own"]
    old_gap = {"gaps": [W.gap(day="2026-01-01")], "dismissed": [], "received": []}
    assert sheet_mod.changes(old, _inputs(base, gaps=old_gap)) == []


def test_a_sheet_typed_by_hand_has_no_inputs_to_compare():
    assert sheet_mod.changes(None, _inputs([W.lab()])) is None
    assert sheet_mod.changes({"title": "old"}, _inputs([W.lab()])) is None


# ----------------------------------------------------------- the person's edits
def _line(model, text):
    return next(l for l in model["lines"] if l["text"] == text)


def test_a_line_the_person_rewrote_is_theirs_and_keeps_what_it_replaced():
    m = build()
    target = _line(m, "Glucose 112 mg/dL (high; usual range 70-99).")
    before = m["counts"]["edited"]
    sheet_mod.edit_line(m, target["id"], "  My sugar was a   bit high in September. ")
    line = next(l for l in m["lines"] if l["id"] == target["id"])
    assert line["text"] == "My sugar was a bit high in September."
    assert line["edited"] is True and line["original"] == "Glucose 112 mg/dL (high; usual range 70-99)."
    assert line["origin"] == RECORD and line["sources"][0]["ref"] == "labs:r2", "the source stays cited"
    assert m["counts"]["edited"] == before + 1
    assert any(f["text"] == "My sugar was a bit high in September." for f in m["cited"])
    # a second rewrite keeps the FIRST original
    sheet_mod.edit_line(m, target["id"], "High in September.")
    assert line["original"] == "Glucose 112 mg/dL (high; usual range 70-99)."
    sheet_mod.restore_line(m, target["id"])
    assert line["text"] == "Glucose 112 mg/dL (high; usual range 70-99)."
    assert "edited" not in line and "original" not in line and m["counts"]["edited"] == before


def test_a_line_can_be_taken_off_and_put_back():
    m = build()
    target = _line(m, "Glucose 112 mg/dL (high; usual range 70-99).")
    n = m["counts"]["lines"]
    sheet_mod.remove_line(m, target["id"], True)
    assert target["text"] not in [l["text"] for l in sheet_mod.shown(m)]
    assert m["counts"]["lines"] == n - 1 and m["counts"]["removed"] == 1
    assert all(f["text"] != target["text"] for f in m["cited"])
    assert target["text"].encode() not in sheet_mod.render_text(m)
    sheet_mod.remove_line(m, target["id"], False)
    assert m["counts"]["lines"] == n and m["counts"]["removed"] == 0


def test_bad_edits_are_refused():
    m = build()
    target = _line(m, "Glucose 112 mg/dL (high; usual range 70-99).")
    with pytest.raises(engine.NotFound):
        sheet_mod.edit_line(m, "nosuchline00", "text")
    with pytest.raises(engine.NotFound):
        sheet_mod.remove_line(m, "nosuchline00", True)
    for bad in ("", "   ", "x" * (engine.LINE_TEXT_MAX + 1), None, 7):
        with pytest.raises(engine.BadParam):
            sheet_mod.edit_line(m, target["id"], bad)
    assert "edited" not in target


def test_edits_and_removals_carry_over_to_the_next_version():
    first = build()
    edited = _line(first, "Glucose 112 mg/dL (high; usual range 70-99).")
    removed = _line(first, "Document: Clinic letter.")
    sheet_mod.edit_line(first, edited["id"], "My sugar was a bit high in September.")
    sheet_mod.remove_line(first, removed["id"], True)
    second = build(questions=None, next_steps=None, previous=first)
    line = next(l for l in second["lines"] if l["id"] == edited["id"])
    assert line["text"] == "My sugar was a bit high in September." and line["edited"] is True
    assert line["original"] == "Glucose 112 mg/dL (high; usual range 70-99)." and line["record_changed"] is False
    assert next(l for l in second["lines"] if l["id"] == removed["id"])["removed"] is True
    assert second["counts"]["edited"] == 1 and second["counts"]["removed"] == 1


def test_an_edited_line_says_when_its_record_changed_underneath_it():
    recs, w, links, notes, rows = rich()
    first = build()
    edited = _line(first, "Glucose 112 mg/dL (high; usual range 70-99).")
    sheet_mod.edit_line(first, edited["id"], "My sugar was a bit high in September.")
    recs[1]["facts"][0]["value"] = "118"   # the value was corrected in Labs
    second = sheet_mod.assemble(W.CASE, rows, links, notes, None, None, state=W.state(),
                                world=W.world(recs, meds=MEDS, runs=[]), generated_at=STAMP, previous=first)
    line = next(l for l in second["lines"] if l["id"] == edited["id"])
    assert line["text"] == "My sugar was a bit high in September." and line["record_changed"] is True
    assert line["original"] == "Glucose 118 mg/dL (high; usual range 70-99)."


# -------------------------------------------------------------- the guard
RESULT = "Glucose 112 mg/dL (high; usual range 70-99)."


@pytest.mark.parametrize("rewrite", [
    # never longer than the line (ERRATA E41: "grows" is refused, as E25 says)
    "Glucose was 112 mg/dL, high. Range is 70-99.",
    "Glucose: 112 mg/dL, high (range 70-99).",
    "High glucose, 112 mg/dL; the range is 70-99.",
])
def test_a_rewrite_that_only_reuses_the_lines_own_words_and_numbers_is_kept(rewrite):
    assert sheet_mod.trace_guard(rewrite, RESULT) == (rewrite, [])


@pytest.mark.parametrize("rewrite,why", [
    ("Glucose 112 mg/dL is high and suggests diabetes (range 70-99).", "a word that is not in the record (suggests)"),
    ("Glucose 121 mg/dL (high; usual range 70-99).", "a number that is not in the record (121)"),
    ("Glucose 112 mg/dL, high, range 70-99. You should see a doctor.", "a word that is not in the record (should)"),
    ("Blood sugar 112 mg/dL, high, range 70-99.", "a word that is not in the record (Blood)"),
    ("Glucose 112 mg/dL IU (high; usual range 70-99).", "a word that is not in the record (IU)"),
])
def test_a_sentence_with_anything_new_is_dropped(rewrite, why):
    text, dropped = sheet_mod.trace_guard(rewrite, RESULT)
    assert any(why in d for d in dropped), dropped
    assert "suggests" not in text and "121" not in text and "should" not in text and "Blood" not in text


def test_a_good_sentence_survives_next_to_a_dropped_one():
    text, dropped = sheet_mod.trace_guard(
        "Glucose 112 mg/dL, high, usual range 70-99. This means prediabetes.", RESULT)
    assert text == "Glucose 112 mg/dL, high, usual range 70-99."
    assert dropped == ["dropped a sentence with a word that is not in the record (means)"]


@pytest.mark.parametrize("rewrite,original,why", [
    ("Glucose is high.", RESULT, "left out a number"),
    ("Glucose 112 mg/dL (high).", RESULT, "left out a number"),
    ("Pleural effusion.", "No pleural effusion.", "changed a “no” or a “not”"),
    ("Glucose 112 mg/dL is not high (usual range 70-99).", RESULT, "changed a “no” or a “not”"),
    ("The value isn't checked.", "The value is checked.", "a word that is not in the record (isn't)"),
    ("The value is never checked.", "The value is checked.", "changed a “no” or a “not”"),
    # nothing that carries meaning may be left out: a unit, a route, a small connecting word, a name
    ("Glucose 112 (high; range 70-99).", RESULT, "left out a word that carries meaning (mg, dL)"),
    ("Glucose 112 mg/dL (usual range 70-99).", RESULT, "left out a word that carries meaning (high)"),
    ("Metformin: 500 mg, 1 tablet with the evening meal.", "Metformin: 500 mg, oral, 1 tablet with the evening meal.",
     "left out a word that carries meaning (oral)"),
    ("Metformin: 500 mg, oral, 1 tablet evening meal.", "Metformin: 500 mg, oral, 1 tablet with the evening meal.",
     "left out a word that carries meaning (with)"),
    ("Visit note: not asked for yet.", "Visit note (Synthetic Clinic): not asked for yet.",
     "left out a word that carries meaning (Synthetic, Clinic)"),
    ("1 lab value in Metabolic Panel not checked yet.", "1 lab value in Metabolic Panel is not checked by you yet.",
     "left out a word that carries meaning (by, you)"),
    (RESULT + " " + "Glucose glucose glucose high high high range range usual usual. " * 2, RESULT, "longer than the line"),
])
def test_a_rewrite_that_loses_a_number_flips_a_no_or_grows_is_refused_whole(rewrite, original, why):
    text, dropped = sheet_mod.trace_guard(rewrite, original)
    assert text == ""
    assert any(why in d for d in dropped), dropped


def test_only_filler_may_be_left_out():
    line = "Metformin: 500 mg, oral, 1 tablet with the evening meal (since September 15, 2026)."
    assert sheet_mod.trace_guard("Metformin: 500 mg, oral, 1 tablet with evening meal (since September 15, 2026).",
                                 line)[0] == "Metformin: 500 mg, oral, 1 tablet with evening meal (since September 15, 2026)."
    assert sheet_mod.trace_guard("Lab results: Metabolic Panel. 4 results, 3 outside range.",
                                 "Lab results: Metabolic Panel. 4 results, 3 marked outside their range.")[0] == \
        "Lab results: Metabolic Panel. 4 results, 3 outside range."
    assert sheet_mod.words_lost("Glucose 112 mg/dL (high; range 70-99).", RESULT) == []
    assert sheet_mod.words_lost("Glucose high.", RESULT) == ["mg", "dL", "range"]
    assert sheet_mod.words_lost("Seen 2026-09-15.", "Seen on September 15, 2026.") == ["on"]


def test_an_unchanged_or_empty_rewrite_is_nothing_to_keep():
    assert sheet_mod.trace_guard(RESULT, RESULT) == ("", [])
    assert sheet_mod.trace_guard("", RESULT) == ("", ["nothing came back for this line"])
    assert sheet_mod.trace_guard("   ", RESULT)[0] == ""


def test_a_date_may_be_written_another_way_but_not_changed():
    line = "Metformin: 500 mg, oral (since September 15, 2026)."
    assert sheet_mod.trace_guard("Metformin 500 mg, oral, since 2026-09-15.", line)[0] == \
        "Metformin 500 mg, oral, since 2026-09-15."
    assert sheet_mod.trace_guard("Metformin 500 mg, oral, since October 15, 2026.", line)[0] == ""
    assert sheet_mod.sentence_traces("Metformin since 2025.", line) == "a number that is not in the record (2025)"


def test_only_lines_read_from_records_and_untouched_may_be_reworded():
    m = build()
    sheet_mod.edit_line(m, _line(m, "Imaging: Chest radiograph.")["id"], "A chest picture.")
    sheet_mod.remove_line(m, _line(m, "Document: Clinic letter.")["id"], True)
    allowed = sheet_mod.tightenable(m)
    assert allowed and all(l["origin"] == RECORD for l in allowed)
    texts = {l["text"] for l in allowed}
    assert "Glucose 112 mg/dL (high; usual range 70-99)." in texts
    assert "A chest picture." not in texts and "Document: Clinic letter." not in texts
    assert not texts & set(text_of(m, "own")) and not texts & set(text_of(m, "review"))
    assert not texts & set(text_of(m, "question"))
    assert not any(t.startswith("Visit at") or t.startswith("AI read of") for t in texts)


def test_apply_wording_keeps_what_passes_and_reports_the_rest():
    m = build()
    good = _line(m, "Glucose 112 mg/dL (high; usual range 70-99).")
    bad = _line(m, "Glucose 104 mg/dL (high; usual range 70-99).")
    same = _line(m, "Imaging: Knee radiograph.")
    own = _line(m, "I get tired in the afternoon.")
    report = sheet_mod.apply_wording(m, {
        good["id"]: "Glucose 112 mg/dL, high (usual range 70-99).",
        bad["id"]: "Glucose 104 mg/dL is dangerously high (usual range 70-99).",
        same["id"]: "Imaging: Knee radiograph.",
        own["id"]: "Tired.",                        # the person's words: never touched
        "nosuchline00": "Invented line.",
    })
    assert good["text"] == "Glucose 112 mg/dL, high (usual range 70-99)." and good["tightened"] is True
    assert good["original"] == "Glucose 112 mg/dL (high; usual range 70-99)."
    assert bad["text"] == "Glucose 104 mg/dL (high; usual range 70-99)." and "tightened" not in bad
    assert own["text"] == "I get tired in the afternoon."
    assert "Invented line." not in str(m)
    assert report["tightened"] == 1 and report["kept_original"] == 1
    assert report["lines"] == len(sheet_mod.tightenable(m))
    assert any("dangerously" in d for d in report["dropped"])
    assert m["counts"]["tightened"] == 1
    # the person can put the original back, and can still edit a reworded line
    sheet_mod.restore_line(m, good["id"])
    assert good["text"] == "Glucose 112 mg/dL (high; usual range 70-99)." and "tightened" not in good


def test_reworded_lines_keep_their_wording_only_while_the_record_says_the_same():
    recs, w, links, notes, rows = rich()
    first = build()
    line = _line(first, "Glucose 112 mg/dL (high; usual range 70-99).")
    sheet_mod.apply_wording(first, {line["id"]: "Glucose 112 mg/dL, high (usual range 70-99)."})
    same = build(questions=None, next_steps=None, previous=first)
    kept = next(l for l in same["lines"] if l["id"] == line["id"])
    assert kept["text"] == "Glucose 112 mg/dL, high (usual range 70-99)." and kept["tightened"] is True
    recs[1]["facts"][0]["value"] = "118"
    moved = sheet_mod.assemble(W.CASE, rows, links, notes, None, None, state=W.state(),
                               world=W.world(recs, meds=MEDS, runs=[]), generated_at=STAMP, previous=first)
    fresh = next(l for l in moved["lines"] if l["id"] == line["id"])
    assert fresh["text"] == "Glucose 118 mg/dL (high; usual range 70-99)." and "tightened" not in fresh


# ------------------------------------------------------- the wording pass
class Scripted:
    """A stand-in for the AI client: returns the given text, records the call."""

    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def chat(self, messages, **kw):
        self.calls.append({"messages": messages, **kw})
        text = self.reply(messages) if callable(self.reply) else self.reply
        return type("R", (), {"text": text, "model": "synthetic-chat", "tokens_in": 1, "tokens_out": 1})()


def _tags(messages):
    """{tag: line} of the lines a pass sent (the block between "Lines:" and the contract)."""
    body = messages[-1]["content"].split("Lines:\n", 1)[1].split("\n\n", 1)[0]
    return dict(line.split(": ", 1) for line in body.splitlines())


def test_the_pass_sends_only_record_lines_in_one_call_and_keeps_what_traces():
    m = build()

    def reply(messages):
        out = []
        for tag, text in _tags(messages).items():
            if text.startswith("Glucose 112"):
                out.append(f"{tag}: Glucose 112 mg/dL, high (usual range 70-99).")
            elif text.startswith("Glucose 104"):
                out.append(f"{tag}: Glucose 104 mg/dL, high, which points to gout (usual range 70-99).")
            else:
                out.append(f"{tag}: {text}")
        return "Here are the lines:\n" + "\n".join(out) + "\nDone."

    ai = Scripted(reply)
    report = wording.tighten(ai, m, user_id="u1")
    assert len(ai.calls) == 1
    call = ai.calls[0]
    assert call["role"] == "chat" and call["purpose"] == "case_sheet_wording" and call["user_id"] == "u1"
    sent = "\n".join(msg["content"] for msg in call["messages"])
    for private in ("I get tired in the afternoon.", "Is my sugar going up?", "I think it is the diet.",
                    "Cough for three weeks", "The glucose value rose", "The picture was taken standing"):
        assert private not in sent, private
    assert "Glucose 112 mg/dL (high; usual range 70-99)." in sent
    assert wording.OUTPUT_CONTRACT in sent
    assert report["status"] == "tightened" and report["tightened"] == 1 and report["kept_original"] == 1
    assert report["model"] == "synthetic-chat"
    assert _line(m, "Glucose 112 mg/dL, high (usual range 70-99).")["tightened"] is True
    assert _line(m, "Glucose 104 mg/dL (high; usual range 70-99).")
    assert "gout" not in str(m["lines"])


def test_an_answer_with_nothing_usable_changes_nothing():
    m = build()
    before = copy.deepcopy(m)
    echo = Scripted(lambda messages: "\n".join(f"{t}: {x}" for t, x in _tags(messages).items()))
    report = wording.tighten(echo, m, user_id="u1")
    assert report["status"] == "unchanged" and report["tightened"] == 0
    assert m == before
    with pytest.raises(wording.Unreadable):
        wording.tighten(Scripted("I could not do that."), m, user_id="u1")
    assert m == before


def test_no_call_is_made_when_no_line_qualifies():
    m = sheet_mod.assemble(W.CASE, W.steps(), [], [], ["A question?"], [], state=W.state(),
                           world=W.world([], meds=[]), generated_at=STAMP)
    ai = Scripted("L1: anything")
    assert wording.tighten(ai, m, user_id="u1")["status"] == "nothing_to_do"
    assert ai.calls == []


def test_the_reply_is_read_by_its_tags_whatever_surrounds_them():
    tags = {"L1": "aaa", "L2": "bbb", "L3": "ccc"}
    reply = "Sure!\nL1: first line\n**L2**: second line\n- nothing\n[L3] - third line\nL9: not a line I sent\nL1: again"
    assert wording.parse_reply(reply, tags) == {"aaa": "first line", "bbb": "second line", "ccc": "third line"}
    assert wording.parse_reply("", tags) == {} and wording.parse_reply(None, tags) == {}


def test_long_lines_stay_out_of_the_pass_and_the_pass_is_capped():
    recs = [W.lab(f"r{i:02d}", f"2026-09-{(i % 28) + 1:02d}",
                  facts=[W.fact(f"f{i}-{j}", f"Test {j}", "5") for j in range(3)]) for i in range(30)]
    m = sheet_mod.assemble(W.CASE, W.steps(), W.links_for(recs), [], [], [], state=W.state(),
                           world=W.world(recs), generated_at=STAMP)
    assert len(wording.pick(m)) == wording.MAX_LINES
    m["lines"][3]["text"] = "word " * 200
    assert all(len(l["text"]) <= wording.MAX_LINE_CHARS for l in wording.pick(m))


# ------------------------------------------------------------------ text
def test_the_printed_text_has_every_section_its_labels_and_tick_boxes():
    m = build(questions=("Is my sugar going up?", "Should the test be repeated?"))
    txt = sheet_mod.render_text(m, version=3, released_at=None).decode("utf-8")
    for head in ("THE QUESTION", "WHAT HAPPENED", "CURRENT MEDICINES", "KEY RESULTS AND IMAGES",
                 "WHAT THE AI REVIEW CONCLUDED", "WHAT IS STILL MISSING", "IN YOUR OWN WORDS",
                 "QUESTIONS TO ASK", "WHAT TO DO NEXT"):
        assert head in txt, head
    assert "version 3" in txt and "DRAFT: not released by its owner." in txt
    assert "not medical advice" in txt and "How to read this sheet" in txt
    assert "  1. [ ] Is my sugar going up?  [your own words]" in txt
    assert "  2. [ ] Should the test be repeated?  [suggested by the AI review; you chose to ask it]" in txt
    assert ("  - 2026-09-08  Glucose 112 mg/dL (high; usual range 70-99).  [from your records; "
            "not checked by you yet; source: Metabolic Panel (September 8, 2026) [labs:r2]]") in txt
    assert "[drafted by AI; AI draft that you released on September 20, 2026; source: Swarm review released September 20, 2026 [swarm:sr_1]]" in txt
    assert "[your own words; your note; source: your note in this case [note:n1]]" in txt
    assert "reading level: grade" in txt
    released = sheet_mod.render_text(m, version=3, released_at="2026-10-02T10:00:00+00:00").decode()
    assert "Released by its owner on 2026-10-02T10:00:00+00:00." in released and "DRAFT" not in released
    assert "Release status not provided" in sheet_mod.render_text(m).decode()


def test_printed_text_marks_edited_and_reworded_lines_and_counts_removed_ones():
    m = build()
    sheet_mod.edit_line(m, _line(m, "Imaging: Chest radiograph.")["id"], "A chest picture was taken.")
    line = _line(m, "Glucose 112 mg/dL (high; usual range 70-99).")
    sheet_mod.apply_wording(m, {line["id"]: "Glucose 112 mg/dL, high (usual range 70-99)."})
    sheet_mod.remove_line(m, _line(m, "Document: Clinic letter.")["id"], True)
    txt = sheet_mod.render_text(m, version=1).decode()
    assert "A chest picture was taken.  [edited by you; from your records;" in txt
    assert "Glucose 112 mg/dL, high (usual range 70-99).  [from your records, wording shortened by AI;" in txt
    assert "Document: Clinic letter." not in txt
    assert "1 line taken off this sheet by its owner." in txt


def test_printed_text_is_never_cut_so_the_questions_stay():
    # ERRATA E41: the copy was cut at 60,000 bytes and the questions and next
    # steps, printed last, were what went
    m = build()
    m["lines"][2]["text"] = "界" * 30000
    body = sheet_mod.render_text(sheet_mod.finish(m), version=1)
    text = body.decode("utf-8", errors="strict")
    assert len(body) > engine.SHEET_TEXT_MAX and "TRUNCATED" not in text
    assert m["questions"] and all(q in text for q in m["questions"])


def test_text_of_renders_both_kinds_of_stored_sheet():
    new = {"version": 2, "released_at": None, "payload": build()}
    assert b"WHAT HAPPENED" in sheet_mod.text_of(new)
    old_payload = engine.build_sheet(W.CASE, [{"n": 5, "state": "done", "note": "Swollen."}], [], [],
                                     ["One?"], [], generated_at=STAMP)
    old = {"version": 1, "released_at": None, "payload": old_payload}
    assert b"WHAT WE KNOW" in sheet_mod.text_of(old) and b"[ ] One?" in sheet_mod.text_of(old)
