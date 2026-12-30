"""balm.lanes.meds.engine — Medications card (CONTRACT §8, ERRATA E11).

Pure library: input validators, the encrypted medications store and the
day-bucketed adherence store. No Starlette, no network, no clock reads finer
than a day. (The interaction check lives in interactions.py.)

Privacy model: only bookkeeping is plaintext (ids, user_id, the active flag,
the days a row was created and last changed); every readable field — name,
RxNorm code, dose, route, schedule, prescriber link and adherence notes —
lives in an AES-GCM JSON blob sealed with the owner's UDK and an AAD binding
row id + user id. The days a medicine was started and stopped, and the day of
each "taken" mark, are sealed too (security review H5, 2026-11-10): `days_enc`
on meds_list, `day_enc` on meds_adherence. A start day is stored only when the
person gave one; otherwise it is None ("not known") in days_enc and in every
answer, and nothing here fills one in. The old plain columns stay in the
schema and never hold a day again (the database refuses it). Ownership is
enforced in every WHERE clause: another member's row is a miss (NotFound),
never a 403 (CONTRACT §3 convention).

Adherence posture: meds_adherence stores ONE row per (user, med, day) — the
row IS the "taken" mark. The day is found again, and a second mark for the
same day refused, by a keyed tag (`day_tag`, balm.lanes.atrest: it shows that
two marks of one person fall on the same day, never which day). No column in
any meds_* table holds a timestamp finer than a calendar day.

No interaction fact lives in this lane: the interaction check
(interactions.py) reports only what looked-up sources say.
"""
from __future__ import annotations

import csv
import io
import json
import re
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone

from balm.core import db as db_mod
from balm.core.crypto import require_active_user
from balm.lanes import atrest

# --------------------------------------------------------------- constants
NAME_MAX = 200
DOSE_MAX = 100
SCHEDULE_MAX = 200
NOTES_MAX = 20000
PRESCRIBER_MAX = 64
LIST_CAP = 2000
DAY_MIN, DAY_MAX = "1900-01-01", "2100-12-31"
CHECKIN_SLACK_DAYS = 1  # UTC day vs local day tolerance for future check-ins

# RxNorm RxCUI shape: 1..8 digits (shape-validated only, never looked up).
RXCUI_RE = re.compile(r"^[0-9]{1,8}$")
DAY_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
PRESCRIBER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}$")

ROUTES = (  # administration routes (free-text "other" is explicit)
    "oral", "sublingual", "topical", "transdermal", "inhaled", "nasal",
    "ophthalmic", "otic", "rectal", "vaginal", "subcutaneous",
    "intramuscular", "intravenous", "other",
)


class BadParam(ValueError):
    """Input rejected before any storage call (-> 400)."""


class NotFound(Exception):
    """Row miss: unknown id OR another member's row (-> 404, never 403)."""


# -------------------------------------------------------------- day helpers
def today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _valid_day(d: str) -> bool:
    try:
        date.fromisoformat(d)
    except ValueError:
        return False
    return True


def check_day(v, *, field: str = "day") -> str:
    if not isinstance(v, str):
        raise BadParam(f"{field} must be a YYYY-MM-DD string")
    d = v.strip()
    if not DAY_RE.fullmatch(d):
        raise BadParam(f"{field} must be a YYYY-MM-DD string")
    if not _valid_day(d):
        raise BadParam(f"{field} is not a real calendar date")
    if not (DAY_MIN <= d <= DAY_MAX):
        raise BadParam(f"{field} must be within 1900..2100")
    return d


def check_day_range(from_day, to_day) -> tuple[str, str]:
    a = check_day(from_day, field="from") if from_day not in (None, "") \
        else (date.today() - timedelta(days=29)).isoformat()
    b = check_day(to_day, field="to") if to_day not in (None, "") \
        else today_utc()
    if a > b:
        raise BadParam("from must be <= to")
    span = (date.fromisoformat(b) - date.fromisoformat(a)).days
    if span > 366 * 5:
        raise BadParam("range too wide (max ~5 years)")
    return a, b


def check_checkin_day(v) -> str:
    """Check-in day: real calendar day, not in the future beyond UTC slack."""
    d = check_day(v, field="day")
    limit = (date.fromisoformat(today_utc())
             + timedelta(days=CHECKIN_SLACK_DAYS)).isoformat()
    if d > limit:
        raise BadParam("check-in day is in the future")
    return d


# --------------------------------------------------------- field validators
def check_name(v) -> str:
    if not isinstance(v, str):
        raise BadParam("name must be a string")
    n = v.strip()
    if not (1 <= len(n) <= NAME_MAX):
        raise BadParam(f"name must be 1..{NAME_MAX} chars")
    return n


def check_code(v) -> str:
    """RxNorm code, SHAPE-validated only (no lookup, no invented facts)."""
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("code must be a string")
    c = v.strip()
    if c == "":
        return ""
    if not RXCUI_RE.fullmatch(c):
        raise BadParam("code must be an RxNorm-shaped RxCui (1-8 digits)"
                       " or empty")
    return c


def check_dose(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("dose must be a string")
    d = v.strip()
    if len(d) > DOSE_MAX:
        raise BadParam(f"dose must be <= {DOSE_MAX} chars")
    return d


def check_route(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("route must be a string")
    r = v.strip().lower()
    if r == "":
        return ""
    if r not in ROUTES:
        raise BadParam("route must be one of: " + ", ".join(ROUTES))
    return r


def check_schedule(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("schedule must be a string")
    s = " ".join(v.split())
    if len(s) > SCHEDULE_MAX:
        raise BadParam(f"schedule must be <= {SCHEDULE_MAX} chars")
    return s


def check_prescriber(v) -> str:
    """Optional careteam entry id (charset-validated link, never resolved)."""
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("prescriber must be a string")
    p = v.strip()
    if p == "":
        return ""
    if not PRESCRIBER_RE.fullmatch(p):
        raise BadParam("prescriber id charset is [A-Za-z0-9._:/-], 1..64")
    return p


def check_notes(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("notes must be a string")
    n = v.strip()
    if len(n) > NOTES_MAX:
        raise BadParam(f"notes must be <= {NOTES_MAX} chars")
    return n


ENCRYPTED_FIELDS = ("name", "code", "dose", "route", "schedule",
                    "prescriber_id", "notes")
_FIELD_CHECKS = {
    "name": check_name, "code": check_code, "dose": check_dose,
    "route": check_route, "schedule": check_schedule,
    "prescriber_id": check_prescriber, "notes": check_notes,
}


def check_start_day(v) -> str | None:
    """The day a medicine was started, when the person gave one. None means
    it is not known: BALM never fills in a start day by itself (a medicine
    named while joining has been taken for years, not since that day)."""
    return check_day(v, field="start_day") if v not in (None, "") else None


def check_med(payload: dict) -> dict:
    """Validate a create payload -> clean encrypted-field dict + days."""
    if not isinstance(payload, dict):
        raise BadParam("body must be an object")
    clean: dict = {k: _FIELD_CHECKS[k](payload.get(k))
                   for k in ENCRYPTED_FIELDS}
    clean["start_day"] = check_start_day(payload.get("start_day"))
    end = payload.get("end_day")
    clean["end_day"] = check_day(end, field="end_day") if end not in (None, "") \
        else None
    if clean["end_day"] and clean["start_day"] \
            and clean["end_day"] < clean["start_day"]:
        raise BadParam("end_day must be >= start_day")
    return clean


def check_update(payload: dict, current: dict) -> dict:
    """Validate an update payload against the current row.

    Only present keys change; active flips are handled by the caller
    (stop/restart transitions), not here. A start_day that is present and
    empty (null or "") makes the start "not known" again: that is how a
    wrong start day is taken back.
    """
    if not isinstance(payload, dict):
        raise BadParam("body must be an object")
    if "active" in payload and not isinstance(payload["active"], bool):
        raise BadParam("active must be a boolean")
    clean: dict = {}
    for k in ENCRYPTED_FIELDS:
        if k in payload:
            clean[k] = _FIELD_CHECKS[k](payload.get(k))
    if "start_day" in payload:
        clean["start_day"] = check_start_day(payload["start_day"])
    end = payload.get("end_day")
    if "end_day" in payload:
        if end in (None, ""):
            clean["end_day"] = None
        else:
            clean["end_day"] = check_day(end, field="end_day")
    merged = {**current, **clean}
    # a last day is only held against a start day the person gave
    if merged.get("end_day") and merged.get("start_day") \
            and merged["end_day"] < merged["start_day"]:
        raise BadParam("end_day must be >= start_day")
    return clean


def is_current(med: dict, today: str) -> bool:
    """A medication being taken now: not stopped, and not a course whose
    planned last day is already behind us."""
    return bool(med["active"]) and not (
        med.get("end_day") and med["end_day"] < today)


# ------------------------------------------------------------------ store
def _new_id() -> str:
    return secrets.token_hex(8)


class Store:
    """All medication storage for ONE member (user_id binds ownership)."""

    def __init__(self, user_id: str, con, ukey):
        self.uid = user_id
        self.con = con
        self.ukey = ukey
        self._ikey: bytes | None = None

    def _aad(self, mid: str) -> str:
        return f"meds_med:{mid}:{self.uid}"

    # ---- sealed days (start_day / end_day / day columns never hold a day)
    def _seal_days(self, mid: str, start_day: str, end_day, earlier=None) -> bytes:
        days = {"start_day": start_day, "end_day": end_day}
        if earlier:  # the periods before a restart (ERRATA E41)
            days["earlier"] = [{"start_day": e.get("start_day"), "end_day": e.get("end_day")}
                               for e in earlier]
        return atrest.seal(self.ukey, "meds", "list", self.uid, mid, days)

    def _days(self, row) -> dict:
        return atrest.open_facts(self.ukey, "meds", "list", self.uid,
                                 row["id"], row["days_enc"])

    def _index_key(self) -> bytes:
        if self._ikey is None:
            self._ikey = atrest.index_key(self.con, self.ukey, self.uid, "meds")
        return self._ikey

    def _day_tag(self, day: str) -> bytes:
        return atrest.tag(self._index_key(), "adherence_day", day)

    def _mark_day(self, row) -> str:
        return atrest.open_facts(self.ukey, "meds", "adherence", self.uid,
                                 row["id"], row["day_enc"])["day"]

    # ---- meds
    def create(self, payload: dict) -> dict:
        clean = check_med(payload)
        mid = _new_id()
        today = today_utc()
        blob = self.ukey.seal_json(
            {k: clean[k] for k in ENCRYPTED_FIELDS}, self._aad(mid)
        )
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO meds_list(id, user_id, active, start_day,"
                " end_day, detail_enc, days_enc, created_day, updated_day)"
                " VALUES(?,?,1,'',NULL,?,?,?,?)",
                (mid, self.uid, blob,
                 self._seal_days(mid, clean["start_day"], clean["end_day"]),
                 today, today),
            )
        return self.get(mid)

    def _decrypt(self, row) -> dict:
        obj = self.ukey.open_json(row["detail_enc"], self._aad(row["id"]))
        days = self._days(row)
        return {
            "id": row["id"],
            "name": obj.get("name", ""),
            "code": obj.get("code", ""),
            "dose": obj.get("dose", ""),
            "route": obj.get("route", ""),
            "schedule": obj.get("schedule", ""),
            "prescriber_id": obj.get("prescriber_id", ""),
            "notes": obj.get("notes", ""),
            "active": bool(row["active"]),
            "start_day": days["start_day"],
            "end_day": days["end_day"],
            "created_day": row["created_day"],
            "updated_day": row["updated_day"],
            # the periods it was taken before it was restarted, oldest first
            # (only on a medicine that was restarted after a stop)
            **({"earlier": list(days["earlier"])} if days.get("earlier") else {}),
        }

    def _row(self, med_id: str):
        return self.con.execute(
            "SELECT * FROM meds_list WHERE id=? AND user_id=?",
            (med_id, self.uid),
        ).fetchone()

    def get(self, med_id: str) -> dict:
        row = self._row(med_id)
        if row is None:
            raise NotFound("no such medication")
        return self._decrypt(row)

    def list(self, view: str = "all") -> list[dict]:
        if view not in ("active", "history", "all"):
            raise BadParam("view must be active|history|all")
        # The days are sealed, so the rows are opened and then put in the
        # order the SQL gave them when the days were plain columns:
        #   all / active   ORDER BY start_day DESC, id DESC
        #   history        ORDER BY COALESCE(end_day, updated_day) DESC, id DESC
        # A medicine whose start is not known comes after the dated ones, as
        # a NULL did: no day is made up to place it among them.
        if view == "all":
            rows = self.con.execute(
                "SELECT * FROM meds_list WHERE user_id=?", (self.uid,))
        else:
            rows = self.con.execute(
                "SELECT * FROM meds_list WHERE user_id=? AND active=?",
                (self.uid, 1 if view == "active" else 0))
        meds = [self._decrypt(r) for r in rows.fetchall()]
        if view == "history":
            first = (lambda m: m["end_day"] if m["end_day"] is not None
                     else m["updated_day"])
        else:
            first = (lambda m: m["start_day"])
        return atrest.ordered(meds, (first, "desc"),
                              (lambda m: m["id"], "desc"))[:LIST_CAP]

    def update(self, med_id: str, payload: dict, *, today: str | None = None) -> tuple[dict, str | None]:
        """Field edit. Returns (med, transition) where transition is
        None | 'stop' | 'restart' — active flips ride along in the payload.

        A restart after the stop day of a medicine with a start day is a new
        period (ERRATA E41): it starts on the restart day (`start_day` in the
        payload, else `today`, the person's day) and the period before is
        kept in `earlier`, so the gap never reads as taken. A restart on or
        before the stop day, or of a medicine whose start is not known, only
        takes the stop back, as before."""
        current = self.get(med_id)  # ownership + 404 path
        # a restart takes the stop back: a start day given with it is not held
        # against the last day it is about to clear (a restart "from" a day
        # after the stop answered 400 unless `end_day: null` came along)
        restart = (isinstance(payload, dict) and payload.get("active") is True
                   and not current["active"] and "end_day" not in payload)
        clean = check_update(payload, {**current, "end_day": None} if restart else current)
        transition = None
        new_active = current["active"]
        earlier = list(current.get("earlier") or [])
        if "active" in payload and payload["active"] is not current["active"]:
            transition = "restart" if payload["active"] else "stop"
            new_active = bool(payload["active"])
            if transition == "stop":
                end = clean.get("end_day") or current["end_day"] \
                    or today_utc()
                # a start that is not known is nothing to compare with
                start = clean.get("start_day", current["start_day"])
                if start and end < start:
                    raise BadParam("end_day must be >= start_day")
                clean["end_day"] = end
            else:
                again = clean.get("start_day") or today or today_utc()
                # only for a medicine whose start the person gave: one whose
                # start is not known has no window to read a gap into, and
                # BALM fills in no start for it (ERRATA E33 #10)
                if current["start_day"] and current["end_day"] and again > current["end_day"]:
                    earlier.append({"start_day": current["start_day"], "end_day": current["end_day"]})
                    clean["start_day"] = again
                clean["end_day"] = None
        merged = {**current, **clean}
        blob = self.ukey.seal_json(
            {k: merged[k] for k in ENCRYPTED_FIELDS}, self._aad(med_id)
        )
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE meds_list SET detail_enc=?, days_enc=?,"
                " active=?, updated_day=? WHERE id=? AND user_id=?",
                (blob,
                 self._seal_days(med_id, merged["start_day"], merged["end_day"], earlier),
                 1 if new_active else 0, today_utc(), med_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such medication")
        return self.get(med_id), transition

    def delete(self, med_id: str) -> None:
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "DELETE FROM meds_list WHERE id=? AND user_id=?",
                (med_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such medication")

    # ---- adherence (day buckets only; the row IS the taken mark)
    def checkin(self, med_id: str, day: str) -> dict:
        if self._row(med_id) is None:
            raise NotFound("no such medication")
        d = check_checkin_day(day)
        aid = _new_id()
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            # one mark per medicine and day: the unique index on
            # (user_id, med_id, day_tag) makes a second one a no-op. The old
            # `day` column cannot be dropped (it is part of the first
            # version's UNIQUE), so it holds the row's own id: never a day.
            self.con.execute(
                "INSERT OR IGNORE INTO meds_adherence(id, user_id, med_id,"
                " day, day_enc, day_tag) VALUES(?,?,?,?,?,?)",
                (aid, self.uid, med_id, aid,
                 atrest.seal(self.ukey, "meds", "adherence", self.uid, aid,
                             {"day": d}),
                 self._day_tag(d)),
            )
        return {"med_id": med_id, "day": d, "taken": True}

    def undo_checkin(self, med_id: str, day: str) -> dict:
        if self._row(med_id) is None:
            raise NotFound("no such medication")
        d = check_day(day)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "DELETE FROM meds_adherence WHERE med_id=? AND user_id=?"
                " AND day_tag=?",
                (med_id, self.uid, self._day_tag(d)),
            )
        return {"med_id": med_id, "day": d, "taken": False}

    def adherence(self, from_day=None, to_day=None,
                  med_id: str | None = None) -> list[dict]:
        a, b = check_day_range(from_day, to_day)
        return [m for m in self._marks(med_id) if a <= m["day"] <= b]

    def all_marks(self) -> list[dict]:
        """Every "taken" mark the person has stored, newest day first: what an
        export of the account carries (adherence() answers a window: the last
        30 days when none is asked for, never more than about five years)."""
        return self._marks(None)

    def _marks(self, med_id: str | None) -> list[dict]:
        sql = "SELECT id, med_id, day_enc FROM meds_adherence WHERE user_id=?"
        args: list = [self.uid]
        if med_id is not None:
            sql += " AND med_id=?"
            args.append(med_id)
        # the day of each mark is sealed: opened, then ordered as
        # ORDER BY day DESC, med_id did
        marks = [{"med_id": r["med_id"], "day": self._mark_day(r)}
                 for r in self.con.execute(sql, args).fetchall()]
        return atrest.ordered(marks, (lambda m: m["day"], "desc"),
                              (lambda m: m["med_id"], "asc"))

    # ---- aggregates (card + page head)
    def counts(self, today: str | None = None) -> dict:
        """`today` is the person's own calendar day (routes pass it from the
        request's time zone); the UTC day when nobody says."""
        meds = self.list("all")
        today = today or today_utc()
        # A course whose last day has passed is no longer being taken, even
        # though nobody pressed Stop: it counts as history, not as active.
        active = [m for m in meds if is_current(m, today)]
        stops = [m["end_day"] for m in active if m["end_day"]]
        # marks are found by the keyed tag of their day; a person with no tag
        # key has no marks, and a read does not make one
        key = atrest.index_key(self.con, self.ukey, self.uid, "meds", create=False)
        taken_today = 0 if key is None else self.con.execute(
            "SELECT COUNT(*) AS n FROM meds_adherence"
            " WHERE user_id=? AND day_tag=?",
            (self.uid, atrest.tag(key, "adherence_day", today)),
        ).fetchone()["n"]
        return {
            "active": len(active),
            "history": len(meds) - len(active),
            "next_stop": min(stops) if stops else None,
            "taken_today": taken_today,
            "with_code": sum(1 for m in active if m["code"]),
            "today": today,
        }


# --------------------------------------------------------- export builders
def _csv_safe(v: str) -> str:
    return "'" + v if v[:1] in ("=", "+", "-", "@") else v


def build_meds_json(meds: list[dict], today: str | None = None) -> bytes:
    """E1 export: decrypted meds dump (deterministic, network-free).

    With `today` (the reader's calendar day) each row also says whether it is
    `current` on that day (is_current): `active` only says Stop was not
    pressed, and a course whose planned last day has passed is history on the
    card. The cards that read this file (Ask, Imaging) go by `current`."""
    out = []
    for m in meds:
        row = {k: m.get(k) for k in
               ("id", "name", "code", "dose", "route", "schedule",
                "prescriber_id", "notes", "active", "start_day", "end_day",
                "created_day", "updated_day")}
        if today:
            row["current"] = is_current(m, today)
        if m.get("earlier"):  # the periods before a restart (ERRATA E41)
            row["earlier_periods"] = [dict(e) for e in m["earlier"]]
            # the same in one plain field, oldest first: a reader that takes a
            # row field by field and skips lists (the Swarm reviewer) would
            # otherwise see only the restart day and lose the years before it
            row["taken_earlier"] = "; ".join(
                f"{e.get('start_day') or 'start not recorded'} to {e.get('end_day') or 'end not recorded'}"
                for e in m["earlier"])
        out.append(row)
    return json.dumps(out, indent=2, ensure_ascii=True).encode("utf-8")


def build_adherence_csv(days: list[dict]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["med_id", "day", "taken"])
    for r in days:
        w.writerow([_csv_safe(r["med_id"]), _csv_safe(r["day"]), 1])
    return buf.getvalue().encode("utf-8")


# What a file for a person to read says where a start day would stand, for a
# medicine whose start the person never gave (medications.json carries null).
START_NOT_KNOWN = "start date not recorded"

# What the check-in log calls a medicine whose mark outlived it (deleting a
# medicine removes its marks, so this is not expected to be written).
NOT_LISTED = "Medicine no longer on your list"


def build_checkin_log_csv(days: list[dict], meds: list[dict]) -> bytes:
    """The check-in log as the person downloads it from the card: one row per
    "taken" mark, with the medicine's name and dose as they are now, newest
    day first and by name within a day. No internal id: a person reads it.
    (The account export's adherence.csv, build_adherence_csv, keeps med_id,
    which pairs it with medications.json.)"""
    by_id = {m["id"]: m for m in meds}
    rows = []
    for r in days:
        med = by_id.get(r["med_id"]) or {}
        rows.append((r["day"], med.get("name") or NOT_LISTED, med.get("dose") or ""))
    rows.sort(key=lambda row: (row[1].casefold(), row[2].casefold()))
    rows.sort(key=lambda row: row[0], reverse=True)       # stable: names stay in order
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["medicine", "dose", "day", "taken"])
    for day, name, dose in rows:
        w.writerow([_csv_safe(name), _csv_safe(dose), _csv_safe(day), 1])
    return buf.getvalue().encode("utf-8")


def build_notes_txt(meds: list[dict]) -> bytes:
    lines = ["BALM medications — adherence notes (decrypted for export)", ""]
    for m in meds:
        if not m["notes"]:
            continue
        lines += [f"== {m['name']} ({m['start_day'] or START_NOT_KNOWN}"
                  f"{'..' + m['end_day'] if m['end_day'] else ''})"
                  f" med {m['id']}", m["notes"], ""]
    return "\n".join(lines).encode("utf-8")


MIGRATIONS: list[tuple[int, str]] = [
    (1, """
     CREATE TABLE meds_list(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       active INTEGER NOT NULL DEFAULT 1,
       start_day TEXT NOT NULL,
       end_day TEXT,
       detail_enc BLOB NOT NULL,
       created_day TEXT NOT NULL,
       updated_day TEXT NOT NULL)"""),
    (2, """
     CREATE TABLE meds_adherence(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       med_id TEXT NOT NULL REFERENCES meds_list(id) ON DELETE CASCADE,
       day TEXT NOT NULL,
       UNIQUE(user_id, med_id, day))"""),
    (3, """
     CREATE INDEX meds_list_by_user ON meds_list(user_id, active)"""),
]

# Security review H5 (2026-11-10), versions 7 to 9 (4 to 6 are the interaction
# check's tables, interactions.py). The days a medicine was started and
# stopped are sealed in days_enc, the day of a "taken" mark in day_enc with a
# keyed tag beside it. The plain columns stay in the schema; the triggers
# refuse a write that puts a day in them or leaves the sealed column out.
# meds_adherence.day is NOT NULL and part of version 2's UNIQUE(user_id,
# med_id, day), which SQLite cannot drop in place: it holds the row's own id.
# Rows from before are converted at start-up (migrate_at_rest).
AT_REST_MIGRATIONS: list[tuple[int, str]] = [
    (7, atrest.secrets_sql("meds")),
    (8, """
     ALTER TABLE meds_list ADD COLUMN days_enc BLOB;
     ALTER TABLE meds_adherence ADD COLUMN day_enc BLOB;
     ALTER TABLE meds_adherence ADD COLUMN day_tag BLOB;
     CREATE UNIQUE INDEX meds_adherence_by_tag
       ON meds_adherence(user_id, med_id, day_tag);
     """),
    (9, """
     CREATE TRIGGER meds_sealed_list_insert BEFORE INSERT ON meds_list
     WHEN NEW.days_enc IS NULL OR NEW.start_day<>'' OR NEW.end_day IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'meds_sealed_required'); END;
     CREATE TRIGGER meds_sealed_list_update BEFORE UPDATE ON meds_list
     WHEN NEW.days_enc IS NULL OR NEW.start_day<>'' OR NEW.end_day IS NOT NULL
     BEGIN SELECT RAISE(ABORT, 'meds_sealed_required'); END;
     CREATE TRIGGER meds_sealed_adherence_insert BEFORE INSERT ON meds_adherence
     WHEN NEW.day_enc IS NULL OR NEW.day_tag IS NULL OR NEW.day<>NEW.id
     BEGIN SELECT RAISE(ABORT, 'meds_sealed_required'); END;
     CREATE TRIGGER meds_sealed_adherence_update BEFORE UPDATE ON meds_adherence
     WHEN NEW.day_enc IS NULL OR NEW.day_tag IS NULL OR NEW.day<>NEW.id
     BEGIN SELECT RAISE(ABORT, 'meds_sealed_required'); END;
     """),
]
MIGRATIONS = MIGRATIONS + AT_REST_MIGRATIONS


# ------------------------------------------------- start-up backfill (H5)
def _convert_med(con, row, ukey) -> None:
    con.execute(
        "UPDATE meds_list SET days_enc=?, start_day='', end_day=NULL"
        " WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "meds", "list", row["user_id"], row["id"],
                     {"start_day": row["start_day"], "end_day": row["end_day"]}),
         row["id"], row["user_id"]))


def _convert_mark(con, row, ukey) -> None:
    uid = row["user_id"]
    key = atrest.index_key(con, ukey, uid, "meds", active_only=False)
    con.execute(
        "UPDATE meds_adherence SET day_enc=?, day_tag=?, day=id"
        " WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "meds", "adherence", uid, row["id"], {"day": row["day"]}),
         atrest.tag(key, "adherence_day", row["day"]), row["id"], uid))


AT_REST_STEPS = (
    atrest.Step("meds_list", "days_enc IS NULL", _convert_med),
    atrest.Step("meds_adherence", "day_enc IS NULL", _convert_mark),
)


def migrate_at_rest() -> int:
    """Lane start-up hook: seal the days of rows written before version 8.
    Returns how many rows were converted (0 on every later start)."""
    return atrest.backfill("meds", AT_REST_STEPS)
