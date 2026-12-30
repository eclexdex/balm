"""A list of claim numbers is put in words; a list of numbers is left alone (ERRATA E26, E32).

The reviewers number their claims and write the numbers into what they say:
"claims 3, 7 and 12", and bare, "(3, 7, 12)", "[59-61, 66]", "; 4, 6, 19". The
fourth real review showed 28 such lists, 26 of them at the end of the "for" and
"against" cells of the table of explanations. A list that follows the word
"claim" is put in words by what it points to, and a cell of the table ends on
how many statements it rests on and from which records.

A list with no word before it stays as the reviewer wrote it (bug scan of 22
November 2026, S2): the release of 13 November took every such list of small
numbers for claim numbers, and "ferritin fell: 14, 11, 9" was printed as "3
statements from ...". Nothing in a bare list says what its numbers are, and in
a person's records they are values. Until 22 November these tests required the
bare lists to be gone; they now require them to be there, as written.

The fixture is a review stored by the new engine over a synthetic case, kept
as stored; the test then ends its cells and a few of its other texts on lists
of their own claims, in the forms the real review had. The scan is of the text
sheet and the HTML sheet here, and of the page in tests/js/swarm/page.test.mjs
(the same fixture, the same scan). Synthetic data only."""
from __future__ import annotations

import copy
import html as html_mod
import json
import re
from pathlib import Path

from balm.lanes.swarm.engine import sheet as S

FIXTURE = Path(__file__).parent / "fixtures" / "stored_run_missing_record.json"

_NUM = r"#?\d{1,3}(?!\d)"
_ITEM = rf"{_NUM}(?:\s*[-–]\s*{_NUM})?"
_BRACKETED = re.compile(rf"[\(\[]\s*{_ITEM}(?:\s*(?:,|;|&|and)\s*(?:and\s+)?{_ITEM})*\s*[\)\]]")
_SEPARATED = re.compile(rf"(?<![\w./%#-]){_ITEM}(?:\s*,\s*(?:and\s+)?{_ITEM})+(?![\w/%-]|[.:]\d)")


def numbers_of(listed: str) -> list[int]:
    out: list[int] = []
    for part in re.split(r"\s*(?:,|;|&|\band\b)\s*", listed.strip("()[] ")):
        nums = [int(n) for n in re.findall(r"\d{1,3}", part)]
        if len(nums) == 2 and re.search(r"\d\s*[-–]", part) and 0 <= nums[1] - nums[0] <= 60:
            nums = list(range(nums[0], nums[1] + 1))
        out += nums
    return out


def number_lists(text: str, n_claims: int) -> list[str]:
    """Every list of numbers in `text` that reads as a list of claim numbers:
    in brackets, two or more numbers set apart by a comma, "and", "&" or ";"
    (so "(59-61, 66)", and not the one range "(60-120)"), or any number in
    square brackets; with no brackets, three or more set apart by commas
    ("4, 6, 19", "59-61, 66"). Each number must be a claim of the review."""
    found = []
    for m in _BRACKETED.finditer(text):
        nums = numbers_of(m.group(0))
        lone = bool(re.fullmatch(rf"[\(\[]\s*{_ITEM}\s*[\)\]]", m.group(0)))
        if nums and all(n < n_claims for n in nums) and (m.group(0)[0] == "[" or (len(nums) >= 2 and not lone)):
            found.append(m.group(0))
    text = _BRACKETED.sub(" ", text)   # what stands in brackets was looked at above
    for m in _SEPARATED.finditer(text):
        nums = numbers_of(m.group(0))
        if len(nums) >= 3 and all(n < n_claims for n in nums):
            found.append(m.group(0))
    return found


def stored_run() -> dict:
    return copy.deepcopy(json.loads(FIXTURE.read_text(encoding="utf-8"))["run"])


def as_ranges(nums: list[int]) -> str:
    """[59, 60, 61, 66] -> "59-61, 66", as the reviewers shorten a list."""
    out, i = [], 0
    nums = sorted(nums)
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if j == i else f"{nums[i]}-{nums[j]}" if j - i > 1 else f"{nums[i]}, {nums[j]}")
        i = j + 1
    return ", ".join(out)


FORMS = (lambda n: f" ({', '.join(map(str, n))})",        # "… documented (3, 7, 12)"
         lambda n: f" [{','.join(map(str, n))}]",          # "… documented [3,7,12]"
         lambda n: f"; {as_ranges(n)}",                    # "… documented; 59-61, 66"
         lambda n: f" ({as_ranges(n)}).",                  # "… documented (59-61, 66)."
         lambda n: f". {', '.join(map(str, n))}.",         # "… documented. 3, 7, 12."
         lambda n: f" Claims: {', '.join(map(str, n))}.")  # "… documented Claims: 3, 7, 12."


def with_lists(run: dict) -> tuple[dict, list[str]]:
    """The stored review with its cells, and a few other texts, ending on lists
    of their own claims in the forms of the real review. -> (the review, the
    lists it now ends on that have no word before them, as they were written)."""
    k = 0
    bare: list[str] = []
    for row in run["differential"]["rows"]:
        for side in ("for", "against"):
            listed = [i for i in row.get(f"{side}_claims") or [] if isinstance(i, int)]
            if len(listed) >= 3:
                form = FORMS[k % len(FORMS)](listed)
                row[side] = str(row.get(side) or "").rstrip(". ") + form
                if "Claims" not in form:
                    bare.append(form)
                k += 1
    assert k >= 6, "every form is used at least once"
    listed = run["differential"]["rows"][0]["for_claims"]
    some = listed[:3] + [listed[-1]]   # three in a row and one apart: "0-2, 69"
    assert as_ranges(some).count("-") == 1 and ", " in as_ranges(some)
    more = [f" ({', '.join(map(str, some))})", f"[{some[0]}, {some[1]}]", f"({as_ranges(some)})",
            f"; {', '.join(map(str, some))}."]
    run["issues"][0]["resolution"] = str(run["issues"][0].get("resolution") or "") + more[0]
    run["minds"] = (run.get("minds") or []) + [{"seat": "labs", "was": "It recovered.", "now": "The records cannot tell.",
                                                "because": f"no later result is on file {more[1]}", "pass": 1}]
    run["synthesis"]["text"] += f" The last values on file are from discharge {more[2]}."
    run["synthesis"]["points"] = list(run["synthesis"].get("points") or []) + [f"No later result is on file{more[3]}"]
    return run, bare + more


def sheet_text(sheet: str) -> str:
    text = re.sub(r"<style>.*?</style>", "", sheet.replace("<wbr>", ""), flags=re.S)
    return html_mod.unescape(re.sub(r"<[^>]+>", " ", text))


def test_the_scan_finds_a_list_of_claim_numbers_in_every_form_and_leaves_values_alone():
    for listed in ("(3, 7, 12)", "[3,7,12]", "(59-61, 66)", "[20]", "[59-61]", "(3 and 7)", "(3; 7)", "(3 & 7)"):
        assert number_lists(f"It holds {listed}.", 76) == [listed], listed
    for listed in ("4, 6, 19", "59-61, 66", "4,6,19,20,43,54", "3, 7, and 12"):
        assert number_lists(f"It holds; {listed}.", 76) == [listed], listed
    for values in ("eGFR 92 (60-120)", "pulse (88)", "BP (112/70)", "TSH (0.4-4.0)", "creatinine 2.6, 3.1 and 2.2",
                   "(150-400, H)", "1,002 px", "on 2026-07-08, 2026-07-16", "(120, 140, 160)", "3, 7"):
        assert number_lists(values, 76) == [], values
    assert as_ranges([59, 60, 61, 66]) == "59-61, 66" and as_ranges([3, 4, 9]) == "3, 4, 9"


WITH_THE_WORD = re.compile(r"\b[Cc]laims?[\s:#(\[]{1,3}(?:i\s*=\s*)?\d+(?!\d*\s+of\b)")


def test_a_list_after_the_word_claim_is_put_in_words_and_a_list_with_no_word_before_it_stays_as_written():
    stored = stored_run()
    n = len(stored["claims"])
    # the review as it is stored: no list of claim numbers in either sheet
    for name, sheet in (("text sheet", S.build_sheet_text(stored)), ("HTML sheet", sheet_text(S.build_sheet_html(stored)))):
        assert number_lists(sheet, n) == [], (name, number_lists(sheet, n)[:8])
        # nor one that carries the word ("the grader grades every claim: 74 of 74 claims graded" is a count)
        assert not WITH_THE_WORD.search(sheet), name
    # the same review with lists of its own claims added, in the forms of the fourth real review
    run, bare = with_lists(stored_run())
    raw = json.dumps([run["differential"], run["issues"], run.get("minds"), run["synthesis"]["text"]])
    assert len(number_lists(raw, n)) >= 14 and len(bare) >= 9 and WITH_THE_WORD.search(raw)
    for name, sheet in (("text sheet", S.build_sheet_text(run)), ("HTML sheet", sheet_text(S.build_sheet_html(run)))):
        assert not WITH_THE_WORD.search(sheet), (name, "a list that follows the word is put in words")
        for listed in bare:   # numbers with no word before them may be values: the sheet prints them as written
            assert listed.strip(" .") in sheet, (name, listed)
    # and such a list is not claims wherever it stands, whatever its numbers are
    for same in ("Your ferritin fell over three tests: 14, 11, 9.", "Platelets were low twice (12, 16) before recovering.",
                 "Pain was rated 3, 5, 7 on the three visits.", "Scores; 4, 6, 19.", "Three values (3, 7, 12) and one more [20]."):
        assert S.plain(same, stored) == same, same


def test_a_cell_of_the_table_ends_on_how_many_statements_it_rests_on_and_from_which_records():
    run, added = with_lists(stored_run())
    claims = run["claims"]
    titles = {str(r["id"]): r["title"] for r in run["records"]}
    for row in run["differential"]["rows"]:
        for side in ("for", "against"):
            listed = [i for i in row.get(f"{side}_claims") or [] if isinstance(i, int)]
            text, rests = S.table_cell(row, side, run)
            # the sentence keeps a list that has no word before it; what the cell rests on never holds one
            assert number_lists(rests, len(claims)) == [] and not WITH_THE_WORD.search(text)
            assert [b for b in added if str(row.get(side) or "").endswith(b)] == [b for b in added if text.endswith(b)]
            if not listed:
                assert rests == ""
                continue
            if rests:   # the counts add up to the row's own list, and every record named is one its claims cite
                counted = [int(n) for n in re.findall(r"(?:^|, | and )(\d+) (?:statements? )?from ", rests)]
                assert sum(counted) == len(listed), (rests, listed)
                first = {next((c[7:] for c in claims[i]["cites"] if c.startswith("record:")), None) for i in listed}
                for rid in titles:   # by title and day (two of the records share a title)
                    assert (S.cite_label(f"record:{rid}", run) in rests) == (rid in first) or len(first - {None}) > 3, (rests, rid)
            else:       # nothing is added only where the sentence already says where it comes from
                assert "statement" in text or all(titles[c[7:]] in text for i in listed for c in claims[i]["cites"]
                                                  if c.startswith("record:"))
    # the sheets carry the cells so
    row = run["differential"]["rows"][0]
    text, rests = S.table_cell(row, "for", run)
    assert rests and f"For: {text.rstrip('.;, ')} ({rests})" in S.build_sheet_text(run)
    # a row with no list of claims, and a cell whose sentence names its record, end on their sentence
    bare = {"for": "Record 14 gives the discharge values (0, 1).", "for_claims": [0, 1], "against": "nothing", "against_claims": []}
    lone = dict(run, claims=[{"cites": ["record:14"]}, {"cites": ["record:14"]}])
    assert S.table_cell(bare, "for", lone) == (
        'the record "Synthetic General Hospital: Discharge summary" of 8 July 2026 gives the discharge values (0, 1).', "")
    assert S.table_cell(bare, "against", lone) == ("nothing", "")
    # a list after the word, in a cell, is taken out: the cell ends on what its claims rest on
    worded = dict(bare, **{"for": "The discharge values are on file (claims 0 and 1)."})
    assert S.table_cell(worded, "for", lone) == (
        "The discharge values are on file.",
        '2 statements from "Synthetic General Hospital: Discharge summary" (8 July 2026)')
    # an AI read the person reviewed is named as one
    read = dict(lone, content={"reviewed_reads": [{"id": "14"}]})
    assert S.claim_sources([0, 1], read) == ('2 statements from the AI read of "Synthetic General Hospital: Discharge '
                                             'summary" (8 July 2026)')
    assert S.claim_sources([0], lone) == '1 statement from "Synthetic General Hospital: Discharge summary" (8 July 2026)'
    assert S.claim_sources([99], lone) == "" and S.claim_sources([], lone) == ""


def test_numbers_that_are_values_ranges_or_doses_are_left_as_written():
    run = stored_run()
    for same in ("Creatinine 2.6 on admission, eGFR 92 (60-120) in February.", "Pulse (88) and blood pressure (112/70).",
                 "Potassium 4.1 (3.5-5.1).", "Ibuprofen 200, 400 or 600 mg.", "Reviewed on days 1, 3, 5 of the admission.",
                 "MCV 71, 74, 76 fl.", "Values of 5, 10, 20 were recorded.", "(1) repeat the test; (2) ask for the result.",
                 "Haemoglobin (12-16) was not measured."):
        assert S.plain(same, run) == same, same
    # a range alone in round brackets may be a range of values: outside the table it is left as written
    assert S.plain("The last values are from discharge (0-3).", run) == "The last values are from discharge (0-3)."
    # the records of this review, named where a list of their numbers stood
    assert S.plain("Records 13 and 15 are the only lab records.", run) == (
        'Records "Lab results added by hand: 3 results" (3 February 2026) and "Lab results added by hand: 3 results" '
        "(8 July 2026) are the only lab records.")
    assert S.plain("records 3 and 4 of the clinic", run) == "records 3 and 4 of the clinic", "not records of this review"
    assert S.plain("None of the four records (13, 14, 15, 16) gives it.", run) == (
        'None of the four records ("Lab results added by hand: 3 results" (3 February 2026), "Synthetic General Hospital: '
        'Discharge summary" (8 July 2026), "Lab results added by hand: 3 results" (8 July 2026) and "Synthetic Family '
        'Practice: Review after hospital" (16 July 2026)) gives it.')
