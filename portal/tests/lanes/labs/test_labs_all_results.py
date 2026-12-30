""""All results" means all of them (bug scan 2026-11-22, S5).

`store.all_facts` was cut at 500, oldest first. Once a person had more than
500 results, the account export, the "all results" download and Insights lost
the NEWEST ones without a word. Synthetic data only."""
from __future__ import annotations

import json

from balm.core import db as core_db
from balm.lanes.labs.engine import store

NAMES = ["Glucose", "Sodium", "Potassium", "Chloride", "Creatinine", "Calcium"]


def _add_day(ac, day: str, n: int, value: str) -> None:
    rows = [{"name": NAMES[i % len(NAMES)], "value": value, "unit": "mg/dL" if i % len(NAMES) in (0, 4, 5) else "mmol/L"}
            for i in range(n)]
    r = ac.post("/api/labs/manual", json={"collected_at": day, "rows": rows})
    assert r.status_code == 201, r.text


def test_more_than_500_results_are_all_handed_on_newest_included(harness):
    ac = harness.login("member")
    _add_day(ac, "2024-01-10", 200, "4")
    _add_day(ac, "2025-01-10", 200, "5")
    _add_day(ac, "2026-01-10", 200, "6")   # the newest 200: the ones a cut at 500 dropped

    uid = ac.user["id"]
    from balm.core import crypto
    facts = store.all_facts(core_db.get_db(), crypto.keyring.for_user(uid), uid)
    assert len(facts) == 600
    days = [sf.fact.collected for sf in facts]
    assert days == sorted(days), "oldest first, as before"
    assert sum(1 for d in days if d == "2026-01-10") == 200, "the newest results are there"

    got = ac.get("/api/labs/fhir")
    assert got.status_code == 200, got.text
    bundle = json.loads(got.content)
    assert len(bundle["entry"]) == 600, "the 'all results' download holds every result"
    assert "2026-01-10" in got.text
