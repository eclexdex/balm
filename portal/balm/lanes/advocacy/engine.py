"""balm.lanes.advocacy.engine — records requests: storage, dates and status.

Pure library: validators, the response-time arithmetic, the encrypted store
(tracked gaps, requests, letters, the card's own history, saved sender
details) and the export builders. No Starlette, no network, no clock: every
date-sensitive function takes `today` from its caller.

Time limits (United States federal rules; see letters.py for the paragraphs):
  request for copies (45 CFR 164.524)   30 days, one extension of 30 more
  request to amend (45 CFR 164.526)     60 days, one extension of 30 more
The rule counts from the day the holder RECEIVES the request. The due date is
counted from the day the person says the holder got it, else from the day it
was sent, so it is never later than the real limit for anything but mail.

Privacy model: only bookkeeping is plain text: ids, user_id, the request's
kind and status, how it was sent, its extension flag, whether a record was
received, row timestamps. Everything a person can read (the holder's name and
address, what is asked for, why, notes, the letters, the history lines, the
saved sender details) is sealed with the owner's key under an AAD binding row
id + user id. So are (security review H5, 2026-11-10; balm.lanes.atrest) the
dates of a request, of a letter, of a history line and of a record, what kind
of record is missing, and the gap's key: they are in `facts_enc`, and a
tracked gap is found again by a keyed tag (`gap_tag`; the key was a plain,
unkeyed digest of what is missing, which a list of likely records could be
tried against). The old plain columns stay in the schema and hold nothing
(gap_key is NOT NULL and UNIQUE per person from version 4, so it holds the
row's own id); the database refuses anything else. Ordering and the latest
date are worked out after opening. Ownership is in every WHERE clause:
another member's row is a miss (NotFound -> 404), never a 403.
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import date as _date, timedelta

from balm.core import db as db_mod
from balm.core.crypto import require_active_user
from balm.lanes import atrest

from . import gaps as gaps_mod
from . import letters as letters_mod

# --------------------------------------------------------------- constants
REQUEST_KINDS = ("access", "amendment")
ST_DRAFT, ST_REQUESTED, ST_PARTIAL, ST_RECEIVED, ST_REFUSED = (
    "draft", "requested", "partial", "received", "refused")
STATUSES = (ST_DRAFT, ST_REQUESTED, ST_PARTIAL, ST_RECEIVED, ST_REFUSED)
OPEN_STATUSES = (ST_REQUESTED, ST_PARTIAL)
RESPONSE_DAYS = dict(letters_mod.RESPONSE_DAYS)       # access 30, amendment 60
EXTENSION_DAYS = letters_mod.EXTENSION_DAYS           # one extension of 30
SENT_HOW = tuple(letters_mod.SENT_HOW_WORDS)
DELIVERY = ("email", "portal", "media", "paper")
AMEND_MODES = ("correction", "statement")
LINK_CARDS = ("records", "imaging", "labs", "visit")
PROFILE_FIELDS = ("full_name", "date_of_birth", "address", "phone", "email",
                  "record_number")
PROFILE_CAPS = {"full_name": 200, "date_of_birth": 40, "address": 600,
                "phone": 60, "email": 200, "record_number": 80}

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
KEY_RE = re.compile(r"^[a-z_]{1,32}:[0-9a-f]{8,64}$")
YEAR_MIN, YEAR_MAX = 1900, 9999
HOLDER_MAX = 200
ADDRESS_MAX = 600
WHAT_MAX = 300
NOTE_MAX = 2000
LETTER_MAX = 20000
AMEND_TEXT_MAX = 4000
TITLE_MAX = 120          # core timeline title cap
LIST_CAP = 500           # requests scan ceiling
ITEMS_CAP = 1000         # tracked gaps scan ceiling
ITEMS_PER_REQUEST = 40
LETTERS_PER_REQUEST = 40
HISTORY_CAP = 400
DUE_SOON_DAYS = 7


class BadParam(ValueError):
    """Input rejected before any storage call (-> 400)."""


class NotFound(Exception):
    """Row miss: unknown id OR another member's row (-> 404, never 403)."""


class Conflict(BadParam):
    """The step does not fit the request's present state (-> 400)."""


# -------------------------------------------------------------- validators
def _text(v, field: str, cap: int, *, required: bool = False) -> str:
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise BadParam(f"{field} must be text")
    t = v.replace("\r\n", "\n").replace("\r", "\n").strip()
    if required and not t:
        raise BadParam(f"{field} is required")
    if len(t) > cap:
        raise BadParam(f"{field} must be at most {cap} characters")
    return t


def check_date(v, field: str, *, required: bool = True) -> str:
    if v in (None, "") and not required:
        return ""
    if not isinstance(v, str) or not DATE_RE.fullmatch(v.strip()):
        raise BadParam(f"{field} must be a date, YYYY-MM-DD")
    d = v.strip()
    try:
        parsed = _date.fromisoformat(d)
    except ValueError:
        raise BadParam(f"{field} is not a real calendar date") from None
    if not (YEAR_MIN <= parsed.year <= YEAR_MAX):
        raise BadParam(f"{field} year must be {YEAR_MIN}..{YEAR_MAX}")
    return d


def check_kind(v) -> str:
    if v not in REQUEST_KINDS:
        raise BadParam("kind must be access or amendment")
    return v


def check_holder(v, *, name_required: bool = True) -> dict:
    v = v if isinstance(v, dict) else {}
    return {"name": _text(v.get("name"), "holder name", HOLDER_MAX, required=name_required),
            "address": _text(v.get("address"), "holder address", ADDRESS_MAX)}


def check_delivery(v) -> str:
    if v in (None, ""):
        return "email"
    if v not in DELIVERY:
        raise BadParam("delivery must be one of " + ", ".join(DELIVERY))
    return v


def check_sent_how(v) -> str:
    if v not in SENT_HOW:
        raise BadParam("sent_how must be one of " + ", ".join(SENT_HOW))
    return v


def check_profile(v) -> dict:
    v = v if isinstance(v, dict) else {}
    out = {f: _text(v.get(f), f.replace("_", " "), PROFILE_CAPS[f]) for f in PROFILE_FIELDS}
    if out["date_of_birth"] and DATE_RE.fullmatch(out["date_of_birth"]):
        out["date_of_birth"] = check_date(out["date_of_birth"], "date of birth")
    return out


def check_amendment(v) -> dict:
    v = v if isinstance(v, dict) else {}
    mode = v.get("mode") or "correction"
    if mode not in AMEND_MODES:
        raise BadParam("mode must be correction or statement")
    return {
        "mode": mode,
        "record": _text(v.get("record"), "record", WHAT_MAX, required=True),
        "record_date": check_date(v.get("record_date"), "record date", required=False),
        "current": _text(v.get("current"), "what it says now", AMEND_TEXT_MAX),
        "proposed": _text(v.get("proposed"), "what it should say", AMEND_TEXT_MAX,
                          required=True),
        "reason": _text(v.get("reason"), "reason", AMEND_TEXT_MAX),
        "tell": _text(v.get("tell"), "people to tell", ADDRESS_MAX),
    }


def check_link(v) -> dict | None:
    if v in (None, "", {}):
        return None
    if not isinstance(v, dict) or v.get("card") not in LINK_CARDS:
        raise BadParam("link card must be one of " + ", ".join(LINK_CARDS))
    rid = v.get("id")
    if not isinstance(rid, str) or not ID_RE.fullmatch(rid):
        raise BadParam("link id is not valid")
    return {"card": v["card"], "id": rid, "label": _text(v.get("label"), "link label", WHAT_MAX)}


def check_manual_gap(v) -> dict:
    v = v if isinstance(v, dict) else {}
    return {
        "what": _text(v.get("what"), "what is missing", WHAT_MAX, required=True),
        "holder": _text(v.get("holder"), "who holds it", HOLDER_MAX),
        "date": check_date(v.get("date"), "date", required=False),
        "note": _text(v.get("note"), "note", NOTE_MAX),
    }


def check_letter_kind(v, request_kind: str) -> str:
    if v not in letters_mod.KINDS_FOR[request_kind]:
        raise BadParam("that letter does not fit this request")
    return v


def check_letter_text(v) -> str:
    return _text(v, "letter", LETTER_MAX, required=True)


def check_disagreement(v) -> str:
    return _text(v, "why you disagree", AMEND_TEXT_MAX)


def check_key(v) -> str:
    if not isinstance(v, str) or not KEY_RE.fullmatch(v):
        raise BadParam("key is not valid")
    return v


def check_id(v, field: str = "id") -> str:
    if not isinstance(v, str) or not ID_RE.fullmatch(v):
        raise BadParam(f"{field} is not valid")
    return v


# ------------------------------------------------------------- date math
def add_days(iso: str, n: int) -> str:
    try:
        return (_date.fromisoformat(iso) + timedelta(days=n)).isoformat()
    except OverflowError:
        raise BadParam("that date is out of range") from None


def check_story_day(on: str, field: str, *, today: str, sent_on: str | None) -> None:
    """A day in a sent request's story (the day a record arrived, the day of
    a status, of their notice): not after tomorrow (one day of slack for time
    zones, as the day sent has) and not before the day it was sent."""
    if on > add_days(today, 1):
        raise BadParam(f"{field} cannot be in the future")
    if sent_on and on < sent_on:
        raise BadParam(f"{field} cannot be before the day you sent the request")


def due_date(kind: str, sent_on: str, delivered_on: str | None = None,
             extended: bool = False) -> str:
    """The last day the holder has to act: 30 days (copies) or 60 days (an
    amendment) after it got the request, plus the one 30-day extension when
    the holder has invoked it."""
    base = delivered_on or sent_on
    days = RESPONSE_DAYS[kind] + (EXTENSION_DAYS if extended else 0)
    return add_days(base, days)


def days_left(due_on: str, today: str) -> int | None:
    """Days from today to the due date (negative = overdue). None with no due date."""
    if not due_on or not today:
        return None
    return (_date.fromisoformat(due_on) - _date.fromisoformat(today)).days


def is_overdue(status: str, due_on: str, today: str) -> bool:
    """Waiting, and the limit has passed. The due day itself is still in time."""
    left = days_left(due_on, today)
    return status in OPEN_STATUSES and left is not None and left < 0


# ----------------------------------------------------------- gap statuses
def gap_status(item: dict | None, request: dict | None) -> str:
    """missing | requested | received | refused | dismissed, for one gap."""
    if item is None:
        return "missing"
    if item.get("received"):
        return "received"
    if item.get("state") == "dismissed":
        return "dismissed"
    if request is None:
        return "missing"
    st = request.get("status")
    if st in OPEN_STATUSES:
        return "requested"
    if st == ST_REFUSED:
        return "refused"
    return "missing"  # a letter that has not been sent yet


def merge_gaps(found: list[dict], tracked: list[dict], requests: dict, *,
               complete: bool = False) -> dict:
    """The gap report: what the rules found, joined with what the person has
    done about it. Returns {gaps, dismissed, received}; each entry carries
    `status`, `item_id`, `request_id`, and `gone`: an automatic gap the rules
    no longer find. `complete` says every card was read and the report was
    not cut short; without it nothing is called gone (it may only be unread)."""
    by_key = {t["key"]: t for t in tracked}
    out, dismissed, received = [], [], []
    seen = set()

    def view(base: dict, item: dict | None, gone: bool = False) -> dict:
        req = requests.get(item.get("request_id")) if item else None
        g = dict(base)
        g["status"] = gap_status(item, req)
        g["item_id"] = item["id"] if item else None
        g["request_id"] = item.get("request_id") if item else None
        g["drafted"] = bool(req and req.get("status") == ST_DRAFT)
        g["received_on"] = (item or {}).get("received_on") or ""
        g["link"] = (item or {}).get("link")
        g["note"] = (item or {}).get("note") or ""
        g["gone"] = gone
        return g

    def place(g: dict) -> None:
        if g["status"] == "dismissed":
            dismissed.append(g)
        elif g["status"] == "received":
            received.append(g)
        else:
            out.append(g)

    for g in found:
        seen.add(g["key"])
        place(view(g, by_key.get(g["key"])))
    for t in tracked:
        if t["key"] in seen:
            continue
        # an automatic gap whose reason has gone is only kept while it is part
        # of a request, was marked received, or was marked as already held:
        # each of those is listed, so the person can see it and remove it
        if (t["origin"] == "auto" and not t.get("request_id") and not t.get("received")
                and t.get("state") != "dismissed"):
            continue
        base = {k: t.get(k) for k in ("key", "kind", "origin", "what", "line", "holder",
                                      "holder_key", "date", "why", "source")}
        place(view(base, t, gone=complete and t["origin"] == "auto"))
    out.sort(key=lambda g: (g.get("date") or "0000", g["key"]), reverse=True)
    return {"gaps": out, "dismissed": dismissed, "received": received}


# ------------------------------------------------------------------ store
def _new_id() -> str:
    return secrets.token_hex(8)


def _request_title(kind: str) -> str:
    return "Correction request" if kind == "amendment" else "Records request"


class Store:
    """All advocacy storage for ONE member (user_id binds ownership)."""

    def __init__(self, user_id: str, con, ukey):
        self.uid = user_id
        self.con = con
        self.ukey = ukey

    # ---- AADs bind each row to its owner
    def _aad_profile(self) -> str:
        return f"advocacy_profile:{self.uid}"

    def _aad_request(self, rid: str) -> str:
        return f"advocacy_request:{rid}:{self.uid}"

    def _aad_item(self, iid: str) -> str:
        return f"advocacy_item:{iid}:{self.uid}"

    def _aad_letter(self, lid: str, rid: str) -> str:
        return f"advocacy_letter:{lid}:{self.uid}:{rid}"

    def _aad_log(self, eid: str) -> str:
        return f"advocacy_log:{eid}:{self.uid}"

    # ---- sealed facts: the dates, a gap's kind and key (their old plain
    # columns hold nothing). A row read from one of these tables is handed on
    # as a dict in which those names carry the sealed values, so the rest of
    # this class reads row["due_on"], row["kind"] ... as it always did.
    _REQUEST_DATES = ("sent_on", "delivered_on", "due_on", "closed_on")
    _ITEM_FACTS = ("gap_key", "kind", "record_date", "received_on")

    def _seal(self, table: str, row_id: str, facts: dict) -> bytes:
        return atrest.seal(self.ukey, "advocacy", table, self.uid, row_id, facts)

    def _opened(self, table: str, row):
        if row is None:
            return None
        out = dict(row)
        out.update(atrest.open_facts(self.ukey, "advocacy", table, self.uid,
                                     row["id"], row["facts_enc"]))
        return out

    def _gap_tag(self, key: str, *, create: bool):
        """The tag a tracked gap is found by (None on a lookup when the
        person tracks nothing yet: a lookup never makes the tag key)."""
        ikey = atrest.index_key(self.con, self.ukey, self.uid, "advocacy", create=create)
        return atrest.tag(ikey, "gap_key", key) if ikey else None

    def _set_item_facts(self, row: dict, **changes) -> None:
        """Seal an item's facts again with `changes` (inside the transaction)."""
        facts = {k: row[k] for k in self._ITEM_FACTS}
        facts.update(changes)
        self.con.execute(
            "UPDATE advocacy_items SET facts_enc=? WHERE id=? AND user_id=?",
            (self._seal("items", row["id"], facts), row["id"], self.uid))

    # ---- the card's own history (always inside the caller's transaction)
    def _log(self, kind: str, text: str, day: str, *, request_id: str | None = None) -> None:
        eid = _new_id()
        self.con.execute(
            "INSERT INTO advocacy_log(id, user_id, request_id, kind, day,"
            " detail_enc, facts_enc, created) VALUES(?,?,?,?,'',?,?,?)",
            (eid, self.uid, request_id, kind,
             self.ukey.seal_json({"text": text[:600]}, self._aad_log(eid)),
             self._seal("log", eid, {"day": day}), db_mod.now_iso()))

    def history(self, *, request_id: str | None = None, limit: int = HISTORY_CAP) -> list[dict]:
        sql = "SELECT * FROM advocacy_log WHERE user_id=?"
        args: list = [self.uid]
        if request_id:
            sql += " AND request_id=?"
            args.append(request_id)
        sql += " ORDER BY created DESC, rowid DESC LIMIT ?"
        args.append(max(1, min(int(limit), HISTORY_CAP)))
        out = []
        for r in self.con.execute(sql, args).fetchall():
            out.append({
                "id": r["id"], "request_id": r["request_id"], "kind": r["kind"],
                "day": self._opened("log", r)["day"], "at": r["created"],
                "text": self.ukey.open_json(r["detail_enc"], self._aad_log(r["id"])).get("text", ""),
            })
        return out

    # ---- saved sender details
    def get_profile(self) -> dict:
        row = self.con.execute(
            "SELECT * FROM advocacy_profile WHERE user_id=?", (self.uid,)).fetchone()
        blank = {f: "" for f in PROFILE_FIELDS}
        if row is None:
            return {**blank, "saved": False, "updated": ""}
        obj = self.ukey.open_json(row["detail_enc"], self._aad_profile())
        return {**blank, **{f: obj.get(f, "") for f in PROFILE_FIELDS},
                "saved": True, "updated": row["updated"]}

    def save_profile(self, fields: dict) -> dict:
        clean = check_profile(fields)
        blob = self.ukey.seal_json(clean, self._aad_profile())
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO advocacy_profile(user_id, detail_enc, updated) VALUES(?,?,?)"
                " ON CONFLICT(user_id) DO UPDATE SET detail_enc=excluded.detail_enc,"
                " updated=excluded.updated", (self.uid, blob, db_mod.now_iso()))
        return self.get_profile()

    def clear_profile(self) -> bool:
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "DELETE FROM advocacy_profile WHERE user_id=?", (self.uid,))
        return cur.rowcount == 1

    # ---- tracked gaps
    def _decrypt_item(self, row) -> dict:
        obj = self.ukey.open_json(row["detail_enc"], self._aad_item(row["id"]))
        holder = obj.get("holder", "")
        return {
            "id": row["id"], "key": row["gap_key"], "origin": row["origin"],
            "kind": row["kind"], "date": row["record_date"] or "",
            "state": row["state"], "request_id": row["request_id"],
            "received": bool(row["received"]), "received_on": row["received_on"] or "",
            "what": obj.get("what", ""), "line": obj.get("line", ""),
            "holder": holder, "holder_key": gaps_mod.holder_key(holder),
            "why": obj.get("why", ""), "note": obj.get("note", ""),
            "source": obj.get("source"), "link": obj.get("link"),
            "created": row["created"], "updated": row["updated"],
        }

    def _item_detail(self, item: dict) -> dict:
        return {k: item.get(k) for k in ("what", "line", "holder", "why", "note",
                                         "source", "link")}

    def _item_row(self, item_id: str):
        return self._opened("items", self.con.execute(
            "SELECT * FROM advocacy_items WHERE id=? AND user_id=?",
            (item_id, self.uid)).fetchone())

    def _item_by_key(self, key: str):
        tag = self._gap_tag(key, create=False)
        if tag is None:
            return None
        return self._opened("items", self.con.execute(
            "SELECT * FROM advocacy_items WHERE gap_tag=? AND user_id=?",
            (tag, self.uid)).fetchone())

    def get_item(self, item_id: str) -> dict:
        row = self._item_row(item_id)
        if row is None:
            raise NotFound("no such record on your list")
        return self._decrypt_item(row)

    def tracked_items(self) -> list[dict]:
        rows = self.con.execute(
            "SELECT * FROM advocacy_items WHERE user_id=?"
            " ORDER BY created ASC, id ASC LIMIT ?", (self.uid, ITEMS_CAP)).fetchall()
        return [self._decrypt_item(self._opened("items", r)) for r in rows]

    def _insert_item(self, *, origin: str, key: str, kind: str, date: str, detail: dict,
                     state: str = "open", request_id: str | None = None) -> str:
        iid = _new_id()
        now = db_mod.now_iso()
        # the unique index on (user_id, gap_tag) keeps one row per gap; the
        # old gap_key column holds the row's own id
        self.con.execute(
            "INSERT INTO advocacy_items(id, user_id, origin, gap_key, kind, record_date,"
            " state, request_id, received, received_on, detail_enc, facts_enc, gap_tag,"
            " created, updated) VALUES(?,?,?,?,'',NULL,?,?,0,NULL,?,?,?,?,?)",
            (iid, self.uid, origin, iid, state, request_id,
             self.ukey.seal_json(detail, self._aad_item(iid)),
             self._seal("items", iid, {"gap_key": key, "kind": kind,
                                       "record_date": date or None, "received_on": None}),
             self._gap_tag(key, create=True), now, now))
        return iid

    def _track(self, gap: dict, *, state: str = "open", request_id: str | None = None) -> str:
        """Start tracking a gap the rules found (or re-point one already
        tracked). Inside the caller's transaction."""
        row = self._item_by_key(gap["key"])
        if row is not None:
            self.con.execute(
                "UPDATE advocacy_items SET state=?, request_id=?, updated=?"
                " WHERE id=? AND user_id=?",
                (state, request_id, db_mod.now_iso(), row["id"], self.uid))
            return row["id"]
        detail = {"what": gap.get("what", ""), "line": gap.get("line", ""),
                  "holder": gap.get("holder", ""), "why": gap.get("why", ""),
                  "note": "", "source": gap.get("source"), "link": None}
        return self._insert_item(origin="auto", key=gap["key"], kind=gap["kind"],
                                 date=gap.get("date") or "", detail=detail, state=state,
                                 request_id=request_id)

    def add_manual(self, meta: dict, *, day: str) -> dict:
        clean = check_manual_gap(meta)
        key = gaps_mod.gap_key(gaps_mod.KIND_MANUAL, _new_id())
        line = clean["what"] + (f" ({gaps_mod.long_date(clean['date'])})" if clean["date"] else "")
        detail = {"what": clean["what"], "line": line, "holder": clean["holder"],
                  "why": "You added this yourself.", "note": clean["note"],
                  "source": None, "link": None}
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            n = self.con.execute(
                "SELECT COUNT(*) AS n FROM advocacy_items WHERE user_id=?",
                (self.uid,)).fetchone()["n"]
            if n >= ITEMS_CAP:
                raise BadParam(f"at most {ITEMS_CAP} records can be tracked")
            iid = self._insert_item(origin="manual", key=key, kind=gaps_mod.KIND_MANUAL,
                                    date=clean["date"], detail=detail)
            self._log("gap_added", f"Added to the list: {clean['what']}", day)
        return self.get_item(iid)

    def dismiss(self, key: str, gap: dict | None, *, day: str) -> dict:
        """ "I already have this": hide a gap from the list. `gap` is the rule's
        finding when the gap is not tracked yet."""
        check_key(key)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._item_by_key(key)
            if row is None:
                if gap is None or gap.get("key") != key:
                    raise NotFound("no such record on your list")
                iid = self._track(gap, state="dismissed")
                what = gap.get("what", "")
            else:
                if row["request_id"]:
                    raise Conflict("this record is part of a request; "
                                   "mark it received there instead")
                if row["received"]:
                    raise Conflict("this record is already marked received")
                iid = row["id"]
                what = self._decrypt_item(row)["what"]
                self.con.execute(
                    "UPDATE advocacy_items SET state='dismissed', updated=?"
                    " WHERE id=? AND user_id=?", (db_mod.now_iso(), iid, self.uid))
            self._log("gap_dismissed", f"Marked as already held: {what}", day)
        return self.get_item(iid)

    def restore(self, key: str, *, day: str, found: bool = True) -> dict:
        """Put a record back on the list as missing: one marked as already
        held, or one marked received whose request was deleted (the received
        mark comes off). A record on a request is changed on its request.
        `found`: the rules find this gap right now. One BALM found goes back
        only then: its row is deleted so the rules decide again, and with no
        finding it would be on no list at all."""
        check_key(key)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._item_by_key(key)
            if row is None:
                raise NotFound("no such record on your list")
            if row["request_id"]:
                raise Conflict("this record is part of a request; change it on its request")
            item = self._decrypt_item(row)
            if row["origin"] == "auto":
                if not found:
                    raise Conflict("BALM does not list this record as missing right now, so "
                                   "it cannot go back on the list; nothing was changed")
                # nothing left to remember: the rules decide again
                self.con.execute("DELETE FROM advocacy_items WHERE id=? AND user_id=?",
                                 (row["id"], self.uid))
            else:
                detail = self._item_detail(item)
                detail["link"] = None
                self.con.execute(
                    "UPDATE advocacy_items SET state='open', received=0, detail_enc=?, updated=?"
                    " WHERE id=? AND user_id=?",
                    (self.ukey.seal_json(detail, self._aad_item(row["id"])), db_mod.now_iso(),
                     row["id"], self.uid))
                if row["received_on"] is not None:
                    self._set_item_facts(row, received_on=None)
            self._log("gap_restored", f"Back on the list: {item['what']}", day)
        return {**item, "state": "open", "received": False, "received_on": "", "link": None}

    def delete_item(self, item_id: str, *, day: str) -> dict:
        """Remove a record from the list: one the person added by hand, or one
        BALM found that is on no request (marked as already held, or received
        before its request was deleted). The rules decide again about one BALM
        found: while they still find it, it is back as missing."""
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._item_row(item_id)
            if row is None:
                raise NotFound("no such record on your list")
            if row["request_id"]:
                raise Conflict("this record is part of a request; delete the request first")
            item = self._decrypt_item(row)
            self.con.execute("DELETE FROM advocacy_items WHERE id=? AND user_id=?",
                             (item_id, self.uid))
            self._log("gap_deleted", f"Removed from the list: {item['what']}", day)
        return item

    # ---- requests
    def _request_row(self, rid: str):
        return self._opened("requests", self.con.execute(
            "SELECT * FROM advocacy_requests WHERE id=? AND user_id=?",
            (rid, self.uid)).fetchone())

    def _need_request(self, rid: str):
        row = self._request_row(rid)
        if row is None:
            raise NotFound("no such request")
        return row

    def _detail(self, row) -> dict:
        return self.ukey.open_json(row["detail_enc"], self._aad_request(row["id"]))

    def _item_rows_of(self, rid: str) -> list[dict]:
        """A request's records as opened rows, in the order ORDER BY
        COALESCE(record_date,'') ASC, created ASC, id ASC gave them."""
        rows = [self._opened("items", r) for r in self.con.execute(
            "SELECT * FROM advocacy_items WHERE request_id=? AND user_id=?",
            (rid, self.uid)).fetchall()]
        return atrest.ordered(rows, (lambda r: r["record_date"] or "", "asc"),
                              (lambda r: r["created"], "asc"), (lambda r: r["id"], "asc"))

    def _items_of(self, rid: str) -> list[dict]:
        return [self._decrypt_item(r) for r in self._item_rows_of(rid)]

    def _letters_of(self, rid: str, *, text: bool) -> list[dict]:
        rows = self.con.execute(
            "SELECT * FROM advocacy_letters WHERE request_id=? AND user_id=?"
            " ORDER BY created ASC, id ASC", (rid, self.uid)).fetchall()
        return [self._decrypt_letter(self._opened("letters", r), text=text) for r in rows]

    def _view(self, row, *, today: str = "", full: bool = False) -> dict:
        detail = self._detail(row)
        items = self._items_of(row["id"])
        due = row["due_on"] or ""
        left = days_left(due, today) if row["status"] in OPEN_STATUSES else None
        out = {
            "id": row["id"], "kind": row["kind"], "status": row["status"],
            "title": _request_title(row["kind"]),
            "sent_on": row["sent_on"] or "", "sent_how": row["sent_how"] or "",
            "delivered_on": row["delivered_on"] or "",
            "extended": bool(row["extended"]), "due_on": due,
            "closed_on": row["closed_on"] or "",
            "response_days": RESPONSE_DAYS[row["kind"]],
            "extension_days": EXTENSION_DAYS,
            "days_left": left,
            "overdue": is_overdue(row["status"], due, today),
            "holder": detail.get("holder") or {"name": "", "address": ""},
            "delivery": detail.get("delivery") or "email",
            "amendment": detail.get("amendment"),
            "extension": detail.get("extension"),
            "refusal": detail.get("refusal"),
            "items": items,
            "n_items": len(items),
            "n_received": sum(1 for i in items if i["received"]),
            "letters": self._letters_of(row["id"], text=full),
            "created": row["created"], "updated": row["updated"],
        }
        if full:
            out["history"] = self.history(request_id=row["id"])
        return out

    def get_request(self, rid: str, *, today: str = "", full: bool = True) -> dict:
        return self._view(self._need_request(rid), today=today, full=full)

    def list_requests(self, *, today: str = "") -> list[dict]:
        rows = self.con.execute(
            "SELECT * FROM advocacy_requests WHERE user_id=?"
            " ORDER BY created DESC, id DESC LIMIT ?", (self.uid, LIST_CAP)).fetchall()
        return [self._view(self._opened("requests", r), today=today) for r in rows]

    def _attach(self, rid: str, gaps: list[dict], item_ids: list[str]) -> int:
        """Put gaps on a request (inside the caller's transaction)."""
        n = 0
        for g in gaps:
            row = self._item_by_key(g["key"])
            if row is not None and row["request_id"] and row["request_id"] != rid:
                raise Conflict("one of these records is already part of another request")
            if row is not None and row["received"]:
                raise Conflict("one of these records is already marked received")
            self._track(g, request_id=rid)
            n += 1
        for iid in item_ids:
            row = self._item_row(check_id(iid, "item id"))
            if row is None:
                raise NotFound("no such record on your list")
            if row["request_id"] and row["request_id"] != rid:
                raise Conflict("one of these records is already part of another request")
            if row["received"]:
                raise Conflict("one of these records is already marked received")
            self.con.execute(
                "UPDATE advocacy_items SET request_id=?, state='open', updated=?"
                " WHERE id=? AND user_id=?", (rid, db_mod.now_iso(), iid, self.uid))
            n += 1
        total = self.con.execute(
            "SELECT COUNT(*) AS n FROM advocacy_items WHERE request_id=? AND user_id=?",
            (rid, self.uid)).fetchone()["n"]
        if total > ITEMS_PER_REQUEST:
            raise BadParam(f"at most {ITEMS_PER_REQUEST} records on one request")
        return n

    def create_request(self, kind: str, body: dict, gaps: list[dict] | None = None,
                       *, day: str) -> dict:
        """A new request, not sent yet. `gaps`: the rule findings the person
        picked (already checked by the caller against a fresh gap report);
        body.item_ids: records already tracked (added by hand)."""
        kind = check_kind(kind)
        body = body if isinstance(body, dict) else {}
        holder = check_holder(body.get("holder"))
        detail: dict = {"holder": holder, "delivery": check_delivery(body.get("delivery")),
                        "amendment": None, "extension": None, "refusal": None}
        gaps = list(gaps or [])
        item_ids = body.get("item_ids") or []
        if not isinstance(item_ids, list):
            raise BadParam("item_ids must be a list")
        if kind == "amendment":
            detail["amendment"] = check_amendment(body.get("amendment"))
            if gaps or item_ids:
                raise BadParam("a correction request does not list missing records")
        elif not gaps and not item_ids:
            raise BadParam("pick at least one record to ask for")
        rid = _new_id()
        now = db_mod.now_iso()
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            n = self.con.execute(
                "SELECT COUNT(*) AS n FROM advocacy_requests WHERE user_id=?",
                (self.uid,)).fetchone()["n"]
            if n >= LIST_CAP:
                raise BadParam(f"at most {LIST_CAP} requests")
            self.con.execute(
                "INSERT INTO advocacy_requests(id, user_id, kind, status, sent_on,"
                " sent_how, delivered_on, extended, due_on, closed_on, detail_enc,"
                " facts_enc, created, updated)"
                " VALUES(?,?,?,?,NULL,NULL,NULL,0,NULL,NULL,?,?,?,?)",
                (rid, self.uid, kind, ST_DRAFT,
                 self.ukey.seal_json(detail, self._aad_request(rid)),
                 self._seal("requests", rid, {k: None for k in self._REQUEST_DATES}),
                 now, now))
            count = self._attach(rid, gaps, item_ids)
            what = (f"{count} record{'s' if count != 1 else ''}" if kind == "access"
                    else "a correction")
            self._log("request_created",
                      f"{_request_title(kind)} started for {holder['name']} ({what})",
                      day, request_id=rid)
        return self.get_request(rid, today=day)

    def update_request(self, rid: str, changes: dict, gaps: list[dict] | None = None,
                       *, day: str) -> dict:
        """Edit who it goes to, how the copy should be sent, the correction
        text; while the letter is not sent, also which records are on it."""
        changes = changes if isinstance(changes, dict) else {}
        for name in ("item_ids", "remove_item_ids"):
            if not isinstance(changes.get(name) or [], list):
                raise BadParam(f"{name} must be a list")
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._need_request(rid)
            detail = self._detail(row)
            if "holder" in changes:
                detail["holder"] = check_holder(changes["holder"])
            if "delivery" in changes:
                detail["delivery"] = check_delivery(changes["delivery"])
            if "amendment" in changes:
                if row["kind"] != "amendment":
                    raise BadParam("this request is not a correction request")
                detail["amendment"] = check_amendment(changes["amendment"])
            touching = gaps or changes.get("item_ids") or changes.get("remove_item_ids")
            if touching:
                if row["kind"] != "access":
                    raise BadParam("a correction request does not list missing records")
                if row["status"] != ST_DRAFT:
                    raise Conflict("the letter has been sent; start a new request "
                                   "for more records")
                for iid in changes.get("remove_item_ids") or []:
                    self._release_item(self._item_row(check_id(iid, "item id")), rid)
                self._attach(rid, list(gaps or []), list(changes.get("item_ids") or []))
                left = self.con.execute(
                    "SELECT COUNT(*) AS n FROM advocacy_items WHERE request_id=?"
                    " AND user_id=?", (rid, self.uid)).fetchone()["n"]
                if left < 1:
                    raise BadParam("a request needs at least one record")
            cur = self.con.execute(
                "UPDATE advocacy_requests SET detail_enc=?, updated=? WHERE id=? AND user_id=?",
                (self.ukey.seal_json(detail, self._aad_request(rid)), db_mod.now_iso(),
                 rid, self.uid))
            if cur.rowcount != 1:
                raise NotFound("no such request")
            self._log("request_updated", f"Request details changed ({detail['holder']['name']})",
                      day, request_id=rid)
        return self.get_request(rid, today=day)

    def _release_item(self, row, rid: str) -> None:
        """Take one record off a request (inside the caller's transaction)."""
        if row is None or row["request_id"] != rid:
            raise NotFound("no such record on this request")
        if row["origin"] == "auto" and not row["received"]:
            self.con.execute("DELETE FROM advocacy_items WHERE id=? AND user_id=?",
                             (row["id"], self.uid))
        else:
            self.con.execute(
                "UPDATE advocacy_items SET request_id=NULL, updated=? WHERE id=? AND user_id=?",
                (db_mod.now_iso(), row["id"], self.uid))

    def delete_request(self, rid: str, *, day: str) -> dict:
        """Delete a request with its letters and its history lines. Records it
        asked for go back on the list as missing; ones already received stay
        received."""
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._need_request(rid)
            holder = (self._detail(row).get("holder") or {}).get("name", "")
            item_rows = self.con.execute(
                "SELECT * FROM advocacy_items WHERE request_id=? AND user_id=?",
                (rid, self.uid)).fetchall()
            for it in item_rows:
                self._release_item(it, rid)
            n_letters = self.con.execute(
                "DELETE FROM advocacy_letters WHERE request_id=? AND user_id=?",
                (rid, self.uid)).rowcount
            self.con.execute("DELETE FROM advocacy_log WHERE request_id=? AND user_id=?",
                             (rid, self.uid))
            cur = self.con.execute(
                "DELETE FROM advocacy_requests WHERE id=? AND user_id=?", (rid, self.uid))
            if cur.rowcount != 1:
                raise NotFound("no such request")
            self._log("request_deleted",
                      f"{_request_title(row['kind'])} deleted ({holder})", day)
        return {"id": rid, "kind": row["kind"], "letters": n_letters,
                "items": len(item_rows)}

    def _save_request(self, row, *, status=None, detail=None, **cols) -> None:
        sets, args = ["updated=?"], [db_mod.now_iso()]
        if status is not None:
            sets.append("status=?")
            args.append(status)
        if detail is not None:
            sets.append("detail_enc=?")
            args.append(self.ukey.seal_json(detail, self._aad_request(row["id"])))
        dates = {k: cols.pop(k) for k in self._REQUEST_DATES if k in cols}
        if dates:
            # the request's dates are sealed together: the ones not being
            # changed are carried over from the row as it was read
            facts = {k: row[k] for k in self._REQUEST_DATES}
            facts.update(dates)
            sets.append("facts_enc=?")
            args.append(self._seal("requests", row["id"], facts))
        for col, val in cols.items():
            sets.append(f"{col}=?")
            args.append(val)
        cur = self.con.execute(
            f"UPDATE advocacy_requests SET {', '.join(sets)} WHERE id=? AND user_id=?",
            (*args, row["id"], self.uid))
        if cur.rowcount != 1:
            raise NotFound("no such request")

    def mark_sent(self, rid: str, body: dict, *, day: str) -> dict:
        """The letter went out: Missing -> Requested. Calling it again corrects
        the dates of a request that is still waiting."""
        body = body if isinstance(body, dict) else {}
        sent_on = check_date(body.get("sent_on") or day, "date sent")
        how = check_sent_how(body.get("sent_how") or "mail")
        delivered = check_date(body.get("delivered_on"), "date they got it", required=False)
        if delivered and delivered < sent_on:
            raise BadParam("the day they got it cannot be before the day you sent it")
        if sent_on > add_days(day, 1):
            raise BadParam("the date sent cannot be in the future")
        if delivered and delivered > add_days(day, 1):
            raise BadParam("the day they got it cannot be in the future")
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._need_request(rid)
            if row["status"] not in (ST_DRAFT, ST_REQUESTED, ST_PARTIAL):
                raise Conflict("this request is closed; reopen it to change its dates")
            due = due_date(row["kind"], sent_on, delivered or None, bool(row["extended"]))
            first = row["status"] == ST_DRAFT
            self._save_request(row, status=ST_REQUESTED if first else row["status"],
                               sent_on=sent_on, sent_how=how,
                               delivered_on=delivered or None, due_on=due)
            words = letters_mod.SENT_HOW_WORDS.get(how, "").strip()
            self._log("sent", ("Marked as sent" if first else "Sent date corrected")
                      + f": {gaps_mod.long_date(sent_on)}" + (f", {words}" if words else "")
                      + f". Answer due by {gaps_mod.long_date(due)}.", day, request_id=rid)
        return self.get_request(rid, today=day)

    def extend(self, rid: str, body: dict, *, day: str) -> dict:
        """The holder said in writing that it needs more time: the one
        permitted extension (30 more days). {extended: false} takes it back."""
        body = body if isinstance(body, dict) else {}
        want = body.get("extended", True)
        if not isinstance(want, bool):
            raise BadParam("extended must be true or false")
        noted = check_date(body.get("noted_on") or day, "date of their notice")
        note = _text(body.get("note"), "note", NOTE_MAX)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._need_request(rid)
            if row["status"] not in OPEN_STATUSES:
                raise Conflict("only a request that is waiting for an answer can be extended")
            if want and row["extended"]:
                raise Conflict("the rule allows only one extension, and it is already counted")
            if not want and not row["extended"]:
                raise Conflict("no extension is counted on this request")
            if want:
                check_story_day(noted, "the date of their notice", today=day,
                                sent_on=row["sent_on"])
            detail = self._detail(row)
            detail["extension"] = {"noted_on": noted, "note": note} if want else None
            due = due_date(row["kind"], row["sent_on"], row["delivered_on"], want)
            self._save_request(row, detail=detail, extended=1 if want else 0, due_on=due)
            self._log("extension",
                      (f"Extension counted (their notice: {gaps_mod.long_date(noted)}). "
                       if want else "Extension removed. ")
                      + f"Answer now due by {gaps_mod.long_date(due)}."
                      + (f" {note}" if want and note else ""), day, request_id=rid)
        return self.get_request(rid, today=day)

    def _settle(self, row, *, day: str, why: str) -> str:
        """Status from the records marked received (inside the transaction)."""
        # as COUNT(*), SUM(received) and MAX(received_on) gave them; the day a
        # record was received is sealed, so the latest is found after opening
        items = self._item_rows_of(row["id"])
        n, r = len(items), sum(1 for i in items if i["received"])
        last = max((i["received_on"] for i in items if i["received_on"]), default=None)
        if n and r == n:
            new, closed = ST_RECEIVED, last or day
        elif r:
            new, closed = ST_PARTIAL, None
        elif row["status"] in (ST_PARTIAL, ST_RECEIVED):
            new, closed = ST_REQUESTED, None
        else:
            new, closed = row["status"], row["closed_on"]
        if new != row["status"]:
            self._save_request(row, status=new, closed_on=closed)
            self._log("status", f"Status: {STATUS_WORDS[row['status']]} to "
                                f"{STATUS_WORDS[new]} ({why}).", day, request_id=row["id"])
        return new

    def receive_item(self, rid: str, item_id: str, body: dict, *, day: str) -> dict:
        """One record arrived (or, with {received: false}, did not after all).
        `link` points at the document or study the person uploaded."""
        body = body if isinstance(body, dict) else {}
        want = body.get("received", True)
        if not isinstance(want, bool):
            raise BadParam("received must be true or false")
        on = check_date(body.get("received_on") or day, "date received")
        link = check_link(body.get("link"))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._need_request(rid)
            if row["status"] == ST_DRAFT:
                raise Conflict("mark the letter as sent first")
            irow = self._item_row(check_id(item_id, "item id"))
            if irow is None or irow["request_id"] != rid:
                raise NotFound("no such record on this request")
            if want:
                check_story_day(on, "the day it arrived", today=day, sent_on=row["sent_on"])
            item = self._decrypt_item(irow)
            detail = self._item_detail(item)
            detail["link"] = link if want else None
            self.con.execute(
                "UPDATE advocacy_items SET received=?, detail_enc=?,"
                " updated=? WHERE id=? AND user_id=?",
                (1 if want else 0,
                 self.ukey.seal_json(detail, self._aad_item(item_id)),
                 db_mod.now_iso(), item_id, self.uid))
            self._set_item_facts(irow, received_on=on if want else None)
            self._log("received",
                      (f"Received {gaps_mod.long_date(on)}: {item['what']}"
                       + (f" (linked to {link['label'] or link['card']})" if link else "")
                       if want else f"No longer marked received: {item['what']}"),
                      day, request_id=rid)
            self._settle(row, day=day, why="records received" if want else "a record unmarked")
        return self.get_request(rid, today=day)

    def set_status(self, rid: str, body: dict, *, day: str) -> dict:
        """Requested -> Received / Partial / Refused, or back to Requested."""
        body = body if isinstance(body, dict) else {}
        status = body.get("status")
        if status not in (ST_REQUESTED, ST_PARTIAL, ST_RECEIVED, ST_REFUSED):
            raise BadParam("status must be requested, partial, received or refused")
        on = check_date(body.get("on") or day, "date")
        note = _text(body.get("note"), "note", NOTE_MAX)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._need_request(rid)
            if row["status"] == ST_DRAFT:
                raise Conflict("mark the letter as sent first")
            if status == row["status"]:
                raise Conflict("the request already has that status")
            check_story_day(on, "the date", today=day, sent_on=row["sent_on"])
            detail = self._detail(row)
            closed = None
            if status == ST_RECEIVED:
                # every record on it is received; one with no day yet gets
                # this one (as received_on=COALESCE(received_on, ?) did)
                self.con.execute(
                    "UPDATE advocacy_items SET received=1, updated=?"
                    " WHERE request_id=? AND user_id=?", (db_mod.now_iso(), rid, self.uid))
                for irow in self._item_rows_of(rid):
                    if irow["received_on"] is None:
                        self._set_item_facts(irow, received_on=on)
                closed = on
            elif status == ST_REFUSED:
                detail["refusal"] = {"on": on, "note": note}
                closed = on
            elif status == ST_REQUESTED:
                counts = self.con.execute(
                    "SELECT COUNT(*) AS n, COALESCE(SUM(received),0) AS r FROM advocacy_items"
                    " WHERE request_id=? AND user_id=?", (rid, self.uid)).fetchone()
                if counts["r"]:
                    raise Conflict("some records on this request are marked received; "
                                   "unmark them, or use Partial")
            if status != ST_REFUSED:
                detail["refusal"] = None
            self._save_request(row, status=status, detail=detail, closed_on=closed)
            self._log("status", f"Status: {STATUS_WORDS[row['status']]} to "
                                f"{STATUS_WORDS[status]} ({gaps_mod.long_date(on)})."
                      + (f" {note}" if note else ""), day, request_id=rid)
        return self.get_request(rid, today=day)

    def add_note(self, rid: str, body: dict, *, day: str) -> dict:
        """A dated note on a request ("spoke to the records office")."""
        body = body if isinstance(body, dict) else {}
        text = _text(body.get("text"), "note", NOTE_MAX, required=True)
        on = check_date(body.get("on") or day, "date")
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self._need_request(rid)
            self.con.execute(
                "UPDATE advocacy_requests SET updated=? WHERE id=? AND user_id=?",
                (db_mod.now_iso(), rid, self.uid))
            self._log("note", text[:600], on, request_id=rid)
        return self.get_request(rid, today=day)

    # ---- letters
    def _decrypt_letter(self, row, *, text: bool = True) -> dict:
        out = {"id": row["id"], "request_id": row["request_id"], "kind": row["kind"],
               "title": letters_mod.TITLES.get(row["kind"], "Letter"),
               "letter_date": row["letter_date"], "created": row["created"],
               "updated": row["updated"]}
        if text:
            out["text"] = self.ukey.open_json(
                row["body_enc"], self._aad_letter(row["id"], row["request_id"])).get("text", "")
        return out

    def _letter_row(self, lid: str):
        return self._opened("letters", self.con.execute(
            "SELECT * FROM advocacy_letters WHERE id=? AND user_id=?",
            (lid, self.uid)).fetchone())

    def get_letter(self, lid: str) -> dict:
        row = self._letter_row(lid)
        if row is None:
            raise NotFound("no such letter")
        return self._decrypt_letter(row)

    def add_letter(self, rid: str, kind: str, text: str, *, day: str) -> dict:
        """Keep one generated letter with its request."""
        text = check_letter_text(text)
        lid = _new_id()
        now = db_mod.now_iso()
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._need_request(rid)
            kind = check_letter_kind(kind, row["kind"])
            n = self.con.execute(
                "SELECT COUNT(*) AS n FROM advocacy_letters WHERE request_id=? AND user_id=?",
                (rid, self.uid)).fetchone()["n"]
            if n >= LETTERS_PER_REQUEST:
                raise BadParam(f"at most {LETTERS_PER_REQUEST} letters on one request")
            self.con.execute(
                "INSERT INTO advocacy_letters(id, user_id, request_id, kind, letter_date,"
                " body_enc, facts_enc, created, updated) VALUES(?,?,?,?,'',?,?,?,?)",
                (lid, self.uid, rid, kind,
                 self.ukey.seal_json({"text": text}, self._aad_letter(lid, rid)),
                 self._seal("letters", lid, {"letter_date": day}), now, now))
            self._log("letter", f"Letter written: {letters_mod.TITLES[kind]}", day,
                      request_id=rid)
        return self.get_letter(lid)

    def update_letter(self, lid: str, text: str, *, day: str) -> dict:
        """The person's own edits to a letter's text."""
        text = check_letter_text(text)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._letter_row(lid)
            if row is None:
                raise NotFound("no such letter")
            self.con.execute(
                "UPDATE advocacy_letters SET body_enc=?, updated=? WHERE id=? AND user_id=?",
                (self.ukey.seal_json({"text": text}, self._aad_letter(lid, row["request_id"])),
                 db_mod.now_iso(), lid, self.uid))
            self._log("letter_edited", f"Letter edited: {letters_mod.TITLES.get(row['kind'], 'Letter')}",
                      day, request_id=row["request_id"])
        return self.get_letter(lid)

    def last_letter_day(self, rid: str, kind: str) -> str:
        # as MAX(letter_date) gave it; the dates are sealed, so they are opened
        rows = self.con.execute(
            "SELECT * FROM advocacy_letters"
            " WHERE request_id=? AND user_id=? AND kind=?", (rid, self.uid, kind)).fetchall()
        return max((self._opened("letters", r)["letter_date"] or "" for r in rows), default="")

    # ---- numbers for the page head and the home tile
    def summary(self, today: str) -> dict:
        # soonest due first, as ORDER BY COALESCE(due_on,'9999') ASC, id ASC
        # LIMIT did; the due day is sealed, so the rows are opened first
        rows = atrest.ordered(
            [self._opened("requests", r) for r in self.con.execute(
                "SELECT * FROM advocacy_requests WHERE user_id=?", (self.uid,)).fetchall()],
            (lambda r: r["due_on"] if r["due_on"] is not None else "9999", "asc"),
            (lambda r: r["id"], "asc"))[:LIST_CAP]
        out = {"drafts": 0, "waiting": 0, "overdue": 0, "received": 0, "refused": 0,
               "partial": 0, "requests": len(rows), "next_due": None, "most_overdue": None,
               "due_soon": 0, "as_of": db_mod.now_iso()}
        for r in rows:
            st = r["status"]
            if st == ST_DRAFT:
                out["drafts"] += 1
            elif st == ST_RECEIVED:
                out["received"] += 1
            elif st == ST_REFUSED:
                out["refused"] += 1
            if st == ST_PARTIAL:
                out["partial"] += 1
            if st not in OPEN_STATUSES:
                continue
            left = days_left(r["due_on"] or "", today)
            holder = (self._detail(r).get("holder") or {}).get("name", "")
            entry = {"id": r["id"], "due_on": r["due_on"] or "", "holder": holder,
                     "days_left": left, "kind": r["kind"]}
            if left is not None and left < 0:
                out["overdue"] += 1
                if out["most_overdue"] is None:
                    out["most_overdue"] = entry
            else:
                out["waiting"] += 1
                if out["next_due"] is None and left is not None:
                    out["next_due"] = entry
                if left is not None and left <= DUE_SOON_DAYS:
                    out["due_soon"] += 1
        return out


STATUS_WORDS = {ST_DRAFT: "Not sent", ST_REQUESTED: "Requested", ST_PARTIAL: "Partial",
                ST_RECEIVED: "Received", ST_REFUSED: "Refused"}


# ------------------------------------------------------- timeline wording
def timeline_entries(request: dict) -> list[dict]:
    """The timeline entries a request stands for right now: the day it was
    sent, the day an answer is due (a follow-up, while it is waiting), and how
    it ended. Titles only; the caller writes them."""
    holder = (request.get("holder") or {}).get("name") or "the holder"
    amend = request.get("kind") == "amendment"
    out = []
    if request.get("sent_on"):
        out.append({"kind": "requested", "occurred_at": request["sent_on"],
                    "title": (f"Correction request sent to {holder}" if amend
                              else f"Records request sent to {holder}")})
    if request.get("status") in OPEN_STATUSES and request.get("due_on"):
        days = RESPONSE_DAYS[request["kind"]] + (EXTENSION_DAYS if request.get("extended") else 0)
        out.append({"kind": "followup", "occurred_at": request["due_on"],
                    "title": (f"Answer due from {holder} on your correction request" if amend
                              else f"Records due from {holder}") + f" ({days}-day limit)"})
    if request.get("status") == ST_RECEIVED and request.get("closed_on"):
        out.append({"kind": "received", "occurred_at": request["closed_on"],
                    "title": (f"Correction accepted by {holder}" if amend
                              else f"Records received from {holder}")})
    if request.get("status") == ST_REFUSED and request.get("closed_on"):
        out.append({"kind": "refused", "occurred_at": request["closed_on"],
                    "title": (f"Correction denied by {holder}" if amend
                              else f"Records request refused by {holder}")})
    for e in out:
        e["title"] = e["title"][:TITLE_MAX]
    return out


# ------------------------------------------------------------ letter context
def letter_context(request: dict, sender: dict, *, today: str, second_on: str = "",
                   disagree: str = "") -> dict:
    """What the fixed templates need, from one request."""
    lines = [i["line"] or i["what"] for i in request.get("items") or [] if not i["received"]]
    if not lines:
        lines = [i["line"] or i["what"] for i in request.get("items") or []]
    return {
        "today": today,
        "sender": {f: (sender or {}).get(f, "") for f in PROFILE_FIELDS},
        "holder": request.get("holder") or {},
        "lines": lines,
        "delivery": request.get("delivery") or "email",
        "amendment": request.get("amendment") or {},
        "disagree": disagree,
        "request": {
            "kind": request.get("kind"), "status": request.get("status"),
            "sent_on": request.get("sent_on"), "sent_how": request.get("sent_how"),
            "extended": request.get("extended"), "due_on": request.get("due_on"),
            "closed_on": request.get("closed_on"), "second_on": second_on,
            "extension_noted_on": (request.get("extension") or {}).get("noted_on", ""),
        },
    }


# --------------------------------------------------------- export builders
def _deterministic(obj) -> bytes:
    return json.dumps(obj, indent=2, ensure_ascii=True, sort_keys=True).encode("utf-8")


def build_requests_json(requests: list[dict]) -> bytes:
    out = []
    for r in requests:
        out.append({
            "id": r["id"], "kind": r["kind"], "status": r["status"],
            "holder": r["holder"], "delivery": r["delivery"],
            "sent_on": r["sent_on"] or None, "sent_how": r["sent_how"] or None,
            "delivered_on": r["delivered_on"] or None, "extended": r["extended"],
            "extension": r.get("extension"), "due_on": r["due_on"] or None,
            "closed_on": r["closed_on"] or None, "refusal": r.get("refusal"),
            "amendment": r.get("amendment"),
            "records": [{"what": i["what"], "date": i["date"] or None,
                         "received": i["received"], "received_on": i["received_on"] or None,
                         "link": i.get("link")} for i in r["items"]],
            "letters": [{"kind": lt["kind"], "letter_date": lt["letter_date"]}
                        for lt in r["letters"]],
            "history": [{"day": e["day"], "kind": e["kind"], "text": e["text"]}
                        for e in reversed(r.get("history") or [])],
            "created": r["created"], "updated": r["updated"],
        })
    return _deterministic(out)


def build_gaps_json(items: list[dict]) -> bytes:
    return _deterministic([
        {"what": i["what"], "holder": i["holder"], "date": i["date"] or None,
         "kind": i["kind"], "origin": i["origin"], "state": i["state"],
         "received": i["received"], "received_on": i["received_on"] or None,
         "why": i["why"], "note": i["note"], "link": i.get("link"),
         "request_id": i["request_id"]} for i in items])


def build_history_txt(entries: list[dict]) -> bytes:
    lines = ["BALM Advocacy: history (decrypted for export)", ""]
    for e in reversed(entries):
        lines.append(f"{e['day']}  {e['text']}")
    if not entries:
        lines.append("(nothing yet)")
    return ("\n".join(lines) + "\n").encode("utf-8")


def build_profile_json(profile: dict) -> bytes:
    return _deterministic({f: profile.get(f, "") for f in PROFILE_FIELDS})


def letter_filename(request_id: str, n: int, kind: str, ext: str = "txt") -> str:
    return f"letters/{request_id}-{n:02d}-{kind}.{ext}"


MIGRATIONS: list[tuple[int, str]] = [
    (1, """
     CREATE TABLE advocacy_profile(
       user_id TEXT PRIMARY KEY,
       detail_enc BLOB NOT NULL,
       updated TEXT NOT NULL)"""),
    (2, """
     CREATE TABLE advocacy_requests(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       kind TEXT NOT NULL,
       status TEXT NOT NULL,
       sent_on TEXT,
       sent_how TEXT,
       delivered_on TEXT,
       extended INTEGER NOT NULL DEFAULT 0,
       due_on TEXT,
       closed_on TEXT,
       detail_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL,
       CHECK (kind IN ('access','amendment')),
       CHECK (status IN ('draft','requested','partial','received','refused')))"""),
    (3, """
     CREATE INDEX advocacy_requests_by_user
       ON advocacy_requests(user_id, status, due_on)"""),
    (4, """
     CREATE TABLE advocacy_items(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       origin TEXT NOT NULL,
       gap_key TEXT NOT NULL,
       kind TEXT NOT NULL,
       record_date TEXT,
       state TEXT NOT NULL DEFAULT 'open',
       request_id TEXT REFERENCES advocacy_requests(id) ON DELETE SET NULL,
       received INTEGER NOT NULL DEFAULT 0,
       received_on TEXT,
       detail_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL,
       UNIQUE(user_id, gap_key),
       CHECK (origin IN ('auto','manual')),
       CHECK (state IN ('open','dismissed')))"""),
    (5, """
     CREATE INDEX advocacy_items_by_request
       ON advocacy_items(user_id, request_id)"""),
    (6, """
     CREATE TABLE advocacy_letters(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       request_id TEXT NOT NULL REFERENCES advocacy_requests(id) ON DELETE CASCADE,
       kind TEXT NOT NULL,
       letter_date TEXT NOT NULL,
       body_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL)"""),
    (7, """
     CREATE INDEX advocacy_letters_by_request
       ON advocacy_letters(user_id, request_id, created)"""),
    (8, """
     CREATE TABLE advocacy_log(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       request_id TEXT,
       kind TEXT NOT NULL,
       day TEXT NOT NULL,
       detail_enc BLOB NOT NULL,
       created TEXT NOT NULL)"""),
    (9, """
     CREATE INDEX advocacy_log_by_user
       ON advocacy_log(user_id, created)"""),
    # Security review H5 (2026-11-10): the dates, a gap's kind and its key
    # are sealed (facts_enc), with a keyed tag for the key whose unique index
    # keeps one row per gap. The plain columns stay and hold nothing (gap_key
    # holds the row's own id); the triggers refuse anything else, or a row
    # without the sealed values. Rows from before are converted at start-up
    # (migrate_at_rest).
    (10, atrest.secrets_sql("advocacy")),
    (11, """
     ALTER TABLE advocacy_requests ADD COLUMN facts_enc BLOB;
     ALTER TABLE advocacy_items ADD COLUMN facts_enc BLOB;
     ALTER TABLE advocacy_items ADD COLUMN gap_tag BLOB;
     ALTER TABLE advocacy_letters ADD COLUMN facts_enc BLOB;
     ALTER TABLE advocacy_log ADD COLUMN facts_enc BLOB;
     CREATE UNIQUE INDEX advocacy_items_by_tag ON advocacy_items(user_id, gap_tag);
     """),
    (12, """
     CREATE TRIGGER advocacy_sealed_requests_insert BEFORE INSERT ON advocacy_requests
     WHEN NEW.facts_enc IS NULL OR NEW.sent_on IS NOT NULL OR NEW.delivered_on IS NOT NULL
       OR NEW.due_on IS NOT NULL OR NEW.closed_on IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'advocacy_sealed_required'); END;
     CREATE TRIGGER advocacy_sealed_requests_update BEFORE UPDATE ON advocacy_requests
     WHEN NEW.facts_enc IS NULL OR NEW.sent_on IS NOT NULL OR NEW.delivered_on IS NOT NULL
       OR NEW.due_on IS NOT NULL OR NEW.closed_on IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'advocacy_sealed_required'); END;
     CREATE TRIGGER advocacy_sealed_items_insert BEFORE INSERT ON advocacy_items
     WHEN NEW.facts_enc IS NULL OR NEW.gap_tag IS NULL OR NEW.gap_key<>NEW.id OR NEW.kind<>''
       OR NEW.record_date IS NOT NULL OR NEW.received_on IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'advocacy_sealed_required'); END;
     CREATE TRIGGER advocacy_sealed_items_update BEFORE UPDATE ON advocacy_items
     WHEN NEW.facts_enc IS NULL OR NEW.gap_tag IS NULL OR NEW.gap_key<>NEW.id OR NEW.kind<>''
       OR NEW.record_date IS NOT NULL OR NEW.received_on IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'advocacy_sealed_required'); END;
     CREATE TRIGGER advocacy_sealed_letters_insert BEFORE INSERT ON advocacy_letters
     WHEN NEW.facts_enc IS NULL OR NEW.letter_date<>''
     BEGIN SELECT RAISE(ABORT, 'advocacy_sealed_required'); END;
     CREATE TRIGGER advocacy_sealed_letters_update BEFORE UPDATE ON advocacy_letters
     WHEN NEW.facts_enc IS NULL OR NEW.letter_date<>''
     BEGIN SELECT RAISE(ABORT, 'advocacy_sealed_required'); END;
     CREATE TRIGGER advocacy_sealed_log_insert BEFORE INSERT ON advocacy_log
     WHEN NEW.facts_enc IS NULL OR NEW.day<>''
     BEGIN SELECT RAISE(ABORT, 'advocacy_sealed_required'); END;
     CREATE TRIGGER advocacy_sealed_log_update BEFORE UPDATE ON advocacy_log
     WHEN NEW.facts_enc IS NULL OR NEW.day<>''
     BEGIN SELECT RAISE(ABORT, 'advocacy_sealed_required'); END;
     """),
]


# ------------------------------------------------- start-up backfill (H5)
def _convert_request(con, row, ukey) -> None:
    con.execute(
        "UPDATE advocacy_requests SET facts_enc=?, sent_on=NULL, delivered_on=NULL,"
        " due_on=NULL, closed_on=NULL WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "advocacy", "requests", row["user_id"], row["id"],
                     {k: row[k] for k in ("sent_on", "delivered_on", "due_on", "closed_on")}),
         row["id"], row["user_id"]))


def _convert_item(con, row, ukey) -> None:
    uid = row["user_id"]
    key = atrest.index_key(con, ukey, uid, "advocacy", active_only=False)
    con.execute(
        "UPDATE advocacy_items SET facts_enc=?, gap_tag=?, gap_key=id, kind='',"
        " record_date=NULL, received_on=NULL WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "advocacy", "items", uid, row["id"],
                     {k: row[k] for k in ("gap_key", "kind", "record_date", "received_on")}),
         atrest.tag(key, "gap_key", row["gap_key"]), row["id"], uid))


def _convert_letter(con, row, ukey) -> None:
    con.execute(
        "UPDATE advocacy_letters SET facts_enc=?, letter_date='' WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "advocacy", "letters", row["user_id"], row["id"],
                     {"letter_date": row["letter_date"]}), row["id"], row["user_id"]))


def _convert_log(con, row, ukey) -> None:
    con.execute(
        "UPDATE advocacy_log SET facts_enc=?, day='' WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "advocacy", "log", row["user_id"], row["id"],
                     {"day": row["day"]}), row["id"], row["user_id"]))


AT_REST_STEPS = (
    atrest.Step("advocacy_requests", "facts_enc IS NULL", _convert_request),
    atrest.Step("advocacy_items", "facts_enc IS NULL", _convert_item),
    atrest.Step("advocacy_letters", "facts_enc IS NULL", _convert_letter),
    atrest.Step("advocacy_log", "facts_enc IS NULL", _convert_log),
)


def migrate_at_rest() -> int:
    """Lane start-up hook: seal what rows written before version 11 hold in
    plain columns. Returns how many rows were converted (0 on later starts)."""
    return atrest.backfill("advocacy", AT_REST_STEPS)
