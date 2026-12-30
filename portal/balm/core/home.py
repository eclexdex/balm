"""balm.core.home — home cards API (CONTRACT §6 + §8 order).

GET /api/home/cards -> TileData for the viewer's layout (default: all offered
cards in §8 order). Each card's summary() runs with a 2 s timeout; a failing
or slow summary yields error 'unavailable' and never breaks the page.

A saved layout and a saved offering list only the cards that were ticked, so
on their own they cannot tell a card someone left out from a card that did
not exist yet. admit_new_cards() settles that at startup: a card this server
has not had before is put on every saved home and into a saved offering once.
"""
from __future__ import annotations

import concurrent.futures
import json
import sys
from datetime import datetime, timezone

from . import crypto, db
from .lanes import Route
from .web import BadRequest, RequestContext, User, ok

DEFAULT_CARD_ORDER = ["imaging", "labs", "genomics", "swarm", "timeline"]
MAX_LAYOUT = 24  # P2 (2026-11-09): every offered lane fits on a sectioned home
SUMMARY_TIMEOUT_S = 2.0

# Every card kind of release prod-20261110, the last release that kept no
# register of the cards a server has had (app_config 'cards_known'). A
# database from before the register is read as having had exactly these, so a
# card added since counts as new for it. This list is history: a new card is
# never added here, it is found by admit_new_cards().
CARDS_BEFORE_REGISTER = (
    "imaging", "labs", "genomics", "swarm", "timeline", "account", "meds",
    "library", "case", "visit", "interview", "records", "trials", "watch",
    "proof", "insights", "careteam",
)

# Where a new card goes on a saved home (and in a saved offering) when the end
# is the wrong place for it. The home draws cards under shelves and keeps the
# saved order inside each shelf (static/shell/home.js SHELVES), so a card put
# last is last in its shelf. A card listed here is put right after the first
# card of `after` that the saved list has; failing that, right before the
# earliest card of `before` (the rest of its shelf) in the list; failing that,
# and for every card not listed here, last. Ask belongs on the Understanding
# shelf straight after Swarm review (ERRATA E23).
NEW_CARD_PLACE = {
    "ask": {"after": ("swarm",), "before": ("library", "insights", "interview")},
}


def place_new_card(kinds: list, kind: str) -> list:
    """`kinds` (a saved layout or offering) with the new card `kind` at its
    place (NEW_CARD_PLACE), the order of the others untouched."""
    rule = NEW_CARD_PLACE.get(kind) or {}
    for anchor in rule.get("after", ()):
        if anchor in kinds:
            at = kinds.index(anchor) + 1
            return kinds[:at] + [kind] + kinds[at:]
    mates = [kinds.index(k) for k in rule.get("before", ()) if k in kinds]
    if mates:
        at = min(mates)
        return kinds[:at] + [kind] + kinds[at:]
    return kinds + [kind]


_pool = concurrent.futures.ThreadPoolExecutor(
    max_workers=4, thread_name_prefix="balm-card"
)


def valid_kinds(app) -> list[str]:
    """Card kinds actually installed (from the lane registry)."""
    kinds = [lane.card.kind for lane in getattr(app.state, "lanes", [])
             if lane.card is not None]
    seen, out = set(), []
    for k in DEFAULT_CARD_ORDER + kinds:  # §8 order first
        if k in kinds and k not in seen:
            seen.add(k)
            out.append(k)
    return out


def _config_list(con, key: str) -> list | None:
    """A list kept in app_config, or None when there is none (or not a list)."""
    row = con.execute(
        "SELECT value_json FROM app_config WHERE key=?", (key,)
    ).fetchone()
    if row is None:
        return None
    try:
        stored = json.loads(row["value_json"])
    except ValueError:
        return None
    return list(stored) if isinstance(stored, list) else None


def _set_config_list(con, key: str, values) -> None:
    con.execute(
        "INSERT INTO app_config(key, value_json) VALUES(?,?)"
        " ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
        (key, json.dumps(list(values))),
    )


def get_offered(app) -> list[str]:
    stored = _config_list(db.get_db(), "cards_offered")
    return stored if stored is not None else valid_kinds(app)


def set_offered(app, offered: list[str]) -> None:
    con = db.get_db()
    with db.tx(con):
        _set_config_list(con, "cards_offered", offered)


def admit_new_cards(app) -> list[str]:
    """Give every card this server has not had before its default place: on
    each saved home, and in a saved offering. Returns the kinds admitted.

    'cards_known' (app_config) is the register of every card kind this
    database has been started with. An installed kind that is not in it is
    new. It is added to every saved layout (last, so last in its shelf, unless
    NEW_CARD_PLACE names a place for it; a layout already at MAX_LAYOUT is
    left alone) and, the same way, to a saved offering, and then registered,
    all in one transaction. That happens once per card:
    from then on a layout or an offering without it is the person's or the
    admin's own choice, and it is kept. Homes and servers with nothing saved
    need nothing: their default is every card.

    Called at startup, after migrations (create_app's lifespan)."""
    installed = valid_kinds(app)
    con = db.get_db()
    with db.tx(con):
        known = _config_list(con, "cards_known")
        registered = known is not None
        if known is None:
            known = list(CARDS_BEFORE_REGISTER)
        new = [k for k in installed if k not in known]
        if registered and not new:
            return []
        if new:
            offered = _config_list(con, "cards_offered")
            if offered is not None:
                missing = [k for k in new if k not in offered]
                if missing:
                    for k in missing:
                        offered = place_new_card(offered, k)
                    _set_config_list(con, "cards_offered", offered)
            rows = con.execute(
                "SELECT user_id, kinds_json FROM home_layout").fetchall()
            for row in rows:
                try:
                    kinds = json.loads(row["kinds_json"])
                except ValueError:
                    continue
                if not isinstance(kinds, list):
                    continue
                room = max(0, MAX_LAYOUT - len(kinds))
                missing = [k for k in new if k not in kinds][:room]
                if missing:
                    for k in missing:
                        kinds = place_new_card(kinds, k)
                    con.execute(
                        "UPDATE home_layout SET kinds_json=? WHERE user_id=?",
                        (json.dumps(kinds), row["user_id"]))
        _set_config_list(con, "cards_known", known + new)
    return new


def admit_new_cards_at_startup(app) -> None:
    """admit_new_cards() for the lifespan: a failure here must not stop the
    portal. The cards then stay as they were and are admitted at the next
    start (nothing was registered)."""
    try:
        admit_new_cards(app)
    except Exception as e:  # noqa: BLE001
        print("balm.home: new cards could not be put on saved homes"
              f" ({type(e).__name__}); retried at the next start",
              file=sys.stderr)


def _layout_for(user_id: str) -> list[str] | None:
    con = db.get_db()
    row = con.execute(
        "SELECT kinds_json FROM home_layout WHERE user_id=?", (user_id,)
    ).fetchone()
    if row is None:
        return None
    try:
        v = json.loads(row["kinds_json"])
        return v if isinstance(v, list) else None
    except ValueError:
        return None


def _tile(kind: str, title: str, summary_out: dict | None, error: str | None) -> dict:
    summary_out = summary_out or {}
    rows = summary_out.get("rows", [])
    tile = {
        "kind": kind,
        "title": title,
        "href": f"/app/{kind}",
        "rows": rows[:6],
        "source": summary_out.get("source", ""),
        "as_of": summary_out.get("as_of", ""),
        "stale": bool(summary_out.get("stale", False)),
        "error": error,
    }
    if error is None and summary_out.get("badge"):
        tile["badge"] = summary_out["badge"]
    return tile


def h_cards(rc: RequestContext):
    app = rc.app
    offered = get_offered(app)
    kinds = _layout_for(rc.user.id) or offered
    kinds = [k for k in kinds if k in offered][:MAX_LAYOUT]
    cards_by_kind = {
        lane.card.kind: lane for lane in getattr(app.state, "lanes", [])
        if lane.card is not None
    }
    user_row = None
    con = db.get_db()
    user_row = con.execute(
        "SELECT id, email, display_name, role FROM users WHERE id=?",
        (rc.user.id,),
    ).fetchone()
    viewer = User(user_row["id"], user_row["email"], user_row["display_name"],
                  user_row["role"])
    tiles: list[dict] = []
    futures = []
    kinds_used = []
    for kind in kinds:
        lane = cards_by_kind.get(kind)
        if lane is None:
            continue
        # No request here, so the caller's time zone is handed over: a tile's
        # "today" ("Taken today", "Overdue") is the person's day, not UTC's.
        summary_rc = RequestContext(None, settings=rc.settings, app=app,
                                    user=viewer, tz=rc.tz)
        futures.append(_pool.submit(lane.card.summary, summary_rc))
        kinds_used.append((kind, lane.card.title))
    for (kind, title), fut in zip(kinds_used, futures):
        error = None
        out = None
        try:
            out = fut.result(timeout=SUMMARY_TIMEOUT_S)
            if not isinstance(out, dict):
                out = None
        except concurrent.futures.TimeoutError:
            error = "unavailable"  # 2 s budget blown; page still renders
            fut.cancel()
        except Exception:  # noqa: BLE001 — a failing card never breaks the page
            error = "unavailable"
        tiles.append(_tile(kind, title, out, error))
    return ok({"cards": tiles, "as_of": datetime.now(timezone.utc).isoformat(
        timespec="seconds")})


def card_titles(app) -> dict[str, str]:
    """kind -> human title for every installed card (CardSpec.title)."""
    return {lane.card.kind: lane.card.title
            for lane in getattr(app.state, "lanes", []) if lane.card is not None}


def h_catalog(rc: RequestContext):
    offered = get_offered(rc.app)
    titles = card_titles(rc.app)
    return ok({"offered": offered,
               "titles": {k: titles[k] for k in offered if k in titles}})


def h_layout_put(rc: RequestContext):
    body = rc.json()
    kinds = body.get("kinds")
    if not isinstance(kinds, list) or not kinds:
        raise BadRequest("kinds must be a non-empty list")
    if len(kinds) > MAX_LAYOUT:
        raise BadRequest(f"at most {MAX_LAYOUT} kinds")
    offered = set(get_offered(rc.app))
    for k in kinds:
        if k not in offered:
            raise BadRequest(f"kind {k!r} is not offered")
    con = db.get_db()
    with db.tx(con):
        crypto.require_active_user(rc.user.id, con)
        con.execute(
            "INSERT INTO home_layout(user_id, kinds_json) VALUES(?,?)"
            " ON CONFLICT(user_id) DO UPDATE SET kinds_json=excluded.kinds_json",
            (rc.user.id, json.dumps(kinds)),
        )
    rc.audit("home.layout_set", meta={"count": len(kinds)})
    return ok({"kinds": kinds})


def build_routes() -> list[Route]:
    return [
        Route("GET", "/api/home/cards", h_cards, role="member"),
        Route("GET", "/api/home/catalog", h_catalog, role="member"),
        Route("PUT", "/api/home/layout", h_layout_put, role="member"),
    ]
