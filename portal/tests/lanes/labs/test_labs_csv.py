"""CSV intake with column mapping."""
from __future__ import annotations

from .conftest import corpus  # noqa: F401
from balm.lanes.labs.engine import csvread


def test_sniff_common_headers():
    m = csvread.sniff_mapping(["Test Name", "Result", "Units", "Reference Range",
                               "Flag", "Collection Date"])
    assert (m.get("name") == 0 and m.get("value") == 1 and m.get("unit") == 2
            and m.get("range") == 3 and m.get("flag") == 4
            and m.get("collected") == 5 and "panel" not in m)


def test_sniff_fuzzy_headers():
    m = csvread.sniff_mapping(["ANALYTE", "NUMERIC VALUE", "UNIT OF MEASURE"])
    assert m.get("name") == 0 and m.get("value") == 1 and m.get("unit") == 2


def test_read_corpus_csv(corpus_dir):
    rows, m = csvread.read_csv((corpus_dir / "M-portal-export.csv").read_bytes())
    assert len(rows) == 6
    g = [r for r in rows if r.name_raw == "Glucose"][0]
    assert g.value_raw == "102" and g.unit_raw == "mg/dL"
    assert g.flag_raw == "H" and g.collected == "2026-03-14"
    assert g.range_raw == "70-99"


def test_explicit_mapping_override():
    data = b"x,y\nCreatinine,0.9\n"
    rows, _ = csvread.read_csv(data, {"name": 0, "value": 1})
    assert len(rows) == 1 and rows[0].name_raw == "Creatinine"


def test_us_date_normalized():
    data = b"Test,Result,Date\nGlucose,99,03/14/2026\n"
    rows, _ = csvread.read_csv(data)
    assert rows[0].collected == "2026-03-14"


def test_bad_date_dropped_not_guessed():
    data = b"Test,Result,Date\nGlucose,99,march\n"
    rows, _ = csvread.read_csv(data)
    assert rows[0].collected is None


def test_empty_and_blank_rows_skipped():
    data = b"Test,Result\nGlucose,99\n,\n,\nSodium,140\n"
    rows, _ = csvread.read_csv(data)
    assert len(rows) == 2


def test_rows_to_text_for_model_voter():
    rows, _ = csvread.read_csv(b"Test,Result\nGlucose,99\n")
    text = csvread.rows_to_text(rows)
    assert "name | value" in text and "Glucose | 99" in text
