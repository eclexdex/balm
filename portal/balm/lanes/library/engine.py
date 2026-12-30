"""balm.lanes.library.engine — Medical Library card (CONTRACT §8, ERRATA E11).

Pure library: input validators, the encrypted personal-library store and the
citation export builders. No Starlette, no network, no clock reads beyond
db.now_iso() timestamps.

Privacy model: only bookkeeping is plaintext (ids, user_id,
created/updated); every readable field — title, journal, year, authors,
tags, snippet, citations, and note bodies — lives in an AES-GCM JSON blob
sealed with the owner's UDK and an AAD that binds row id + user id + (notes)
item id. Which paper a person saved is sealed too (security review H5,
2026-11-10; balm.lanes.atrest): the paper's id is in `facts_enc`, and a keyed
tag (`doc_tag`) finds a saved paper again and refuses a second copy. The old
`doc_id` column is NOT NULL and UNIQUE per person from version 1, so it holds
the row's own id; the database refuses anything else. Ownership is enforced
in every WHERE clause: another member's row is a miss (NotFound), never a
403 (CONTRACT §3 blob convention).
"""
from __future__ import annotations

import json
import re
import secrets
import sqlite3

from balm.core import db as db_mod
from balm.core.crypto import require_active_user
from balm.lanes import atrest

# --------------------------------------------------------------- constants
DOC_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}$")
TAG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,23}$")

QUERY_MAX = 300
K_MIN, K_MAX, K_DEFAULT = 1, 25, 10
YEAR_MIN, YEAR_MAX = 1900, 2100   # the "published in or after" search filter
# A saved paper's year: the index holds papers from before 1900, and a paper
# the search shows can be saved with the year it shows (ERRATA E41). The
# Literature team takes four-digit years from 1000 too.
PAPER_YEAR_MIN = 1000
TAGS_MAX = 12
TITLE_MAX = 512
JOURNAL_MAX = 256
AUTHORS_MAX = 1024
SNIPPET_MAX = 2048
CITATION_MAX = 4096
NOTE_MAX = 20000

META_FIELDS = {  # updatable encrypted fields -> max length
    "title": TITLE_MAX,
    "journal": JOURNAL_MAX,
    "authors": AUTHORS_MAX,
    "snippet": SNIPPET_MAX,
    "citation_ama": CITATION_MAX,
    "citation_bibtex": CITATION_MAX,
}


class BadParam(ValueError):
    """Input rejected before any storage or network call (-> 400)."""


class NotFound(Exception):
    """Row miss: unknown id OR another member's row (-> 404, never 403)."""


class Duplicate(Exception):
    """doc_id already in this member's library (-> 409)."""


# -------------------------------------------------------------- validators
def check_query(v) -> str:
    if not isinstance(v, str):
        raise BadParam("query must be a string")
    q = v.strip()
    if not (2 <= len(q) <= QUERY_MAX):
        raise BadParam(f"query must be 2..{QUERY_MAX} chars")
    return q


def check_k(v) -> int:
    if v is None:
        return K_DEFAULT
    if isinstance(v, bool) or isinstance(v, float):
        raise BadParam("k must be an integer")
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise BadParam("k must be an integer") from None
    if not (K_MIN <= n <= K_MAX):
        raise BadParam(f"k must be {K_MIN}..{K_MAX}")
    return n


def check_min_year(v) -> int | None:
    if v in (None, ""):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise BadParam("min_year must be an integer") from None
    if not (YEAR_MIN <= n <= YEAR_MAX):
        raise BadParam(f"min_year must be {YEAR_MIN}..{YEAR_MAX}")
    return n


def check_doc_id(v) -> str:
    if not isinstance(v, str):
        raise BadParam("doc_id must be a string")
    d = v.strip()
    if not DOC_ID_RE.fullmatch(d):
        raise BadParam("doc_id charset is [A-Za-z0-9._:/-], 1..64 chars")
    return d


def check_format(v) -> str:
    f = (v or "bibtex").strip().lower()
    if f not in ("bibtex", "ama"):
        raise BadParam("format must be bibtex or ama")
    return f


def check_tags(v) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list):
        raise BadParam("tags must be a list")
    if len(v) > TAGS_MAX:
        raise BadParam(f"at most {TAGS_MAX} tags")
    out: list[str] = []
    for t in v:
        if not isinstance(t, str):
            raise BadParam("each tag must be a string")
        tt = t.strip().lower()
        if not TAG_RE.fullmatch(tt):
            raise BadParam("tag charset is [a-z0-9._-], 1..24 chars")
        if tt not in out:
            out.append(tt)
    return out


def check_note(v) -> str:
    if not isinstance(v, str):
        raise BadParam("body must be a string")
    b = v.strip()
    if not (1 <= len(b) <= NOTE_MAX):
        raise BadParam(f"note must be 1..{NOTE_MAX} chars")
    return b


def check_meta(meta: dict) -> dict:
    """Validate + clamp a save/update payload's encrypted fields.

    An explicit "" CLEARS a stored field (update semantics); an absent key
    leaves it untouched.
    """
    out: dict = {}
    for key, cap in META_FIELDS.items():
        if key not in meta:
            continue
        v = meta.get(key)
        if v is None:
            continue
        if v == "":
            out[key] = ""  # explicit clear
            continue
        if not isinstance(v, str):
            raise BadParam(f"{key} must be a string")
        v = v.strip()
        if len(v) > cap:
            v = v[:cap]
        if v:
            out[key] = v
    year = meta.get("year")
    if year not in (None, ""):
        try:
            out["year"] = int(year)
        except (TypeError, ValueError):
            raise BadParam("year must be an integer") from None
        if not (PAPER_YEAR_MIN <= out["year"] <= YEAR_MAX):
            raise BadParam(f"year must be {PAPER_YEAR_MIN}..{YEAR_MAX}")
    score = meta.get("score")
    if score not in (None, ""):
        try:
            out["score"] = max(0.0, min(1.0, float(score)))
        except (TypeError, ValueError):
            raise BadParam("score must be a number") from None
    out["tags"] = check_tags(meta.get("tags"))
    return out


# ------------------------------------------------------------------ store
def _new_id() -> str:
    return secrets.token_hex(8)


class Store:
    """All personal-library storage for ONE member (user_id binds ownership)."""

    def __init__(self, user_id: str, con, ukey):
        self.uid = user_id
        self.con = con
        self.ukey = ukey

    # ---- AADs bind the row to its owner (and, for notes, to their item)
    def _aad_item(self, iid: str) -> str:
        return f"library_item:{iid}:{self.uid}"

    def _aad_note(self, nid: str, iid: str) -> str:
        return f"library_note:{nid}:{self.uid}:{iid}"

    # ---- the paper's id is sealed; a keyed tag finds it (the doc_id column
    # holds the row's own id)
    def _doc_id(self, row) -> str:
        return atrest.open_facts(self.ukey, "library", "items", self.uid,
                                 row["id"], row["facts_enc"])["doc_id"]

    def _doc_tag(self, doc_id: str, *, create: bool):
        """None on a read when the person has saved nothing yet (a read
        never makes the tag key)."""
        key = atrest.index_key(self.con, self.ukey, self.uid, "library",
                               create=create)
        return atrest.tag(key, "doc_id", doc_id) if key else None

    # ---- items
    def save(self, meta: dict) -> dict:
        doc_id = check_doc_id(meta.get("doc_id"))
        clean = check_meta(meta)
        existing = self.find_by_doc_id(doc_id)
        if existing is not None:
            raise Duplicate(doc_id)
        iid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json(
            {"doc_id": doc_id, **clean}, self._aad_item(iid)
        )
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            try:
                # the unique index on (user_id, doc_tag) refuses a second copy
                self.con.execute(
                    "INSERT INTO library_items(id, user_id, doc_id, meta_enc,"
                    " facts_enc, doc_tag, created, updated)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    (iid, self.uid, iid, blob,
                     atrest.seal(self.ukey, "library", "items", self.uid, iid,
                                 {"doc_id": doc_id}),
                     self._doc_tag(doc_id, create=True), now, now),
                )
            except sqlite3.IntegrityError as e:
                raise Duplicate(doc_id) from e
        return self.get(iid)

    def _decrypt_item(self, row) -> dict:
        obj = self.ukey.open_json(row["meta_enc"], self._aad_item(row["id"]))
        return {
            "id": row["id"],
            "doc_id": self._doc_id(row),
            "title": obj.get("title", ""),
            "journal": obj.get("journal", ""),
            "year": obj.get("year"),
            "authors": obj.get("authors", ""),
            "tags": obj.get("tags", []),
            "snippet": obj.get("snippet", ""),
            "citation_ama": obj.get("citation_ama", ""),
            "citation_bibtex": obj.get("citation_bibtex", ""),
            "score": obj.get("score"),
            "created": row["created"],
            "updated": row["updated"],
        }

    def _get_row(self, item_id: str):
        return self.con.execute(
            "SELECT * FROM library_items WHERE id=? AND user_id=?",
            (item_id, self.uid),
        ).fetchone()

    def get(self, item_id: str) -> dict:
        row = self._get_row(item_id)
        if row is None:
            raise NotFound("no such library item")
        return self._decrypt_item(row)

    def find_by_doc_id(self, doc_id: str) -> dict | None:
        tag = self._doc_tag(doc_id, create=False)
        if tag is None:
            return None
        row = self.con.execute(
            "SELECT * FROM library_items WHERE user_id=? AND doc_tag=?",
            (self.uid, tag),
        ).fetchone()
        return self._decrypt_item(row) if row else None

    def list(self, *, q: str | None = None, tag: str | None = None) -> list[dict]:
        """Every saved paper, newest first. Nothing is cut: the filters read
        sealed fields, so they run after the read, and a ceiling on the read
        hid the oldest papers from the shelf, the filters, the counts and the
        exports while "already saved" still refused them (ERRATA E41)."""
        rows = self.con.execute(
            "SELECT * FROM library_items WHERE user_id=?"
            " ORDER BY created DESC, id DESC",
            (self.uid,),
        ).fetchall()
        items = [self._decrypt_item(r) for r in rows]
        needle = (q or "").strip().lower()
        tagf = (tag or "").strip().lower() or None
        out = []
        for it in items:
            if tagf and tagf not in it["tags"]:
                continue
            if needle:
                hay = " ".join(
                    [it["title"], it["journal"], it["authors"], " ".join(it["tags"])]
                ).lower()
                if needle not in hay:
                    continue
            out.append(it)
        return out

    def update(self, item_id: str, changes: dict) -> dict:
        current = self.get(item_id)  # ownership + 404 path
        allowed = META_FIELDS.keys() | {"tags", "year", "score"}
        clean = check_meta({**current, **{k: v for k, v in changes.items()
                                          if k in allowed}})
        merged = {**current, **clean}  # present keys overwrite (tags=[] clears)
        blob = self.ukey.seal_json(
            {k: merged.get(k, "") for k in
             ("doc_id", "title", "journal", "authors", "tags", "snippet",
              "citation_ama", "citation_bibtex", "year", "score")},
            self._aad_item(item_id),
        )
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE library_items SET meta_enc=?, updated=?"
                " WHERE id=? AND user_id=?",
                (blob, db_mod.now_iso(), item_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such library item")
        return self.get(item_id)

    def delete(self, item_id: str) -> None:
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "DELETE FROM library_items WHERE id=? AND user_id=?",
                (item_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such library item")

    # ---- notes (encrypted bodies, always scoped to owner AND item)
    def add_note(self, item_id: str, body: str) -> dict:
        if self._get_row(item_id) is None:
            raise NotFound("no such library item")
        clean = check_note(body)
        nid = _new_id()
        now = db_mod.now_iso()
        blob = self.ukey.seal_json({"body": clean}, self._aad_note(nid, item_id))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            self.con.execute(
                "INSERT INTO library_notes(id, user_id, item_id, body_enc,"
                " created, updated) VALUES(?,?,?,?,?,?)",
                (nid, self.uid, item_id, blob, now, now),
            )
        return {"id": nid, "item_id": item_id, "body": clean,
                "created": now, "updated": now}

    def _decrypt_note(self, row) -> dict:
        obj = self.ukey.open_json(
            row["body_enc"], self._aad_note(row["id"], row["item_id"])
        )
        return {"id": row["id"], "item_id": row["item_id"], "body": obj.get("body", ""),
                "created": row["created"], "updated": row["updated"]}

    def list_notes(self, item_id: str) -> list[dict]:
        if self._get_row(item_id) is None:
            raise NotFound("no such library item")
        rows = self.con.execute(
            "SELECT * FROM library_notes WHERE item_id=? AND user_id=?"
            " ORDER BY created DESC, id DESC",
            (item_id, self.uid),
        ).fetchall()
        return [self._decrypt_note(r) for r in rows]

    def note_counts(self) -> dict[str, int]:
        """item id -> number of notes, for this member's shelf listing."""
        rows = self.con.execute(
            "SELECT item_id, COUNT(*) AS n FROM library_notes WHERE user_id=?"
            " GROUP BY item_id",
            (self.uid,),
        ).fetchall()
        return {r["item_id"]: r["n"] for r in rows}

    def _note_row(self, note_id: str):
        return self.con.execute(
            "SELECT * FROM library_notes WHERE id=? AND user_id=?",
            (note_id, self.uid),
        ).fetchone()

    def update_note(self, note_id: str, body: str) -> dict:
        row = self._note_row(note_id)
        if row is None:
            raise NotFound("no such note")
        clean = check_note(body)
        blob = self.ukey.seal_json({"body": clean},
                                   self._aad_note(note_id, row["item_id"]))
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "UPDATE library_notes SET body_enc=?, updated=?"
                " WHERE id=? AND user_id=?",
                (blob, db_mod.now_iso(), note_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such note")
        out = self._note_row(note_id)
        return self._decrypt_note(out)

    def delete_note(self, note_id: str) -> None:
        with db_mod.tx(self.con):
            require_active_user(self.uid, self.con)
            cur = self.con.execute(
                "DELETE FROM library_notes WHERE id=? AND user_id=?",
                (note_id, self.uid),
            )
            if cur.rowcount != 1:
                raise NotFound("no such note")

    # ---- aggregates
    def counts(self) -> dict:
        items = self.list()
        notes = self.con.execute(
            "SELECT COUNT(*) AS n FROM library_notes WHERE user_id=?",
            (self.uid,),
        ).fetchone()["n"]
        tags = sorted({t for it in items for t in it["tags"]})
        last_item = items[0]["created"] if items else None
        last_note = self.con.execute(
            "SELECT MAX(updated) AS m FROM library_notes WHERE user_id=?",
            (self.uid,),
        ).fetchone()["m"]
        return {
            "items": len(items),
            "notes": notes,
            "tags": len(tags),
            "tag_list": tags[:12],
            "last_added": last_item,
            "last_note": last_note,
        }

    def all_notes(self) -> list[dict]:
        """Every note, oldest first, for the account export (ERRATA E33: it
        cuts nothing)."""
        rows = self.con.execute(
            "SELECT * FROM library_notes WHERE user_id=?"
            " ORDER BY created ASC, id ASC",
            (self.uid,),
        ).fetchall()
        return [self._decrypt_note(r) for r in rows]


# --------------------------------------------------------- export builders
def _bibtex_escape(s: str) -> str:
    return s.replace("\\", "\\textbackslash{}").replace("{", "\\{").replace("}", "\\}")


def local_bibtex(item: dict) -> str:
    """Locally-built entry from stored metadata (marked: not engine /cite)."""
    year = item.get("year") or "n.d."
    title = _bibtex_escape(item.get("title") or item["doc_id"])
    journal = _bibtex_escape(item.get("journal") or "unknown journal")
    author = _bibtex_escape(item.get("authors") or "Unknown")
    return (
        f"@article{{lib_{item['id']},\n"
        f"  title = {{{title}}},\n"
        f"  journal = {{{journal}}},\n"
        f"  author = {{{author}}},\n"
        f"  year = {{{year}}},\n"
        f"  note = {{built locally from saved metadata (engine /cite unavailable at save time)}}\n"
        f"}}"
    )


def local_ama(item: dict) -> str:
    year = item.get("year") or "n.d."
    parts = [
        (item.get("authors") or "Unknown").replace("\n", " ").strip(),
        (item.get("title") or item["doc_id"]).replace("\n", " ").strip() + ".",
        (item.get("journal") or "Unknown journal").replace("\n", " ").strip() + ".",
        f"{year}.",
        f"doc: {item['doc_id']}.",
        "[citation built locally from saved metadata]",
    ]
    return " ".join(p for p in parts if p)


def build_bibtex(items: list[dict], *, degraded: int = 0) -> bytes:
    head = "% BALM personal library export (bibtex)\n"
    if degraded:
        head += (f"% degraded: {degraded} entr(s) built locally"
                 " (engine /cite unavailable for them)\n")
    body = "\n\n".join(
        it.get("citation_bibtex") or local_bibtex(it) for it in items
    )
    return (head + body + "\n").encode("utf-8")


def build_ama(items: list[dict], *, degraded: int = 0) -> bytes:
    head = "BALM personal library export (AMA-style plain text)\n"
    if degraded:
        head += (f"degraded: {degraded} citation(s) built locally"
                 " (engine /cite unavailable for them)\n")
    lines = [f"{i + 1}. {it.get('citation_ama') or local_ama(it)}"
             for i, it in enumerate(items)]
    return (head + "\n".join(lines) + "\n").encode("utf-8")


def build_items_json(items: list[dict]) -> bytes:
    """E1 export: deterministic, network-free item dump (no note bodies)."""
    out = [
        {k: it.get(k) for k in
         ("doc_id", "title", "journal", "year", "authors", "tags",
          "created", "updated")}
        for it in items
    ]
    return json.dumps(out, indent=2, ensure_ascii=True).encode("utf-8")


def build_notes_txt(items: list[dict], notes: list[dict]) -> bytes:
    by_id = {it["id"]: it for it in items}
    lines = ["BALM personal library — reading notes (decrypted for export)", ""]
    for n in notes:
        it = by_id.get(n["item_id"])
        label = it["title"] if it else n["item_id"]
        lines += [f"== {label} [{it['doc_id'] if it else n['item_id']}]"
                  f" note {n['id']} ({n['created']})", n["body"], ""]
    return "\n".join(lines).encode("utf-8")


MIGRATIONS: list[tuple[int, str]] = [
    (1, """
     CREATE TABLE library_items(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       doc_id TEXT NOT NULL,
       meta_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL,
       UNIQUE(user_id, doc_id))"""),
    (2, """
     CREATE TABLE library_notes(
       id TEXT PRIMARY KEY,
       user_id TEXT NOT NULL,
       item_id TEXT NOT NULL REFERENCES library_items(id) ON DELETE CASCADE,
       body_enc BLOB NOT NULL,
       created TEXT NOT NULL,
       updated TEXT NOT NULL)"""),
    (3, """
     CREATE INDEX library_notes_by_item ON library_notes(user_id, item_id)"""),
    # Security review H5 (2026-11-10): which paper a person saved is sealed
    # (facts_enc) with a keyed tag whose unique index refuses a second copy.
    # doc_id stays (NOT NULL, UNIQUE per person since version 1) and holds
    # the row's own id; the triggers refuse anything else, or a row without
    # the sealed values. Rows from before are converted at start-up
    # (migrate_at_rest).
    (4, atrest.secrets_sql("library")),
    (5, """
     ALTER TABLE library_items ADD COLUMN facts_enc BLOB;
     ALTER TABLE library_items ADD COLUMN doc_tag BLOB;
     CREATE UNIQUE INDEX library_items_by_tag ON library_items(user_id, doc_tag);
     CREATE TRIGGER library_sealed_items_insert BEFORE INSERT ON library_items
     WHEN NEW.facts_enc IS NULL OR NEW.doc_tag IS NULL OR NEW.doc_id<>NEW.id
     BEGIN SELECT RAISE(ABORT, 'library_sealed_required'); END;
     CREATE TRIGGER library_sealed_items_update BEFORE UPDATE ON library_items
     WHEN NEW.facts_enc IS NULL OR NEW.doc_tag IS NULL OR NEW.doc_id<>NEW.id
     BEGIN SELECT RAISE(ABORT, 'library_sealed_required'); END;
     """),
]


# ------------------------------------------------- start-up backfill (H5)
def _convert_item(con, row, ukey) -> None:
    uid = row["user_id"]
    key = atrest.index_key(con, ukey, uid, "library", active_only=False)
    con.execute(
        "UPDATE library_items SET facts_enc=?, doc_tag=?, doc_id=id WHERE id=? AND user_id=?",
        (atrest.seal(ukey, "library", "items", uid, row["id"], {"doc_id": row["doc_id"]}),
         atrest.tag(key, "doc_id", row["doc_id"]), row["id"], uid))


AT_REST_STEPS = (
    atrest.Step("library_items", "facts_enc IS NULL", _convert_item),
)


def migrate_at_rest() -> int:
    """Lane start-up hook: seal the paper ids of rows written before version
    5. Returns how many rows were converted (0 on later starts)."""
    return atrest.backfill("library", AT_REST_STEPS)
