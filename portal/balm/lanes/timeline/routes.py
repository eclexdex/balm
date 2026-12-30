"""balm.lanes.timeline.routes — Timeline card API (CONTRACT §8).

Routes over balm.core.timeline.list: filters (cards, kinds, date range),
server-side search over decrypted titles, keyset cursor pagination, audited
CSV/JSON export, card summary, then/now pairing. All handlers are sync and
scope every read to rc.user.id — there is no way to ask for another user's
timeline through this API.
"""
from __future__ import annotations

from datetime import datetime, timezone

from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import BadRequest, raw

from . import engine

MAX_Q_LEN = 128


def _filters(rc) -> list[dict]:
    """Shared query parsing + server-side load. Raises core BadRequest."""
    q = rc.query
    try:
        cards = engine.check_card_list(q.get("cards"))
        kinds = engine.check_kind_list(q.get("kinds"))
        since = engine.check_ts("since", q["since"]) if q.get("since") else None
        until = engine.check_ts("until", q["until"]) if q.get("until") else None
        needle = (q.get("q") or "").strip()
        if len(needle) > MAX_Q_LEN:
            raise engine.BadParam("q too long")

        # Everything is scoped to the caller; core decrypts only this user's
        # rows. since/until are applied in the engine (not the SQL bound) so
        # date-only occurred_at rows compare as whole days, not prefixes.
        uid = rc.user.id
        events = rc.timeline.list(uid, cards=cards, limit=engine.SCAN_CAP)
        return engine.filter_events(
            events, cards=cards, kinds=kinds, since=since, until=until, q=needle
        )
    except engine.BadParam as e:
        raise BadRequest(str(e))


# ------------------------------------------------------------------ routes
def events(rc):
    """GET /api/timeline/events — filter + search + cursor pagination."""
    try:
        cursor = (rc.query.get("cursor") or "").strip()
        if rc.query.get("cursor") is not None:
            engine.decode_cursor(cursor)  # strict validation -> 400 on junk
        limit = engine.check_limit(rc.query.get("limit", engine.LIMIT_DEFAULT))
    except engine.BadParam as e:
        raise BadRequest(str(e))
    evs = _filters(rc)
    return engine.paginate(evs, cursor=cursor or None, limit=limit)


def summary(rc):
    """GET /api/timeline/summary — card summary numbers for the page head."""
    evs = rc.timeline.list(rc.user.id, limit=engine.SCAN_CAP)
    return engine.summarize(evs)


def then_now(rc):
    """GET /api/timeline/then-now — pairs of the two most recent per kind."""
    try:
        cards = engine.check_card_list(rc.query.get("cards"))
    except engine.BadParam as e:
        raise BadRequest(str(e))
    evs = rc.timeline.list(rc.user.id, cards=cards, limit=engine.SCAN_CAP)
    pairs = engine.pair_events(evs)
    if cards:
        allowed = {c.lower() for c in cards}
        pairs = [p for p in pairs if p["card"].lower() in allowed]
    return {"pairs": pairs, "count": len(pairs)}


def export(rc):
    """GET /api/timeline/export?format=csv|json — audited full export."""
    fmt = (rc.query.get("format") or "csv").strip().lower()
    if fmt not in ("csv", "json"):
        raise BadRequest("format must be csv or json")
    evs = _filters(rc)
    n = len(evs)
    # Audited BEFORE the bytes go out: who exported what shape of data.
    rc.audit(
        "timeline.export",
        target_type="timeline",
        meta={"format": fmt, "rows": n},
    )
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    if fmt == "csv":
        return raw(
            engine.export_csv(evs), "text/csv; charset=utf-8",
            download_name=f"balm-timeline-{stamp}.csv",
        )
    return raw(
        engine.export_json(evs), "application/json; charset=utf-8",
        download_name=f"balm-timeline-{stamp}.json",
    )


def card_summary(rc):
    """CardSpec.summary for the home tiles (CONTRACT §6 TileData)."""
    evs = rc.timeline.list(rc.user.id, limit=engine.SCAN_CAP)
    return engine.summarize(evs)


def account_export(rc) -> dict:
    """ERRATA E1 lane export hook: files written under timeline/ in the zip.
    Every entry: an export is not cut at the 1,000 the page works on."""
    evs = rc.timeline.list(rc.user.id, limit=None)
    return {
        "events.csv": engine.export_csv(evs),
        "events.json": engine.export_json(evs),
    }


LANE = Lane(
    id="timeline",
    title="Timeline",
    card=CardSpec(kind="timeline", title="Timeline", summary=card_summary),
    routes=[
        Route("GET", "events", events),
        Route("GET", "summary", summary),
        Route("GET", "then-now", then_now),
        Route("GET", "export", export),
    ],
    migrations=[],  # timeline_events is a core table; no lane tables
    jobs={},
    export=account_export,
)
