"""ERRATA E41, Labs: NO RESULT THE RELEASE STORED CORRECTLY MAY BE LOST, DOUBLED OR CHANGED.

The yardstick is what release a2a8009 (live before E41) read, recorded in
tests/lanes/labs/keep/ by tests/lanes/labs/keep.py (see its head for how). Three guards:

  1. the line parser reads the reviewer's hand-made lines as the release did; where it
     reads them differently today, the record holds today's rows and names why;
  2. the same for a 1-in-23 sample of the 102,543 generated one-line rows (as digests);
  3. the synthetic reports of the two lab-reading batteries, with the AI reader down and
     with the REAL model's recorded replies: every part of every answer-key row the
     release stored right (the test, the value, the unit, the flag, the date, the critical
     mark) is still right, and no row is stored more often than the release stored it.

A reader change that alters any of this fails here. If the change is meant, record it
(`keep.py accept WHY`: today's rows and the reason, a name added to WHY below with its
ruling); never by editing what the release read.
"""
from __future__ import annotations

import json

import pytest

from . import keep
from .test_e41_labs import CORPUS

pytest.importorskip("reportlab")

LINES = json.loads((keep.KEEP / "lines.json").read_text())
CASES = json.loads((keep.KEEP / "cases.json").read_text())

# Why the line parser reads a case differently from the release. Each is a ruling of E41.
WHY = {
    "R1": "a fix of E41's first round (fix/e41-labs), reviewed on 3 December 2026 and found intended",
    # first-round changes that are not plainly fixes; the review listed them, they are kept
    # by name so nobody takes them for the rule:
    "R1-marker": "a two-digit number between a name and its value is read as the value, not as a footnote "
                 "marker (LabCorp prints the previous result there); 'WBC 12 5.4' now reads 12 and waits "
                 "to be checked for its missing unit (review, non-blocking 2)",
    "R1-comma-marker": "footnote marks printed '1,2' are read as the number 1.2 since decimal commas are "
                       "read; the value waits to be checked (unit missing), as it did under its unknown name",
    "R1-chemistry-heading": "any heading that is not a part of a urinalysis ends its section: rows under a "
                            "bare 'CHEMISTRY' heading after one are blood tests (they were urine tests)",
}
# Parts of answer-key rows the release had right and today's readers have not: none.
# (case id, "down" | "real", row name) -> why
KNOWN_WORSE: dict[tuple, str] = {}


def test_the_record_is_whole():
    assert len(LINES["aliases"]) == 1050 and len(keep.generated(LINES["aliases"])) == 102543
    assert len(LINES["digests"]) == 8 * len(keep.sample(LINES["aliases"])) == 8 * 4459
    assert len(LINES["lines"]) >= 130 and len(CASES) == 34
    assert sum(len(c["key"]) for c in CASES) == 333
    for c in LINES["lines"]:
        assert ("now" in c) == ("why" in c), c["id"]
        assert c.get("why") is None or c["why"] in WHY, c["id"]
        assert c.get("now") != c["live"], c["id"]
    # a generated row read differently is a first-round fix unless it names another reason
    assert set(LINES.get("changed_why", {})) <= set(LINES["changed"])
    assert set(LINES.get("changed_why", {}).values()) <= set(WHY)
    for c in CASES:
        assert set(c["live"]) == set(keep.modes_of(c)) and c["live"], c["id"]
        for was in c["live"].values():
            assert len(was["parts"]) == len(was["copies"]) == len(c["key"]), c["id"]


def test_hand_made_lines_are_read_as_the_release_read_them():
    wrong = []
    for c in LINES["lines"]:
        got, want = keep.read_lines(c["lines"]), c.get("now", c["live"])
        if got != want:
            wrong.append(f"{c['id']} {c['lines']}\n      read: {got}\n  recorded: {want}"
                         + ("" if "now" in c else "  (as the release read it)"))
    assert not wrong, f"{len(wrong)} of {len(LINES['lines'])} differ:\n" + "\n".join(wrong)


def test_the_lines_read_differently_from_the_release_are_named():
    """What differs is listed, each with its reason; the ones that are not plainly fixes by
    their own names."""
    by = {}
    for c in LINES["lines"]:
        if "now" in c:
            by.setdefault(c["why"], []).append(c["id"])
    assert sorted(by) == sorted(WHY)
    assert by["R1-marker"] == ["adv047", "adv049", "e41r-two-digit-marker"]
    assert by["R1-comma-marker"] == ["adv063", "adv064"]
    assert by["R1-chemistry-heading"] == ["adv094"]
    assert len(by["R1"]) == 39
    assert len(LINES["changed"]) == 420 and not LINES.get("changed_why")   # the generated rows: all "R1"


def test_generated_rows_are_read_as_the_release_read_them():
    """Every 23rd of the reviewer's 102,543 generated rows. LINES["changed"] holds the
    digest of today's reading where it differs from the release's (all of them fixes of
    the first round, reviewed)."""
    was, changed = LINES["digests"], LINES["changed"]
    wrong = []
    for k, (cid, lines) in enumerate(keep.sample(LINES["aliases"])):
        rows = keep.read_lines(lines)
        want = changed.get(str(k), was[8 * k:8 * k + 8])
        if keep.digest(rows) != want:
            wrong.append(f"{cid} {lines}: read {rows}"
                         + (" (recorded as changed in E41)" if str(k) in changed else " (the release read it otherwise)"))
    assert not wrong, f"{len(wrong)} of 4459 differ:\n" + "\n".join(wrong[:40])


def test_no_result_the_release_stored_right_is_lost_changed_or_doubled(harness):
    png = (CORPUS / "P-photo-cbc.png").read_bytes()
    worse, kept, n = [], 0, 0
    for case in CASES:
        for mode in keep.modes_of(case):
            _job, facts = keep.read_file(harness, case, mode, png)
            now, was = keep.judge(case["key"], facts), case["live"][mode]
            n += 1
            kept += sum(p.count("1") for p in was["parts"])
            for line in keep.worse(case["key"], was, now):
                name = line.split(":")[0]
                if not any(k[:2] == (case["id"], mode) and name.startswith(k[2]) for k in KNOWN_WORSE):
                    worse.append(f"{case['id']} [{mode}] {case['file']}: {line}")
    assert n == 61 and kept == 3785   # 27 PDFs both ways, 7 photos with the real replies
    assert not worse, "\n".join(worse)


def test_the_guard_sees_a_lost_a_changed_and_a_doubled_result():
    key = [{"name": "pH", "group": "ph_art", "value": "7.29", "number": 7.29, "unit": None, "flag": "L",
            "date": "2026-10-22"},
           {"name": "Base Excess", "group": None, "value": "-3.8", "number": -3.8, "unit": "mmol/L", "flag": "L",
            "date": "2026-10-22"}]

    def fact(name, group, value, number, unit, flag="L"):
        return {"name_raw": name, "group": group, "value_raw": value, "number": number, "cmp": None,
                "unit_ucum": unit, "flag": flag, "critical": False, "collected": "2026-10-22"}
    was = keep.judge(key, [fact("pH", "ua_ph", "7.29", 7.29, None),
                           fact("Base Excess", "unmapped", "-3.8", -3.8, None)])
    assert was == {"parts": ["1011111", "1110111"], "copies": [1, 1]}
    same = keep.judge(key, [fact("pH", "ph_art", "7.29", 7.29, None),
                            fact("Base Excess", "unmapped", "-3.8", -3.8, "mmol/L")])
    assert keep.worse(key, was, same) == []          # better is not worse
    doubled = keep.judge(key, [fact("pH", "ph_art", "7.29", 7.29, None), fact("pH", "ua_ph", "7.29", 7.29, None),
                               fact("Base  Excess", "unmapped", "- 3.8", None, "mmol/L")])
    assert keep.worse(key, was, doubled) == ["pH 7.29: stored 2 times (the release: 1)",
                                             "Base Excess -3.8: was right and is not now: value"]
    lost = keep.judge(key, [fact("pH", "ph_art", "7.29", 7.29, None)])
    assert keep.worse(key, was, lost) == ["Base Excess -3.8: was right and is not now: stored, test, value, flag, date, critical"]
