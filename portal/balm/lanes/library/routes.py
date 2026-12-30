"""balm.lanes.library.routes — Medical Library card API (CONTRACT §8, E11).

Literature search + personal encrypted library. Every call to the
literature service requires the `literature` consent scope (the citation
lookups of an export included) and degrades honestly (503 ai_unavailable, or
503 ai_timeout when the engine ran out of time — never fake results); adding
to or changing the library requires `store`; removing a saved paper or a
note never needs a consent (deleting your own data works with every consent
withdrawn).
Ownership: every store query is scoped to rc.user.id — another member's row
is a 404 (engine.NotFound), never a 403.

Audit rows never name a paper: what a person saved says what they are
reading about. A row points at the person's own shelf entry or note (an id
minted here) and carries counts and fixed codes only.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

from balm.core.ai import AIUnavailable, GateStatusError
from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import ApiError, BadRequest, NotFoundE, raw

from . import engine
from balm.lanes.lifecycle import user_delete_hook
from balm.lanes.timeline_follow import follow
from .lit import DEADLINES, LitSearch, corpus_documents, is_timeout

CITE_FETCH_CAP = 20  # per-export engine /cite fetches for items missing one
# The service answered about that one paper (it no longer holds it, or cannot
# read its id): that paper is built locally and the others are still asked
# (ERRATA E41). Any other failure stops the asking for the rest of the export.
PAPER_ONLY_STATUSES = frozenset({400, 404, 410, 422})

# The size of the paper index (engine /stats) takes ~10 s to compute on the
# CPU engine (12-15 s under load) and changes only when papers are ingested.
# One process-wide cache serves every member: a fresh value is reused for
# STATS_TTL_S; a refresh is single-flight and gets DEADLINES["stats"]; after a
# failed refresh the engine is left alone for STATS_RETRY_S and the last good
# value (if any) is served, marked stale. Nothing here can fail the page: the
# count is decoration, and the home tile never calls the engine at all.
STATS_TTL_S = 6 * 3600.0
STATS_RETRY_S = 300.0
_STATS_LOCK = threading.Lock()
_STATS_CACHE: dict = {"docs": None, "at": None, "failed_at": None}

_TIMEOUT_TEXT = {
    "search": "The literature search is taking too long. Try again.",
}
_TIMEOUT_DEFAULT = "The Library is taking too long to answer. Try again."


class LitTimeout(ApiError):
    """The literature service was reached but did not answer inside its
    deadline. Same code and status core uses for a timed-out call (ERRATA
    E17: 503 ai_timeout), with the Library's own wording — core's message
    speaks of "the AI", which a paper search is not. Distinct from 503
    ai_unavailable (down or refusing) so the page can say "taking too long,
    try again" instead of "unavailable"."""

    def __init__(self, kind: str = ""):
        super().__init__("ai_timeout", 503,
                         _TIMEOUT_TEXT.get(kind, _TIMEOUT_DEFAULT))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clock() -> float:
    return time.monotonic()


def _svc(rc, *, timeout: float | None = None) -> LitSearch:
    return LitSearch(rc.lit, rc.settings, user_id=rc.user.id,
                     audit_fn=rc.audit, timeout=timeout)


def _engine(kind: str, svc: LitSearch, fn):
    """Run one engine call; a failure that ran out the deadline becomes
    503 ai_timeout in the Library's words, everything else stays
    AIUnavailable (-> 503 ai_unavailable)."""
    t0 = _clock()
    try:
        return fn()
    except AIUnavailable as e:
        if is_timeout(e, _clock() - t0, svc.deadline(kind)):
            raise LitTimeout(kind) from None
        raise


def reset_stats_cache() -> None:
    """Forget the cached index size (tests; also safe to call at runtime)."""
    with _STATS_LOCK:
        _STATS_CACHE.update(docs=None, at=None, failed_at=None)


def _cached_corpus(now: float) -> tuple[int | None, bool] | None:
    """(documents, stale) when the cache can answer without the engine."""
    docs, at, failed = (_STATS_CACHE["docs"], _STATS_CACHE["at"],
                        _STATS_CACHE["failed_at"])
    if docs is not None and at is not None and now - at < STATS_TTL_S:
        return docs, False
    if failed is not None and now - failed < STATS_RETRY_S:
        return docs, True  # just failed: do not pile onto a slow service
    return None


def corpus_count(rc) -> tuple[int | None, bool]:
    """(documents, stale) for the paper index. Never raises: an engine
    failure returns the last good count marked stale, or (None, True)."""
    hit = _cached_corpus(_clock())
    if hit is not None:
        return hit
    deadline = DEADLINES["stats"]
    if not _STATS_LOCK.acquire(timeout=deadline + 2.0):
        return _STATS_CACHE["docs"], True  # someone else is still asking
    try:
        hit = _cached_corpus(_clock())  # filled while we waited for the lock
        if hit is not None:
            return hit
        try:
            docs = corpus_documents(_svc(rc, timeout=deadline).stats())
        except AIUnavailable:
            docs = None
        if docs is None:
            _STATS_CACHE["failed_at"] = _clock()
            return _STATS_CACHE["docs"], True
        _STATS_CACHE.update(docs=docs, at=_clock(), failed_at=None)
        return docs, False
    finally:
        _STATS_LOCK.release()


def _store(rc) -> engine.Store:
    return engine.Store(rc.user.id, rc.db, rc.ukey)


def _bad(e: engine.BadParam) -> BadRequest:
    return BadRequest(str(e))


# ------------------------------------------------------------- litsearch
def search(rc):
    """POST /api/library/search {query, k?, min_year?} -> engine hits, one
    per paper (the engine returns passages), best match first."""
    rc.consent.require("literature")
    try:
        body = rc.json()
        query = engine.check_query(body.get("query"))
        k = engine.check_k(body.get("k"))
        min_year = engine.check_min_year(body.get("min_year"))
    except engine.BadParam as e:
        raise _bad(e)
    svc = _svc(rc)
    hits = _engine("search", svc,
                   lambda: svc.search(query, k=k, min_year=min_year))
    return {"hits": hits, "count": len(hits), "query": query,
            "as_of": _now(), "degraded": False}


def doc(rc):
    """GET /api/library/doc/<doc_id> — one document's metadata + abstract."""
    rc.consent.require("literature")
    try:
        doc_id = engine.check_doc_id(rc.path.get("doc_id", ""))
    except engine.BadParam as e:
        raise _bad(e)
    svc = _svc(rc)
    d = _engine("doc", svc, lambda: svc.doc(doc_id))
    return {"doc": d, "as_of": _now()}


def similar(rc):
    """POST /api/library/similar {doc_id, k?} -> papers similar to a doc."""
    rc.consent.require("literature")
    try:
        body = rc.json()
        doc_id = engine.check_doc_id(body.get("doc_id"))
        k = engine.check_k(body.get("k"))
    except engine.BadParam as e:
        raise _bad(e)
    svc = _svc(rc)
    hits = _engine("similar", svc, lambda: svc.similar(doc_id, k=k))
    return {"hits": hits, "count": len(hits), "as_of": _now()}


def cite(rc):
    """GET /api/library/cite/<doc_id>?format=bibtex|ama -> citation text."""
    rc.consent.require("literature")
    try:
        doc_id = engine.check_doc_id(rc.path.get("doc_id", ""))
        fmt = engine.check_format(rc.query.get("format"))
    except engine.BadParam as e:
        raise _bad(e)
    svc = _svc(rc)
    text = _engine("cite", svc, lambda: svc.cite(doc_id, fmt=fmt))
    return {"doc_id": doc_id, "format": fmt, "citation": text}


def stats(rc):
    """GET /api/library/stats — personal counts always; index size
    best-effort and cached (see corpus_count).

    Always 200 for a consenting member. `corpus` is {"documents": N} or
    None; `degraded` is True when the live count could not be fetched this
    time (`stale` True when an older count is served instead). The page
    treats the count as decoration: a missing one is never an error. Only
    the count leaves the server — the engine's own /stats body (file paths,
    internal collection names) is not passed through.
    """
    rc.consent.require("literature")
    lib = _store(rc).counts()
    docs, stale = corpus_count(rc)
    return {"library": lib,
            "corpus": None if docs is None else {"documents": docs},
            "degraded": stale, "stale": stale and docs is not None,
            "as_of": _now()}


# ---------------------------------------------------------- library items
def _entry_titles(item: dict) -> dict:
    """What a saved reference's timeline entries say, by kind."""
    name = item["title"] or item["doc_id"]
    return {"saved": f"Saved to library: {name}"[:120],
            "note": f"Library note on: {name}"[:120]}


def _emit_saved(rc, item: dict, kind: str, title: str) -> None:
    rc.timeline.emit(
        rc.user.id,
        card="library",
        kind=kind,
        occurred_at=_now(),
        title=title[:120],
        ref_type="doc",
        ref_id=item["doc_id"],
    )


def save_item(rc):
    """POST /api/library/items — save a reference (dedupe on doc_id)."""
    rc.consent.require("store")
    body = rc.json()
    try:
        item = _store(rc).save(body)
    except engine.BadParam as e:
        raise _bad(e)
    except engine.Duplicate:
        raise BadRequest("already saved") from None
    rc.audit("library.save", target_type="item", target_id=item["id"],
             meta={"tags": len(item["tags"])})
    _emit_saved(rc, item, "saved", _entry_titles(item)["saved"])
    return {"item": item}


def list_items(rc):
    """GET /api/library/items?q=&tag= — own items only (server-side filter)."""
    q = rc.query.get("q") or ""
    tag = rc.query.get("tag") or ""
    if len(q) > engine.QUERY_MAX or len(tag) > 64:
        raise _bad(engine.BadParam("filter too long"))
    store = _store(rc)
    items = store.list(q=q, tag=tag)
    notes = store.note_counts()
    for it in items:
        it["note_count"] = notes.get(it["id"], 0)
    return {"items": items, "count": len(items)}


def _item_or_404(fn, *args):
    try:
        return fn(*args)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e


def get_item(rc):
    """GET /api/library/items/<id> — item + its notes."""
    item = _item_or_404(lambda: _store(rc).get(rc.path["item_id"]))
    notes = _store(rc).list_notes(item["id"])
    return {"item": item, "notes": notes}


def update_item(rc):
    """PATCH /api/library/items/<id> {tags?, title?, ...} — merge fields."""
    rc.consent.require("store")
    body = rc.json()
    store = _store(rc)
    try:
        item = _item_or_404(lambda: store.update(rc.path["item_id"], body))
    except engine.BadParam as e:
        raise _bad(e)
    rc.audit("library.update", target_type="item", target_id=item["id"])
    # its "saved" and "note" entries on the timeline carry the title the
    # reference has now (each keeps its own day)
    titles = _entry_titles(item)
    follow(rc.user.id, card="library", ref_type="doc", ref_id=item["doc_id"],
           says=lambda e: (e["occurred_at"], titles[e["kind"]]) if e["kind"] in titles else None)
    return {"item": item}


def delete_item(rc):
    """DELETE /api/library/items/<id> — removes the item and its notes (no
    consent needed to delete)."""
    item = _item_or_404(lambda: _store(rc).get(rc.path["item_id"]))
    doc_id = item["doc_id"]
    _item_or_404(lambda: _store(rc).delete(rc.path["item_id"]))
    rc.audit("library.delete", target_type="item", target_id=item["id"])
    # its "saved" and "note" entries leave the timeline with it
    rc.timeline.remove(rc.user.id, card="library", ref_type="doc", ref_id=doc_id)
    return {"deleted": rc.path["item_id"]}


# ------------------------------------------------------------------ notes
def add_note(rc):
    """POST /api/library/items/<id>/notes {body} — encrypted reading note."""
    rc.consent.require("store")
    try:
        store = _store(rc)
        item = _item_or_404(lambda: store.get(rc.path["item_id"]))
        note = _item_or_404(
            lambda: store.add_note(item["id"], rc.json().get("body"))
        )
    except engine.BadParam as e:
        raise _bad(e)
    rc.audit("library.note_add", target_type="item", target_id=item["id"])
    _emit_saved(rc, item, "note", _entry_titles(item)["note"])
    return {"note": note}


def list_notes(rc):
    """GET /api/library/items/<id>/notes."""
    item = _item_or_404(lambda: _store(rc).get(rc.path["item_id"]))
    return {"notes": _store(rc).list_notes(item["id"])}


def update_note(rc):
    """PATCH /api/library/notes/<id> {body}."""
    rc.consent.require("store")
    try:
        note = _item_or_404(
            lambda: _store(rc).update_note(rc.path["note_id"],
                                           rc.json().get("body"))
        )
    except engine.BadParam as e:
        raise _bad(e)
    rc.audit("library.note_update", target_type="note", target_id=note["id"])
    return {"note": note}


def delete_note(rc):
    """DELETE /api/library/notes/<id> (no consent needed to delete)."""
    nid = rc.path["note_id"]
    _item_or_404(lambda: _store(rc).delete_note(nid))
    rc.audit("library.note_delete", target_type="note", target_id=nid)
    return {"deleted": nid}


# ---------------------------------------------------------------- exports
def export(rc):
    """GET /api/library/export?format=bibtex|ama — bulk citations.

    Audited. Requires `store` (it is the member's own data). A citation the
    shelf does not hold yet is fetched from the literature service only with
    the `literature` consent, like every other call to it; without that
    consent (or when the service fails) the citation is built locally,
    honestly labelled, and the export still succeeds.
    """
    rc.consent.require("store")
    try:
        fmt = engine.check_format(rc.query.get("format"))
    except engine.BadParam as e:
        raise _bad(e)
    items = _store(rc).list()
    svc = _svc(rc)
    degraded = 0
    fetched = 0
    # After one engine failure the rest are built locally: a dead, slow or
    # busy engine must not cost CITE_FETCH_CAP deadlines in a row. A paper it
    # answers "not found" about is only that paper. Without the `literature`
    # consent the engine is never asked at all.
    engine_ok = rc.consent.allowed("literature")
    store = _store(rc)
    for it in items:
        key = "citation_bibtex" if fmt == "bibtex" else "citation_ama"
        if it.get(key):
            continue
        if fetched >= CITE_FETCH_CAP or not engine_ok:
            degraded += 1
            continue
        fetched += 1
        try:
            text = svc.cite(it["doc_id"], fmt=fmt, purpose="library.export")
        except AIUnavailable as e:
            degraded += 1
            if not (isinstance(e, GateStatusError) and e.status in PAPER_ONLY_STATUSES):
                engine_ok = False
            continue
        store.update(it["id"], {key: text})
        it[key] = text
    rc.audit("library.export", target_type="library",
             meta={"format": fmt, "items": len(items), "degraded": degraded})
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    if fmt == "ama":
        return raw(engine.build_ama(items, degraded=degraded),
                   "text/plain; charset=utf-8",
                   download_name=f"balm-library-{stamp}.txt")
    return raw(engine.build_bibtex(items, degraded=degraded),
               "application/x-bibtex; charset=utf-8",
               download_name=f"balm-library-{stamp}.bib")


def summary(rc):
    """GET /api/library/summary — page-head numbers (own library only)."""
    return _store(rc).counts()


def card_summary(rc):
    """CardSpec.summary for the home tile (CONTRACT §6 TileData rows).

    The member's own shelf only, straight from the database. The tile never
    calls the literature service: its 2 s budget cannot fit a ~10 s /stats,
    so the old call always failed, left a permanent "engine slow" badge on
    Home and cost the engine a discarded computation per Home load (and ran
    without the `literature` consent). The index size lives on the page.
    """
    lib = _store(rc).counts()
    rows = [
        {"label": "Saved papers", "value": str(lib["items"]),
         "hint": "on your shelf"},
        {"label": "Your notes", "value": str(lib["notes"])},
        {"label": "Tags", "value": str(lib["tags"]),
         **({"hint": ", ".join(lib["tag_list"][:4])} if lib["tag_list"] else {})},
        # the whole timestamp: the home page prints it in the reader's own
        # time zone (a cut-off UTC date showed tomorrow's date in the evening)
        {"label": "Last saved",
         "value": lib["last_added"] or lib["last_note"] or "—"},
    ]
    return {
        "rows": rows,
        "source": "balm library db",
        "as_of": _now(),
        "stale": False,
        "error": None,
    }


def account_export(rc) -> dict:
    """ERRATA E1 lane export hook — network-free files under library/."""
    store = _store(rc)
    items = store.list()
    notes = store.all_notes()
    return {
        "items.json": engine.build_items_json(items),
        "citations.bib": engine.build_bibtex(items),
        "citations.txt": engine.build_ama(items),
        "notes.txt": engine.build_notes_txt(items, notes),
    }


LANE = Lane(
    id="library",
    title="Library",
    card=CardSpec(kind="library", title="Library", summary=card_summary),
    routes=[
        Route("POST", "search", search),
        Route("GET", "doc/{doc_id}", doc),
        Route("POST", "similar", similar),
        Route("GET", "cite/{doc_id}", cite),
        Route("GET", "stats", stats),
        Route("POST", "items", save_item),
        Route("GET", "items", list_items),
        Route("GET", "items/{item_id}", get_item),
        Route("PATCH", "items/{item_id}", update_item),
        Route("DELETE", "items/{item_id}", delete_item),
        Route("POST", "items/{item_id}/notes", add_note),
        Route("GET", "items/{item_id}/notes", list_notes),
        Route("PATCH", "notes/{note_id}", update_note),
        Route("DELETE", "notes/{note_id}", delete_note),
        Route("GET", "export", export),
        Route("GET", "summary", summary),
    ],
    migrations=engine.MIGRATIONS,
    jobs={},
    export=account_export,
    on_startup=engine.migrate_at_rest,  # H5: seals rows from before, ahead of any request or job
    on_user_delete=user_delete_hook("library_notes", "library_items", "library_secrets"),
)
