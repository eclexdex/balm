"""balm.lanes.helper.store — saved helper chats and support requests (ERRATA E40).

Chats (`helper_threads`) are sealed with the person's own key: only they (and
their export) can read them, and deleting the account shreds them. A support
request (`helper_support`) is something the person chose to send to the
people who run this BALM, so it is sealed with the server's master key, which
the admin console can open; what it holds is only what the person wrote, the
page they were on and, when they ticked the box, that chat.
"""
from __future__ import annotations

import json
import re
import secrets

from balm.core import crypto
from balm.core import db as db_mod
from balm.core.crypto import require_active_user

ID_RE = re.compile(r"^[0-9a-f]{16}$")
LIST_CAP = 200            # chats listed (newest first)
TITLE_CHARS = 80
SUPPORT_TEXT_CHARS = 8000
REPLY_CHARS = 8000
SUPPORT_STATES = ("open", "answered", "closed")

MIGRATIONS: list[tuple[int, str]] = [
    (1, """
     CREATE TABLE helper_threads(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL,
       body_enc BLOB NOT NULL)"""),
    (2, """
     CREATE INDEX helper_threads_by_user ON helper_threads(user_id, updated)"""),
    (3, """
     CREATE TABLE helper_support(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL,
       status TEXT NOT NULL,
       unread INTEGER NOT NULL DEFAULT 0,
       body_enc BLOB NOT NULL,
       CHECK (status IN ('open','answered','closed')))"""),
    (4, """
     CREATE INDEX helper_support_by_user ON helper_support(user_id, updated)"""),
]


class NotFound(Exception):
    pass


def new_id() -> str:
    return secrets.token_hex(8)


def check_id(value) -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise NotFound("not found")
    return value


def title_of(messages: list[dict]) -> str:
    first = next((m["content"] for m in messages if m.get("role") == "user"), "") or "Chat"
    first = " ".join(first.split())
    return first if len(first) <= TITLE_CHARS else first[:TITLE_CHARS - 1].rstrip() + "…"


class Threads:
    """One person's saved chats."""

    def __init__(self, user_id: str, con, ukey):
        self.uid, self.con, self.ukey = user_id, con, ukey

    def _aad(self, tid: str) -> str:
        return f"helper_thread:{tid}:{self.uid}"

    def _row(self, tid: str):
        return self.con.execute("SELECT * FROM helper_threads WHERE id=? AND user_id=?",
                                (check_id(tid), self.uid)).fetchone()

    def get(self, tid: str) -> dict:
        row = self._row(tid)
        if row is None:
            raise NotFound("not found")
        body = self.ukey.open_json(row["body_enc"], self._aad(row["id"]))
        return {"id": row["id"], "created": row["created"], "updated": row["updated"],
                "title": body.get("title") or "Chat", "messages": body.get("messages") or []}

    def save(self, tid: str | None, messages: list[dict]) -> str:
        """Store the whole conversation as it now stands; a new id when `tid`
        is None (or not an id at all). NotFound when `tid` names a chat that
        is gone (deleted while its turn ran) or never was theirs: a deleted
        chat is never brought back (ERRATA E41)."""
        now = db_mod.now_iso()
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            row = self._row(tid) if isinstance(tid, str) and ID_RE.fullmatch(tid) else None
            if row is None and isinstance(tid, str) and ID_RE.fullmatch(tid):
                raise NotFound("not found")
            if row is None:
                tid = new_id()
                body = {"title": title_of(messages), "messages": messages}
                self.con.execute("INSERT INTO helper_threads(id, user_id, created, updated, body_enc)"
                                 " VALUES(?,?,?,?,?)",
                                 (tid, self.uid, now, now, self.ukey.seal_json(body, self._aad(tid))))
            else:
                old = self.ukey.open_json(row["body_enc"], self._aad(tid))
                body = {"title": old.get("title") or title_of(messages), "messages": messages}
                self.con.execute("UPDATE helper_threads SET updated=?, body_enc=? WHERE id=? AND user_id=?",
                                 (now, self.ukey.seal_json(body, self._aad(tid)), tid, self.uid))
        return tid

    def list(self, *, offset: int = 0, limit: int | None = LIST_CAP) -> list[dict]:
        """Their chats, newest first: `limit` of them from `offset` (every one
        with limit=None)."""
        rows = self.con.execute("SELECT * FROM helper_threads WHERE user_id=? ORDER BY updated DESC, id"
                                " LIMIT ? OFFSET ?",
                                (self.uid, -1 if limit is None else limit, max(0, offset))).fetchall()
        out = []
        for row in rows:
            try:
                body = self.ukey.open_json(row["body_enc"], self._aad(row["id"]))
            except crypto.CryptoError:
                continue
            out.append({"id": row["id"], "title": body.get("title") or "Chat", "updated": row["updated"],
                        "messages": len(body.get("messages") or [])})
        return out

    def delete(self, tid: str) -> None:
        with db_mod.tx(self.con):
            n = self.con.execute("DELETE FROM helper_threads WHERE id=? AND user_id=?",
                                 (check_id(tid), self.uid)).rowcount
        if n != 1:
            raise NotFound("not found")

    def count(self) -> int:
        return self.con.execute("SELECT COUNT(*) FROM helper_threads WHERE user_id=?", (self.uid,)).fetchone()[0]

    def all(self) -> list[dict]:
        """Every saved chat, whole (the account export: none is left out)."""
        return [self.get(t["id"]) for t in self.list(limit=None)]


# ------------------------------------------------------------------ support
def _support_aad(sid: str) -> str:
    return f"helper_support:{sid}"


def _seal(sid: str, body: dict) -> bytes:
    return crypto.master_seal(json.dumps(body, ensure_ascii=False).encode("utf-8"), _support_aad(sid))


def _open(row) -> dict:
    return json.loads(crypto.master_open(bytes(row["body_enc"]), _support_aad(row["id"])).decode("utf-8"))


def support_public(row, *, for_admin: bool) -> dict:
    body = _open(row)
    out = {"id": row["id"], "created": row["created"], "updated": row["updated"], "status": row["status"],
           "text": body.get("text") or "", "page": body.get("page") or {},
           "replies": body.get("replies") or [], "chat_included": bool(body.get("chat"))}
    if for_admin:
        out["chat"] = body.get("chat") or []
        out["user_id"] = row["user_id"]
    else:
        # `unread` counts the replies not yet shown to the person (it was a
        # yes/no: a second answer before they looked was never shown, E41)
        out["unread"] = bool(row["unread"])
        out["unseen"] = min(int(row["unread"] or 0), len(out["replies"]))
    return out


def support_add(con, user_id: str, *, text: str, page: dict, chat: list[dict] | None) -> str:
    sid = new_id()
    now = db_mod.now_iso()
    body = {"text": text[:SUPPORT_TEXT_CHARS], "page": page, "chat": chat or [], "replies": []}
    with db_mod.tx(con):
        require_active_user(user_id, con)
        con.execute("INSERT INTO helper_support(id, user_id, created, updated, status, unread, body_enc)"
                    " VALUES(?,?,?,?,?,0,?)", (sid, user_id, now, now, "open", _seal(sid, body)))
    return sid


def support_mine(con, user_id: str) -> list[dict]:
    rows = con.execute("SELECT * FROM helper_support WHERE user_id=? ORDER BY updated DESC LIMIT ?",
                       (user_id, LIST_CAP)).fetchall()
    return [support_public(r, for_admin=False) for r in rows]


def support_seen(con, user_id: str, seen: dict[str, int] | None = None) -> int:
    """Mark replies as shown: every reply of every request (`seen` None), or,
    per request id, the first n replies (the page says how many it drew, so a
    reply that came meanwhile stays unseen). -> requests changed."""
    with db_mod.tx(con):
        if seen is None:
            return con.execute("UPDATE helper_support SET unread=0 WHERE user_id=? AND unread>0",
                               (user_id,)).rowcount
        n = 0
        for sid, shown in seen.items():
            if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
                continue
            row = con.execute("SELECT * FROM helper_support WHERE id=? AND user_id=?", (sid, user_id)).fetchone()
            if row is None:
                continue
            left = max(0, len(_open(row).get("replies") or []) - shown)
            if left != row["unread"]:
                con.execute("UPDATE helper_support SET unread=? WHERE id=? AND user_id=?", (left, sid, user_id))
                n += 1
        return n


def support_delete(con, user_id: str, sid: str) -> None:
    """The person withdraws their own request (and the chat they sent with
    it): the people who run BALM no longer see it (ERRATA E41)."""
    with db_mod.tx(con):
        n = con.execute("DELETE FROM helper_support WHERE id=? AND user_id=?", (check_id(sid), user_id)).rowcount
    if n != 1:
        raise NotFound("not found")


def support_inbox(con) -> list[dict]:
    rows = con.execute(
        "SELECT * FROM helper_support ORDER BY CASE status WHEN 'open' THEN 0 WHEN 'answered' THEN 1 ELSE 2 END,"
        " updated DESC LIMIT 500").fetchall()
    return [support_public(r, for_admin=True) for r in rows]


def support_reply(con, sid: str, *, text: str | None, close: bool, by_name: str) -> dict:
    with db_mod.tx(con):
        row = con.execute("SELECT * FROM helper_support WHERE id=?", (check_id(sid),)).fetchone()
        if row is None:
            raise NotFound("not found")
        body = _open(row)
        unread = row["unread"]
        if text:
            body.setdefault("replies", []).append({"by": by_name[:80] or "BALM support",
                                                   "text": text[:REPLY_CHARS], "at": db_mod.now_iso()})
            unread = int(unread or 0) + 1  # every answer is shown, not only the last (E41)
        status = "closed" if close else ("answered" if text else row["status"])
        con.execute("UPDATE helper_support SET updated=?, status=?, unread=?, body_enc=? WHERE id=?",
                    (db_mod.now_iso(), status, unread, _seal(sid, body), sid))
        row = con.execute("SELECT * FROM helper_support WHERE id=?", (sid,)).fetchone()
    return support_public(row, for_admin=True)


def export_text(threads: list[dict], requests: list[dict]) -> bytes:
    """The helper chats and support requests as plain text for the account
    export (text, not JSON: an AI-written reply must never come back to a
    model as if it were a record)."""
    lines = ["BALM helper - your chats and support requests (decrypted for export)",
             "The helper's replies are AI-written. They are not part of your medical record.", ""]
    if not threads and not requests:
        lines.append("No chats saved.")
    for t in threads:
        lines.append(f"== Chat: {t['title']} (started {t['created'][:16].replace('T', ' ')} UTC)")
        for m in t["messages"]:
            lines.append(("You: " if m.get("role") == "user" else "Helper: ") + str(m.get("content") or ""))
        lines.append("")
    for r in requests:
        lines.append(f"== Support request {r['created'][:16].replace('T', ' ')} UTC ({r['status']})")
        lines.append("You wrote: " + r["text"])
        for rep in r["replies"]:
            lines.append(f"{rep.get('by') or 'Support'} replied: {rep.get('text') or ''}")
        lines.append("")
    return ("\n".join(lines) + "\n").encode("utf-8")
