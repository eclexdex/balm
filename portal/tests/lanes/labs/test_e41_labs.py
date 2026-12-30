"""ERRATA E41 (bug hunt of 24 November 2026): Labs fixes, through the real routes.

Every report here is synthetic (invented people, laboratories and values). The model's
replies are correct transcriptions of the synthetic report, so what goes wrong comes from
the code after the model.
"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from .conftest import wait_job

PURPOSE = "labs.extraction"
CORPUS = Path(__file__).parent / "corpus"


# ------------------------------------------------------------------ helpers
def pdf(*pages) -> bytes:
    """A PDF drawn the way report engines draw tables: each cell its own text at its
    column. A page is a list of rows; a row is a string (one cell at x=50) or a list of
    (x, text) cells."""
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(612, 792), invariant=1)
    for rows in pages:
        y = 750
        for row in rows:
            cells = [(50, row)] if isinstance(row, str) else row
            c.setFont("Helvetica", 9)
            for x, text in cells:
                if text:
                    c.drawString(x, y, text)
            y -= 14
        c.showPage()
    c.save()
    return buf.getvalue()


COLS = (50, 230, 290, 340, 420)  # Test | Result | Flag | Units | Reference range


def cells(*texts) -> list:
    return list(zip(COLS, texts))


def mrow(name, value, unit=None, rng=None, flag=None, panel=None, collected=None) -> dict:
    return {"name": name, "value": value, "unit": unit, "reference_range": rng, "flag": flag,
            "panel": panel, "collected": collected, "note": None}


def upload(member, name: str, data: bytes, mime: str):
    r = member.upload("/api/labs/upload", files=[("files", (name, data, mime))])
    assert r.status_code == 200, r.text
    item = r.json()["data"][0]
    job = wait_job(member, item["job_id"], timeout_s=30)
    assert job["status"] == "done", job
    rep = member.get(f"/api/labs/reports/{item['report_id']}").json()["data"]
    return job, rep["facts"], rep["report"]


def read_pdf(harness, member, data: bytes, model_rows: list[dict], name="report.pdf"):
    harness.fake_ai.add_script(json.dumps({"rows": model_rows}), purpose=PURPOSE)
    return upload(member, name, data, "application/pdf")


def read_photo(harness, member, rows_a: list[dict], rows_b: list[dict] | None = None):
    png = (CORPUS / "P-photo-cbc.png").read_bytes()  # the pixels do not matter to the fake model
    harness.fake_ai.add_script(json.dumps(rows_a), purpose=PURPOSE)
    harness.fake_ai.add_script(json.dumps(rows_b if rows_b is not None else rows_a), purpose=PURPOSE)
    return upload(member, "photo.png", png, "image/png")


def results(member) -> dict:
    return {f["group"]: f for f in member.get("/api/labs/results").json()["data"]}


# ============================================================ 1 added-analyte-aliases-shadowed
def test_ca_plus_plus_is_ionized_calcium_and_k_plus_is_still_potassium():
    from balm.lanes.labs.engine import analytes
    assert [a.key for a in analytes.lookup_alias("Ca++")] == ["ca_ion"]
    assert [a.key for a in analytes.lookup_alias("K+")] == ["k"]
    assert [a.key for a in analytes.lookup_alias("Na+")] == ["na"]
    assert [a.key for a in analytes.lookup_alias("Ca")] == ["ca", "ca_molar"]


def test_ph_is_the_urine_ph_unless_a_section_names_the_specimen():
    from balm.lanes.labs.engine import analytes
    assert [a.key for a in analytes.lookup_alias("pH")] == ["ua_ph"]  # no section: as before
    assert {a.key for a in analytes.lookup_alias("pH", specimen="blood")} == {"ua_ph", "ph_art"}


ABG = pdf([
    "SYNTHETIC MEDICAL CENTER - ARTERIAL BLOOD GAS",
    "Patient: TEST MEMBER ONE",
    "Collected: 10/22/2026",
    cells("Test", "Result", "Flag", "Units", "Reference Range"),
    cells("pH", "7.29", "L", "", "7.35-7.45"),
    cells("pCO2", "52", "H", "mmHg", "35-45"),
    cells("Ca++", "1.12", "", "mmol/L", "1.12-1.32"),
])
ABG_ROWS = [mrow("pH", "7.29", None, "7.35-7.45", "L", "Arterial Blood Gas", "2026-10-22"),
            mrow("pCO2", "52", "mmHg", "35-45", "H", "Arterial Blood Gas", "2026-10-22"),
            mrow("Ca++", "1.12", "mmol/L", "1.12-1.32", None, "Arterial Blood Gas", "2026-10-22")]


def test_blood_gas_ph_and_ionized_calcium_are_their_own_tests(harness):
    member = harness.login("member")
    job, facts, _ = read_pdf(harness, member, ABG, ABG_ROWS, "abg.pdf")
    by_name = {f["name_raw"]: f for f in facts}
    ph, ica = by_name["pH"], by_name["Ca++"]
    assert ph["group"] == "ph_art", ph
    assert ph["panel"] != "Urinalysis"
    assert ph["flag"] == "L" and ph["critical"] is False
    assert ica["group"] == "ca_ion", ica
    assert ica["critical"] is False and ica["flag"] not in ("L", "LL")
    # the two readers read the same tests: nothing is held as read once only
    assert "model_only" not in ph["confirm_reasons"] and "model_only" not in ica["confirm_reasons"]
    latest = results(member)
    assert "ca" not in latest and "ua_ph" not in latest
    assert member.get("/api/labs/summary").json()["data"]["critical"] == 0


def test_a_urinalysis_ph_stays_the_urine_ph(harness):
    member = harness.login("member")
    data = pdf([
        "SYNTHETIC CLINIC LABORATORY",
        "Collected: 10/22/2026",
        "URINALYSIS",
        cells("pH", "6.0", "", "", "5.0-8.0"),
        cells("Specific Gravity", "1.015", "", "", "1.005-1.030"),
    ])
    rows = [mrow("pH", "6.0", None, "5.0-8.0", None, "Urinalysis", "2026-10-22"),
            mrow("Specific Gravity", "1.015", None, "1.005-1.030", None, "Urinalysis", "2026-10-22")]
    job, facts, _ = read_pdf(harness, member, data, rows, "ua.pdf")
    ph = next(f for f in facts if f["name_raw"] == "pH")
    assert ph["group"] == "ua_ph" and ph["critical"] is False and not ph["needs_confirm"], ph


# ======================================= 2 + 4 urine results filed under blood tests
UA_PHOTO = [mrow("Protein", "Trace", None, "Negative", "A", "Urinalysis", "2026-10-08"),
            mrow("Glucose", "Negative", None, "Negative", None, "Urinalysis", "2026-10-08"),
            mrow("Leukocytes", "2+", None, "Negative", "A", "Urinalysis", "2026-10-08"),
            mrow("Creatinine", "85", "mg/dL", "20-320", None, "Urine Albumin/Creatinine", "2026-10-08")]


def test_photo_of_a_urinalysis_files_urine_tests(harness):
    member = harness.login("member")
    job, facts, _ = read_photo(harness, member, UA_PHOTO)
    groups = {f["name_raw"]: f["group"] for f in facts}
    assert groups["Protein"] == "ua_prot"
    assert groups["Glucose"] == "ua_glu"
    assert groups["Leukocytes"] in ("ua_le", "ua_wbc")
    assert groups["Creatinine"] == "creat_urine"
    blood = {"tp", "wbc", "creat_serum", "glu_serum"}
    assert not blood & {f["group"] for f in facts}
    assert not blood & set(results(member))
    prot = next(f for f in facts if f["name_raw"] == "Protein")
    assert prot["range_text"] == "Negative"  # the report's range, not the serum table's 6.4 - 8.3


def test_urine_words_with_no_panel_are_urine_tests(harness):
    member = harness.login("member")
    rows = [mrow("Protein", "Trace"), mrow("Glucose", "Negative"), mrow("Bilirubin", "Negative"),
            mrow("WBC", "21-50", "/HPF")]
    job, facts, _ = read_photo(harness, member, rows)
    groups = {f["name_raw"]: f["group"] for f in facts}
    assert groups == {"Protein": "ua_prot", "Glucose": "ua_glu", "Bilirubin": "ua_bili",
                      "WBC": "ua_wbc"}, groups


def test_a_word_on_a_test_that_is_a_number_waits_to_be_checked(harness):
    member = harness.login("member")
    job, facts, _ = read_photo(harness, member, [mrow("Platelets", "Clumped"),
                                                 mrow("Hemoglobin", "13.9", "g/dL", "12.0-15.5")])
    plt = next(f for f in facts if f["name_raw"] == "Platelets")
    assert plt["group"] == "plt" and plt["needs_confirm"] is True
    assert "word_result" in plt["confirm_reasons"]
    hgb = next(f for f in facts if f["name_raw"] == "Hemoglobin")
    assert hgb["needs_confirm"] is False  # a number on a number test is accepted as before


def test_a_pdf_urine_row_the_model_reads_under_a_urinalysis_panel(harness):
    """A urinalysis the parser cannot place in a section (no heading it knows): the model
    names the panel, so the model's rows are urine; the agreed word results are urine."""
    member = harness.login("member")
    data = pdf([
        "SYNTHETIC CLINIC LABORATORY",
        "Collected: 10/08/2026",
        cells("Protein", "Trace", "", "", "Negative"),
        cells("Glucose", "Negative", "", "", "Negative"),
        cells("Creatinine, Urine", "85", "", "mg/dL", "20-320"),
    ])
    rows = [mrow("Protein", "Trace", None, "Negative", None, "Urinalysis", "2026-10-08"),
            mrow("Glucose", "Negative", None, "Negative", None, "Urinalysis", "2026-10-08"),
            mrow("Creatinine, Urine", "85", "mg/dL", "20-320", None, "Urinalysis", "2026-10-08")]
    job, facts, _ = read_pdf(harness, member, data, rows, "ua2.pdf")
    by = {f["name_raw"]: f for f in facts}
    assert by["Protein"]["group"] == "ua_prot" and not by["Protein"]["needs_confirm"], by["Protein"]
    assert by["Glucose"]["group"] == "ua_glu" and not by["Glucose"]["needs_confirm"], by["Glucose"]
    assert by["Creatinine, Urine"]["group"] == "creat_urine", by


# ============================================================ 3 intake-leaks-db-connections
def _three_page_pdf() -> bytes:
    pages = []
    for p in range(3):
        rows = ["Collected: 11/20/2026"]
        rows += [f"Sodium {135 + i % 9} mmol/L 136-145   synthetic line {p}-{i} padding padding"
                 for i in range(50)]  # a few thousand characters a page: one piece per page
        pages.append(rows)
    return pdf(*pages)


def test_reading_reports_with_the_ai_reader_does_not_keep_connections(harness):
    """The AI client audits every call from the thread that makes it (ai._audit_call opens
    that thread's database connection). Reading a report used to start a new pool of
    threads, and each left its connection open for good: three per report here."""
    from balm.core import ai as ai_mod
    from balm.core import db
    from balm.lanes.labs.engine import modelvoter

    fake = harness.fake_ai
    plain_chat = fake.chat

    def chat_with_audit(messages, **kw):
        res = plain_chat(messages, **kw)
        ai_mod._audit_call(kw["user_id"], kw["purpose"], res.model, 1.0, True, 10, 5)
        return res

    fake.chat = chat_with_audit
    try:
        member = harness.login("member")
        reply = json.dumps({"rows": [mrow("Sodium", "140", "mmol/L", "136-145")]})
        data = _three_page_pdf()
        for _ in range(3):
            fake.add_script(reply, purpose=PURPOSE)
        upload(member, "warm.pdf", data, "application/pdf")  # the pool's threads start here
        before = len(db._ALL)
        for n in range(8):
            for _ in range(3):
                fake.add_script(reply, purpose=PURPOSE)
            job, _facts, _rep = upload(member, f"r{n}.pdf", data, "application/pdf")
            assert job["result"]["status"] == "done", job
        grown = len(db._ALL) - before
        # bounded by the standing pool, however many reports are read (it was 24 here)
        assert grown <= 2 * modelvoter.PIECE_WORKERS, grown
        chats = [c for c in fake.calls if c["method"] == "chat" and c["purpose"] == PURPOSE]
        assert len(chats) >= 27  # every piece of every report was still read
    finally:
        fake.chat = plain_chat


def test_one_report_has_at_most_three_pieces_in_flight():
    import threading
    import time

    from balm.lanes.labs.engine import modelvoter

    lock = threading.Lock()
    state = {"now": 0, "most": 0}

    class SlowAI:
        def chat(self, messages, **kw):
            with lock:
                state["now"] += 1
                state["most"] = max(state["most"], state["now"])
            time.sleep(0.03)
            with lock:
                state["now"] -= 1

            class R:
                text = json.dumps({"rows": [mrow("Sodium", "140", "mmol/L")]})
            return R()

    pages = [("x" * 5000) for _ in range(7)]  # one piece a page
    rows, failed, n = modelvoter.chat_rows_pages(SlowAI(), pages, purpose=PURPOSE, user_id="u_x")
    assert n == 7 and not failed and len(rows) == 7
    assert 1 <= state["most"] <= modelvoter.PIECE_WORKERS


# ============================================================ 6 undated-result-never-latest
UNDATED = pdf([
    "Synthetic Regional Laboratory",
    "Patient: TEST MEMBER ONE",
    cells("Glucose", "252", "H", "mg/dL", "70-99"),
    cells("Potassium", "6.1", "H", "mmol/L", "3.5-5.1"),
])


def test_a_new_result_whose_date_was_not_read_is_the_latest(harness):
    member = harness.login("member")
    r = member.post("/api/labs/manual", json={"collected_at": "2024-03-01", "rows": [
        {"name": "Glucose", "value": "88", "unit": "mg/dL"},
        {"name": "Potassium", "value": "4.2", "unit": "mmol/L"}]})
    assert r.status_code == 201
    rows = [mrow("Glucose", "252", "mg/dL", "70-99", "H"), mrow("Potassium", "6.1", "mmol/L", "3.5-5.1", "H")]
    job, facts, report = read_pdf(harness, member, UNDATED, rows, "undated.pdf")
    assert job["result"]["needs_confirm"] == 0 and report["collected_at"] is None
    latest = results(member)
    assert latest["glu_serum"]["number"] == 252.0 and latest["k"]["number"] == 6.1
    # no change is worked out against (or for) a value whose date is unknown
    assert latest["glu_serum"]["delta"] is None and latest["k"]["delta"] is None
    s = member.get("/api/labs/summary").json()["data"]
    assert s["out_of_range"] == 2 and s["in_range"] == 0
    series = member.get("/api/labs/analytes/glu_serum").json()["data"]["facts"]
    assert all(f["delta"] is None for f in series)
    assert [f["number"] for f in series] == [88.0, 252.0]  # placed by the day it came in


def test_a_dated_value_is_compared_with_the_dated_one_before_it_not_an_undated_one(harness):
    member = harness.login("member")
    for day, value in (("2024-03-01", "88"), ("2025-06-01", "99")):
        r = member.post("/api/labs/manual", json={"collected_at": day, "rows": [
            {"name": "Glucose", "value": value, "unit": "mg/dL"}]})
        assert r.status_code == 201
    rows = [mrow("Glucose", "252", "mg/dL", "70-99", "H"), mrow("Potassium", "6.1", "mmol/L", "3.5-5.1", "H")]
    read_pdf(harness, member, UNDATED, rows, "undated2.pdf")
    series = member.get("/api/labs/analytes/glu_serum").json()["data"]["facts"]
    by = {f["number"]: f for f in series}
    assert by[99.0]["delta"]["prev_value"] == 88.0 and by[99.0]["delta"]["direction"] == "up"
    assert by[252.0]["delta"] is None and by[88.0]["delta"] is None
    assert results(member)["glu_serum"]["number"] == 252.0


# ============================================================ 5 known layout defects
def _no_model_only(facts):
    return [f for f in facts if "model_only" in f["confirm_reasons"]]


def test_quest_site_code_column_keeps_each_unit(harness):
    member = harness.login("member")
    data = pdf([
        "Synthetic Diagnostics",
        "Collected: 10/14/2026 / 07:40 EDT",
        [(40, "Test Name"), (250, "In Range"), (310, "Out Of Range"), (390, "Reference Range"), (545, "Lab")],
        [(40, "COMPREHENSIVE METABOLIC PANEL")],
        [(44, "GLUCOSE"), (310, "108 H"), (390, "65-99 mg/dL"), (545, "SY")],
        [(44, "SODIUM"), (250, "141"), (390, "135-146 mmol/L"), (545, "SY")],
        [(44, "EGFR"), (250, "74"), (390, "> OR = 60 mL/min/1.73m2"), (545, "SY")],
    ])
    rows = [mrow("GLUCOSE", "108", "mg/dL", "65-99", "H", None, "2026-10-14"),
            mrow("SODIUM", "141", "mmol/L", "135-146", None, None, "2026-10-14"),
            mrow("EGFR", "74", "mL/min/1.73m2", "> OR = 60", None, None, "2026-10-14")]
    job, facts, _ = read_pdf(harness, member, data, rows, "quest.pdf")
    by = {f["group"]: f for f in facts}
    assert by["glu_serum"]["unit_ucum"] == "mg/dL" and by["glu_serum"]["range_raw"] == "65-99"
    assert by["na"]["unit_ucum"] == "mmol/L" and not by["na"]["needs_confirm"]
    assert by["egfr"]["unit_ucum"] == "mL/min/{1.73_m2}"
    assert not any("unit_missing" in f["confirm_reasons"] for f in facts)
    assert not _no_model_only(facts)


def test_labcorp_previous_result_column_is_not_the_current_value(harness):
    member = harness.login("member")
    head = [(40, "Test"), (220, "Current Result and Flag"), (330, "Previous Result and Date"),
            (440, "Units"), (500, "Reference Interval")]

    def r(name, cur, flag, prev, unit, ref):
        return [(44, name), (220, cur), (262, flag), (330, prev), (370, "03/02/2026"), (440, unit), (500, ref)]
    data = pdf([
        "synthcorp", "Date collected: 10/14/2026 0830 Local", head,
        r("Glucose 01", "112", "High", "97", "mg/dL", "70-99"),
        r("BUN 01", "19", "", "15", "mg/dL", "6-24"),
        r("eGFR", "61", "", "71", "mL/min/1.73", ">59"),
        r("HDL Cholesterol 01", "44", "", "47", "mg/dL", ">39"),
    ])
    rows = [mrow("Glucose", "112", "mg/dL", "70-99", "H", None, "2026-10-14"),
            mrow("BUN", "19", "mg/dL", "6-24", None, None, "2026-10-14"),
            mrow("eGFR", "61", "mL/min/1.73", ">59", None, None, "2026-10-14"),
            mrow("HDL Cholesterol", "44", "mg/dL", ">39", None, None, "2026-10-14")]
    job, facts, _ = read_pdf(harness, member, data, rows, "labcorp.pdf")
    facts = [f for f in facts if f["group"] != "unmapped"]  # header lines: entry 12
    got = {f["group"]: f["number"] for f in facts}
    assert got == {"glu_serum": 112.0, "bun": 19.0, "egfr": 61.0, "hdl": 44.0}, got
    assert all(f["collected"] == "2026-10-14" for f in facts)
    assert all(f["unit_ucum"] for f in facts), [f["unit_raw"] for f in facts]
    assert not _no_model_only(facts)
    bun = next(f for f in facts if f["group"] == "bun")
    assert bun["name_raw"] == "BUN" and not bun["needs_confirm"]


def test_decimal_commas_and_a_day_first_date_are_read(harness):
    member = harness.login("member")
    head = [(44, "Test"), (220, "Result"), (285, "Unit"), (355, "Reference range"), (475, "Flag")]
    data = pdf([
        "Synthetic Clinical Laboratory - Laboratory report",
        "Sample collected: 12.10.2026 07:45",
        head,
        [(44, "Potassium"), (220, "4,3"), (285, "mmol/L"), (355, "3,5 - 5,1")],
        [(44, "Cholesterol, total"), (220, "5,6"), (285, "mmol/L"), (355, "< 5,0"), (475, "H")],
        [(44, "Haematocrit"), (220, "0,39"), (285, "L/L"), (355, "0,36 - 0,46")],
        [(44, "Sodium"), (220, "139"), (285, "mmol/L"), (355, "136 - 145")],
    ])
    rows = [mrow("Potassium", "4,3", "mmol/L", "3,5 - 5,1", None, None, "2026-10-12"),
            mrow("Cholesterol, total", "5,6", "mmol/L", "< 5,0", "H", None, "2026-10-12"),
            mrow("Haematocrit", "0,39", "L/L", "0,36 - 0,46", None, None, "2026-10-12"),
            mrow("Sodium", "139", "mmol/L", "136 - 145", None, None, "2026-10-12")]
    job, facts, report = read_pdf(harness, member, data, rows, "euro.pdf")
    assert report["collected_at"] == "2026-10-12"
    by = {f["group"]: f for f in facts}
    assert by["k"]["number"] == 4.3 and by["k"]["range_low"] == 3.5 and by["k"]["range_high"] == 5.1
    assert by["k"]["flag"] is None and by["k"]["compared"] == "range"
    assert by["chol"]["number"] == 5.6 and by["chol"]["flag"] == "H" and by["chol"]["flag_printed"] == "H"
    assert by["chol"]["range_unit"] == "mg/dL" and by["chol"]["range_high"] == pytest.approx(193.35)
    assert by["hct"]["canonical_value"] == pytest.approx(39.0) and by["hct"]["canonical_unit"] == "%"
    assert all(f["collected"] == "2026-10-12" for f in facts)
    assert not _no_model_only(facts)


def test_decimal_comma_precision_is_kept_when_two_readings_are_compared():
    from balm.lanes.labs.engine import values
    from balm.lanes.labs.engine.normalize import numbers_agree
    assert values.decimals("4,3") == 1 and values.decimals("1,92") == 2 and values.decimals("1,234") == 0
    assert not numbers_agree(4.3, 4.8, values.decimals("4,3"), values.decimals("4,8"))
    rr, ok = values.parse_range("1,000 - 5,000")
    assert ok and (rr["low"], rr["high"]) == (1000.0, 5000.0)  # thousands stay thousands


def test_a_chemistry_panel_after_a_urinalysis_is_blood(harness):
    member = harness.login("member")
    head = [(44, "Test"), (220, "Result"), (300, "Flag"), (340, "Units"), (420, "Reference Range")]

    def r(name, v, flag, unit, ref):
        return [(44, name), (220, v), (300, flag), (340, unit), (420, ref)]
    data = pdf([
        "SYNTHETIC HEALTH SYSTEM LABORATORY", "Collected: 10/14/2026 09:10", head,
        [(40, "URINALYSIS, COMPLETE")],
        r("Glucose", "Negative", "", "", "Negative"),
        r("Protein", "Trace", "A", "", "Negative"),
        r("WBC", "6-10", "H", "/HPF", "0-5"),
        [(40, "BASIC METABOLIC PANEL")],
        r("Glucose", "97", "", "mg/dL", "70-99"),
        r("Protein, Total", "6.9", "", "g/dL", "6.1-8.1"),
    ])
    U1, B = "URINALYSIS, COMPLETE", "BASIC METABOLIC PANEL"
    rows = [mrow("Glucose", "Negative", None, "Negative", None, U1, "2026-10-14"),
            mrow("Protein", "Trace", None, "Negative", "A", U1, "2026-10-14"),
            mrow("WBC", "6-10", "/HPF", "0-5", "H", U1, "2026-10-14"),
            mrow("Glucose", "97", "mg/dL", "70-99", None, B, "2026-10-14"),
            mrow("Protein, Total", "6.9", "g/dL", "6.1-8.1", None, B, "2026-10-14")]
    job, facts, _ = read_pdf(harness, member, data, rows, "ua-bmp.pdf")
    got = sorted((f["group"], f["value_raw"].lower()) for f in facts)
    assert got == [("glu_serum", "97"), ("tp", "6.9"), ("ua_glu", "negative"), ("ua_prot", "trace"),
                   ("ua_wbc", "6-10")], got
    assert not _no_model_only(facts)
    wbc = next(f for f in facts if f["group"] == "ua_wbc")
    assert wbc["unit_ucum"] == "/[HPF]" and wbc["flag"] == "H"


def test_cerner_collected_date_time_is_read(harness):
    member = harness.login("member")
    data = pdf([
        "SYNTHETIC REGIONAL MEDICAL CENTER",
        "Collected Date/Time: 10/13/2026 06:30 EDT",
        "Received Date/Time: 10/13/2026 06:52 EDT",
        cells("Sodium", "137", "", "mmol/L", "136-145"),
        cells("Potassium", "3.4", "L", "mmol/L", "3.5-5.1"),
    ])
    rows = [mrow("Sodium", "137", "mmol/L", "136-145", None, None, "2026-10-13"),
            mrow("Potassium", "3.4", "mmol/L", "3.5-5.1", "L", None, "2026-10-13")]
    job, facts, report = read_pdf(harness, member, data, rows, "cerner.pdf")
    assert report["collected_at"] == "2026-10-13"
    assert [f["collected"] for f in facts] == ["2026-10-13", "2026-10-13"]


# ============================================================ 15 abnormal flag on a word result
def test_a_printed_abnormal_flag_beside_a_word_result_is_kept():
    from balm.lanes.labs.engine import parse
    from balm.lanes.labs.engine.rows import DocText
    dt = DocText(pages=[["URINALYSIS", "Protein Trace A Negative", "Leukocyte Esterase 1+ A Negative",
                         "Glucose Negative Negative"]])
    rows, _ = parse.parse_pages(dt)
    by = {r.name_raw: r for r in rows}
    assert (by["Protein"].flag_raw, by["Protein"].range_raw) == ("A", "Negative")
    assert (by["Leukocyte Esterase"].flag_raw, by["Leukocyte Esterase"].range_raw) == ("A", "Negative")
    assert (by["Glucose"].flag_raw, by["Glucose"].range_raw) == (None, "Negative")


def labs_tile(member) -> dict:
    return next(c for c in member.get("/api/home/cards").json()["data"]["cards"] if c["kind"] == "labs")


def set_ai(member, on: bool):
    from balm.core import consent as c
    c.set_consent(member.user["id"], "ai_processing", on, actor_id=member.user["id"])


# ============================================================ 7 model-only number, critical badge
def test_a_number_only_the_model_gave_and_the_report_never_printed_is_not_stored(harness):
    member = harness.login("member")
    data = pdf(["Synthetic Laboratory", "Collected: 11/02/2026",
                cells("Sodium", "140", "", "mmol/L", "136-145"),
                cells("Chloride", "101", "", "mmol/L", "98-107")])
    rows = [mrow("Sodium", "140", "mmol/L", "136-145"), mrow("Chloride", "101", "mmol/L", "98-107"),
            mrow("Potassium", "7.4", "mmol/L", "3.5-5.1", "HH")]
    job, facts, report = read_pdf(harness, member, data, rows, "made-up.pdf")
    assert {f["group"] for f in facts} == {"na", "cl"}
    assert any(n["kind"] == "model_value_not_printed" for n in report["notes"])
    s = member.get("/api/labs/summary").json()["data"]
    assert s["critical"] == 0 and s["critical_to_check"] == 0
    assert labs_tile(member)["badge"]["text"] != "critical value"


def test_a_row_only_the_model_read_is_kept_when_its_value_is_printed(harness):
    member = harness.login("member")
    data = pdf(["Synthetic Laboratory", "Collected: 11/02/2026",
                cells("Sodium", "140", "", "mmol/L", "136-145"),
                "Potassium.........4.1 mmol/L (3.5-5.1)"])  # a line the parser does not read
    rows = [mrow("Sodium", "140", "mmol/L", "136-145"), mrow("Potassium", "4.1", "mmol/L", "3.5-5.1")]
    job, facts, _ = read_pdf(harness, member, data, rows, "kept.pdf")
    k = next(f for f in facts if f["group"] == "k")
    assert "model_only" in k["confirm_reasons"] and k["number"] == 4.1


def test_a_critical_value_waiting_to_be_checked_is_said_as_one(harness):
    member = harness.login("member")
    set_ai(member, False)  # read once only: every value waits to be checked
    try:
        data = pdf(["Synthetic Laboratory", "Collected: 11/02/2026",
                    cells("Potassium", "7.4", "", "mmol/L", "3.5-5.1")])
        r = member.upload("/api/labs/upload", files=[("files", ("k.pdf", data, "application/pdf"))])
        job = wait_job(member, r.json()["data"][0]["job_id"], timeout_s=30)
        assert job["result"]["degraded"] is True
        s = member.get("/api/labs/summary").json()["data"]
        assert s["critical"] == 0 and s["critical_to_check"] == 1
        assert labs_tile(member)["badge"] == {"text": "critical value to check", "tone": "fail"}
    finally:
        set_ai(member, True)


# ============================================================ 10 status words from the model
def test_status_words_from_the_model_are_not_results(harness):
    member = harness.login("member")
    rows = [mrow("Vitamin D, 25-Hydroxy", "Pending", "ng/mL", "30-100"),
            mrow("Ferritin", "Pending", "ng/mL", "15-150"), mrow("Vitamin B12", "TNP", "pg/mL", "232-1245"),
            mrow("Hemoglobin", "13.1", "g/dL", "12.0-15.5")]
    job, facts, _ = read_photo(harness, member, rows)
    assert [f["group"] for f in facts] == ["hgb"]
    from balm.lanes.labs.engine import modelvoter
    assert "Pending" in modelvoter._CHAT_PROMPT and all("Pending" in p for p in modelvoter._VISION_PROMPTS)


# ============================================================ 11 unitless tests charted
def test_inr_with_no_unit_is_charted_and_its_change_worked_out(harness):
    member = harness.login("member")
    for day, v in (("2026-09-01", "2.1"), ("2026-10-01", "2.8"), ("2026-11-01", "3.6")):
        r = member.post("/api/labs/manual", json={"collected_at": day, "rows": [{"name": "INR", "value": v}]})
        assert r.status_code == 201
    series = member.get("/api/labs/analytes/inr").json()["data"]["facts"]
    assert [f["canonical_value"] for f in series] == [2.1, 2.8, 3.6]
    assert all(f["canonical_unit"] is None and f["range_unit"] is None for f in series)
    assert series[-1]["delta"]["direction"] == "up" and series[-1]["delta"]["prev_value"] == 2.8
    assert results(member)["inr"]["delta"]["pct"] == pytest.approx(28.6)


# ============================================================ 13 two dates on a header line
def test_two_dates_on_a_header_line_are_not_a_results_table(harness):
    member = harness.login("member")
    data = pdf([
        "Synthetic Reference Laboratory", "Patient: TEST MEMBER ONE",
        [(40, "Date Collected: 04/12/2025"), (230, "Date Reported: 04/14/2025")],
        cells("TESTS", "RESULT", "FLAG", "UNITS", "REFERENCE INTERVAL"),
        cells("Glucose", "101", "High", "mg/dL", "65-99"),
        cells("HDL Cholesterol", "52", "", "mg/dL", ">39"),
        cells("Triglycerides", "165", "High", "mg/dL", "<150"),
        cells("Sodium", "139", "", "mmol/L", "134-144"),
    ])
    rows = [mrow("Glucose", "101", "mg/dL", "65-99", "H", None, "2025-04-12"),
            mrow("HDL Cholesterol", "52", "mg/dL", ">39", None, None, "2025-04-12"),
            mrow("Triglycerides", "165", "mg/dL", "<150", "H", None, "2025-04-12"),
            mrow("Sodium", "139", "mmol/L", "134-144", None, None, "2025-04-12")]
    job, facts, _ = read_pdf(harness, member, data, rows, "two-dates.pdf")
    got = sorted((f["group"], f["number"], f["collected"]) for f in facts)
    assert got == [("glu_serum", 101.0, "2025-04-12"), ("hdl", 52.0, "2025-04-12"),
                   ("na", 139.0, "2025-04-12"), ("trig", 165.0, "2025-04-12")], got
    assert not any(f["needs_confirm"] for f in facts)
    assert results(member)["hdl"]["number"] == 52.0


def test_a_named_dates_row_still_heads_a_results_table():
    from balm.lanes.labs.engine import parse
    from balm.lanes.labs.engine.rows import DocText
    rows, _ = parse.parse_pages(DocText(pages=[["Test 03/14/26 06/15/26 09/28/26 Units",
                                                "Glucose 102 95 88 mg/dL"]]))
    assert [(r.value_raw, r.collected) for r in rows] == [
        ("102", "2026-03-14"), ("95", "2026-06-15"), ("88", "2026-09-28")]
    rows, _ = parse.parse_pages(DocText(pages=[["04/12/2025 04/14/2025", "Glucose 101 mg/dL 65-99"]]))
    assert [(r.value_raw, r.collected) for r in rows] == [("101", None)]


# ============================================================ 14 a number in a test's name
def test_a_number_in_a_test_name_is_not_its_value():
    from balm.lanes.labs.engine import parse
    from balm.lanes.labs.engine.rows import DocText
    rows, _ = parse.parse_pages(DocText(pages=[[
        "CA 125 41.2 H U/mL <35.0", "CA 27.29 22.4 U/mL <38.6", "eGFR CKD-EPI 2021 74 mL/min/1.73m2 >59",
        "Ca 9.6 mg/dL 8.6-10.3", "Vitamin D 25 OH 32 ng/mL 30-100"]]))
    got = [(r.name_raw, r.value_raw) for r in rows]
    assert got == [("CA 125", "41.2"), ("CA 27.29", "22.4"), ("eGFR CKD-EPI 2021", "74"),
                   ("Ca", "9.6"), ("Vitamin D 25 OH", "32")], got


# ============================================================ 18 + 31 spreadsheets
def test_the_model_double_check_of_a_csv_reads_the_file_itself(harness):
    member = harness.login("member")
    csv_bytes = (b"Test,Last value,This value,Units,Reference range,Date\n"
                 b"Glucose,92,248,mg/dL,70-99,2026-11-02\n"
                 b"Potassium,4.1,6.4,mmol/L,3.5-5.1,2026-11-02\n")
    rows = [mrow("Glucose", "248", "mg/dL", "70-99", None, None, "2026-11-02"),
            mrow("Potassium", "6.4", "mmol/L", "3.5-5.1", None, None, "2026-11-02")]
    before = len(harness.fake_ai.calls)
    harness.fake_ai.add_script(json.dumps({"rows": rows}), purpose=PURPOSE)
    job, facts, _ = upload(member, "export.csv", csv_bytes, "text/csv")
    prompt = harness.fake_ai.calls[before]["messages"][0]["content"]
    assert "248" in prompt and "6.4" in prompt  # the file's own text, not the reader's rows
    by = {f["group"]: f for f in facts if "model_only" not in f["confirm_reasons"]}
    assert by["glu_serum"]["needs_confirm"] and "voter_disagreement" in by["glu_serum"]["confirm_reasons"]
    assert sorted(c["value"] for c in by["glu_serum"]["candidates"]) == ["248", "92"]


def test_a_tab_separated_file_is_read_and_an_empty_one_is_not_done(harness):
    member = harness.login("member")
    tsv = b"Test\tResult\tUnits\tReference range\nGlucose\t248\tmg/dL\t70-99\nPotassium\t6.4\tmmol/L\t3.5-5.1\n"
    harness.fake_ai.add_script(json.dumps({"rows": [mrow("Glucose", "248", "mg/dL", "70-99"),
                                                    mrow("Potassium", "6.4", "mmol/L", "3.5-5.1")]}),
                               purpose=PURPOSE)
    job, facts, _ = upload(member, "results.tsv", tsv, "text/tab-separated-values")
    assert sorted((f["group"], f["number"]) for f in facts) == [("glu_serum", 248.0), ("k", 6.4)]
    assert not any(f["needs_confirm"] for f in facts)
    harness.fake_ai.add_script(json.dumps({"rows": []}), purpose=PURPOSE)
    job, facts, report = upload(member, "empty.csv", b"Notes\nnothing here\n", "text/csv")
    assert job["result"]["status"] == "needs_review" and job["result"]["error"] == "no_results_read"
    assert job["result"]["kind"] == "csv" and not facts


# ============================================================ 19 + 32 dates of a file with several
def test_two_reports_in_one_pdf_keep_their_own_dates(harness):
    member = harness.login("member")
    data = pdf([
        "SYNTHETIC LAB A", "Collected: 10/02/2026",
        cells("Glucose", "104", "H", "mg/dL", "70-99"), cells("Potassium", "4.6", "", "mmol/L", "3.5-5.1"),
        "SYNTHETIC LAB B", "Collected: 10/20/2026",
        cells("Glucose", "131", "H", "mg/dL", "70-99"), cells("Potassium", "5.4", "H", "mmol/L", "3.5-5.1"),
    ])
    rows = [mrow("Glucose", "104", "mg/dL", "70-99", "H", None, "2026-10-02"),
            mrow("Potassium", "4.6", "mmol/L", "3.5-5.1", None, None, "2026-10-02"),
            mrow("Glucose", "131", "mg/dL", "70-99", "H", None, "2026-10-20"),
            mrow("Potassium", "5.4", "mmol/L", "3.5-5.1", "H", None, "2026-10-20")]
    job, facts, report = read_pdf(harness, member, data, rows, "two-labs.pdf")
    got = sorted((f["group"], f["number"], f["collected"]) for f in facts)
    assert got == [("glu_serum", 104.0, "2026-10-02"), ("glu_serum", 131.0, "2026-10-20"),
                   ("k", 4.6, "2026-10-02"), ("k", 5.4, "2026-10-20")], got
    assert not any(f["needs_confirm"] for f in facts)
    assert report["collected_at"] == "2026-10-20" and report["collected_first"] == "2026-10-02"
    assert results(member)["glu_serum"]["number"] == 131.0


def test_a_cumulative_printout_is_dated_by_its_newest_results(harness):
    member = harness.login("member")
    data = pdf([
        "PATIENT HEALTH PORTAL - LAB TRENDS",
        "Test 03/14/26 06/15/26 09/28/26 Units",
        "Glucose 102 95 88 mg/dL",
        "Sodium 140 138 141 mmol/L",
    ])
    rows = [mrow("Glucose", v, "mg/dL", None, None, None, d) for v, d in
            (("102", "2026-03-14"), ("95", "2026-06-15"), ("88", "2026-09-28"))]
    rows += [mrow("Sodium", v, "mmol/L", None, None, None, d) for v, d in
             (("140", "2026-03-14"), ("138", "2026-06-15"), ("141", "2026-09-28"))]
    job, facts, report = read_pdf(harness, member, data, rows, "trends.pdf")
    assert report["collected_at"] == "2026-09-28" and report["collected_first"] == "2026-03-14"
    assert member.get("/api/labs/summary").json()["data"]["latest_panel_date"] == "2026-09-28"


# ============================================================ 21 unit table gaps
def test_esr_superscript_counts_and_hcg_units_are_known(harness):
    member = harness.login("member")
    r = member.post("/api/labs/manual", json={"collected_at": "2026-10-19", "rows": [
        {"name": "ESR", "value": "38", "unit": "mm/hr", "range": "0-30"},
        {"name": "Sed Rate", "value": "22", "unit": "mm/h", "range": "0-30"},
        {"name": "Platelets", "value": "28", "unit": "10³/µL", "range": "150-400"},
        {"name": "WBC", "value": "7.9", "unit": "×10⁹/L", "range": "4.0-11.0"},
        {"name": "hCG, Quantitative", "value": "12", "unit": "mIU/mL", "range": "<5"}]})
    assert r.status_code == 201, r.text
    facts = member.get(f"/api/labs/reports/{r.json()['data']['report_id']}").json()["data"]["facts"]
    by = {f["name_raw"]: f for f in facts}
    for n in ("ESR", "Sed Rate"):
        assert by[n]["unit_ucum"] == "mm/h" and by[n]["canonical_value"] is not None
        assert "unit_missing" not in by[n]["confirm_reasons"]
    assert by["Platelets"]["unit_ucum"] == "10*3/uL" and by["Platelets"]["critical"] is True
    assert by["WBC"]["unit_ucum"] == "10*9/L" and "unit_missing" not in by["WBC"]["confirm_reasons"]
    assert "unit_incompatible" not in by["hCG, Quantitative"]["confirm_reasons"]
    assert by["hCG, Quantitative"]["canonical_value"] == 12.0


# ============================================================ 23 a correction keeps no model flag
def test_a_correction_drops_the_flag_the_ai_reader_gave_its_misread(harness):
    member = harness.login("member")
    data = pdf(["Synthetic Laboratory", "Collected: 11/02/2026", cells("Sodium", "140", "", "mmol/L", "136-145"),
                "Potassium.........7.4 mmol/L (3.5-5.1)"])
    rows = [mrow("Sodium", "140", "mmol/L", "136-145"), mrow("Potassium", "7.4", "mmol/L", "3.5-5.1", "HH")]
    job, facts, _ = read_pdf(harness, member, data, rows, "misread.pdf")
    k = next(f for f in facts if f["group"] == "k")
    assert k["flag_printed"] == "HH" and "model_only" in k["confirm_reasons"]
    fixed = member.post(f"/api/labs/facts/{k['fact_id']}/confirm",
                        json={"action": "correct", "value": "4.1"}).json()["data"]
    assert fixed["flag"] is None and fixed["flag_printed"] is None and fixed["critical"] is False


def test_a_correction_keeps_a_flag_the_report_printed(harness):
    member = harness.login("member")
    r = member.post("/api/labs/manual", json={"collected_at": "2026-11-02", "rows": [
        {"name": "Potassium", "value": "41", "unit": "mmol/L", "range": "3.5-5.1", "flag": "H"}]})
    fid = member.get(f"/api/labs/reports/{r.json()['data']['report_id']}").json()["data"]["facts"][0]["fact_id"]
    fixed = member.post(f"/api/labs/facts/{fid}/confirm", json={"action": "correct", "value": "5.4"}).json()["data"]
    assert fixed["flag_printed"] == "H" and fixed["flag"] == "H"


# ============================================================ 24 + 25 FHIR
def test_fhir_names_each_result_by_its_own_id_and_keeps_the_comparator(harness):
    member = harness.login("member")
    for day, v in (("2026-09-01", "101"), ("2026-10-01", "97"), ("2026-11-01", "<40")):
        member.post("/api/labs/manual", json={"collected_at": day, "rows": [
            {"name": "Glucose", "value": v, "unit": "mg/dL", "range": "70-99"}]})
    bundle = json.loads(member.get("/api/labs/fhir").content)
    full = [e["fullUrl"] for e in bundle["entry"]]
    ids = [e["resource"]["identifier"][0]["value"] for e in bundle["entry"]]
    assert len(set(full)) == 3 and len(set(ids)) == 3
    import uuid
    assert all(uuid.UUID(u.split("urn:uuid:", 1)[1]) for u in full)
    again = json.loads(member.get("/api/labs/fhir").content)
    assert [e["fullUrl"] for e in again["entry"]] == full  # the same result keeps its name
    low = next(e["resource"] for e in bundle["entry"] if "<40" in json.dumps(e))
    assert low["valueQuantity"]["comparator"] == "<" and low["valueQuantity"]["value"] == 40


# ============================================================ 8 9 27 28 35 the explanation
def _explain(harness, member, fact_id, reply="Synthetic explanation."):
    n0 = len(harness.fake_ai.calls)
    harness.fake_ai.add_script(reply, purpose="labs.explain")
    r = member.post("/api/labs/explain", json={"fact_id": fact_id})
    assert r.status_code == 200, r.text
    call = [c for c in harness.fake_ai.calls[n0:] if c["purpose"] == "labs.explain"][-1]
    return call["messages"][0]["content"], r.json()["data"]


def _manual_one(member, day, row):
    r = member.post("/api/labs/manual", json={"collected_at": day, "rows": [row]})
    assert r.status_code == 201, r.text
    return member.get(f"/api/labs/reports/{r.json()['data']['report_id']}").json()["data"]["facts"][0]


def test_the_explanation_is_told_a_censored_value_is_a_limit(harness):
    member = harness.login("member")
    f = _manual_one(member, "2026-09-15", {"name": "PSA", "value": "<0.1", "unit": "ng/mL", "range": "0.0-4.0"})
    prompt, _ = _explain(harness, member, f["fact_id"])
    head = prompt.split("Write 3-5")[0]
    assert "Value: <0.1 ng/mL (less than 0.1 ng/mL: the report gives a limit, not an exact number)." in head
    assert "Value: 0.1 ng/mL." not in head


def test_the_explanation_of_a_value_with_no_range_quotes_none(harness):
    member = harness.login("member")
    f = _manual_one(member, "2026-09-15", {"name": "Zinc", "value": "88", "unit": "ug/dL"})
    prompt, _ = _explain(harness, member, f["fact_id"])
    assert "no reference range came with this result, so BALM did not compare it" in prompt
    assert "do not quote typical ranges or limits" in prompt
    assert "relative to the range" not in prompt


def test_the_explanation_names_the_test_and_unit_as_printed(harness):
    member = harness.login("member")
    f = _manual_one(member, "2026-09-08", {"name": "eGFR", "value": "58", "unit": "mL/min/1.73m2", "range": ">60"})
    head = _explain(harness, member, f["fact_id"])[0].split("Write 3-5")[0]
    assert "Analyte: eGFR." in head and "58 mL/min/1.73m2" in head
    assert "{1.73_m2}" not in head and "Glomerular filtration rate" not in head
    f = _manual_one(member, "2026-09-08", {"name": "TSH", "value": "2.1", "unit": "mIU/L", "range": "0.45-4.5"})
    head = _explain(harness, member, f["fact_id"])[0].split("Write 3-5")[0]
    # converted to the table's unit: said in a unit a person reads, never as the UCUM code
    assert "2.1 uIU/mL" in head and "u[IU]/mL" not in head


def test_the_explanation_gives_the_date_a_newer_result_and_the_change(harness):
    member = harness.login("member")
    _manual_one(member, "2026-08-20", {"name": "Cholesterol, Total", "value": "182", "unit": "mg/dL", "range": "<200"})
    old = _manual_one(member, "2011-03-14", {"name": "Cholesterol, Total", "value": "262", "unit": "mg/dL",
                                             "range": "<200"})
    prompt, _ = _explain(harness, member, old["fact_id"])
    assert "Taken on 2011-03-14." in prompt
    assert "A newer result of this test is in the record: 182 mg/dL on 2026-08-20" in prompt
    newest = results(member)["chol"]
    prompt, _ = _explain(harness, member, newest["fact_id"])
    assert "Change from the result before (2011-03-14): -30.5% (down)." in prompt
    assert "A newer result" not in prompt


def test_the_explanation_comes_back_as_plain_sentences(harness):
    member = harness.login("member")
    f = _manual_one(member, "2026-09-08", {"name": "Glucose", "value": "90", "unit": "mg/dL", "range": "70-99"})
    prompt, out = _explain(harness, member, f["fact_id"],
                           reply="\n\n**What it measures**\n- Glucose is sugar in the blood.\n- 90 is usual.\n")
    assert "no markdown, headings or lists" in prompt
    assert out["text"] == "What it measures\nGlucose is sugar in the blood.\n90 is usual."


# ============================================================ 22 a degraded report read again
def test_a_report_read_while_the_ai_was_down_can_be_read_again_keeping_checked_values(harness):
    from balm.core import timeline as timeline_mod
    member = harness.login("member")
    data = pdf(["Synthetic Laboratory", "Collected: 11/23/2026",
                cells("Glucose", "102", "H", "mg/dL", "70-99"),
                cells("Sodium", "140", "", "mmol/L", "136-145"),
                cells("Potassium", "4.1", "", "mmol/L", "3.5-5.1")])
    harness.fake_ai.fail_next = True  # the gate is down for this read
    r = member.upload("/api/labs/upload", files=[("files", ("outage.pdf", data, "application/pdf"))])
    rid, job_id = r.json()["data"][0]["report_id"], r.json()["data"][0]["job_id"]
    assert wait_job(member, job_id, timeout_s=30)["result"]["status"] == "degraded"
    first = {f["group"]: f for f in member.get(f"/api/labs/reports/{rid}").json()["data"]["facts"]}
    assert all(f["needs_confirm"] for f in first.values())
    confirmed, corrected = first["na"]["fact_id"], first["glu_serum"]["fact_id"]
    assert member.post(f"/api/labs/facts/{confirmed}/confirm", json={"action": "confirm"}).status_code == 200
    assert member.post(f"/api/labs/facts/{corrected}/confirm",
                       json={"action": "correct", "value": "103"}).status_code == 200

    # the gate is back: read it again, with the double-check
    harness.fake_ai.add_script(json.dumps({"rows": [
        mrow("Glucose", "102", "mg/dL", "70-99", "H"), mrow("Sodium", "140", "mmol/L", "136-145"),
        mrow("Potassium", "4.1", "mmol/L", "3.5-5.1")]}), purpose=PURPOSE)
    again = member.post("/api/labs/retry", json={"report_id": rid})
    assert again.status_code == 200, again.text
    job = wait_job(member, again.json()["data"]["job_id"], timeout_s=30)
    assert job["result"]["status"] == "done" and job["result"]["degraded"] is False
    rep = member.get(f"/api/labs/reports/{rid}").json()["data"]
    second = {f["group"]: f for f in rep["facts"]}
    assert len(rep["facts"]) == 3 and rep["report"]["n_facts"] == 3
    assert second["na"]["fact_id"] == confirmed and second["na"]["confirm_status"] == "confirmed"
    assert second["glu_serum"]["fact_id"] == corrected and second["glu_serum"]["number"] == 103.0
    assert second["k"]["fact_id"] != first["k"]["fact_id"] and not second["k"]["needs_confirm"]
    kinds = {(e["kind"], e["ref_id"]) for e in timeline_mod.list(member.user["id"], cards=["labs"], limit=50)}
    assert ("value_confirmed", confirmed) in kinds and ("value_corrected", corrected) in kinds


# ============================================================ 12 header, legend and note lines
JUNK_PAGE = pdf([
    "Synthetic Diagnostics",
    [(40, "TEST MEMBER ONE"), (230, "Specimen: SY000001X"), (400, "Client #: 00000001")],
    "Name: TEST MEMBER ONE MRN: 000000",
    "Gender: F Collected: 10/14/2026 / 07:40 EDT",
    "DOB/Age/Sex: 03/09/1971 55 years Female",
    cells("GLUCOSE", "108", "H", "mg/dL", "65-99"),
    "Reference range: <100",
    "Desirable range <100 mg/dL for primary prevention;",
    "Prediabetes: 5.7 - 6.4",
    "Please Note: 01",
])


def test_header_legend_and_note_lines_are_not_results(harness):
    member = harness.login("member")
    job, facts, report = read_pdf(harness, member, JUNK_PAGE,
                                  [mrow("GLUCOSE", "108", "mg/dL", "65-99", "H", None, "2026-10-14")], "junk.pdf")
    assert [f["group"] for f in facts] == ["glu_serum"], [f["name_raw"] for f in facts]
    assert not any("MEMBER" in f["name_raw"] for f in facts)
    assert any(n["kind"] == "not_a_result" for n in report["notes"])


def test_labelled_header_lines_are_skipped_without_the_ai_reader_too():
    from balm.lanes.labs.engine import parse
    from balm.lanes.labs.engine.rows import DocText
    rows, _ = parse.parse_pages(DocText(pages=[[
        "Name: TEST MEMBER ONE MRN: 000000", "Gender: F Collected: 10/14/2026", "DOB/Age/Sex: 03/09/1971 55 years",
        "Age(y/m/d): 055/07/05", "Result Date: October 13, 2026", "Reference range: <100", "Please Note: 01",
        "Date entered: 10/14/2026 0830", "Glucose 108 H mg/dL 65-99"]]))
    assert [r.name_raw for r in rows] == ["Glucose"]


def test_an_unknown_test_the_model_also_read_is_kept(harness):
    member = harness.login("member")
    data = pdf(["Synthetic Laboratory", "Collected: 10/14/2026",
                cells("Zzrombulin", "42", "", "mg/dL", "10-50"), cells("Sodium", "140", "", "mmol/L", "136-145")])
    job, facts, _ = read_pdf(harness, member, data, [mrow("Zzrombulin", "42", "mg/dL", "10-50"),
                                                      mrow("Sodium", "140", "mmol/L", "136-145")], "unknown.pdf")
    z = next(f for f in facts if f["name_raw"] == "Zzrombulin")
    assert z["group"] == "unmapped" and "model_only" not in z["confirm_reasons"]


# ============================================================ 17 a scanned PDF
def _image_only_pdf() -> bytes:
    from PIL import Image, ImageDraw
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    img = Image.new("RGB", (800, 300), "white")
    ImageDraw.Draw(img).text((20, 20), "Glucose 101 mg/dL 70-99", fill="black")
    b = io.BytesIO()
    img.save(b, "PNG")
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawImage(ImageReader(io.BytesIO(b.getvalue())), 40, 400, 500, 190)
    c.showPage()
    c.save()
    return buf.getvalue()


def test_a_scanned_pdf_is_said_to_be_a_scan_not_an_ai_outage(harness):
    member = harness.login("member")
    r = member.upload("/api/labs/upload", files=[("files", ("fax.pdf", _image_only_pdf(), "application/pdf"))])
    rid = r.json()["data"][0]["report_id"]
    job = wait_job(member, r.json()["data"][0]["job_id"], timeout_s=30)
    res = job["result"]
    assert res["error"] == "no_results_read" and res["scanned"] is True and res["degraded"] is False
    rep = [x for x in member.get("/api/labs/reports").json()["data"] if x["id"] == rid][0]
    assert rep["scanned"] is True and rep["degraded_voter"] is False


# ============================================================ 16 a report in Spanish
def test_a_spanish_report_is_read_with_its_test_names_and_flags(harness):
    member = harness.login("member")
    head = [(44, "Prueba"), (220, "Resultado"), (290, "Unidades"), (365, "Valores de referencia"), (490, "Indicador")]

    def r(n, v, u, ref, ind=""):
        return [(44, n), (220, v), (290, u), (365, ref), (490, ind)]
    data = pdf(["LABORATORIO CLINICO SINTETICO", "Fecha de toma de muestra: 14/10/2026 07:30", head,
                r("Glucosa", "105", "mg/dL", "70 - 99", "Alto"), r("Triglicéridos", "180", "mg/dL", "< 150", "Alto"),
                r("Potasio", "4.2", "mmol/L", "3.5 - 5.1"), r("Hemoglobina", "13.4", "g/dL", "12.0 - 16.0")])
    rows = [mrow("Glucosa", "105", "mg/dL", "70 - 99", "H"), mrow("Triglicéridos", "180", "mg/dL", "< 150", "H"),
            mrow("Potasio", "4.2", "mmol/L", "3.5 - 5.1"), mrow("Hemoglobina", "13.4", "g/dL", "12.0 - 16.0")]
    job, facts, _ = read_pdf(harness, member, data, rows, "informe.pdf")
    assert job["result"]["status"] == "done"
    by = {f["group"]: f for f in facts}
    assert set(by) == {"glu_serum", "trig", "k", "hgb"}
    assert by["glu_serum"]["flag_printed"] == "H" and by["trig"]["flag"] == "H"
    assert not any(f["needs_confirm"] for f in facts)


def test_a_report_whose_test_names_are_all_unknown_is_kept_to_check_not_refused(harness):
    member = harness.login("member")
    data = pdf(["SYNTHETISCHES LABOR", cells("Zzglukose", "105", "", "mg/dL", "70-99"),
                cells("Zzkalium", "4.2", "", "mmol/L", "3.5-5.1"), cells("Zznatrium", "139", "", "mmol/L", "135-145")])
    rows = [mrow("Zzglukose", "105", "mg/dL", "70-99"), mrow("Zzkalium", "4.2", "mmol/L", "3.5-5.1"),
            mrow("Zznatrium", "139", "mmol/L", "135-145")]
    job, facts, _ = read_pdf(harness, member, data, rows, "bericht.pdf")
    assert job["result"]["status"] == "done" and len(facts) == 3
    assert all(f["group"] == "unmapped" and f["needs_confirm"] for f in facts)


def test_a_document_with_no_lab_results_is_still_not_a_lab_report(harness):
    member = harness.login("member")
    data = pdf(["Synthetic Clinic - Statement", cells("Office visit", "125.00", "", "", ""),
                cells("Discount", "10", "", "%", ""), cells("Total", "112.50", "", "", "")])
    job, facts, _ = read_pdf(harness, member, data, [mrow("Office visit", "125.00"), mrow("Total", "112.50")],
                             "bill.pdf")
    assert job["result"]["error"] == "not_a_lab_report" and not facts


# ============================================================ 20 a cumulative table's Units / Ref Range
def test_a_cumulative_tables_units_and_ref_range_columns_hold_for_every_date(harness):
    member = harness.login("member")
    dcols = (200, 255, 310)

    def r(name, vals, unit, ref):
        return [(44, name)] + list(zip(dcols, vals)) + [(380, unit), (440, ref)]
    data = pdf([
        "SYNTHETIC GENERAL HOSPITAL - CUMULATIVE LABORATORY REPORT",
        "CHEMISTRY",
        list(zip(dcols, ("10/12/26", "10/13/26", "10/14/26"))) + [(380, "Units"), (440, "Ref Range")],
        list(zip(dcols, ("06:15", "05:50", "06:05"))),
        r("Sodium", ("133 L", "136", "139"), "mmol/L", "135-145"),
        r("Troponin I", ("0.02", "0.05 H", "0.03"), "ng/mL", "<0.04"),
    ])
    rows = []
    for n, vals, u, ref in (("Sodium", ("133", "136", "139"), "mmol/L", "135-145"),
                            ("Troponin I", ("0.02", "0.05", "0.03"), "ng/mL", "<0.04")):
        for v, d in zip(vals, ("2026-10-12", "2026-10-13", "2026-10-14")):
            rows.append(mrow(n, v, u, ref, None, None, d))
    job, facts, _ = read_pdf(harness, member, data, rows, "cumulative.pdf")
    assert len(facts) == 6
    assert all(f["unit_ucum"] in ("mmol/L", "ng/mL") and f["range_source"] == "report" for f in facts), \
        [(f["name_raw"], f["unit_raw"], f["range_raw"]) for f in facts]
    trop = {f["collected"]: f for f in facts if f["group"] == "trop_i"}
    assert trop["2026-10-14"]["number"] == 0.03 and "model_only" not in trop["2026-10-14"]["confirm_reasons"]
    assert trop["2026-10-13"]["flag"] == "H"
    assert not any(f["needs_confirm"] for f in facts if f["group"] == "na")


# ============================================================ 29 30 33 34 (low)
def test_a_flag_printed_against_the_value_is_the_printed_flag(harness):
    member = harness.login("member")
    data = pdf(["Synthetic Laboratory", "Collected: 10/24/2026",
                cells("Hemoglobin", "7.4LL", "", "g/dL", "12.0-16.0"), cells("Sodium", "131L", "", "mmol/L", "135-145")])
    job, facts, _ = read_pdf(harness, member, data, [mrow("Hemoglobin", "7.4", "g/dL", "12.0-16.0", "LL"),
                                                      mrow("Sodium", "131", "mmol/L", "135-145", "L")], "glued.pdf")
    by = {f["group"]: f for f in facts}
    assert (by["hgb"]["flag_printed"], by["hgb"]["flag"]) == ("LL", "LL")
    assert by["na"]["flag_printed"] == "L" and not by["na"]["needs_confirm"]


def test_a_comparator_followed_by_a_space_keeps_its_sign(harness):
    member = harness.login("member")
    data = pdf(["Synthetic Laboratory", "Collected: 10/21/2026",
                cells("Troponin I", "< 0.01", "", "ng/mL", "<0.04"), cells("Sodium", "140", "", "mmol/L", "136-145")])
    job, facts, _ = read_pdf(harness, member, data, [mrow("Troponin I", "< 0.01", "ng/mL", "<0.04"),
                                                      mrow("Sodium", "140", "mmol/L", "136-145")], "censored.pdf")
    t = next(f for f in facts if f["group"] == "trop_i")
    assert t["name_raw"] == "Troponin I" and t["cmp"] == "<" and t["number"] == 0.01
    assert not t["needs_confirm"] or "voter_disagreement" not in t["confirm_reasons"]
    from balm.lanes.labs.engine.normalize import prepare
    from balm.lanes.labs.engine.rows import Row
    assert prepare(Row(name_raw="Bilirubin, Direct", value_raw="≤0.2")).cmp == "<="


def test_a_value_in_e_notation_is_read_as_its_number(harness):
    member = harness.login("member")
    data = pdf(["Synthetic Laboratory", "Collected: 10/28/2026",
                cells("HCV RNA, Quantitative", "5.0E3", "H", "IU/mL", "<15"),
                cells("Platelets", "1.38E5", "", "/uL", "150000-400000")])
    job, facts, _ = read_pdf(harness, member, data, [mrow("HCV RNA, Quantitative", "5.0E3", "IU/mL", "<15", "H"),
                                                      mrow("Platelets", "1.38E5", "/uL", "150000-400000")], "sci.pdf")
    hcv = next(f for f in facts if f["name_raw"].startswith("HCV"))
    assert hcv["name_raw"] == "HCV RNA, Quantitative" and hcv["number"] == 5000.0
    assert hcv["value_raw"].startswith("5.0E3") and hcv["flag_printed"] == "H"
    plt = next(f for f in facts if f["group"] == "plt")
    assert plt["number"] == 138000.0 and plt["canonical_value"] == pytest.approx(138.0)
    assert not any(f["value_raw"] == "<15" for f in facts)


def test_a_unit_typed_with_a_corrected_value_is_its_unit(harness):
    member = harness.login("member")
    f = _manual_one(member, "2026-10-01", {"name": "Glucose", "value": "101"})
    assert "unit_missing" in f["confirm_reasons"]
    fixed = member.post(f"/api/labs/facts/{f['fact_id']}/confirm",
                        json={"action": "correct", "value": "101 mg/dL"}).json()["data"]
    assert (fixed["value_raw"], fixed["unit_ucum"], fixed["value_kind"]) == ("101", "mg/dL", "number")
    assert fixed["canonical_value"] == 101.0 and not fixed["needs_confirm"]
    words = member.post(f"/api/labs/facts/{f['fact_id']}/confirm",
                        json={"action": "correct", "value": "Hemolyzed sample"}).json()["data"]
    assert words["value_raw"] == "Hemolyzed sample"  # a word stays a word


def test_a_header_box_of_dates_is_not_a_results_table(harness):
    """'Date Collected | Date Received | Date Reported' over three dates: the table reader
    found no result under them and still took the page, so the line parser read nothing."""
    from balm.lanes.labs.engine import pdf_text, trend
    member = harness.login("member")
    set_ai(member, False)
    try:
        data = pdf(["Synthetic Reference Laboratory", "Patient: TEST MEMBER ONE",
                    [(40, "Date Collected"), (170, "Date Received"), (300, "Date Reported"), (430, "Fasting")],
                    [(40, "04/12/2025"), (170, "04/12/2025"), (300, "04/14/2025"), (430, "Yes")],
                    cells("TESTS", "RESULT", "FLAG", "UNITS", "REFERENCE INTERVAL"),
                    cells("Glucose", "101", "High", "mg/dL", "65-99"), cells("Sodium", "139", "", "mmol/L", "134-144")])
        rows, pages, _ = trend.read_tables(pdf_text.to_doc_text(data))
        assert pages == set() and rows == []
        r = member.upload("/api/labs/upload", files=[("files", ("box.pdf", data, "application/pdf"))])
        job = wait_job(member, r.json()["data"][0]["job_id"], timeout_s=30)
        assert job["result"]["facts"] == 2 and job["result"]["status"] == "degraded"
    finally:
        set_ai(member, True)


def test_a_made_up_value_is_not_found_in_the_page_markers():
    from balm.lanes.labs.engine import modelvoter

    class AI:
        def chat(self, messages, **kw):
            class R:
                text = json.dumps({"rows": [mrow("Sodium", "140", "mmol/L"), mrow("Potassium", "2", "mmol/L")]})
            return R()

    rows, failed, n = modelvoter.chat_rows_pages(AI(), ["", "Sodium 140 mmol/L 136-145"],
                                                  purpose=PURPOSE, user_id="u_x")
    by = {r.name_raw: r.printed for r in rows}
    assert by == {"Sodium": True, "Potassium": False}  # "2" is only in "--- page 2 ---"
