"""The case runtime: each step's definition of done, checked on hand-made
worlds (what the other cards hold). Pure functions, no database, no model.
Every record, value and name is invented."""
from __future__ import annotations

import case_worlds as W

from balm.lanes.case import runtime
from balm.lanes.case.runtime import DONE, IN_PROGRESS, NOT_STARTED


def status(out, n):
    return out["by"][n]["status"]


def needs(out, n):
    return W.texts(out["by"][n]["needs"])


def evidence(out, n):
    return W.texts(out["by"][n]["evidence"])


def stale(out, n):
    return " | ".join(out["by"][n]["stale"])


# ----------------------------------------------------------- an empty case
def test_a_new_case_has_nothing_started_and_says_what_to_do_first():
    out = W.evaluate()
    assert [s["status"] for s in out["steps"]] == [NOT_STARTED] * 9
    assert all(s["by"] == "balm" for s in out["steps"])
    assert out["current_step"] == 1
    assert out["next"]["step"] == 1 and "Add the records this case is about" in out["next"]["text"]
    assert out["offers"] == []
    assert out["standing"]["done"] == 0
    assert out["standing"]["headline"] == "Step 1 of 9: Add records."


# ------------------------------------------------------------ 1 gather
def test_gather_is_done_with_linked_records_and_no_missing_record_in_the_period():
    out = W.evaluate([W.lab(), W.visit()])
    assert status(out, 1) == DONE
    assert "2 records linked, dated September 8, 2026 to September 14, 2026" in evidence(out, 1)
    assert "Advocacy lists no missing record from September 8, 2026 on" in evidence(out, 1)


def test_gather_stays_open_while_advocacy_lists_a_missing_record_for_the_period():
    recs = [W.lab()]
    out = W.evaluate(recs, w=W.world(recs, gaps={"gaps": [W.gap()], "dismissed": [], "received": []}))
    assert status(out, 1) == IN_PROGRESS
    assert "Looks missing: Visit note and after-visit summary (Synthetic Clinic)" in needs(out, 1)
    assert out["by"][1]["needs"][0]["href"] == "/app/advocacy"


def test_gather_says_what_was_asked_for_and_when_the_answer_is_due():
    recs = [W.lab()]
    asked = W.gap(status="requested", sent_on="2026-09-20", due_on="2026-10-20")
    out = W.evaluate(recs, w=W.world(recs, gaps={"gaps": [asked], "dismissed": [], "received": []}))
    assert status(out, 1) == IN_PROGRESS
    assert ("Waiting for: Visit note and after-visit summary (Synthetic Clinic), asked for on "
            "September 20, 2026; an answer is due by October 20, 2026.") in needs(out, 1)


def test_a_gap_the_person_set_aside_or_received_no_longer_blocks_gather():
    recs = [W.lab()]
    gaps = {"gaps": [], "dismissed": [W.gap()], "received": [W.gap("lab:bbbbbbbb")]}
    out = W.evaluate(recs, w=W.world(recs, gaps=gaps))
    assert status(out, 1) == DONE
    assert "1 missing record set aside by you in Advocacy" in evidence(out, 1)
    assert "1 requested record received" in evidence(out, 1)


def test_a_gap_dated_before_the_case_period_is_not_this_cases_gap():
    recs = [W.lab()]  # the period starts on the lab's day, September 8
    old = W.gap(day="2026-03-01")
    out = W.evaluate(recs, w=W.world(recs, gaps={"gaps": [old], "dismissed": [], "received": []}))
    assert status(out, 1) == DONE
    # ... unless the person says the case starts earlier
    out = W.evaluate(recs, w=W.world(recs, gaps={"gaps": [old], "dismissed": [], "received": []}),
                     st=W.state(period_from="2026-01-01"))
    assert status(out, 1) == IN_PROGRESS
    assert out["period"] == {"from": "2026-01-01", "set_by": "you"}


def test_gather_when_advocacy_cannot_be_read_says_so_and_does_not_invent_a_gap():
    recs = [W.lab()]
    cards = {"labs": "ok", "advocacy": "unavailable"}
    out = W.evaluate(recs, w=W.world(recs, gaps=None, cards=cards))
    assert status(out, 1) == DONE
    assert "could not check for missing records just now" in evidence(out, 1)


def test_a_link_that_points_at_nothing_is_named_as_such():
    recs = [W.lab()]
    out = W.evaluate(recs, w=W.world(recs, lost=["imaging:gone1"]),
                     links=W.links_for(recs, lost=["imaging:gone1"]))
    assert status(out, 1) == IN_PROGRESS
    assert "A linked imaging study is no longer in BALM" in needs(out, 1)


# ------------------------------------------------------------- 2 plan
def test_plan_waits_for_the_persons_approval_then_is_done():
    recs = [W.lab(), W.visit()]
    out = W.evaluate(recs)
    assert status(out, 2) == IN_PROGRESS
    assert "Approve the plan: 2 records will be read for your question, “Is my sugar going up?”" in needs(out, 2)
    assert "Metabolic Panel (September 8, 2026): read by the lab reader" in evidence(out, 2)
    out = W.evaluate(recs, st=W.state(plan=W.approved(recs)))
    assert status(out, 2) == DONE
    assert "You approved reading 2 records on September 16, 2026" in evidence(out, 2)


def test_plan_goes_stale_when_a_record_is_added_taken_out_or_the_question_changes():
    recs = [W.lab(), W.visit()]
    plan = W.approved(recs)
    more = recs + [W.lab("r2", "2026-09-29")]
    out = W.evaluate(more, st=W.state(plan=plan))
    assert status(out, 2) == IN_PROGRESS
    assert stale(out, 2) == "1 record was added after you approved the plan."
    out = W.evaluate(recs[:1], st=W.state(plan=plan))
    assert stale(out, 2) == "1 record was taken out after you approved the plan."
    out = W.evaluate(recs, st=W.state(plan=plan, question="Is it still rising?"))
    assert stale(out, 2) == "The question changed after you approved the plan."


def test_a_swarm_review_or_a_library_reference_is_not_a_record_to_plan():
    recs = [W.lab()]
    links = W.links_for(recs) + [W.link("library:lib1", 6), W.link("swarm:sr_9", 7)]
    out = W.evaluate(recs, links=links, st=W.state(plan=W.approved(recs)))
    assert status(out, 2) == DONE


# ------------------------------------------------------------- 3 read
def test_read_is_done_when_every_lab_report_is_read_and_every_image_read_was_looked_at():
    out = W.evaluate([W.lab(), W.study(), W.visit()])
    assert status(out, 3) == DONE
    assert "3 of 3 linked records are read" in evidence(out, 3)


def test_an_image_read_not_marked_as_looked_at_keeps_read_open():
    out = W.evaluate([W.lab(), W.study(read_state="pending_review")])
    assert status(out, 3) == IN_PROGRESS
    assert "Chest radiograph (September 10, 2026) has an AI read you have not marked as looked at." in needs(out, 3)
    assert out["by"][3]["needs"][0]["href"] == "/app/imaging"
    assert "1 of 2 linked records are read" in evidence(out, 3)


def test_an_image_with_no_read_says_so_and_names_the_consent_when_it_is_off():
    recs = [W.study(read_state="none")]
    out = W.evaluate(recs)
    assert "has no AI read yet." in needs(out, 3)
    consents = dict(W.ALL_CONSENTS, ai_processing=False)
    out = W.evaluate(recs, w=W.world(recs, consents=consents))
    assert "starting one needs your OK: “Let the built-in AI help read my records”" in needs(out, 3)


def test_a_lab_report_read_only_in_part_or_still_being_read_keeps_read_open():
    out = W.evaluate([W.lab(status="needs_review")])
    assert status(out, 3) == IN_PROGRESS and "was read only in part; check it in Labs" in needs(out, 3)
    out = W.evaluate([W.lab(status="pending")])
    assert "is still being read" in needs(out, 3)


def test_a_document_kept_as_a_file_is_named_and_does_not_block_reading():
    out = W.evaluate([W.lab(), W.doc()])
    assert status(out, 3) == DONE
    assert "Clinic letter (September 2, 2026) is kept as a file; BALM has not read facts from it." in evidence(out, 3)
    # a document whose entries are in Records counts as read
    out = W.evaluate([W.doc(items=[("procedure", "Colonoscopy")])])
    assert "1 of 1 linked records are read" in evidence(out, 3)


def test_a_document_records_has_read_counts_and_one_still_being_read_keeps_read_open():
    out = W.evaluate([W.doc(doc_read="read")])
    assert status(out, 3) == DONE and "1 of 1 linked records are read" in evidence(out, 3)
    out = W.evaluate([W.doc(doc_read="reading")])
    assert status(out, 3) == IN_PROGRESS
    assert needs(out, 3) == "Clinic letter (September 2, 2026) is still being read."
    assert out["by"][3]["needs"][0]["href"] == "/app/records"
    # one Records could not open stays a file, and does not block
    out = W.evaluate([W.lab(), W.doc(doc_read="stored_only")])
    assert status(out, 3) == DONE and "is kept as a file" in evidence(out, 3)


# ------------------------------------------------------ 4 standardize
def test_standardize_lists_the_lab_values_waiting_for_the_persons_check():
    waiting = W.lab(facts=[W.fact("f1", needs_confirm=True), W.fact("f2", "Sodium", "140", flag="")])
    out = W.evaluate([waiting])
    assert status(out, 4) == IN_PROGRESS
    assert "1 lab value needs your check: Glucose 112 mg/dL (Metabolic Panel (September 8, 2026))." == needs(out, 4)
    assert out["by"][4]["needs"][0]["href"] == "/app/labs"


def test_standardize_is_done_once_the_value_is_confirmed():
    checked = W.lab(facts=[W.fact("f1", confirm_status="confirmed")])
    out = W.evaluate([checked])
    assert status(out, 4) == DONE
    assert "1 lab value confirmed or corrected by you" in evidence(out, 4)
    assert "No lab value in this case is waiting for your check" in evidence(out, 4)


def test_standardize_waits_for_the_entries_records_read_from_a_linked_document():
    out = W.evaluate([W.lab(), W.doc(doc_read="read", to_check=3)])
    assert status(out, 4) == IN_PROGRESS
    assert needs(out, 4) == "3 entries BALM read from Clinic letter (September 2, 2026) wait for your check in Records."
    assert out["by"][4]["needs"][0]["href"] == "/app/records"
    assert status(W.evaluate([W.lab(), W.doc(doc_read="read", to_check=0)]), 4) == DONE
    one = W.evaluate([W.doc(doc_read="read", to_check=1)])
    assert needs(one, 4) == "1 entry BALM read from Clinic letter (September 2, 2026) waits for your check in Records."


def test_standardize_with_no_lab_results_has_nothing_to_check():
    out = W.evaluate([W.visit()])
    assert status(out, 4) == DONE
    assert "This case links no lab results, so there is nothing to check." in evidence(out, 4)


# ---------------------------------------------------------- 5 observe
def test_observe_is_done_when_every_record_says_something_and_the_trend_analysis_is_current():
    out = W.evaluate([W.lab(), W.study(), W.visit()])
    assert status(out, 5) == DONE
    assert "3 of 3 linked records say something BALM can list, with 2 lab results" in evidence(out, 5)
    assert "The trend analysis in Insights is up to date." in evidence(out, 5)


def test_observe_wants_the_trend_analysis_run_and_rerun_when_values_change():
    recs = [W.lab()]
    out = W.evaluate(recs, w=W.world(recs, insights="never"))
    assert status(out, 5) == IN_PROGRESS
    assert "Run the trend analysis in Insights: it has not been run on your lab results." in needs(out, 5)
    out = W.evaluate(recs, w=W.world(recs, insights="stale"))
    assert "Run the trend analysis in Insights again: your records changed since the last one." in needs(out, 5)
    assert out["by"][5]["needs"][0]["href"] == "/app/insights"


def test_observe_does_not_ask_for_a_trend_analysis_when_no_lab_results_are_linked():
    recs = [W.visit()]
    out = W.evaluate(recs, w=W.world(recs, insights="never"))
    assert status(out, 5) == DONE


def test_observe_names_a_record_balm_cannot_say_anything_about():
    silent = W.study(read_state="none")
    out = W.evaluate([silent, W.visit(reason="", summary="")])
    assert status(out, 5) == IN_PROGRESS
    said = needs(out, 5)
    assert "BALM cannot say what Chest radiograph (September 10, 2026) shows yet: it has no read you looked at" in said
    assert "the visit has no reason or summary written" in said
    # the person's own note on a study is something BALM can list
    out = W.evaluate([W.study(read_state="none", notes=["The picture was taken standing."])])
    assert status(out, 5) == DONE


# --------------------------------------------------------- 6 research
def test_research_is_done_with_a_linked_library_reference():
    recs = [W.lab()]
    out = W.evaluate(recs, links=W.links_for(recs) + [W.link("library:lib1", 6)])
    assert status(out, 6) == DONE
    assert "1 Library reference linked to this case" in evidence(out, 6)


def test_research_is_done_when_the_released_review_found_papers_and_not_before_release():
    recs = [W.lab()]
    found = W.run(records=["labs:r1"], n_papers=3)
    out = W.evaluate(recs, runs=[found])
    assert status(out, 6) == DONE and "The review you released found 3 papers" in evidence(out, 6)
    held = W.run(status="held", records=["labs:r1"], n_papers=3)
    out = W.evaluate(recs, runs=[held])
    assert status(out, 6) == IN_PROGRESS
    assert "The review that is not released yet found 3 papers" in evidence(out, 6)


def test_research_not_started_points_at_the_library_and_names_the_consent_when_off():
    recs = [W.lab()]
    out = W.evaluate(recs)
    assert status(out, 6) == NOT_STARTED
    assert out["by"][6]["needs"][0]["href"] == "/app/library"
    out = W.evaluate(recs, w=W.world(recs, consents=dict(W.ALL_CONSENTS, literature=False)))
    assert "Searching needs your OK: “Search medical literature for my questions”" in needs(out, 6)


# ------------------------------------------------------------ 7 infer
def test_infer_follows_the_linked_review_from_running_to_held_to_released():
    recs = [W.lab(), W.visit()]
    refs = [r["ref"] for r in recs]
    assert status(W.evaluate(recs), 7) == NOT_STARTED
    out = W.evaluate(recs, runs=[W.run(status="running", records=refs)])
    assert status(out, 7) == IN_PROGRESS and "is still running" in needs(out, 7)
    out = W.evaluate(recs, runs=[W.run(status="held", records=refs)])
    assert status(out, 7) == IN_PROGRESS
    assert "is finished and held for you. Read it, then release it in the Swarm card." in needs(out, 7)
    assert out["by"][7]["needs"][0]["href"] == "/app/swarm"
    out = W.evaluate(recs, runs=[W.run(records=refs)])
    assert status(out, 7) == DONE
    assert "You released the review on September 20, 2026. It read 2 records." in evidence(out, 7)


def test_a_failed_or_discarded_review_does_not_count_and_a_new_one_is_offered():
    recs = [W.lab()]
    out = W.evaluate(recs, runs=[W.run(status="failed", records=["labs:r1"])])
    assert status(out, 7) == NOT_STARTED
    assert "The last review did not finish. Start a new one." in needs(out, 7)
    out = W.evaluate(recs, runs=[W.run(status="discarded", records=["labs:r1"])])
    assert status(out, 7) == NOT_STARTED and "did not finish" not in needs(out, 7)


def test_a_released_review_is_stale_when_a_record_was_not_part_of_it():
    old = [W.lab()]
    review = W.run(records=["labs:r1"])
    more = old + [W.lab("r2", "2026-09-29", added="2026-09-29T10:00:00+00:00")]
    out = W.evaluate(more, runs=[review])
    assert status(out, 7) == IN_PROGRESS
    assert stale(out, 7) == ("1 record in this case was not part of the review: "
                             "Metabolic Panel (September 29, 2026).")
    assert "Run the review again with the records as they are now." in needs(out, 7)


def test_a_released_review_is_stale_when_a_lab_value_was_confirmed_after_it():
    later = W.lab(facts=[W.fact("f1", confirm_status="corrected", updated="2026-09-25T10:00:00+00:00")])
    out = W.evaluate([later], runs=[W.run(records=["labs:r1"])])
    assert stale(out, 7) == "A lab value in Metabolic Panel (September 8, 2026) was confirmed or corrected after the review."
    # a value confirmed BEFORE the review was read by it
    before = W.lab(facts=[W.fact("f1", confirm_status="confirmed", updated="2026-09-19T10:00:00+00:00")])
    assert status(W.evaluate([before], runs=[W.run(records=["labs:r1"])]), 7) == DONE


def test_a_released_review_is_stale_when_an_image_read_was_looked_at_after_it():
    pictures = W.study()
    review = W.run(records=["imaging:s1"], not_read={"100": "not_reviewed"})
    out = W.evaluate([pictures], runs=[review])
    assert stale(out, 7) == ("You marked the AI read of Chest radiograph (September 10, 2026) as looked at "
                             "after the review, so the review did not use it.")
    # still not looked at: the review is as current as it can be
    out = W.evaluate([W.study(read_state="pending_review")], runs=[review])
    assert status(out, 7) == DONE


def test_a_released_review_is_stale_when_a_visit_note_changed_after_it():
    edited = W.visit(changed="2026-09-28T10:00:00+00:00")
    out = W.evaluate([edited], runs=[W.run(records=["visit:v1"])])
    assert stale(out, 7) == "Visit: Synthetic Clinic (September 14, 2026) changed after the review."


# ---------------------------------------------------------- 8 prepare
def _with_sheet(recs, *, questions=("Is it rising?",), released_at=None, runs=(), w_later=None, **kw):
    w = W.world(recs, runs=runs)
    links = W.links_for(recs, runs)
    st = kw.pop("st", W.state())
    sheet = W.sheet_row(W.CASE, W.steps(), links, [], st, w, questions=questions, released_at=released_at)
    return W.evaluate(recs, w=w_later or w, links=kw.pop("links", links), st=st, sheet=sheet,
                      released_at=released_at or "", runs=runs, **kw)


def test_prepare_offers_to_write_the_sheet_once_there_is_something_to_put_on_it():
    out = W.evaluate([W.lab()])
    assert status(out, 8) == NOT_STARTED
    assert "Build the doctor sheet. BALM writes it from this case; you add your questions." in needs(out, 8)
    assert status(W.evaluate(), 8) == NOT_STARTED and "Nothing to put on a sheet" in needs(W.evaluate(), 8)


def test_prepare_needs_a_question_then_a_release_then_is_done():
    recs = [W.lab()]
    out = _with_sheet(recs, questions=())
    assert status(out, 8) == IN_PROGRESS
    assert needs(out, 8) == "Add at least one question for the doctor to the sheet."
    out = _with_sheet(recs)
    assert needs(out, 8) == "Release the sheet when you are ready to share it."
    assert "1 question for the doctor on it" in evidence(out, 8)
    out = _with_sheet(recs, released_at="2026-09-21T10:00:00+00:00")
    assert status(out, 8) == DONE
    assert "Sheet version 1, released on September 21, 2026." in evidence(out, 8)


def test_prepare_is_stale_when_the_case_changed_after_the_sheet_was_written():
    recs = [W.lab()]
    more = recs + [W.lab("r2", "2026-09-29")]
    out = _with_sheet(recs, released_at="2026-09-21T10:00:00+00:00",
                      w_later=W.world(more), links=W.links_for(more))
    assert status(out, 8) == IN_PROGRESS
    assert stale(out, 8) == "1 record was added to the case: Metabolic Panel (September 29, 2026)."
    assert "Refresh the sheet so it shows the case as it is now." in needs(out, 8)


def test_a_sheet_typed_by_hand_before_the_runtime_is_out_of_date():
    recs = [W.lab()]
    typed = {"id": "old", "case_id": W.CASE["id"], "version": 1, "released_at": None,
             "created": "2026-09-01T10:00:00+00:00",
             "payload": {"title": "T", "questions": ["A question?"], "cited": [], "uncited": []}}
    out = W.evaluate(recs, sheet=typed)
    assert status(out, 8) == IN_PROGRESS
    assert stale(out, 8) == "This sheet was typed by hand, before BALM could write it from your records."


# ------------------------------------------------------------ 9 watch
def _complete(recs, **kw):
    """A case with every step done: plan approved, review and sheet released."""
    refs = [r["ref"] for r in recs]
    review = W.run(records=refs, n_papers=2)
    st = W.state(plan=W.approved(recs))
    return dict(recs=recs, runs=[review], st=st, released_at="2026-09-21T10:00:00+00:00", **kw)


def test_watch_is_done_while_every_step_is_done_and_nothing_changed():
    kw = _complete([W.lab(), W.visit()])
    out = _with_sheet(kw["recs"], released_at=kw["released_at"], runs=kw["runs"], st=kw["st"])
    assert [s["status"] for s in out["steps"]] == [DONE] * 9
    assert "Nothing has changed since the sheet you released on September 21, 2026." in evidence(out, 9)
    assert out["standing"] == {"headline": "This case is up to date.", "done": 9,
                               "detail": "All nine steps are done and your doctor sheet (version 1) is released."}
    assert out["next"] is None and out["offers"] == [] and out["changes"] == []


def test_watch_does_not_start_before_a_sheet_was_released():
    out = W.evaluate([W.lab()])
    assert status(out, 9) == NOT_STARTED
    assert "Watching starts once your doctor sheet is released." in needs(out, 9)


def test_new_data_marks_only_the_affected_steps_stale_and_says_why():
    recs = [W.lab(), W.visit()]
    kw = _complete(recs)
    arrived = W.lab("r9", "2026-09-30", added="2026-09-30T08:00:00+00:00")
    later = W.world(recs, runs=kw["runs"], others=[arrived])
    out = _with_sheet(recs, released_at=kw["released_at"], runs=kw["runs"], st=kw["st"], w_later=later)
    assert {n: bool(out["by"][n]["stale"]) for n in range(1, 10)} == {
        1: True, 2: False, 3: False, 4: False, 5: False, 6: False, 7: False, 8: False, 9: True}
    assert status(out, 1) == IN_PROGRESS and status(out, 9) == IN_PROGRESS
    assert [status(out, n) for n in (2, 3, 4, 5, 6, 7, 8)] == [DONE] * 7
    assert "1 new record from this case's period is not in the case yet: Metabolic Panel (September 30, 2026)." in stale(out, 1)
    assert "Since the sheet you released on September 21, 2026" in needs(out, 9)
    assert out["standing"]["headline"] == "Something changed in this case."
    assert out["changes"] == [{"text": "New in BALM, not in this case yet: Metabolic Panel (September 30, 2026).",
                               "at": "2026-09-30T08:00:00+00:00", "steps": [1]}]
    assert [o["kind"] for o in out["offers"]] == ["add_records"]
    assert out["offers"][0]["title"] == "1 new lab report since this case was last reviewed: add it to the case?"
    assert out["offers"][0]["action"] == {"type": "add_records", "refs": ["labs:r9"]}
    assert out["next"]["offer"] == out["offers"][0]["id"]


def test_once_the_new_record_is_in_the_case_exactly_the_steps_it_touches_are_stale():
    recs = [W.lab(), W.visit()]
    kw = _complete(recs)
    arrived = W.lab("r9", "2026-09-30", added="2026-09-30T08:00:00+00:00",
                    facts=[W.fact("f9", needs_confirm=True, updated="2026-09-30T08:00:00+00:00")])
    more = recs + [arrived]
    links = W.links_for(recs, kw["runs"]) + [W.link("labs:r9", created="2026-10-01T09:00:00+00:00")]
    later = W.world(more, runs=kw["runs"], insights="stale")
    w0 = W.world(recs, runs=kw["runs"])
    sheet = W.sheet_row(W.CASE, W.steps(), W.links_for(recs, kw["runs"]), [], kw["st"], w0,
                        released_at=kw["released_at"])
    out = W.evaluate(more, w=later, links=links, st=kw["st"], sheet=sheet, released_at=kw["released_at"])
    assert {n: bool(out["by"][n]["stale"]) for n in range(1, 10)} == {
        1: False, 2: True, 3: False, 4: True, 5: True, 6: False, 7: True, 8: True, 9: True}
    assert status(out, 1) == DONE and status(out, 3) == DONE and status(out, 6) == DONE
    assert "has values to check that came in after your last sheet" in stale(out, 4)
    assert "Your lab values changed after the last trend analysis." in stale(out, 5)
    assert [o["kind"] for o in out["offers"]] == ["approve_plan", "start_review", "refresh_sheet"]
    assert out["offers"][0]["title"] == "The reading plan changed: approve it again?"
    assert out["offers"][1]["title"] == "Re-run the review with the records as they are now?"
    assert out["offers"][2]["title"] == "The sheet is out of date: refresh it?"
    assert "Your questions and the lines you edited are kept." in out["offers"][2]["body"]
    assert sorted({n for c in out["changes"] for n in c["steps"]}) == [2, 4, 5, 7, 8]


def test_the_offer_says_what_kind_of_record_arrived():
    recs = [W.lab()]
    labs = [W.lab(f"n{i}", "2026-09-30", added="2026-09-30T08:00:00+00:00") for i in range(3)]
    title = W.evaluate(recs, w=W.world(recs, others=labs))["offers"][0]["title"]
    assert title == "3 new lab reports since this case was last reviewed: add them to the case?"
    mixed = labs[:1] + [W.visit("v9", "2026-09-30", added="2026-09-30T08:00:00+00:00")]
    title = W.evaluate(recs, w=W.world(recs, others=mixed))["offers"][0]["title"]
    assert title == "2 new records since this case was last reviewed: add them to the case?"
    assert runtime.new_words([W.study()]) == "1 new imaging study"


def test_an_old_record_or_one_the_person_set_aside_is_not_new_data():
    recs = [W.lab()]
    before_case = W.lab("r0", "2026-09-20", added="2026-08-01T08:00:00+00:00")   # in BALM before the case
    before_period = W.lab("r3", "2026-02-01", added="2026-09-30T08:00:00+00:00")  # an old result, added now
    aside = W.lab("r4", "2026-09-30", added="2026-09-30T08:00:00+00:00")
    out = W.evaluate(recs, w=W.world(recs, others=[before_case, before_period, aside]),
                     st=W.state(ignored=["labs:r4"]))
    assert out["records"]["new"] == []
    assert [r["ref"] for r in out["records"]["others"]] == ["labs:r0", "labs:r3"]
    assert status(out, 1) == DONE
    # dealt with once, a record is not "new" again
    fresh = W.lab("r5", "2026-09-30", added="2026-09-30T08:00:00+00:00")
    out = W.evaluate(recs, w=W.world(recs, others=[fresh]), st=W.state(reviewed_at="2026-10-01T00:00:00+00:00"))
    assert out["records"]["new"] == []


# ----------------------------------------------------------- overrides
def test_a_step_the_person_marked_is_theirs_and_shows_what_balm_sees_beside_it():
    recs = [W.lab()]
    out = W.evaluate(recs, step_rows=W.steps({6: "done", 3: "needs", 4: "todo"}))
    six = out["by"][6]
    assert (six["status"], six["by"], six["marked"]) == (DONE, "you", "done")
    assert six["balm"]["status"] == NOT_STARTED and six["needs"] == [] and six["stale"] == []
    three = out["by"][3]
    assert (three["status"], three["by"], three["waiting_on_you"]) == (IN_PROGRESS, "you", True)
    assert three["balm"]["status"] == DONE, "BALM's own finding is still shown"
    four = out["by"][4]
    assert (four["status"], four["by"], four["balm"]["status"]) == (NOT_STARTED, "you", DONE)
    assert out["by"][1]["by"] == "balm"


def test_a_mark_from_before_the_runtime_counts_as_the_persons():
    rows = W.steps()
    rows[1] = {"n": 2, "state": "done", "note": "", "updated": W.OPENED}   # no "manual" key: an old row
    out = W.evaluate([W.lab()], step_rows=rows)
    assert (out["by"][2]["status"], out["by"][2]["by"]) == (DONE, "you")


def test_the_next_thing_for_a_step_the_person_is_moving_is_theirs_to_finish():
    out = W.evaluate([W.lab()], step_rows=W.steps({1: "active"}))
    assert out["current_step"] == 1
    assert out["next"]["text"].startswith("You are moving this step yourself.")
    assert out["next"]["offer"] is None


def test_no_offer_is_made_for_a_step_the_person_marked():
    recs = [W.lab()]
    out = W.evaluate(recs, step_rows=W.steps({2: "done", 7: "done"}))
    assert [o["kind"] for o in out["offers"]] == ["refresh_sheet"]


# -------------------------------------------------------------- offers
def test_the_plan_offer_names_exactly_what_would_be_approved():
    recs = [W.lab(), W.visit()]
    offer = next(o for o in W.evaluate(recs)["offers"] if o["kind"] == "approve_plan")
    assert offer["title"] == "Approve the reading plan?"
    assert offer["action"] == {"type": "approve_plan", "refs": ["labs:r1", "visit:v1"],
                               "question": "Is my sugar going up?"}
    assert offer["ready"] is True and offer["consents"] == []


def test_the_review_offer_carries_the_swarm_cards_own_inputs_and_its_consents():
    recs = [W.lab(), W.visit()]
    offer = next(o for o in W.evaluate(recs)["offers"] if o["kind"] == "start_review")
    assert offer["action"]["question"] == "Is my sugar going up?"
    assert sorted(offer["action"]["records"]) == ["40", "41"]
    assert [(c["scope"], c["allowed"]) for c in offer["consents"]] == [("swarm", True), ("ai_processing", True)]
    assert offer["ready"] is True
    assert "held until you release it" in offer["body"]


def test_an_offer_that_needs_a_consent_the_person_has_not_given_is_not_ready():
    recs = [W.lab()]
    w = W.world(recs, consents=dict(W.ALL_CONSENTS, swarm=False))
    offer = next(o for o in W.evaluate(recs, w=w)["offers"] if o["kind"] == "start_review")
    assert offer["ready"] is False
    assert [(c["scope"], c["name"], c["allowed"]) for c in offer["consents"]] == [
        ("swarm", "Run a Swarm review of my records", False),
        ("ai_processing", "Let the built-in AI help read my records", True)]


def test_a_review_reads_at_most_twenty_records_and_says_which_it_leaves_out():
    recs = [W.lab(f"r{i:02d}", f"2026-09-{i + 1:02d}") for i in range(22)]
    offer = next(o for o in W.evaluate(recs)["offers"] if o["kind"] == "start_review")
    assert len(offer["action"]["records"]) == 20 and offer["action"]["over"] == 2
    assert "One review reads at most 20 records, so the 2 oldest are left out." in offer["body"]
    # a record with no timeline event cannot be handed to the Swarm card
    recs = [W.lab()]
    offer = next(o for o in W.evaluate(recs, w=W.world(recs, events=False))["offers"]
                 if o["kind"] == "refresh_sheet")
    assert offer  # the sheet can still be written
    assert not [o for o in W.evaluate(recs, w=W.world(recs, events=False))["offers"]
                if o["kind"] == "start_review"]


def test_a_short_title_becomes_a_question_the_swarm_card_accepts():
    case = dict(W.CASE, title="Knee")
    offer = next(o for o in W.evaluate([W.lab()], case=case)["offers"] if o["kind"] == "start_review")
    assert offer["action"]["question"] == "What do the records in this case show about: Knee?"


def test_a_halted_or_closed_case_is_shown_as_it_stands_and_offered_nothing():
    for st, headline in (("halted", "This case is halted."), ("closed", "This case is closed.")):
        out = W.evaluate([W.lab()], case=dict(W.CASE, status=st))
        assert out["offers"] == [] and out["next"] is None
        assert out["standing"]["headline"] == headline
        assert len(out["steps"]) == 9


def test_an_offer_the_person_put_aside_is_marked_and_its_id_follows_its_content():
    recs = [W.lab()]
    first = W.evaluate(recs)["offers"][0]
    out = W.evaluate(recs, st=W.state(dismissed={first["id"]: "2026-10-01T00:00:00+00:00"}))
    assert out["offers"][0]["set_aside"] is True
    more = recs + [W.visit()]
    again = W.evaluate(more, st=W.state(dismissed={first["id"]: "2026-10-01T00:00:00+00:00"}))["offers"][0]
    assert again["id"] != first["id"] and again["set_aside"] is False


# -------------------------------------------------------------- shapes
def test_every_step_says_where_its_work_is_done():
    out = W.evaluate([W.lab()])
    assert [w["href"] for w in out["by"][1]["where"]] == ["/app/records", "/app/imaging", "/app/labs", "/app/advocacy"]
    assert [w["href"] for w in out["by"][7]["where"]] == ["/app/swarm"]
    assert out["by"][8]["where"] == [] and out["by"][2]["where"] == []


def test_evaluate_does_not_change_what_it_is_given():
    import copy
    recs = [W.lab(), W.study()]
    w, links, st, rows = W.world(recs), W.links_for(recs), W.state(), W.steps({3: "done"})
    before = copy.deepcopy((w, links, st, rows))
    runtime.evaluate(W.CASE, rows, links, [], None, st, w)
    assert (w, links, st, rows) == before


def test_plain_words_helpers():
    assert runtime.plain_day("2026-09-08T10:00:00+00:00") == "September 8, 2026"
    assert runtime.plain_day("") == "" and runtime.plain_day("not a date") == ""
    assert runtime.count(1, "record") == "1 record" and runtime.count(3, "record") == "3 records"
    assert runtime.listed(["a", "b", "c", "d", "e", "f"]) == "a; b; c; d; and 2 more"
