#!/usr/bin/env python
"""Mutation kit for the SWARM lane's security-relevant guards (CONTRACT §11).

Each mutant patches ONE guard in a private cp -R copy of balm/ + the swarm
tests (never in place), runs the tests that exercise the guard against the
copy, and expects the suite to FAIL (mutant killed). Run:

    .venv/bin/python tests/lanes/swarm/mutants.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
# keep the scratch copies OUTSIDE the copied tree (and inside this lane's tmp)
WORK = ROOT / "tmp" / "V-SWARM" / "mutants-work"

VENV_PY = ROOT / ".venv" / "bin" / "python"

# (name, guard, relative file, old, new, pytest node ids)
MUTANTS = [
    (
        "citation-guard",
        "uncited-claim drop",
        "balm/lanes/swarm/engine/claims.py",
        "        if not claim.cites:\n"
        "            res.dropped_uncited += 1\n"
        "            continue",
        "        if not claim.cites:\n"
        "            pass  # MUTANT: uncited claims slip through",
        ["tests/lanes/swarm/test_swarm_claims.py::test_guard_drops_uncited_claim_and_counts_it",
         "tests/lanes/swarm/test_swarm_api.py::test_citation_guard_counts_asserted"],
    ),
    (
        "foreign-cite-guard",
        "foreign record cite drop",
        "balm/lanes/swarm/engine/claims.py",
        "                if rid in included:",
        "                if True:  # MUTANT: foreign record cites accepted",
        ["tests/lanes/swarm/test_swarm_claims.py::test_guard_drops_claim_whose_cites_are_all_foreign",
         "tests/lanes/swarm/test_swarm_api.py::test_citation_guard_counts_asserted"],
    ),
    (
        "pmid-corpus-guard",
        "pmid-within-hits check",
        "balm/lanes/swarm/engine/claims.py",
        "                if pmids is None or m.group(1) in pmids:",
        "                if True:  # MUTANT: any pmid accepted",
        ["tests/lanes/swarm/test_swarm_claims.py::test_guard_pmid_outside_allowed_hits_is_dropped",
         "tests/lanes/swarm/test_swarm_run.py::test_pmid_cites_restricted_to_lit_hits"],
    ),
    (
        "release-gate",
        "held-until-release export gate",
        "balm/lanes/swarm/routes.py",
        '    if run["status"] == "held":\n'
        '        raise ApiError("run_held", 409,',
        '    if run["status"] == "never_held":  # MUTANT\n'
        '        raise ApiError("run_held", 409,',
        ["tests/lanes/swarm/test_swarm_api.py::test_export_held_is_refused"],
    ),
    (
        "ownership",
        "run ownership (404 not 403)",
        "balm/lanes/swarm/engine/store.py",
        '    con = db.get_db()\n'
        '    row = con.execute(\n'
        '        "SELECT * FROM swarm_runs WHERE id=? AND user_id=?", (run_id, user_id)\n'
        '    ).fetchone()\n'
        '    if row is None:\n'
        '        raise RunNotFound(run_id)\n'
        '    try:',
        '    con = db.get_db()\n'
        '    row = con.execute(\n'
        '        "SELECT * FROM swarm_runs WHERE id=?", (run_id,)  # MUTANT\n'
        '    ).fetchone()\n'
        '    if row is None:\n'
        '        raise RunNotFound(run_id)\n'
        '    try:',
        ["tests/lanes/swarm/test_swarm_api.py::test_wrong_user_isolation_404"],
    ),
    (
        "consent",
        "swarm + ai_processing consent",
        "balm/lanes/swarm/routes.py",
        '    rc.consent.require("swarm")\n'
        '    rc.consent.require("ai_processing")',
        "    pass  # MUTANT: consent checks removed",
        ["tests/lanes/swarm/test_swarm_api.py::test_create_requires_swarm_consent",
         "tests/lanes/swarm/test_swarm_api.py::test_create_requires_ai_processing_consent"],
    ),
    (
        "score-math",
        "disagreement score",
        "balm/lanes/swarm/engine/grouping.py",
        "    return round(dissent / (support + dissent), 3)",
        "    return round(support / (support + dissent), 3)  # MUTANT",
        ["tests/lanes/swarm/test_swarm_grouping.py::test_disagreement_score_hand_checked",
         "tests/lanes/swarm/test_swarm_grouping.py::test_disagreement_score_one_sided_is_zero",
         "tests/lanes/swarm/test_swarm_api.py::test_disagreement_score_hand_checked"],
    ),
    # ---- ERRATA E26: the guards of the deliberating swarm
    (
        "quote-check",
        "quoted words are in the record",
        "balm/lanes/swarm/engine/deliberation.py",
        "    if any(_window_has(need, hay, width) for hay in sources):\n"
        "        return \"found\"",
        "    if True:  # MUTANT: every quote counts as found\n"
        "        return \"found\"",
        ["tests/lanes/swarm/test_swarm_run.py::test_a_quote_is_looked_for_in_the_record_it_is_said_to_come_from"],
    ),
    (
        "medicine-rule",
        "no instruction about a medicine",
        "balm/lanes/swarm/engine/deliberation.py",
        "        if sentence and is_directive(sentence, medicines):",
        "        if False:  # MUTANT: instructions stay in the answer",
        ["tests/lanes/swarm/test_swarm_run.py::test_the_answer_never_tells_the_person_what_to_take_or_stop_and_always_says_when_to_seek_care"],
    ),
    (
        "seek-care",
        "the answer says when to seek care",
        "balm/lanes/swarm/engine/run.py",
        "        if seek_care not in body:\n"
        "            body += \" When to seek care: \" + seek_care",
        "        if False:  # MUTANT: no seek-care sentence\n"
        "            body += \" When to seek care: \" + seek_care",
        ["tests/lanes/swarm/test_swarm_run.py::test_the_answer_never_tells_the_person_what_to_take_or_stop_and_always_says_when_to_seek_care"],
    ),
    (
        "warning-sign-floor",
        "a checked warning sign sets the latest time",
        "balm/lanes/swarm/engine/run.py",
        "        if floor and (not urgency or delib.URGENCY.index(floor[\"urgency\"]) < delib.URGENCY.index(urgency)):",
        "        if False:  # MUTANT: the write-up's later time stands",
        ["tests/lanes/swarm/test_swarm_run.py::test_a_checked_warning_sign_tied_to_an_open_explanation_sets_the_latest_time_to_be_seen"],
    ),
    (
        "differing-write-ups",
        "write-ups that differ are said to differ",
        "balm/lanes/swarm/engine/run.py",
        "        if differ and not _STATES_A_DIFFERENCE.search(text):\n"
        "            body += (\" The independent write-ups of this review did not all agree on \"",
        "        if False:  # MUTANT: the difference is not stated\n"
        "            body += (\" The independent write-ups of this review did not all agree on \"",
        ["tests/lanes/swarm/test_swarm_run.py::test_write_ups_that_differ_are_both_shown_and_most_of_them_give_the_time"],
    ),
    (
        "gate-limit",
        "calls in flight per model backend",
        "balm/lanes/swarm/engine/limits.py",
        "            while self.in_flight >= max(1, limit):",
        "            while False:  # MUTANT: no limit on calls in flight",
        ["tests/lanes/swarm/test_swarm_run.py::test_calls_of_one_round_run_together_within_the_limit_of_each_backend",
         "tests/lanes/swarm/test_swarm_run.py::test_the_gate_limit_is_shared_by_runs_that_go_at_the_same_time"],
    ),
    (
        "run-token-cap",
        "the run's token cap",
        "balm/lanes/swarm/engine/run.py",
        "            over = self.spent > self.limits.run_tokens",
        "            over = False  # MUTANT: no cap",
        ["tests/lanes/swarm/test_swarm_run.py::test_a_run_stopped_by_its_token_cap_waits_for_the_calls_in_flight_and_starts_no_more"],
    ),
    (
        "issues-open-first",
        "the first table only opens issues",
        "balm/lanes/swarm/engine/deliberation.py",
        "        status = status if status in ISSUE_STATUS and may_close else \"open\"",
        "        status = status if status in ISSUE_STATUS else \"open\"  # MUTANT",
        ["tests/lanes/swarm/test_swarm_run.py::test_the_first_table_can_only_open_issues_the_seats_settle_them"],
    ),
    (
        "whole-documents",
        "seats read documents whole",
        "balm/lanes/swarm/engine/run.py",
        "    return LaneContentSource(lanes, factory, WHOLE, SWARM_NOT_RECORDS, strict=True)",
        "    return LaneContentSource(lanes, factory, None, SWARM_NOT_RECORDS, strict=True)  # MUTANT: cut at 4,000 characters again",
        ["tests/lanes/swarm/test_swarm_content.py::test_the_job_gives_the_seats_the_whole_document_through_the_lanes_own_export"],
    ),
    (
        "table-keeps-rows",
        "a table update never loses a row's fields",
        "balm/lanes/swarm/engine/deliberation.py",
        "            fields = [k for k in ROW_FIELDS if k in item and row.get(k) != new[k]]",
        "            fields = [k for k in ROW_FIELDS if row.get(k) != new[k]]  # MUTANT: unsent fields are emptied",
        ["tests/lanes/swarm/test_swarm_run.py::test_table_update_keeps_rows_it_was_not_sent_and_names_what_changed",
         "tests/lanes/swarm/test_swarm_run.py::test_the_table_is_built_then_updated_and_the_issue_is_settled"],
    ),
    (
        "even-split-earlier",
        "an even split between write-ups gives the earlier time",
        "balm/lanes/swarm/engine/deliberation.py",
        "    return most_urgent([v for v, n in top if n == top[0][1]]), \"tie\"",
        "    return top[-1][0], \"tie\"  # MUTANT: an even split gives the later time",
        ["tests/lanes/swarm/test_swarm_run.py::test_how_soon_is_settled_from_write_ups_that_differ"],
    ),
    (
        "question-closed-in-code",
        "a question is closed only by an answer that survives the guard",
        "balm/lanes/swarm/engine/run.py",
        "                    if got and got[0].quote_check != \"not_found\":",
        "                    if True:  # MUTANT: the model's word that it answered is enough",
        ["tests/lanes/swarm/test_swarm_synergy.py::test_a_question_is_put_to_its_seat_and_closed_only_by_an_answer_that_survives_the_guard",
         "tests/lanes/swarm/test_swarm_synergy.py::test_an_answer_whose_quoted_words_are_not_in_the_record_does_not_close_the_question"],
    ),
    (
        "unknown-seat-dropped",
        "a question to a seat that does not exist is dropped and counted",
        "balm/lanes/swarm/engine/deliberation.py",
        "        elif to not in known:\n            drop(\"unknown_seat\")",
        "        elif False:  # MUTANT: an unknown name is not told apart\n            drop(\"unknown_seat\")",
        ["tests/lanes/swarm/test_swarm_synergy.py::test_the_ledger_takes_two_questions_a_turn_and_drops_the_rest_by_reason_without_rerouting"],
    ),
    (
        "no-default-winner",
        "an unreadable comparison has no winner",
        "balm/lanes/swarm/engine/tournament.py",
        "    if prefer is None:\n        return None",
        "    if prefer is None:\n        prefer = \"A\"  # MUTANT: the first candidate wins by default",
        ["tests/lanes/swarm/test_swarm_synergy.py::test_a_verdict_is_read_strictly_and_there_is_no_default_winner",
         "tests/lanes/swarm/test_swarm_synergy.py::test_a_reply_that_cannot_be_read_is_asked_for_once_more_and_then_counts_as_no_verdict"],
    ),
    (
        "order-dependent-tie",
        "a pair that changes with the order shown is a tie",
        "balm/lanes/swarm/engine/tournament.py",
        "            if len(stated) == 2 and stated[0] != stated[1]:",
        "            if False:  # MUTANT: whichever was shown first keeps its wins",
        ["tests/lanes/swarm/test_swarm_synergy.py::test_the_tally_counts_wins_ties_pairs_that_changed_with_the_order_and_missing_verdicts"],
    ),
    (
        "did-not-report",
        "a seat with no readable reply did not report",
        "balm/lanes/swarm/engine/run.py",
        "            if not readable:",
        "            if False:  # MUTANT: an error page counts as a reader that had nothing to say",
        ["tests/lanes/swarm/test_swarm_synergy.py::test_a_seat_with_no_usable_reply_did_not_report_and_nothing_is_written_for_it"],
    ),
    (
        "not-a-record",
        "an entry that is not a record is neither offered nor read",
        "balm/lanes/swarm/engine/sources.py",
        "            if card in self.not_records:",
        "            if False:  # MUTANT: an account event and an earlier AI review are read like records",
        ["tests/lanes/swarm/test_swarm_picker.py::test_the_picker_and_the_run_agree_on_one_entry_of_each_kind",
         "tests/lanes/swarm/test_swarm_picker.py::test_a_mixed_selection_runs_and_the_sheet_names_the_entry_that_was_not_read_and_why"],
    ),
    (
        "filing-details-are-not-content",
        "a record with nothing a reviewer can read is not counted as content",
        "balm/lanes/swarm/engine/sources.py",
        "                    if not readable:\n                        why_not = _why_no_content(r, matched)",
        "                    if False:  # MUTANT: a file name and a date count as content\n"
        "                        why_not = _why_no_content(r, matched)",
        ["tests/lanes/swarm/test_swarm_picker.py::test_a_stored_document_is_content_only_through_the_text_read_out_of_it",
         "tests/lanes/swarm/test_swarm_picker.py::test_the_first_real_review_again_an_unread_document_is_not_offered_not_counted_and_named_near_the_top"],
    ),
    (
        "same-item-only",
        "only the same stored item is cross-referenced between records",
        "balm/lanes/swarm/engine/sources.py",
        "        key = (own, text) if own else None",
        "        key = (\"\", text)  # MUTANT: any two lines that read alike are cross-referenced",
        ["tests/lanes/swarm/test_swarm_picker.py::test_two_studies_each_with_an_unreviewed_ai_read_carry_their_own_line_and_no_cross_reference"],
    ),
    (
        "existence-is-not-evidence",
        "an entry that only exists is not counted as content",
        "balm/lanes/swarm/engine/run.py",
        "\"with_content\": len(self.blocks) - len(known),",
        "\"with_content\": len(self.blocks),  # MUTANT: a study with no reading counts as read",
        ["tests/lanes/swarm/test_swarm_picker.py::test_studies_with_no_reading_are_offered_with_a_note_and_the_review_knows_they_were_done"],
    ),
    (
        "study-exists-is-told",
        "a study with no reading still reaches the reviewers as a fact",
        "balm/lanes/swarm/engine/sources.py",
        "                        if known:  # it exists, and that is worth a reviewer's knowing: never content",
        "                        if False:  # MUTANT: the reviewers are not told the study exists",
        ["tests/lanes/swarm/test_swarm_picker.py::test_studies_with_no_reading_are_offered_with_a_note_and_the_review_knows_they_were_done",
         "tests/lanes/swarm/test_swarm_picker.py::test_filing_details_never_count_for_any_card"],
    ),
    (
        "difference-said-once",
        "a difference the write-up states is not stated again",
        "balm/lanes/swarm/engine/run.py",
        "        if differ and not _STATES_A_DIFFERENCE.search(text):",
        "        if differ:  # MUTANT: the same difference is said twice",
        ["tests/lanes/swarm/test_swarm_run.py::test_a_difference_the_final_write_up_states_is_not_stated_again"],
    ),
    (
        "read-in-part-said",
        "a record too long to read whole says so",
        "balm/lanes/swarm/engine/sources.py",
        "        if len(fit) < len(texts):\n            shown = fit",
        "        if False:  # MUTANT: the cut is silent again\n            shown = fit",
        ["tests/lanes/swarm/test_swarm_content.py::test_a_record_longer_than_one_review_reads_ends_on_a_whole_part_and_says_what_was_not_read",
         "tests/lanes/swarm/test_swarm_content.py::test_a_record_read_in_part_is_named_to_the_seats_the_referee_and_the_run"],
    ),
    (
        "reviewed-read-apart",
        "a reviewed AI read is not mixed with the others",
        "balm/lanes/swarm/engine/sources.py",
        "    latest, n_reviewed, n_unreviewed = _reads_apart(matched) if limits.reads_apart else (None, 0, 0)\n"
        "    if latest is not None:",
        "    latest, n_reviewed, n_unreviewed = (None, 0, 0)  # MUTANT: the reads are mixed again\n"
        "    if latest is not None:",
        ["tests/lanes/swarm/test_swarm_reviewed_read.py::test_the_reviewed_read_has_its_own_heading_and_the_others_are_one_separate_line_after_it",
         "tests/lanes/swarm/test_swarm_reviewed_read.py::test_a_review_over_a_study_with_one_reviewed_and_six_unreviewed_reads_never_calls_the_reviewed_read_unreviewed"],
    ),
    (
        "reviewed-read-latest",
        "of several reviewed reads the latest is shown",
        "balm/lanes/swarm/engine/sources.py",
        '    latest = max(reviewed, key=lambda d: (str(d.get("reviewed_at") or ""), str(d.get("created") or "")))',
        "    latest = reviewed[-1]  # MUTANT: whichever comes last",
        ["tests/lanes/swarm/test_swarm_reviewed_read.py::test_of_several_reviewed_reads_the_latest_is_presented_and_the_others_are_counted"],
    ),
    (
        "reviewed-read-weighed",
        "the referee is told how to weigh a reviewed AI read",
        "balm/lanes/swarm/engine/run.py",
        "        if accepted:\n            lines.append(accepted + REVIEWED_READ_REFEREE)",
        "        if False:  # MUTANT: the referee is not told\n            lines.append(accepted + REVIEWED_READ_REFEREE)",
        ["tests/lanes/swarm/test_swarm_reviewed_read.py::test_what_the_reviewers_and_the_referee_are_told_of_a_reviewed_read",
         "tests/lanes/swarm/test_swarm_reviewed_read.py::test_a_review_over_a_study_with_one_reviewed_and_six_unreviewed_reads_never_calls_the_reviewed_read_unreviewed"],
    ),
    (
        "reviewed-read-said",
        "the answer says it rests on an AI read the person reviewed",
        "balm/lanes/swarm/engine/run.py",
        '        if accepted:\n            body += " " + accepted',
        '        if False:  # MUTANT: the answer does not say so\n            body += " " + accepted',
        ["tests/lanes/swarm/test_swarm_reviewed_read.py::test_a_review_over_a_study_with_one_reviewed_and_six_unreviewed_reads_never_calls_the_reviewed_read_unreviewed"],
    ),
    (
        "not-offered-all-listed",
        "every entry that is not offered is in a group",
        "balm/lanes/swarm/routes.py",
        "        why = missing.get(str(e[\"id\"]))\n        if why:",
        "        why = missing.get(str(e[\"id\"]))\n        if why in ACTIONABLE_REASONS:  # MUTANT: the rest vanish again",
        ["tests/lanes/swarm/test_swarm_picker.py::test_every_entry_that_is_not_offered_is_in_a_group_with_its_reason_and_the_counts_add_up",
         "tests/lanes/swarm/test_swarm_picker.py::test_an_account_like_the_stages_has_nothing_to_act_on_and_still_every_entry_is_named"],
    ),
    (
        "claim-numbers-in-words",
        "no list of claim numbers on the sheet",
        "balm/lanes/swarm/engine/sheet.py",
        "    return _CLAIM_BARE.sub(bare, _CLAIM_BRACKET.sub(bracket, text))\n",
        "    return text  # MUTANT: the numbers that carry the word stay\n",
        ["tests/lanes/swarm/test_swarm_sheet.py::test_a_list_of_claim_numbers_is_put_in_words_by_what_it_points_to",
         "tests/lanes/swarm/test_swarm_sheet.py::test_no_list_of_claim_numbers_reaches_either_sheet"],
    ),
    (
        "sheet-zone",
        "the sheet is dated by the zone of the request",
        "balm/lanes/swarm/routes.py",
        "        return raw(sheet_mod.build_sheet_html(run, rc.tz).encode(\"utf-8\"),",
        "        return raw(sheet_mod.build_sheet_html(run).encode(\"utf-8\"),  # MUTANT: the UTC day",
        ["tests/lanes/swarm/test_swarm_api.py::test_the_sheet_is_dated_by_the_zone_the_download_carries"],
    ),
    # ---- bug scan of 22 November 2026, S2: a label is put in words only where it is one
    (
        "label-names-a-row",
        "a D<number> is a label only when it is a row of this review",
        "balm/lanes/swarm/engine/sheet.py",
        "        out = _ROW_ID.sub(lambda m: f\"explanation {rows[m.group(0)]}\" if is_row(m) else m.group(0), out)",
        "        out = _ROW_ID.sub(lambda m: f\"explanation {rows.get(m.group(0), m.group(0)[1:])}\", out)  # MUTANT: every D<number>",
        ["tests/lanes/swarm/test_swarm_plain_words.py::test_a_label_or_a_claim_number_is_put_in_words_only_where_it_is_one",
         "tests/lanes/swarm/test_swarm_plain_words.py::test_a_review_with_the_scans_sentences_is_printed_as_stored"],
    ),
    (
        "medical-terms",
        "a row id that is a term of medicine where it stands (a vertebra, a receptor, a day of a cycle) is no label",
        "balm/lanes/swarm/engine/sheet.py",
        "            return (m.group(0) in rows and not _MEDICAL_BEFORE.search(m.string[:m.start()])\n"
        "                    and not _MEDICAL_AFTER.match(m.string[m.end():]))",
        "            return m.group(0) in rows  # MUTANT: the words around it are not looked at",
        ["tests/lanes/swarm/test_swarm_plain_words.py::test_a_label_or_a_claim_number_is_put_in_words_only_where_it_is_one"],
    ),
    (
        "somebody-claims",
        "\"she claims 3 and 4 ...\" is the verb",
        "balm/lanes/swarm/engine/sheet.py",
        "        if verb and low not in PERSON_BEFORE:               # \"she claims\", \"he also claims\": the verb",
        "        if verb:  # MUTANT: who stands before \"claims\" is not looked at",
        ["tests/lanes/swarm/test_swarm_plain_words.py::test_a_label_or_a_claim_number_is_put_in_words_only_where_it_is_one"],
    ),
    (
        "counted-thing-after",
        "\"claims 10-15 cigarettes\": numbers followed by a thing being counted are no claims",
        "balm/lanes/swarm/engine/sheet.py",
        "                verb = not _AFTER_A_REFERENCE.match(after) or bool(",
        "                verb = bool(  # MUTANT: what follows the numbers is not looked at",
        ["tests/lanes/swarm/test_swarm_plain_words.py::test_a_label_or_a_claim_number_is_put_in_words_only_where_it_is_one"],
    ),
    (
        "comparison-question-in-plain-words",
        "the question of an unsettled comparison names the rows, never their ids",
        "balm/lanes/swarm/engine/run.py",
        "                    contested_question(self.rows, result[\"top\"], other), \"left_open\",",
        "                    f\"Which do the records support better: {result['top']} or {other}?\", \"left_open\",  # MUTANT: by id",
        ["tests/lanes/swarm/test_swarm_synergy.py::test_the_explanations_are_compared_by_the_other_model_and_a_different_top_row_is_stated_not_hidden"],
    ),
    (
        "label-names-an-issue",
        "an I<number> or Q<number> is a label only when it is an issue or question of this review",
        "balm/lanes/swarm/engine/sheet.py",
        "            return m.group(2) in ids and (bool(m.group(1)) or m.group(2) not in _NEEDS_ITS_WORD)",
        "            return True  # MUTANT: every I<number> and Q<number>",
        ["tests/lanes/swarm/test_swarm_plain_words.py::test_a_label_or_a_claim_number_is_put_in_words_only_where_it_is_one"],
    ),
    (
        "records-use-the-id",
        "an id the review's own records also use names nothing",
        "balm/lanes/swarm/engine/sheet.py",
        "    return {rid: n for rid, n in rows.items() if rid not in used}, ids - used",
        "    return rows, ids  # MUTANT: what the records say is not looked at",
        ["tests/lanes/swarm/test_swarm_plain_words.py::test_a_label_or_a_claim_number_is_put_in_words_only_where_it_is_one",
         "tests/lanes/swarm/test_swarm_plain_words.py::test_the_table_of_cases_holds_the_sentences_of_the_scan_and_real_labels"],
    ),
    (
        "claims-of-this-review",
        "numbers after the word are claims only when each is a claim of this review",
        "balm/lanes/swarm/engine/sheet.py",
        "        return bool(indexes) and all(0 <= i < len(claims) and isinstance(claims[i], dict) for i in indexes)",
        "        return True  # MUTANT: any numbers after the word",
        ["tests/lanes/swarm/test_swarm_plain_words.py::test_a_label_or_a_claim_number_is_put_in_words_only_where_it_is_one",
         "tests/lanes/swarm/test_swarm_sheet.py::test_a_list_of_claim_numbers_is_put_in_words_by_what_it_points_to"],
    ),
    (
        "first-read-not-searched",
        "a first read, the planner's note and the name of an explanation hold no label",
        "balm/lanes/swarm/engine/sheet.py",
        "    return plain(text, run, labels_too=False)",
        "    return plain(text, run)  # MUTANT: searched like the deliberation",
        ["tests/lanes/swarm/test_swarm_plain_words.py::test_each_field_of_a_review_is_searched_for_labels_only_if_a_reviewer_wrote_it_with_the_table_in_view"],
    ),
    (
        "claim-by-its-round",
        "a claim of the first read is not searched for labels",
        "balm/lanes/swarm/engine/sheet.py",
        "    return plain(claim.get(\"text\"), run, labels_too=(claim.get(\"round\") or \"read\") != \"read\")",
        "    return plain(claim.get(\"text\"), run)  # MUTANT: every claim is searched",
        ["tests/lanes/swarm/test_swarm_plain_words.py::test_each_field_of_a_review_is_searched_for_labels_only_if_a_reviewer_wrote_it_with_the_table_in_view"],
    ),
    (
        "quotation-stays",
        "words in quotation marks stay as written",
        "balm/lanes/swarm/engine/sheet.py",
        "    out = _QUOTED.sub(lambda m: keep(m.group(0)), \" \".join(str(text or \"\").split()))",
        "    out = \" \".join(str(text or \"\").split())  # MUTANT: a quotation is searched too",
        ["tests/lanes/swarm/test_swarm_plain_words.py::test_a_label_or_a_claim_number_is_put_in_words_only_where_it_is_one"],
    ),
    (
        "cell-rests-on",
        "a cell of the table says what it rests on",
        "balm/lanes/swarm/engine/sheet.py",
        "    if not rests:\n        return text\n    return f\"{text.rstrip('.;, ')} ({rests})\" if text else rests[0].upper() + rests[1:]",
        "    return text  # MUTANT: the cell ends on its sentence",
        ["tests/lanes/swarm/test_swarm_number_lists.py::test_a_cell_of_the_table_ends_on_how_many_statements_it_rests_on_and_from_which_records"],
    ),
    (
        "verb-and-quantity",
        "\"claims 20 cigarettes\" is the verb and a quantity",
        "balm/lanes/swarm/engine/sheet.py",
        "        if verb or not known(indexes):",
        "        if not known(indexes):  # MUTANT: one number after \"claims\" is always a claim",
        ["tests/lanes/swarm/test_swarm_plain_words.py::test_a_label_or_a_claim_number_is_put_in_words_only_where_it_is_one"],
    ),
    (
        "ai-read-said-once",
        "the AI-read point is not made twice",
        "balm/lanes/swarm/engine/run.py",
        "    if said and radiologist:\n        return \"\"",
        "    if False:  # MUTANT: said again\n        return \"\"",
        ["tests/lanes/swarm/test_swarm_reviewed_read.py::test_a_write_up_that_already_says_it_is_not_followed_by_the_same_point_again",
         "tests/lanes/swarm/test_swarm_reviewed_read.py::test_the_answers_own_sentence_about_a_reviewed_read"],
    ),
]


def fresh_copy(rundir: Path) -> None:
    if rundir.exists():
        shutil.rmtree(rundir)
    rundir.mkdir(parents=True)
    shutil.copytree(ROOT / "balm", rundir / "balm")
    shutil.copytree(ROOT / "tests" / "lanes" / "swarm",
                    rundir / "tests" / "lanes" / "swarm")
    shutil.copy(ROOT / "pyproject.toml", rundir / "pyproject.toml")


def apply_mutant(rundir: Path, rel: str, old: str, new: str) -> None:
    p = rundir / rel
    src = p.read_text(encoding="utf-8")
    n = src.count(old)
    if n != 1:
        raise SystemExit(f"mutant target not unique ({n} hits) in {rel}: {old[:60]!r}")
    p.write_text(src.replace(old, new), encoding="utf-8")


def run_tests(rundir: Path, node_ids: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        [str(VENV_PY), "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider",
         *node_ids],
        cwd=rundir,
        capture_output=True,
        text=True,
        timeout=420,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(rundir),
             "TMPDIR": str(rundir / "tmp"), "HOME": str(rundir / "tmp")},
    )
    tail = (proc.stdout + proc.stderr).strip().splitlines()
    return proc.returncode, tail[-1] if tail else ""


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "tmp").mkdir(exist_ok=True)
    results = []
    for i, (name, guard, rel, old, new, node_ids) in enumerate(MUTANTS, 1):
        rundir = WORK / f"run-{i:02d}-{name}"
        fresh_copy(rundir)
        (rundir / "tmp").mkdir(exist_ok=True)
        try:
            apply_mutant(rundir, rel, old, new)
        except SystemExit as e:
            results.append((name, guard, "PATCH-ERROR", str(e)))
            continue
        rc, summary = run_tests(rundir, node_ids)
        status = "KILLED" if rc != 0 else "ALIVE"
        results.append((name, guard, status, summary))
        shutil.rmtree(rundir, ignore_errors=True)
        print(f"{name:20s} {guard:28s} {status:7s} {summary}")

    alive = [r for r in results if r[2] not in ("KILLED",)]
    print()
    print(f"{'mutant':20s} {'guard':28s} {'result':7s}")
    print("-" * 60)
    for name, guard, status, _ in results:
        print(f"{name:20s} {guard:28s} {status:7s}")
    print("-" * 60)
    print(f"total={len(results)} killed={len(results) - len(alive)} alive={len(alive)}")
    return 1 if alive else 0


if __name__ == "__main__":
    sys.exit(main())
