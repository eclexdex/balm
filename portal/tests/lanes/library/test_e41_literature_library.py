"""ERRATA E41, literature group: the Library defects the bug hunt of
24 November 2026 found, as tests. Each test here failed on a2a8009.

Fixtures (harness with FakeLibLit, member) come from this folder's conftest.
Synthetic data only; no network.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from balm.core import crypto, db
from balm.core.ai import AITimeout, AIUnavailable, GateStatusError
from balm.lanes.library import engine
from balm.lanes.library import routes as R
from balm.lanes.library.lit import plain_text
from balm.testing import LitHit


def save(c, doc_id="pubmed:00000001", **kw):
    body = {"doc_id": doc_id, "title": kw.pop("title", "Synthetic study one"), "journal": "J Synth",
            "year": 2021, "tags": []}
    body.update(kw)
    return c.post("/api/library/items", json=body)


def patch(c, path, body):
    return c._c.patch(path, json=body, headers=c._headers())


def store_of(c):
    return engine.Store(c.user["id"], db.get_db(), crypto.keyring.for_user(c.user["id"]))


def export_rc(c):
    return SimpleNamespace(user=SimpleNamespace(id=c.user["id"]), db=db.get_db(),
                           ukey=crypto.keyring.for_user(c.user["id"]))


def date_items(c, days):
    """Give the saved papers created stamps one day apart, oldest first."""
    with db.tx():
        for doc_day, item in zip(days, sorted(store_of(c).list(), key=lambda it: it["title"])):
            db.get_db().execute("UPDATE library_items SET created=? WHERE id=?", (doc_day, item["id"]))


# ---------------------------------------------------------------------------
# 5. library-pre-1900-paper-unsaveable. Search shows a paper's year as the
# index gives it; saving refused every year before 1900, so such a paper could
# never go on the shelf.
# ---------------------------------------------------------------------------
def test_a_paper_from_before_1900_can_be_saved_with_its_year(harness, member):
    harness.fake_lit.raw_hits = [LitHit(pmid="00000009", title="Synthetic old report", journal="J Old", year=1895,
                                        snippet="A made-up 19th-century passage.", score=0.8)]
    hit = member.post("/api/library/search", json={"query": "synthetic old"}).json()["data"]["hits"][0]
    assert hit["year"] == 1895
    saved = save(member, doc_id=hit["doc_id"], title=hit["title"], year=hit["year"])
    assert saved.status_code == 200, saved.text
    item = saved.json()["data"]["item"]
    assert item["year"] == 1895
    assert patch(member, f"/api/library/items/{item['id']}", {"year": 1665}).json()["data"]["item"]["year"] == 1665
    for impossible in (999, 0, -5, 2101):   # not a year a paper was published in: still refused
        r = save(member, doc_id=f"pubmed:7{abs(impossible):07d}", year=impossible)
        assert r.status_code == 400, impossible
    assert member.post("/api/library/search", json={"query": "synthetic old", "min_year": 1899}).status_code == 400, \
        "the 'published in or after' filter keeps its own range"


# ---------------------------------------------------------------------------
# 6. library-2000-cap-invisible-item. The shelf read the newest 2,000 rows
# and filtered afterwards: past that the oldest papers were not listed, not
# found, not counted and could not be removed, yet saving one again was
# refused as "already saved". 7 (in part): the account export's items too.
# ---------------------------------------------------------------------------
def test_a_shelf_past_two_thousand_papers_lists_finds_counts_and_removes_every_one(harness, member):
    s = store_of(member)
    oldest = s.save({"doc_id": "pubmed:10000000", "title": "Synthetic oldest paper zebra", "tags": ["old"]})
    with db.tx():   # it was saved a year ago (bookkeeping column only)
        db.get_db().execute("UPDATE library_items SET created='2025-11-24T10:00:00+00:00' WHERE id=?", (oldest["id"],))
    for n in range(1, 2001):
        s.save({"doc_id": f"pubmed:2{n:07d}", "title": f"Synthetic paper {n}"})
    listed = member.get("/api/library/items").json()["data"]
    assert listed["count"] == 2001 and listed["items"][-1]["id"] == oldest["id"]
    found = member.get("/api/library/items", params={"q": "zebra"}).json()["data"]
    tagged = member.get("/api/library/items", params={"tag": "old"}).json()["data"]
    assert [it["id"] for it in found["items"]] == [oldest["id"]] == [it["id"] for it in tagged["items"]]
    assert member.get("/api/library/summary").json()["data"]["items"] == 2001
    items_json = json.loads(R.account_export(export_rc(member))["items.json"])
    assert len(items_json) == 2001 and items_json[-1]["doc_id"] == "pubmed:10000000"
    assert member.delete(f"/api/library/items/{oldest['id']}").status_code == 200
    again = save(member, doc_id="pubmed:10000000", title="Synthetic oldest paper zebra")
    assert again.status_code == 200, again.text


# ---------------------------------------------------------------------------
# 7. library-account-export-note-cap. The account export's notes stopped at
# 2,000, silently (ERRATA E33: the account export cuts nothing).
# ---------------------------------------------------------------------------
def test_the_account_export_holds_every_note(harness, member):
    s = store_of(member)
    item = s.save({"doc_id": "pubmed:00000001", "title": "Synthetic study one"})
    for n in range(2005):
        s.add_note(item["id"], f"SYNTHETIC note number {n}")
    text = R.account_export(export_rc(member))["notes.txt"].decode("utf-8")
    assert text.count("SYNTHETIC note number") == 2005
    assert "\nSYNTHETIC note number 0\n" in text and "\nSYNTHETIC note number 2004\n" in text


# ---------------------------------------------------------------------------
# 8. library-export-one-404-disables-citations. One saved paper the index no
# longer holds (its citation answers 404) made the export treat the service
# as down: every other paper without a stored citation was built locally, on
# every export.
# ---------------------------------------------------------------------------
@pytest.fixture
def shelf_of_three(harness, member, monkeypatch):
    for n in (1, 2, 3):
        assert save(member, doc_id=f"pubmed:0000000{n}", title=f"Synthetic study {n}").status_code == 200
    date_items(member, [f"2026-11-2{n}T10:00:00+00:00" for n in (1, 2, 3)])   # newest first: 3, 2, 1
    asked, plain, failure = [], harness.fake_lit.cite, {}

    def cite(doc_id, **kw):
        asked.append(doc_id)
        if doc_id == "pubmed:00000003" and failure.get("error") is not None:
            raise failure["error"]
        return plain(doc_id, **kw)
    monkeypatch.setattr(harness.fake_lit, "cite", cite)
    return asked, failure


@pytest.mark.parametrize("status", [404, 410, 422])
def test_one_paper_the_index_no_longer_holds_does_not_stop_citations_for_the_others(member, shelf_of_three, status):
    asked, failure = shelf_of_three
    failure["error"] = GateStatusError(status)
    first = member.get("/api/library/export", params={"format": "bibtex"}).text
    assert asked == ["pubmed:00000003", "pubmed:00000002", "pubmed:00000001"]
    assert "% degraded: 1 entr(s) built locally" in first and first.count("built locally from saved metadata") == 1
    assert first.count("@article{synth20") == 2, "the two papers the index holds are cited by it"
    second = member.get("/api/library/export", params={"format": "bibtex"}).text
    assert asked[3:] == ["pubmed:00000003"], "the others were stored and are not asked again"
    assert "% degraded: 1 entr(s)" in second


@pytest.mark.parametrize("error", [AITimeout("synthetic: did not answer in time"), GateStatusError(503),
                                   GateStatusError(429), AIUnavailable("synthetic: unreachable")])
def test_a_service_that_is_slow_down_or_busy_is_still_asked_only_once(member, shelf_of_three, error):
    asked, failure = shelf_of_three
    failure["error"] = error
    text = member.get("/api/library/export", params={"format": "ama"}).text
    assert asked == ["pubmed:00000003"], "one deadline spent, not one per saved paper"
    assert "degraded: 3 citation(s) built locally" in text


# ===========================================================================
# Second review of this group (REVIEW-literature.md, 3 December 2026).
# ===========================================================================

# ---------------------------------------------------------------------------
# Review 1. plain_text dropped <sup> and kept its digits, so a number changed
# meaning on the Library card and in what the Literature team reads:
# "10<sup>5</sup>" became "105". A superscript made of digits that stands on
# something is written after "^". These failed before the change.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("raw,clean", [
    ("Viral load stayed &gt;10<sup>5</sup> copies/mL", "Viral load stayed >10^5 copies/mL"),
    ("platelets fell below 50 x 10<sup>9</sup>/L", "platelets fell below 50 x 10^9/L"),
    ("(p &lt; 10<sup>-5</sup>)", "(p < 10^-5)"),
    ("a body surface of 1.7 m<sup>2</sup>", "a body surface of 1.7 m^2"),
    ("12 cells/mm<sup>3</sup> and 4 s<sup>-1</sup>", "12 cells/mm^3 and 4 s^-1"),
    ("p = 3 × 10<sup>−8</sup>", "p = 3 × 10^−8"),          # a true minus sign
    ("p = 3 &times; 10<sup>&minus;8</sup>", "p = 3 × 10^−8"),        # ... sent as an entity
    ("10<sup>2.5</sup> and 10<sup>+3</sup>", "10^2.5 and 10^+3"),
    ('10<sup class="x"> 6 </sup> cells', "10^6 cells"),
    ("10<SUP>6</SUP> cells", "10^6 cells"),
    ("10<sup><b>5</b></sup> copies", "10^5 copies"),
    ("<i>R</i><sup>2</sup> = 0.87 and χ<sup>2</sup> = 4.1", "R^2 = 0.87 and χ^2 = 4.1"),
    ("&chi;<sup>2</sup> = 4.1 and (a + b)<sup>2</sup>", "χ^2 = 4.1 and (a + b)^2"),
    # reference marks set as superscripts never run into the number before them
    ("in 40 people<sup>1,2</sup> and a further 12<sup>3-5</sup>", "in 40 people^1,2 and a further 12^3-5"),
])
def test_a_superscript_number_is_written_as_an_exponent_not_run_into_what_it_stands_on(raw, clean):
    assert plain_text(raw) == clean
    assert plain_text(f"<h4>Results</h4>{raw}", paragraphs=True) == f"Results: {clean}"


@pytest.mark.parametrize("raw,clean", [
    ("CO<sub>2</sub> and HbA<sub>1c</sub>", "CO2 and HbA1c"),
    ("FEV<sub>1</sub>, PM<sub>2.5</sub>, log<sub>10</sub> and IC<sub>50</sub>", "FEV1, PM2.5, log10 and IC50"),
    ("H<sup>+</sup>, Ca<sup>2+</sup> and CD4<sup>+</sup> cells", "H+, Ca2+ and CD4+ cells"),
    ("the 10<sup>th</sup> percentile and 12.5<sup>a</sup>", "the 10th percentile and 12.5a"),
    ("<sup>18</sup>F-FDG, [<sup>11</sup>C]choline and <sup>99m</sup>Tc", "18F-FDG, [11C]choline and 99mTc"),
    ("&nbsp;<sup>1</sup>A made-up department", "1A made-up department"),
    ("p&lt;0.05 and 10&lt;sup&gt;5&lt;/sup&gt;", "p<0.05 and 10<sup>5</sup>"),   # escaped markup is text
    ("p<0.05 and a<b when n>10", "p<0.05 and a<b when n>10"),
])
def test_subscripts_charges_ordinals_and_isotopes_read_as_they_did(raw, clean):
    assert plain_text(raw) == clean


def test_the_library_shows_an_exponent_as_an_exponent_in_search_and_on_the_paper(harness, member):
    harness.fake_lit.raw_hits = [LitHit(
        pmid="00000007", title="Made-up viral load above 10<sup>5</sup> copies/mL", journal="J Synth", year=2024,
        snippet="Viral load stayed &gt;10<sup>5</sup> copies/mL in a made-up cohort; platelets fell below "
                "50 x 10<sup>9</sup>/L (p &lt; 10<sup>-5</sup>) at 30 kg/m<sup>2</sup>; CO<sub>2</sub> was unchanged.",
        score=0.9)]
    hit = member.post("/api/library/search", json={"query": "synthetic viral load"}).json()["data"]["hits"][0]
    assert hit["title"] == "Made-up viral load above 10^5 copies/mL"
    assert hit["snippet"] == ("Viral load stayed >10^5 copies/mL in a made-up cohort; platelets fell below "
                              "50 x 10^9/L (p < 10^-5) at 30 kg/m^2; CO2 was unchanged.")
    harness.fake_lit.docs["pubmed:00000007"] = {
        "doc_id": "pubmed:00000007", "pmid": "00000007", "title": "Made-up viral load above 10<sup>5</sup> copies/mL",
        "journal": "J Synth", "year": 2024, "authors": [],
        "abstract": "<h4>Results</h4>Viral load stayed &gt;10<sup>5</sup> copies/mL (p &lt; 10<sup>-5</sup>)."}
    doc = member.get("/api/library/doc/pubmed:00000007")
    assert doc.status_code == 200, doc.text
    paper = doc.json()["data"]
    assert "10^5 copies/mL (p < 10^-5)" in json.dumps(paper, ensure_ascii=False)
    assert "105" not in json.dumps(paper) and "10-5" not in json.dumps(paper)
