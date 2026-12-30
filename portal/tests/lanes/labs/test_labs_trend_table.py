"""Labs reads a results table by where its cells sit, and the model voter
reads a report in pieces (ERRATA E36).

The case: an 11-page Epic MyChart "Result Trends" printout uploaded on
2026-11-23 stored nothing and was called "not a lab report". Its text layer
gives each test's name, range, unit and values on lines of their own, and the
line parser read 245 fragments, none of them a test; the model voter, sent
the whole report in one call, wrote until the gate's 32,768-token ceiling. The
synthetic printout here (tests/lanes/labs/mychart_trend.py, invented values)
is drawn the way that file is drawn.
"""
from __future__ import annotations

import json

import pytest

from balm.lanes.labs.engine import agree as agree_mod
from balm.lanes.labs.engine import modelvoter, parse, pdf_text, pipeline, trend
from balm.lanes.labs.engine.rows import Row
from balm.testing import FakeAI

from . import mychart_trend
from .conftest import wait_job

pytest.importorskip("reportlab")


@pytest.fixture(scope="module")
def printout():
    return mychart_trend.build()


def _keys(rows):
    return {(r.name_raw, r.collected, r.value_raw, r.flag_raw) for r in rows}


def test_the_line_parser_alone_reads_no_test_from_the_printout(printout):
    """The failure as it was: fragments, none of them a known test."""
    pdf, _gold = printout
    rows, _ = parse.parse_pages(pdf_text.to_doc_text(pdf))
    facts = agree_mod.single_voter_rows(rows, sex=None, age_years=None)
    assert not pipeline.looks_like_lab_report(facts)


def test_every_value_is_read_with_its_own_date_unit_range_and_flag(printout):
    pdf, gold = printout
    rows, pages, notes = trend.read_tables(pdf_text.to_doc_text(pdf))
    assert pages == {1, 2, 3}
    assert notes == []
    assert _keys(rows) == {(g["name"], g["collected"], g["value"], g["flag"]) for g in gold}
    facts = agree_mod.single_voter_rows(rows, sex=None, age_years=None)
    by = {(f.group, r.collected): (r, f) for r, f in zip(rows, facts)}
    for g in gold:
        r, f = by[(g["group"], g["collected"])]
        assert f.group == g["group"], g
        assert r.unit_raw and r.unit_raw.startswith(g["unit"]), (g, r.unit_raw)
        assert r.range_raw, g
    # a value whose unit wraps inside its cell is one value, not two
    egfr = sorted((r.collected, r.value_raw, r.unit_raw) for r in rows if r.name_raw == "eGFR")
    assert egfr == [("2024-12-02", ">90.0", "mL/min/1.73 m2"), ("2024-12-09", "58.0", "mL/min/1.73 m2"),
                    ("2024-12-16", ">90.0", "mL/min/1.73 m2")]
    # a date the test was not done on gives no value at all
    assert ("Sodium", "2025-09-20") not in {(r.name_raw, r.collected) for r in rows}


def test_a_footer_across_the_table_is_not_a_result():
    from balm.lanes.labs.engine.pdf_text import Word
    w = lambda t, x, y: Word(t, x, x + 6 * len(t), y, y + 8)  # noqa: E731
    page = [w("Component", 40, 100), w("Apr", 200, 100), w("12,", 220, 100), w("2025", 240, 100),
            w("Aug", 300, 100), w("3,", 320, 100), w("2025", 334, 100),
            w("Sodium", 40, 120), w("140", 200, 120), w("mmol/L", 222, 120),
            w("141", 300, 120), w("mmol/L", 322, 120),
            w("Normal", 40, 131), w("Range:", 80, 131), w("136", 120, 131), w("-", 142, 131), w("145", 150, 131),
            w("Printed", 40, 400), w("by", 90, 400), w("clinic", 110, 400), w("Oct", 300, 400),
            w("1,", 322, 400), w("2025", 336, 400)]
    from balm.lanes.labs.engine.rows import DocText
    rows, pages, notes = trend.read_tables(DocText(pages=[["x"]], n_pages=1, words=[page]))
    assert [(r.name_raw, r.collected, r.value_raw) for r in rows] == [
        ("Sodium", "2025-04-12", "140"), ("Sodium", "2025-08-03", "141")]
    assert [n["kind"] for n in notes] == ["trend_block_not_a_test"]


def test_month_name_collection_dates_are_read():
    assert pdf_text._to_iso("Apr 12, 2025") == "2025-04-12"
    assert pdf_text._to_iso("12 April 2025") == "2025-04-12"
    assert pdf_text._to_iso("Smarch 12, 2025") is None
    m = pdf_text._DATE_LINE_RE.search("Collected on Apr 12, 2025 10:32 AM")
    assert m and pdf_text._to_iso(m.group("d")) == "2025-04-12"


def test_the_model_reads_every_page_in_pieces_and_nothing_is_left_out():
    pages = [("line %d of page %d " % (i, p)) * 3 for p in range(1, 12) for i in range(1)]
    pages = ["\n".join(f"page {p} row {i} " + "x" * 60 for i in range(40)) for p in range(1, 12)]
    work = modelvoter.pieces(pages, limit=6000)
    assert len(work) > 1
    covered = [p for ps, _t in work for p in ps]
    assert sorted(set(covered)) == list(range(1, 12))
    text = "\n".join(t for _ps, t in work)
    for p, page in enumerate(pages, start=1):
        for line in page.split("\n"):
            assert line in text, (p, line)
    assert all(len(t) <= 6000 + 900 for _ps, t in work)  # a part plus its repeated header lines
    # a long page is split at line ends, later parts open with its header
    long_page = "\n".join(["Component Apr 12, 2025 Aug 3, 2025"] + [f"Test {i} 1.{i} mg/dL" for i in range(900)])
    parts = modelvoter.pieces([long_page], limit=6000)
    assert len(parts) > 2 and all(ps == [1] for ps, _t in parts)
    assert all("Component Apr 12, 2025" in t for _ps, t in parts)
    joined = "\n".join(t for _ps, t in parts)
    assert all(f"Test {i} 1.{i} mg/dL" in joined for i in range(900))


def test_each_piece_is_its_own_call_without_thinking_and_a_failed_piece_costs_only_its_pages():
    ai = FakeAI()
    reply = json.dumps({"rows": [{"name": "Sodium", "value": "140", "unit": "mmol/L",
                                  "reference_range": "136-145", "flag": None, "panel": None,
                                  "collected": None, "note": None}]})
    ai.add_script(reply)
    ai.add_script("", fail=True)
    ai.add_script(reply)
    pages = ["\n".join(f"p{p} line {i} " + "y" * 70 for i in range(60)) for p in range(1, 4)]
    rows, failed, n = modelvoter.chat_rows_pages(ai, pages, purpose="labs.extraction", user_id="u_x")
    calls = [c for c in ai.calls if c["method"] == "chat"]
    assert n == 3 and len(calls) == 3
    assert all(c["thinking"] is False and c["json_mode"] for c in calls)
    assert len(failed) == 1 and len(rows) == 2
    for c in calls:
        assert "--- page" in c["messages"][0]["content"]


def test_two_voters_never_match_values_of_different_dates():
    a = [Row(name_raw="Sodium", value_raw="140", unit_raw="mmol/L", collected="2025-04-12"),
         Row(name_raw="Sodium", value_raw="146", unit_raw="mmol/L", collected="2025-08-03")]
    b = [Row(name_raw="Sodium", value_raw="146", unit_raw="mmol/L", collected="2025-04-12"),
         Row(name_raw="Sodium", value_raw="140", unit_raw="mmol/L", collected="2025-08-03")]
    facts = agree_mod.agree(a, b, sex=None, age_years=None)
    mine = [f for f in facts if "model_only" not in f.confirm_reasons]
    assert len(mine) == 2
    assert all("voter_disagreement" in f.confirm_reasons for f in mine)


def _upload(ac, pdf: bytes, name="result-trends.pdf"):
    return ac.post("/api/labs/upload", files={"file": (name, pdf, "application/pdf")})


def test_the_printout_uploads_whole_with_the_ai_reader_off(harness, printout):
    from balm.core import consent as c
    pdf, gold = printout
    ac = harness.login("member")
    c.set_consent(ac.user["id"], "store", True, actor_id=ac.user["id"])
    c.set_consent(ac.user["id"], "ai_processing", False, actor_id=ac.user["id"])
    r = _upload(ac, pdf)
    assert r.status_code == 200, r.text
    out = r.json()["data"][0]
    job = wait_job(ac, out["job_id"])
    assert job["status"] == "done", job
    res = job["result"]
    assert res["status"] == "degraded" and res["facts"] == len(gold)
    got = {(f["group"], f["collected"]) for f in ac.get("/api/labs/results").json()["data"]}
    assert ("na", "2025-10-01") in got and ("k", "2025-10-01") in got  # each test's latest value
    report = ac.get(f"/api/labs/reports/{out['report_id']}").json()["data"]
    assert len(report["facts"]) == len(gold)
    assert {f["collected"] for f in report["facts"]} == {g["collected"] for g in gold}


def test_a_report_the_parser_cannot_read_with_the_ai_down_is_not_called_not_a_lab_report(harness, tmp_path):
    from reportlab.pdfgen import canvas
    path = tmp_path / "odd.pdf"
    cv = canvas.Canvas(str(path))
    cv.drawString(72, 720, "Serum panel")
    cv.drawString(72, 700, "Na+ ............ one hundred forty")
    cv.save()
    ac = harness.login("member")
    harness.fake_ai.fail_next = True
    r = _upload(ac, path.read_bytes(), "odd.pdf")
    job = wait_job(ac, r.json()["data"][0]["job_id"])
    assert job["result"]["error"] == "no_results_read"
