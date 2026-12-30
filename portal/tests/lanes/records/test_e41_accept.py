"""ERRATA E41, the acceptance run of 3 December 2026 on the real models.

A picture reader often writes a table row one cell to a line. The model then
quotes the row as the document has it, over four lines, and the review pass
of E41 refused every such quote as "quote_not_in_document" (it held all
quotes to three lines, where the ruling holds only elided parts to that), so
a vaccine card that the release before read as four vaccines read as nothing.
Invented data only."""
from __future__ import annotations

import json

from balm.lanes.records import understand as u

ROWS = [
    ("1st Dose COVID-19", "Pfizer EW0150", "01/15/2021", "Synthetic County Pharmacy"),
    ("2nd Dose COVID-19", "Pfizer EN6201", "02/05/2021", "Synthetic County Pharmacy"),
    ("Booster", "Pfizer FF2587", "10/20/2021", "Synthetic Health Clinic"),
    ("Other: Influenza", "Fluzone UJ1234", "10/01/2025", "Synthetic Health Clinic"),
]
HEAD = ["COVID-19 Vaccination Record Card", "Name: Test Member One (synthetic)",
        "Vaccine", "Product / Lot Number", "Date", "Clinic site"]
CARD = "\n".join(HEAD + [cell for row in ROWS for cell in row])  # one cell to a line
NAMES = ["1st Dose COVID-19 Pfizer EW0150", "2nd Dose COVID-19 Pfizer EN6201",
         "Booster Pfizer FF2587", "Influenza Fluzone UJ1234"]
DAYS = ["2021-01-15", "2021-02-05", "2021-10-20", "2025-10-01"]


def _entry(name: str, day: str | None, quote: str) -> dict:
    return {"type": "immunization", "name": name, "status": "completed", "date": day,
            "detail": "", "quote": quote}


def _read(entries: list[dict], text: str = CARD) -> dict:
    return u.model_proposals(json.dumps({"kind": "immunization_record", "date": None, "entries": entries}), text)


def test_a_table_row_written_one_cell_to_a_line_is_kept_with_its_own_day():
    out = _read([_entry(n, d, "\n".join(row)) for n, d, row in zip(NAMES, DAYS, ROWS)])
    assert out["ok"] and out["dropped"] == {}
    assert [(p["kind"], p["effective_dt"]) for p in out["proposals"]] == [("immunization", d) for d in DAYS]
    assert [p["display"] for p in out["proposals"]] == NAMES


def test_the_same_rows_on_one_line_each_read_the_same():
    text = "\n".join(HEAD[:2] + ["\t".join(HEAD[2:])] + ["\t".join(row) for row in ROWS])
    out = _read([_entry(n, d, "\t".join(row)) for n, d, row in zip(NAMES, DAYS, ROWS)], text)
    assert out["dropped"] == {}
    assert [p["effective_dt"] for p in out["proposals"]] == DAYS


def test_a_row_is_not_given_the_day_of_another_row():
    out = _read([_entry(NAMES[2], DAYS[0], "\n".join(ROWS[2]))])
    assert out["dropped"] == {} and len(out["proposals"]) == 1
    assert out["proposals"][0]["effective_dt"] != DAYS[0]


def test_elided_parts_more_than_three_lines_apart_are_still_refused():
    out = _read([_entry(NAMES[0], DAYS[0], "1st Dose COVID-19 ... Synthetic Health Clinic")])
    assert out["proposals"] == [] and out["dropped"] == {"quote_not_in_document": 1}


def test_elided_parts_within_three_lines_are_still_kept():
    out = _read([_entry(NAMES[0], DAYS[0], "1st Dose COVID-19 ... 01/15/2021")])
    assert out["dropped"] == {} and len(out["proposals"]) == 1


def test_a_quote_may_run_over_eight_lines_and_no_more():
    cells = [cell for row in ROWS for cell in row]
    eight, nine = "\n".join(cells[:8]), "\n".join(cells[:9])
    assert u._quote_places(eight, *u._flat_lines(CARD)[:2])
    assert u._quote_places(nine, *u._flat_lines(CARD)[:2]) == []
    out = _read([_entry(NAMES[0], DAYS[0], nine)])
    assert out["proposals"] == [] and out["dropped"] == {"quote_not_in_document": 1}
