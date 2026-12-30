"""balm.lanes.ask.guardian — the Guardian desk: care loops that stay open
until the person closes them.

A care loop is one thing the person (or their Round Table, reviewed) is
waiting on: a referral, an ordered or missing test, repeat imaging, a
pathology addendum, a results review, a follow-up, a record request, a
medication check-in. Every loop carries:

- a kind, with its own evidence-linked stages (the loop's `stage` index into
  the kind's stage list; linking evidence advances it);
- `evidence`: records from THIS person's corpus, linked by ref, each with the
  record's own title/date and its own /app/ link — never a link from a request
  body;
- a `due` ("" or an ISO day) from which the view computes a time-aware state:
  overdue / due soon / upcoming / no due / closed;
- notes, so a reopen says why.

Rules this module enforces:

- No automatic clinical close. Only the explicit `complete` op closes a loop,
  and it requires the person's own written reason. `acknowledge` and `link`
  never close anything. `reopen` returns a closed loop to open.
- `view` never mutates space (the parent persists space after every non-view
  op; a view must not create residue).
- Evidence membership: `link` only accepts a ref that is in the records the
  parent passed in (built from this owner's corpus). An href in the request
  body is not an allowed field anywhere — links come from the record itself.
- `propose` (used by the Round Table for reviewed tasks) is idempotent: the
  same title+due on a non-closed follow-up loop returns the existing loop
  instead of a duplicate. Owner protection is the parent's scoped space; this
  module never reads or writes outside it.
- Input discipline: unknown ops, wrong types, bad titles, impossible dates and
  unexpected fields are all BadRequest; a missing loop id is NotFound.

`handle(rc, body, records, space)` follows the Ask desk contract: `records` is
the list of corpus.Record objects the parent built for this owner, `space` is
the mutable owner-scoped dict (initially {}), and the parent injects `rev`.
This module validates that `rev`, when present, is a string, but staleness is
the parent's to enforce.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone

from balm.core.web import ApiError, BadRequest, NotFoundE, today_for

MAX_LOOPS = 200
MAX_CANDIDATES = 50
MAX_TITLE = 200
MAX_REASON = 500
DUE_SOON_DAYS = 14
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# kind -> label + evidence-linked stages. Stage 0 is "open"; linking one
# piece of evidence advances one stage; completing skips to the end.
KINDS = {
    "referral": {"label": "Referral", "stages": (
        "Referral requested", "Specialist visit", "Report received", "Discussed")},
    "ordered_test": {"label": "Ordered test", "stages": (
        "Test ordered", "Test done", "Results in", "Results discussed")},
    "missing_test": {"label": "Missing test", "stages": (
        "Gap spotted", "Requested", "Results in", "Results discussed")},
    "repeat_imaging": {"label": "Repeat imaging", "stages": (
        "Repeat advised", "Scan done", "Report in", "Report discussed")},
    "pathology_addendum": {"label": "Pathology addendum", "stages": (
        "Addendum requested", "Addendum received", "Addendum discussed")},
    "results_review": {"label": "Results review", "stages": (
        "Results pending", "Results reviewed", "Follow-up decided")},
    "follow_up": {"label": "Follow-up", "stages": (
        "Follow-up set", "Follow-up done", "Reviewed")},
    "record_request": {"label": "Record request", "stages": (
        "Request sent", "Records received", "Records reviewed")},
    "medication_monitoring": {"label": "Medication monitoring", "stages": (
        "Monitoring started", "Check-in due", "Reviewed")},
}

OPS = ("view", "add", "acknowledge", "link", "complete", "reopen", "propose")
# allowed request fields per op (besides "op" and "rev")
_FIELDS = {
    "view": (),
    "add": ("kind", "title", "due"),
    "acknowledge": ("id",),
    "link": ("id", "ref"),
    "complete": ("id", "reason"),
    "reopen": ("id",),
    "propose": ("title", "due"),
}

_STATE_RANK = {"overdue": 0, "due_soon": 1, "upcoming": 2, "no_due": 3, "closed": 4}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _iso_day(value) -> date | None:
    """A real calendar day as YYYY-MM-DD, else None (2026-13-45 is not one)."""
    if not isinstance(value, str) or not DATE_RE.match(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _due_ok(value) -> bool:
    return value == "" or _iso_day(value) is not None


def _loops(space) -> list:
    loops = space.get("loops")
    if not isinstance(loops, list):
        return []
    return loops


def _next_id(loops) -> str:
    top = 0
    for l in loops:
        m = re.fullmatch(r"g(\d+)", str(l.get("id", "")))
        if m:
            top = max(top, int(m.group(1)))
    return f"g{top + 1}"


def _find(space, loop_id) -> dict:
    if not isinstance(loop_id, str) or not loop_id:
        raise BadRequest("loop id required")
    for l in _loops(space):
        if l.get("id") == loop_id:
            return l
    raise NotFoundE("no such loop")


def _state(loop: dict, today: str) -> str:
    if loop.get("status") == "completed":
        return "closed"
    due = loop.get("due") or ""
    d = _iso_day(due)
    if d is None:
        return "no_due"
    t = _iso_day(today)
    if t is None:
        return "no_due"
    if d < t:
        return "overdue"
    if (d - t).days <= DUE_SOON_DAYS:
        return "due_soon"
    return "upcoming"


def _public(loop: dict, today: str) -> dict:
    kind = KINDS.get(loop.get("kind"), {"label": loop.get("kind", ""), "stages": ()})
    stages = kind["stages"]
    stage = loop.get("stage") or 0
    return {
        "id": loop.get("id", ""), "kind": loop.get("kind", ""),
        "kind_label": kind["label"], "title": loop.get("title", ""),
        "due": loop.get("due", ""), "status": loop.get("status", "open"),
        "stage": stage, "stage_label": stages[stage] if stages and stage < len(stages) else "",
        "stages": list(stages),
        "evidence": list(loop.get("evidence") or []),
        "notes": list(loop.get("notes") or []),
        "origin": loop.get("origin", "manual"),
        "completed_reason": loop.get("completed_reason", ""),
        "created_at": loop.get("created_at", ""), "updated_at": loop.get("updated_at", ""),
        "state": _state(loop, today),
    }


def _record_field(rec, name, default=""):
    value = getattr(rec, name, default)
    return value if isinstance(value, str) else default


def _candidate(rec) -> dict:
    href = _record_field(rec, "href")
    return {"ref": _record_field(rec, "ref"), "card": _record_field(rec, "card"),
            "kind": _record_field(rec, "kind"), "title": _record_field(rec, "title"),
            "date": _record_field(rec, "date"),
            "href": href if href.startswith("/app/") else ""}


def _check_fields(body: dict, op: str) -> None:
    allowed = {"op", "rev"} | set(_FIELDS[op])
    extra = set(body) - allowed
    if extra:
        raise BadRequest(f"unexpected field: {sorted(extra)[0]}")


def _validate(body) -> str:
    if not isinstance(body, dict):
        raise BadRequest("body must be an object")
    op = body.get("op")
    if not isinstance(op, str) or op not in OPS:
        raise BadRequest("unknown op")
    if "rev" in body and not isinstance(body["rev"], str):
        raise BadRequest("rev must be a string")
    _check_fields(body, op)
    return op


def _require_text(body, name, *, max_len=MAX_TITLE) -> str:
    value = body.get(name)
    if not isinstance(value, str) or not value.strip():
        raise BadRequest(f"{name} required")
    value = value.strip()
    if not any(ch.isalnum() for ch in value):
        raise BadRequest(f"{name} must actually say something")
    if len(value) > max_len:
        raise BadRequest(f"{name} too long")
    return value


# ------------------------------------------------------------------- ops
def _view(space, records, today) -> dict:
    loops = [_public(l, today) for l in _loops(space)]
    loops.sort(key=lambda l: (_STATE_RANK.get(l["state"], 9), l["due"] or "9999-99-99",
                              l["created_at"], l["id"]))
    seen, candidates = set(), []
    for rec in sorted(records or [], key=lambda r: _record_field(r, "date"), reverse=True):
        ref = _record_field(rec, "ref")
        if not ref or ref in seen:
            continue
        seen.add(ref)
        candidates.append(_candidate(rec))
        if len(candidates) >= MAX_CANDIDATES:
            break
    counts = {"open": 0, "acknowledged": 0, "closed": 0, "overdue": 0}
    for l in loops:
        if l["status"] == "completed":
            counts["closed"] += 1
        elif l["status"] == "acknowledged":
            counts["acknowledged"] += 1
        else:
            counts["open"] += 1
        if l["state"] == "overdue":
            counts["overdue"] += 1
    return {"loops": loops, "kinds": {k: {"label": v["label"], "stages": list(v["stages"])}
                                      for k, v in KINDS.items()},
            "today": today, "counts": counts, "candidates": candidates,
            "note": "Nothing here closes by itself: a loop stays open until you "
                    "complete it with your own reason."}


def _add(space, body, today) -> dict:
    kind = body.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        raise BadRequest("kind must be one of: " + ", ".join(sorted(KINDS)))
    title = _require_text(body, "title")
    due = body.get("due", "")
    if not _due_ok(due):
        raise BadRequest("due must be empty or a real YYYY-MM-DD day")
    loops = _loops(space)
    if len(loops) >= MAX_LOOPS:
        raise BadRequest("too many loops")
    loop = {"id": _next_id(loops), "kind": kind, "title": title, "due": due,
            "status": "open", "stage": 0, "evidence": [], "notes": [],
            "origin": "manual", "completed_reason": "",
            "created_at": _now(), "updated_at": _now()}
    space["loops"] = loops + [loop]
    return {"loop": _public(loop, today), "created": True}


def _acknowledge(space, body, today) -> dict:
    loop = _find(space, body.get("id"))
    if loop.get("status") == "completed":
        raise BadRequest("this loop is closed; reopen it first")
    loop["status"] = "acknowledged"
    loop["updated_at"] = _now()
    return {"loop": _public(loop, today), "created": False}


def _link(space, body, records, today) -> dict:
    loop = _find(space, body.get("id"))
    ref = body.get("ref")
    if not isinstance(ref, str) or not ref:
        raise BadRequest("ref required")
    rec = next((r for r in records or [] if _record_field(r, "ref") == ref), None)
    if rec is None:
        raise BadRequest("that record is not in your corpus")
    if loop.get("status") == "completed":
        raise BadRequest("this loop is closed; reopen it first")
    evidence = list(loop.get("evidence") or [])
    if not any(e.get("ref") == ref for e in evidence):
        cand = _candidate(rec)
        evidence.append({"ref": cand["ref"], "card": cand["card"], "kind": cand["kind"],
                         "title": cand["title"], "date": cand["date"], "href": cand["href"]})
    loop["evidence"] = evidence
    stages = KINDS.get(loop.get("kind"), {"stages": ()})["stages"]
    if stages:
        loop["stage"] = min((loop.get("stage") or 0) + 1, len(stages) - 1)
    loop["updated_at"] = _now()
    return {"loop": _public(loop, today), "created": False}


def _complete(space, body, today) -> dict:
    loop = _find(space, body.get("id"))
    if loop.get("status") == "completed":
        raise BadRequest("this loop is already closed")
    reason = _require_text(body, "reason", max_len=MAX_REASON)
    loop["status"] = "completed"
    loop["completed_reason"] = reason
    loop["updated_at"] = _now()
    loop["notes"] = list(loop.get("notes") or []) + [{"at": _now(), "text": f"Completed: {reason}"}]
    return {"loop": _public(loop, today), "created": False}


def _reopen(space, body, today) -> dict:
    loop = _find(space, body.get("id"))
    if loop.get("status") != "completed":
        raise BadRequest("this loop is not closed")
    loop["status"] = "open"
    loop["completed_reason"] = ""   # a reopened loop must not still read as closed
    loop["updated_at"] = _now()
    loop["notes"] = list(loop.get("notes") or []) + [
        {"at": _now(), "text": "Reopened by the person — the loop is open again."}]
    return {"loop": _public(loop, today), "created": False}


def _propose(space, body, today) -> dict:
    title = _require_text(body, "title")
    due = body.get("due", "")
    if not _due_ok(due):
        raise BadRequest("due must be empty or a real YYYY-MM-DD day")
    loops = _loops(space)
    for l in loops:  # idempotence: one open proposal per title+due
        if (l.get("kind") == "follow_up" and l.get("origin") == "roundtable"
                and l.get("title") == title and (l.get("due") or "") == due
                and l.get("status") != "completed"):
            return {"loop": _public(l, today), "created": False}
    if len(loops) >= MAX_LOOPS:
        raise BadRequest("too many loops")
    loop = {"id": _next_id(loops), "kind": "follow_up", "title": title, "due": due,
            "status": "open", "stage": 0, "evidence": [], "notes": [],
            "origin": "roundtable", "completed_reason": "",
            "created_at": _now(), "updated_at": _now()}
    space["loops"] = loops + [loop]
    return {"loop": _public(loop, today), "created": True}


_HANDLERS = {"add": _add, "acknowledge": _acknowledge,
             "complete": _complete, "reopen": _reopen, "propose": _propose}


def handle(rc, body, records, space) -> dict:
    """One Guardian desk call. See the module docstring for the rules."""
    op = _validate(body)
    if not isinstance(space, dict):
        raise BadRequest("space must be an object")
    today = today_for(rc)
    if op == "view":
        return _view(space, records or [], today)
    if op == "link":
        return _link(space, body, records or [], today)
    return _HANDLERS[op](space, body, today)
