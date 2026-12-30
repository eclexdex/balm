"""balm.lanes.watch.engine — recurring care schedule (CONTRACT §8 addendum E11).

Pure library: cadence/due-date math, validators, the encrypted items store,
board grouping, summary, demo seed and the E1 export builders. No Starlette,
no network, no clock — every date-sensitive function takes `today` from its
caller.

Privacy model: only bookkeeping is plaintext — ids, user_id, the repeat
interval (cadence_n, cadence_unit), archived, created/updated. Every
human-readable field — title, note, linked artifact ref, event note — lives
in an AES-GCM JSON blob sealed with the owner's UDK under an AAD binding row
id + user id (+ item id for events). What kind of check-up a reminder is for
and its dates are sealed too (security review H5, 2026-11-10;
balm.lanes.atrest): category, anchor_date and snoozed_until of an item and
the done_date of an event are in `facts_enc`. The old columns stay in the
schema and hold nothing (category is NOT NULL with a CHECK from version 1,
so it holds the fixed word 'other' for every row); the database refuses
anything else. Filtering by category and ordering by date happen after
opening. Ownership is enforced in every WHERE clause: another member's row
is a miss (NotFound -> 404), never a 403.
"""
from __future__ import annotations

import calendar
import json
import re
import secrets
from datetime import date as _date

from balm.core import db as db_mod
from balm.core.crypto import require_active_user
from balm.lanes import atrest

# --------------------------------------------------------------- constants
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ARTIFACT_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")

YEAR_MIN, YEAR_MAX = 1900, 9999
TITLE_MIN, TITLE_MAX = 1, 200
NOTE_MAX = 2000
EVENT_NOTE_MAX = 500
CATEGORIES = ("lab", "imaging", "visit", "other")
CADENCE_UNITS = ("d", "w", "m")          # days / weeks / months
CADENCE_N_MAX = {"d": 3650, "w": 520, "m": 120}
SNOOZE_MIN, SNOOZE_MAX = 1, 180          # days
QUERY_MAX = 200
LIST_CAP = 2000                          # personal items scan ceiling
BOARD_SOON_DAYS = 7                      # the "due-7d" column
TITLE_TL_MAX = 120                       # core timeline title cap

DETAIL_FIELDS = ("title", "note", "artifact_ref")


class BadParam(ValueError):
    """Input rejected before any storage call (-> 400)."""


class NotFound(Exception):
    """Row miss: unknown id OR another member's row (-> 404, never 403)."""


# -------------------------------------------------------------- validators
def _text(v, field: str, cap: int, *, required: bool = False,
          min_len: int = 0) -> str:
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise BadParam(f"{field} must be a string")
    t = v.strip()
    if required and len(t) < max(1, min_len):
        raise BadParam(f"{field} is required")
    if len(t) > cap:
        raise BadParam(f"{field} must be at most {cap} chars")
    return t


def _iso_date(v, field: str) -> str:
    if not isinstance(v, str) or not DATE_RE.fullmatch(v.strip()):
        raise BadParam(f"{field} must be an ISO date YYYY-MM-DD")
    d = v.strip()
    try:
        parsed = _date.fromisoformat(d)
    except ValueError:
        raise BadParam(f"{field} is not a real calendar date") from None
    if not (YEAR_MIN <= parsed.year <= YEAR_MAX):
        raise BadParam(f"{field} year must be {YEAR_MIN}..{YEAR_MAX}")
    return d


def check_anchor(v) -> str:
    return _iso_date(v, "anchor_date")


def check_done_date(v) -> str:
    return _iso_date(v, "done_date")


def check_title(v) -> str:
    return _text(v, "title", TITLE_MAX, required=True)


def check_note(v) -> str:
    return _text(v, "note", NOTE_MAX)


def check_event_note(v) -> str:
    return _text(v, "note", EVENT_NOTE_MAX)


def check_category(v) -> str:
    if v not in CATEGORIES:
        raise BadParam(
            f"category must be one of {', '.join(CATEGORIES)}")
    return v


def check_artifact_ref(v) -> str | None:
    if v in (None, ""):
        return None
    if not isinstance(v, str):
        raise BadParam("artifact_ref must be a string")
    a = v.strip()
    if not ARTIFACT_RE.fullmatch(a):
        raise BadParam("artifact_ref charset is [A-Za-z0-9_.-], <=64")
    return a


def check_cadence_n(v) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise BadParam("cadence_n must be an integer")
    if not (1 <= v <= CADENCE_N_MAX.get("m", 120)):
        raise BadParam("cadence_n must be 1..120")
    return v


def check_cadence_unit(v) -> str:
    if v not in CADENCE_UNITS:
        raise BadParam(f"cadence_unit must be one of {', '.join(CADENCE_UNITS)}")
    return v


def check_cadence(n, unit) -> tuple[int, str]:
    cn = check_cadence_n(n)
    cu = check_cadence_unit(unit)
    if cn > CADENCE_N_MAX[cu]:
        raise BadParam(
            f"cadence_n must be at most {CADENCE_N_MAX[cu]} for unit '{cu}'")
    return cn, cu


def check_snooze_days(v) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise BadParam("days must be an integer")
    if not (SNOOZE_MIN <= v <= SNOOZE_MAX):
        raise BadParam(f"days must be {SNOOZE_MIN}..{SNOOZE_MAX}")
    return v


def check_archived(v) -> bool:
    if not isinstance(v, bool):
        raise BadParam("archived must be a boolean")
    return v


def check_query(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("q must be a string")
    q = v.strip()
    if len(q) > QUERY_MAX:
        raise BadParam(f"q must be at most {QUERY_MAX} chars")
    return q


def check_category_filter(v) -> str | None:
    if v in (None, ""):
        return None
    if v not in CATEGORIES:
        raise BadParam(f"category filter must be one of {', '.join(CATEGORIES)}")
    return v


def check_detail(meta: dict) -> dict:
    """Validate the encrypted item detail payload (create or update)."""
    return {
        "title": check_title(meta.get("title")),
        "note": check_note(meta.get("note")),
        "artifact_ref": check_artifact_ref(meta.get("artifact_ref")),
    }


# ------------------------------------------------------------- date math
def add_months(d: _date, n: int) -> _date:
    """Add n calendar months, clamping the day to the month's last day
    (Jan 31 + 1m = Feb 28/29; Oct 31 + 1m = Nov 30)."""
    m = d.month - 1 + n
    year = d.year + m // 12
    month = m % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return _date(year, month, day)


def add_cadence(d: _date, n: int, unit: str) -> _date:
    if unit == "d":
        return _date.fromordinal(d.toordinal() + n)
    if unit == "w":
        return _date.fromordinal(d.toordinal() + 7 * n)
    return add_months(d, n)


def cadence_label(n: int, unit: str) -> str:
    words = {"d": "day", "w": "week", "m": "month"}
    w = words.get(unit, unit)
    return f"every {n} {w}{'s' if n != 1 else ''}"


def next_due_date(item: dict, events: list[dict]) -> str:
    """Next due for one item. Pure: caller passes decrypted item + events.

    Base = the latest event's done_date (the recurrence restarts from each
    completion) or the anchor_date when nothing has been logged yet.
    A snooze pushes the effective due out to snoozed_until (never earlier).
    """
    if item.get("archived"):
        return ""
    base = None
    for ev in events:  # events are returned oldest-first; last wins
        d = ev.get("done_date") or ""
        if d and (base is None or d > base):
            base = d
    start = _date.fromisoformat(base if base else item["anchor_date"])
    due = add_cadence(start, item["cadence_n"], item["cadence_unit"])
    snoozed = item.get("snoozed_until") or ""
    if snoozed:
        sd = _date.fromisoformat(snoozed)
        if sd > due:
            due = sd
    return due.isoformat()


def due_band(due: str, today: str) -> str:
    """overdue | due7 | upcoming | done(archived)."""
    if not due:
        return "done"
    if due < today:
        return "overdue"
    if due <= _date.fromordinal(
            _date.fromisoformat(today).toordinal() + BOARD_SOON_DAYS).isoformat():
        return "due7"
    return "upcoming"


def days_off(due: str, today: str) -> int | None:
    """Days from today to due (negative = overdue). None on no due."""
    if not due:
        return None
    return (_date.fromisoformat(due).toordinal()
            - _date.fromisoformat(today).toordinal())


# ------------------------------------------------------------------ store
def _new_id() -> str:
    return secrets.token_hex(8)


class Store:
    """All watch storage for ONE member (user_id binds ownership)."""

    def __init__(self, user_id: str, con, ukey):
        self.uid = user_id
        self.con = con
        self.ukey = ukey

    # ---- AADs bind each row to its owner (and events to their item)
    def _aad_item(self, iid: str) -> str:
        return f"watch:{iid}:{self.uid}"

    def _aad_event(self, eid: str, iid: str) -> str:
        return f"watch_event:{eid}:{self.uid}:{iid}"

    # ---- sealed facts (category / anchor_date / snoozed_until / done_date
    # columns hold nothing)
    def _seal_item(self, iid: str, category: str, anchor: str, snoozed) -> bytes:
        return atrest.seal(self.ukey, "watch", "items", self.uid, iid,
                           {"category": category, "anchor_date": anchor,
                            "snoozed_until": snoozed or None})

    def _opened(self, row) -> dict:
        """An item row as a dict, with category, anchor_date and
        snoozed_until as they are sealed (not as the empty columns)."""
        out = dict(row)
        out.update(atrest.open_facts(self.ukey, "watch", "items", self.uid,
                                     row["id"], row["facts_enc"]))
        return out

    def _seal_done(self, eid: str, done_date: str) -> bytes:
        return atrest.seal(self.ukey, "watch", "events", self.uid, eid,
                           {"done_date": done_date})

    def _done_date(self, row) -> str:
        return atrest.open_facts(self.ukey, "watch", "events", self.uid,
                                 row["id"], row["facts_enc"])["done_date"]

    # ---- items
    def create(self, meta: dict) -> dict:
        anchor = check_anchor(meta.get("anchor_date"))
        cn, cu = check_cadence(meta.get("cadence_n"), meta.get("cadence_unit"))
        category = check_category(meta.get("category") or "other")
        clean = check_detail(meta)
        iid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json(clean, self._aad_item(iid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO watch_items(id, user_id, category, anchor_date,"
                " cadence_n, cadence_unit, snoozed_until, archived,"
                " detail_enc, facts_enc, created, updated)"
                " VALUES(?,?,'other','',?,?,NULL,0,?,?,?,?)",
                (iid, self.uid, cn, cu, blob,
                 self._seal_item(iid, category, anchor, None), now, now),
            )
        return self.get(iid)

    def _decrypt_item(self, row, events: list[dict] | None = None,
                      today: str | None = None) -> dict:
        obj = self.ukey.open_json(row["detail_enc"], self._aad_item(row["id"]))
        out = {
            "id": row["id"],
            "category": row["category"],
            "anchor_date": row["anchor_date"],
            "cadence_n": row["cadence_n"],
            "cadence_unit": row["cadence_unit"],
            "snoozed_until": row["snoozed_until"] or "",
            "archived": bool(row["archived"]),
            "n_events": row["n_events"] if "n_events" in row.keys() else None,
            "last_done": row["last_done"] if "last_done" in row.keys() else None,
            "created": row["created"],
            "updated": row["updated"],
        }
        for f in DETAIL_FIELDS:
            out[f] = obj.get(f) or ("" if f != "artifact_ref" else None)
        out["cadence_label"] = cadence_label(out["cadence_n"],
                                             out["cadence_unit"])
        if today:
            out["next_due"] = next_due_date(out, events or [])
            out["band"] = due_band(out["next_due"], today)
            out["days_off"] = days_off(out["next_due"], today)
        else:
            out["next_due"] = ""
            out["band"] = ""
            out["days_off"] = None
        return out

    _ITEM_SELECT = (
        "SELECT i.*,"
        " (SELECT COUNT(*) FROM watch_events e"
        "   WHERE e.item_id = i.id AND e.user_id = i.user_id) AS n_events"
        " FROM watch_items i WHERE i.user_id=?")

    def _rows(self, *, category: str | None = None) -> list[dict]:
        """Own items, oldest first, as opened dicts. The category is sealed:
        it is filtered here, before the cap, as `AND category=?` was. Each
        row's last_done (the SQL's MAX(done_date)) is filled in by the
        caller from the events it opens."""
        rows = [self._opened(r) for r in self.con.execute(
            self._ITEM_SELECT + " ORDER BY i.created ASC, i.id ASC",
            (self.uid,)).fetchall()]
        if category:
            rows = [r for r in rows if r["category"] == category]
        return rows[:LIST_CAP]

    def _events_for(self, item_ids: list[str]) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {iid: [] for iid in item_ids}
        if not item_ids:
            return out
        marks = ",".join("?" for _ in item_ids)
        rows = self.con.execute(
            f"SELECT * FROM watch_events WHERE user_id=? AND item_id IN ({marks})",
            [self.uid, *item_ids],
        ).fetchall()
        events = [{
            "id": r["id"], "item_id": r["item_id"],
            "done_date": self._done_date(r),
            "note": self.ukey.open_json(
                r["note_enc"], self._aad_event(r["id"], r["item_id"])
            ).get("note", ""),
            "created": r["created"],
        } for r in rows]
        # the day is sealed: ordered here as ORDER BY done_date ASC,
        # created ASC, id ASC did
        for e in atrest.ordered(events, (lambda e: e["done_date"], "asc"),
                                (lambda e: e["created"], "asc"),
                                (lambda e: e["id"], "asc")):
            out[e["item_id"]].append(e)
        return out

    @staticmethod
    def _last_done(events: list[dict]):
        """What MAX(done_date) gave: the latest day, None with no events."""
        return max((e["done_date"] for e in events), default=None)

    def list(self, *, q: str = "", category: str | None = None,
             today: str = "", include_archived: bool = True) -> list[dict]:
        """Own items with computed next_due/band/days_off + done counts."""
        q = check_query(q)
        category = check_category_filter(category)
        rows = self._rows(category=category)
        events = self._events_for([r["id"] for r in rows])
        out = []
        needle = q.lower()
        for row in rows:
            if not include_archived and row["archived"]:
                continue
            row["last_done"] = self._last_done(events.get(row["id"], []))
            item = self._decrypt_item(row, events.get(row["id"], []),
                                      today=today)
            if needle:
                hay = " ".join([
                    item["title"], item["note"], item["category"],
                    item["cadence_label"], item["anchor_date"],
                    item["artifact_ref"] or "",
                ]).lower()
                if needle not in hay:
                    continue
            out.append(item)
        return out

    def _row(self, item_id: str):
        return self.con.execute(
            "SELECT * FROM watch_items WHERE id=? AND user_id=?",
            (item_id, self.uid),
        ).fetchone()

    def get(self, item_id: str, *, today: str = "") -> dict:
        row = self._row(item_id)
        if row is None:
            raise NotFound("no such item")
        # count and latest day for the single item (as COUNT(*) and
        # MAX(done_date) gave them), from its opened events
        events = self._events_for([item_id])[item_id]
        row = self._opened(row)
        row["n_events"] = len(events)
        row["last_done"] = self._last_done(events)
        return self._decrypt_item(row, events, today=today)

    def update(self, item_id: str, changes: dict, *, today: str = "") -> dict:
        current = self.get(item_id, today=today)  # ownership + 404 path
        merged_detail = {
            "title": changes.get("title", current["title"]),
            "note": changes.get("note", current["note"]),
            "artifact_ref": (changes["artifact_ref"]
                             if "artifact_ref" in changes
                             else current["artifact_ref"]),
        }
        clean = check_detail(merged_detail)
        anchor = (check_anchor(changes["anchor_date"])
                  if "anchor_date" in changes else current["anchor_date"])
        if "cadence_n" in changes or "cadence_unit" in changes:
            cn, cu = check_cadence(
                changes.get("cadence_n", current["cadence_n"]),
                changes.get("cadence_unit", current["cadence_unit"]))
        else:
            cn, cu = current["cadence_n"], current["cadence_unit"]
        category = (check_category(changes["category"])
                    if "category" in changes else current["category"])
        archived = (check_archived(changes["archived"])
                    if "archived" in changes else current["archived"])
        blob = self.ukey.seal_json(clean, self._aad_item(item_id))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE watch_items SET facts_enc=?,"
                " cadence_n=?, cadence_unit=?, archived=?, detail_enc=?,"
                " updated=? WHERE id=? AND user_id=?",
                (self._seal_item(item_id, category, anchor,
                                 current["snoozed_until"]),
                 cn, cu, 1 if archived else 0, blob,
                 db_mod.now_iso(), item_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such item")
        return self.get(item_id, today=today)

    def delete(self, item_id: str) -> dict:
        row = self._row(item_id)
        if row is None:
            raise NotFound("no such item")
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            n_events = self.con.execute(
                "SELECT COUNT(*) AS n FROM watch_events"
                " WHERE item_id=? AND user_id=?", (item_id, self.uid),
            ).fetchone()["n"]
            cur = self.con.execute(
                "DELETE FROM watch_items WHERE id=? AND user_id=?",
                (item_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such item")
        return {"id": item_id, "events_deleted": n_events}

    # ---- done log (watch_events)
    def log_done(self, item_id: str, done_date: str, note: str,
                 *, today: str = "") -> dict:
        row = self._row(item_id)
        if row is None:
            raise NotFound("no such item")
        clean_date = check_done_date(done_date)
        clean_note = check_event_note(note)
        eid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json({"note": clean_note},
                                   self._aad_event(eid, item_id))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO watch_events(id, user_id, item_id, done_date,"
                " note_enc, facts_enc, created) VALUES(?,?,?,'',?,?,?)",
                (eid, self.uid, item_id, blob,
                 self._seal_done(eid, clean_date), now),
            )
            # completing an item always clears any snooze
            item = self._opened(self._row(item_id))
            self.con.execute(
                "UPDATE watch_items SET facts_enc=?, updated=?"
                " WHERE id=? AND user_id=?",
                (self._seal_item(item_id, item["category"],
                                 item["anchor_date"], None),
                 now, item_id, self.uid),
            )
        return {"event": self.get_event(item_id, eid),
                "item": self.get(item_id, today=today)}

    def _event_row(self, eid: str):
        return self.con.execute(
            "SELECT * FROM watch_events WHERE id=? AND user_id=?",
            (eid, self.uid),
        ).fetchone()

    def get_event(self, item_id: str, eid: str) -> dict:
        row = self._event_row(eid)
        if row is None or row["item_id"] != item_id:
            raise NotFound("no such event")
        return {
            "id": row["id"], "item_id": row["item_id"],
            "done_date": self._done_date(row),
            "note": self.ukey.open_json(
                row["note_enc"], self._aad_event(row["id"],
                                                 row["item_id"])
            ).get("note", ""),
            "created": row["created"],
        }

    def list_events(self, item_id: str) -> list[dict]:
        if self._row(item_id) is None:
            raise NotFound("no such item")
        return self._events_for([item_id])[item_id]

    def delete_event(self, item_id: str, eid: str) -> dict:
        ev = self.get_event(item_id, eid)  # ownership + join check
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "DELETE FROM watch_events WHERE id=? AND user_id=?",
                (eid, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such event")
        return ev

    # ---- snooze
    def snooze(self, item_id: str, days: int, today: str) -> dict:
        row = self._row(item_id)
        if row is None:
            raise NotFound("no such item")
        clean_days = check_snooze_days(days)
        iso_today = _iso_date(today, "today")
        until = _date.fromordinal(
            _date.fromisoformat(iso_today).toordinal() + clean_days
        ).isoformat()
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            item = self._row(item_id)
            if item is None:
                raise NotFound("no such item")
            item = self._opened(item)
            cur = self.con.execute(
                "UPDATE watch_items SET facts_enc=?, updated=?"
                " WHERE id=? AND user_id=?",
                (self._seal_item(item_id, item["category"],
                                 item["anchor_date"], until),
                 db_mod.now_iso(), item_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such item")
        return self.get(item_id, today=iso_today)

    # ---- board + summary
    def board(self, today: str, *, q: str = "",
              category: str | None = None) -> dict:
        items = self.list(q=q, category=category, today=today,
                          include_archived=False)
        bands = {"overdue": [], "due7": [], "upcoming": []}
        for it in items:
            if it["band"] in bands:
                bands[it["band"]].append(it)
        for k in bands:
            bands[k].sort(key=lambda x: (x["next_due"], x["id"]))
        done_last30 = 0
        for evs in self._events_for([i["id"] for i in items]).values():
            done_last30 += sum(
                1 for e in evs if e["done_date"] >= _date.fromordinal(
                    _date.fromisoformat(today).toordinal() - 30).isoformat())
        return {
            "today": today,
            "overdue": bands["overdue"],
            "due7": bands["due7"],
            "upcoming": bands["upcoming"],
            "counts": {
                "overdue": len(bands["overdue"]),
                "due7": len(bands["due7"]),
                "upcoming": len(bands["upcoming"]),
            },
            "done_last30": done_last30,
            # D11: no outbound notifications exist; the board is the surface
            "notifications": "none",
        }

    def summary(self, today: str) -> dict:
        b = self.board(today)
        n_items = self.con.execute(
            "SELECT COUNT(*) AS n FROM watch_items WHERE user_id=?",
            (self.uid,),
        ).fetchone()["n"]
        n_archived = self.con.execute(
            "SELECT COUNT(*) AS n FROM watch_items"
            " WHERE user_id=? AND archived=1", (self.uid,),
        ).fetchone()["n"]
        return {
            "overdue": b["counts"]["overdue"],
            "due7": b["counts"]["due7"],
            "upcoming": b["counts"]["upcoming"],
            "items": n_items,
            "archived": n_archived,
            "done_last30": b["done_last30"],
            "as_of": db_mod.now_iso(),
        }


# ------------------------------------------------------------ demo seed
DEMO_ITEMS: list[dict] = [
    {"title": "Demo (synthetic): quarterly lab panel",
     "category": "lab", "cadence_n": 3, "cadence_unit": "m",
     "anchor_offset": -95, "note": "Synthetic demo item — rename or delete me."},
    {"title": "Demo (synthetic): annual imaging check",
     "category": "imaging", "cadence_n": 12, "cadence_unit": "m",
     "anchor_offset": -350, "note": "Synthetic demo item."},
    {"title": "Demo (synthetic): twice-yearly visit",
     "category": "visit", "cadence_n": 26, "cadence_unit": "w",
     "anchor_offset": -170, "note": "Synthetic demo item."},
    {"title": "Demo (synthetic): monthly self-check",
     "category": "other", "cadence_n": 30, "cadence_unit": "d",
     "anchor_offset": -3, "note": "Synthetic demo item."},
    {"title": "Demo (synthetic): far-out annual review",
     "category": "other", "cadence_n": 12, "cadence_unit": "m",
     "anchor_offset": -30, "note": "Synthetic demo item."},
]


def demo_seed_specs(today: str) -> list[dict]:
    """Deterministic synthetic demo set anchored around `today`."""
    t = _date.fromisoformat(_iso_date(today, "today"))
    out = []
    for spec in DEMO_ITEMS:
        anchor = _date.fromordinal(t.toordinal() + spec["anchor_offset"])
        out.append({
            "title": spec["title"],
            "category": spec["category"],
            "cadence_n": spec["cadence_n"],
            "cadence_unit": spec["cadence_unit"],
            "anchor_date": anchor.isoformat(),
            "note": spec["note"],
            "artifact_ref": None,
        })
    return out


# --------------------------------------------------------- export builders
def build_items_json(items: list[dict], events: dict) -> bytes:
    """E1 export: deterministic, network-free decrypted dump."""
    out = []
    for it in items:
        out.append({
            "id": it["id"], "title": it["title"], "note": it["note"],
            "category": it["category"],
            "cadence": {"n": it["cadence_n"], "unit": it["cadence_unit"]},
            "anchor_date": it["anchor_date"],
            "artifact_ref": it["artifact_ref"],
            "snoozed_until": it["snoozed_until"] or None,
            "archived": it["archived"],
            "last_done": it.get("last_done"),
            "created": it["created"], "updated": it["updated"],
            "done_log": [
                {"done_date": e["done_date"], "note": e["note"]}
                for e in events.get(it["id"], [])
            ],
        })
    return json.dumps(out, indent=2, ensure_ascii=True).encode("utf-8")


def build_done_log_txt(items: list[dict], events: dict) -> bytes:
    by_id = {it["id"]: it for it in items}
    lines = ["BALM watch — done log (decrypted for export)", ""]
    for iid in sorted(events, key=lambda k: by_id[k]["title"] if k in by_id else k):
        it = by_id.get(iid)
        if not it:
            continue
        lines.append(f"== {it['title']} ({it['category']},"
                     f" {cadence_label(it['cadence_n'], it['cadence_unit'])})")
        for e in events[iid]:
            note = f" — {e['note']}" if e["note"] else ""
            lines.append(f"  {e['done_date']}{note}")
        if not events[iid]:
            lines.append("  (never logged done)")
        lines.append("")
    return "\n".join(lines).encode("utf-8")


def timeline_title(item: dict) -> str:
    t = f"Done: {item['title']}"
    return t[:TITLE_TL_MAX]


MIGRATIONS: list[tuple[int, str]] = [
    (1, """
     CREATE TABLE watch_items(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       category TEXT NOT NULL,
       anchor_date TEXT NOT NULL,
       cadence_n INTEGER NOT NULL,
       cadence_unit TEXT NOT NULL,
       snoozed_until TEXT,
       archived INTEGER NOT NULL DEFAULT 0,
       detail_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL,
       CHECK (cadence_unit IN ('d','w','m')),
       CHECK (category IN ('lab','imaging','visit','other')))"""),
    (2, """
     CREATE INDEX watch_items_by_user
       ON watch_items(user_id, archived, category)"""),
    (3, """
     CREATE TABLE watch_events(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       item_id TEXT NOT NULL REFERENCES watch_items(id) ON DELETE CASCADE,
       done_date TEXT NOT NULL,
       note_enc BLOB NOT NULL,
       created TEXT NOT NULL)"""),
    (4, """
     CREATE INDEX watch_events_by_item
       ON watch_events(user_id, item_id, done_date)"""),
    # Security review H5 (2026-11-10): what a reminder is for and its dates
    # are sealed (facts_enc). The plain columns stay and hold nothing
    # (category keeps the fixed word 'other': version 1 made it NOT NULL with
    # a CHECK); the triggers refuse anything else, or a row without the
    # sealed column. Rows from before are converted at start-up
    # (migrate_at_rest).
    (5, """
     ALTER TABLE watch_items ADD COLUMN facts_enc BLOB;
     ALTER TABLE watch_events ADD COLUMN facts_enc BLOB;
     CREATE TRIGGER watch_sealed_items_insert BEFORE INSERT ON watch_items
     WHEN NEW.facts_enc IS NULL OR NEW.category<>'other' OR NEW.anchor_date<>''
       OR NEW.snoozed_until IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'watch_sealed_required'); END;
     CREATE TRIGGER watch_sealed_items_update BEFORE UPDATE ON watch_items
     WHEN NEW.facts_enc IS NULL OR NEW.category<>'other' OR NEW.anchor_date<>''
       OR NEW.snoozed_until IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'watch_sealed_required'); END;
     CREATE TRIGGER watch_sealed_events_insert BEFORE INSERT ON watch_events
     WHEN NEW.facts_enc IS NULL OR NEW.done_date<>''
     BEGIN SELECT RAISE(ABORT, 'watch_sealed_required'); END;
     CREATE TRIGGER watch_sealed_events_update BEFORE UPDATE ON watch_events
     WHEN NEW.facts_enc IS NULL OR NEW.done_date<>''
     BEGIN SELECT RAISE(ABORT, 'watch_sealed_required'); END;
     """),
]


# ------------------------------------------------- start-up backfill (H5)
def _convert_item(con, row, ukey) -> None:
    con.execute(
        "UPDATE watch_items SET facts_enc=?, category='other', anchor_date='',"
        " snoozed_until=NULL WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "watch", "items", row["user_id"], row["id"],
                     {"category": row["category"], "anchor_date": row["anchor_date"],
                      "snoozed_until": row["snoozed_until"] or None}),
         row["id"], row["user_id"]))


def _convert_event(con, row, ukey) -> None:
    con.execute(
        "UPDATE watch_events SET facts_enc=?, done_date='' WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "watch", "events", row["user_id"], row["id"],
                     {"done_date": row["done_date"]}), row["id"], row["user_id"]))


AT_REST_STEPS = (
    atrest.Step("watch_items", "facts_enc IS NULL", _convert_item),
    atrest.Step("watch_events", "facts_enc IS NULL", _convert_event),
)


def migrate_at_rest() -> int:
    """Lane start-up hook: seal what rows written before version 5 hold in
    plain columns. Returns how many rows were converted (0 on later starts)."""
    return atrest.backfill("watch", AT_REST_STEPS)
