"""A record's timeline entries follow the record when it is edited.

A lane writes a timeline entry when the person adds something, with the name
and the day the thing had then. When the thing is edited, its entries have to
say what it says now, or the card and the Timeline disagree about a name or a
date. `follow` does that with balm.core.timeline's own functions (list, remove,
emit): the timeline is sealed at rest (ERRATA E28) and no lane writes its
columns.

Only an entry that would change is written again (it is removed and emitted
anew, so it gets a new id; the others keep theirs). An entry that cannot be
opened is left as it is.
"""
from __future__ import annotations

from typing import Callable

from balm.core import db, timeline


def entries(user_id: str, *, card: str, ref_type: str, ref_id: str,
            kind: str | None = None) -> list[dict]:
    """The person's timeline entries that point at one record (of one `kind`
    when given), oldest first: balm.core.timeline.list's rows."""
    ref = str(ref_id)
    found = [e for e in timeline.list(user_id, cards=[card], limit=-1)
             if e["ref_type"] == ref_type and e["ref_id"] == ref
             and (kind is None or e["kind"] == kind)]
    return sorted(found, key=lambda e: e["id"])


def follow(user_id: str, *, card: str, ref_type: str, ref_id: str,
           says: Callable[[dict], tuple | None], kind: str | None = None) -> int:
    """Make the entries that point at one record say what the record says now.

    `says(entry)` answers (occurred_at, title) for what that entry should say,
    or None to leave it alone. Returns how many entries were written again;
    0 when they already say it. The whole change is one transaction."""
    if not (card and ref_type and ref_id):
        return 0
    con = db.get_db()
    changed = 0
    with db.tx(con):
        for e in entries(user_id, card=card, ref_type=ref_type, ref_id=ref_id, kind=kind):
            if not e["occurred_at"] or not e["title"]:
                continue        # it could not be opened: left as it is
            want = says(e)
            if want is None:
                continue
            when, title = str(want[0] or ""), str(want[1] or "")
            if not when or not title or (when, title) == (e["occurred_at"], e["title"]):
                continue
            if not timeline.remove(user_id, card=card, ref_type=ref_type, ref_id=ref_id,
                                   kind=e["kind"], occurred_at=e["occurred_at"],
                                   title=e["title"], limit=1):
                continue
            timeline.emit(user_id, card=card, kind=e["kind"], occurred_at=when, title=title,
                          ref_type=ref_type, ref_id=ref_id)
            changed += 1
    return changed
