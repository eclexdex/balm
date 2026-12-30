"""balm.lanes.careteam.engine — Care team contacts + sharing allows (E11).

Pure library: validators, the encrypted stores, allow-state math and the
E1 export builders. No Starlette, no network, no clock — every
date-sensitive function takes `today` from its caller.

WHAT THIS LANE IS (mission): a contact book + ACCESS LEDGER. A person row
is a human the member knows (physician, pharmacy, family...); a allow row
records that the member AUTHORIZED sharing some artifact scope with that
person until an expiry date, revocable. The app NEVER sends anything to
anyone (delivery of an actual share pack is a human act): a pack row only
records that a pack was prepared and (with a note) marked delivered.

Privacy model (visit/library precedent; QA-LEAK QL-2 lesson): only
structural columns are plaintext — ids, user_id, dates (the same metadata
class as imaging/visit dates), allow revoked flag + revoked_at, pack
status + job id + delivered_at. Every readable field — person name, role,
org, contact notes; allow scope + note; pack scope snapshot + prepare
note + delivery note — lives in an AES-GCM JSON blob sealed with the
owner's UDK under an AAD binding row id + user id (+ parent ids).
Ownership is enforced in every WHERE clause: another member's row is a
miss (NotFound -> 404), never a 403.
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import date as _date, timedelta

from balm.core import db as db_mod
from balm.core.crypto import require_active_user

# --------------------------------------------------------------- constants
ROLES = ("physician", "specialist", "pharmacy", "family", "other")

# artifact classes a allow can point at (coarse "all imaging" style scopes)
SCOPE_CLASSES = ("imaging", "labs", "genomics", "records", "case", "visit",
                 "meds", "interview", "swarm", "library", "trials")
SCOPE_KINDS = ("all", "class", "cases")

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CASE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

YEAR_MIN, YEAR_MAX = 1900, 9999
NAME_MAX = 200
ORG_MAX = 200
NOTES_MAX = 2000
NOTE_MAX = 500
QUERY_MAX = 200
LIST_CAP = 2000          # personal scan ceiling (people, allows, packs)
CASE_IDS_MAX = 50        # per explicit case-list allow
EXPIRING_WINDOW_DAYS = 30  # card summary: "allows expiring in 30 days"
TITLE_MAX = 120          # timeline title cap (core timeline contract)

ALLOW_ACTIVE, ALLOW_EXPIRING, ALLOW_EXPIRED, ALLOW_REVOKED = (
    "active", "expiring", "expired", "revoked")
PACK_PENDING, PACK_READY, PACK_FAILED = "pending", "ready", "failed"

PERSON_FIELDS = ("name", "role", "org", "notes")
ALLOW_FIELDS = ("scope", "note")


class BadParam(ValueError):
    """Input rejected before any storage call (-> 400)."""


class NotFound(Exception):
    """Row miss: unknown id OR another member's row (-> 404, never 403)."""


class Conflict(BadParam):
    """Ledger-integrity refusal (-> 400): e.g. revoking a allow twice."""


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


def check_name(v) -> str:
    return _text(v, "name", NAME_MAX, required=True)


def check_role(v) -> str:
    if not isinstance(v, str) or v.strip() not in ROLES:
        raise BadParam(f"role must be one of: {', '.join(ROLES)}")
    return v.strip()


def check_org(v) -> str:
    return _text(v, "org", ORG_MAX)


def check_notes(v) -> str:
    return _text(v, "notes", NOTES_MAX)


def check_note(v, *, required: bool = False) -> str:
    return _text(v, "note", NOTE_MAX, required=required)


def check_query(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("q must be a string")
    q = v.strip()
    if len(q) > QUERY_MAX:
        raise BadParam(f"q must be at most {QUERY_MAX} chars")
    return q


def check_role_filter(v) -> str:
    if v in (None, ""):
        return ""
    if not isinstance(v, str) or v.strip() not in ROLES:
        raise BadParam(f"role filter must be one of: {', '.join(ROLES)}")
    return v.strip()


def check_case_ids(v) -> list[str]:
    if not isinstance(v, (list, tuple)):
        raise BadParam("case_ids must be a list")
    if len(v) > CASE_IDS_MAX:
        raise BadParam(f"at most {CASE_IDS_MAX} case ids per allow")
    out: list[str] = []
    for item in v:
        if not isinstance(item, str) or not CASE_ID_RE.fullmatch(item.strip()):
            raise BadParam(
                "each case id: letters, digits, _ and - only, <= 64 chars")
        c = item.strip()
        if c not in out:
            out.append(c)
    if not out:
        raise BadParam("case_ids must have at least one id")
    return out


def check_scope(v) -> dict:
    """Allow scope: {'kind':'all'} | {'kind':'class','cls':<lane>} |
    {'kind':'cases','case_ids':[...]} — stored encrypted."""
    if not isinstance(v, dict):
        raise BadParam("scope must be an object")
    kind = v.get("kind")
    if kind not in SCOPE_KINDS:
        raise BadParam("scope.kind must be all, class or cases")
    if kind == "all":
        return {"kind": "all"}
    if kind == "class":
        cls = v.get("cls")
        if not isinstance(cls, str) or cls.strip() not in SCOPE_CLASSES:
            raise BadParam(
                f"scope.cls must be one of: {', '.join(SCOPE_CLASSES)}")
        return {"kind": "class", "cls": cls.strip()}
    return {"kind": "cases", "case_ids": check_case_ids(v.get("case_ids"))}


def scope_label(scope: dict) -> str:
    """Human label for an (already validated) scope — UI + timeline."""
    if not isinstance(scope, dict):
        return "unknown scope"
    kind = scope.get("kind")
    if kind == "all":
        return "everything"
    if kind == "class":
        return f"all {scope.get('cls', '?')}"
    if kind == "cases":
        ids = scope.get("case_ids") or []
        n = len(ids)
        return f"{n} case{'s' if n != 1 else ''}"
    return "unknown scope"


# The words a member reads for each shareable card (timeline titles); the
# stored class ids stay as they are in scope_label / exports / audit.
_CLASS_WORDS = {
    "imaging": "imaging", "labs": "lab results", "genomics": "DNA/RNA results",
    "records": "records", "case": "cases", "visit": "visits",
    "meds": "medications", "interview": "interview notes",
    "swarm": "swarm reviews", "library": "library", "trials": "trials",
}
_ROLE_WORDS = {"physician": "doctor", "specialist": "specialist",
               "pharmacy": "pharmacy", "family": "family or friend",
               "other": "other"}


def scope_words(scope: dict) -> str:
    """scope_label in a member's words: "all lab results", not "all labs"."""
    if isinstance(scope, dict) and scope.get("kind") == "class":
        cls = scope.get("cls", "")
        return f"all {_CLASS_WORDS.get(cls, 'records')}"
    return scope_label(scope)


def check_date(v, field: str) -> str:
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


def check_allowed_on(v) -> str:
    return check_date(v, "allowed_on")


def check_expires(v) -> str:
    return check_date(v, "expires_on")


def check_period(allowed_on: str, expires_on: str) -> None:
    """A allow must cover a non-empty window: expires >= allowed_on."""
    if _date.fromisoformat(expires_on) < _date.fromisoformat(allowed_on):
        raise BadParam("expires_on must be on or after allowed_on")


def check_person(meta: dict) -> dict:
    return {
        "name": check_name(meta.get("name")),
        "role": check_role(meta.get("role")),
        "org": check_org(meta.get("org")),
        "notes": check_notes(meta.get("notes")),
    }


# --------------------------------------------------------- allow-state math
def days_left(expires_on: str, today: str) -> int:
    return (_date.fromisoformat(expires_on)
            - _date.fromisoformat(today)).days


def allow_status(allow: dict, today: str) -> str:
    """active | expiring(<=30d left) | expired | revoked — pure."""
    if allow.get("revoked"):
        return ALLOW_REVOKED
    left = days_left(allow["expires_on"], today)
    if left < 0:
        return ALLOW_EXPIRED
    if left <= EXPIRING_WINDOW_DAYS:
        return ALLOW_EXPIRING
    return ALLOW_ACTIVE


def allow_active(allow: dict, today: str) -> bool:
    return allow_status(allow, today) in (ALLOW_ACTIVE, ALLOW_EXPIRING)


# ------------------------------------------------------------------ store
def _new_id() -> str:
    return secrets.token_hex(8)


class Store:
    """All careteam storage for ONE member (user_id binds ownership)."""

    def __init__(self, user_id: str, con, ukey):
        self.uid = user_id
        self.con = con
        self.ukey = ukey

    # ---- AADs bind every blob to its owner (+ parent rows)
    def _aad_person(self, pid: str) -> str:
        return f"careteam_person:{pid}:{self.uid}"

    def _aad_allow(self, gid: str, pid: str) -> str:
        return f"careteam_allow:{gid}:{self.uid}:{pid}"

    def _aad_pack(self, pkid: str, gid: str) -> str:
        return f"careteam_pack:{pkid}:{self.uid}:{gid}"

    def _aad_delivery(self, pkid: str) -> str:
        return f"careteam_delivery:{pkid}:{self.uid}"

    # ------------------------------------------------------------- people
    def create_person(self, meta: dict) -> dict:
        clean = check_person(meta)
        pid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json(clean, self._aad_person(pid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO careteam_people(id, user_id, detail_enc,"
                " created, updated) VALUES(?,?,?,?,?)",
                (pid, self.uid, blob, now, now),
            )
        return self.get_person(pid)

    def _decrypt_person(self, row, *, n_allows: int = 0,
                        n_active: int = 0) -> dict:
        obj = self.ukey.open_json(row["detail_enc"],
                                  self._aad_person(row["id"]))
        return {
            "id": row["id"],
            "name": obj.get("name", ""),
            "role": obj.get("role", "other"),
            "org": obj.get("org", ""),
            "notes": obj.get("notes", ""),
            "n_allows": n_allows,
            "n_active_allows": n_active,
            "created": row["created"],
            "updated": row["updated"],
        }

    def _person_row(self, person_id: str):
        return self.con.execute(
            "SELECT * FROM careteam_people WHERE id=? AND user_id=?",
            (person_id, self.uid),
        ).fetchone()

    def get_person(self, person_id: str) -> dict:
        row = self._person_row(person_id)
        if row is None:
            raise NotFound("no such person")
        n = self.con.execute(
            "SELECT COUNT(*) AS n FROM careteam_allows"
            " WHERE person_id=? AND user_id=?",
            (person_id, self.uid)).fetchone()["n"]
        return self._decrypt_person(row, n_allows=n)

    def list_people(self, *, q: str = "", role: str = "",
                    today: str | None = None) -> list[dict]:
        q = check_query(q)
        role = check_role_filter(role)
        rows = self.con.execute(
            "SELECT * FROM careteam_people WHERE user_id=?"
            " ORDER BY created DESC, id DESC LIMIT ?",
            (self.uid, LIST_CAP),
        ).fetchall()
        counts: dict = {}
        active: dict = {}
        for r in self.con.execute(
            "SELECT person_id, COUNT(*) AS n FROM careteam_allows"
            " WHERE user_id=? GROUP BY person_id", (self.uid,)
        ):
            counts[r["person_id"]] = r["n"]
        if today is not None:
            for r in self.con.execute(
                "SELECT person_id, COUNT(*) AS n FROM careteam_allows"
                " WHERE user_id=? AND revoked=0 AND expires_on>=?"
                " GROUP BY person_id", (self.uid, today)
            ):
                active[r["person_id"]] = r["n"]
        out = []
        needle = q.lower()
        for row in rows:
            p = self._decrypt_person(row, n_allows=counts.get(row["id"], 0),
                                     n_active=active.get(row["id"], 0))
            if role and p["role"] != role:
                continue
            if needle:
                hay = " ".join(
                    [p["name"], p["role"], p["org"], p["notes"]]).lower()
                if needle not in hay:
                    continue
            out.append(p)
        return out

    def update_person(self, person_id: str, changes: dict) -> dict:
        current = self.get_person(person_id)  # ownership + 404 path
        merged = {**{f: current[f] for f in PERSON_FIELDS}, **{
            k: v for k, v in changes.items() if k in PERSON_FIELDS}}
        clean = check_person(merged)
        blob = self.ukey.seal_json(clean, self._aad_person(person_id))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE careteam_people SET detail_enc=?, updated=?"
                " WHERE id=? AND user_id=?",
                (blob, db_mod.now_iso(), person_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such person")
        return self.get_person(person_id)

    def delete_person(self, person_id: str) -> dict:
        """Remove a person and everything this card keeps about them, in one
        transaction: their sharing permissions (any still in force end
        here), the packs prepared for them (a pack row holds the person's
        name) and the person. Deleting your own data is never refused.

        -> the ids that went, so the caller can clear the timeline entries
        that name the person. What was already handed over stays with them:
        it cannot be recalled."""
        if self._person_row(person_id) is None:
            raise NotFound("no such person")
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            allows = self.con.execute(
                "SELECT id, revoked FROM careteam_allows"
                " WHERE person_id=? AND user_id=?",
                (person_id, self.uid)).fetchall()
            packs = self.con.execute(
                "SELECT id, delivered_at FROM careteam_packs"
                " WHERE person_id=? AND user_id=?",
                (person_id, self.uid)).fetchall()
            self.con.execute(
                "DELETE FROM careteam_packs WHERE person_id=? AND user_id=?",
                (person_id, self.uid))
            self.con.execute(
                "DELETE FROM careteam_allows WHERE person_id=? AND user_id=?",
                (person_id, self.uid))
            cur = self.con.execute(
                "DELETE FROM careteam_people WHERE id=? AND user_id=?",
                (person_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such person")
        return {"id": person_id,
                "allow_ids": [g["id"] for g in allows],
                "pack_ids": [p["id"] for p in packs],
                "allows_deleted": len(allows),
                "allows_ended": sum(1 for g in allows if not g["revoked"]),
                "packs_deleted": len(packs),
                "packs_delivered": sum(1 for p in packs if p["delivered_at"])}

    # ------------------------------------------------------------- allows
    def create_allow(self, person_id: str, body: dict,
                     *, today: str) -> dict:
        person = self.get_person(person_id)  # ownership + 404 path
        scope = check_scope(body.get("scope"))
        allowed_on = (check_allowed_on(body.get("allowed_on"))
                      if body.get("allowed_on") not in (None, "") else today)
        expires_on = check_expires(body.get("expires_on"))
        check_period(allowed_on, expires_on)
        note = check_note(body.get("note"))
        gid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json(
            {"scope": scope, "note": note},
            self._aad_allow(gid, person_id))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO careteam_allows(id, user_id, person_id,"
                " allowed_on, expires_on, revoked, detail_enc,"
                " created, updated) VALUES(?,?,?,?,?,0,?,?,?)",
                (gid, self.uid, person_id, allowed_on, expires_on,
                 blob, now, now),
            )
        return self.get_allow(gid, today=today)

    def _decrypt_allow(self, row, *, today: str | None = None) -> dict:
        obj = self.ukey.open_json(
            row["detail_enc"], self._aad_allow(row["id"], row["person_id"]))
        out = {
            "id": row["id"],
            "person_id": row["person_id"],
            "allowed_on": row["allowed_on"],
            "expires_on": row["expires_on"],
            "revoked": bool(row["revoked"]),
            "revoked_at": row["revoked_at"],
            "scope": obj.get("scope", {}),
            "note": obj.get("note", ""),
            "created": row["created"],
            "updated": row["updated"],
        }
        if today is not None:
            out["status"] = allow_status(out, today)
            out["days_left"] = days_left(out["expires_on"], today)
        return out

    def _allow_row(self, allow_id: str):
        return self.con.execute(
            "SELECT * FROM careteam_allows WHERE id=? AND user_id=?",
            (allow_id, self.uid),
        ).fetchone()

    def get_allow(self, allow_id: str, *, today: str | None = None) -> dict:
        row = self._allow_row(allow_id)
        if row is None:
            raise NotFound("no such allow")
        return self._decrypt_allow(row, today=today)

    def list_allows(self, *, person_id: str | None = None,
                    today: str | None = None) -> list[dict]:
        """Own allows; newest first. person_id optional filter (owner-
        checked: an unknown/foreign person yields [] — same as no rows)."""
        if person_id is not None and self._person_row(person_id) is None:
            return []
        sql = ("SELECT * FROM careteam_allows WHERE user_id=?")
        args: list = [self.uid]
        if person_id is not None:
            sql += " AND person_id=?"
            args.append(person_id)
        sql += " ORDER BY created DESC, id DESC LIMIT ?"
        args.append(LIST_CAP)
        return [self._decrypt_allow(r, today=today)
                for r in self.con.execute(sql, args).fetchall()]

    def revoke_allow(self, allow_id: str) -> dict:
        row = self._allow_row(allow_id)
        if row is None:
            raise NotFound("no such allow")
        now = db_mod.now_iso()
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE careteam_allows SET revoked=1, revoked_at=?,"
                " updated=? WHERE id=? AND user_id=? AND revoked=0",
                (now, now, allow_id, self.uid),
            )
            if cur.rowcount != 1:
                raise Conflict("allow is already revoked")
        return self.get_allow(allow_id)

    def extend_allow(self, allow_id: str, expires_on: str,
                     *, today: str) -> dict:
        """Ledger is append-first: expiry can only move FORWARD, and a
        revoked allow stays revoked. The change is audited by the caller."""
        current = self.get_allow(allow_id, today=today)
        clean = check_expires(expires_on)
        check_period(current["allowed_on"], clean)
        if (_date.fromisoformat(clean)
                < _date.fromisoformat(current["expires_on"])):
            raise BadParam("expires_on can only be extended, not shortened")
        detail = {"scope": current["scope"], "note": current["note"]}
        blob = self.ukey.seal_json(
            detail, self._aad_allow(allow_id, current["person_id"]))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE careteam_allows SET expires_on=?, detail_enc=?,"
                " updated=? WHERE id=? AND user_id=? AND revoked=0",
                (clean, blob, db_mod.now_iso(), allow_id, self.uid),
            )
            if cur.rowcount != 1:
                raise Conflict("allow is revoked or gone")
        return self.get_allow(allow_id, today=today)

    # -------------------------------------------------------------- packs
    def prepare_pack(self, allow_id: str, note: str, *, today: str) -> dict:
        """Create a share-pack row for an ACTIVE allow. The scope snapshot
        (person name + scope + window) is sealed into the pack so the
        delivery ledger stays self-contained even if the allow changes."""
        allow = self.get_allow(allow_id, today=today)
        if not allow_active(allow, today):
            raise BadParam(
                f"allow is {allow['status']} — packs can only be prepared"
                " for active allows")
        person = self.get_person(allow["person_id"])
        clean_note = check_note(note)
        pkid = _new_id()
        now = db_mod.now_iso()
        snapshot = {
            "prepare_note": clean_note,
            "person_name": person["name"],
            "person_role": person["role"],
            "scope": allow["scope"],
            "allowed_on": allow["allowed_on"],
            "expires_on": allow["expires_on"],
        }
        blob = self.ukey.seal_json(snapshot, self._aad_pack(pkid, allow_id))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO careteam_packs(id, user_id, allow_id,"
                " person_id, status, job_id, detail_enc, created, updated)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (pkid, self.uid, allow_id, allow["person_id"],
                 PACK_PENDING, None, blob, now, now),
            )
        return self.get_pack(pkid)

    def _decrypt_pack(self, row) -> dict:
        obj = self.ukey.open_json(
            row["detail_enc"], self._aad_pack(row["id"], row["allow_id"]))
        out = {
            "id": row["id"],
            "allow_id": row["allow_id"],
            "person_id": row["person_id"],
            "status": row["status"],
            "job_id": row["job_id"],
            "scope": obj.get("scope", {}),
            "person_name": obj.get("person_name", ""),
            "prepare_note": obj.get("prepare_note", ""),
            "window": [obj.get("allowed_on", ""), obj.get("expires_on", "")],
            "created": row["created"],
            "updated": row["updated"],
            "delivered_at": row["delivered_at"],
        }
        if row["delivery_enc"] is not None:
            d = self.ukey.open_json(row["delivery_enc"],
                                    self._aad_delivery(row["id"]))
            out["delivery_note"] = d.get("note", "")
            out["delivered_by_method"] = d.get("method", "")
        else:
            out["delivery_note"] = None
            out["delivered_by_method"] = None
        return out

    def _pack_row(self, pack_id: str):
        return self.con.execute(
            "SELECT * FROM careteam_packs WHERE id=? AND user_id=?",
            (pack_id, self.uid),
        ).fetchone()

    def get_pack(self, pack_id: str) -> dict:
        row = self._pack_row(pack_id)
        if row is None:
            raise NotFound("no such pack")
        return self._decrypt_pack(row)

    def list_packs(self, *, allow_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM careteam_packs WHERE user_id=?"
        args: list = [self.uid]
        if allow_id is not None:
            sql += " AND allow_id=?"
            args.append(allow_id)
        sql += " ORDER BY created DESC, id DESC LIMIT ?"
        args.append(LIST_CAP)
        return [self._decrypt_pack(r)
                for r in self.con.execute(sql, args).fetchall()]

    def set_pack_status(self, pack_id: str, status: str,
                        job_id: str | None = None) -> dict:
        if status not in (PACK_PENDING, PACK_READY, PACK_FAILED):
            raise BadParam("bad pack status")
        row = self._pack_row(pack_id)
        if row is None:
            raise NotFound("no such pack")
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE careteam_packs SET status=?, job_id=?, updated=?"
                " WHERE id=? AND user_id=?",
                (status, job_id, db_mod.now_iso(), pack_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such pack")
        return self.get_pack(pack_id)

    def deliver_pack(self, pack_id: str, note: str,
                     method: str = "") -> dict:
        """Record the HUMAN act of delivery (the app sent nothing — D11).
        One delivery record per pack; the note is free text so it lives
        encrypted, never in the audit chain."""
        row = self._pack_row(pack_id)
        if row is None:
            raise NotFound("no such pack")
        if row["delivered_at"] is not None:
            raise Conflict("pack is already marked delivered")
        clean = check_note(note, required=True)
        m = _text(method, "method", 64)
        now = db_mod.now_iso()
        blob = self.ukey.seal_json({"note": clean, "method": m},
                                   self._aad_delivery(pack_id))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE careteam_packs SET delivered_at=?, delivery_enc=?,"
                " updated=? WHERE id=? AND user_id=? AND delivered_at"
                " IS NULL",
                (now, blob, now, pack_id, self.uid),
            )
            if cur.rowcount != 1:
                raise Conflict("pack is already marked delivered")
        return self.get_pack(pack_id)

    # ---------------------------------------------------------- aggregates
    def summary(self, today: str) -> dict:
        people = self.list_people(today=today)
        allows = self.list_allows(today=today)
        packs = self.list_packs()
        by_status: dict = {}
        for g in allows:
            by_status[g["status"]] = by_status.get(g["status"], 0) + 1
        delivered = [p for p in packs if p["delivered_at"]]
        last_delivery = max(
            (p["delivered_at"] for p in delivered), default=None)
        # a pack is to hand over only while its sharing is in force: once it
        # was withdrawn or has ended the page says not to hand it over, and
        # the count would never clear (ERRATA E41)
        in_force = {g["id"] for g in allows
                    if g["status"] in (ALLOW_ACTIVE, ALLOW_EXPIRING)}
        to_hand_over = [p for p in packs if not p["delivered_at"]
                        and p["allow_id"] in in_force]
        return {
            "people": len(people),
            "allows": len(allows),
            "allows_active": by_status.get(ALLOW_ACTIVE, 0)
            + by_status.get(ALLOW_EXPIRING, 0),
            "allows_expiring": by_status.get(ALLOW_EXPIRING, 0),
            "allows_expired": by_status.get(ALLOW_EXPIRED, 0),
            "allows_revoked": by_status.get(ALLOW_REVOKED, 0),
            "packs_pending": sum(1 for p in to_hand_over
                                 if p["status"] == PACK_PENDING),
            "packs_ready": sum(1 for p in to_hand_over
                               if p["status"] == PACK_READY),
            "packs_delivered": len(delivered),
            "last_delivery": last_delivery,
            "as_of": db_mod.now_iso(),
        }


# --------------------------------------------------------- export builders
def _deterministic(obj) -> bytes:
    return json.dumps(obj, indent=2, ensure_ascii=True,
                      sort_keys=True).encode("utf-8")


def build_people_json(people: list[dict]) -> bytes:
    return _deterministic([
        {k: p[k] for k in ("id", "name", "role", "org", "notes",
                           "created", "updated")}
        for p in people])


def build_allows_json(allows: list[dict]) -> bytes:
    return _deterministic([
        {"id": g["id"], "person_id": g["person_id"],
         "scope": g["scope"], "scope_label": scope_label(g["scope"]),
         "note": g["note"], "allowed_on": g["allowed_on"],
         "expires_on": g["expires_on"], "revoked": g["revoked"],
         "revoked_at": g["revoked_at"], "created": g["created"],
         "updated": g["updated"]}
        for g in allows])


def build_packs_json(packs: list[dict]) -> bytes:
    return _deterministic([
        {"id": p["id"], "allow_id": p["allow_id"],
         "person_id": p["person_id"], "person_name": p["person_name"],
         "scope": p["scope"], "status": p["status"], "job_id": p["job_id"],
         "prepare_note": p["prepare_note"], "window": p["window"],
         "delivered_at": p["delivered_at"],
         "delivery_note": p["delivery_note"],
         "delivered_by_method": p["delivered_by_method"],
         "created": p["created"], "updated": p["updated"]}
        for p in packs])


def timeline_title_person(person: dict) -> str:
    role = _ROLE_WORDS.get(person["role"], "other")
    return f"Care team: {person['name']} ({role})"[:TITLE_MAX]


def timeline_title_allow(allow: dict, person_name: str) -> str:
    t = (f"Sharing allowed: {person_name} — "
         f"{scope_words(allow['scope'])} until {allow['expires_on']}")
    return t[:TITLE_MAX]


def timeline_title_revoke(person_name: str) -> str:
    return f"Sharing withdrawn: {person_name}"[:TITLE_MAX]


def timeline_title_delivery(pack: dict) -> str:
    t = f"Records handed over: {pack['person_name'] or 'care team member'}"
    return t[:TITLE_MAX]


MIGRATIONS: list[tuple[int, str]] = [
    # NOTE (CARETEAM, 2026-11-07): no CREATE INDEX steps for now. The
    # in-flight CORE-FIX lane-migration authorizer (balm/core/db.py, QC-3)
    # does not allow SQLITE_REINDEX (27), which SQLite 3.53.1 emits while
    # building an index — every CREATE INDEX in a lane migration is denied
    # ("not authorized") and the lane fails to load. Tables alone are
    # correct; re-add the careteam_* indexes at integration once CORE-FIX
    # whitelists REINDEX (see BOARD -> CORE-FIX). Prefix rule (E8) intact.
    (1, """
     CREATE TABLE careteam_people(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       detail_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL)"""),
    (3, """
     CREATE TABLE careteam_allows(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       person_id TEXT NOT NULL,
       allowed_on TEXT NOT NULL,
       expires_on TEXT NOT NULL,
       revoked INTEGER NOT NULL DEFAULT 0,
       revoked_at TEXT,
       detail_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL)"""),
    (5, """
     CREATE TABLE careteam_packs(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       allow_id TEXT NOT NULL,
       person_id TEXT NOT NULL,
       status TEXT NOT NULL,
       job_id TEXT,
       detail_enc BLOB NOT NULL,
       delivered_at TEXT,
       delivery_enc BLOB,
       created TEXT NOT NULL,
       updated TEXT NOT NULL)"""),
]
