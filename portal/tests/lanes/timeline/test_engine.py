"""Timeline engine unit tests (pure library, no DB)."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone

import pytest

from balm.lanes.timeline import engine


def ev(i, card="labs", kind="panel", ts="2026-11-01", title="t", ref="r"):
    return {
        "id": i, "card": card, "kind": kind, "occurred_at": ts,
        "title": title, "ref_type": "study", "ref_id": f"{ref}{i}",
        "created": "2026-11-01T00:00:00+00:00",
    }


# ------------------------------------------------------------ validation
def test_check_ts_accepts_date_and_datetime():
    assert engine.check_ts("since", "2026-11-01") == "2026-11-01"
    assert engine.check_ts("since", "2026-11-01T08:30:00") == "2026-11-01T08:30:00"
    assert engine.check_ts("since", "2026-11-01T08:30:00Z") == "2026-11-01T08:30:00Z"
    assert engine.check_ts("since", "2026-11-01T08:30:00.123456+05:30") is not None


@pytest.mark.parametrize("bad", ["", "notadate", "2026-13-01", "2026/11/01",
                                 "2026-11-01T99:00", "16-11-2026"])
def test_check_ts_rejects_junk(bad):
    with pytest.raises(engine.BadParam):
        engine.check_ts("since", bad)


def test_check_card_list_roundtrip_and_rejects():
    assert engine.check_card_list("imaging,labs") == ["imaging", "labs"]
    assert engine.check_card_list(None) is None
    assert engine.check_card_list("  ") is None
    with pytest.raises(engine.BadParam):
        engine.check_card_list("imaging;DROP")
    with pytest.raises(engine.BadParam):
        engine.check_card_list("Imaging")  # uppercase is not a lane id


def test_check_kind_list_lowercases_and_validates():
    assert engine.check_kind_list("Panel,CBC") == ["panel", "cbc"]
    with pytest.raises(engine.BadParam):
        engine.check_kind_list("a" * 100)
    with pytest.raises(engine.BadParam):
        engine.check_kind_list("bad!kind")


def test_check_limit_bounds():
    assert engine.check_limit("50") == 50
    with pytest.raises(engine.BadParam):
        engine.check_limit("0")
    with pytest.raises(engine.BadParam):
        engine.check_limit(str(engine.LIMIT_MAX + 1))
    with pytest.raises(engine.BadParam):
        engine.check_limit("ten")


# ---------------------------------------------------------------- cursor
def test_cursor_roundtrip():
    c = engine.encode_cursor("2026-11-01T08:30:00", 42)
    assert engine.decode_cursor(c) == ("2026-11-01T08:30:00", 42)


@pytest.mark.parametrize("bad", ["", "x", "!!!", "2026-11-01|abc",
                                 "||||", "a" * 200])
def test_cursor_rejects_garbage(bad):
    with pytest.raises(engine.BadParam):
        engine.decode_cursor(bad)


def test_cursor_rejects_valid_b64_wrong_shape():
    import base64
    tampered = base64.urlsafe_b64encode(b"not-a-cursor-at-all").decode().rstrip("=")
    with pytest.raises(engine.BadParam):
        engine.decode_cursor(tampered)


# --------------------------------------------------------------- filtering
def test_filter_cards_kinds_range_search():
    events = [
        ev(1, card="imaging", kind="mri-brain", ts="2026-10-01", title="Brain MRI"),
        ev(2, card="labs", kind="cbc", ts="2026-10-15", title="CBC panel drawn"),
        ev(3, card="labs", kind="cmp", ts="2026-11-02", title="CMP with lipids"),
        ev(4, card="swarm", kind="run", ts="2026-11-05", title="Case question on lipids"),
    ]
    assert [e["id"] for e in engine.filter_events(events, cards=["labs"])] == [3, 2]
    assert [e["id"] for e in engine.filter_events(events, kinds=["CBC"])] == [2]
    assert [e["id"] for e in engine.filter_events(events, since="2026-11-01")] == [4, 3]
    assert [e["id"] for e in engine.filter_events(events, until="2026-10-15")] == [2, 1]
    # whole-day inclusive bounds on both ends
    got = engine.filter_events(events, since="2026-10-15", until="2026-11-02")
    assert [e["id"] for e in got] == [3, 2]
    # search is over decrypted titles, case-insensitive substring
    assert [e["id"] for e in engine.filter_events(events, q="LIPIDS")] == [4, 3]
    assert engine.filter_events(events, q="no-such-term") == []
    assert [e["id"] for e in engine.filter_events(events, q="  ")] == [4, 3, 2, 1]


def test_sort_events_desc_tiebreak_by_id():
    events = [ev(5, ts="2026-11-01"), ev(9, ts="2026-11-01"), ev(2, ts="2026-11-02")]
    assert [e["id"] for e in engine.sort_events(events)] == [2, 9, 5]


# ------------------------------------------------------------- pagination
def test_paginate_slices_and_stops():
    events = [ev(i, ts=f"2026-11-{i:02d}") for i in range(1, 8)]  # 7 events, id desc = date desc
    p1 = engine.paginate(events, cursor=None, limit=3)
    assert [e["id"] for e in p1["events"]] == [7, 6, 5]
    assert p1["next_cursor"]
    p2 = engine.paginate(events, cursor=p1["next_cursor"], limit=3)
    assert [e["id"] for e in p2["events"]] == [4, 3, 2]
    p3 = engine.paginate(events, cursor=p2["next_cursor"], limit=3)
    assert [e["id"] for e in p3["events"]] == [1]
    assert p3["next_cursor"] is None
    seen = [e["id"] for p in (p1, p2, p3) for e in p["events"]]
    assert sorted(seen) == list(range(1, 8))  # no dupes, no gaps


def test_paginate_ties_and_stability_under_insert():
    # same timestamp, ids 1..4 (id DESC is the tiebreak)
    events = [ev(i, ts="2026-11-01T08:00:00") for i in range(1, 5)]
    p1 = engine.paginate(events, cursor=None, limit=2)
    assert [e["id"] for e in p1["events"]] == [4, 3]
    # a NEW event lands with the same timestamp between page fetches
    events.append(ev(5, ts="2026-11-01T08:00:00"))
    p2 = engine.paginate(events, cursor=p1["next_cursor"], limit=2)
    # keyset on (occurred_at, id): the newcomer (id 5 > cursor id 3) can't
    # shift or duplicate what was already paged
    assert [e["id"] for e in p2["events"]] == [2, 1]


def test_paginate_empty_and_invalid_cursor():
    assert engine.paginate([], cursor=None, limit=10)["events"] == []
    assert engine.paginate([], cursor=None, limit=10)["next_cursor"] is None
    with pytest.raises(engine.BadParam):
        engine.paginate([ev(1)], cursor="garbage!", limit=10)


# ---------------------------------------------------------------- summary
NOW = datetime(2026, 11, 7, 12, 0, 0, tzinfo=timezone.utc)


def test_summary_counts_month_last_event():
    events = [
        ev(1, ts="2026-10-31", title="October thing"),
        ev(2, ts="2026-11-02", title="November first"),
        ev(3, ts="2026-11-06T09:00:00", title="November second"),
    ]
    s = engine.summarize(events, now=NOW)
    rows = {r["label"]: r for r in s["rows"]}
    assert rows["Events this month"]["value"] == "2"
    assert rows["Last event"]["value"] == "November second"
    assert rows["Last event"]["hint"] == "2026-11-06T09:00:00"
    assert rows["Next follow-up"]["value"] == "—"
    assert s["source"] == "balm timeline"
    assert s["stale"] is False


def test_summary_truncates_long_title():
    title = "X" * 120
    s = engine.summarize([ev(1, ts="2026-11-06", title=title)], now=NOW)
    rows = {r["label"]: r for r in s["rows"]}
    assert len(rows["Last event"]["value"]) <= 48
    assert rows["Last event"]["value"].endswith("…")


def test_summary_followup_by_kind_and_by_ref_type():
    by_kind = ev(1, kind="followup", ts="2026-11-20", title="MRI follow-up")
    by_ref = ev(2, ts="2026-11-25", title="Endocrine review",
                ref="f")  # ref_type set below
    by_ref["ref_type"] = "followup"
    s = engine.summarize([ev(9, ts="2026-11-06", title="base"), by_kind, by_ref], now=NOW)
    rows = {r["label"]: r for r in s["rows"]}
    # earliest future follow-up wins
    assert rows["Next follow-up"]["value"] == "MRI follow-up"
    assert rows["Next follow-up"]["hint"] == "2026-11-20"


def test_summary_past_followup_is_not_next():
    s = engine.summarize(
        [ev(1, kind="followup", ts="2026-10-20", title="old follow-up")], now=NOW)
    rows = {r["label"]: r for r in s["rows"]}
    assert rows["Next follow-up"]["value"] == "—"


def test_summary_empty():
    s = engine.summarize([], now=NOW)
    rows = {r["label"]: r for r in s["rows"]}
    assert rows["Events this month"]["value"] == "0"
    assert rows["Last event"]["value"] == "—"


# ---------------------------------------------------------------- then/now
def test_pairs_two_most_recent_same_kind():
    events = [
        ev(1, card="imaging", kind="mri-brain", ts="2026-06-01",
           title="Brain MRI June", ref="st-"),
        ev(2, card="imaging", kind="mri-brain", ts="2026-11-01",
           title="Brain MRI November", ref="st-"),
        ev(3, card="imaging", kind="mri-brain", ts="2025-01-01",
           title="Brain MRI 2025 (ignored — not in the two most recent)", ref="st-"),
    ]
    pairs = engine.pair_events(events)
    assert len(pairs) == 1
    p = pairs[0]
    assert p["now"]["title"] == "Brain MRI November"
    assert p["then"]["title"] == "Brain MRI June"
    assert p["compare_href"] == "/app/imaging?compare=st-1,st-2"


def test_pairs_kind_case_insensitive_different_cards_never_pair():
    events = [
        ev(1, card="imaging", kind="MRI-Brain", ts="2026-06-01", title="a"),
        ev(2, card="imaging", kind="mri-brain", ts="2026-11-01", title="b"),
        ev(3, card="labs", kind="run", ts="2026-11-02", title="c"),
    ]
    pairs = engine.pair_events(events)
    assert len(pairs) == 1  # imaging pair only; labs 'run' has no partner


def test_pairs_labs_analyte_link_encodes_kind():
    events = [
        ev(1, card="labs", kind="LDL cholesterol", ts="2026-06-01", title="a"),
        ev(2, card="labs", kind="LDL cholesterol", ts="2026-11-01", title="b"),
    ]
    p = engine.pair_events(events)[0]
    assert p["compare_href"] == "/app/labs?analyte=LDL%20cholesterol"


def test_pairs_generic_card_link():
    events = [
        ev(1, card="genomics", kind="report", ts="2026-06-01", title="a", ref="g-"),
        ev(2, card="genomics", kind="report", ts="2026-11-01", title="b", ref="g-"),
    ]
    p = engine.pair_events(events)[0]
    assert p["compare_href"] == "/app/genomics?then=g-1&now=g-2"
    assert p["then"]["href"] == "/app/genomics?focus=g-1"


def test_compare_href_matrix():
    assert engine.compare_href("imaging", "a 1", "b/2", "x") == \
        "/app/imaging?compare=a%201,b%2F2"
    assert engine.compare_href("labs", "x", "y", "HbA1c") == \
        "/app/labs?analyte=HbA1c"
    assert engine.compare_href("swarm", "x", "y", "run") == \
        "/app/swarm?then=x&now=y"


def test_pair_member_title_truncation():
    long = "Y" * 100
    p = engine.pair_events([
        ev(1, ts="2026-06-01", title=long),
        ev(2, ts="2026-11-01", title=long),
    ])[0]
    assert len(p["now"]["title"]) <= 64
    assert p["now"]["title"].endswith("…")


# ------------------------------------------------------------------ export
def test_export_csv_escapes_quotes_commas_newlines():
    nasty = 'Lab "panel", drawn\nsecond line, with comma'
    data = engine.export_csv([ev(1, title=nasty)])
    text = data.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == list(engine.CSV_COLUMNS)
    assert rows[1][4] == nasty  # survives the round-trip intact


def test_export_csv_defangs_formula_injection():
    for payload in ("=SUM(A1)", "+1", "-2", "@cmd", "\tTAB", "\rCR"):
        data = engine.export_csv([ev(1, title=payload)])
        text = data.decode("utf-8-sig")
        row = list(csv.reader(io.StringIO(text)))[1]
        assert row[4] == "'" + payload
        assert not row[4].startswith(payload[0]) or row[4].startswith("'")


def test_export_csv_bom_and_crlf_and_order():
    events = [ev(2, ts="2026-11-02"), ev(1, ts="2026-11-05")]
    data = engine.export_csv(events)
    assert data.startswith(b"\xef\xbb\xbf")  # Excel-friendly BOM
    assert b"\r\n" in data
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    assert [r[0] for r in rows[1:]] == ["1", "2"]  # newest first


def test_export_json_shape():
    events = [ev(1, ts="2026-11-05", title="café"), ev(2, ts="2026-11-06")]
    data = engine.export_json(events, now=NOW)
    payload = json.loads(data.decode("utf-8"))
    assert payload["count"] == 2
    assert payload["exported_at"].startswith("2026-11-07T12:00:00")
    assert [e["id"] for e in payload["events"]] == [2, 1]
    assert payload["events"][1]["title"] == "café"


def test_export_matches_filter_pipeline():
    events = [ev(1, card="labs", ts="2026-11-01"), ev(2, card="imaging", ts="2026-11-02")]
    filtered = engine.filter_events(events, cards=["imaging"])
    assert b"labs" not in engine.export_csv(filtered)
