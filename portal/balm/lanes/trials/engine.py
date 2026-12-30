"""balm.lanes.trials.engine — Oncology Trials card (CONTRACT §8, ERRATA E11).

Pure library: input validators, the public-trial catalog (upsertable so a
future live source loads through the same ingest fn), the sealed personal
saved-list + case-link stores, the deterministic eligibility gist and the
export builders. No Starlette, no network, no clock reads beyond
db.now_iso() timestamps.

Privacy model (imaging-grade, per QA-LEAK's QL-2 lesson): the catalog is
PUBLIC reference data (ClinicalTrials.gov rows) and lives in plaintext;
everything personal — which trials a member saved, the note attached to a
save, and the case a trial is attached to — is an AES-GCM JSON blob sealed
with the member's UDK and an AAD binding row id + user id (+ saved id for
case links). nct_id inside a saved row is therefore sealed too (a saved
trial id is itself health information). Ownership is enforced in every
WHERE clause: another member's row is a miss (NotFound), never a 403.

Honesty rails: the catalog stores exactly the fields the source provides
(no invented trials, no invented fields); missing values stay empty; every
read path carries the catalog's as-of date; the deterministic gist derives
only from stored fields and says plainly when eligibility data is absent.
"""
from __future__ import annotations

import csv
import io
import json
import re
import secrets
import sqlite3
from datetime import date, datetime, timezone

from balm.core import db as db_mod
from balm.core.crypto import require_active_user

# ---------------------------------------------------------------- constants
NCT_RE = re.compile(r"^NCT[0-9]{8}$")
ENUM_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,31}$")
DATE_RE = re.compile(r"^[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?$")
CASE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}$")

TEXT_FIELDS = {  # catalog field -> max chars (source fields verbatim, capped)
    "title": 512,
    "status": 32,
    "phase": 32,
    "study_type": 32,
    "purpose": 32,
    "start_date": 16,
    "completion_date": 16,
    "sponsor": 256,
    "conditions": 4096,
    "keywords": 4096,
    "mesh": 4096,
    "interventions": 4096,
    "primary_outcome": 4096,
    "va_cities": 1024,
}
INT_FIELDS = {"enrollment": 100_000_000, "n_va_sites": 100_000}
RAW_JSON_MAX = 65_536

Q_MAX = 200          # free-text search length
KW_MAX = 120         # condition / intervention keyword filter length
LIST_CAP = 500       # personal saved-list scan ceiling
CATALOG_CAP = 20_000  # hard catalog ceiling (public rows)
INGEST_ROWS_MAX = 2_000
NOTE_MAX = 20_000
LABEL_MAX = 200
LIMIT_MIN, LIMIT_MAX, LIMIT_DEFAULT = 1, 100, 20
OFFSET_MAX = 10_000
FACET_TOP = 40
STALE_AFTER_DAYS = 35  # public catalog older than this is marked stale

CATALOG_FIELDS = (
    list(TEXT_FIELDS) + list(INT_FIELDS) + ["json"]
)

INFO_LINE = "Informational only — ask your oncology team"
NO_ELIGIBILITY_LINE = (
    "No eligibility criteria (age, sex, labs, prior treatment) are in this "
    "local catalog — confirm with the study team."
)


class BadParam(ValueError):
    """Input rejected before any storage call (-> 400)."""


class NotFound(Exception):
    """Row miss: unknown id OR another member's row (-> 404, never 403)."""


class Duplicate(Exception):
    """Trial already on this member's list (-> 409-ish bad request)."""


# -------------------------------------------------------------- validators
def check_nct(v) -> str:
    if not isinstance(v, str):
        raise BadParam("nct_id must be a string")
    n = v.strip().upper()
    if not NCT_RE.fullmatch(n):
        raise BadParam("nct_id must look like NCT12345678")
    return n


def check_text(v, cap: int, field: str, *, enum: bool = False,
               datelike: bool = False) -> str:
    """One source field: verbatim, trimmed, capped; missing -> ''."""
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam(f"{field} must be a string")
    t = v.strip()
    if len(t) > cap:
        t = t[:cap]
    if enum and t and not ENUM_RE.fullmatch(t):
        raise BadParam(f"{field} charset is [A-Z0-9_] (upper)")
    if datelike and t and not DATE_RE.fullmatch(t):
        raise BadParam(f"{field} must be YYYY, YYYY-MM or YYYY-MM-DD")
    return t


def check_int(v, cap: int, field: str):
    if v in (None, ""):
        return None
    if isinstance(v, bool):
        raise BadParam(f"{field} must be an integer")
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise BadParam(f"{field} must be an integer") from None
    if not (0 <= n <= cap):
        raise BadParam(f"{field} must be 0..{cap}")
    return n


def normalize_row(row: dict) -> dict:
    """Validate ONE source row into the catalog shape (no invented fields).

    Unknown keys are ignored (a future live source may carry extras); every
    known field is stored verbatim (trimmed/capped), missing -> ''/None.
    """
    if not isinstance(row, dict):
        raise BadParam("each trial must be a JSON object")
    out: dict = {}
    for f, cap in TEXT_FIELDS.items():
        enum = f in ("status", "phase", "study_type", "purpose")
        datelike = f in ("start_date", "completion_date")
        out[f] = check_text(row.get(f), cap, f, enum=enum, datelike=datelike)
    for f, cap in INT_FIELDS.items():
        out[f] = check_int(row.get(f), cap, f)
    raw = row.get("json")
    if raw is None:
        out["json"] = ""
    elif isinstance(raw, str):
        out["json"] = raw[:RAW_JSON_MAX]
    else:
        try:
            out["json"] = json.dumps(raw, ensure_ascii=True)[:RAW_JSON_MAX]
        except (TypeError, ValueError):
            raise BadParam("json field must be a string or JSON value") from None
    return out


def check_q(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("q must be a string")
    q = v.strip()
    if len(q) > Q_MAX:
        raise BadParam(f"q must be <= {Q_MAX} chars")
    return q


def check_kw(v, field: str) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam(f"{field} must be a string")
    k = v.strip()
    if len(k) > KW_MAX:
        raise BadParam(f"{field} must be <= {KW_MAX} chars")
    return k


def check_exact(v, field: str) -> str:
    """An exact-match facet value (phase/status): enum charset or empty."""
    return check_text(v, 32, field, enum=True)


def check_limit(v) -> int:
    if v in (None, ""):
        return LIMIT_DEFAULT
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise BadParam("limit must be an integer") from None
    if not (LIMIT_MIN <= n <= LIMIT_MAX):
        raise BadParam(f"limit must be {LIMIT_MIN}..{LIMIT_MAX}")
    return n


def check_offset(v) -> int:
    if v in (None, ""):
        return 0
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise BadParam("offset must be an integer") from None
    if not (0 <= n <= OFFSET_MAX):
        raise BadParam(f"offset must be 0..{OFFSET_MAX}")
    return n


def check_note(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("note must be a string")
    n = v.strip()
    if len(n) > NOTE_MAX:
        raise BadParam(f"note must be <= {NOTE_MAX} chars")
    return n


def check_case_id(v) -> str:
    if not isinstance(v, str):
        raise BadParam("case_id must be a string")
    c = v.strip()
    if not CASE_ID_RE.fullmatch(c):
        raise BadParam("case_id charset is [A-Za-z0-9._:/-], 1..64 chars")
    return c


def check_label(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("label must be a string")
    l = v.strip()
    if len(l) > LABEL_MAX:
        l = l[:LABEL_MAX]
    return l


# ------------------------------------------------------- catalog (public)
class Catalog:
    """The trials_trials public catalog for THIS server (all members read)."""

    def __init__(self, con):
        self.con = con

    def count(self) -> int:
        return self.con.execute(
            "SELECT COUNT(*) AS n FROM trials_trials").fetchone()["n"]

    def ingest(self, rows, *, source: str) -> dict:
        """Validate-then-upsert a batch of source rows through ONE code path.

        All rows are validated first (one bad row aborts the whole batch —
        no partial catalogs); then upserted in one transaction. Re-ingesting
        the same source updates fields in place (idempotent refresh).
        """
        if not isinstance(rows, list):
            raise BadParam("trials must be a JSON array")
        if len(rows) > INGEST_ROWS_MAX:
            raise BadParam(f"at most {INGEST_ROWS_MAX} rows per ingest")
        if not isinstance(source, str) or not (1 <= len(source.strip()) <= 64):
            raise BadParam("source must be 1..64 chars")
        source = source.strip()
        if self.count() + len(rows) > CATALOG_CAP:
            raise BadParam(f"catalog ceiling is {CATALOG_CAP} rows")

        cleaned: list[tuple[str, dict]] = []
        seen: set[str] = set()
        for i, row in enumerate(rows):
            try:
                norm = normalize_row(row)
                nct = check_nct(row.get("nct_id"))
            except BadParam as e:
                raise BadParam(f"row {i}: {e}") from None
            if nct in seen:
                raise BadParam(f"row {i}: duplicate nct_id {nct} in batch")
            seen.add(nct)
            cleaned.append((nct, norm))

        now = db_mod.now_iso()
        cols = ",".join(TEXT_FIELDS) + ",enrollment,n_va_sites,json"
        placeholders = ",".join("?" * (len(TEXT_FIELDS) + 3))
        with db_mod.tx(self.con):
            inserted = updated = 0
            for nct, norm in cleaned:
                exists = self.con.execute(
                    "SELECT 1 FROM trials_trials WHERE nct_id=?", (nct,)
                ).fetchone()
                vals = [norm[f] for f in TEXT_FIELDS]
                vals += [norm["enrollment"], norm["n_va_sites"], norm["json"]]
                self.con.execute(
                    f"INSERT INTO trials_trials(nct_id,{cols},created,updated)"
                    f" VALUES(?,{placeholders},?,?)"
                    f" ON CONFLICT(nct_id) DO UPDATE SET"
                    f" {','.join(f + '=excluded.' + f for f in cols.split(','))},"
                    f" updated=excluded.updated",
                    (nct, *vals, now, now),
                )
                if exists:
                    updated += 1
                else:
                    inserted += 1
            total = self.count()
            for k, v in (("source", source), ("as_of", now),
                         ("count", str(total)),
                         ("last_ingest", f"{inserted}+{updated}")):
                self.con.execute(
                    "INSERT INTO trials_meta(key,value) VALUES(?,?)"
                    " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (k, v),
                )
        return {"inserted": inserted, "updated": updated, "total": total,
                "as_of": now, "source": source}

    def meta(self) -> dict:
        rows = self.con.execute("SELECT key,value FROM trials_meta").fetchall()
        m = {r["key"]: r["value"] for r in rows}
        return {
            "source": m.get("source", ""),
            "as_of": m.get("as_of"),
            "count": self.count(),
            "loaded": bool(m.get("as_of")),
        }

    def stale(self) -> bool:
        m = self.meta()
        if not m["as_of"]:
            return False
        try:
            as_of = datetime.strptime(m["as_of"][:10], "%Y-%m-%d").date()
        except ValueError:
            return False
        return (date.today() - as_of).days > STALE_AFTER_DAYS

    def get(self, nct_id: str) -> dict | None:
        nct = check_nct(nct_id)
        row = self.con.execute(
            "SELECT * FROM trials_trials WHERE nct_id=?", (nct,)
        ).fetchone()
        return dict(row) if row else None

    def _like(self, needle: str) -> str:
        return "%" + needle.replace("\\", "\\\\").replace("%", r"\%") \
                           .replace("_", r"\_") + "%"

    def search(self, *, q: str = "", condition: str = "", phase: str = "",
               status: str = "", intervention: str = "",
               limit: int = LIMIT_DEFAULT, offset: int = 0) -> dict:
        """Filter the catalog. Substring filters are ASCII-case-insensitive
        LIKE matches over the source's own fields; empty result is honest
        (no fallback rows are invented)."""
        q, condition = check_q(q), check_kw(condition, "condition")
        intervention = check_kw(intervention, "intervention")
        phase, status = check_exact(phase, "phase"), check_exact(status, "status")
        limit, offset = check_limit(limit), check_offset(offset)

        where, params = [], []
        if q:
            where.append("(title LIKE ? ESCAPE '\\' OR conditions LIKE ? ESCAPE '\\'"
                         " OR keywords LIKE ? ESCAPE '\\' OR mesh LIKE ? ESCAPE '\\'"
                         " OR interventions LIKE ? ESCAPE '\\'"
                         " OR sponsor LIKE ? ESCAPE '\\' OR nct_id LIKE ? ESCAPE '\\')")
            lk = self._like(q)
            params += [lk] * 7
        if condition:
            where.append("conditions LIKE ? ESCAPE '\\'")
            params.append(self._like(condition))
        if intervention:
            where.append("interventions LIKE ? ESCAPE '\\'")
            params.append(self._like(intervention))
        if phase:
            where.append("phase=?")
            params.append(phase)
        if status:
            where.append("status=?")
            params.append(status)
        wsql = (" WHERE " + " AND ".join(where)) if where else ""
        total = self.con.execute(
            f"SELECT COUNT(*) AS n FROM trials_trials{wsql}", params
        ).fetchone()["n"]
        rows = self.con.execute(
            f"SELECT * FROM trials_trials{wsql}"
            f" ORDER BY (status='RECRUITING') DESC, start_date DESC, nct_id ASC"
            f" LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
        return {"trials": [dict(r) for r in rows], "total": total,
                "limit": limit, "offset": offset}

    def facets(self) -> dict:
        """Filter vocabularies FROM THE DATA (nothing invented): distinct
        phase/status values with counts + top condition tokens."""
        def grouped(field: str) -> list[dict]:
            rows = self.con.execute(
                f"SELECT {field} AS v, COUNT(*) AS n FROM trials_trials"
                f" WHERE {field}<>'' GROUP BY {field} ORDER BY n DESC, v ASC"
            ).fetchall()
            return [{"value": r["v"], "count": r["n"]} for r in rows]

        cond: dict[str, int] = {}
        for r in self.con.execute("SELECT conditions FROM trials_trials"):
            for tok in split_terms(r["conditions"]):
                cond[tok] = cond.get(tok, 0) + 1
        # E41: an option says how many trials choosing it lists. search()
        # matches a condition as a piece of the conditions text (LIKE), so
        # "breast cancer" also lists "Metastatic Breast Cancer"; each option
        # is counted that same way. One a search refuses (longer than
        # KW_MAX) is not offered.
        top = sorted(((t, n) for t, n in cond.items() if len(t) <= KW_MAX),
                     key=lambda kv: (-kv[1], kv[0]))[:FACET_TOP]
        counted = sorted(
            ((t, self.con.execute(
                "SELECT COUNT(*) AS n FROM trials_trials WHERE conditions LIKE ? ESCAPE '\\'",
                (self._like(t),)).fetchone()["n"]) for t, _ in top),
            key=lambda kv: (-kv[1], kv[0]))
        return {
            "phase": grouped("phase"),
            "status": grouped("status"),
            "study_type": grouped("study_type"),
            "conditions": [{"value": t, "count": n} for t, n in counted],
        }


def split_terms(semi: str) -> list[str]:
    """Split a ';'-joined source list into trimmed lowercase terms."""
    return [t.strip().lower() for t in (semi or "").split(";") if t.strip()]


# ------------------------------------------------------ saved list (sealed)
class SavedStore:
    """A member's saved trials. The nct_id AND note are sealed — the fact
    that someone saved a trial is itself health information."""

    def __init__(self, user_id: str, con, ukey):
        self.uid = user_id
        self.con = con
        self.ukey = ukey

    def _aad(self, sid: str) -> str:
        return f"trials_saved:{sid}:{self.uid}"

    def _decrypt(self, row) -> dict:
        obj = self.ukey.open_json(row["data_enc"], self._aad(row["id"]))
        return {"id": row["id"], "nct_id": obj.get("nct_id", ""),
                "note": obj.get("note", ""),
                "created": row["created"], "updated": row["updated"]}

    def _rows(self):
        return self.con.execute(
            "SELECT * FROM trials_saved WHERE user_id=?"
            " ORDER BY created DESC, id DESC LIMIT ?",
            (self.uid, LIST_CAP),
        ).fetchall()

    def list(self) -> list[dict]:
        return [self._decrypt(r) for r in self._rows()]

    def _row(self, sid: str):
        return self.con.execute(
            "SELECT * FROM trials_saved WHERE id=? AND user_id=?",
            (sid, self.uid),
        ).fetchone()

    def get(self, sid: str) -> dict:
        row = self._row(sid)
        if row is None:
            raise NotFound("no such saved trial")
        return self._decrypt(row)

    def find_by_nct(self, nct_id: str) -> dict | None:
        for it in self.list():
            if it["nct_id"] == nct_id:
                return it
        return None

    def save(self, nct_id: str, note: str) -> dict:
        nct = check_nct(nct_id)
        clean = check_note(note)
        sid = secrets.token_hex(8)
        now = db_mod.now_iso()
        blob = self.ukey.seal_json({"nct_id": nct, "note": clean},
                                   self._aad(sid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            # E41: the duplicate check is inside the write transaction (BEGIN
            # IMMEDIATE): two saves at once (a double click) run one after
            # the other and the second finds the first. The trial id is
            # sealed, so no unique index can do this.
            if self.find_by_nct(nct) is not None:
                raise Duplicate(nct)
            self.con.execute(
                "INSERT INTO trials_saved(id, user_id, data_enc, created,"
                " updated) VALUES(?,?,?,?,?)",
                (sid, self.uid, blob, now, now),
            )
        return self.get(sid)

    def update_note(self, sid: str, note: str) -> dict:
        current = self.get(sid)  # ownership + 404 path
        clean = check_note(note)
        blob = self.ukey.seal_json(
            {"nct_id": current["nct_id"], "note": clean}, self._aad(sid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE trials_saved SET data_enc=?, updated=?"
                " WHERE id=? AND user_id=?",
                (blob, db_mod.now_iso(), sid, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such saved trial")
        return self.get(sid)

    def delete(self, sid: str) -> dict:
        gone = self.get(sid)  # ownership + 404 path
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "DELETE FROM trials_saved WHERE id=? AND user_id=?",
                (sid, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such saved trial")
        return gone


# -------------------------------------------------- case links (sealed)
class CaseStore:
    """Saved-trial -> case attachments. case_id is a plain reference into
    whatever case system the member uses (CASE lane integration pending);
    the reference and its label are sealed."""

    def __init__(self, user_id: str, con, ukey):
        self.uid = user_id
        self.con = con
        self.ukey = ukey

    def _aad(self, lid: str, sid: str) -> str:
        return f"trials_case:{lid}:{self.uid}:{sid}"

    def _decrypt(self, row) -> dict:
        obj = self.ukey.open_json(row["data_enc"],
                                  self._aad(row["id"], row["saved_id"]))
        return {"id": row["id"], "saved_id": row["saved_id"],
                "case_id": obj.get("case_id", ""),
                "label": obj.get("label", ""), "created": row["created"]}

    def link(self, saved: SavedStore, sid: str, case_id: str,
             label: str) -> dict:
        item = saved.get(sid)  # raises NotFound for other members' rows
        cid = check_case_id(case_id)
        lab = check_label(label)
        for existing in self.list_for(sid):
            if existing["case_id"] == cid:
                raise Duplicate(f"already attached to {cid}")
        lid = secrets.token_hex(8)
        now = db_mod.now_iso()
        blob = self.ukey.seal_json({"case_id": cid, "label": lab},
                                   self._aad(lid, sid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO trials_case_links(id, user_id, saved_id,"
                " data_enc, created) VALUES(?,?,?,?,?)",
                (lid, self.uid, sid, blob, now),
            )
        return {"id": lid, "saved_id": sid, "case_id": cid, "label": lab,
                "created": now, "nct_id": item["nct_id"]}

    def list_all(self) -> list[dict]:
        rows = self.con.execute(
            "SELECT * FROM trials_case_links WHERE user_id=?"
            " ORDER BY created DESC, id DESC LIMIT ?",
            (self.uid, LIST_CAP),
        ).fetchall()
        return [self._decrypt(r) for r in rows]

    def list_for(self, sid: str) -> list[dict]:
        rows = self.con.execute(
            "SELECT * FROM trials_case_links WHERE user_id=? AND saved_id=?"
            " ORDER BY created ASC, id ASC",
            (self.uid, sid),
        ).fetchall()
        return [self._decrypt(r) for r in rows]

    def delete(self, lid: str) -> dict:
        row = self.con.execute(
            "SELECT * FROM trials_case_links WHERE id=? AND user_id=?",
            (lid, self.uid),
        ).fetchone()
        if row is None:
            raise NotFound("no such case link")
        out = self._decrypt(row)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "DELETE FROM trials_case_links WHERE id=? AND user_id=?",
                (lid, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such case link")
        return out


# ------------------------------------------------------- derived content
def trial_gist(t: dict) -> list[str]:
    """Deterministic at-a-glance lines derived ONLY from stored source
    fields (used beside the AI gist; never presents derived text as a
    source field)."""
    lines: list[str] = []
    if t.get("conditions"):
        lines.append("Conditions: " + t["conditions"])
    if t.get("interventions"):
        parts = [p.strip() for p in t["interventions"].split(";")
                 if p.strip()][:4]
        lines.append("Interventions: " + "; ".join(parts))
    bits = []
    if t.get("phase"):
        bits.append(fmt_phase(t["phase"]))
    if t.get("study_type"):
        bits.append(t["study_type"].replace("_", " ").title())
    if t.get("purpose"):
        bits.append("purpose: " + t["purpose"].replace("_", " ").lower())
    if bits:
        lines.append(" · ".join(bits))
    if t.get("enrollment") is not None:
        lines.append(f"Enrollment target: {t['enrollment']:,}")
    if t.get("n_va_sites"):
        cities = t.get("va_cities") or ""
        lines.append(f"VA sites: {t['n_va_sites']}"
                     + (f" ({cities})" if cities else ""))
    if t.get("sponsor"):
        lines.append("Sponsor: " + t["sponsor"])
    window = []
    if t.get("start_date"):
        window.append("starts " + t["start_date"])
    if t.get("completion_date"):
        window.append("estimated completion " + t["completion_date"])
    if window:
        lines.append(" ".join(x[0].upper() + x[1:] for x in window))
    lines.append(NO_ELIGIBILITY_LINE)
    return lines


def fmt_phase(p: str) -> str:
    return (p or "").replace("_", " ").title() if p else "Phase n/a"


def status_tone(status: str) -> str:
    """Badge tone for a trial status (kit tones: pass/hold/fail/run)."""
    s = (status or "").upper()
    if s == "RECRUITING":
        return "pass"
    if s in ("ACTIVE_NOT_RECRUITING", "ENROLLING_BY_INVITATION"):
        return "run"
    if s in ("SUSPENDED", "TERMINATED", "WITHDRAWN"):
        return "fail"
    return "hold"


def matching_recruiting(catalog: Catalog, saved: list[dict]) -> dict:
    """Recruiting catalog trials sharing a condition term with the member's
    saved trials (card row 2). Zero saved -> honestly zero, not an error."""
    terms: set[str] = set()
    for it in saved:
        row = catalog.get(it["nct_id"])
        if row:
            terms.update(split_terms(row["conditions"]))
    if not terms:
        return {"count": 0, "latest": None, "terms": []}
    res = catalog.search(status="RECRUITING", limit=LIMIT_MAX)
    hits = []
    for t in res["trials"]:
        if terms & set(split_terms(t["conditions"])):
            hits.append(t)
    # search() already orders RECRUITING by start_date DESC; res total may
    # exceed LIMIT_MAX so recount honestly from a full scan when needed
    if res["total"] > LIMIT_MAX:
        hits = [t for t in catalog_scan_recruiting(catalog)
                if terms & set(split_terms(t["conditions"]))]
    latest = hits[0] if hits else None
    return {"count": len(hits), "latest": latest, "terms": sorted(terms)[:12]}


def catalog_scan_recruiting(catalog: Catalog) -> list[dict]:
    rows = catalog.con.execute(
        "SELECT * FROM trials_trials WHERE status='RECRUITING'"
        " ORDER BY start_date DESC, nct_id ASC"
    ).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------- export builders
def _csv_safe(v) -> str:
    s = "" if v is None else str(v)
    if s.startswith(("=", "+", "-", "@")):
        return "'" + s  # spreadsheet formula-injection guard
    return s


def build_saved_csv(saved: list[dict], links: list[dict],
                    trials_by_nct: dict) -> bytes:
    by_sid: dict[str, list[dict]] = {}
    for l in links:
        by_sid.setdefault(l["saved_id"], []).append(l)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["nct_id", "title", "status", "phase", "saved_at",
                "note", "case_ids", "informational"])
    for it in saved:
        t = trials_by_nct.get(it["nct_id"], {})
        cases = ";".join(l["case_id"] for l in by_sid.get(it["id"], []))
        w.writerow([_csv_safe(it["nct_id"]), _csv_safe(t.get("title", "")),
                    _csv_safe(t.get("status", "")), _csv_safe(t.get("phase", "")),
                    _csv_safe(it["created"]), _csv_safe(it["note"]),
                    _csv_safe(cases), INFO_LINE])
    return buf.getvalue().encode("utf-8")


def build_saved_json(saved: list[dict], links: list[dict],
                     trials_by_nct: dict, meta: dict) -> bytes:
    by_sid: dict[str, list[dict]] = {}
    for l in links:
        by_sid.setdefault(l["saved_id"], []).append(
            {"case_id": l["case_id"], "label": l["label"],
             "created": l["created"]})
    out = {
        "catalog_as_of": meta.get("as_of"),
        "catalog_source": meta.get("source"),
        "informational": INFO_LINE,
        "saved": [
            {"nct_id": it["nct_id"], "note": it["note"],
             "saved_at": it["created"],
             "title": (trials_by_nct.get(it["nct_id"]) or {}).get("title", ""),
             "cases": by_sid.get(it["id"], [])}
            for it in saved
        ],
    }
    return json.dumps(out, indent=2, ensure_ascii=True).encode("utf-8")


def build_cases_csv(links: list[dict], saved: list[dict]) -> bytes:
    nct_by_sid = {s["id"]: s["nct_id"] for s in saved}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["case_id", "label", "nct_id", "attached_at"])
    for l in links:
        w.writerow([_csv_safe(l["case_id"]), _csv_safe(l["label"]),
                    _csv_safe(nct_by_sid.get(l["saved_id"], "")),
                    _csv_safe(l["created"])])
    return buf.getvalue().encode("utf-8")


def build_saved_txt(saved: list[dict], trials_by_nct: dict,
                    meta: dict) -> bytes:
    lines = ["BALM saved trials (decrypted for export)",
             f"Catalog source: {meta.get('source') or 'none'}"
             f" · as of: {meta.get('as_of') or 'never loaded'}",
             INFO_LINE, ""]
    for it in saved:
        t = trials_by_nct.get(it["nct_id"], {})
        lines.append(f"== {it['nct_id']} — {t.get('title', '(not in catalog)')}")
        for g in trial_gist(t):
            lines.append("   " + g)
        if it["note"]:
            lines.append("   My note: " + it["note"])
        lines.append("")
    return "\n".join(lines).encode("utf-8")


# ------------------------------------------------------------- migrations
MIGRATIONS: list[tuple[int, str]] = [
    (1, """
     CREATE TABLE trials_trials(
       nct_id TEXT PRIMARY KEY,
       title TEXT NOT NULL DEFAULT '',
       status TEXT NOT NULL DEFAULT '',
       phase TEXT NOT NULL DEFAULT '',
       study_type TEXT NOT NULL DEFAULT '',
       purpose TEXT NOT NULL DEFAULT '',
       start_date TEXT NOT NULL DEFAULT '',
       completion_date TEXT NOT NULL DEFAULT '',
       sponsor TEXT NOT NULL DEFAULT '',
       conditions TEXT NOT NULL DEFAULT '',
       keywords TEXT NOT NULL DEFAULT '',
       mesh TEXT NOT NULL DEFAULT '',
       interventions TEXT NOT NULL DEFAULT '',
       primary_outcome TEXT NOT NULL DEFAULT '',
       enrollment INTEGER,
       n_va_sites INTEGER,
       va_cities TEXT NOT NULL DEFAULT '',
       json TEXT NOT NULL DEFAULT '',
       created TEXT NOT NULL,
       updated TEXT NOT NULL)"""),
    (2, """
     CREATE TABLE trials_meta(
       key TEXT PRIMARY KEY,
       value TEXT NOT NULL)"""),
    (3, """
     CREATE TABLE trials_saved(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       data_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL)"""),
    (4, """
     CREATE TABLE trials_case_links(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       saved_id TEXT NOT NULL REFERENCES trials_saved(id) ON DELETE CASCADE,
       data_enc BLOB NOT NULL,
       created TEXT NOT NULL)"""),
    (5, """
     CREATE INDEX trials_saved_by_user ON trials_saved(user_id, created)"""),
    (6, """
     CREATE INDEX trials_case_by_user ON trials_case_links(user_id, saved_id)"""),
    (7, """
     CREATE INDEX trials_trials_status ON trials_trials(status, start_date)"""),
]
