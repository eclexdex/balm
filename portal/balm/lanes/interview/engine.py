"""balm.lanes.interview.engine — AI Intake Interview card (CONTRACT §8, ERRATA E11).

Behavior ported from the approved spine prototype (reference/spine-shell/
onboarding.js interview panel): create -> one question at a time -> turn ->
stop types (section/session complete, user done). No spine code imported.

Pure library: validators, the state machine, the static fallback question
sets, the AI prompt/parse helpers, the encrypted store and the export
builders. No Starlette, no network, no clock reads beyond db.now_iso().

Privacy model (mirrors library/imaging; QA-LEAK QL-2 lesson): only structural
columns are plaintext (ids, user_id, session_id, idx, status, created,
updated — the same class as imaging's read_state). Every readable field —
topic, case link, finish reason, questions, answers, review notes, model
names — lives in an AES-GCM JSON blob sealed with the owner's UDK and an AAD
binding row id + owner id + session id. Ownership is enforced in every WHERE
clause: another member's row is a miss (NotFound), never a 403. There is no
lookup by session id alone: an account the owner shared a session with gets
an owner-bound Store only through a live allow (sharing.live_allow).
"""
from __future__ import annotations

import json
import re
import secrets
import sqlite3

from balm.core import db as db_mod
from balm.core.crypto import require_active_user

# --------------------------------------------------------------- constants
TOPIC_MIN, TOPIC_MAX = 3, 120
ANSWER_MIN, ANSWER_MAX = 1, 4000
QUESTION_MAX = 500          # clamp for any question text we store/show
NOTE_MIN, NOTE_MAX = 1, 2000
MAX_TURNS_MIN, MAX_TURNS_MAX, MAX_TURNS_DEFAULT = 3, 40, 12
LIST_CAP = 500              # personal session scan ceiling

CASE_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
DONE_TOKEN = "done"         # applicant types this alone to stop (spine rule)

# state machine: open -> in_progress -> reviewed -> closed
STATES = ("open", "in_progress", "reviewed", "closed")
TRANSITIONS = {
    "open": {"in_progress", "reviewed"},
    "in_progress": {"reviewed"},
    "reviewed": {"closed"},
    "closed": set(),
}
FINISH_REASONS = ("user_done", "max_turns", "model_complete", "static_exhausted", "manual")
SOURCES = ("ai", "static")

QUESTION_SYSTEM = (
    "You are BALM's medical intake interview assistant. You conduct an "
    "adaptive intake interview for ONE person. Ask EXACTLY ONE question per "
    "reply — never two. Questions must be short, plain-language, specific to "
    "what has already been said, and never diagnose or advise. When the topic "
    "is covered or the person seems done, stop asking. Reply with JSON only: "
    '{"question": "<one question or null>", "complete": true|false}. '
    "Use complete=true only when you have enough to hand the transcript to a "
    "human clinician."
)


class BadParam(ValueError):
    """Input rejected before any storage or network call (-> 400)."""


class NotFound(Exception):
    """Row miss: unknown id OR another member's row (-> 404, never 403)."""


class StateError(Exception):
    """Illegal state transition or action for the session's state (-> 409/400)."""


class Stale(StateError):
    """An answer names a question that is no longer the one waiting (it was
    answered already, from another tab or by a send whose reply was lost)
    (-> 409, never filed under the question that is waiting now)."""


# -------------------------------------------------------------- validators
def check_topic(v) -> str:
    if not isinstance(v, str):
        raise BadParam("topic must be a string")
    t = " ".join(v.split())
    if not (TOPIC_MIN <= len(t) <= TOPIC_MAX):
        raise BadParam(f"topic must be {TOPIC_MIN}..{TOPIC_MAX} chars")
    return t


def check_answer(v) -> str:
    if not isinstance(v, str):
        raise BadParam("answer must be a string")
    a = v.strip()
    if not (ANSWER_MIN <= len(a) <= ANSWER_MAX):
        raise BadParam(f"answer must be {ANSWER_MIN}..{ANSWER_MAX} chars")
    return a


def check_note(v) -> str:
    if not isinstance(v, str):
        raise BadParam("note must be a string")
    n = v.strip()
    if not (NOTE_MIN <= len(n) <= NOTE_MAX):
        raise BadParam(f"note must be {NOTE_MIN}..{NOTE_MAX} chars")
    return n


def check_max_turns(v) -> int:
    if v is None:
        return MAX_TURNS_DEFAULT
    if isinstance(v, bool) or isinstance(v, float):
        raise BadParam("max_turns must be an integer")
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise BadParam("max_turns must be an integer") from None
    if not (MAX_TURNS_MIN <= n <= MAX_TURNS_MAX):
        raise BadParam(f"max_turns must be {MAX_TURNS_MIN}..{MAX_TURNS_MAX}")
    return n


def check_case_ref(v) -> str:
    """Case id link: opaque token from the case lane (charset-checked only)."""
    if not isinstance(v, str):
        raise BadParam("case_ref must be a string")
    c = v.strip()
    if not CASE_REF_RE.fullmatch(c):
        raise BadParam("case_ref charset is [A-Za-z0-9._:-], 1..64 chars")
    return c


def check_status_filter(v) -> str | None:
    if v in (None, ""):
        return None
    if v not in STATES:
        raise BadParam(f"status must be one of {', '.join(STATES)}")
    return v


def check_format(v) -> str:
    f = (v or "json").strip().lower()
    if f not in ("json", "txt"):
        raise BadParam("format must be json or txt")
    return f


def is_done_token(answer: str) -> bool:
    return answer.strip().lower() == DONE_TOKEN


def check_transition(current: str, target: str) -> None:
    if target not in STATES:
        raise StateError(f"unknown state {target}")
    if target not in TRANSITIONS[current]:
        raise StateError(f"cannot move {current} -> {target}")


# ----------------------------------------------------- static fallback sets
# Curated synthetic question sets (no clinical content; generic intake).
# Rendered when the AI gate is down or ai_processing consent is missing —
# the UI labels them STATIC, never as model output.
_NEW_PATIENT = (
    "What would you like to be called during this interview?",
    "What is your date of birth?",
    "What brings you to start a medical record today?",
    "Do you have any allergies? If yes, to what, and what happens?",
    "Which medications, supplements, or herbal products do you take regularly?",
    "Have you ever been hospitalized or had surgery? Please say when and why.",
    "Which long-term conditions have you been diagnosed with, if any?",
    "Who is your current main care provider, if you have one?",
    "Is there anything about your history no clinician has asked you about?",
)
# First match wins. "new patient" and "intake" name the new-patient set
# outright; a bare "history" or "background" picks it only after the
# specific sets, so "family history" gets the family questions (ERRATA E41).
STATIC_SETS: list[tuple[str, re.Pattern, tuple[str, ...]]] = [
    ("new patient history", re.compile(r"intake|new patient", re.I), _NEW_PATIENT),
    ("symptom timeline", re.compile(r"symptom|timeline|pain|complaint", re.I), (
        "What is the main symptom you want to track?",
        "When did you first notice it?",
        "How has it changed since it started?",
        "Where exactly do you feel it, and does it move anywhere?",
        "What makes it better, and what makes it worse?",
        "How often does it happen on a typical day?",
        "What does it stop you from doing that you normally do?",
        "Have you treated it with anything so far? Did that help?",
    )),
    ("family history", re.compile(r"family|relative|genetic", re.I), (
        "Which conditions run in your family, if any?",
        "How are the affected relatives related to you?",
        "At what age were they affected or diagnosed?",
        "Is there any known genetic condition or test in the family?",
        "Are there family members who died young? At what age and from what?",
    )),
    ("lifestyle", re.compile(r"lifestyle|habit|diet|exercise|sleep|smok", re.I), (
        "How would you describe a typical day of eating for you?",
        "What kind of movement or exercise do you do in a week?",
        "How do you sleep, and how many hours on a normal night?",
        "Do you use tobacco, alcohol, or other substances? How often?",
        "What does a high-stress day look like for you?",
    )),
    ("new patient history", re.compile(r"history|background", re.I), _NEW_PATIENT),
]
STATIC_GENERAL = (
    "What would you like to talk about first?",
    "Can you describe that in a bit more detail?",
    "When did you last feel well?",
    "Has anything like this happened to you before?",
    "What matters most to you about this right now?",
    "Is there anything you expected to be asked that has not come up?",
)


def static_set_for(topic: str) -> tuple[str, ...]:
    for _name, pat, qs in STATIC_SETS:
        if pat.search(topic):
            return qs
    return STATIC_GENERAL


def static_question(topic: str, asked: int) -> str | None:
    """Next static question after `asked` questions, or None when exhausted."""
    qs = static_set_for(topic)
    if asked >= len(qs):
        return None
    return qs[asked]


def next_static_question(topic: str, asked_questions) -> str | None:
    """The first question of the topic's standard set that this interview has
    not asked yet (by either source), or None when every one has been asked.
    Questions the AI asked do not use up the standard set (ERRATA E41)."""
    seen = {" ".join(str(x or "").split()).lower() for x in asked_questions}
    for q in static_set_for(topic):
        if q.lower() not in seen:
            return q
    return None


# ------------------------------------------------------------ AI prompt/parse
def build_messages(topic: str, transcript: list[dict]) -> list[dict]:
    lines = [f"Interview topic: {topic}"]
    for t in transcript:
        lines.append(f"Q{t['idx'] + 1}: {t['question']}")
        if t.get("answer"):
            lines.append(f"A{t['idx'] + 1}: {t['answer']}")
    lines.append(
        "Based on the transcript above, ask exactly ONE next question, or set "
        'complete=true if the interview can be handed to a clinician. JSON only.'
    )
    return [
        {"role": "system", "content": QUESTION_SYSTEM},
        {"role": "user", "content": "\n".join(lines)},
    ]


def parse_reply(text: str) -> tuple[str | None, bool]:
    """Model reply -> (question|None, complete).

    Accepts clean JSON, fenced JSON, a JSON object with other words around
    it, or a bare string used verbatim as the question (clamped).
    complete=true is honoured ONLY from a reply that is one JSON object and
    nothing else (bare, or alone in a code fence), so neither free text nor
    an object quoted inside other words can end an interview: from words
    around JSON at most a question is taken (the last object that has one).
    A reply with braces that hold no readable question (cut off, broken) is
    (None, False): the caller's standard question is used, never the raw
    reply (ERRATA E41).
    """
    # a thinking model's notes are never part of the reply (closed, or cut off)
    raw = re.sub(r"<think>.*?(?:</think>|$)", " ", text or "", flags=re.S | re.I).strip()
    if not raw:
        return None, False
    body = raw
    fence = re.fullmatch(r"```(?:json)?\s*(.+?)\s*```", raw, re.S)
    if fence:
        body = fence.group(1).strip()
    try:
        obj = json.loads(body)
    except (ValueError, TypeError):
        obj = None
    if isinstance(obj, dict):
        # the whole reply is one object: the only reply that may say `complete`
        return _question_in(obj), obj.get("complete") is True
    if "{" in raw:
        # words around JSON: `complete` in there ends nothing; the answer comes
        # after any thinking out loud, so the last object with a question is it
        decoder = json.JSONDecoder()
        question, at = None, raw.find("{")
        while at >= 0:
            try:
                found, end = decoder.raw_decode(raw, at)
            except ValueError:
                found, end = None, at + 1
            if isinstance(found, dict):
                question = _question_in(found) or question
            at = raw.find("{", end)
        return question, False
    bare = " ".join(raw.split())[:QUESTION_MAX]
    return (bare if len(bare) >= 3 else None), False


def _question_in(obj: dict) -> str | None:
    """The usable question of a reply object (clamped), or None."""
    q = obj.get("question")
    if not isinstance(q, str):
        return None
    q = " ".join(q.split())[:QUESTION_MAX]
    return q if len(q) >= 3 else None


def clamp_question(q: str) -> str:
    out = " ".join((q or "").split())[:QUESTION_MAX]
    if len(out) < 3:
        raise BadParam("question too short")
    return out


# ------------------------------------------------------------------- store
def _new_id() -> str:
    return secrets.token_hex(8)


class Store:
    """All interview storage for ONE owner (user_id binds ownership)."""

    def __init__(self, user_id: str, con, ukey):
        self.uid = user_id
        self.con = con
        self.ukey = ukey

    # ---- AADs bind every row to its owner (+ its session)
    def _aad_session(self, sid: str) -> str:
        return f"interview_session:{sid}:{self.uid}"

    def _aad_turn(self, tid: str, sid: str) -> str:
        return f"interview_turn:{tid}:{self.uid}:{sid}"

    def _aad_review(self, rid: str, sid: str) -> str:
        return f"interview_review:{rid}:{self.uid}:{sid}"

    # ---- sessions
    def create(self, topic: str, case_ref: str | None = None,
               max_turns: int = MAX_TURNS_DEFAULT) -> dict:
        t = check_topic(topic)
        c = check_case_ref(case_ref) if case_ref else None
        m = check_max_turns(max_turns)
        sid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json(
            {"topic": t, "case_ref": c, "max_turns": m,
             "finish_reason": None, "last_source": None, "last_model": None},
            self._aad_session(sid),
        )
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO interview_sessions(id, user_id, status,"
                " sess_enc, created, updated) VALUES(?,?,?,?,?,?)",
                (sid, self.uid, "open", blob, now, now),
            )
        return self.get(sid)

    def _sess_row(self, sid: str):
        return self.con.execute(
            "SELECT * FROM interview_sessions WHERE id=? AND user_id=?",
            (sid, self.uid),
        ).fetchone()

    def _decrypt_session(self, row) -> dict:
        obj = self.ukey.open_json(row["sess_enc"], self._aad_session(row["id"]))
        asked, answered = self._counts(row["id"])
        return {
            "id": row["id"],
            "status": row["status"],
            "topic": obj.get("topic", ""),
            "case_ref": obj.get("case_ref"),
            "max_turns": obj.get("max_turns", MAX_TURNS_DEFAULT),
            "finish_reason": obj.get("finish_reason"),
            "last_source": obj.get("last_source"),
            "last_model": obj.get("last_model"),
            "asked": asked,
            "answered": answered,
            "created": row["created"],
            "updated": row["updated"],
        }

    def get(self, sid: str) -> dict:
        row = self._sess_row(sid)
        if row is None:
            raise NotFound("no such interview session")
        return self._decrypt_session(row)

    def list(self, status: str | None = None) -> list[dict]:
        if status:
            rows = self.con.execute(
                "SELECT * FROM interview_sessions WHERE user_id=? AND status=?"
                " ORDER BY updated DESC, id DESC LIMIT ?",
                (self.uid, status, LIST_CAP),
            ).fetchall()
        else:
            rows = self.con.execute(
                "SELECT * FROM interview_sessions WHERE user_id=?"
                " ORDER BY updated DESC, id DESC LIMIT ?",
                (self.uid, LIST_CAP),
            ).fetchall()
        return [self._decrypt_session(r) for r in rows]

    def _update_blob(self, sid: str, changes: dict) -> None:
        row = self._sess_row(sid)
        if row is None:
            raise NotFound("no such interview session")
        obj = self.ukey.open_json(row["sess_enc"], self._aad_session(sid))
        obj.update(changes)
        blob = self.ukey.seal_json(obj, self._aad_session(sid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE interview_sessions SET sess_enc=?, updated=?"
                " WHERE id=? AND user_id=?",
                (blob, db_mod.now_iso(), sid, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such interview session")

    def set_status(self, sid: str, target: str) -> dict:
        cur = self.get(sid)
        check_transition(cur["status"], target)
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            c = self.con.execute(
                "UPDATE interview_sessions SET status=?, updated=?"
                " WHERE id=? AND user_id=?",
                (target, db_mod.now_iso(), sid, self.uid),
            )
            if c.rowcount != 1:
                raise NotFound("no such interview session")
        return self.get(sid)

    def finish(self, sid: str, reason: str) -> dict:
        if reason not in FINISH_REASONS:
            raise BadParam("unknown finish reason")
        cur = self.get(sid)
        if cur["status"] in ("reviewed", "closed"):
            return cur
        out = self.set_status(sid, "reviewed")
        self._update_blob(sid, {"finish_reason": reason})
        return out

    def set_case_ref(self, sid: str, case_ref: str | None) -> dict:
        c = check_case_ref(case_ref) if case_ref else None
        self.get(sid)  # ownership + 404 path
        if self.get(sid)["status"] == "closed":
            raise StateError("session is closed")
        self._update_blob(sid, {"case_ref": c})
        return self.get(sid)

    # ---- turns (the encrypted transcript: question, answer, ts)
    def _counts(self, sid: str) -> tuple[int, int]:
        row = self.con.execute(
            "SELECT COUNT(*) AS n,"
            " SUM(CASE WHEN answered=1 THEN 1 ELSE 0 END) AS a"
            " FROM interview_turns WHERE session_id=? AND user_id=?",
            (sid, self.uid),
        ).fetchone()
        return row["n"], row["a"] or 0

    def ask(self, sid: str, question: str, source: str, model: str | None) -> dict:
        """Record exactly ONE new pending question. Status must allow asking,
        and no other question may be waiting: two requests asking at once
        (a lost reply and "carry on", two tabs) leave one question, not an
        unanswerable second one (ERRATA E41)."""
        if source not in SOURCES:
            raise BadParam("source must be ai or static")
        sess = self.get(sid)
        if sess["status"] not in ("open", "in_progress"):
            raise StateError(f"cannot ask in state {sess['status']}")
        q = clamp_question(question)
        tid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json(
            {"question": q, "answer": None, "source": source,
             "model": model, "asked_at": now, "answered_at": None},
            self._aad_turn(tid, sid),
        )
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            if self.con.execute(
                    "SELECT 1 FROM interview_turns WHERE session_id=? AND user_id=?"
                    " AND answered=0 LIMIT 1", (sid, self.uid)).fetchone():
                raise StateError("a question is already waiting for its answer")
            idx = self._counts(sid)[0]
            self.con.execute(
                "INSERT INTO interview_turns(id, user_id, session_id, idx,"
                " answered, turn_enc, created) VALUES(?,?,?,?,?,?,?)",
                (tid, self.uid, sid, idx, 0, blob, now),
            )
            self.con.execute(
                "UPDATE interview_sessions SET updated=? WHERE id=? AND user_id=?",
                (now, sid, self.uid),
            )
        self._update_blob(sid, {"last_source": source, "last_model": model})
        return self.turn(sid, tid)

    def pending(self, sid: str) -> dict | None:
        row = self.con.execute(
            "SELECT * FROM interview_turns WHERE session_id=? AND user_id=?"
            " AND answered=0 ORDER BY idx DESC LIMIT 1",
            (sid, self.uid),
        ).fetchone()
        return self._decrypt_turn(row) if row else None

    def _decrypt_turn(self, row) -> dict:
        obj = self.ukey.open_json(
            row["turn_enc"], self._aad_turn(row["id"], row["session_id"])
        )
        out = {
            "id": row["id"],
            "session_id": row["session_id"],
            "idx": row["idx"],
            "question": obj.get("question", ""),
            "answer": obj.get("answer"),
            "source": obj.get("source"),
            "model": obj.get("model"),
            "asked_at": obj.get("asked_at"),
            "answered_at": obj.get("answered_at"),
        }
        return out

    def turn(self, sid: str, tid: str) -> dict:
        row = self.con.execute(
            "SELECT * FROM interview_turns WHERE id=? AND session_id=?"
            " AND user_id=?",
            (tid, sid, self.uid),
        ).fetchone()
        if row is None:
            raise NotFound("no such turn")
        return self._decrypt_turn(row)

    def transcript(self, sid: str) -> list[dict]:
        self.get(sid)  # ownership + 404 path
        rows = self.con.execute(
            "SELECT * FROM interview_turns WHERE session_id=? AND user_id=?"
            " ORDER BY idx ASC",
            (sid, self.uid),
        ).fetchall()
        return [self._decrypt_turn(r) for r in rows]

    def answer_pending(self, sid: str, answer: str, turn_id: str | None = None) -> dict:
        """Answer the pending question (exactly one). open -> in_progress.

        `turn_id`: the question the person saw and answered. When it is not
        the one waiting now, nothing is stored (Stale): an answer is never
        filed under a question the person did not see (ERRATA E41)."""
        a = check_answer(answer)
        sess = self.get(sid)
        if sess["status"] not in ("open", "in_progress"):
            raise StateError(f"cannot answer in state {sess['status']}")
        pend = self.pending(sid)
        if turn_id is not None and (pend is None or pend["id"] != turn_id):
            raise Stale("that question was already answered")
        if pend is None:
            raise StateError("no pending question to answer")
        now = db_mod.now_iso()
        blob = self.ukey.seal_json(
            {**{k: pend.get(k) for k in
                ("question", "source", "model", "asked_at")},
             "answer": a, "answered_at": now},
            self._aad_turn(pend["id"], sid),
        )
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE interview_turns SET turn_enc=?, answered=1, created=?"
                " WHERE id=? AND session_id=? AND user_id=? AND answered=0",
                (blob, now, pend["id"], sid, self.uid),
            )
            if cur.rowcount != 1:
                if turn_id is not None:
                    raise Stale("that question was already answered")
                raise StateError("no pending question to answer")
        if sess["status"] == "open":
            self.set_status(sid, "in_progress")
        return self.turn(sid, pend["id"])

    # ---- review notes (author = the account the owner shared the session
    #      with, see sharing.py; the owner keeps ownership of the row)
    def add_review(self, sid: str, note: str,
                   author_id: str | None = None) -> dict:
        n = check_note(note)
        self.get(sid)
        author = author_id or self.uid
        rid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json({"note": n, "author": author},
                                   self._aad_review(rid, sid))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO interview_reviews(id, session_id, owner_id,"
                " rev_enc, created) VALUES(?,?,?,?,?)",
                (rid, sid, self.uid, blob, now),
            )
            self.con.execute(
                "UPDATE interview_sessions SET updated=? WHERE id=? AND user_id=?",
                (now, sid, self.uid),
            )
        return {"id": rid, "session_id": sid, "note": n,
                "author": author, "created": now}

    def reviews(self, sid: str) -> list[dict]:
        self.get(sid)
        rows = self.con.execute(
            "SELECT * FROM interview_reviews WHERE session_id=? AND owner_id=?"
            " ORDER BY created ASC, id ASC",
            (sid, self.uid),
        ).fetchall()
        out = []
        for r in rows:
            obj = self.ukey.open_json(
                r["rev_enc"], self._aad_review(r["id"], sid)
            )
            out.append({"id": r["id"], "session_id": sid,
                        "note": obj.get("note", ""),
                        "author": obj.get("author", r["owner_id"]),
                        "created": r["created"]})
        return out

    # ---- aggregates (card + page head)
    def counts(self) -> dict:
        sess = self.list()
        turns = self.con.execute(
            "SELECT COUNT(*) AS asked,"
            " SUM(CASE WHEN answered=1 THEN 1 ELSE 0 END) AS answered"
            " FROM interview_turns WHERE user_id=?",
            (self.uid,),
        ).fetchone()
        by = {s: 0 for s in STATES}
        for x in sess:
            by[x["status"]] += 1
        return {
            "sessions": len(sess),
            "open": by["open"],
            "in_progress": by["in_progress"],
            "awaiting_review": by["reviewed"],
            "closed": by["closed"],
            "questions_asked": turns["asked"],
            "questions_answered": turns["answered"] or 0,
            "last_activity": max((x["updated"] for x in sess), default=None),
        }


# --------------------------------------------------------- export builders
def build_transcript_json(sess: dict, turns: list[dict], reviews: list[dict]) -> bytes:
    """E1/export: deterministic, network-free transcript dump."""
    out = {
        "session": {k: sess.get(k) for k in
                    ("id", "topic", "status", "case_ref", "finish_reason",
                     "asked", "answered", "created", "updated")},
        "turns": [
            {k: t.get(k) for k in
             ("idx", "question", "answer", "source", "model",
              "asked_at", "answered_at")}
            for t in turns
        ],
        "clinician_reviews": [
            {k: r.get(k) for k in ("note", "created")} for r in reviews
        ],
    }
    return json.dumps(out, indent=2, ensure_ascii=True).encode("utf-8")


_STATUS_WORDS = {
    "open": "started, no answers yet",
    "in_progress": "in progress",
    "reviewed": "finished, waiting for a clinician to read it",
    "closed": "read by a clinician and closed",
}
_FINISH_WORDS = {
    "user_done": "you said you were done",
    "max_turns": "all the questions for this interview were asked",
    "model_complete": "the AI had no more questions",
    "static_exhausted": "all the standard questions were asked",
    "manual": "you ended the interview",
}


def build_transcript_txt(sess: dict, turns: list[dict], reviews: list[dict]) -> bytes:
    """The transcript a person downloads and may hand to their care team:
    plain header lines, then every question and answer in order."""
    status = _STATUS_WORDS.get(sess["status"], sess["status"])
    why = _FINISH_WORDS.get(sess.get("finish_reason") or "")
    lines = [
        "BALM interview transcript",
        f"Topic: {sess['topic']}",
        f"Status: {status}" + (f" ({why})" if why else ""),
        "Linked to a case: " + ("yes" if sess.get("case_ref") else "no"),
        f"Reference: interview {sess['id']}"
        + (f", case {sess['case_ref']}" if sess.get("case_ref") else ""),
        "",
    ]
    for t in turns:
        tag = "standard question" if t.get("source") == "static" else (t.get("source") or "?")
        if t.get("model"):
            tag += f" · {t['model']}"
        lines.append(f"Q{t['idx'] + 1} [{tag}] {t['question']}")
        lines.append(f"A{t['idx'] + 1}: {t['answer'] if t.get('answer') else '(not answered)'}")
    if reviews:
        lines += ["", "Clinician review notes:"]
        lines += [f"- ({r['created']}) {r['note']}" for r in reviews]
    return "\n".join(lines).encode("utf-8")


MIGRATIONS: list[tuple[int, str]] = [
    (1, """
     CREATE TABLE interview_sessions(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       status TEXT NOT NULL DEFAULT 'open',
       sess_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL)"""),
    (2, """
     CREATE TABLE interview_turns(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       session_id TEXT NOT NULL REFERENCES interview_sessions(id) ON DELETE CASCADE,
       idx INTEGER NOT NULL,
       answered INTEGER NOT NULL DEFAULT 0,
       turn_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       UNIQUE(session_id, idx))"""),
    (3, """
     CREATE TABLE interview_reviews(
       id TEXT PRIMARY KEY,
       session_id TEXT NOT NULL REFERENCES interview_sessions(id) ON DELETE CASCADE,
       owner_id TEXT NOT NULL,
       rev_enc BLOB NOT NULL,
       created TEXT NOT NULL)"""),
    (4, """
     CREATE INDEX interview_turns_by_session
       ON interview_turns(user_id, session_id)"""),
    (5, """
     CREATE INDEX interview_sessions_by_user
       ON interview_sessions(user_id, status)"""),
]
