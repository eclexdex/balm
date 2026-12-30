"""tests.lanes.labs.mychart_trend — a synthetic Epic MyChart "Result Trends"
printout, drawn the way the real one is drawn.

Every name, date and value is invented. The layout copies what a real
printout's text layer showed (seen as shapes only, ERRATA E36): a dated header
row "Component  Apr 12, 2025  Aug 3, 2025 ...", then per test its name, a
"Normal Range:" line that wraps (the unit on the next line, or the upper bound
and unit), and one value per date in that date's column, each printed with its
unit. A flagged value and its High/Low word are drawn last, so pdfium's text
gives them on lines of their own at the foot of the page; a test not done on a
date leaves its cell empty. `build()` returns (pdf bytes, gold rows).
"""
from __future__ import annotations

import io

DATES = [("Apr 12, 2025", "2025-04-12"), ("Aug 3, 2025", "2025-08-03"),
         ("Sep 1, 2025", "2025-09-01"), ("Sep 20, 2025", "2025-09-20"),
         ("Oct 1, 2025", "2025-10-01")]
DATES_2 = [("Dec 2, 2024", "2024-12-02"), ("Dec 9, 2024", "2024-12-09"),
           ("Dec 16, 2024", "2024-12-16")]

# name, (range line, range wrap line or None), unit, values per date ("" = not done),
# flags per date (None/"High"/"Low"), group expected
PAGE_1 = [
    ("Potassium", ("Normal Range: 3.5 - 5.0", "mmol/L"), "mmol/L",
     ["4.1", "4.4", "3.9", "4.0", "4.2"], [None] * 5, "k"),
    ("Sodium", ("Normal Range: 136 -", "145 mmol/L"), "mmol/L",
     ["140", "146", "141", "", "139"], [None, "High", None, None, None], "na"),
    ("Glucose", ("Normal Range: 70 - 99", "mg/dL"), "mg/dL",
     ["102", "95", "", "", "88"], ["High", None, None, None, None], "glu_serum"),
    ("Creatinine", ("Normal Range: 0.7 - 1.3", "mg/dL"), "mg/dL",
     ["1.07", "0.98", "1.12", "1.01", "0.95"], [None] * 5, "creat_serum"),
    ("Calcium", ("Normal Range: 8.6 - 10.3", "mg/dL"), "mg/dL",
     ["9.4", "8.4", "9.1", "9.0", "9.6"], [None, "Low", None, None, None], "ca"),
    ("Alkaline Phosphatase", ("Normal Range: 40 - 129", "U/L"), "U/L",
     ["88", "131", "102", "97", "90"], [None, "High", None, None, None], "alp"),
    ("Albumin", ("Normal Range: 3.5 - 5.2", "g/dL"), "g/dL",
     ["4.3", "4.1", "", "4.0", "4.4"], [None] * 5, "alb"),
]
PAGE_2 = [
    ("Hemoglobin", ("Normal Range: 13.5 - 17.5", "g/dL"), "g/dL",
     ["14.2", "13.1", "13.9"], [None, "Low", None], "hgb"),
    ("Platelet Count", ("Normal Range: 150 - 400", "K/uL"), "K/uL",
     ["231", "198", "244"], [None] * 3, "plt"),
    # the unit wraps inside the cell: ">90.0 mL/min/" over "1.73 m2"
    ("eGFR", ("Normal Range: >59", "mL/min/1.73 m2"), "mL/min/1.73",
     [">90.0", "58.0", ">90.0"], [None, "Low", None], "egfr"),
    ("BUN/Creatinine Ratio", ("Normal Range: 6.0 - 22.0", "ratio"), "ratio",
     ["15.2", "", "18.0"], [None] * 3, "bun_creat"),
]
DATES_3 = [("Oct 12, 2025", "2025-10-12")]
# one date: the range, its unit and the value share the row under the name
PAGE_3 = [
    ("Chloride", ("Normal Range: 98 - 107 mmol/L", None), "mmol/L", ["101"], [None], "cl"),
    ("Total Protein", ("Normal Range: 6.4 - 8.3 g/dL", None), "g/dL", ["8.6"], ["High"], "tp"),
]


def _draw_page(c, rows, dates, *, page_no: int, pages: int, value_row: int = 0):
    """`value_row` 0 prints the values beside the name, 1 beside the range line
    (the real printout does the latter)."""
    from reportlab.lib.colors import black, red

    c.setFont("Helvetica-Bold", 12)
    c.drawString(40, 760, "Result Trends")
    c.setFont("Helvetica", 8)
    c.drawString(40, 746, "Results shown are from Apr 12, 2025 - Oct 1, 2025.")
    c.drawString(40, 734, "Test Member One")
    c.drawString(300, 734, "Date of Birth: Mar 3, 1960")
    c.drawString(40, 722, f"{dates[0][0]} - {dates[-1][0]}    Page {page_no} of {pages}")
    xs = [200 + 80 * j for j in range(len(dates))]
    y = 700
    c.setFont("Helvetica-Bold", 8)
    c.drawString(40, y, "Component")
    for x, (label, _iso) in zip(xs, dates):
        c.drawString(x, y, label)
    later = []  # flagged cells: drawn after everything else, as the real file does
    gold = []
    y -= 20
    for name, (rng1, rng2), unit, values, flags, group in rows:
        c.setFillColor(black)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(40, y, name)
        c.setFont("Helvetica", 8)
        c.drawString(40, y - 11, rng1)
        if rng2:
            c.drawString(40, y - 22, rng2)
        vy = y - 11 * value_row
        for x, v, f, (_label, iso) in zip(xs, values, flags, dates):
            if not v:
                continue
            gold.append({"name": name, "group": group, "collected": iso, "value": v,
                         "unit": unit, "flag": {"High": "H", "Low": "L"}.get(f)})
            if unit.startswith("mL/min/"):  # wraps inside its cell
                c.drawString(x, vy, f"{v} mL/min/")
                c.drawString(x + 4, vy - 10, "1.73 m2")
                if f:
                    later.append((x, vy - 10, None, f))
            elif unit == "ratio":  # the unit's baseline sits a little higher
                c.drawString(x, vy, v)
                c.drawString(x + 18, vy + 0.6, unit)
            elif f:
                later.append((x, vy, f"{v} {unit}", f))
            else:
                c.drawString(x, vy, f"{v} {unit}")
        y -= 40
    for x, yy, text, f in later:
        if text is None:
            continue
        c.setFillColor(red)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(x, yy, text)
    for x, yy, text, f in later:
        c.setFont("Helvetica", 7)
        c.drawString(x, yy - 10, f)
    c.setFillColor(black)
    c.setFont("Helvetica", 7)
    c.drawString(40, 40, "Synthetic printout for tests. Not a real record.")
    c.showPage()
    return gold


def build() -> tuple[bytes, list[dict]]:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(612, 792))
    gold = _draw_page(c, PAGE_1, DATES, page_no=1, pages=3)
    gold += _draw_page(c, PAGE_2, DATES_2, page_no=2, pages=3, value_row=1)
    gold += _draw_page(c, PAGE_3, DATES_3, page_no=3, pages=3, value_row=1)
    c.save()
    return buf.getvalue(), gold
