"""balm.lanes.ask.store — the card's own history, sealed per person.

One row per question (a turn). Turns that follow one another in a short
conversation share a thread id. Only structure is plain text: ids, the
owner, the outcome and the time. Everything a person can read (the
question, the answer's sentences, the excerpts it cites, the emergency
notice, what was searched) is sealed with the owner's key under an AAD that
binds the row id and the owner, like every other record text in BALM.
Ownership is in every WHERE clause: another member's row is a miss
(NotFound -> 404), never a 403.

Nothing here is a clinical record: an Ask turn is an AI-written summary of
records that live in other cards. It is never emitted to the timeline and
its export is plain text, so no other card can read it back as a record.
"""
from __future__ import annotations

import re
import secrets

from balm.core import db as db_mod
from balm.core.crypto import require_active_user

from .answer import OUTCOMES

ID_RE = re.compile(r"^[0-9a-f]{16}$")
THREAD_TURNS = 12        # a short conversation: questions in one thread
LIST_CAP = 200           # conversations listed
HISTORY_CAP = 2000       # turns kept per person; the oldest go when a new one would pass it
TITLE_CHARS = 120

MIGRATIONS: list[tuple[int, str]] = [
    (1, """
     CREATE TABLE ask_turns(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       thread_id TEXT NOT NULL,
       outcome TEXT NOT NULL,
       created TEXT NOT NULL,
       body_enc BLOB NOT NULL,
       CHECK (outcome IN ('answered','not_in_records','cannot_answer','emergency')))"""),
    (2, """
     CREATE INDEX ask_turns_by_thread
       ON ask_turns(user_id, thread_id, created)"""),
    (3, "CREATE TABLE ask_desk(user_id TEXT PRIMARY KEY, body_enc BLOB NOT NULL)"),
]


class NotFound(Exception):
    """Row miss: unknown id OR another member's row (-> 404, never 403)."""


class ThreadFull(Exception):
    """The conversation has reached THREAD_TURNS questions (-> 400)."""


def new_id() -> str:
    return secrets.token_hex(8)


def check_id(value) -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise NotFound("not found")
    return value


class Store:
    """All Ask storage for ONE member (user_id binds ownership)."""

    def __init__(self, user_id: str, con, ukey):
        self.uid = user_id
        self.con = con
        self.ukey = ukey

    def _aad(self, turn_id: str) -> str:
        return f"ask_turn:{turn_id}:{self.uid}"

    def _open(self, row) -> dict:
        body = self.ukey.open_json(row["body_enc"], self._aad(row["id"]))
        return {"id": row["id"], "thread_id": row["thread_id"], "outcome": row["outcome"],
                "asked_at": row["created"], **(body if isinstance(body, dict) else {})}

    # ------------------------------------------------------------- writes
    def add(self, thread_id: str | None, body: dict) -> dict:
        """Store one turn. `thread_id` None starts a conversation; otherwise it
        must be one of this person's (NotFound) with room left (ThreadFull)."""
        outcome = body.get("outcome")
        if outcome not in OUTCOMES:
            raise ValueError("unknown outcome")
        turn_id = new_id()
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            if thread_id is None:
                thread_id = new_id()
            else:
                n = self.con.execute(
                    "SELECT COUNT(*) FROM ask_turns WHERE user_id=? AND thread_id=?",
                    (self.uid, check_id(thread_id))).fetchone()[0]
                if n == 0:
                    raise NotFound("not found")
                if n >= THREAD_TURNS:
                    raise ThreadFull("this conversation is full")
            self.con.execute(
                "INSERT INTO ask_turns(id, user_id, thread_id, outcome, created, body_enc)"
                " VALUES(?,?,?,?,?,?)",
                (turn_id, self.uid, thread_id, outcome, db_mod.now_iso(),
                 self.ukey.seal_json(body, self._aad(turn_id))))
            extra = self.con.execute(
                "SELECT COUNT(*) FROM ask_turns WHERE user_id=?", (self.uid,)).fetchone()[0] - HISTORY_CAP
            if extra > 0:
                self.con.execute(
                    "DELETE FROM ask_turns WHERE id IN (SELECT id FROM ask_turns WHERE user_id=?"
                    " ORDER BY created, rowid LIMIT ?)", (self.uid, extra))
        return self.get(turn_id)

    def delete_turn(self, turn_id: str) -> dict:
        with db_mod.tx(self.con):
            row = self.con.execute(
                "SELECT id, thread_id FROM ask_turns WHERE id=? AND user_id=?",
                (check_id(turn_id), self.uid)).fetchone()
            if row is None:
                raise NotFound("not found")
            self.con.execute("DELETE FROM ask_turns WHERE id=? AND user_id=?", (row["id"], self.uid))
        return {"id": row["id"], "thread_id": row["thread_id"]}

    def delete_thread(self, thread_id: str) -> int:
        with db_mod.tx(self.con):
            n = self.con.execute(
                "DELETE FROM ask_turns WHERE thread_id=? AND user_id=?",
                (check_id(thread_id), self.uid)).rowcount
        if n == 0:
            raise NotFound("not found")
        return n

    def delete_all(self) -> int:
        with db_mod.tx(self.con):
            return self.con.execute("DELETE FROM ask_turns WHERE user_id=?", (self.uid,)).rowcount

    # -------------------------------------------------------------- reads
    def get(self, turn_id: str) -> dict:
        row = self.con.execute(
            "SELECT * FROM ask_turns WHERE id=? AND user_id=?", (check_id(turn_id), self.uid)).fetchone()
        if row is None:
            raise NotFound("not found")
        return self._open(row)

    def thread(self, thread_id: str) -> list[dict]:
        rows = self.con.execute(
            "SELECT * FROM ask_turns WHERE thread_id=? AND user_id=? ORDER BY created, rowid",
            (check_id(thread_id), self.uid)).fetchall()
        if not rows:
            raise NotFound("not found")
        return [self._open(r) for r in rows]

    def last_turn(self, thread_id: str) -> dict:
        return self.thread(thread_id)[-1]

    def threads(self, limit: int = LIST_CAP, before: str | None = None) -> list[dict]:
        """Conversations, newest first: the first question, how many
        questions, when the last one was asked and how it ended. `before`:
        the id of the last conversation already listed; the ones after it
        (NotFound when it is not this person's). At most LIST_CAP + 1, so a
        caller can tell whether more remain."""
        having, args = "", [self.uid]
        if before is not None:
            last = self.con.execute(
                "SELECT MAX(created) FROM ask_turns WHERE user_id=? AND thread_id=?",
                (self.uid, check_id(before))).fetchone()[0]
            if last is None:
                raise NotFound("not found")
            having = " HAVING MAX(created) < ? OR (MAX(created) = ? AND thread_id > ?)"
            args += [last, last, before]
        rows = self.con.execute(
            "SELECT thread_id, COUNT(*) AS n, MIN(created) AS first, MAX(created) AS last"
            " FROM ask_turns WHERE user_id=? GROUP BY thread_id" + having + " ORDER BY last DESC, thread_id LIMIT ?",
            (*args, max(1, min(int(limit), LIST_CAP + 1)))).fetchall()
        out = []
        for r in rows:
            first = self.con.execute(
                "SELECT * FROM ask_turns WHERE thread_id=? AND user_id=? ORDER BY created, rowid LIMIT 1",
                (r["thread_id"], self.uid)).fetchone()
            last = self.con.execute(
                "SELECT outcome FROM ask_turns WHERE thread_id=? AND user_id=? ORDER BY created DESC,"
                " rowid DESC LIMIT 1", (r["thread_id"], self.uid)).fetchone()
            question = str(self._open(first).get("question") or "")
            out.append({"thread_id": r["thread_id"], "turns": r["n"], "started": r["first"],
                        "last_asked": r["last"], "last_outcome": last["outcome"],
                        "question": question[:TITLE_CHARS] + ("…" if len(question) > TITLE_CHARS else "")})
        return out

    def all_turns(self) -> list[dict]:
        rows = self.con.execute(
            "SELECT * FROM ask_turns WHERE user_id=? ORDER BY created, rowid", (self.uid,)).fetchall()
        return [self._open(r) for r in rows]

    def summary(self) -> dict:
        """Counts for the home tile: this card's own table only, no decryption."""
        rows = self.con.execute(
            "SELECT outcome, COUNT(*) AS n, MAX(created) AS last FROM ask_turns WHERE user_id=?"
            " GROUP BY outcome", (self.uid,)).fetchall()
        counts = {r["outcome"]: r["n"] for r in rows}
        last = max((r["last"] for r in rows), default="")
        return {"questions": sum(counts.values()), "answered": counts.get("answered", 0),
                "not_in_records": counts.get("not_in_records", 0),
                "cannot_answer": counts.get("cannot_answer", 0), "emergency": counts.get("emergency", 0),
                "last_asked": last}


# ------------------------------------------------------------------ export
def public_turn(turn: dict) -> dict:
    """A stored turn as the page gets it (everything but the retrieval state
    kept for follow-ups)."""
    return {k: v for k, v in turn.items() if k not in ("in_view",)}


def export_text(turns: list[dict]) -> bytes:
    """The whole history as plain text for the account export (ERRATA E1).

    Text, not JSON, on purpose: other cards read a lane's exported JSON as the
    person's records, and an AI-written answer must never come back to a model
    as if it were one (the Medications card does the same with its check)."""
    lines = ["BALM Ask about my case — your questions and the answers (decrypted for export)",
             "Each answer is an AI-written summary of your own records at the time you asked. "
             "It is not medical advice and it is not part of your medical record.", ""]
    if not turns:
        lines.append("No questions asked.")
    thread = None
    for t in turns:
        if t["thread_id"] != thread:
            thread = t["thread_id"]
            lines += ["=" * 72, f"Conversation started {t['asked_at']}", ""]
        lines.append(f"[{t['asked_at']}] You asked: {t.get('question', '')}")
        emergency = t.get("emergency") or {}
        if emergency:
            if emergency.get("headline"):
                lines.append(f"  EMERGENCY NOTICE: {emergency['headline']}")
            lines.extend(f"  {line}" for line in emergency.get("lines") or [])
        refusal = t.get("refusal") or {}
        if refusal.get("text"):
            lines.append(f"  {refusal['text']}")
        sources = {s["key"]: s for s in t.get("sources") or []}
        if t.get("sentences"):
            if refusal:
                lines.append("  What your records say:")
            for s in t["sentences"]:
                cites = "; ".join(
                    f"{sources[k]['kind']}, {sources[k]['date'] or 'no date'}: {sources[k]['title']}"
                    for k in s.get("sources") or [] if k in sources)
                lines.append(f"  - {s['text']}" + (f"  [{cites}]" if cites else ""))
        elif t.get("text"):
            lines.append(f"  {t['text']}")
        for part in t.get("missing") or []:
            lines.append(f"  Your records here do not say: {part}")
        dropped = (t.get("dropped") or {}).get("count") or 0
        if dropped:
            lines.append(f"  ({dropped} sentence{'' if dropped == 1 else 's'} the AI wrote "
                         f"{'was' if dropped == 1 else 'were'} left out: your records did not back "
                         f"{'it' if dropped == 1 else 'them'}.)")
        searched = [f"{c['title']} ({c['records']})" for c in t.get("searched") or [] if c.get("state") == "searched"]
        if searched:
            lines.append("  Searched: " + ", ".join(searched))
        if t.get("note"):
            lines.append(f"  {t['note']}")
        lines.append("")
    return "\n".join(lines).encode("utf-8")
