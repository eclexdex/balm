"""LitSearch wrapper unit tests: duck-typed client preference, HTTP fallback
through the core choke point (injected stubs), honest degradation, auditing,
per-call deadlines, and the live engine's real shapes (passages with markup,
/doc without an abstract key, /stats with nested totals)."""
from __future__ import annotations

import pytest
from balm.core.ai import AIUnavailable, LitHit

from balm.lanes.library import lit
from balm.lanes.library.lit import (DEADLINES, LitSearch, corpus_documents,
                                    is_timeout, plain_text, tidy_citation)


class Settings:
    lit_base = "http://lit.test:8443"


class Recorder:
    def __init__(self):
        self.calls = []


class SearchOnlyClient(Recorder):
    """What core's LitClient looks like today."""

    def search(self, query, *, k=10, user_id, purpose):
        self.calls.append(("search", query, k))
        return [{"pmid": "1", "title": "Old hit", "journal": "J", "year": 2024,
                 "snippet": "s", "score": 0.9},
                {"pmid": "2", "title": "New hit", "journal": "J", "year": 2026,
                 "snippet": "s", "score": 1.4, "bogus": object()}]


class FullClient(SearchOnlyClient):
    """What CORE will ship after the BOARD request."""

    def doc(self, doc_id, *, user_id, purpose):
        self.calls.append(("doc", doc_id))
        return {"doc_id": doc_id, "title": "T", "authors": "A; B",
                "year": 2026, "abstract": "abs"}

    def similar(self, doc_id, *, k=10, user_id, purpose):
        self.calls.append(("similar", doc_id, k))
        return {"hits": [{"pmid": "9", "title": "S", "year": 2020,
                          "score": 0.5}]}

    def cite(self, doc_id, *, fmt="bibtex", user_id, purpose):
        self.calls.append(("cite", doc_id, fmt))
        return "@article{native,"

    def stats(self, *, user_id, purpose):
        self.calls.append(("stats",))
        return {"documents": 7}


def test_search_normalizes_and_clamps():
    c = SearchOnlyClient()
    svc = LitSearch(c, Settings(), user_id="u1")
    hits = svc.search("q", k=5)
    assert hits[0]["score"] == 0.9
    assert hits[1]["score"] == 1.0  # clamped to [0, 1]
    assert hits[1]["year"] == 2026 and "bogus" not in hits[1]
    assert c.calls == [("search", "q", 5)]


def test_search_min_year_overfetch_cap():
    c = SearchOnlyClient()
    svc = LitSearch(c, Settings(), user_id="u1")
    assert svc.search("q", k=25, min_year=2026) == [
        {"doc_id": "pubmed:2", "pmid": "2", "title": "New hit", "journal": "J",
         "year": 2026, "authors": [], "snippet": "s", "score": 1.0}]
    assert c.calls[0][2] == 100  # capped over-fetch, not 25*5=125
    c.calls.clear()
    svc.search("q", k=2, min_year=2026)
    assert c.calls[0][2] == 10  # 5x


def test_extended_methods_prefer_native_client():
    c = FullClient()
    svc = LitSearch(c, Settings(), user_id="u1")
    assert svc.doc("pubmed:1")["authors"] == ["A", "B"]
    assert svc.similar("pubmed:1", k=3)[0]["pmid"] == "9"
    assert svc.cite("pubmed:1", fmt="ama") == "@article{native,"
    assert svc.stats()["documents"] == 7
    assert [c_ for c_ in c.calls[1:]] == [("similar", "pubmed:1", 3),
                                          ("cite", "pubmed:1", "ama"),
                                          ("stats",)]


def test_fallback_http_used_when_client_lacks_methods():
    c = SearchOnlyClient()
    got = {}

    def fake_get(url, *, timeout, **kw):
        got.setdefault("get", []).append((url, timeout))
        if "/doc/" in url:
            return {"doc_id": "pubmed:1", "title": "HTTP doc",
                    "abstract": "a"}
        if "/cite/" in url:
            return {"text": "@article{http,"}
        if "/stats" in url:
            return {"documents": 11}
        raise AssertionError(url)

    def fake_post(url, *, json_body, timeout, **kw):
        got.setdefault("post", []).append((url, json_body, timeout))
        return {"hits": [{"pmid": "7", "title": "HTTP similar",
                          "score": 0.4}]}

    audited = []
    svc = LitSearch(c, Settings(), user_id="u1",
                    audit_fn=lambda action, meta=None: audited.append(action),
                    http_get=fake_get, http_post=fake_post)
    assert svc.doc("pubmed:1")["title"] == "HTTP doc"
    assert svc.similar("pubmed:1", k=2)[0]["pmid"] == "7"
    assert svc.cite("pubmed:1") == "@article{http,"
    assert svc.stats()["documents"] == 11
    # URLs are quoted through the choke-point helpers; each call carries the
    # deadline for its kind (the doc is asked for WITH its texts)
    assert got["get"] == [
        ("http://lit.test:8443/doc/pubmed%3A1?full=true", DEADLINES["doc"]),
        ("http://lit.test:8443/cite/pubmed%3A1?format=bibtex", DEADLINES["cite"]),
        ("http://lit.test:8443/stats", DEADLINES["stats"]),
    ]
    assert got["post"] == [("http://lit.test:8443/similar",
                            {"doc_id": "pubmed:1", "k": 2},
                            DEADLINES["similar"])]
    # fallback calls are audited like LitClient audits /search
    assert audited == ["lit.doc", "lit.similar", "lit.cite", "lit.stats"]


def test_fallback_failure_raises_ai_unavailable_and_audits_not_ok():
    c = SearchOnlyClient()

    def boom(url, **kw):
        raise AIUnavailable("gate unreachable: ConnectError")

    audited = []
    svc = LitSearch(c, Settings(), user_id="u1",
                    audit_fn=lambda action, meta=None: audited.append(
                        (action, meta)),
                    http_get=boom, http_post=boom)
    with pytest.raises(AIUnavailable):
        svc.doc("pubmed:1")
    with pytest.raises(AIUnavailable):
        svc.stats()
    assert [a for a, _ in audited] == ["lit.doc", "lit.stats"]
    assert all(m["ok"] is False for _, m in audited)


def test_cite_parse_is_defensive():
    c = SearchOnlyClient()
    keys = []

    def get(url, *, timeout, **kw):
        keys.append(url.split("?")[0].rsplit("/", 1)[-1])
        return {"ama": "plain ama line"} if "ama" in url else {}

    svc = LitSearch(c, Settings(), user_id="u1", http_get=get)
    assert svc.cite("pubmed:1", fmt="ama") == "plain ama line"
    with pytest.raises(AIUnavailable):
        svc.cite("pubmed:1", fmt="bibtex")  # {} has no citation key


def test_doc_junk_raises_ai_unavailable():
    svc = LitSearch(SearchOnlyClient(), Settings(), user_id="u1",
                    http_get=lambda url, **kw: "not-a-dict")
    with pytest.raises(AIUnavailable):
        svc.doc("pubmed:1")


def test_client_search_failure_propagates():
    class Down:
        def search(self, query, *, k, user_id, purpose):
            raise AIUnavailable("down")

    svc = LitSearch(Down(), Settings(), user_id="u1")
    with pytest.raises(AIUnavailable):
        svc.search("q")


# ------------------------------------------------------------- deadlines
def test_deadlines_fit_the_measured_engine():
    """Live engine 2026-11-09: search 9-20 s, similar ~8 s, stats ~10 s
    (12-15 s under load), doc and cite ~10 ms."""
    assert DEADLINES == {"search": 45.0, "similar": 30.0, "stats": 20.0,
                         "doc": 10.0, "cite": 10.0}
    svc = LitSearch(SearchOnlyClient(), Settings(), user_id="u1")
    assert svc.deadline("stats") == 20.0 and svc.deadline("search") == 45.0
    # an explicit timeout (a caller on a budget) overrides every kind
    quick = LitSearch(SearchOnlyClient(), Settings(), user_id="u1", timeout=1.5)
    assert {quick.deadline(k) for k in DEADLINES} == {1.5}


def test_deadlines_reach_a_client_that_accepts_them():
    seen = {}

    class Timed:
        def search(self, query, *, k=10, user_id, purpose, timeout):
            seen["search"] = timeout
            return []

        def doc(self, doc_id, *, user_id, purpose, timeout, full=False):
            seen["doc"] = (timeout, full)
            return {"doc_id": doc_id, "title": "T", "abstract": "a"}

        def similar(self, doc_id, *, k=10, user_id, purpose, timeout):
            seen["similar"] = timeout
            return []

        def cite(self, doc_id, *, fmt="bibtex", user_id, purpose, timeout):
            seen["cite"] = timeout
            return "c"

        def stats(self, *, user_id, purpose, timeout):
            seen["stats"] = timeout
            return {}

    svc = LitSearch(Timed(), Settings(), user_id="u1")
    svc.search("q")
    svc.doc("pubmed:1")
    svc.similar("pubmed:1")
    svc.cite("pubmed:1")
    svc.stats()
    assert seen == {"search": 45.0, "doc": (10.0, True), "similar": 30.0,
                    "cite": 10.0, "stats": 20.0}


def test_is_timeout_believes_a_core_that_classifies_its_failures():
    """ERRATA E17: AITimeout carries code "ai_timeout"; anything else that
    core has classified (down, refused, cannot connect) is not a timeout,
    however long it took and whatever it says."""
    class Classified(Exception):
        def __init__(self, code, text=""):
            super().__init__(text)
            self.code = code

    assert is_timeout(Classified("ai_timeout"), 0.1, 45.0)
    assert not is_timeout(Classified("ai_unavailable"), 0.1, 45.0)
    assert not is_timeout(
        Classified("ai_unavailable", "gate unreachable: ConnectTimeout"),
        44.9, 45.0)
    assert not is_timeout(Classified("ai_truncated"), 44.9, 45.0)


def test_is_timeout_on_an_unclassifying_core_goes_by_time_then_wording():
    """The core in production today raises a bare AIUnavailable for all."""
    class Bare(Exception):
        pass

    down = Bare("gate unreachable: ConnectError")
    assert not is_timeout(down, 0.2, 45.0)
    assert is_timeout(down, 44.9, 45.0)          # it used the whole deadline
    assert is_timeout(down, 40.5, 45.0)          # 90% counts
    assert not is_timeout(down, 40.4, 45.0)
    for wording in ("gate unreachable: ReadTimeout",
                    "service time budget exhausted",
                    "service did not answer in time: ReadTimeout"):
        assert is_timeout(Bare(wording), 0.1, 45.0), wording
    # failing to connect at all is "not reachable", never "too slow"
    assert not is_timeout(Bare("gate unreachable: ConnectTimeout"), 0.1, 45.0)
    assert not is_timeout(Bare("gate returned 500"), 0.1, 45.0)


# ----------------------------------------------- the engine's real shapes
ENGINE_HITS = [  # /search answers with passages; scores are raw logits
    {"chunk_id": "pubmed:36564195#1", "doc_id": "pubmed:36564195",
     "text": "<h4>Background</h4>Primary care physicians see lumps&nbsp;and"
             " bumps.<h4>Methods</h4>A narrative review, p&lt;0.05.",
     "rerank_score": 12.78, "fused_score": 0.0164, "rank": 2,
     "provenance": {"pmid": "36564195", "pmcid": "", "doi": "10.3122/x",
                    "title": "Practical Management of Lumps and Bumps.",
                    "journal": "JABFM", "pub_date": "2022",
                    "section": "Abstract"}},
    {"chunk_id": "pubmed:9713245#0", "doc_id": "pubmed:9713245",
     "text": "I have developed a lump on my ankle, which my doctor calls a"
             " ganglion cyst.",
     "rerank_score": 15.13,
     "provenance": {"pmid": "9713245",
                    "title": "I have developed a lump on my ankle, which my"
                             " doctor calls a ganglion cyst.",
                    "journal": "Mayo Clin Health Lett", "pub_date": "1998",
                    "section": "Title"}},
    {"chunk_id": "pubmed:36564195#11", "doc_id": "pubmed:36564195",
     "text": "A later body passage of the first paper.",
     "rerank_score": 2.5,
     "provenance": {"pmid": "36564195",
                    "title": "Practical Management of Lumps and Bumps.",
                    "journal": "JABFM", "pub_date": "2022", "section": "Body"}},
    {"chunk_id": "pubmed:38486309#3", "doc_id": "pubmed:38486309",
     "text": "Synovial sarcoma of the hand.", "rerank_score": -1.57,
     "provenance": {"pmid": "38486309", "title": "Synovial sarcoma.",
                    "journal": "J", "pub_date": "2024"}},
]


def test_engine_passages_become_one_readable_result_per_paper():
    class Engine:
        def search(self, query, *, k=10, user_id, purpose):
            return ENGINE_HITS

    hits = LitSearch(Engine(), Settings(), user_id="u1").search("q", k=10)
    assert [h["doc_id"] for h in hits] == ["pubmed:36564195", "pubmed:9713245",
                                           "pubmed:38486309"]
    first, title_only, weak = hits
    assert first["snippet"] == ("Background: Primary care physicians see lumps"
                                " and bumps. Methods: A narrative review,"
                                " p<0.05.")
    assert first["year"] == 2022 and first["journal"] == "JABFM"
    assert title_only["snippet"] == ""       # the passage WAS the title
    assert title_only["year"] == 1998
    # raw logits are not a 0..1 relevance: the field is only kept in range
    assert first["score"] == 1.0 and weak["score"] == 0.0
    for h in hits:
        assert "<h4>" not in h["snippet"] and "</" not in h["snippet"]
        assert "&nbsp;" not in h["snippet"] and "&lt;" not in h["snippet"]


def test_core_lithit_dataclasses_get_a_usable_doc_id():
    """Core's LitHit keeps only `pmid`; every other call needs the doc id."""
    class Core:
        def search(self, query, *, k=10, user_id, purpose):
            return [LitHit(pmid="41562834", title="T", journal="J", year=2026,
                           snippet="s", score=15.36),
                    LitHit(pmid="pmc:PMC12821589", title="U", journal="J",
                           year=0, snippet="s", score=0.2)]

    hits = LitSearch(Core(), Settings(), user_id="u1").search("q")
    assert hits[0]["doc_id"] == "pubmed:41562834" and hits[0]["score"] == 1.0
    assert hits[1]["doc_id"] == "pmc:PMC12821589"   # never prefixed twice
    assert hits[1]["year"] is None                  # 0 means unknown


def test_similar_hits_keep_the_year_from_a_top_level_pub_date():
    def fake_post(url, *, json_body, timeout, **kw):
        return {"hits": [{"doc_id": "pubmed:28585186", "distance": 0.6053,
                          "title": "Tumors of the hand.", "journal": "EJOST",
                          "pub_date": "2017", "pmid": "28585186"},
                         {"doc_id": "pubmed:28585186", "title": "again"}]}

    svc = LitSearch(SearchOnlyClient(), Settings(), user_id="u1",
                    http_post=fake_post, audit_fn=lambda *a, **k: None)
    hits = svc.similar("pubmed:1", k=5)
    assert len(hits) == 1 and hits[0]["year"] == 2017
    assert hits[0]["doc_id"] == "pubmed:28585186"


def test_plain_text_strips_markup_but_keeps_comparisons():
    assert plain_text("<h4>Background</h4>A.<h4>Methods:</h4>B.") == \
        "Background: A. Methods: B."
    assert plain_text("<h4>Background</h4>A.<h4>Methods</h4>B.",
                      paragraphs=True) == "Background: A.\n\nMethods: B."
    assert plain_text("CO<sub>2</sub> and H<sup>+</sup>") == "CO2 and H+"
    assert plain_text("Figures&nbsp; 3 &amp; 4\u00a0here") == "Figures 3 & 4 here"
    assert plain_text("p<0.05 and a<b when n>10") == "p<0.05 and a<b when n>10"
    assert plain_text("one<br/>two<p>three</p>") == "one two three"
    assert plain_text('see <a href="https://x.test/y">this</a> and <span'
                      ' class="hl">that</span>') == "see this and that"
    assert plain_text('<h4 class="t">Aim</h4>To test.') == "Aim: To test."
    assert plain_text(None) == "" and plain_text("") == ""
    assert plain_text("a\n\n\n b \n c", paragraphs=True) == "a\n\nb c"


DOC_PREVIEWS = {  # GET /doc/{id}: no abstract/authors/year keys at all
    "doc_id": "pubmed:36564195", "pmid": "36564195", "source": "pubmed+oa_ft",
    "title": "Practical Management of Lumps and Bumps.",
    "journal": "JABFM", "pub_date": "2022",
    "mesh_terms": ["Hand", "Ankle", "Humans"], "chunk_count": 3,
    "source_version": "balm-cac-lit/L16-msk-ankle", "lane": "L16-msk-ankle",
    "chunks": [
        {"chunk_id": "pubmed:36564195#0", "section": "Title",
         "preview": "Practical Management of Lumps and Bumps.", "chars": 40},
        {"chunk_id": "pubmed:36564195#1", "section": "Abstract",
         "preview": "<h4>Background</h4>Primary care physicians encounter",
         "chars": 735},
        {"chunk_id": "pubmed:36564195#10", "section": "Body",
         "preview": "J Am Board Fam Med: first published as", "chars": 2331},
    ],
}
DOC_FULL = {**DOC_PREVIEWS, "chunk_texts": [
    {"chunk_id": "pubmed:36564195#0",
     "text": "Practical Management of Lumps and Bumps."},
    {"chunk_id": "pubmed:36564195#1",
     "text": "<h4>Background</h4>Primary care physicians encounter many"
             " patients.<h4>Conclusions</h4>We provide indications."},
    {"chunk_id": "pubmed:36564195#10", "text": "Body text never shown."},
]}


def test_doc_from_the_live_shape_with_texts():
    d = LitSearch._norm_doc(DOC_FULL)
    assert d["year"] == 2022 and d["authors"] == []
    assert d["topics"] == ["Hand", "Ankle"]  # "Humans" says nothing
    assert d["abstract"] == ("Background: Primary care physicians encounter"
                             " many patients.\n\nConclusions: We provide"
                             " indications.")
    assert d["abstract_partial"] is False
    assert "Body text" not in d["abstract"]
    # nothing internal leaves the lane
    assert set(d) == {"doc_id", "title", "journal", "year", "authors",
                      "abstract", "abstract_partial", "topics"}


def test_doc_previews_only_are_marked_partial_never_passed_off_as_whole():
    d = LitSearch._norm_doc(DOC_PREVIEWS)
    assert d["abstract"] == "Background: Primary care physicians encounter…"
    assert d["abstract_partial"] is True


def test_doc_structured_abstract_is_rebuilt_from_its_labelled_sections():
    data = {"doc_id": "pubmed:32011462", "title": "Pyogenic tenosynovitis.",
            "pub_date": "2020", "chunks": [
                {"chunk_id": "x#0", "section": "Title", "preview": "t", "chars": 1},
                {"chunk_id": "x#1", "section": "Introduction", "chars": 3},
                {"chunk_id": "x#2", "section": "Patient Concerns", "chars": 3},
                {"chunk_id": "x#3", "section": "Unlabelled", "chars": 3}],
            "chunk_texts": [{"chunk_id": "x#1", "text": "Rare."},
                            {"chunk_id": "x#2", "text": "A woman."},
                            {"chunk_id": "x#3", "text": "More."}]}
    d = LitSearch._norm_doc(data)
    assert d["abstract"] == ("Introduction: Rare.\n\nPatient Concerns:"
                             " A woman.\n\nMore.")
    assert d["abstract_partial"] is False
    # full text with no abstract chunk: the body is never dressed up as one
    body_only = {"doc_id": "d", "title": "T", "chunks": [
        {"chunk_id": "d#0", "section": "Title", "preview": "T", "chars": 1},
        {"chunk_id": "d#1", "section": "Body", "preview": "long", "chars": 4},
        {"chunk_id": "d#2", "section": "Methods", "preview": "m", "chars": 1}]}
    assert LitSearch._norm_doc(body_only)["abstract"] == ""
    assert LitSearch._norm_doc({"doc_id": "d", "title": "T"})["abstract"] == ""


def test_doc_a_client_without_full_gets_its_abstract_topped_up_once():
    """Core's LitClient.doc does not pass ?full=true yet: the lane fetches
    the texts through the choke point, audited, and never twice."""
    calls, got, audited = [], [], []

    class PreviewsOnly(SearchOnlyClient):
        def doc(self, doc_id, *, user_id, purpose):   # no `full` parameter
            calls.append(doc_id)
            return dict(DOC_PREVIEWS)

    def fake_get(url, *, timeout, **kw):
        got.append((url, timeout))
        return dict(DOC_FULL)

    svc = LitSearch(PreviewsOnly(), Settings(), user_id="u1",
                    http_get=fake_get,
                    audit_fn=lambda action, meta=None: audited.append(
                        (action, meta["purpose"], meta["ok"])))
    d = svc.doc("pubmed:36564195")
    assert calls == ["pubmed:36564195"]
    assert got == [("http://lit.test:8443/doc/pubmed%3A36564195?full=true",
                    DEADLINES["doc"])]
    assert d["abstract"].startswith("Background: Primary care physicians"
                                    " encounter many patients.")
    assert d["abstract_partial"] is False and d["year"] == 2022
    assert audited == [("lit.doc", "library.doc_text", True)]


def test_doc_top_up_failure_keeps_the_honest_partial():
    class PreviewsOnly(SearchOnlyClient):
        def doc(self, doc_id, *, user_id, purpose):
            return dict(DOC_PREVIEWS)

    def boom(url, **kw):
        raise AIUnavailable("gate unreachable: ConnectError")

    audited = []
    svc = LitSearch(PreviewsOnly(), Settings(), user_id="u1", http_get=boom,
                    audit_fn=lambda action, meta=None: audited.append(meta["ok"]))
    d = svc.doc("pubmed:36564195")
    assert d["abstract"].endswith("…") and d["abstract_partial"] is True
    assert audited == [False]


def test_doc_with_a_whole_abstract_makes_no_second_call():
    def never(url, **kw):
        raise AssertionError("no top-up needed")

    svc = LitSearch(FullClient(), Settings(), user_id="u1", http_get=never)
    d = svc.doc("pubmed:1")
    assert d["abstract"] == "abs" and d["abstract_partial"] is False


def test_corpus_documents_reads_every_known_stats_shape():
    assert corpus_documents({"totals": {"documents": 686663, "chunks": 9}}) == 686663
    assert corpus_documents({"documents": 4242}) == 4242      # older shape
    assert corpus_documents({"docs": 7}) == 7
    assert corpus_documents({"totals": {"documents": 0}}) == 0
    for junk in ({}, None, [], "x", {"totals": {"documents": "many"}},
                 {"documents": True}, {"documents": -5}, {"totals": 3}):
        assert corpus_documents(junk) is None, junk


def test_module_keeps_the_old_timeout_name_for_importers():
    assert lit.FALLBACK_TIMEOUT_S == DEADLINES["search"]


def test_plain_text_citation_loses_the_engines_double_full_stop():
    raw = ("Practical Management of Lumps and Bumps of the Fingers, Hand, and"
           " Ankle.. JABFM. 2022. doi:10.3122/x PMID:36564195")
    assert tidy_citation(raw, "ama") == raw.replace("Ankle..", "Ankle.")
    assert tidy_citation("Wait... what. J. 2020.", "ama") == "Wait... what. J. 2020."
    assert tidy_citation("@article{a,\n  title = {T..}\n}", "bibtex") == \
        "@article{a,\n  title = {T..}\n}"

    class Native(SearchOnlyClient):
        def cite(self, doc_id, *, fmt="bibtex", user_id, purpose):
            return "Title.. J. 2020."

    svc = LitSearch(Native(), Settings(), user_id="u1")
    assert svc.cite("pubmed:1", fmt="ama") == "Title. J. 2020."
    assert svc.cite("pubmed:1", fmt="bibtex") == "Title.. J. 2020."
