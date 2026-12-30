"""balm.lanes.case.engine — the CASE card (CONTRACT §8 addendum E11).

A medical case workspace structured like the approved V4 prototype: a
nine-step spine (gather · plan · swarm · standardize · observe · research ·
infer · prepare · watch), an honest status FSM whose halted gate is a
showpiece ("nothing runs until a person resumes it"), per-step state plus
artifacts linked BY ID from other lanes, encrypted case notes, and a
printable doctor sheet at a 4th-grade reading level released only by a
deliberate human act (D15).

Pure library: validators, the status FSM, the encrypted store and the
first (hand-ticked) sheet builder. No Starlette, no network, no clock reads
beyond db.now_iso() timestamps.

Since the case runtime (2026-11-10) the nine steps move by themselves: runtime.py checks each
step's definition of done against what is in BALM, sheet.py writes the doctor
sheet from the case, and sources.py reads the other cards. This module keeps
what the person and the runtime store: a step the person marked by hand (an
override, shown as theirs), the case's working state (its question, period,
approved reading plan, records set aside) and its history of what changed.
The working state and the history live inside the case's own sealed meta
(keys `state` and `events`), next to its title: no new table, nothing in
plain text, and both go when the case row goes.

Privacy model (mirrors library/imaging): only structural columns are
plaintext (ids, user_id, status, step state, created/updated); title,
condition, halt reason, note bodies, link labels and whole sheet payloads
live in AES-GCM JSON blobs sealed with the owner's UDK and an AAD binding
row id + user id (+ parent id). What a link points at is sealed too
(security review H5, 2026-11-10; balm.lanes.atrest): it can be the id of a
paper or something typed into the request, so it is kept in `facts_enc` and
the old `ref_id` column is always empty (the database refuses anything
else); which card a link belongs to (`kind`) stays plain. Ownership is
enforced in every WHERE clause: another member's row is a miss (NotFound),
never a 403.
"""
from __future__ import annotations

import re
import secrets
import sqlite3

from balm.core import db as db_mod
from balm.core.crypto import require_active_user
from balm.lanes import atrest

# --------------------------------------------------------------- constants

# The nine steps, ported from reference/design/V4-merged.html STEPS (generic
# copy: no invented patient). key/title/short are ours; the shape is V4's.
STEPS: tuple[dict, ...] = tuple([
    {"n": 1, "key": "gather", "title": "Add your records",
     "short": "Add records",
     "plain": "Put your scans, lab reports and notes into BALM. Everything "
              "stays in your own locked account."},
    {"n": 2, "key": "plan", "title": "Approve the reading plan",
     "short": "Approve the plan",
     "plain": "BALM lists which records it will read and in what order. You "
              "say yes or change the plan first."},
    {"n": 3, "key": "swarm", "title": "Agents read every record",
     "short": "Agents read",
     "plain": "A team of reading agents goes through the records you picked. "
              "Each one must point to the exact record it used."},
    {"n": 4, "key": "standardize", "title": "Check a few translations",
     "short": "Check translations",
     "plain": "Medical words are turned into standard codes. BALM shows you "
              "the tricky ones to check. You have the final word."},
    {"n": 5, "key": "observe", "title": "What the records show",
     "short": "What records show",
     "plain": "The facts from your records, written in plain words. Nothing "
              "is added that is not in a record."},
    {"n": 6, "key": "research", "title": "What studies say",
     "short": "What studies say",
     "plain": "What published studies say about these findings, from the "
              "local library search. Studies do not decide your care."},
    {"n": 7, "key": "infer", "title": "How the pieces fit",
     "short": "How it fits",
     "plain": "How the facts fit together, with how sure BALM is about each "
              "part. Unsured parts are marked, not hidden."},
    {"n": 8, "key": "prepare", "title": "Get ready for the doctor",
     "short": "Doctor visit prep",
     "plain": "Build a one-page visit sheet: what was found, what is still "
              "unknown, and your questions. You choose what goes on it."},
    {"n": 9, "key": "watch", "title": "Keep watching",
     "short": "Keep watching",
     "plain": "BALM keeps an eye on new results for this case and tells you "
              "when something new shows up."},
])
STEP_N_MIN, STEP_N_MAX = 1, 9
STEP_KEYS = {s["key"]: s["n"] for s in STEPS}

# Case status FSM. "gate" = waiting on a human decision; "halted" = the
# person stopped the case (showpiece of honesty: every mutation refuses);
# "closed" is terminal — a closed case is an honest record, not an edit target.
STATUSES = ("active", "gate", "halted", "closed")
STATUS_LABEL = {
    "active": "active", "gate": "waiting on you",
    "halted": "halted", "closed": "closed",
}
STATUS_TRANSITIONS = {
    "active": {"gate", "halted", "closed"},
    "gate": {"active", "halted", "closed"},
    "halted": {"active", "closed"},  # resume is a human act, audited
    "closed": set(),                 # terminal
}
MUTABLE_STATUSES = ("active", "gate")  # steps/links/notes refuse otherwise

# Per-step state. "needs" = this step is waiting on a person (V4 li.needs).
STEP_STATES = ("todo", "active", "done", "needs")

# Artifacts linkable BY ID (integration glue resolves them at W4; the
# case lane stores kind + id, never a copy of another lane's data).
LINK_KINDS = ("blob", "imaging", "labs", "genomics", "swarm", "library",
              "records", "visit")

TITLE_MAX = 200
CONDITION_MAX = 300
REASON_MAX = 300
LABEL_MAX = 200
NOTE_MAX = 20000
QUESTION_MAX = 500
NEXTSTEP_MAX = 500
QUESTIONS_MAX = 12
NEXTSTEPS_MAX = 12
CASE_QUESTION_MAX = 1000      # the Swarm card's own cap for a review question
REFS_MAX = 200                # refs in one plan / one "add these records" request
EVENT_TEXT_MAX = 600
EVENTS_CAP = 300
LINE_TEXT_MAX = 800           # one edited line on the sheet
NOTES_ON_SHEET_MAX = 40
LIST_CAP = 500
SHEET_TEXT_MAX = 60_000

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{7,63}$")
REF_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class BadParam(ValueError):
    """Input rejected before any storage call (-> 400)."""


class NotFound(Exception):
    """Row miss: unknown id OR another member's row (-> 404, never 403)."""


class TransitionError(Exception):
    """Illegal status change or write to a frozen case (-> 409)."""


class GateRequired(Exception):
    """Release attempted without the deliberate human confirm (-> 400)."""


# -------------------------------------------------------------- validators

def check_title(v) -> str:
    if not isinstance(v, str):
        raise BadParam("title must be a string")
    t = v.strip()
    if not (1 <= len(t) <= TITLE_MAX):
        raise BadParam(f"title must be 1..{TITLE_MAX} chars")
    return t


def check_condition(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("condition must be a string")
    c = v.strip()
    if len(c) > CONDITION_MAX:
        raise BadParam(f"condition must be at most {CONDITION_MAX} chars")
    return c


def check_reason(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("reason must be a string")
    r = v.strip()
    if len(r) > REASON_MAX:
        raise BadParam(f"reason must be at most {REASON_MAX} chars")
    return r


def check_status(v) -> str:
    if v not in STATUSES:
        raise BadParam(f"status must be one of {', '.join(STATUSES)}")
    return v


def check_transition(current: str, new: str) -> None:
    if new not in STATUS_TRANSITIONS.get(current, set()):
        raise TransitionError(
            f"a {STATUS_LABEL[current]} case cannot move to {new}")


def check_mutable(case: dict) -> None:
    """Steps, links, notes and sheet drafts refuse on halted/closed cases."""
    if case["status"] not in MUTABLE_STATUSES:
        raise TransitionError(
            f"this case is {STATUS_LABEL[case['status']]}; "
            + ("resume it first" if case["status"] == "halted"
               else "closed cases are read-only"))


def check_step_n(v) -> int:
    if isinstance(v, bool) or isinstance(v, float):
        raise BadParam("step must be a whole number 1..9")
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise BadParam("step must be 1..9") from None
    if not (STEP_N_MIN <= n <= STEP_N_MAX):
        raise BadParam(f"step must be {STEP_N_MIN}..{STEP_N_MAX}")
    return n


def check_step_state(v) -> str:
    if v not in STEP_STATES:
        raise BadParam(f"step state must be one of {', '.join(STEP_STATES)}")
    return v


def check_link_kind(v) -> str:
    if v not in LINK_KINDS:
        raise BadParam(f"kind must be one of {', '.join(LINK_KINDS)}")
    return v


def check_ref_id(v) -> str:
    if not isinstance(v, str):
        raise BadParam("ref_id must be a string")
    # strict: ids are refused verbatim when malformed — never trimmed into
    # validity (a ref id is opaque to this lane, but silence is worse)
    if not REF_ID_RE.fullmatch(v):
        raise BadParam("ref_id charset is [A-Za-z0-9._:/-], 1..128 chars")
    return v


def check_label(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("label must be a string")
    l = v.strip()
    if len(l) > LABEL_MAX:
        raise BadParam(f"label must be at most {LABEL_MAX} chars")
    return l


def check_note(v) -> str:
    if not isinstance(v, str):
        raise BadParam("body must be a string")
    b = v.strip()
    if not (1 <= len(b) <= NOTE_MAX):
        raise BadParam(f"note must be 1..{NOTE_MAX} chars")
    return b


def check_lines(v, cap: int, per_max: int, what: str) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list):
        raise BadParam(f"{what} must be a list")
    if len(v) > cap:
        raise BadParam(f"at most {cap} {what}")
    out: list[str] = []
    for item in v:
        if not isinstance(item, str):
            raise BadParam(f"each {what[:-1]} must be a string")
        s = item.strip()
        if not (1 <= len(s) <= per_max):
            raise BadParam(f"each {what[:-1]} must be 1..{per_max} chars")
        out.append(s)
    return out


def check_sheet_input(body: dict) -> dict:
    """Validate the draft-sheet POST body (all fields person-authored)."""
    return {
        "questions": check_lines(body.get("questions"), QUESTIONS_MAX,
                                 QUESTION_MAX, "questions"),
        "next_steps": check_lines(body.get("next_steps"), NEXTSTEPS_MAX,
                                  NEXTSTEP_MAX, "next_steps"),
    }


def check_sheet_request(body: dict) -> dict:
    """The sheet POST body. A list the request leaves out comes back as None:
    the new version then keeps the questions / next steps of the one before
    it. A list that is sent, even an empty one, is used as sent."""
    return {
        "questions": (check_lines(body.get("questions"), QUESTIONS_MAX,
                                  QUESTION_MAX, "questions")
                      if "questions" in body else None),
        "next_steps": (check_lines(body.get("next_steps"), NEXTSTEPS_MAX,
                                   NEXTSTEP_MAX, "next_steps")
                       if "next_steps" in body else None),
    }


def check_case_question(v) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise BadParam("question must be a string")
    q = " ".join(v.split())
    if len(q) > CASE_QUESTION_MAX:
        raise BadParam(f"question must be at most {CASE_QUESTION_MAX} chars")
    return q


def check_day(v, what: str = "date") -> str:
    """An optional calendar day, YYYY-MM-DD ("" clears it)."""
    if v in (None, ""):
        return ""
    if not isinstance(v, str) or not ISO_DATE_RE.fullmatch(v.strip()):
        raise BadParam(f"{what} must be a date, YYYY-MM-DD")
    from datetime import date as _date
    try:
        _date.fromisoformat(v.strip())
    except ValueError:
        raise BadParam(f"{what} is not a real calendar date") from None
    return v.strip()


def check_refs(v, what: str = "refs") -> list[str]:
    """A list of "kind:id" record refs (kind one of LINK_KINDS), de-duplicated."""
    if not isinstance(v, list) or len(v) > REFS_MAX:
        raise BadParam(f"{what} must be a list of at most {REFS_MAX} records")
    out: list[str] = []
    for item in v:
        if not isinstance(item, str) or ":" not in item:
            raise BadParam(f"each of {what} must look like kind:id")
        kind, ref_id = item.split(":", 1)
        ref = f"{check_link_kind(kind)}:{check_ref_id(ref_id)}"
        if ref not in out:
            out.append(ref)
    return out


def check_line_text(v) -> str:
    if not isinstance(v, str):
        raise BadParam("text must be a string")
    t = " ".join(v.split())
    if not (1 <= len(t) <= LINE_TEXT_MAX):
        raise BadParam(f"a line must be 1..{LINE_TEXT_MAX} chars")
    return t


def check_confirm(v) -> None:
    """D15: releasing a sheet is a deliberate human act. The client shows a
    confirm screen and must send confirm=true — a bare POST is refused."""
    if v is not True:
        raise GateRequired("confirm=true is required to release a sheet")


# ------------------------------------------------------- reading grade (FK)
# Ported from reference/spine-shell/doctor-sheet.js readingGrade(): a
# Flesch–Kincaid grade ESTIMATE (vowel-run syllables), clamped, reported as
# an estimate — never a clinical claim. 4th grade ~= 4.

def count_syllables(word: str) -> int:
    w = re.sub(r"[^a-z]", "", str(word or "").lower())
    if not w:
        return 0
    if len(w) <= 3:
        return 1
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = w.lstrip("y")
    runs = re.findall(r"[aeiouy]{1,2}", w)
    return max(1, len(runs))


def reading_grade(text: str) -> float | None:
    """Flesch–Kincaid grade estimate; None when there is no sentence text."""
    s = str(text or "").strip()
    if not s:
        return None
    clean = re.sub(r"\d+(\.\d+)?", "num", s)
    clean = re.sub(r"[()\u201c\u201d\"]", " ", clean)
    sentences = max(1, len(re.findall(r"[.!?](\s|$)", clean)))
    words = [w for w in clean.split() if re.search(r"[a-z]", w, re.I)]
    if not words:
        return None
    syllables = sum(count_syllables(w) for w in words)
    grade = 0.39 * (len(words) / sentences) + 11.8 * (syllables / len(words)) - 15.59
    return round(min(20.0, max(-3.0, grade)), 1)


# ------------------------------------------------------------ step helpers

def step_by_n(n: int) -> dict:
    return STEPS[n - 1]


def derive_current_step(states: dict[int, str]) -> int:
    """First step not done (1..9); 9 when everything is done. Ported from
    spine-shell deriveStepForCase's 'never drag the user back' spirit: the
    current step is the frontier, but the rail stays fully navigable."""
    for n in range(STEP_N_MIN, STEP_N_MAX + 1):
        if states.get(n, "todo") != "done":
            return n
    return STEP_N_MAX


def _new_id() -> str:
    return secrets.token_hex(8)


# ----------------------------------------------------------------- store

MIGRATIONS = [
    (1, """
    CREATE TABLE IF NOT EXISTS case_cases (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        created_by TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active',
        created TEXT NOT NULL,
        updated TEXT NOT NULL,
        meta_enc BLOB NOT NULL
    )"""),
    (2, """
    CREATE TABLE IF NOT EXISTS case_steps (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        case_id TEXT NOT NULL,
        n INTEGER NOT NULL,
        state TEXT NOT NULL DEFAULT 'todo',
        updated TEXT NOT NULL,
        meta_enc BLOB NOT NULL,
        UNIQUE (case_id, n)
    )"""),
    (3, """
    CREATE TABLE IF NOT EXISTS case_links (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        case_id TEXT NOT NULL,
        step_n INTEGER NOT NULL,
        kind TEXT NOT NULL,
        ref_id TEXT NOT NULL,
        created TEXT NOT NULL,
        meta_enc BLOB NOT NULL
    )"""),
    (4, """
    CREATE TABLE IF NOT EXISTS case_notes (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        case_id TEXT NOT NULL,
        on_sheet INTEGER NOT NULL DEFAULT 0,
        created TEXT NOT NULL,
        updated TEXT NOT NULL,
        body_enc BLOB NOT NULL
    )"""),
    (5, """
    CREATE TABLE IF NOT EXISTS case_sheets (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        case_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        released_at TEXT,
        created TEXT NOT NULL,
        payload_enc BLOB NOT NULL
    )"""),
    # Security review H5 (2026-11-10): what a link points at is sealed
    # (facts_enc); ref_id stays in the schema, always empty, and the triggers
    # refuse a write that fills it or leaves the sealed value out. Rows from
    # before are converted at start-up (migrate_at_rest, end of this module).
    (6, """
    ALTER TABLE case_links ADD COLUMN facts_enc BLOB;
    CREATE TRIGGER case_sealed_links_insert BEFORE INSERT ON case_links
    WHEN NEW.facts_enc IS NULL OR NEW.ref_id<>''
    BEGIN SELECT RAISE(ABORT, 'case_sealed_required'); END;
    CREATE TRIGGER case_sealed_links_update BEFORE UPDATE ON case_links
    WHEN NEW.facts_enc IS NULL OR NEW.ref_id<>''
    BEGIN SELECT RAISE(ABORT, 'case_sealed_required'); END;
    """),
]

# What a case's working state holds when nothing has been saved yet.
STATE_DEFAULT = {
    "question": "",       # the question this case asks ("" = the title)
    "period_from": "",    # first day the case covers ("" = worked out from its records)
    "plan": None,         # {approved_at, refs, question}: the reading plan the person approved
    "ignored": [],        # records the person said are not part of this case
    "reviewed_at": "",    # when the person last dealt with what was new
    "dismissed": {},      # offers the person answered "not now": {offer id: when}
}
EVENT_KINDS = ("records_added", "records_set_aside", "plan_approved", "review_started",
               "sheet_built", "sheet_edited", "sheet_tightened", "step_marked",
               "step_handed_back", "case_details", "offer_set_aside", "sheet_deleted")


class Store:
    """Encrypted case store, scoped to one owner on every query."""

    def __init__(self, uid: str, con: sqlite3.Connection, ukey):
        self.uid = uid
        self.con = con
        self.ukey = ukey

    # ---- AADs (bind row identity + owner; moving a row breaks the seal)
    def _aad_case(self, case_id: str) -> str:
        return f"case:case:{case_id}:{self.uid}"

    def _aad_step(self, step_id: str) -> str:
        return f"case:step:{step_id}:{self.uid}"

    def _aad_link(self, link_id: str) -> str:
        return f"case:link:{link_id}:{self.uid}"

    def _aad_note(self, note_id: str) -> str:
        return f"case:note:{note_id}:{self.uid}"

    def _aad_sheet(self, sheet_id: str) -> str:
        return f"case:sheet:{sheet_id}:{self.uid}"

    def _meta_obj(self, case_id: str) -> dict:
        """The case's whole sealed meta: title, condition, halt reason, and
        the runtime's `state` and `events`. Every writer of the meta starts
        from this, inside its transaction, so none drops what another wrote."""
        row = self._case_row(case_id)
        if row is None:
            raise NotFound("no such case")
        return self.ukey.open_json(row["meta_enc"], self._aad_case(case_id))

    # ------------------------------------------------------------ cases
    def create(self, title: str, condition: str, created_by: str) -> dict:
        cid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json(
            {"title": title, "condition": condition, "halt_reason": ""},
            self._aad_case(cid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO case_cases(id, user_id, created_by, status,"
                " created, updated, meta_enc) VALUES(?,?,?,?,?,?,?)",
                (cid, self.uid, created_by, "active", now, now, blob))
            for n in range(STEP_N_MIN, STEP_N_MAX + 1):
                sid = _new_id()
                sblob = self.ukey.seal_json({"note": ""},
                                            self._aad_step(sid))
                self.con.execute(
                    "INSERT INTO case_steps(id, user_id, case_id, n, state,"
                    " updated, meta_enc) VALUES(?,?,?,?,?,?,?)",
                    (sid, self.uid, cid, n, "todo", now, sblob))
        return self.get(cid)

    def _decrypt_case(self, row) -> dict:
        obj = self.ukey.open_json(row["meta_enc"], self._aad_case(row["id"]))
        return {
            "id": row["id"],
            "title": obj.get("title", ""),
            "condition": obj.get("condition", ""),
            "halt_reason": obj.get("halt_reason", ""),
            "status": row["status"],
            "created_by": row["created_by"],
            "created": row["created"],
            "updated": row["updated"],
        }

    def _case_row(self, case_id: str):
        return self.con.execute(
            "SELECT * FROM case_cases WHERE id=? AND user_id=?",
            (case_id, self.uid)).fetchone()

    def get(self, case_id: str) -> dict:
        row = self._case_row(case_id)
        if row is None:
            raise NotFound("no such case")
        return self._decrypt_case(row)

    def list(self, *, status: str | None = None) -> list[dict]:
        if status is not None:
            check_status(status)
            rows = self.con.execute(
                "SELECT * FROM case_cases WHERE user_id=? AND status=?"
                " ORDER BY updated DESC, id DESC LIMIT ?",
                (self.uid, status, LIST_CAP)).fetchall()
        else:
            rows = self.con.execute(
                "SELECT * FROM case_cases WHERE user_id=?"
                " ORDER BY updated DESC, id DESC LIMIT ?",
                (self.uid, LIST_CAP)).fetchall()
        return [self._decrypt_case(r) for r in rows]

    def update_meta(self, case_id: str, *, title=None, condition=None) -> dict:
        cur = self.get(case_id)  # ownership + 404 path
        check_mutable(cur)  # even the title is frozen while halted/closed
        new_title = cur["title"] if title is None else check_title(title)
        new_cond = cur["condition"] if condition is None else check_condition(condition)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            check_mutable(self.get(case_id))
            obj = self._meta_obj(case_id)
            obj.update({"title": new_title, "condition": new_cond})
            blob = self.ukey.seal_json(obj, self._aad_case(case_id))
            c = self.con.execute(
                "UPDATE case_cases SET meta_enc=?, updated=?"
                " WHERE id=? AND user_id=?",
                (blob, db_mod.now_iso(), case_id, self.uid))
            if c.rowcount != 1:
                raise NotFound("no such case")
        return self.get(case_id)

    def set_status(self, case_id: str, new: str, reason: str = "") -> dict:
        cur = self.get(case_id)
        check_transition(cur["status"], new)
        reason = check_reason(reason)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            check_transition(self.get(case_id)["status"], new)
            obj = self._meta_obj(case_id)
            if new == "halted":
                obj["halt_reason"] = reason
            blob = self.ukey.seal_json(obj, self._aad_case(case_id))
            c = self.con.execute(
                "UPDATE case_cases SET status=?, meta_enc=?, updated=?"
                " WHERE id=? AND user_id=?",
                (new, blob, db_mod.now_iso(), case_id, self.uid))
            if c.rowcount != 1:
                raise NotFound("no such case")
        return self.get(case_id)

    def counts(self) -> dict:
        rows = self.con.execute(
            "SELECT status, COUNT(*) AS n FROM case_cases WHERE user_id=?"
            " GROUP BY status", (self.uid,)).fetchall()
        by = {r["status"]: r["n"] for r in rows}
        total = sum(by.values())
        released = self.con.execute(
            "SELECT COUNT(*) AS n FROM case_sheets WHERE user_id=?"
            " AND released_at IS NOT NULL", (self.uid,)).fetchone()["n"]
        last = self.con.execute(
            "SELECT MAX(updated) AS m FROM case_cases WHERE user_id=?",
            (self.uid,)).fetchone()["m"]
        return {"total": total, "active": by.get("active", 0),
                "gate": by.get("gate", 0), "halted": by.get("halted", 0),
                "closed": by.get("closed", 0), "sheets_released": released,
                "last_activity": last}

    # ------------------------------------------------------------ steps
    def steps(self, case_id: str) -> list[dict]:
        if self._case_row(case_id) is None:
            raise NotFound("no such case")
        rows = self.con.execute(
            "SELECT * FROM case_steps WHERE case_id=? AND user_id=?"
            " ORDER BY n", (case_id, self.uid)).fetchall()
        out = []
        for r in rows:
            obj = self.ukey.open_json(r["meta_enc"], self._aad_step(r["id"]))
            out.append({"n": r["n"], "state": r["state"],
                        "note": obj.get("note", ""), "updated": r["updated"],
                        # a step marked before the runtime existed was marked by hand: there
                        # was no other way to move one
                        "manual": bool(obj.get("manual", r["state"] != "todo"))})
        return out

    def set_step(self, case_id: str, n: int, state: str, note: str | None,
                 *, manual: bool | None = None) -> dict:
        """Mark a step by hand. `manual` says whose the mark is: True, the
        person's (an override, shown as theirs, and BALM stops moving the
        step); False, hand the step back to BALM. Left out, a change of state
        is the person's unless it puts the step back to "todo", and saving a
        note alone changes nothing about who moves the step."""
        case = self.get(case_id)
        check_mutable(case)
        state = check_step_state(state)
        row = self.con.execute(
            "SELECT * FROM case_steps WHERE case_id=? AND user_id=? AND n=?",
            (case_id, self.uid, n)).fetchone()
        if row is None:
            raise NotFound("no such step")
        old = self.ukey.open_json(row["meta_enc"], self._aad_step(row["id"]))
        if note is not None:
            note = check_reason(note)
        else:
            note = old.get("note", "")
        if manual is None:
            was = bool(old.get("manual", row["state"] != "todo"))
            manual = was if state == row["state"] else state != "todo"
        manual = bool(manual)
        blob = self.ukey.seal_json({"note": note, "manual": manual},
                                   self._aad_step(row["id"]))
        now = db_mod.now_iso()
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            case = self.get(case_id)
            check_mutable(case)
            c = self.con.execute(
                "UPDATE case_steps SET state=?, meta_enc=?, updated=?"
                " WHERE id=? AND user_id=?",
                (state, blob, now, row["id"], self.uid))
            if c.rowcount != 1:
                raise NotFound("no such step")
            self.con.execute(
                "UPDATE case_cases SET updated=? WHERE id=? AND user_id=?",
                (now, case_id, self.uid))
            # Step + derived gate are one write: a concurrent human halt
            # cannot be overwritten by an automatic resume after commit.
            if state == "needs" and case["status"] == "active":
                self.set_status(case_id, "gate")
            elif case["status"] == "gate" and state in ("done", "active"):
                waiting = self.con.execute(
                    "SELECT 1 FROM case_steps WHERE case_id=? AND user_id=?"
                    " AND state='needs' LIMIT 1", (case_id, self.uid)).fetchone()
                if waiting is None:
                    self.set_status(case_id, "active")
        return {"n": n, "state": state, "note": note, "updated": now,
                "manual": manual}

    # ------------------------------------------------------------ links
    def add_link(self, case_id: str, step_n: int, kind: str, ref_id: str,
                 label: str, blob_meta: dict | None = None) -> dict:
        case = self.get(case_id)
        check_mutable(case)
        step_n = check_step_n(step_n)
        kind = check_link_kind(kind)
        ref_id = check_ref_id(ref_id)
        label = check_label(label)
        lid = _new_id()
        now = db_mod.now_iso()
        payload: dict = {"label": label}
        if blob_meta:
            payload["blob_meta"] = blob_meta
        blob = self.ukey.seal_json(payload, self._aad_link(lid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            check_mutable(self.get(case_id))
            self.con.execute(
                "INSERT INTO case_links(id, user_id, case_id, step_n, kind,"
                " ref_id, created, meta_enc, facts_enc) VALUES(?,?,?,?,?,'',?,?,?)",
                (lid, self.uid, case_id, step_n, kind, now, blob,
                 atrest.seal(self.ukey, "case", "links", self.uid, lid,
                             {"ref_id": ref_id})))
            self.con.execute(
                "UPDATE case_cases SET updated=? WHERE id=? AND user_id=?",
                (now, case_id, self.uid))
        return {"id": lid, "case_id": case_id, "step_n": step_n,
                "kind": kind, "ref_id": ref_id, "label": label,
                "created": now, "blob_meta": blob_meta}

    def links(self, case_id: str) -> list[dict]:
        if self._case_row(case_id) is None:
            raise NotFound("no such case")
        rows = self.con.execute(
            "SELECT * FROM case_links WHERE case_id=? AND user_id=?"
            " ORDER BY step_n, created", (case_id, self.uid)).fetchall()
        out = []
        for r in rows:
            obj = self.ukey.open_json(r["meta_enc"], self._aad_link(r["id"]))
            ref_id = atrest.open_facts(self.ukey, "case", "links", self.uid,
                                       r["id"], r["facts_enc"])["ref_id"]
            out.append({"id": r["id"], "case_id": case_id,
                        "step_n": r["step_n"], "kind": r["kind"],
                        "ref_id": ref_id, "label": obj.get("label", ""),
                        "created": r["created"],
                        "blob_meta": obj.get("blob_meta")})
        return out

    def delete_link(self, link_id: str) -> None:
        row = self.con.execute(
            "SELECT * FROM case_links WHERE id=? AND user_id=?",
            (link_id, self.uid)).fetchone()
        if row is None:
            raise NotFound("no such link")
        case = self.get(row["case_id"])
        check_mutable(case)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            check_mutable(self.get(row["case_id"]))
            c = self.con.execute(
                "DELETE FROM case_links WHERE id=? AND user_id=?",
                (link_id, self.uid))
            if c.rowcount != 1:
                raise NotFound("no such link")

    # ------------------------------------------------------------ notes
    def add_note(self, case_id: str, body: str, on_sheet: bool) -> dict:
        case = self.get(case_id)
        check_mutable(case)
        body = check_note(body)
        nid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json({"body": body}, self._aad_note(nid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            check_mutable(self.get(case_id))
            self.con.execute(
                "INSERT INTO case_notes(id, user_id, case_id, on_sheet,"
                " created, updated, body_enc) VALUES(?,?,?,?,?,?,?)",
                (nid, self.uid, case_id, 1 if on_sheet else 0, now, now, blob))
            self.con.execute(
                "UPDATE case_cases SET updated=? WHERE id=? AND user_id=?",
                (now, case_id, self.uid))
        return {"id": nid, "case_id": case_id, "body": body,
                "on_sheet": bool(on_sheet), "created": now, "updated": now}

    def notes(self, case_id: str) -> list[dict]:
        if self._case_row(case_id) is None:
            raise NotFound("no such case")
        rows = self.con.execute(
            "SELECT * FROM case_notes WHERE case_id=? AND user_id=?"
            " ORDER BY created DESC, id DESC", (case_id, self.uid)).fetchall()
        out = []
        for r in rows:
            obj = self.ukey.open_json(r["body_enc"], self._aad_note(r["id"]))
            out.append({"id": r["id"], "case_id": case_id,
                        "body": obj.get("body", ""),
                        "on_sheet": bool(r["on_sheet"]),
                        "created": r["created"], "updated": r["updated"]})
        return out

    def note_row(self, note_id: str):
        return self.con.execute(
            "SELECT * FROM case_notes WHERE id=? AND user_id=?",
            (note_id, self.uid)).fetchone()

    def set_note_on_sheet(self, note_id: str, on_sheet: bool) -> dict:
        row = self.note_row(note_id)
        if row is None:
            raise NotFound("no such note")
        case = self.get(row["case_id"])
        check_mutable(case)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            check_mutable(self.get(row["case_id"]))
            c = self.con.execute(
                "UPDATE case_notes SET on_sheet=?, updated=?"
                " WHERE id=? AND user_id=?",
                (1 if on_sheet else 0, db_mod.now_iso(), note_id, self.uid))
            if c.rowcount != 1:
                raise NotFound("no such note")
        row = self.note_row(note_id)
        obj = self.ukey.open_json(row["body_enc"], self._aad_note(note_id))
        return {"id": note_id, "case_id": row["case_id"],
                "body": obj.get("body", ""), "on_sheet": bool(row["on_sheet"]),
                "created": row["created"], "updated": row["updated"]}

    def delete_note(self, note_id: str) -> None:
        row = self.note_row(note_id)
        if row is None:
            raise NotFound("no such note")
        case = self.get(row["case_id"])
        check_mutable(case)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            check_mutable(self.get(row["case_id"]))
            c = self.con.execute(
                "DELETE FROM case_notes WHERE id=? AND user_id=?",
                (note_id, self.uid))
            if c.rowcount != 1:
                raise NotFound("no such note")

    # ------------------------------------------------------------ sheets
    def save_sheet(self, case_id: str, payload: dict) -> dict:
        case = self.get(case_id)
        check_mutable(case)
        # after the highest: a draft can be deleted (ERRATA E41), and a count
        # would then hand out a version number that is still in use
        ver = 1 + self.con.execute(
            "SELECT COALESCE(MAX(version), 0) AS n FROM case_sheets WHERE case_id=?"
            " AND user_id=?", (case_id, self.uid)).fetchone()["n"]
        sid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json(payload, self._aad_sheet(sid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            check_mutable(self.get(case_id))
            self.con.execute(
                "INSERT INTO case_sheets(id, user_id, case_id, version,"
                " released_at, created, payload_enc) VALUES(?,?,?,?,?,?,?)",
                (sid, self.uid, case_id, ver, None, now, blob))
        return {"id": sid, "case_id": case_id, "version": ver,
                "released_at": None, "created": now, "payload": payload}

    def _decrypt_sheet(self, row) -> dict:
        obj = self.ukey.open_json(row["payload_enc"], self._aad_sheet(row["id"]))
        return {"id": row["id"], "case_id": row["case_id"],
                "version": row["version"],
                "released_at": row["released_at"], "created": row["created"],
                "payload": obj}

    def _sheet_row(self, sheet_id: str):
        return self.con.execute(
            "SELECT * FROM case_sheets WHERE id=? AND user_id=?",
            (sheet_id, self.uid)).fetchone()

    def get_sheet(self, sheet_id: str) -> dict:
        row = self._sheet_row(sheet_id)
        if row is None:
            raise NotFound("no such sheet")
        return self._decrypt_sheet(row)

    def latest_sheet(self, case_id: str) -> dict | None:
        if self._case_row(case_id) is None:
            raise NotFound("no such case")
        # by version: two versions built within one second share a timestamp
        row = self.con.execute(
            "SELECT * FROM case_sheets WHERE case_id=? AND user_id=?"
            " ORDER BY version DESC, created DESC, id DESC LIMIT 1",
            (case_id, self.uid)).fetchone()
        return self._decrypt_sheet(row) if row else None

    def release_sheet(self, sheet_id: str) -> dict:
        """The D15 human act: freeze + stamp the sheet. Halted cases never
        share; closed cases share only an already-built sheet (the person can
        still hand their record over) but cannot build a new one."""
        row = self._sheet_row(sheet_id)
        if row is None:
            raise NotFound("no such sheet")
        if row["released_at"] is not None:
            raise TransitionError("sheet already released")
        case = self.get(row["case_id"])
        if case["status"] == "halted":
            raise TransitionError(
                "this case is halted; resume it before sharing its sheet")
        now = db_mod.now_iso()
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            if self.get(row["case_id"])["status"] == "halted":
                raise TransitionError(
                    "this case is halted; resume it before sharing its sheet")
            c = self.con.execute(
                "UPDATE case_sheets SET released_at=? WHERE id=? AND user_id=?"
                " AND released_at IS NULL",
                (now, sheet_id, self.uid))
            if c.rowcount != 1:
                raise TransitionError("sheet already released")
        out = self.get_sheet(sheet_id)
        return out

    def update_sheet(self, sheet_id: str, payload: dict) -> dict:
        """Replace a DRAFT's content (the person edited or removed a line, or
        the wording pass ran). A released sheet is frozen: it never changes."""
        row = self._sheet_row(sheet_id)
        if row is None:
            raise NotFound("no such sheet")
        if row["released_at"] is not None:
            raise TransitionError(
                "this sheet is released and cannot change; build a new version")
        check_mutable(self.get(row["case_id"]))
        blob = self.ukey.seal_json(payload, self._aad_sheet(sheet_id))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            check_mutable(self.get(row["case_id"]))
            c = self.con.execute(
                "UPDATE case_sheets SET payload_enc=? WHERE id=? AND user_id=?"
                " AND released_at IS NULL", (blob, sheet_id, self.uid))
            if c.rowcount != 1:
                raise TransitionError(
                    "this sheet is released and cannot change; build a new version")
        return self.get_sheet(sheet_id)

    def delete_sheet(self, sheet_id: str) -> dict:
        """Delete a DRAFT sheet version: one built by mistake, or one that still
        shows what was since deleted in another card (ERRATA E41). A released
        sheet stays as it was shared; deleting the case removes it. Returns
        {id, case_id, version} of the version that went."""
        row = self._sheet_row(sheet_id)
        if row is None:
            raise NotFound("no such sheet")
        if row["released_at"] is not None:
            raise TransitionError(
                "a released sheet stays as you shared it; delete the case to remove it")
        check_mutable(self.get(row["case_id"]))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            check_mutable(self.get(row["case_id"]))
            c = self.con.execute(
                "DELETE FROM case_sheets WHERE id=? AND user_id=? AND released_at IS NULL",
                (sheet_id, self.uid))
            if c.rowcount != 1:
                raise TransitionError(
                    "a released sheet stays as you shared it; delete the case to remove it")
        return {"id": row["id"], "case_id": row["case_id"], "version": row["version"]}

    def delete_case(self, case_id: str) -> list[str]:
        """Delete a case and everything in it: its steps, links, notes and every
        sheet version, released ones too (ERRATA E41: nothing in a case could
        be deleted; only deleting the account removed it). In any status: a
        halt freezes what is in a case, it does not keep the case. Resuming
        needs the `store` consent and deleting needs none (ERRATA E29), so a
        halted case that had to be resumed first could not be deleted by a
        person who had withdrawn it. Returns the ids of the sheets that went."""
        if self._case_row(case_id) is None:  # ownership + 404 path
            raise NotFound("no such case")
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            sheets = [r["id"] for r in self.con.execute(
                "SELECT id FROM case_sheets WHERE case_id=? AND user_id=?", (case_id, self.uid))]
            for table in ("case_sheets", "case_notes", "case_links", "case_steps"):
                self.con.execute(f"DELETE FROM {table} WHERE case_id=? AND user_id=?", (case_id, self.uid))
            c = self.con.execute("DELETE FROM case_cases WHERE id=? AND user_id=?", (case_id, self.uid))
            if c.rowcount != 1:
                raise NotFound("no such case")
        return sheets

    def change_sheet(self, sheet_id: str, change) -> dict:
        """Read a DRAFT's content and write `change(payload)` back in one
        transaction, so nothing saved in between is lost: the wording pass
        waits minutes for the model, and a line the person rewrote or took off
        meanwhile stays as they left it (ERRATA E41). A released sheet is
        frozen: it never changes."""
        row = self._sheet_row(sheet_id)
        if row is None:
            raise NotFound("no such sheet")
        check_mutable(self.get(row["case_id"]))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            check_mutable(self.get(row["case_id"]))
            row = self._sheet_row(sheet_id)
            if row is None:
                raise NotFound("no such sheet")
            if row["released_at"] is not None:
                raise TransitionError(
                    "this sheet is released and cannot change; build a new version")
            payload = self.ukey.open_json(row["payload_enc"], self._aad_sheet(sheet_id))
            change(payload)
            c = self.con.execute(
                "UPDATE case_sheets SET payload_enc=? WHERE id=? AND user_id=?"
                " AND released_at IS NULL",
                (self.ukey.seal_json(payload, self._aad_sheet(sheet_id)), sheet_id, self.uid))
            if c.rowcount != 1:
                raise TransitionError(
                    "this sheet is released and cannot change; build a new version")
        return self.get_sheet(sheet_id)

    def sheet_versions(self, case_id: str) -> list[dict]:
        """One case's sheet versions, newest first, without their content:
        {id, version, released_at, created} (what the case page lists)."""
        if self._case_row(case_id) is None:
            raise NotFound("no such case")
        rows = self.con.execute(
            "SELECT id, version, released_at, created FROM case_sheets WHERE case_id=? AND user_id=?"
            " ORDER BY version DESC, created DESC, id DESC LIMIT ?",
            (case_id, self.uid, LIST_CAP)).fetchall()
        return [{"id": r["id"], "version": r["version"], "released_at": r["released_at"],
                 "created": r["created"]} for r in rows]

    def sheets(self, case_id: str) -> list[dict]:
        """One case's sheet versions, oldest first."""
        if self._case_row(case_id) is None:
            raise NotFound("no such case")
        rows = self.con.execute(
            "SELECT * FROM case_sheets WHERE case_id=? AND user_id=?"
            " ORDER BY version ASC, created ASC, id ASC LIMIT ?",
            (case_id, self.uid, LIST_CAP)).fetchall()
        return [self._decrypt_sheet(r) for r in rows]

    def last_released_at(self, case_id: str) -> str:
        """When this case's newest released sheet was released ("" = never)."""
        row = self.con.execute(
            "SELECT MAX(released_at) AS m FROM case_sheets WHERE case_id=?"
            " AND user_id=? AND released_at IS NOT NULL",
            (case_id, self.uid)).fetchone()
        return (row["m"] if row else None) or ""

    # ------------------------------------------------------------ state
    def state(self, case_id: str) -> dict:
        """The case's working state (STATE_DEFAULT until something is saved)."""
        out = {k: (list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v)
               for k, v in STATE_DEFAULT.items()}
        saved = self._meta_obj(case_id).get("state") or {}
        out.update({k: saved[k] for k in STATE_DEFAULT if k in saved})
        return out

    def save_state(self, case_id: str, changes: dict) -> dict:
        """Merge `changes` (keys of STATE_DEFAULT only) into the case's state."""
        check_mutable(self.get(case_id))
        now = db_mod.now_iso()
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            check_mutable(self.get(case_id))
            obj = self._meta_obj(case_id)
            state = dict(obj.get("state") or {})
            state.update({k: v for k, v in changes.items() if k in STATE_DEFAULT})
            obj["state"] = state
            self.con.execute(
                "UPDATE case_cases SET meta_enc=?, updated=? WHERE id=? AND user_id=?",
                (self.ukey.seal_json(obj, self._aad_case(case_id)), now, case_id, self.uid))
        return self.state(case_id)

    # ----------------------------------------------------------- history
    def add_event(self, case_id: str, kind: str, text: str, *,
                  steps: list[int] | None = None, detail: list[str] | None = None) -> dict:
        """One line of the case's history: what changed, and when. The newest
        EVENTS_CAP lines are kept."""
        check_mutable(self.get(case_id))
        if kind not in EVENT_KINDS:
            raise BadParam("unknown event kind")
        event = {"id": _new_id(), "kind": kind, "created": db_mod.now_iso(),
                 "text": str(text)[:EVENT_TEXT_MAX],
                 "steps": [int(n) for n in (steps or []) if STEP_N_MIN <= int(n) <= STEP_N_MAX],
                 "detail": [str(d)[:EVENT_TEXT_MAX] for d in (detail or [])[:40]]}
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            check_mutable(self.get(case_id))
            obj = self._meta_obj(case_id)
            obj["events"] = (list(obj.get("events") or []) + [event])[-EVENTS_CAP:]
            self.con.execute(
                "UPDATE case_cases SET meta_enc=? WHERE id=? AND user_id=?",
                (self.ukey.seal_json(obj, self._aad_case(case_id)), case_id, self.uid))
        return {"case_id": case_id, **event}

    def events(self, case_id: str, limit: int = EVENTS_CAP) -> list[dict]:
        """The case's history, newest first."""
        events = list(self._meta_obj(case_id).get("events") or [])
        events.reverse()
        return [{"case_id": case_id, **e} for e in events[:max(1, min(int(limit), EVENTS_CAP))]]

    def all_sheets(self) -> list[dict]:
        rows = self.con.execute(
            "SELECT * FROM case_sheets WHERE user_id=?"
            " ORDER BY created ASC, id ASC LIMIT ?",
            (self.uid, LIST_CAP)).fetchall()
        return [self._decrypt_sheet(r) for r in rows]


# --------------------------------------------------------- sheet building
# Data shape ported from reference/spine-shell/doctor-sheet.js
# buildSheetModel(): title/summary/findings (cited vs downgraded)/questions/
# next_steps/missing/counts/readingGrade. Our evidence units are the case's
# own linked artifacts (kind:ref_id) and the person's verification: a note
# the person marked for the sheet is patient-verified; an observation line
# from a step with no linked artifacts is honestly downgraded to
# "not yet confirmed".

NOT_MEDICAL_ADVICE = (
    "This sheet is not medical advice. It lists what BALM found and the "
    "questions to ask. BALM does not diagnose or recommend treatment. You "
    "and your care team make every decision."
)


def build_sheet(case: dict, steps: list[dict], links: list[dict],
                notes: list[dict], questions: list[str],
                next_steps: list[str], *, generated_at: str) -> dict:
    step_by = {s["n"]: s for s in steps}
    links_by_step: dict[int, list[dict]] = {}
    for l in links:
        links_by_step.setdefault(l["step_n"], []).append(l)

    cited = []
    uncited = []
    # Observation lines: each DONE step contributes its plain-language line,
    # evidenced by the artifacts linked to it (steps 5 observe + 7 infer are
    # the finding-bearing steps; the rest contribute status, not findings).
    for spec in STEPS:
        st = step_by.get(spec["n"], {"state": "todo"})
        if st["state"] != "done":
            continue
        if spec["key"] not in ("observe", "infer"):
            continue
        refs = [f"{l['kind']}:{l['ref_id']}" for l in links_by_step.get(spec["n"], [])]
        line = (step_by.get(spec["n"], {}).get("note") or "").strip()
        text = line if line else f"Step {spec['n']} ({spec['short']}) is complete."
        entry = {"text": text, "refs": refs,
                 "confidence": "records-backed" if refs else "no-evidence"}
        (cited if refs else uncited).append(entry)
    # Patient-verified notes: the person chose them for the sheet.
    for nt in notes:
        if not nt.get("on_sheet"):
            continue
        cited.append({"text": nt["body"],
                      "refs": [f"note:{nt['id']}"],
                      "confidence": "patient-verified"})

    missing = []
    for spec in STEPS:
        st = step_by.get(spec["n"], {"state": "todo"})
        if st["state"] == "needs":
            missing.append(f"Step {spec['n']} is waiting on you: {spec['title']}.")
        elif st["state"] != "done" and spec["key"] in ("gather", "observe"):
            missing.append(f"Step {spec['n']} is not finished: {spec['title']}.")

    title = case["title"] or "Visit sheet"
    summary_bits = []
    if case.get("condition"):
        summary_bits.append(f"Condition tracked: {case['condition']}.")
    summary_bits.append(f"Case status: {STATUS_LABEL.get(case['status'], case['status'])}.")
    summary = " ".join(summary_bits)

    corpus = " ".join([summary] + [f["text"] for f in cited]
                      + [f["text"] for f in uncited]
                      + questions + next_steps)
    model = {
        "title": title,
        "summary": summary,
        "case_id": case["id"],
        "status": case["status"],
        "generated_ts": generated_at,
        "cited": cited,
        "uncited": uncited,
        "missing": missing,
        "questions": list(questions),
        "next_steps": list(next_steps),
        "evidence_refs": sorted({r for f in cited for r in f["refs"]}),
        "reading_grade": reading_grade(corpus),
        "counts": {
            "findings": len(cited) + len(uncited),
            "cited": len(cited),
            "uncited": len(uncited),
            "missing": len(missing),
            "questions": len(questions),
            "next_steps": len(next_steps),
            "sources": len({r for f in cited for r in f["refs"]}),
        },
        "not_medical_advice": NOT_MEDICAL_ADVICE,
    }
    return model


def build_sheet_txt(model: dict) -> bytes:
    """Printable plain-text rendering of a sheet (CSP-safe: text only)."""
    L: list[str] = []
    L.append(model["title"])
    L.append("=" * min(64, max(8, len(model["title"]))))
    bits = [f"Case {model['case_id']}"]
    if model.get("generated_ts"):
        bits.append(f"prepared {model['generated_ts']}")
    L.append(" | ".join(bits))
    L.append("Release status not provided in this content snapshot; "
             "printing does not establish human release or clinical review.")
    if model.get("summary"):
        L.append("")
        L.append(model["summary"])
    L.append("")
    L.append(model["not_medical_advice"])
    L.append("")
    L.append("WHAT WE KNOW")
    L.append("  Linked statements and selected patient notes, not confirmed clinical findings.")
    for f in model["cited"]:
        basis = {"patient-verified": "patient-entered note; selected for sheet, not clinically verified",
                 "records-backed": "linked artifact; content not independently verified"}.get(
                     f["confidence"], f["confidence"])
        L.append(f"  - {f['text']}  [{basis}; {', '.join(f['refs'])}]")
    if not model["cited"]:
        L.append("  (no linked statements or selected notes recorded)")
    if model["uncited"]:
        L.append("")
        L.append("NOT YET CONFIRMED (no linked evidence)")
        for f in model["uncited"]:
            L.append(f"  - {f['text']}")
    L.append("")
    L.append("WHAT WE DON'T KNOW YET")
    for m in model["missing"]:
        L.append(f"  - {m}")
    if not model["missing"]:
        L.append("  (nothing missing is listed)")
    L.append("")
    L.append("QUESTIONS TO ASK")
    for i, q in enumerate(model["questions"], 1):
        L.append(f"  {i}. [ ] {q}")
    if not model["questions"]:
        L.append("  (no questions listed)")
    L.append("")
    L.append("WHAT TO DO NEXT")
    for ns in model["next_steps"]:
        L.append(f"  - {ns}")
    if not model["next_steps"]:
        L.append("  (no next steps listed)")
    L.append("")
    grade = model.get("reading_grade")
    L.append(f"{model['counts']['findings']} findings | "
             f"{model['counts']['sources']} cited sources | "
             f"reading level: grade {grade if grade is not None else '-'} (estimate)")
    out = "\n".join(L).encode("utf-8")
    if len(out) > SHEET_TEXT_MAX:
        notice = ("\n\nTRUNCATED — export size limit reached. Review the full stored sheet "
                  "in BALM; omitted content may include evidence, questions and next steps.\n").encode("utf-8")
        prefix = out[:SHEET_TEXT_MAX - len(notice)].decode("utf-8", errors="ignore")
        out = prefix.encode("utf-8") + notice
    return out


# ------------------------------------------------- start-up backfill (H5)
def _convert_link(con, row, ukey) -> None:
    con.execute(
        "UPDATE case_links SET facts_enc=?, ref_id='' WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "case", "links", row["user_id"], row["id"],
                     {"ref_id": row["ref_id"]}), row["id"], row["user_id"]))


AT_REST_STEPS = (
    atrest.Step("case_links", "facts_enc IS NULL", _convert_link),
)


def migrate_at_rest() -> int:
    """Lane start-up hook: seal what links written before version 6 point at.
    Returns how many rows were converted (0 on later starts)."""
    return atrest.backfill("case", AT_REST_STEPS)
