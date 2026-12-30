"""Security review H5: sorting after opening is fast enough.

The collection day of a lab value and the date of a timeline event are
sealed, so lists are ordered in memory after the rows are opened. This builds
one synthetic account with 5,000 lab values (40 tests) and 5,000 timeline
events and times the reads a page makes.

Measured on the development machine (2026-11-10, best of five), before the
change (plain column, SQL ORDER BY) and after:

    all values, oldest 500 first      7.8 ms  ->  23.6 ms
    one report's values               7.6 ms  ->  22.5 ms
    one test's series (keyed tag)     1.3 ms  ->   1.5 ms
    latest value of every test       85.8 ms  -> 105.2 ms
    card summary                     85.4 ms  -> 103.8 ms
    timeline, newest 200              0.3 ms  ->   8.8 ms
    timeline, newest 1000             1.7 ms  ->  10.7 ms

The limits below are an order of magnitude above that: they fail when a read
stops being a single pass over the account (say, a decrypt per row per
group), not when a machine is busy.
"""
from __future__ import annotations

import random
import time

import pytest

from balm.core import crypto, db, timeline
from balm.lanes.labs import LANE as LABS
from balm.lanes.labs.engine import store
from balm.lanes.labs.engine.normalize import Fact
from balm.testing import make_harness

ROWS, GROUPS, EVENTS = 5000, 40, 5000


def _fact(i: int, rng) -> Fact:
    group = f"synthetic_group_{i % GROUPS:02d}"
    day = None if i % 97 == 0 else (f"20{rng.randint(10, 26):02d}-{rng.randint(1, 12):02d}-"
                                    f"{rng.randint(1, 28):02d}")
    return Fact(key=group, group=group, name=f"Synthetic test {i % GROUPS}", name_raw="synthetic",
                loinc=None, loinc_display=None, panel="Synthetic panel", value_raw=str(i),
                value_kind="number", number=float(i), cmp=None, qual=None, unit_raw="mg/dL",
                unit_ucum="mg/dL", canonical_value=float(i), canonical_unit="mg/dL", conv_rule=None,
                range_raw="1-9", range_low=1.0, range_high=9.0, range_text=None,
                range_source="report", flag=("H" if i % 5 == 0 else None), collected=day)


@pytest.fixture(scope="module")
def big():
    h = make_harness(lanes=[LABS])
    try:
        ac = h.login("member")
        uid = ac.user["id"]
        con, key = db.get_db(), crypto.keyring.for_user(uid)
        rng = random.Random(7)
        store.save_report(con, key, uid, "r_timing", source_kind="manual", status="done",
                          job_id=None, payload={})
        for start in range(0, ROWS, 500):
            store.save_facts(con, key, uid, "r_timing",
                             [_fact(i, rng) for i in range(start, min(ROWS, start + 500))])
        for i in range(EVENTS):
            timeline.emit(uid, card="labs", kind="manual_entry",
                          occurred_at=(f"20{rng.randint(10, 26):02d}-{rng.randint(1, 12):02d}-"
                                       f"{rng.randint(1, 28):02d}"),
                          title=f"Synthetic event {i}", ref_type="labs_report", ref_id="r_timing")
        yield con, key, uid
    finally:
        h.close()


def _best(fn, tries: int = 3):
    best, result = None, None
    for _ in range(tries):
        t0 = time.perf_counter()
        result = fn()
        took = time.perf_counter() - t0
        best = took if best is None else min(best, took)
    return best, result


def test_lab_reads_at_five_thousand_values(big):
    con, key, uid = big
    assert con.execute("SELECT COUNT(*) FROM labs_facts WHERE user_id=?", (uid,)).fetchone()[0] == ROWS
    took, facts = _best(lambda: store.all_facts(con, key, uid))
    # every value, not the oldest 500: the cut dropped a person's NEWEST results once they
    # had more (bug scan 2026-11-22, S5; ERRATA E33). This line pinned the cut before.
    assert len(facts) == ROWS and took < 1.0, f"all_facts took {took:.3f}s"
    days = [(f.fact.collected is not None, f.fact.collected or "", f.created, f.id) for f in facts]
    assert days == sorted(days), "oldest first, values with no day before the rest"
    took, series = _best(lambda: store.series(con, key, uid, "synthetic_group_03"))
    assert len(series) == ROWS // GROUPS and took < 0.25, f"series took {took:.3f}s"
    took, latest = _best(lambda: store.latest_by_group(con, key, uid))
    assert len(latest) == GROUPS and took < 2.5, f"latest_by_group took {took:.3f}s"
    took, summary = _best(lambda: store.summary(con, key, uid))
    assert summary["analytes_tracked"] == GROUPS and took < 2.5, f"summary took {took:.3f}s"


def test_timeline_reads_at_five_thousand_events(big):
    con, key, uid = big
    took, events = _best(lambda: timeline.list(uid, limit=200))
    assert len(events) == 200 and took < 1.0, f"timeline.list took {took:.3f}s"
    order = [(e["occurred_at"], e["id"]) for e in events]
    assert order == sorted(order, reverse=True), "newest first, then the later entry first"
    took, events = _best(lambda: timeline.list(uid, since="2015-01-01", until="2015-12-31", limit=1000))
    assert events and all(e["occurred_at"].startswith("2015-") for e in events) and took < 1.0
