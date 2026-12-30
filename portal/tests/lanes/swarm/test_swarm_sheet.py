"""Unit tests: doctor-visit sheet builders (txt + print HTML)."""
from __future__ import annotations

import html as html_mod

import pytest
from balm.testing import FakeAI, FakeLit

from balm.lanes.swarm.engine import roster as RO
from balm.lanes.swarm.engine import run as R
from balm.lanes.swarm.engine import sheet as S


def sample_run(**over):
    run = {
        "id": "sr_abc", "question": "Is the synthetic nodule stable?",
        "released_at": "2026-11-07T01:02:03+00:00", "n_records": 2,
        "records": [{"id": "1", "card": "imaging", "kind": "study",
                     "title": "CT chest", "occurred_at": "2026-10-01",
                     "ref_type": "imaging_study", "ref_id": "st_1"}],
        "plan": {"source": "planner", "note": "lean team for a size question",
                 "gaps": ["no report text"], "error": None, "model": "reasoning-model",
                 "seats": [{"role": "radiology", "why": "the CT"}]},
        "sits_out": [{"role": "genetics", "label": "Genetic counselor",
                      "reason": "the genomics engine is not serving on this server"}],
        "roster": [
            {"role": "radiology", "stage": "done", "model": "chat-model",
             "reason": "1 imaging record in this run",
             "tokens_in": 12, "tokens_out": 6, "claims": 2, "error": None},
            {"role": "skeptic", "stage": "failed", "model": None,
             "tokens_in": 0, "tokens_out": 0, "claims": 0,
             "error": "AIUnavailable: gate down"},
        ],
        "claims": [
            {"text": "nodule stable", "cites": ["record:1", "pmid:00000001"],
             "confidence": 0.8, "stance": "support", "agent": "radiology",
             "round": "read", "grade": "moderate", "about": "",
             "group": 0, "disagreement": 0.5},
            {"text": "stability doubtful", "cites": ["record:1"],
             "confidence": 0.5, "stance": "dissent", "agent": "skeptic",
             "group": 0, "disagreement": 0.5},
            {"text": "unrelated diet note", "cites": ["record:1"],
             "confidence": 0.4, "stance": "support", "agent": "labs",
             "group": 1, "disagreement": 0.0},
        ],
        "groups": [
            {"id": 0, "claims": [], "agents": ["radiology", "skeptic"],
             "support_agents": ["radiology"], "dissent_agents": ["skeptic"],
             "disagreement": 0.5},
            {"id": 1, "claims": [], "agents": ["labs"],
             "support_agents": ["labs"], "dissent_agents": [],
             "disagreement": 0.0},
        ],
        "dropped": {"uncited": 2, "foreign": 1, "foreign_cites": 3},
        "lit_hits": [{"pmid": "00000001", "title": "Synthetic study",
                      "year": 2026}],
        "synthesis": {"text": "Broadly stable.", "points": ["size stable"],
                      "questions": ["same scanner?"], "model": "reasoning-model",
                      "tokens_in": 10, "tokens_out": 20},
    }
    run.update(over)
    return run


import json
import re

from balm.lanes.swarm.engine import tournament as T


PLUMBING = re.compile(
    r"record:\d|\b[DIQ]\d+\b|\bsr_[a-z0-9]+|\bjob_[a-z0-9]+|\bst_\d|\b[a-z]+(?:_[a-z]+)+\b|"
    r"\b[Cc]laims?\W{1,3}(?:i\s*=\s*)?\d|\[\d+\]")


def leaks(sheet: str) -> list[str]:
    """Ids and field names in a rendered sheet (the PubMed number of a cited paper is a reference, not plumbing)."""
    text = re.sub(r"<style>.*?</style>", "", sheet, flags=re.S)
    return sorted(set(PLUMBING.findall(text)))


def both(run):
    return S.build_sheet_text(run), S.build_sheet_html(run)


def test_the_answer_comes_first_then_the_table_then_the_appendix():
    run = deliberated_run()
    run["content"] = {"records": 2, "with_content": 1, "title_only": [{"id": "1", "reason": "not_read"}]}
    run["synthesis"].update(seek_care="Raise it at your next planned appointment.", gaps=["a measured comparison"])
    text, html = both(run)
    for sheet in (text, html):
        order = [sheet.lower().index(mark.lower()) for mark in (
            "The answer (AI draft)", "Broadly stable.", "When to seek care", "What the records could not settle",
            "What was not read", "The possible explanations", "how this review was made",
            "Selected source summaries", "Findings (every claim keeps its sources)")]
        assert order == sorted(order), "the answer, when to seek care, what was not settled and not read; the table; the appendix"
        body = sheet.split("</style>")[-1]
        assert body.index("Broadly stable.") < len(body) * 0.25, "the answer is at the top, not after the machinery"
        assert "Raise it at your next planned appointment." in sheet and "How soon to be seen: at the next planned appointment." in sheet
        assert "a measured comparison" in sheet and "Left open by the reviewers: Same scanner? (left open)" in sheet
        assert "1 of the 2 entries chosen was not read by this review" in sheet
        assert "a stored document that has not been read yet" in sheet
    assert text.startswith("BALM — REVIEW OF YOUR RECORDS / DOCTOR-VISIT SHEET")
    assert "APPENDIX — HOW THIS REVIEW WAS MADE" in text and "Appendix: how this review was made" in html
    assert "Question:   Is the synthetic nodule stable?" in text and "Human-released: 7 November 2026" in text
    assert S.DISCLAIMER in text


def test_neither_format_shows_an_id_a_record_number_or_a_field_name():
    run = deliberated_run()
    run.update(job_id="job_9f3", n_records=2,
               content={"records": 2, "with_content": 1, "title_only": [{"id": "1", "reason": "no_report"}],
                        "cut": [{"id": "1", "read": 10, "of": 90}]},
               seat_questions={"asked": [{"id": "Q1", "from": "radiology", "to": "labs", "question": "Is D2 excluded by "
                                          "record:1 (claim 2)?", "status": "cannot_tell", "answer": 7, "asked_pass": 1}],
                               "dropped": {"unknown_seat": 1}},
               tournament={"status": "done", "top": "D2", "leading": "D1", "agrees": False, "contested": True,
                           "same_model": False, "pairs": 1, "comparisons": 2, "verdicts": 2, "no_verdict": 0,
                           "order_dependent": 0, "note": T.CANNOT,
                           "rows": [{"id": "D2", "explanation": "The nodule grew a little <b>", "won": 2, "tied": 0, "of": 2},
                                    {"id": "D1", "explanation": "The nodule is unchanged", "won": 0, "tied": 0, "of": 2}]},
               unused_records=[{"id": "1", "title": "CT chest", "card": "imaging", "content": True}],
               sweep={"records": ["1"], "claims": 0, "note": "Nothing in record:1 bears on D1.", "read": True},
               reading={"subsets": [{"sha256": "ab12" * 16, "records": 1, "chars": 40, "seats": ["radiology"]}]},
               progress={"seconds": 1200.4, "calls": 54})
    run["issues"][0]["resolution"] = "claims 0 and 2 settle I1: D1 stands (record:1)"
    run["claims"][0].update(check="not_supported", quote_check="not_found", position="disagree", to=1, round="respond",
                            answers="Q1", red_flag=True)
    run["synthesis"]["text"] = "Broadly stable (record:1). D2 is unlikely."
    text, html = both(run)
    assert leaks(text) == [] and leaks(html) == [], (leaks(text), leaks(html))
    for sheet in (text, html):
        assert "sr_abc" not in sheet and "job_9f3" not in sheet and "st_1" not in sheet
        assert '"CT chest" (1 October 2026)' in sheet.replace("&quot;", '"'), "a record is named by its title and date"
        assert "explanation 2 is unlikely" in sheet, "an explanation by its number in the table"
        assert "pmid:00000001" in sheet, "a cited paper keeps its PubMed number, as it is cited"
        assert "This review took about 20 minutes and made 54 reviewer calls." in sheet
        assert "fingerprint ab12ab12ab12" in sheet
        assert "won 2 of 2 comparisons" in sheet and "not found in the record" in sheet
        assert "Radiology reviewer asked Labs reviewer: Is explanation 2 excluded by" in sheet
        assert "answered: the records cannot tell" in sheet
    assert S.plain("See D1, record:1 and claims 0, 2 (claim 1); I2 and Q1.", run) == (
        'See explanation 1, the record "CT chest" of 1 October 2026 and 2 statements from "CT chest" (1 October 2026) '
        '(a statement from "CT chest" (1 October 2026)); an issue and a question.')
    # a label that names no row, issue or question of this review, and numbers that are not its claims, are
    # not plumbing: they stay as written (until 22 November 2026 this test required them rewritten too)
    same = "See D7 and claims 3, 4 (claim 9); I5 and Q3. Vitamin D2 and D50.9; ferritin 2, 1, 0."
    assert S.plain(same, run) == same


def test_html_sheet_is_one_self_contained_file_styled_for_reading_and_printing():
    html = S.build_sheet_html(deliberated_run())
    low = html.lower()
    assert html.startswith("<!doctype html>") and low.count("<style>") == 1 and "@media print" in low
    assert "style=" not in low and "<script" not in low and "onload" not in low and "onclick" not in low
    assert "http://" not in low and "https://" not in low and "<link" not in low and "<img" not in low and "@import" not in low
    assert 'class="answer"' in html and "<table>" in html and '<th scope="col">Explanation</th>' in html
    assert ('<td data-label="No.">1</td><td data-label="Explanation">The nodule is unchanged</td>'
            '<td data-label="How it stands">leading</td>') in html
    # a narrow screen: the table is stacked, each cell under its label; nothing has a fixed width
    assert "@media (max-width: 640px)" in html and "content: attr(data-label)" in html
    assert 'name="viewport" content="width=device-width, initial-scale=1"' in html
    assert "color-scheme: light" in S.SHEET_STYLE and "background: #fff" in S.SHEET_STYLE, "dark text needs its paper"
    assert "min-width" not in S.SHEET_STYLE and not re.search(r"[;{]\s*width:\s*\d+px", S.SHEET_STYLE), "no fixed widths"
    assert "The nodule grew a little &lt;b&gt;" in html and "<b>" not in html


def test_html_sheet_escapes_claim_text():
    run = sample_run()
    run["claims"][0]["text"] = '<script>alert("x")</script>'
    html = S.build_sheet_html(run)
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_claims_keep_their_sources_by_title_and_what_was_found_of_them():
    text = S.build_sheet_text(sample_run())
    assert ('(Radiology reviewer, support, model self-rating 0.80) nodule stable — from "CT chest" (1 October 2026); '
            "pmid:00000001 [evidence grade moderate]") in text
    assert "(Skeptic, DISSENT, model self-rating 0.50) stability doubtful" in text
    assert "Group 1: disagreement 0.50 (0 = agreement, 1 = full dissent)" in text
    assert S.RATING_NOTE in text and S.SOURCE_NOTE in text and S.RELEASE_NOTE in text
    assert "Citation guard: 2 uncited claims and 1 claim citing a source outside this review were dropped (3 bad citations)." in text
    one = S.build_sheet_text(sample_run(dropped={"uncited": 1, "foreign": 0, "foreign_cites": 1}))
    assert "Citation guard: 1 uncited claim and 0 claims citing a source outside this review were dropped (1 bad citation)." in one
    assert "2026-10-01 — Imaging/study: CT chest" in text
    assert "Radiology reviewer: reported, 2 claims kept (AI model: chat-model)" in text
    assert "Skeptic: did not report, 0 claims kept — AIUnavailable: gate down" in text
    assert "Genetic counselor sat out: the genomics engine is not serving on this server" in text or \
        "Genetics reviewer sat out: the genomics engine is not serving on this server" in text
    assert "The team was chosen by the planner. lean team for a size question" in text
    assert "Gap noted before the review: no report text" in text


def test_sheet_with_no_claims_says_so():
    text, html = both(sample_run(claims=[], groups=[]))
    assert "(no cited claims survived the citation guard)" in text and "no cited claims survived" in html


def test_sheet_lists_literature_hits():
    text, html = both(sample_run())
    assert "pmid:00000001 (2026) Synthetic study" in text and "pmid:00000001 (2026) Synthetic study" in html
    bare = S.build_sheet_text(sample_run(lit_hits=[], lit_query=None))
    assert "Literature search hits not recorded; no literature evidence implied." in bare


def test_sheet_says_how_many_reviewers_could_not_answer():
    run = sample_run(seats_seated=7, seats_failed=2)
    line = "2 of 7 reviewers could not answer; this answer rests on the other 5."
    assert S.failed_seats_line(run) == line
    text, html = both(run)
    assert line in text and line in html
    assert text.index(line) < text.index("APPENDIX"), "said with what was not read, before the appendix"
    assert S.failed_seats_line(sample_run(roster=[{"role": "labs", "stage": "done"}])) == ""


PLAN_CODES = [
    ("planner_unavailable:AITimeout", "the planner took too long to answer"),
    ("planner_unavailable:AITruncated", "the planner's answer was cut off"),
    ("planner_unavailable:AIUnavailable", "the planner could not be reached"),
    ("planner_unavailable:RuntimeError", "the planner could not be reached"),
    ("planner_invalid_output", "the planner's answer could not be read"),
    ("planner_no_reader", "the planner's team had nobody to read the records"),
    ("planner_too_few", "the planner's team was too small"),
    ("some_code_added_later", "the planner did not give a usable answer"),
]


@pytest.mark.parametrize("code, words", PLAN_CODES)
def test_sheet_never_prints_the_planner_code(code, words):
    run = sample_run()
    run["plan"].update(source="rules", error=code)
    text, html = both(run)
    line = f"Every eligible reviewer sat because {words}."
    assert S.plan_error_text(code) == line
    assert line in text and line in html.replace("&#x27;", "'")
    assert code not in text and code not in html
    assert "The team was chosen by the rules." in text


def test_sheet_says_nothing_about_a_planner_that_chose_the_team():
    text = S.build_sheet_text(sample_run())
    assert "Every eligible reviewer sat because" not in text and S.plan_error_text(None) == ""


def deliberated_run():
    return sample_run(
        rounds=[{"id": "respond", "label": "Deliberation", "status": "done", "calls": 6, "tokens": 900,
                 "reason": "stopped after round 1 of 2: that round changed nothing",
                 "steps": [{"id": "integrate:0", "label": "The integrator builds the table of explanations and the issues",
                            "status": "done", "calls": 1, "tokens": 300, "note": "2 explanations, 1 issue"},
                           "junk", {"id": "no label"}]}],
        differential={"rows": [
            {"id": "D1", "explanation": "The nodule is unchanged", "standing": "leading", "for": "both reports give 6 mm",
             "for_claims": [0], "against": "", "against_claims": [],
             "confirm_or_exclude": "a report that measures it on both studies", "urgency_if_true": "routine",
             "change": "unchanged", "why": ""},
            {"id": "D2", "explanation": "The nodule grew a little <b>", "standing": "unlikely", "for": "",
             "against": "no measurement shows it", "against_claims": [1, "x"], "confirm_or_exclude": "",
             "urgency_if_true": "soon", "change": "updated", "why": "the imaging reader took back its estimate"},
            "junk"], "changes": []},
        issues=[{"id": "I1", "title": "Is the size measured?", "question": "Do both reports give a number?",
                 "status": "resolved", "resolution": "both reports give 6 mm",
                 "positions": [{"seat": "radiology", "position": "6 mm on both", "cites": ["record:1"], "pass": 1},
                               {"seat": "labs"}]},
                {"id": "I2", "title": "Same scanner?", "status": "left_open",
                 "resolution": "Not settled in the rounds this review ran.", "positions": []}],
        minds=[{"seat": "radiology", "claim": 0, "was": "It grew by a millimetre.", "now": "It is unchanged.",
                "because": "the second report gives the same figure", "pass": 1}, {"seat": "labs"}],
        advocate={"alternative": "D2", "case": "Different scanners could hide a small change.",
                  "decider": "a measured comparison", "verdict": "weak"},
        synthesis={"text": "Broadly stable. When to seek care: at your next planned appointment.",
                   "points": [], "questions": ["same scanner?"], "model": "reasoning-model",
                   "leading": {"id": "D1", "explanation": "The nodule is unchanged"},
                   "urgency": "routine", "urgency_words": "at the next planned appointment",
                   "agreement": {"runs": 3, "summary": "3 independent write-ups of this review were compared. They "
                                                       "gave the same leading explanation and the same timing.",
                                 "differences": [{"topic": "the scanner", "versions": ["the same", "not stated"]}],
                                 "note": ""}})


def test_sheet_carries_the_table_the_issues_changes_of_mind_and_how_the_write_ups_compared():
    run = deliberated_run()
    text, html = both(run)
    assert S.table_lines(run) == [
        "  1. The nodule is unchanged (leading)",
        '      For: both reports give 6 mm (1 statement from "CT chest" (1 October 2026))',   # what the cell rests on
        "      Would confirm or exclude it: a report that measures it on both studies",
        "      If true, to be seen: at the next planned appointment",
        "  2. The nodule grew a little <b> (unlikely)",
        '      Against: no measurement shows it (1 statement from "CT chest" (1 October 2026))',
        "      If true, to be seen: within about two weeks",
        "      Changed during the review: the imaging reader took back its estimate"]
    assert S.issue_lines(run) == [
        "  - Is the size measured? (settled)", "      Question: Do both reports give a number?",
        "      Radiology reviewer: 6 mm on both", "      Outcome: both reports give 6 mm",
        "  - Same scanner? (left open)", "      Outcome: Not settled in the rounds this review ran."]
    assert S.mind_lines(run) == ["  - Radiology reviewer first said: It grew by a millimetre. Now: It is unchanged. "
                                 "Because: the second report gives the same figure"]
    assert S.agreement_lines(run["synthesis"]) == [
        "3 independent write-ups of this review were compared. They gave the same leading explanation and the same timing.",
        "Differed on the scanner: the same / not stated"]
    for sheet in (text, html):
        assert "Leading explanation: The nodule is unchanged" in sheet
        assert "Differed on the scanner: the same / not stated" in sheet
        assert "Argued for: explanation 2" in sheet and "Different scanners could hide a small change." in sheet
        assert "What would decide it: a measured comparison" in sheet
        assert "Deliberation: finished, 6 calls — stopped after round 1 of 2: that round changed nothing" in sheet
        assert "The integrator builds the table of explanations and the issues: 2 explanations, 1 issue" in sheet


def test_sheet_of_a_run_stored_before_the_deliberation_has_none_of_those_sections():
    text, html = both(sample_run())
    for sheet in (text, html):
        for heading in ("possible explanations", "Issues and how each was settled", "changed their mind",
                        "Questions between reviewers", "compared two at a time", "Records no reviewer drew on"):
            assert heading.lower() not in sheet.lower(), heading
    assert S.table_lines(sample_run()) == [] and S.issue_lines(sample_run()) == [] and S.totals_line(sample_run()) == ""


def test_sheet_names_a_record_that_was_too_long_to_read_to_its_end():
    """ERRATA E26: a record past what one review reads is read in part, and
    every surface that shows the answer says so."""
    run = sample_run(content={"records": 1, "with_content": 1, "chars": 240000, "title_only": [],
                              "cut": [{"id": "1", "read": 236400, "of": 612000}]})
    line = S.read_in_part_line(run)
    assert line == ('1 record too long to read to the end: "CT chest" (1 October 2026) (the first 236,400 of 612,000 '
                    "characters). This answer rests on the part that was read; what the rest says is not known.")
    text, html = both(run)
    assert line in text and html_mod.escape(line) in html
    assert text.index(line) < text.index("APPENDIX")
    for content in ({"records": 1, "with_content": 1, "title_only": []}, None, {"cut": "junk"},
                    {"cut": [{"id": "1", "read": "5", "of": 9}, None]}):
        assert S.read_in_part_line(sample_run(content=content)) == ""


def test_the_day_of_release_is_the_persons_day_not_the_utc_day():
    """Released in the evening in New York, the stored UTC moment is already the
    next day: the sheet gave a date a day ahead."""
    run = sample_run(released_at="2026-11-08T02:30:00+00:00")
    for build in (S.build_sheet_text, S.build_sheet_html):
        assert "Human-released: 7 November 2026" in build(run, "America/New_York")
        assert "Human-released: 8 November 2026" in build(run, "UTC") and "Human-released: 8 November 2026" in build(run)
        assert "Human-released: 8 November 2026" in build(run, "Not/AZone"), "an unknown zone falls back to UTC"
    assert S.local_day("2026-11-08T02:30:00Z", "Asia/Tokyo") == "8 November 2026"
    assert S.local_day("2026-11-07", "America/New_York") == "7 November 2026", "a bare date is that date"
    assert S.local_day("not a date") == "not a date" and S.local_day(None) == ""
    assert re.search(r"Generated by BALM swarm lane on \d+ \w+ \d{4} at \d\d:\d\d \((?:E[SD]T|[-+]\d\d)\)",
                     S.build_sheet_text(run, "America/New_York"))


def test_a_count_of_one_in_a_records_built_title_reads_as_one_on_the_sheet_of_an_older_run():
    # a run stored before the engine put the title right at its start: "1 frames" in the stored title and in
    # the stored answer that quotes it
    run = sample_run(records=[{"id": "12", "card": "imaging", "kind": "study", "occurred_at": "2026-10-01",
                               "title": "CT study uploaded — 1 series, 1 frames"},
                              {"id": "13", "card": "visit", "kind": "visit", "occurred_at": "2026-10-02",
                               "title": "Week 1 results"}])
    run["synthesis"]["text"] = ('This review did not read "CT study uploaded — 1 series, 1 frames" (done, but no reading on '
                                "file). Record 13 gives the week 1 results.")
    for sheet in both(run):
        assert "1 frames" not in sheet
        assert "CT study uploaded — 1 series, 1 frame" in sheet
        assert "Week 1 results" in sheet, "words the person typed are left as they are"


CLAIM_RUN = {"records": [{"id": "12", "card": "imaging", "kind": "study", "title": "CT chest", "occurred_at": "2026-10-01"},
                         {"id": "13", "card": "visit", "kind": "visit", "title": "Clinic visit", "occurred_at": "2026-10-02"},
                         {"id": "14", "card": "labs", "kind": "report", "title": "Lab report", "occurred_at": "2026-10-03"}],
             "claims": [{"cites": ["record:12"]}, {"cites": ["record:12"]}, {"cites": ["record:13"]},
                        {"cites": ["record:14", "pmid:1"]}, {"cites": ["pmid:2"]}, {"cites": []}]}
# what a reviewer wrote -> what the person reads (the forms are those of real reviews)
CLAIM_LISTS = [
    ("Added claims 0,1: no return precautions.",
     'Added 2 statements from "CT chest" (1 October 2026): no return precautions.'),
    ("Supported by the scan (claims 0, 1, and 2).",
     'Supported by the scan (3 statements from "CT chest" (1 October 2026) and "Clinic visit" (2 October 2026)).'),
    ("Claims 0 and 3 confirm no later labs.",
     '2 statements from "CT chest" (1 October 2026) and "Lab report" (3 October 2026) confirm no later labs.'),
    ("The integrator's dissent (claim 2) is correct.",
     'The integrator\'s dissent (a statement from "Clinic visit" (2 October 2026)) is correct.'),
    ("added severity claims 0,2,3 to for and uncertainty claims 4",
     "added severity statements from your imaging, visit notes and lab results to for and uncertainty statement from "
     "published papers"),
    ("claims 0-3 restate values", "4 statements from your imaging, visit notes and lab results restate values"),
    ("Dissenting from the meds seat's claim [3] that values are missing.",
     'Dissenting from the meds seat\'s statement from "Lab report" (3 October 2026) that values are missing.'),
    ("claims (0,1,2,3-5) as for", "6 statements from your imaging, visit notes and lab results as for"),
    ("Claim 4 marks worsening.", "A statement from published papers marks worsening."),
    ("claims i=0, i=2 are supported",
     '2 statements from "CT chest" (1 October 2026) and "Clinic visit" (2 October 2026) are supported'),
    ("claims 0/2 argue", '2 statements from "CT chest" (1 October 2026) and "Clinic visit" (2 October 2026) argue'),
    ("Stable. Claims 0,1.", 'Stable. 2 statements from "CT chest" (1 October 2026).'),
    ("Round 2 claim #5 has no source.", "Round 2 statement has no source."),
    ("The claims were checked.", "The claims were checked."),
]
# Left as written: numbers that are no claim of this review (it has claims 0 to 5), and the verb with a
# quantity. Until 22 November 2026 the first three were required to read "a statement says", "" and "It holds.".
NOT_CLAIM_LISTS = ["claim 99 says", "(claims 98, 99)", "It holds (see claims 98 and 99).", "The person claims 2 years of pain.",
                   "She claims 3.5 mg helped.", "She claims 4 cigarettes a day.", "Claims 2 or 3 beers a night."]
CLAIM_NUMBERS = re.compile(r"\b[Cc]laims?\W{1,3}(?:i\s*=\s*)?\d")


def test_a_list_of_claim_numbers_is_put_in_words_by_what_it_points_to():
    for wrote, reads in CLAIM_LISTS:
        assert S.plain(wrote, CLAIM_RUN) == reads, wrote
        assert not CLAIM_NUMBERS.search(reads), wrote
    for wrote in NOT_CLAIM_LISTS:
        assert S.plain(wrote, CLAIM_RUN) == wrote, wrote
    assert S.claim_indexes("3, 7, and 12") == [3, 7, 12] and S.claim_indexes("49-52; 60") == [49, 50, 51, 52, 60]
    assert S.claim_indexes("i=0, i=10 & #4") == [0, 10, 4] and S.claim_indexes("5–3") == [5, 3]
    assert S.claim_words([0, 1, 1], CLAIM_RUN) == '2 statements from "CT chest" (1 October 2026)'
    assert S.claim_words([5], CLAIM_RUN) == "a statement" and S.claim_words([77], CLAIM_RUN) == ""
    # a record's title that looks like plumbing is not rewritten inside the words
    odd = dict(CLAIM_RUN, records=[{"id": "12", "card": "labs", "kind": "report", "title": "Q3 panel: follow_up D2",
                                    "occurred_at": "2026-10-01"}], claims=[{"cites": ["record:12"]}])
    assert S.plain("See claim 0.", odd) == 'See a statement from "Q3 panel: follow_up D2" (1 October 2026).'


def test_no_list_of_claim_numbers_reaches_either_sheet():
    run = deliberated_run()
    run["differential"]["rows"][0]["for"] = "both reports give 6 mm (claims 0, 1, and 2); see claims 0-1"
    run["differential"]["rows"][1]["why"] = "Added severity claims 0,1 and gap claims (0,1) to for; claim [0] stands"
    run["issues"][0]["resolution"] = "Both reports give 6 mm. Claims 0,1."
    run["minds"][0]["because"] = "claims i=0, i=1 give the same figure"
    run["synthesis"]["text"] = "Broadly stable (claim 0). Claims 0/1 agree. When to seek care: at your next planned appointment."
    for sheet in both(run):
        assert leaks(sheet) == [], leaks(sheet)
        text = re.sub(r"<[^>]+>", "", sheet).replace("&quot;", '"')
        assert not CLAIM_NUMBERS.search(text)
        assert 'a statement from "CT chest" (1 October 2026)' in text
        assert "Added severity statements from" in text
