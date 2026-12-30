"""E41 fixes in Trials (bug hunt of 24 November 2026), through the real routes.

Every trial row here is synthetic (made-up registry numbers and names).
"""
from __future__ import annotations

import threading
import time

from balm.lanes.trials import engine


def ok(r):
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]


def row(nct, title, conditions, *, keywords="", status="RECRUITING"):
    return {"nct_id": nct, "title": title, "status": status, "phase": "PHASE2",
            "study_type": "INTERVENTIONAL", "conditions": conditions,
            "interventions": "Drug: synthetamab", "sponsor": "Synthetic Sponsor",
            "keywords": keywords}


CATALOG = [
    row("NCT00000101", "Synthetic study one", "Breast Cancer"),
    row("NCT00000102", "Synthetic study two", "Metastatic Breast Cancer"),
    row("NCT00000103", "Synthetic study three", "Triple Negative Breast Cancer; Breast Cancer Stage IV"),
    row("NCT00000104", "Synthetic study four", "Lung Cancer"),
    row("NCT00000105", "Synthetic study five", "Synthetic tumour",
        keywords="ECOG 0-1; LVEF 50% or more; measurable disease; no prior SYN-101"),
]


def load(admin):
    ok(admin.post("/api/trials/catalog", json={"source": "synthetic", "trials": CATALOG}))


# ------------------------------------------------ 8. trials-condition-count-mismatch
def test_each_condition_option_counts_the_trials_choosing_it_lists(harness, admin, member):
    load(admin)
    options = ok(member.get("/api/trials/facets"))["facets"]["conditions"]
    assert options, "the catalogue has conditions to offer"
    for opt in options:
        res = ok(member.get("/api/trials/search", params={"condition": opt["value"], "limit": 100}))
        assert opt["count"] == res["total"], (opt, [t["conditions"] for t in res["trials"]])
    by = {o["value"]: o["count"] for o in options}
    assert by["breast cancer"] == 3 and by["lung cancer"] == 1
    # most trials first, as before
    counts = [o["count"] for o in options]
    assert counts == sorted(counts, reverse=True)


def test_a_condition_too_long_to_search_for_is_not_offered(harness, admin, member):
    long = "Synthetic " + "very " * 30 + "long condition name"
    assert len(long) > engine.KW_MAX
    ok(admin.post("/api/trials/catalog", json={"source": "synthetic", "trials": [
        row("NCT00000201", "Synthetic study long", long)]}))
    options = ok(member.get("/api/trials/facets"))["facets"]["conditions"]
    assert long.lower() not in [o["value"] for o in options]


# ------------------------------------------------------- 9. trials-double-save
def test_two_saves_of_one_trial_at_once_keep_it_once(harness, admin, member, monkeypatch):
    load(admin)
    orig = engine.SavedStore.find_by_nct

    def slow_find(self, nct_id):           # a busy server: the check and the insert are apart
        hit = orig(self, nct_id)
        time.sleep(0.3)
        return hit

    monkeypatch.setattr(engine.SavedStore, "find_by_nct", slow_find)
    out = []

    def click():
        out.append(member.post("/api/trials/saved", json={"nct_id": "NCT00000101", "note": ""}).status_code)

    ts = [threading.Thread(target=click) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    monkeypatch.setattr(engine.SavedStore, "find_by_nct", orig)
    saved = ok(member.get("/api/trials/saved"))["saved"]
    assert sorted(out) == [200, 400]
    assert [s["nct_id"] for s in saved].count("NCT00000101") == 1


# ------------------------------------------------- 10. trials-gist-keywords-as-criteria
def test_the_summary_prompt_says_keywords_are_not_eligibility_criteria(harness, admin, member):
    load(admin)
    harness.fake_ai.add_script("Synthetic summary.")
    ok(member.post("/api/trials/gist", json={"nct_id": "NCT00000105"}))
    prompt = [c for c in harness.fake_ai.calls if c["purpose"] == "trials.gist"][-1]["messages"][-1]["content"]
    assert "keywords (search terms, not eligibility criteria): ECOG 0-1; LVEF 50% or more" in prompt
    assert "\nkeywords: " not in prompt
    assert "These fields hold no eligibility criteria" in prompt
    assert "must" in prompt and "required" in prompt      # the words it may not use for them
    assert "the study team decides who can take part" in prompt
