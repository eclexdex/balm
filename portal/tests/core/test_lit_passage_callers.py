"""Every caller of the literature client, handed passages of full length.

balm.core.ai._parse_hits used to cut a passage (LitHit.snippet) to 512
characters; it now carries a whole passage, up to ai.LIT_PASSAGE_MAX (4,000).
Each caller below gets hits whose passage is that long and must stay inside
its own limits: the Library cuts to what a list shows and what it may save,
lab explain and gene explain pass the passage through to a bounded number of
citations, the swarm's literature seat reads each paper's passage under its
PubMed id (bounded for one paper and in all; its critics get the titles), and
the Literature team reads up to its own limit per paper. (The medication
check has its own test beside its fakes: tests/lanes/meds.)

Synthetic text only.
"""
from __future__ import annotations

import json

import pytest

from balm.core import ai as ai_mod
from balm.testing import LitHit, make_harness

PASSAGE = ("BACKGROUND: a made-up opening sentence about nothing real. " * 30
           + "RESULTS: a made-up finding with the invented number 42. " * 30
           + "CONCLUSIONS: a made-up closing sentence. " * 20)[:ai_mod.LIT_PASSAGE_MAX]
assert len(PASSAGE) == ai_mod.LIT_PASSAGE_MAX == 4000


def long_hits(n: int = 12) -> list:
    return [LitHit(pmid=f"9000{i:04d}", title=f"Synthetic paper {i}", journal="Journal of Tests",
                   year=2020 + i % 5, snippet=PASSAGE, score=1.0 - i / 100) for i in range(n)]


@pytest.fixture
def harness(request):
    h = make_harness(lanes=request.param())
    h.fake_lit.hits = long_hits()
    yield h
    h.close()


def _library():
    from balm.lanes.library import LANE
    return [LANE]


def _labs():
    from balm.lanes.labs import LANE
    return [LANE]


def _genomics():
    from balm.lanes.genomics import LANE
    return [LANE]


@pytest.mark.parametrize("harness", [_library], indirect=True)
def test_the_library_cuts_a_passage_to_what_it_shows_and_can_save_it(harness):
    from balm.lanes.library import engine
    ac = harness.login()
    r = ac.post("/api/library/search", json={"query": "synthetic", "k": 25})
    assert r.status_code == 200, r.text
    hits = r.json()["data"]["hits"]
    assert len(hits) == 12
    assert all(h["snippet"] == PASSAGE[:1024].strip() for h in hits), "the Library keeps its own 1,024"
    assert 1024 <= engine.SNIPPET_MAX
    hit = hits[0]
    saved = ac.post("/api/library/items", json={
        "doc_id": hit["doc_id"], "title": hit["title"], "journal": hit["journal"], "year": hit["year"],
        "authors": "Ada Synthetic", "tags": [], "snippet": hit["snippet"], "score": hit["score"]})
    assert saved.status_code in (200, 201), saved.text
    assert saved.json()["data"]["item"]["snippet"] == hit["snippet"], "what a search returns can be saved as it is"


@pytest.mark.parametrize("harness", [_labs], indirect=True)
def test_lab_explain_passes_whole_passages_to_a_bounded_number_of_citations(harness):
    ac = harness.login()
    rid = ac.post("/api/labs/manual", json={"collected_at": "2026-03-14", "rows": [
        {"name": "Glucose", "value": "102", "unit": "mg/dL", "range": "70-99"}]}).json()["data"]["report_id"]
    fact = ac.get(f"/api/labs/reports/{rid}").json()["data"]["facts"][0]["fact_id"]
    r = ac.post("/api/labs/explain", json={"fact_id": fact})
    assert r.status_code == 200, r.text
    cites = r.json()["data"]["citations"]
    assert len(cites) == 4 == harness.fake_lit.calls[-1]["k"]
    assert all(c["snippet"] == PASSAGE for c in cites)
    assert len(r.content) < 4 * ai_mod.LIT_PASSAGE_MAX + 4000, "four passages and the explanation, no more"
    sent = json.dumps([c["messages"] for c in harness.fake_ai.calls])
    assert "made-up finding" not in sent, "the passages are attached by the app; none goes to the model"


@pytest.mark.parametrize("harness", [_genomics], indirect=True)
def test_gene_explain_passes_whole_passages_to_a_bounded_number_of_citations(harness):
    ac = harness.login()
    r = ac.post("/api/genomics/explain", json={"gene": "KRAS"})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    if data.get("degraded"):                       # the AI part is switched off on some servers
        pytest.skip("genomics AI is off in this configuration")
    cites = data["citations"]
    assert len(cites) == 5 == harness.fake_lit.calls[-1]["k"]
    assert all(c["snippet"] == PASSAGE for c in cites)
    sent = json.dumps([c["messages"] for c in harness.fake_ai.calls])
    assert "made-up finding" not in sent


def test_the_swarm_literature_seat_reads_each_passage_bounded_and_its_critics_get_titles():
    from balm.lanes.swarm.engine import run
    hits = long_hits(8)
    # the critics' list of the papers that may be cited: no passage in it
    lines = run._lit_lines(hits, "synthetic terms")
    assert "made-up" not in lines and len(lines) < 8 * 120 + 200, "pmid, year and title only"
    assert lines.count("pmid:") == 9      # the heading names the form, then one line per paper
    # the scout's own prompts (it used to get the same list): each paper's passage, whole, under its pmid
    read = run._lit_lines(hits, "synthetic terms", passages=True)
    assert all(f"\n- pmid:9000{i:04d} ({2020 + i % 5}) Synthetic paper {i}\n"
               f"  passage of pmid:9000{i:04d}: {PASSAGE.strip()}" in read for i in range(8))
    assert run.LIT_PASSAGE_CHARS == ai_mod.LIT_PASSAGE_MAX, "one paper: the most one hit carries"
    assert 8 * len(PASSAGE.strip()) < len(read) < run.LIT_SECTION_CHARS == 40000, "all of them: bounded"


def test_the_literature_team_reads_each_paper_up_to_its_own_limit():
    from balm.lanes.litteam import engine
    found = engine.evidence_from_hits(long_hits(12))
    assert len(found) == engine.MAX_HITS == 8
    assert all(e["snippet"] == PASSAGE.strip()[:engine.SNIPPET_CAP] for e in found)
    assert "RESULTS: a made-up finding" in found[0]["snippet"], "past the opening: the results are there"
    shown = json.dumps(engine._for_model(found), ensure_ascii=True)
    assert len(shown) < engine.MAX_HITS * (engine.SNIPPET_CAP + 400), "one turn's evidence stays bounded"
