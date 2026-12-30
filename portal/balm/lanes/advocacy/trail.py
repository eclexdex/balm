"""balm.lanes.advocacy.trail — a request's entries on the Timeline.

One request stands for at most three entries (card "advocacy", ref_type
"advocacy_request", ref_id the request id): `requested` on the day it was
sent, `followup` on the day an answer is due while it is still waiting (the
Timeline lists a future-dated follow-up under "Coming up"), and `received` or
`refused` on the day it ended. `sync` rewrites the set from the request as it
is now, so a corrected date, an extension, a reopened request or a renamed
holder never leaves a stale entry behind. `clear` removes them all when the
request is deleted (balm.core.timeline.remove), so the Timeline never offers
an entry with nothing behind it.

The card removes its own entries from its first release, so the one-time
orphan sweep (deploy/timeline_sweep.py) has nothing to do for it.
"""
from __future__ import annotations

from . import engine

CARD = "advocacy"
REF_TYPE = "advocacy_request"
KINDS = ("requested", "followup", "received", "refused")


def clear(rc, request_id: str) -> int:
    """Remove every Timeline entry of one request. Returns how many went."""
    return rc.timeline.remove(rc.user.id, card=CARD, ref_type=REF_TYPE, ref_id=request_id)


def sync(rc, request: dict) -> list[dict]:
    """Make the Timeline say what the request says now."""
    clear(rc, request["id"])
    entries = engine.timeline_entries(request)
    for e in entries:
        rc.timeline.emit(rc.user.id, card=CARD, kind=e["kind"], occurred_at=e["occurred_at"],
                         title=e["title"], ref_type=REF_TYPE, ref_id=request["id"])
    return entries
