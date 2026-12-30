"""balm.core.timeline — encrypted-timeline events (CONTRACT §3).

emit(user_id, *, card, kind, occurred_at, title, ref_type, ref_id) -> str id;
title stored encrypted. list(user_id, *, cards, since, until, limit) ->
decrypted events. Every lane emits one event per user-visible thing it creates,
and removes those events (remove) when it deletes the thing they point at.

When an event happened is sealed too (security review H5, 2026-11-10): lanes
pass clinical dates here (the day of a visit, a lab draw, a scan), so
occurred_at is kept in occurred_enc under the owner's key and the plain column
is always empty (the database refuses anything else, core migration 5). list()
and remove() open it and filter and order in memory, exactly as the SQL did;
callers see the same events in the same order.

What an event points at (ref_id) is plain only when it is an id BALM minted
itself: a row, a job, a stored file (is_minted). Anything else a lane hands in
came from outside: a trial number, a paper's id, a name someone typed. Which
trial or paper a person saved is health information, so such a reference is
kept in ref_enc under the owner's key and the plain column is empty (core
migration 7 refuses anything that does not look minted). No tag is kept for
it: remove() opens the few sealed references of that card and compares, so
nothing in the table says that two events point at the same thing.
tally / referring / orphaned / surplus / delete_ids are keyless helpers for the
operator's one-time orphan sweep (deploy/timeline_sweep.py); no lane calls them.
"""
from __future__ import annotations

import re

from . import crypto, db


def _norm_bound(v: str, end: bool) -> str:
    if len(v) == 10 and v[4] == "-" and "T" not in v:  # plain ISO date
        # keep the bare date for 'since' so date-only events on that day are
        # included ("2026-01-02" >= "2026-01-02" is True by prefix compare);
        # pad 'until' to the end of that day.
        return v + "T23:59:59" if end else v
    return v


def emit(
    user_id: str,
    *,
    card: str,
    kind: str,
    occurred_at: str,
    title: str,
    ref_type: str,
    ref_id: str,
) -> str:
    if not occurred_at or len(occurred_at) < 8:
        raise ValueError("occurred_at must be an ISO date or datetime")
    con = db.get_db()
    ukey = crypto.keyring.for_user(user_id)
    ref = "" if ref_id is None else str(ref_id)
    minted = is_minted(ref)
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        cur = con.execute(
            "INSERT INTO timeline_events(user_id, card, kind, occurred_at,"
            " title_enc, ref_type, ref_id, created) VALUES(?,?,?,'',?,?,?,?)",
            (
                user_id,
                card,
                kind,
                b"",
                ref_type,
                ref if minted else "",
                db.now_iso(),
            ),
        )
        tid = cur.lastrowid
        # the sealed values are bound to the row id, known only now
        con.execute(
            "UPDATE timeline_events SET title_enc=?, occurred_enc=?, ref_enc=? WHERE id=?",
            (ukey.seal(title.encode("utf-8"), f"timeline:{tid}"),
             ukey.seal(str(occurred_at).encode("utf-8"), _occurred_aad(tid)),
             None if minted or not ref else ukey.seal(ref.encode("utf-8"), _ref_aad(tid)),
             tid),
        )
    return str(tid)


def _occurred_aad(event_id) -> str:
    return f"timeline:{event_id}:occurred"


# An id BALM minted itself: secrets.token_hex(8..32) with an optional short
# prefix ("st_", "gf_", "j_"), or a records proposal id ("<document id>p<8
# hex>"). The same shape the audit registry calls REF (balm/core/audit_fields.py).
_MINTED = re.compile(r"(?:[a-z]{1,4}_)?[0-9a-f]{16,64}(?:p[0-9a-f]{8})?\Z")


def is_minted(ref_id) -> bool:
    """True when a reference is an id BALM made itself (it may stay plain)."""
    return isinstance(ref_id, str) and _MINTED.match(ref_id) is not None


def _ref_aad(event_id) -> str:
    return f"timeline:{event_id}:ref"


def _ref(ukey, row) -> str:
    """What one event points at: the plain minted id, or the sealed reference
    opened ("" when it cannot be opened, as an unreadable title is "")."""
    if row["ref_enc"] is None:
        return row["ref_id"]
    try:
        return ukey.open(row["ref_enc"], _ref_aad(row["id"])).decode("utf-8")
    except Exception:
        return ""


def _occurred(ukey, row) -> str:
    """When one event happened, opened. "" when it cannot be opened (as an
    unreadable title is ""): never read from the plain column."""
    try:
        return ukey.open(row["occurred_enc"], _occurred_aad(row["id"])).decode("utf-8")
    except Exception:
        return ""


def _sqlite_text_desc(events: list) -> list:
    """Events as ORDER BY occurred_at DESC, id DESC ordered them."""
    events.sort(key=lambda e: e["id"], reverse=True)
    events.sort(key=lambda e: e["occurred_at"], reverse=True)
    return events


def remove(
    user_id: str,
    *,
    card: str,
    ref_type: str,
    ref_id: str,
    kind: str | None = None,
    occurred_at: str | None = None,
    title: str | None = None,
    limit: int | None = None,
) -> int:
    """Delete this user's events that point at one record. A lane calls this
    when it deletes the record, so the timeline (and whatever reads it, such as
    the swarm's record picker) never offers a title with nothing behind it.

    `kind`, `occurred_at` and `title` (compared decrypted) narrow the match to
    the events of one deleted part of a record that still exists; `limit`
    removes at most that many, oldest first. Returns how many were removed.
    Only timeline rows go: the audit log keeps the lane's own delete entry.
    """
    if not (card and ref_type and ref_id):
        return 0  # never a broad delete by accident
    con = db.get_db()
    ref = str(ref_id)
    sealed_ref = not is_minted(ref)
    q = ("SELECT id, title_enc, occurred_enc, ref_id, ref_enc FROM timeline_events"
         " WHERE user_id=? AND card=? AND ref_type=?")
    args = [user_id, card, ref_type]
    if sealed_ref:
        # a reference from outside is sealed: every sealed reference of this
        # card and type is opened and compared below
        q += " AND ref_id='' AND ref_enc IS NOT NULL"
    else:
        q += " AND ref_id=?"
        args.append(ref)
    if kind is not None:
        q += " AND kind=?"
        args.append(kind)
    rows = con.execute(q + " ORDER BY id ASC", args).fetchall()
    ukey = None
    if title is not None or (rows and (occurred_at is not None or sealed_ref)):
        ukey = crypto.keyring.for_user(user_id)
    if sealed_ref:
        rows = [r for r in rows if _ref(ukey, r) == ref]
    if occurred_at is not None:
        # sealed: compared opened (an unreadable date is not a match)
        rows = [r for r in rows if r["occurred_enc"] is not None
                and _occurred(ukey, r) == occurred_at]
    if title is not None:
        kept = []
        for r in rows:
            try:
                same = ukey.open(r["title_enc"], f"timeline:{r['id']}").decode("utf-8") == title
            except Exception:
                same = False  # an unreadable title is not a match
            if same:
                kept.append(r)
        rows = kept
    if limit is not None:
        rows = rows[:max(0, limit)]
    if not rows:
        return 0
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        for r in rows:
            con.execute("DELETE FROM timeline_events WHERE id=? AND user_id=?",
                        (r["id"], user_id))
    return len(rows)


# ---- the operator's one-time orphan sweep (deploy/timeline_sweep.py) ----------
# These read plain columns only: never a title, never a key. They take the
# connection to use, so a dry run can hand them a read-only one.
_IDENT = re.compile(r"[a-z][a-z0-9_]*\Z")


def _ident(name) -> str:
    if not isinstance(name, str) or not _IDENT.match(name):
        raise ValueError("bad table or column name")
    return name


# an event carries a reference: a plain minted id, or a sealed one
_HAS_REF = "(e.ref_id <> '' OR e.ref_enc IS NOT NULL)"


def _record_test(records, *, exists: bool) -> str:
    """SQL: event `e` has (exists=True) / provably has no (False) record row."""
    tests = []
    for table, column in records:
        # an event whose reference is sealed cannot be compared without the
        # person's key: like a sealed id (column None), any row of that person
        # in the table counts as "may still exist"
        same_id = ("" if column is None
                   else f" AND (e.ref_enc IS NOT NULL OR r.{_ident(column)} = e.ref_id)")
        tests.append(f"EXISTS (SELECT 1 FROM {_ident(table)} r"
                     f" WHERE r.user_id = e.user_id{same_id})")
    if not tests:
        raise ValueError("no record table named")
    return ("(" + " OR ".join(tests) + ")") if exists else ("NOT (" + " OR ".join(tests) + ")")


def tally(con):
    """[(card, ref_type, kind, entries)] for every class of event on the timeline."""
    return [tuple(r) for r in con.execute(
        "SELECT card, ref_type, kind, COUNT(*) FROM timeline_events"
        " GROUP BY card, ref_type, kind ORDER BY card, ref_type, kind")]


def referring(con, *, card: str, ref_type: str):
    """[(id, user_id, kind)] of one card's events that point at a record of this
    reference type (they carry an id), oldest first."""
    return [tuple(r) for r in con.execute(
        "SELECT e.id, e.user_id, e.kind FROM timeline_events e"
        " WHERE e.card=? AND e.ref_type=? AND " + _HAS_REF + " ORDER BY e.id",
        (card, ref_type))]


def orphaned(con, *, card: str, ref_type: str, records):
    """[(id, user_id, kind)] of one card's events of this reference type whose
    record no longer exists, oldest first.

    `records` says where that card keeps the records its events point at:
    (table, column) pairs. The record exists while any of those tables has a row
    of the event's own user whose column equals the event's ref_id. A pair with
    column None stands for a table that seals the id (it cannot be compared
    without the person's key): any row of that user there counts as "may still
    exist". Only an event that provably has no record is returned.

    A lookup that fails raises sqlite3.Error. The caller must leave that card
    alone: no answer is never "orphaned"."""
    return [tuple(r) for r in con.execute(
        "SELECT e.id, e.user_id, e.kind FROM timeline_events e"
        " WHERE e.card=? AND e.ref_type=? AND " + _HAS_REF + " AND "
        + _record_test(records, exists=False) + " ORDER BY e.id",
        (card, ref_type))]


def surplus(con, *, card: str, ref_type: str, kind: str, records, part) -> int:
    """How many more events of one kind a card has than the rows that kind
    stands for (`part`: (table, column pointing at the record)), over records
    that still exist. Pre-fix deletes of a part of a record (a follow-up, an
    attachment, a note) left such events behind; which of them they are needs
    the titles, so this only counts. Raises sqlite3.Error on a failed lookup."""
    table, column = part
    row = con.execute(
        "SELECT COALESCE(SUM(extra), 0) FROM ("
        " SELECT MAX(COUNT(*) - (SELECT COUNT(*) FROM " + _ident(table) + " p"
        "   WHERE p.user_id = e.user_id AND p." + _ident(column) + " = e.ref_id), 0) AS extra"
        " FROM timeline_events e"
        " WHERE e.card=? AND e.ref_type=? AND e.kind=? AND e.ref_id <> '' AND "
        + _record_test(records, exists=True) +
        " GROUP BY e.user_id, e.ref_id)", (card, ref_type, kind)).fetchone()
    return int(row[0])


def delete_ids(con, ids) -> int:
    """Delete events by id (no key needed); returns how many rows went. Joins the
    caller's transaction when there is one. Only timeline rows go."""
    gone = 0
    with db.tx(con):
        for event_id in ids:
            gone += con.execute("DELETE FROM timeline_events WHERE id=?",
                                (int(event_id),)).rowcount
    return gone


def list(
    user_id: str,
    *,
    cards: list[str] | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 200,
) -> list[dict]:
    con = db.get_db()
    q = "SELECT * FROM timeline_events WHERE user_id=?"
    args: list = [user_id]
    if cards:
        q += f" AND card IN ({','.join('?' * len(cards))})"
        args.extend(cards)
    rows = con.execute(q, args).fetchall()
    ukey = crypto.keyring.for_user(user_id)
    # When each event happened is sealed: open it, then apply the bounds and
    # the order the SQL applied to the plain column (text comparison;
    # ORDER BY occurred_at DESC, id DESC LIMIT ?).
    lo = _norm_bound(since, end=False) if since else None
    hi = _norm_bound(until, end=True) if until else None
    dated = []
    for r in rows:
        when = _occurred(ukey, r)
        if (lo is not None and not when >= lo) or (hi is not None and not when <= hi):
            continue
        dated.append({"id": r["id"], "occurred_at": when, "row": r})
    if limit is not None and int(limit) >= 0:
        dated = _sqlite_text_desc(dated)[:int(limit)]
    else:
        dated = _sqlite_text_desc(dated)  # SQLite: a negative LIMIT is no limit
    out = []
    for d in dated:
        r = d["row"]
        try:
            title = ukey.open(r["title_enc"], f"timeline:{r['id']}").decode("utf-8")
        except Exception:
            title = ""  # shredded keys yield empty titles, never a crash
        out.append(
            {
                "id": r["id"],
                "card": r["card"],
                "kind": r["kind"],
                "occurred_at": d["occurred_at"],
                "title": title,
                "ref_type": r["ref_type"],
                "ref_id": _ref(ukey, r),
                "created": r["created"],
            }
        )
    return out


def search_titles(user_id: str, needle: str, *, limit: int = 200) -> list[dict]:
    """Server-side search over decrypted titles (timeline lane uses this)."""
    needle = needle.strip().lower()
    events = list(user_id, limit=1000)
    if not needle:
        return events[:limit]
    return [e for e in events if needle in e["title"].lower()][:limit]
