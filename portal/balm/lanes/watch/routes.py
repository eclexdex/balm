"""balm.lanes.watch.routes — recurring care schedule API (CONTRACT §8, E11).

Adding and changing require the `store` consent scope; deleting an item or
a done entry never needs a consent (deleting your own data works with every
consent withdrawn); reads are the member's own rows only. Audit rows carry
fixed codes and numbers, never a date. Ownership: every store query is scoped to rc.user.id — another
member's (or an admin's) row is a 404 (engine.NotFound), never a 403.

Timeline (V-TIMELINE conventions): kind="done" occurred_at=done_date,
card="watch", ref_type="watch_item", ref_id=<item id> — emitted on
completion only (the mission's emit rule); creating an item is private
planning and emits nothing.
"""
from __future__ import annotations

from datetime import datetime, timezone

from balm.core.lanes import CardSpec, Lane, Route
from balm.core.web import ApiError, BadRequest, NotFoundE, today_for
from balm.lanes.lifecycle import user_delete_hook
from balm.lanes.timeline_follow import follow

from . import engine


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _today(rc=None) -> str:
    """The person's own calendar day (their browser's time zone, read by the
    core request context), so "overdue" and "due in 7 days" turn over at their
    midnight; the UTC day when the context carries no zone."""
    return today_for(rc)


def _store(rc) -> engine.Store:
    return engine.Store(rc.user.id, rc.db, rc.ukey)


def _bad(e: engine.BadParam) -> BadRequest:
    return BadRequest(str(e))


def _or_404(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except engine.NotFound as e:
        raise NotFoundE(str(e)) from e


# ------------------------------------------------------------------ board
def board(rc):
    """GET /api/watch/board?q=&category= — the due board (D11: the whole
    notification surface is this in-app board; nothing is ever sent out)."""
    try:
        q = engine.check_query(rc.query.get("q"))
        category = engine.check_category_filter(rc.query.get("category"))
    except engine.BadParam as e:
        raise _bad(e)
    return {**_store(rc).board(_today(rc), q=q, category=category),
            "demo_enabled": rc.settings.env in ("dev", "test")}


# ------------------------------------------------------------------ items
def list_items(rc):
    """GET /api/watch/items?q=&category=&archived=1 — all own items."""
    try:
        q = engine.check_query(rc.query.get("q"))
        category = engine.check_category_filter(rc.query.get("category"))
    except engine.BadParam as e:
        raise _bad(e)
    include_archived = rc.query.get("archived", "1") not in ("0", "false")
    items = _store(rc).list(q=q, category=category, today=_today(rc),
                            include_archived=include_archived)
    return {"items": items, "count": len(items)}


def create_item(rc):
    """POST /api/watch/items {title, category, cadence_n, cadence_unit,
    anchor_date, artifact_ref?, note?}."""
    rc.consent.require("store")
    store = _store(rc)
    try:
        item = store.create(rc.json())
    except engine.BadParam as e:
        raise _bad(e)
    item = _or_404(store.get, item["id"], today=_today(rc))
    rc.audit("watch.create", target_type="watch_item",
             target_id=item["id"],
             meta={"category": item["category"],
                   "every": item["cadence_n"], "unit": item["cadence_unit"]})
    return {"item": item}


def get_item(rc):
    """GET /api/watch/items/{id} — decrypted item + computed due + done log."""
    item = _or_404(_store(rc).get, rc.path["item_id"], today=_today(rc))
    events = _or_404(_store(rc).list_events, item["id"])
    return {"item": item, "events": events}


def update_item(rc):
    """PATCH /api/watch/items/{id} — merge detail/cadence/category/archived."""
    rc.consent.require("store")
    try:
        item = _or_404(_store(rc).update, rc.path["item_id"], rc.json(),
                       today=_today(rc))
    except engine.BadParam as e:
        raise _bad(e)
    rc.audit("watch.update", target_type="watch_item", target_id=item["id"],
             meta={"category": item["category"]})
    # its "done" entries on the timeline carry the name the item has now
    # (each keeps its own day: the day it was done)
    follow(rc.user.id, card="watch", ref_type="watch_item", ref_id=item["id"], kind="done",
           says=lambda e: (e["occurred_at"], engine.timeline_title(item)))
    return {"item": item}


def delete_item(rc):
    """DELETE /api/watch/items/{id} — drop the item + its done log (no
    consent needed to delete)."""
    info = _or_404(_store(rc).delete, rc.path["item_id"])
    rc.audit("watch.delete", target_type="watch_item", target_id=info["id"],
             meta={"events": info["events_deleted"]})
    rc.timeline.remove(rc.user.id, card="watch", ref_type="watch_item",
                       ref_id=info["id"])  # its "done" entries go with it
    return {"deleted": info["id"], "events_deleted": info["events_deleted"]}


# ------------------------------------------------------------- done log
def log_done(rc):
    """POST /api/watch/items/{id}/done {done_date?, note?} — one-tap done.

    done_date defaults to today (backdating allowed for honest catch-ups).
    Emits the lane's only timeline event (kind="done").
    """
    rc.consent.require("store")
    store = _store(rc)
    body = rc.json()
    try:
        done_date = body.get("done_date") or _today(rc)
        note = body.get("note") or ""
        res = _or_404(store.log_done, rc.path["item_id"], done_date, note,
                      today=_today(rc))
    except engine.BadParam as e:
        raise _bad(e)
    ev, item = res["event"], res["item"]
    rc.audit("watch.done", target_type="watch_item", target_id=item["id"],
             meta={"backdated": ev["done_date"][:10] != _today(rc),
                   "category": item["category"]})
    rc.timeline.emit(
        rc.user.id, card="watch", kind="done",
        occurred_at=ev["done_date"],
        title=engine.timeline_title(item),
        ref_type="watch_item", ref_id=item["id"],
    )
    return {"event": ev, "item": item}


def delete_event(rc):
    """DELETE /api/watch/items/{id}/events/{event_id} — undo a wrong entry
    (no consent needed to delete)."""
    ev = _or_404(_store(rc).delete_event, rc.path["item_id"],
                 rc.path["event_id"])
    item = _or_404(_store(rc).get, rc.path["item_id"], today=_today(rc))
    rc.audit("watch.event_delete", target_type="watch_item",
             target_id=rc.path["item_id"])
    # the one "done" entry this undoes (same item, same day)
    rc.timeline.remove(rc.user.id, card="watch", ref_type="watch_item",
                       ref_id=rc.path["item_id"], kind="done",
                       occurred_at=ev["done_date"], limit=1)
    return {"deleted": ev["id"], "item": item}


# ----------------------------------------------------------------- snooze
def snooze(rc):
    """POST /api/watch/items/{id}/snooze {days} — push the effective due."""
    rc.consent.require("store")
    body = rc.json()
    try:
        item = _or_404(_store(rc).snooze, rc.path["item_id"],
                       body.get("days"), _today(rc))
    except engine.BadParam as e:
        raise _bad(e)
    rc.audit("watch.snooze", target_type="watch_item", target_id=item["id"],
             meta={"days": body.get("days")})   # the store accepted it: a whole number
    return {"item": item}


# -------------------------------------------------------------- demo seed
def demo_seed(rc):
    """POST /api/watch/demo-seed {force?} — synthetic demo set (q3mo labs,
    annual imaging, …). Every title is prefixed 'Demo (synthetic):'."""
    if rc.settings.env not in ("dev", "test"):
        raise ApiError("demo_disabled", 403, "synthetic demos are disabled")
    rc.consent.require("store")
    body = rc.json()
    store = _store(rc)
    force = bool(body.get("force"))
    existing = store.list(today=_today(rc))
    if any("Demo (synthetic):" in it["title"] for it in existing) and not force:
        return {"seeded": 0, "reason": "demo items already present"}
    specs = engine.demo_seed_specs(_today(rc))
    made = []
    try:
        for spec in specs:
            made.append(store.create(spec)["id"])
    except engine.BadParam as e:
        raise _bad(e)
    rc.audit("watch.demo_seed", target_type="watch_lane",
             meta={"items": len(made)})
    return {"seeded": len(made), "ids": made}


# -------------------------------------------------------- summary + export
def summary(rc):
    """GET /api/watch/summary — page-head numbers."""
    return _store(rc).summary(_today(rc))


def card_summary(rc):
    """CardSpec.summary for the home tile (CONTRACT §6 TileData rows)."""
    s = _store(rc).summary(_today(rc))
    rows = [
        {"label": "Overdue", "value": str(s["overdue"])},
        {"label": "Due in 7 days", "value": str(s["due7"])},
    ]
    board = _store(rc).board(_today(rc))
    nxt = None
    for it in board["due7"] + board["upcoming"] + board["overdue"]:
        nxt = it
        break
    if nxt is not None:
        rows.insert(1, {
            "label": "Next due",
            "value": nxt["next_due"],
            "hint": nxt["title"][:80],
        })
    rows.append({"label": "Tracked", "value": str(s["items"]),
                 "hint": f"{s['archived']} archived"})
    rows.append({"label": "Done (30 d)", "value": str(s["done_last30"])})
    out = {
        "rows": rows[:6],
        "source": "balm watch db",
        "as_of": s["as_of"],
        "stale": False,
        "error": None,
    }
    if s["overdue"]:
        out["badge"] = {"text": f"{s['overdue']} overdue", "tone": "fail"}
    return out


def account_export(rc) -> dict:
    """ERRATA E1 lane export hook — network-free files under watch/."""
    store = _store(rc)
    items = store.list(today=_today(rc))
    events = {it["id"]: store.list_events(it["id"]) for it in items}
    return {
        "watch-items.json": engine.build_items_json(items, events),
        "done-log.txt": engine.build_done_log_txt(items, events),
    }


LANE = Lane(
    id="watch",
    title="Watch",
    card=CardSpec(kind="watch", title="Care watch",
                  summary=card_summary),
    routes=[
        Route("GET", "board", board),
        Route("GET", "items", list_items),
        Route("POST", "items", create_item),
        Route("GET", "items/{item_id}", get_item),
        Route("PATCH", "items/{item_id}", update_item),
        Route("DELETE", "items/{item_id}", delete_item),
        Route("POST", "items/{item_id}/done", log_done),
        Route("DELETE", "items/{item_id}/events/{event_id}", delete_event),
        Route("POST", "items/{item_id}/snooze", snooze),
        Route("POST", "demo-seed", demo_seed),
        Route("GET", "summary", summary),
    ],
    migrations=engine.MIGRATIONS,
    jobs={},
    export=account_export,
    on_startup=engine.migrate_at_rest,  # H5: seals rows from before, ahead of any request or job
    on_user_delete=user_delete_hook("watch_events", "watch_items"),
)
