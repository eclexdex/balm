"""Library lane test fixtures (CONTRACT §11).

FakeLibLit stands in for the fleet litsearch engine behind the core client
interface: it implements the FULL surface we need (search + the extended
doc/similar/cite/stats requested from CORE on the BOARD). `fail` flags force
AIUnavailable so degraded paths are tested against the real mapping.
"""
from __future__ import annotations

import pytest

from balm.lanes.library import LANE
from balm.testing import make_harness
from balm.testing import LitHit


class FakeLibLit:
    """Duck-typed core LitClient + the requested E11 extensions."""

    def __init__(self):
        self.calls: list[dict] = []
        self.fail_search = False
        self.fail_doc = False
        self.fail_similar = False
        self.fail_cite = False
        self.fail_stats = False
        self.fail_text = "fake litsearch down"  # the AIUnavailable wording
        self.fail_timeout = False  # failures are "ran out of time" instead
        self.raw_hits = None     # engine-shaped /search hits (dicts), if set
        self.stats_body = {"documents": 4242, "chunks": 98765,
                           "tiers": {"t1": 10, "t2": 4232}}
        self.docs = {
            "pubmed:00000001": {
                "doc_id": "pubmed:00000001", "pmid": "00000001",
                "title": "Synthetic study of placeholder imaging",
                "journal": "Journal of Tests", "year": 2026,
                "authors": ["Ada Synthetic", "Bo Fabricated"],
                "abstract": "A wholly synthetic abstract for tests.",
            },
            "pubmed:00000002": {
                "doc_id": "pubmed:00000002", "pmid": "00000002",
                "title": "Fabricated labs reference ranges",
                "journal": "Mock Letters", "year": 2025,
                "authors": ["Cy Mock"],
                "abstract": "Another fake abstract; never a real patient fact.",
            },
        }

    def _failure(self):
        """What core raises: a timeout as core classifies one (AITimeout
        where core has it, else the older bare wording), or plain down."""
        from balm.core import ai

        if self.fail_timeout:
            cls = getattr(ai, "AITimeout", ai.AIUnavailable)
            return cls("service did not answer in time: ReadTimeout")
        return ai.AIUnavailable(self.fail_text)

    # -- core LitClient surface (audits itself in the real client) --------
    def search(self, query, *, k=10, user_id, purpose):
        self.calls.append({"m": "search", "query": query, "k": k,
                           "user_id": user_id, "purpose": purpose})
        if self.fail_search:
            raise self._failure()
        if self.raw_hits is not None:
            return list(self.raw_hits)[:k]
        hits = []
        for i, d in enumerate(self.docs.values()):
            hits.append(LitHit(
                pmid=d["pmid"], title=d["title"], journal=d["journal"],
                year=d["year"], snippet=d["abstract"],
                score=0.97 - i * 0.06))
        return hits[:k]

    # -- requested extensions (exact BOARD signatures) --------------------
    def doc(self, doc_id, *, user_id, purpose):
        self.calls.append({"m": "doc", "doc_id": doc_id,
                           "user_id": user_id, "purpose": purpose})
        if self.fail_doc:
            raise self._failure()
        if doc_id not in self.docs:
            from balm.core.ai import AIUnavailable
            raise AIUnavailable(f"no doc {doc_id}")
        return dict(self.docs[doc_id])

    def similar(self, doc_id, *, k=10, user_id, purpose):
        self.calls.append({"m": "similar", "doc_id": doc_id, "k": k,
                           "user_id": user_id, "purpose": purpose})
        if self.fail_similar:
            raise self._failure()
        return [{"doc_id": other, **{f: v for f, v in d.items()
                                     if f in ("pmid", "title", "journal",
                                              "year", "snippet")},
                 "score": 0.88}
                for other, d in self.docs.items() if other != doc_id][:k]

    def cite(self, doc_id, *, fmt="bibtex", user_id, purpose):
        self.calls.append({"m": "cite", "doc_id": doc_id, "fmt": fmt,
                           "user_id": user_id, "purpose": purpose})
        if self.fail_cite:
            raise self._failure()
        d = self.docs.get(doc_id, {"title": doc_id, "year": 2026})
        if fmt == "ama":
            return "Synthetic A. " + d["title"] + ". J Tests. " + str(d["year"]) + "."
        bib = (
            "@article{synth" + str(d["year"]) + ",\n"
            "  title = {" + d["title"] + "},\n"
            "  journal = {J Tests},\n"
            "  year = {" + str(d["year"]) + "}\n"
            "}"
        )
        return bib

    def stats(self, *, user_id, purpose):
        self.calls.append({"m": "stats", "user_id": user_id,
                           "purpose": purpose})
        if self.fail_stats:
            raise self._failure()
        return dict(self.stats_body)


@pytest.fixture(autouse=True)
def _fresh_stats_cache():
    """The index-size cache is process-wide; no test may inherit another's."""
    from balm.lanes.library import routes

    routes.reset_stats_cache()
    yield
    routes.reset_stats_cache()


@pytest.fixture()
def harness():
    h = make_harness(lanes=[LANE])
    fake = FakeLibLit()
    h.app.state.lit = fake
    h.fake_lit = fake  # tests flip fail_* flags through this
    yield h
    h.close()


@pytest.fixture()
def member(harness):
    return harness.login("member")


@pytest.fixture()
def other(harness):
    return harness.login("member")


@pytest.fixture()
def admin(harness):
    return harness.login("admin")
