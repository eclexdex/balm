"""balm.lanes.visit.engine — Visits / encounters log (CONTRACT §8 addendum E11).

Pure library: input validators, the encrypted visits store, the summary
computations and the E1 export builders. No Starlette, no network, no clock
(every date-sensitive function takes `today` from its caller).

Privacy model: only bookkeeping is plaintext — ids, user_id, the follow-up
done flag, created/updated. Every readable field — facility, provider,
provider contact id, reason, summary, follow-up text — lives in an AES-GCM
JSON blob sealed with the owner's UDK under an AAD binding row id + user id
(+ visit id for follow-ups). The date of a visit and the due date of a
follow-up are sealed too (`facts_enc`, security review H5, 2026-11-10): the
old `visit_date` and `due` columns stay in the schema, always empty, and the
database refuses a write that fills them. Lists are ordered by those dates
after opening, which is fine at the size of one person's visits. Ownership is
enforced in every WHERE clause: another member's row is a miss (NotFound ->
404), never a 403.
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import date as _date

from balm.core import db as db_mod
from balm.core.crypto import require_active_user
from balm.lanes import atrest

# --------------------------------------------------------------- constants
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CONTACT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

YEAR_MIN, YEAR_MAX = 1900, 9999
FACILITY_MAX = 200
PROVIDER_MAX = 200
CONTACT_MAX = 64
REASON_MAX = 300
SUMMARY_MAX = 20000
FOLLOWUP_TEXT_MAX = 300
QUERY_MAX = 200
LIST_CAP = 2000        # personal visits scan ceiling
ATTACH_MAX_PER_VISIT = 20
TITLE_MAX = 120        # timeline title cap (core timeline contract)

DETAIL_FIELDS = ("facility", "provider", "provider_contact_id", "reason",
                 "summary")


class BadParam(ValueError):
    """Input rejected before any storage call (-> 400)."""


class NotFound(Exception):
    """Row miss: unknown id OR another member's row (-> 404, never 403)."""


class LimitReached(BadParam):
    """Per-visit attachment cap hit (-> 400)."""


# -------------------------------------------------------------- validators
def _text(v, field: str, cap: int, *, required: bool = False) -> str:
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise BadParam(f"{field} must be a string")
    t = v.strip()
    if required and not t:
        raise BadParam(f"{field} is required")
    if len(t) > cap:
        raise BadParam(f"{field} must be at most {cap} chars")
    return t


def check_visit_date(v) -> str:
    if not isinstance(v, str) or not DATE_RE.fullmatch(v.strip()):
        raise BadParam("visit_date must be an ISO date YYYY-MM-DD")
    d = v.strip()
    try:
        parsed = _date.fromisoformat(d)
    except ValueError:
        raise BadParam("visit_date is not a real calendar date") from None
    if not (YEAR_MIN <= parsed.year <= YEAR_MAX):
        raise BadParam(f"visit_date year must be {YEAR_MIN}..{YEAR_MAX}")
    return d


def check_due(v) -> str:
    try:
        return check_visit_date(v)
    except BadParam:
        raise BadParam("due must be an ISO date YYYY-MM-DD") from None


def check_facility(v) -> str:
    return _text(v, "facility", FACILITY_MAX)


def check_provider(v) -> str:
    return _text(v, "provider", PROVIDER_MAX)


def check_contact_id(v) -> str | None:
    if v in (None, ""):
        return None
    if not isinstance(v, str):
        raise BadParam("provider_contact_id must be a string")
    c = v.strip()
    if not CONTACT_ID_RE.fullmatch(c):
        raise BadParam("provider_contact_id charset is [A-Za-z0-9_-], <=64")
    return c


def check_reason(v) -> str:
    return _text(v, "reason", REASON_MAX)


def check_summary(v) -> str:
    return _text(v, "summary", SUMMARY_MAX)


def check_followup_text(v) -> str:
    return _text(v, "text", FOLLOWUP_TEXT_MAX, required=True)


def check_query(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("q must be a string")
    q = v.strip()
    if len(q) > QUERY_MAX:
        raise BadParam(f"q must be at most {QUERY_MAX} chars")
    return q


def check_year(v) -> str | None:
    if v in (None, ""):
        return None
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}", v.strip()):
        raise BadParam("year must be a 4-digit string")
    return v.strip()


def check_detail(meta: dict) -> dict:
    """Validate the encrypted visit detail payload (create or update)."""
    return {
        "facility": check_facility(meta.get("facility")),
        "provider": check_provider(meta.get("provider")),
        "provider_contact_id": check_contact_id(
            meta.get("provider_contact_id")),
        "reason": check_reason(meta.get("reason")),
        "summary": check_summary(meta.get("summary")),
    }


def check_done(v) -> bool:
    if not isinstance(v, bool):
        raise BadParam("done must be a boolean")
    return v


# ------------------------------------------------------------------ store
def _new_id() -> str:
    return secrets.token_hex(8)


class Store:
    """All visits storage for ONE member (user_id binds ownership)."""

    def __init__(self, user_id: str, con, ukey):
        self.uid = user_id
        self.con = con
        self.ukey = ukey

    # ---- AADs bind each row to its owner (and follow-ups to their visit)
    def _aad_visit(self, vid: str) -> str:
        return f"visit:{vid}:{self.uid}"

    def _aad_followup(self, fid: str, vid: str) -> str:
        return f"visit_followup:{fid}:{self.uid}:{vid}"

    # ---- visits
    def create(self, meta: dict) -> dict:
        visit_date = check_visit_date(meta.get("visit_date"))
        clean = check_detail(meta)
        vid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json(clean, self._aad_visit(vid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO visit_visits(id, user_id, visit_date,"
                " detail_enc, facts_enc, created, updated)"
                " VALUES(?,?,'',?,?,?,?)",
                (vid, self.uid, blob, self._seal_date(vid, visit_date),
                 now, now),
            )
        return self.get(vid)

    # ---- sealed dates (the plain visit_date / due columns stay empty)
    def _seal_date(self, vid: str, visit_date: str) -> bytes:
        return atrest.seal(self.ukey, "visit", "visits", self.uid, vid,
                           {"visit_date": visit_date})

    def _visit_date(self, row) -> str:
        return atrest.open_facts(self.ukey, "visit", "visits", self.uid,
                                 row["id"], row["facts_enc"])["visit_date"]

    def _seal_due(self, fid: str, due: str) -> bytes:
        return atrest.seal(self.ukey, "visit", "followups", self.uid, fid,
                           {"due": due})

    def _due(self, row) -> str:
        return atrest.open_facts(self.ukey, "visit", "followups", self.uid,
                                 row["id"], row["facts_enc"])["due"]

    def _decrypt_visit(self, row, *, counts: dict | None = None) -> dict:
        obj = self.ukey.open_json(row["detail_enc"],
                                  self._aad_visit(row["id"]))
        out = {
            "id": row["id"],
            "visit_date": self._visit_date(row),
            "created": row["created"],
            "updated": row["updated"],
        }
        for f in DETAIL_FIELDS:
            out[f] = obj.get(f) or ("" if f != "provider_contact_id" else None)
        if counts is not None:
            out["n_attachments"] = counts.get(("att", row["id"]), 0)
            out["n_followups"] = counts.get(("fup", row["id"]), 0)
            out["n_followups_open"] = counts.get(("fuo", row["id"]), 0)
        return out

    def _row(self, visit_id: str):
        return self.con.execute(
            "SELECT * FROM visit_visits WHERE id=? AND user_id=?",
            (visit_id, self.uid),
        ).fetchone()

    def get(self, visit_id: str) -> dict:
        row = self._row(visit_id)
        if row is None:
            raise NotFound("no such visit")
        return self._decrypt_visit(row)

    def list(self, *, q: str = "", year: str | None = None) -> list[dict]:
        """Own visits, newest visit_date first, with per-visit counts."""
        q = check_query(q)
        year = check_year(year)
        # newest visit first, as ORDER BY visit_date DESC, id DESC LIMIT did
        # when the date was a plain column: the dates are opened, then sorted
        dated = [(self._visit_date(r), r) for r in self.con.execute(
            "SELECT * FROM visit_visits WHERE user_id=?", (self.uid,))]
        dated = atrest.ordered(dated, (lambda d: d[0], "desc"),
                               (lambda d: d[1]["id"], "desc"))[:LIST_CAP]
        counts: dict = {}
        for r in self.con.execute(
            "SELECT visit_id, COUNT(*) AS n FROM visit_attachments"
            " WHERE user_id=? GROUP BY visit_id", (self.uid,)
        ):
            counts[("att", r["visit_id"])] = r["n"]
        for r in self.con.execute(
            "SELECT visit_id, COUNT(*) AS n, SUM(done=0) AS open_n"
            " FROM visit_followups WHERE user_id=? GROUP BY visit_id",
            (self.uid,),
        ):
            counts[("fup", r["visit_id"])] = r["n"]
            counts[("fuo", r["visit_id"])] = r["open_n"] or 0
        out = []
        needle = q.lower()
        for visit_date, row in dated:
            if year and not visit_date.startswith(year):
                continue
            v = self._decrypt_visit(row, counts=counts)
            if needle:
                hay = " ".join(
                    [visit_date, v["facility"], v["provider"],
                     v["reason"], v["summary"]]
                ).lower()
                if needle not in hay:
                    continue
            out.append(v)
        return out

    def update(self, visit_id: str, changes: dict) -> dict:
        current = self.get(visit_id)  # ownership + 404 path
        merged = {**current,
                  **{k: v for k, v in changes.items() if k != "visit_date"}}
        clean = check_detail(merged)
        if "visit_date" in changes:
            clean_date = check_visit_date(changes.get("visit_date"))
        else:
            clean_date = current["visit_date"]
        blob = self.ukey.seal_json(clean, self._aad_visit(visit_id))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE visit_visits SET facts_enc=?, detail_enc=?,"
                " updated=? WHERE id=? AND user_id=?",
                (self._seal_date(visit_id, clean_date), blob,
                 db_mod.now_iso(), visit_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such visit")
        return self.get(visit_id)

    def delete(self, visit_id: str) -> dict:
        """Delete the visit + its rows; RETURN the blob ids to shred.

        The caller shreds the returned blobs (crypto-shred) after the row
        delete commits, so a failed shred can never leave dangling
        attachment references — only harmless owned, still-encrypted blobs.
        """
        row = self._row(visit_id)
        if row is None:
            raise NotFound("no such visit")
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            blob_ids = [r["blob_id"] for r in self.con.execute(
                "SELECT blob_id FROM visit_attachments"
                " WHERE visit_id=? AND user_id=?", (visit_id, self.uid))]
            n_followups = self.con.execute(
                "SELECT COUNT(*) AS n FROM visit_followups"
                " WHERE visit_id=? AND user_id=?", (visit_id, self.uid)
            ).fetchone()["n"]
            cur = self.con.execute(
                "DELETE FROM visit_visits WHERE id=? AND user_id=?",
                (visit_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such visit")
        return {"id": visit_id, "blob_ids": blob_ids,
                "followups": n_followups}

    # ---- attachments (structural rows; content lives in BlobStore)
    def _visit_or_raise(self, visit_id: str) -> None:
        if self._row(visit_id) is None:
            raise NotFound("no such visit")

    def add_attachments(self, visit_id: str, blob_ids: list[str]) -> list[dict]:
        self._visit_or_raise(visit_id)
        have = self.con.execute(
            "SELECT COUNT(*) AS n FROM visit_attachments"
            " WHERE visit_id=? AND user_id=?", (visit_id, self.uid)
        ).fetchone()["n"]
        if have + len(blob_ids) > ATTACH_MAX_PER_VISIT:
            raise LimitReached(
                f"at most {ATTACH_MAX_PER_VISIT} attachments per visit")
        out = []
        now = db_mod.now_iso()
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            for blob_id in blob_ids:
                aid = _new_id()
                self.con.execute(
                    "INSERT INTO visit_attachments(id, user_id, visit_id,"
                    " blob_id, created) VALUES(?,?,?,?,?)",
                    (aid, self.uid, visit_id, blob_id, now),
                )
                out.append({"id": aid, "visit_id": visit_id,
                            "blob_id": blob_id, "created": now})
        return out

    def list_attachments(self, visit_id: str) -> list[dict]:
        self._visit_or_raise(visit_id)
        rows = self.con.execute(
            "SELECT * FROM visit_attachments WHERE visit_id=? AND user_id=?"
            " ORDER BY created ASC, id ASC", (visit_id, self.uid)
        ).fetchall()
        return [{"id": r["id"], "visit_id": r["visit_id"],
                 "blob_id": r["blob_id"], "created": r["created"]}
                for r in rows]

    def attachment_row(self, visit_id: str, att_id: str) -> dict:
        """One attachment, scoped to owner AND its visit (join safety)."""
        row = self.con.execute(
            "SELECT a.* FROM visit_attachments a"
            " JOIN visit_visits v ON v.id=a.visit_id AND v.user_id=?"
            " WHERE a.id=? AND a.visit_id=? AND a.user_id=?",
            (self.uid, att_id, visit_id, self.uid),
        ).fetchone()
        if row is None:
            raise NotFound("no such attachment")
        return {"id": row["id"], "visit_id": row["visit_id"],
                "blob_id": row["blob_id"], "created": row["created"]}

    def delete_attachment(self, visit_id: str, att_id: str) -> str:
        """Delete the row; RETURN the blob id to shred."""
        att = self.attachment_row(visit_id, att_id)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "DELETE FROM visit_attachments WHERE id=? AND user_id=?",
                (att_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such attachment")
        return att["blob_id"]

    # ---- follow-ups (text sealed; due + done structural)
    def add_followup(self, visit_id: str, text: str, due: str) -> dict:
        self._visit_or_raise(visit_id)
        clean = check_followup_text(text)
        clean_due = check_due(due)
        fid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json({"text": clean},
                                   self._aad_followup(fid, visit_id))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO visit_followups(id, user_id, visit_id, due,"
                " done, text_enc, facts_enc, created, updated)"
                " VALUES(?,?,?,'',0,?,?,?,?)",
                (fid, self.uid, visit_id, blob,
                 self._seal_due(fid, clean_due), now, now),
            )
        return {"id": fid, "visit_id": visit_id, "due": clean_due,
                "done": False, "text": clean, "created": now, "updated": now}

    def list_followups(self, visit_id: str) -> list[dict]:
        self._visit_or_raise(visit_id)
        rows = self.con.execute(
            "SELECT * FROM visit_followups WHERE visit_id=? AND user_id=?",
            (visit_id, self.uid)
        ).fetchall()
        # soonest due first, as ORDER BY due ASC, id ASC did
        return atrest.ordered([self._decrypt_followup(r) for r in rows],
                              (lambda f: f["due"], "asc"),
                              (lambda f: f["id"], "asc"))

    def _followup_row(self, fid: str):
        return self.con.execute(
            "SELECT * FROM visit_followups WHERE id=? AND user_id=?",
            (fid, self.uid),
        ).fetchone()

    def _decrypt_followup(self, row) -> dict:
        obj = self.ukey.open_json(
            row["text_enc"], self._aad_followup(row["id"], row["visit_id"]))
        return {"id": row["id"], "visit_id": row["visit_id"],
                "due": self._due(row), "done": bool(row["done"]),
                "text": obj.get("text", ""), "created": row["created"],
                "updated": row["updated"]}

    def get_followup(self, fid: str) -> dict:
        row = self._followup_row(fid)
        if row is None:
            raise NotFound("no such follow-up")
        return self._decrypt_followup(row)

    def set_followup_done(self, fid: str, done: bool) -> dict:
        row = self._followup_row(fid)
        if row is None:
            raise NotFound("no such follow-up")
        clean = check_done(done)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE visit_followups SET done=?, updated=?"
                " WHERE id=? AND user_id=?",
                (1 if clean else 0, db_mod.now_iso(), fid, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such follow-up")
        return self.get_followup(fid)

    def delete_followup(self, fid: str) -> None:
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "DELETE FROM visit_followups WHERE id=? AND user_id=?",
                (fid, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such follow-up")

    # ---- aggregates
    def summary(self, today: str) -> dict:
        """Card + page-head numbers. `today` = caller's ISO date (pure)."""
        visits = self.list()
        n_att = self.con.execute(
            "SELECT COUNT(*) AS n FROM visit_attachments WHERE user_id=?",
            (self.uid,),
        ).fetchone()["n"]
        # open follow-ups, soonest due first (as ORDER BY due ASC, id ASC did)
        open_fups = atrest.ordered(
            [self._decrypt_followup(r) for r in self.con.execute(
                "SELECT * FROM visit_followups WHERE user_id=? AND done=0",
                (self.uid,))],
            (lambda f: f["due"], "asc"), (lambda f: f["id"], "asc"))
        last = next((v for v in visits if v["visit_date"] <= today), None)
        upcoming_visit = next(
            (v for v in reversed(visits) if v["visit_date"] >= today), None)
        # soonest OPEN follow-up still ahead of today
        upcoming_fup = next((f for f in open_fups if f["due"] >= today), None)
        next_up = None
        if upcoming_visit and (not upcoming_fup or
                               upcoming_visit["visit_date"] <=
                               upcoming_fup["due"]):
            next_up = {
                "kind": "visit",
                "date": upcoming_visit["visit_date"],
                "label": upcoming_visit["facility"]
                or upcoming_visit["provider"] or "visit",
            }
        elif upcoming_fup:
            next_up = {
                "kind": "followup",
                "date": upcoming_fup["due"],
                "label": upcoming_fup["text"][:60],
            }
        overdue = sum(1 for r in open_fups if r["due"] < today)
        return {
            "visits": len(visits),
            "this_year": sum(1 for v in visits
                             if v["visit_date"][:4] == today[:4]),
            "attachments": n_att,
            "followups_open": len(open_fups),
            "followups_overdue": overdue,
            "last_visit": ({"date": last["visit_date"],
                            "facility": last["facility"]} if last else None),
            "next_upcoming": next_up,
            "as_of": db_mod.now_iso(),
        }


# --------------------------------------------------------- export builders
def build_visits_json(visits: list[dict], followups: dict) -> bytes:
    """E1 export: deterministic, network-free decrypted dump."""
    out = []
    for v in visits:
        out.append({
            "id": v["id"], "visit_date": v["visit_date"],
            "facility": v["facility"], "provider": v["provider"],
            "provider_contact_id": v["provider_contact_id"],
            "reason": v["reason"], "summary": v["summary"],
            "created": v["created"], "updated": v["updated"],
            "followups": [
                {"due": f["due"], "done": f["done"], "text": f["text"]}
                for f in followups.get(v["id"], [])
            ],
        })
    return json.dumps(out, indent=2, ensure_ascii=True).encode("utf-8")


def build_followups_txt(visits: list[dict], followups: dict) -> bytes:
    by_id = {v["id"]: v for v in visits}
    lines = ["BALM visits — follow-ups (decrypted for export)",
             "Account/patient-entered follow-up log; not a verified care plan or medical advice.", ""]
    if not any(followups.values()):
        lines.append("No follow-ups recorded; this does not mean none are needed.")
    for vid, fups in followups.items():
        if not fups:
            continue
        v = by_id.get(vid)
        head = (f"{v['visit_date']} — "
                f"{v['facility'] or v['provider'] or 'facility/provider not recorded'}"
                if v else "visit details not recorded")
        lines.append(f"Visit {vid}: {head}")
        for f in fups:
            state = "done" if f["done"] else "open"
            lines.append(f"[{state}] {f['due']} {f['text']}")
        lines.append("")
    return "\n".join(lines).encode("utf-8")


def build_attachments_json(attachments: list[dict],
                           meta_by_blob: dict) -> bytes:
    out = []
    for a in attachments:
        m = meta_by_blob.get(a["blob_id"])
        out.append({
            "visit_id": a["visit_id"], "blob_id": a["blob_id"],
            "created": a["created"],
            "name": (m.name if m else None),
            "size": getattr(m, "size", None) if m else None,
            "sha256": getattr(m, "sha256", None) if m else None,
        })
    return json.dumps(out, indent=2, ensure_ascii=True).encode("utf-8")


def timeline_title(visit: dict) -> str:
    label = visit["facility"] or visit["provider"] or "Visit"
    reason = visit["reason"]
    t = f"{label}: {reason}" if reason else f"Visit at {label}"
    return t[:TITLE_MAX]


MIGRATIONS: list[tuple[int, str]] = [
    (1, """
     CREATE TABLE visit_visits(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       visit_date TEXT NOT NULL,
       detail_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL)"""),
    (2, """
     CREATE INDEX visit_visits_by_date
       ON visit_visits(user_id, visit_date DESC, id DESC)"""),
    (3, """
     CREATE TABLE visit_attachments(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       visit_id TEXT NOT NULL REFERENCES visit_visits(id) ON DELETE CASCADE,
       blob_id TEXT NOT NULL,
       created TEXT NOT NULL)"""),
    (4, """
     CREATE INDEX visit_attachments_by_visit
       ON visit_attachments(user_id, visit_id)"""),
    (5, """
     CREATE TABLE visit_followups(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       visit_id TEXT NOT NULL REFERENCES visit_visits(id) ON DELETE CASCADE,
       due TEXT NOT NULL,
       done INTEGER NOT NULL DEFAULT 0,
       text_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL)"""),
    (6, """
     CREATE INDEX visit_followups_by_due
       ON visit_followups(user_id, done, due)"""),
    # Security review H5 (2026-11-10): the date of a visit and the due date of
    # a follow-up are sealed (facts_enc). The plain columns stay, always
    # empty; the triggers refuse a write that fills them or leaves the sealed
    # column out. Rows from before are converted at start-up
    # (migrate_at_rest), which is the one UPDATE these triggers let through
    # for an old row.
    (7, """
     ALTER TABLE visit_visits ADD COLUMN facts_enc BLOB;
     ALTER TABLE visit_followups ADD COLUMN facts_enc BLOB;
     CREATE TRIGGER visit_sealed_visits_insert BEFORE INSERT ON visit_visits
     WHEN NEW.facts_enc IS NULL OR NEW.visit_date<>''
     BEGIN SELECT RAISE(ABORT, 'visit_sealed_required'); END;
     CREATE TRIGGER visit_sealed_visits_update BEFORE UPDATE ON visit_visits
     WHEN NEW.facts_enc IS NULL OR NEW.visit_date<>''
     BEGIN SELECT RAISE(ABORT, 'visit_sealed_required'); END;
     CREATE TRIGGER visit_sealed_followups_insert BEFORE INSERT ON visit_followups
     WHEN NEW.facts_enc IS NULL OR NEW.due<>''
     BEGIN SELECT RAISE(ABORT, 'visit_sealed_required'); END;
     CREATE TRIGGER visit_sealed_followups_update BEFORE UPDATE ON visit_followups
     WHEN NEW.facts_enc IS NULL OR NEW.due<>''
     BEGIN SELECT RAISE(ABORT, 'visit_sealed_required'); END;
     """),
]


# ------------------------------------------------- start-up backfill (H5)
def _convert_visit(con, row, ukey) -> None:
    con.execute(
        "UPDATE visit_visits SET facts_enc=?, visit_date='' WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "visit", "visits", row["user_id"], row["id"],
                     {"visit_date": row["visit_date"]}),
         row["id"], row["user_id"]))


def _convert_followup(con, row, ukey) -> None:
    con.execute(
        "UPDATE visit_followups SET facts_enc=?, due='' WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "visit", "followups", row["user_id"], row["id"],
                     {"due": row["due"]}),
         row["id"], row["user_id"]))


AT_REST_STEPS = (
    atrest.Step("visit_visits", "facts_enc IS NULL", _convert_visit),
    atrest.Step("visit_followups", "facts_enc IS NULL", _convert_followup),
)


def migrate_at_rest() -> int:
    """Lane start-up hook: seal the dates of rows written before version 7.
    Returns how many rows were converted (0 on every later start)."""
    return atrest.backfill("visit", AT_REST_STEPS)
