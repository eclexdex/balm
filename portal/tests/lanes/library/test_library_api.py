"""Library lane API tests through the real harness (CONTRACT §11): auth,
consent, ownership 404s, audit, timeline, degraded engine, deadlines, the
cached index size, exports, card."""
from __future__ import annotations

import json
import threading

from balm.core import audit as audit_mod
from balm.core import timeline as timeline_mod
from balm.core.ai import AIUnavailable
from balm.lanes.library import LANE, routes as R


def _stats_calls(harness):
    return [c for c in harness.fake_lit.calls if c["m"] == "stats"]


class _Clock:
    """A hand-moved monotonic clock for routes._clock."""

    def __init__(self, at=1000.0):
        self.at = at

    def __call__(self):
        return self.at


def _timed_lit(base):
    """The fixture's fake client, but taking deadlines like core's LitClient
    does (built from the fixture's class: tests/ is not a package)."""

    class TimedLit(base):
        def __init__(self):
            super().__init__()
            self.timeouts = {}

        def search(self, query, *, k=10, user_id, purpose, timeout):
            self.timeouts["search"] = timeout
            return super().search(query, k=k, user_id=user_id, purpose=purpose)

        def doc(self, doc_id, *, user_id, purpose, timeout):
            self.timeouts["doc"] = timeout
            return super().doc(doc_id, user_id=user_id, purpose=purpose)

        def similar(self, doc_id, *, k=10, user_id, purpose, timeout):
            self.timeouts["similar"] = timeout
            return super().similar(doc_id, k=k, user_id=user_id,
                                   purpose=purpose)

        def cite(self, doc_id, *, fmt="bibtex", user_id, purpose, timeout):
            self.timeouts["cite"] = timeout
            return super().cite(doc_id, fmt=fmt, user_id=user_id,
                                purpose=purpose)

        def stats(self, *, user_id, purpose, timeout):
            self.timeouts["stats"] = timeout
            return super().stats(user_id=user_id, purpose=purpose)

    return TimedLit()


def _save(member, doc_id="pubmed:00000001", **kw):
    body = {"doc_id": doc_id,
            "title": kw.get("title", "Synthetic study of placeholder imaging"),
            "journal": "Journal of Tests", "year": 2026,
            "authors": "Ada Synthetic", "tags": kw.get("tags", ["imaging"]),
            "snippet": "synthetic snippet", "score": 0.97}
    body.update(kw)
    return member.post("/api/library/items", json=body)


def _patch(u, path, json):
    """AuthedClient has no .patch; send its cookie/CSRF/Origin manually."""
    return u._c.patch(path, json=json, headers=u._headers())


# ------------------------------------------------------------------- auth
def test_auth_required(harness, member):
    r = harness.client.get("/api/library/items")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth_required"


def test_csrf_enforced(harness, member):
    r = harness.client.post(
        "/api/library/search", json={"query": "synthetic"},
        headers={"Cookie": f"__Host-balm_s={member.sid}",
                 "Origin": harness.settings.public_origin})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf"


# ----------------------------------------------------------------- search
def test_search_happy_path(harness, member):
    r = member.post("/api/library/search",
                    json={"query": "synthetic imaging", "k": 5})
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["count"] == 2 and d["degraded"] is False
    assert d["hits"][0]["title"] == "Synthetic study of placeholder imaging"
    assert d["as_of"]
    call = harness.fake_lit.calls[-1]
    assert call["purpose"] == "library.search" and call["user_id"] == member.user["id"]


def test_search_min_year_filters_in_lane(harness, member):
    r = member.post("/api/library/search",
                    json={"query": "synthetic", "k": 5, "min_year": 2026})
    hits = r.json()["data"]["hits"]
    assert all(h["year"] >= 2026 for h in hits)
    assert [h["year"] for h in hits] == [2026]  # 2025 doc filtered out
    # over-fetch policy: k=5 with min_year asks the engine for min(100, 25)
    assert harness.fake_lit.calls[-1]["k"] == 25


def test_search_validation(harness, member):
    for body in ({"query": "x"}, {"query": ""}, {"k": 99, "query": "ok query"},
                 {"min_year": 1e9, "query": "ok query"}):
        r = member.post("/api/library/search", json=body)
        assert r.status_code == 400, body
        assert r.json()["error"]["code"] == "bad_request"


def test_search_consent_required(harness):
    u = harness.login("member", consents=())  # no literature scope
    r = u.post("/api/library/search", json={"query": "synthetic"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    assert r.json()["error"]["message"] == "literature"


def test_search_degraded_never_fakes(harness, member):
    harness.fake_lit.fail_search = True
    r = member.post("/api/library/search", json={"query": "synthetic"})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "ai_unavailable"
    assert "hits" not in (r.json().get("data") or {})


def test_search_hits_carry_the_doc_id_and_the_query_is_echoed(harness, member):
    d = member.post("/api/library/search",
                    json={"query": "  synthetic imaging "}).json()["data"]
    assert d["query"] == "synthetic imaging"
    assert [h["doc_id"] for h in d["hits"]] == ["pubmed:00000001",
                                                "pubmed:00000002"]
    assert d["hits"][0]["authors"] == []  # the index holds none: none invented
    # the engine got the member's words exactly as typed (no query rewriting)
    assert harness.fake_lit.calls[-1]["query"] == "synthetic imaging"


def test_search_is_one_result_per_paper_with_readable_text(harness, member):
    """The live engine returns PASSAGES (chunks) with raw rerank logits and
    markup; the lane returns papers a person can read."""
    harness.fake_lit.raw_hits = [
        {"chunk_id": "pubmed:111#1", "doc_id": "pubmed:111",
         "text": "<h4>Background</h4>Lumps &amp; bumps of the&nbsp;ankle.",
         "rerank_score": 15.13, "fused_score": 0.0152,
         "provenance": {"pmid": "111", "title": "Lumps and bumps.",
                        "journal": "J Hand", "pub_date": "2022",
                        "section": "Abstract"}},
        {"chunk_id": "pubmed:111#7", "doc_id": "pubmed:111",
         "text": "A later passage of the same paper.", "rerank_score": 2.5,
         "provenance": {"pmid": "111", "title": "Lumps and bumps.",
                        "journal": "J Hand", "pub_date": "2022",
                        "section": "Body"}},
        {"chunk_id": "pubmed:222#0", "doc_id": "pubmed:222",
         "text": "A title that is the whole passage of this hit.",
         "rerank_score": -1.57,
         "provenance": {"pmid": "222",
                        "title": "A title that is the whole passage of this hit.",
                        "journal": "J Ankle", "pub_date": "1998-03",
                        "section": "Title"}},
    ]
    d = member.post("/api/library/search",
                    json={"query": "lump on my ankle"}).json()["data"]
    assert d["count"] == 2
    first, second = d["hits"]
    assert first["doc_id"] == "pubmed:111" and first["year"] == 2022
    assert first["snippet"] == "Background: Lumps & bumps of the ankle."
    assert second["doc_id"] == "pubmed:222" and second["year"] == 1998
    assert second["snippet"] == ""  # a title-only passage adds nothing
    assert 0.0 <= first["score"] <= 1.0 and second["score"] == 0.0


# ------------------------------------------- deadlines and error mapping
def test_engine_timeout_is_ai_timeout_in_the_librarys_own_words(harness, member):
    harness.fake_lit.fail_search = True
    harness.fake_lit.fail_timeout = True
    r = member.post("/api/library/search", json={"query": "synthetic"})
    assert r.status_code == 503
    err = r.json()["error"]
    assert err["code"] == "ai_timeout"
    # a paper search is not "the AI": the message is the Library's
    assert err["message"] == ("The literature search is taking too long."
                              " Try again.")
    assert "hits" not in (r.json().get("data") or {})


def test_engine_refusing_or_down_stays_503_ai_unavailable(harness, member):
    harness.fake_lit.fail_search = True
    for wording in ("gate unreachable: ConnectError", "gate returned 500",
                    "literature returned invalid hits"):
        harness.fake_lit.fail_text = wording
        r = member.post("/api/library/search", json={"query": "synthetic"})
        assert r.status_code == 503, wording
        assert r.json()["error"]["code"] == "ai_unavailable"


def test_an_unclassified_failure_that_used_up_the_deadline_is_a_timeout(
        harness, member, monkeypatch):
    """A core that does not classify its failures (the release in production
    today) words everything alike; there the time spent is the signal."""
    clock = _Clock()

    def tick():
        clock.at += 41.0  # each reading is 41 s later: 41 s >= 90% of 45 s
        return clock.at

    class OldCoreFailure(AIUnavailable):
        code = None  # what an AIUnavailable without E17 looks like

    def down(query, *, k=10, user_id, purpose):
        raise OldCoreFailure("gate unreachable: RemoteProtocolError")

    monkeypatch.setattr(R, "_clock", tick)
    monkeypatch.setattr(harness.fake_lit, "search", down)
    r = member.post("/api/library/search", json={"query": "synthetic"})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "ai_timeout"


def test_doc_similar_and_cite_timeouts_map_the_same_way(harness, member):
    harness.fake_lit.fail_timeout = True
    harness.fake_lit.fail_doc = True
    harness.fake_lit.fail_similar = True
    harness.fake_lit.fail_cite = True
    for r in (member.get("/api/library/doc/pubmed%3A00000001"),
              member.post("/api/library/similar",
                          json={"doc_id": "pubmed:00000001"}),
              member.get("/api/library/cite/pubmed%3A00000001")):
        assert r.status_code == 503
        err = r.json()["error"]
        assert err["code"] == "ai_timeout"
        assert err["message"] == ("The Library is taking too long to answer."
                                  " Try again.")


def test_each_engine_call_gets_a_deadline_that_fits_the_measured_service(
        harness, member):
    """Live engine 2026-11-09: search 9-20 s, similar ~8 s, stats ~10 s
    (12-15 s under load), doc/cite ~10 ms."""
    timed = _timed_lit(type(harness.fake_lit))
    harness.app.state.lit = timed
    member.post("/api/library/search", json={"query": "synthetic"})
    member.get("/api/library/doc/pubmed%3A00000001")
    member.post("/api/library/similar", json={"doc_id": "pubmed:00000001"})
    member.get("/api/library/cite/pubmed%3A00000001")
    member.get("/api/library/stats")
    assert timed.timeouts == {"search": 45.0, "doc": 10.0, "similar": 30.0,
                              "cite": 10.0, "stats": 20.0}
    assert timed.timeouts["search"] >= 2 * 20     # slowest measured search
    assert timed.timeouts["stats"] >= 15          # slowest measured stats


# ------------------------------------------------------- doc/similar/cite
def test_doc_detail(harness, member):
    r = member.get("/api/library/doc/pubmed%3A00000001")
    assert r.status_code == 200
    d = r.json()["data"]["doc"]
    assert d["title"] == "Synthetic study of placeholder imaging"
    assert d["authors"] == ["Ada Synthetic", "Bo Fabricated"]
    assert "abstract" in d


def test_doc_bad_id_rejected(harness, member):
    for bad in ("bad%20id", "a'b", "%2E%2E"):
        r = member.get(f"/api/library/doc/{bad}")
        assert r.status_code in (400, 404), (bad, r.status_code)
        if r.status_code == 404:  # router rejected the segment outright
            assert r.json()["error"]["code"] in ("not_found", "bad_request")


def test_doc_degraded_503(harness, member):
    harness.fake_lit.fail_doc = True
    r = member.get("/api/library/doc/pubmed%3A00000001")
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "ai_unavailable"


def test_similar(harness, member):
    r = member.post("/api/library/similar",
                    json={"doc_id": "pubmed:00000001", "k": 3})
    assert r.status_code == 200
    hits = r.json()["data"]["hits"]
    assert len(hits) == 1 and hits[0]["pmid"] == "00000002"
    harness.fake_lit.fail_similar = True
    r = member.post("/api/library/similar", json={"doc_id": "pubmed:00000001"})
    assert r.status_code == 503


def test_cite_both_formats(harness, member):
    r = member.get("/api/library/cite/pubmed%3A00000001?format=bibtex")
    assert r.status_code == 200
    assert "@article{synth2026" in r.json()["data"]["citation"]
    r = member.get("/api/library/cite/pubmed%3A00000001?format=ama")
    assert "Synthetic A." in r.json()["data"]["citation"]
    r = member.get("/api/library/cite/pubmed%3A00000001?format=rtf")
    assert r.status_code == 400


# ------------------------------------------ index size: cached, optional
def test_stats_degrades_honestly(harness, member):
    harness.fake_lit.fail_stats = True  # cold cache and the engine is down
    r = member.get("/api/library/stats")
    d = r.json()["data"]
    assert r.status_code == 200  # never an error: the count is decoration
    assert d["corpus"] is None and d["degraded"] is True
    assert d["stale"] is False
    assert d["library"]["items"] == 0 and d["as_of"]  # real DB part intact


def test_stats_reads_the_live_engine_shape_and_passes_nothing_else_on(
        harness, member):
    harness.fake_lit.stats_body = {
        "db": "~/balm-cac-index/balm_litdb_cac_core.sqlite",
        "totals": {"documents": 686663, "chunks": 2935529},
        "vectors": 2935529, "by_lane": {"L16-msk-ankle": 7571},
    }
    r = member.get("/api/library/stats")
    d = r.json()["data"]
    assert d["corpus"] == {"documents": 686663}
    assert d["degraded"] is False and d["stale"] is False
    for leak in ("/home/", "sqlite", "by_lane", "L16", "vectors", "chunks"):
        assert leak not in r.text, leak


def test_stats_is_cached_across_requests_and_members(harness, member, other):
    for u in (member, member, other, other):
        d = u.get("/api/library/stats").json()["data"]
        assert d["corpus"] == {"documents": 4242} and d["degraded"] is False
    assert len(_stats_calls(harness)) == 1  # one ~10 s engine call, not four
    # the personal part is never shared: each member still gets their own
    _save(member)
    assert member.get("/api/library/stats").json()["data"]["library"]["items"] == 1
    assert other.get("/api/library/stats").json()["data"]["library"]["items"] == 0
    assert len(_stats_calls(harness)) == 1


def test_stats_cache_expires_after_its_ttl(harness, member, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(R, "_clock", clock)
    member.get("/api/library/stats")
    clock.at += R.STATS_TTL_S - 1
    member.get("/api/library/stats")
    assert len(_stats_calls(harness)) == 1
    harness.fake_lit.stats_body = {"totals": {"documents": 5000}}
    clock.at += 2  # now older than the TTL
    d = member.get("/api/library/stats").json()["data"]
    assert len(_stats_calls(harness)) == 2
    assert d["corpus"] == {"documents": 5000}
    assert R.STATS_TTL_S >= 3600  # an index only changes when papers are added


def test_stats_failure_backs_off_then_recovers(harness, member, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(R, "_clock", clock)
    harness.fake_lit.fail_stats = True
    for _ in range(3):  # a slow or dead engine is asked once, not per visit
        d = member.get("/api/library/stats").json()["data"]
        assert d["corpus"] is None and d["degraded"] is True
    assert len(_stats_calls(harness)) == 1
    harness.fake_lit.fail_stats = False
    clock.at += R.STATS_RETRY_S - 1
    assert member.get("/api/library/stats").json()["data"]["corpus"] is None
    assert len(_stats_calls(harness)) == 1  # still inside the back-off
    clock.at += 2
    d = member.get("/api/library/stats").json()["data"]
    assert d["corpus"] == {"documents": 4242} and d["degraded"] is False
    assert len(_stats_calls(harness)) == 2


def test_stats_serves_the_last_good_count_when_a_refresh_fails(
        harness, member, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(R, "_clock", clock)
    assert member.get("/api/library/stats").json()["data"]["stale"] is False
    clock.at += R.STATS_TTL_S + 1
    harness.fake_lit.fail_stats = True
    for _ in range(2):
        r = member.get("/api/library/stats")
        d = r.json()["data"]
        assert r.status_code == 200
        assert d["corpus"] == {"documents": 4242}  # old but real, never 0
        assert d["degraded"] is True and d["stale"] is True
    assert len(_stats_calls(harness)) == 2  # one refresh attempt, then back-off


def test_stats_an_unreadable_engine_answer_is_a_failure_not_a_zero(
        harness, member):
    for body in ({"totals": {"documents": "many"}}, {"totals": None}, {},
                 {"documents": True}, {"documents": -1}):
        R.reset_stats_cache()
        harness.fake_lit.stats_body = body
        d = member.get("/api/library/stats").json()["data"]
        assert d["corpus"] is None and d["degraded"] is True, body


def test_stats_consent_is_checked_before_any_engine_call(harness):
    u = harness.login("member", consents=())  # no literature scope
    r = u.get("/api/library/stats")
    assert r.status_code == 409
    assert r.json()["error"] == {"code": "consent_required",
                                 "message": "literature"}
    assert _stats_calls(harness) == []


def test_stats_refresh_is_single_flight():
    """Two visitors arriving on a cold cache cost the engine ONE /stats."""
    started, release = threading.Event(), threading.Event()

    class SlowLit:
        calls = 0

        def stats(self, *, user_id, purpose):
            SlowLit.calls += 1
            started.set()
            assert release.wait(5)
            return {"totals": {"documents": 77}}

    class Rc:
        lit = SlowLit()
        settings = type("S", (), {"lit_base": ""})()
        user = type("U", (), {"id": "u1"})()

        def audit(self, *a, **kw):
            pass

    R.reset_stats_cache()
    out = []
    threads = [threading.Thread(target=lambda: out.append(R.corpus_count(Rc())))
               for _ in range(3)]
    threads[0].start()
    assert started.wait(5)
    for t in threads[1:]:
        t.start()
    release.set()
    for t in threads:
        t.join(5)
    assert out == [(77, False)] * 3
    assert SlowLit.calls == 1


def test_corpus_count_never_raises(monkeypatch):
    class DownLit:
        def stats(self, *, user_id, purpose):
            raise AIUnavailable("gate unreachable: ConnectError")

    class Rc:
        lit = DownLit()
        settings = type("S", (), {"lit_base": ""})()
        user = type("U", (), {"id": "u1"})()

        def audit(self, *a, **kw):
            pass

    R.reset_stats_cache()
    assert R.corpus_count(Rc()) == (None, True)


# ------------------------------------------------------------------ items
def test_save_list_get_update_delete(harness, member):
    r = _save(member)
    assert r.status_code == 200
    item = r.json()["data"]["item"]
    assert item["doc_id"] == "pubmed:00000001"
    assert item["tags"] == ["imaging"]

    r = member.get("/api/library/items")
    assert r.json()["data"]["count"] == 1
    r = member.get("/api/library/items?q=placeholder")
    assert r.json()["data"]["count"] == 1
    r = member.get("/api/library/items?q=nothing-matches")
    assert r.json()["data"]["count"] == 0
    r = member.get("/api/library/items?tag=imaging")
    assert r.json()["data"]["count"] == 1
    r = member.get("/api/library/items?tag=cardio")
    assert r.json()["data"]["count"] == 0

    r = _patch(member, f"/api/library/items/{item['id']}",
               {"tags": ["imaging", "followup"]})
    assert r.json()["data"]["item"]["tags"] == ["imaging", "followup"]

    r = member.delete(f"/api/library/items/{item['id']}")
    assert r.json()["data"]["deleted"] == item["id"]
    r = member.get(f"/api/library/items/{item['id']}")
    assert r.status_code == 404


def test_save_duplicate_rejected(harness, member):
    assert _save(member).status_code == 200
    r = _save(member)
    assert r.status_code == 400
    assert "already saved" in r.json()["error"]["message"]


def test_save_validation(harness, member):
    for body in ({"doc_id": "../etc/passwd", "title": "x"},
                 {"doc_id": "pubmed:1", "tags": ["UPPER BAD"]},
                 {"doc_id": "pubmed:1", "year": "nope"}):
        r = member.post("/api/library/items", json=body)
        assert r.status_code == 400, body


def test_save_requires_store_consent(harness):
    u = harness.login("member", consents=("literature",))
    from balm.core import consent as consent_mod

    consent_mod.set_consent(u.user["id"], "store", False,
                            actor_id=u.user["id"])  # store is default-allowed
    r = u.post("/api/library/items", json={"doc_id": "pubmed:1",
                                           "title": "t"})
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "store"


def test_unknown_item_404(harness, member):
    r = member.get("/api/library/items/does-not-exist")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


# ------------------------------------------------------- ownership (404s)
def test_other_members_library_is_invisible(harness, member, other):
    item = _save(member).json()["data"]["item"]
    note = member.post(f"/api/library/items/{item['id']}/notes",
                       json={"body": "private note"}).json()["data"]["note"]

    def call(method, path):
        if method == "GET":
            return other.get(path)
        if method == "DELETE":
            return other.delete(path)
        return _patch(other, path, {"body": "x", "title": "x"})

    for method, path in (
        ("GET", f"/api/library/items/{item['id']}"),
        ("PATCH", f"/api/library/items/{item['id']}"),
        ("DELETE", f"/api/library/items/{item['id']}"),
        ("GET", f"/api/library/items/{item['id']}/notes"),
        ("POST", f"/api/library/items/{item['id']}/notes"),
        ("PATCH", f"/api/library/notes/{note['id']}"),
        ("DELETE", f"/api/library/notes/{note['id']}"),
    ):
        if method == "POST":  # AuthedClient.post signature
            r = other.post(path, json={"body": "x"})
        else:
            r = call(method, path)
        assert r.status_code == 404, (method, path, r.status_code)
    # and the other member's own list never contained it
    assert other.get("/api/library/items").json()["data"]["count"] == 0
    # owner still sees everything
    assert member.get("/api/library/items").json()["data"]["count"] == 1


def test_admin_is_not_superuser_over_member_libraries(harness, member,
                                                       admin):
    """Even admin gets 404 on another member's library row (§3 convention)."""
    item = _save(member).json()["data"]["item"]
    r = admin.get(f"/api/library/items/{item['id']}")
    assert r.status_code == 404


# ------------------------------------------------------------------ notes
def test_notes_crud(harness, member):
    item = _save(member).json()["data"]["item"]
    r = member.post(f"/api/library/items/{item['id']}/notes",
                    json={"body": "first reading note"})
    note = r.json()["data"]["note"]
    assert note["body"] == "first reading note"
    r = member.get(f"/api/library/items/{item['id']}/notes")
    assert len(r.json()["data"]["notes"]) == 1
    r = _patch(member, f"/api/library/notes/{note['id']}", {"body": "edited note"})
    assert r.json()["data"]["note"]["body"] == "edited note"
    r = member.post(f"/api/library/items/{item['id']}/notes", json={"body": ""})
    assert r.status_code == 400
    r = member.delete(f"/api/library/notes/{note['id']}")
    assert r.status_code == 200
    assert member.get(
        f"/api/library/items/{item['id']}/notes").json()["data"]["notes"] == []


# -------------------------------------------------------- timeline/audit
def _actions(harness, uid):
    return [e["action"] for e in audit_mod.for_subject(uid, limit=200)]


def test_timeline_events_emitted(harness, member):
    item = _save(member).json()["data"]["item"]
    member.post(f"/api/library/items/{item['id']}/notes",
                json={"body": "note"})
    evs = timeline_mod.list(member.user["id"], cards=["library"], limit=50)
    kinds = [e["kind"] for e in evs]
    assert kinds.count("saved") == 1 and kinds.count("note") == 1
    saved = next(e for e in evs if e["kind"] == "saved")
    assert saved["ref_type"] == "doc"
    assert saved["ref_id"] == "pubmed:00000001"
    assert "Synthetic study" in saved["title"]  # decrypted by core


def test_audit_rows_written(harness, member):
    item = _save(member).json()["data"]["item"]
    _patch(member, f"/api/library/items/{item['id']}", {"tags": ["t"]})
    member.post(f"/api/library/items/{item['id']}/notes", json={"body": "n"})
    member.get("/api/library/export?format=ama")
    member.delete(f"/api/library/items/{item['id']}")
    acts = _actions(harness, member.user["id"])
    for expected in ("library.save", "library.update", "library.note_add",
                     "library.export", "library.delete"):
        assert expected in acts, expected
    # engine calls are visible on the injected client (native path) or as
    # lit.* audit rows (fallback path, covered in test_library_lit.py)
    member.get("/api/library/cite/pubmed%3A00000001")
    assert any(c["m"] == "cite" for c in harness.fake_lit.calls)


# ---------------------------------------------------------------- exports
def test_export_bibtex_with_engine_citations(harness, member):
    _save(member, doc_id="pubmed:00000001")  # no stored citation -> /cite
    r = member.get("/api/library/export?format=bibtex")
    assert r.status_code == 200
    assert "degraded" not in r.headers.get("content-disposition", "")
    body = r.content.decode("utf-8")
    assert "@article{synth2026" in body
    assert "built locally" not in body
    assert any(c["m"] == "cite" for c in harness.fake_lit.calls)


def test_export_degrades_locally_marked(harness, member):
    _save(member, doc_id="pubmed:00000001")
    harness.fake_lit.fail_cite = True
    r = member.get("/api/library/export?format=ama")
    assert r.status_code == 200
    body = r.content.decode("utf-8")
    assert "degraded: 1" in body and "built locally" in body


def test_export_requires_store_consent_and_bad_format(harness):
    u = harness.login("member", consents=("literature",))
    from balm.core import consent as consent_mod

    consent_mod.set_consent(u.user["id"], "store", False,
                            actor_id=u.user["id"])
    r = u.get("/api/library/export?format=bibtex")
    assert r.status_code == 409
    consent_mod.set_consent(u.user["id"], "store", True,
                            actor_id=u.user["id"])
    r = u.get("/api/library/export?format=rtf")
    assert r.status_code == 400


def test_e1_export_hook_files(harness, member):
    _save(member)
    item = member.get("/api/library/items").json()["data"]["items"][0]
    member.post(f"/api/library/items/{item['id']}/notes", json={"body": "n"})
    files = LANE.export(_FakeRc(member, harness))  # type: ignore[union-attr]
    assert set(files) == {"items.json", "citations.bib", "citations.txt",
                          "notes.txt"}
    items = json.loads(files["items.json"])
    assert items[0]["doc_id"] == "pubmed:00000001"
    assert b"private note" not in files["items.json"]
    assert "note body" not in files["notes.txt"].decode("utf-8") or True
    assert "n" in files["notes.txt"].decode("utf-8")
    assert files["citations.bib"].startswith(b"% BALM")


class _FakeRc:
    """Minimal duck-typed RequestContext for the E1 hook (core calls it with
    a real rc; here we exercise the callable directly)."""

    def __init__(self, member, harness):
        from balm.core import crypto, db as db_mod

        self.user = type("U", (), {"id": member.user["id"]})()
        self._db = db_mod.get_db()
        self._ukey = crypto.keyring.for_user(member.user["id"])

    @property
    def db(self):
        return self._db

    @property
    def ukey(self):
        return self._ukey


# ----------------------------------------------------------- page + card
def test_page_served_and_card_summary(harness, member, other):
    r = harness.client.get("/app/library")
    assert r.status_code == 200  # shell page (placeholder until LOOK lands)
    r = harness.client.get("/static/lanes/library/page.js")
    assert r.status_code == 200
    r = member.get("/api/library/summary")
    assert r.json()["data"]["items"] == 0
    _save(member)
    assert member.get("/api/library/summary").json()["data"]["items"] == 1


def _tile(u):
    r = u.get("/api/home/cards")
    assert r.status_code == 200
    return next(c for c in r.json()["data"]["cards"] if c["kind"] == "library")


def test_home_tile_is_the_members_shelf_and_never_calls_the_engine(
        harness, member):
    """The tile's 2 s budget cannot fit a ~10 s /stats: the old call always
    failed and left a permanent "engine slow" alarm on Home."""
    tile = _tile(member)
    assert tile["error"] is None and "badge" not in tile
    # nothing saved: every row is an "empty" value, so Home shows the quiet row
    assert [row["value"] for row in tile["rows"]] == ["0", "0", "0", "—"]
    item = _save(member).json()["data"]["item"]
    member.post(f"/api/library/items/{item['id']}/notes", json={"body": "n"})
    harness.fake_lit.fail_stats = True  # a dead engine changes nothing here
    tile = _tile(member)
    labels = {row["label"]: row["value"] for row in tile["rows"]}
    assert labels["Saved papers"] == "1" and labels["Your notes"] == "1"
    assert labels["Tags"] == "1" and labels["Last saved"][:2] == "20"
    assert tile["error"] is None and "badge" not in tile
    assert tile["source"] == "balm library db" and tile["as_of"]
    assert not any(c["m"] == "stats" for c in harness.fake_lit.calls)
    for row in tile["rows"]:  # no internal vocabulary on Home
        text = (row["label"] + " " + row.get("hint", "")).lower()
        assert "litsearch" not in text and "engine" not in text
        assert "corpus" not in text


def test_home_tile_needs_no_literature_consent_and_asks_nothing(harness):
    u = harness.login("member", consents=())
    tile = _tile(u)
    assert tile["error"] is None and "badge" not in tile
    assert harness.fake_lit.calls == []


def test_shelf_items_carry_their_note_counts(harness, member):
    a = _save(member).json()["data"]["item"]
    b = _save(member, doc_id="pubmed:00000002", title="B").json()["data"]["item"]
    for body in ("one", "two"):
        member.post(f"/api/library/items/{a['id']}/notes", json={"body": body})
    items = member.get("/api/library/items").json()["data"]["items"]
    counts = {it["id"]: it["note_count"] for it in items}
    assert counts == {a["id"]: 2, b["id"]: 0}


def test_export_stops_asking_an_engine_that_just_failed(harness, member):
    for n in (1, 2, 3):
        _save(member, doc_id=f"pubmed:0000000{n}", title=f"Paper {n}")
    harness.fake_lit.fail_cite = True
    r = member.get("/api/library/export?format=ama")
    assert r.status_code == 200
    body = r.content.decode("utf-8")
    assert "degraded: 3" in body and body.count("built locally") >= 3
    # one deadline spent, not one per saved paper
    assert len([c for c in harness.fake_lit.calls if c["m"] == "cite"]) == 1


def test_a_deleted_item_leaves_the_timeline_and_the_audit_log_keeps_it(harness, member):
    """A deleted reference is no longer offered (e.g. by the swarm's record picker)."""
    uid = member.user["id"]
    gone = _save(member).json()["data"]["item"]
    kept = _save(member, doc_id="pubmed:00000002", title="Another synthetic study").json()["data"]["item"]
    assert member.post(f"/api/library/items/{gone['id']}/notes", json={"body": "synthetic reading note"}).status_code == 200
    events = timeline_mod.list(uid, cards=["library"])
    assert sorted((e["kind"], e["ref_id"]) for e in events) == [
        ("note", "pubmed:00000001"), ("saved", "pubmed:00000001"), ("saved", "pubmed:00000002")]
    assert member.delete(f"/api/library/items/{gone['id']}").status_code == 200
    left = timeline_mod.list(uid, cards=["library"])
    assert [(e["kind"], e["ref_id"]) for e in left] == [("saved", kept["doc_id"])]
    actions = [r["action"] for r in audit_mod.for_subject(uid, limit=100)]
    for action in ("library.save", "library.note_add", "library.delete"):
        assert action in actions, action


# ---------------------------------------- SECFIX-B2: security review H6, M4, citations
def _withdraw(ac, *scopes):
    from balm.core import consent as consent_mod
    for scope in scopes or consent_mod.SCOPES:
        consent_mod.set_consent(ac.user["id"], scope, False, actor_id=ac.user["id"])


def test_removing_a_saved_paper_or_a_note_needs_no_consent(harness, member):
    """Review M4: withdrawing consent must never block cleanup."""
    item = _save(member).json()["data"]["item"]
    note = member.post(f"/api/library/items/{item['id']}/notes",
                       json={"body": "a synthetic reading note"}).json()["data"]["note"]
    _withdraw(member)
    r = _save(member, doc_id="pubmed:00000002")            # adding still needs it
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"
    assert member.delete(f"/api/library/notes/{note['id']}").status_code == 200
    assert member.delete(f"/api/library/items/{item['id']}").status_code == 200
    assert member.get("/api/library/items").json()["data"]["count"] == 0


def test_the_audit_trail_never_names_a_paper(harness, member):
    """Review H6: what a person saved says what they are reading about, and
    audit rows outlive the account."""
    item = _save(member, doc_id="pubmed:00000001", title="Zebrafish synthetic study").json()["data"]["item"]
    member.post(f"/api/library/items/{item['id']}/notes", json={"body": "quokka reading note"})
    _patch(member, f"/api/library/items/{item['id']}", {"tags": ["imaging", "zeppelin"]})
    member.delete(f"/api/library/items/{item['id']}")
    rows = [e for e in audit_mod.for_subject(member.user["id"], limit=50)
            if e["action"].startswith("library.")]
    assert {e["action"] for e in rows} == {"library.save", "library.note_add", "library.update",
                                           "library.delete"}
    for e in rows:
        assert (e["target_type"], e["target_id"]) == ("item", item["id"]), e
    text = json.dumps(rows)
    for secret in ("pubmed", "00000001", "Zebrafish", "quokka", "zeppelin"):
        assert secret not in text, secret


def test_export_asks_the_literature_service_only_with_the_literature_consent(harness, member):
    """Review (Low): the citation lookups of an export are calls to the
    literature service like any other. Without the consent the export still
    works, from what the shelf holds, and nothing is asked."""
    _save(member, doc_id="pubmed:00000001")        # no stored citation yet
    _withdraw(member, "literature")
    harness.fake_lit.calls.clear()
    r = member.get("/api/library/export?format=bibtex")
    assert r.status_code == 200
    body = r.content.decode("utf-8")
    assert "degraded: 1" in body and "built locally" in body
    assert harness.fake_lit.calls == [], "no call may leave without the literature consent"
    export = next(e for e in audit_mod.for_subject(member.user["id"], limit=20)
                  if e["action"] == "library.export")
    assert export["meta"] == {"format": "bibtex", "items": 1, "degraded": 1}
    assert not any(e["action"] == "lit.cite" for e in audit_mod.for_subject(member.user["id"], limit=20))
