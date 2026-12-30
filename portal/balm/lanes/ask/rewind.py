"""balm.lanes.ask.rewind — Rewind: sealed snapshots of what is known NOW.

A person seals, on their own click, what BALM knows at this moment. Each
snapshot is sealed with a real server timestamp (UTC) and the event dates of
the records it saw; the two are kept apart and never merged. A record's
*event* date is when the thing happened; *first known* is the first snapshot
that ever contained it — knowledge is never invented earlier than the server
actually had it. A late-arriving old visit therefore answers nothing about a
date before it was captured.

What a snapshot stores: per record its ref, card, kind, title, event date and
a hash of its text — never the text itself. Deleted or permission-lost
records can thus never be resurrected from history: historical answers always
read the *current* record list and only serve refs the snapshot already knew.
A changed version is withheld until sealed. Historical questions never
substitute text or metadata learned after the cutoff.

Ops (all patient-initiated; the parent authenticates, scopes the space to the
account and persists it; non-view ops must carry the returned `rev`):

  view     — snapshot list, counts, limitations. No mutation.
  capture  — seal the current state. Idempotent for identical content; the
             history never trims silently: a full history refuses and asks
             the patient to delete.
  diff     — added / corrected / removed between two snapshots, with dated,
             attributable entries and source links.
  ask      — a time-limited historical question: keyword retrieval over the
             evidence *known by* an as-of date, each source with a plain
             "why" and a link. No AI, no model call.
  delete   — remove one snapshot.
  purge    — clear the history. Needs confirm.

No medical advice, no model, no cross-account read: a space sealed by another
account is a 404, never a 403.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import re

from balm.core.web import BadRequest, NotFoundE, today_for

MAX_SNAPSHOTS = 24
TITLE_CHARS = 140
EXCERPT_CHARS = 220
QUESTION_CHARS = 300
RESULTS_LIMIT = 5
QUERY_TOKENS = 8
QUESTION_TTL_SECONDS = 900
LIST_LIMIT = 20

_DAY = re.compile(r"\d{4}-\d{2}-\d{2}$")
_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "the and for was are with what when which from that this have has did "
    "does not your my how why all any about after before into than then".split())


def _utc_now():
    """The real server clock (UTC). Tests seal a frozen time over this."""
    return _dt.datetime.now(_dt.timezone.utc)


def _get(row, name, default=""):
    value = row.get(name, default) if isinstance(row, dict) else getattr(row, name, default)
    return value if isinstance(value, str) else default


def _bool(row, name):
    return bool(row.get(name)) if isinstance(row, dict) else bool(getattr(row, name, False))


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _iso(moment: _dt.datetime) -> str:
    return moment.astimezone(_dt.timezone.utc).isoformat(timespec="auto")


def _entry(rec) -> dict | None:
    ref = _get(rec, "ref").strip()
    if not ref:
        return None
    date = _get(rec, "date").strip()
    href = _get(rec, "href") or f"/app/{_get(rec, 'card', 'records') or 'records'}"
    return {"ref": ref,
            "card": _get(rec, "card", "records")[:40],
            "kind": _get(rec, "kind", "Record")[:60],
            "title": _get(rec, "title")[:TITLE_CHARS],
            "date": date if _DAY.match(date) else "",
            "hash": _hash(repr((_get(rec, "text"), _get(rec, "title"), date,
                                _get(rec, "kind"), _bool(rec, "ai"), href))),
            "ai": _bool(rec, "ai"),
            "href": href[:200]}


def _sig(entries) -> str:
    return hashlib.sha256(repr([(e["ref"], e["hash"], e["date"]) for e in entries])
                          .encode()).hexdigest()


def _bump(space) -> None:
    space["counter"] = int(space.get("counter", 0)) + 1
    space["rev"] = hashlib.sha256(
        f"{space['counter']}|{len(space.get('snapshots', []))}|{space.get('owner')}"
        .encode()).hexdigest()[:16]


def _check_account(rc, space) -> None:
    owner = space.get("owner")
    if owner is not None and owner != getattr(rc.user, "id", None):
        raise NotFoundE("not found")  # another account's sealed space: never a 403, no detail


def _check_rev(body, space) -> None:
    rev = space.get("rev")
    if rev is None:
        return  # fresh space: the first sealing needs no rev
    given = body.get("rev")
    if not isinstance(given, str) or given != rev:
        raise BadRequest("the panel is out of date — reload it and try again")


def _snapshots(space) -> list:
    return space.get("snapshots", [])


def _find(space, snap_id) -> dict:
    if not isinstance(snap_id, str):
        raise BadRequest("snapshot id required")
    for s in _snapshots(space):
        if s["id"] == snap_id:
            return s
    raise NotFoundE("not found")


# ---------------------------------------------------------------------- ops
def _view(rc, space, entries):
    snaps = [{"id": s["id"], "captured_at": s["captured_at"],
              "records": len(s["entries"]),
              "earliest_event_date": min((e["date"] for e in s["entries"] if e["date"]),
                                         default="")}
             for s in _snapshots(space)]
    return {"op": "view", "ok": True, "today": today_for(rc),
            "snapshots": snaps, "rev": space.get("rev", ""),
            "limits": {"max_snapshots": MAX_SNAPSHOTS,
                       "question_ttl_seconds": QUESTION_TTL_SECONDS},
            "limitations": [
                "A snapshot shows only what BALM knew at its sealing time; an item "
                "captured later is never shown as known earlier.",
                "Record text is not kept in snapshots — deleted or unavailable "
                "material cannot be brought back from history.",
                "A newer version is not used to answer an earlier question.",
                "No AI is used; results come from your own records with links.",
            ]}


def _capture(rc, body, space, entries):
    if not entries:
        raise BadRequest("nothing to seal — no readable records right now")
    sig = _sig(entries)
    for s in _snapshots(space)[-1:]:
        if s.get("sig") == sig:
            return {"ok": True, "snapshot_id": s["id"], "captured_at": s["captured_at"],
                    "counts": {"records": len(s["entries"])}, "unchanged": True}
    if len(_snapshots(space)) >= MAX_SNAPSHOTS:
        raise BadRequest("history is full — delete a snapshot first (nothing was trimmed)")
    now = _utc_now()
    space.setdefault("owner", getattr(rc.user, "id", None))
    snap = {"id": f"s{space.get('counter', 0) + 1}-{_hash(sig)[:8]}",
            "captured_at": _iso(now), "captured_ts": now.timestamp(),
            "sig": sig, "entries": entries}
    space.setdefault("snapshots", []).append(snap)
    _bump(space)
    return {"ok": True, "snapshot_id": snap["id"], "captured_at": snap["captured_at"],
            "counts": {"records": len(entries)}, "unchanged": False,
            "note": "sealed: event dates stay separate from the time BALM first knew them"}


def _brief(e: dict) -> dict:
    return {"ref": e["ref"], "card": e["card"], "kind": e["kind"],
            "title": e["title"], "date": e["date"], "href": e["href"]}


def _diff(body, space, entries):
    a, b = _find(space, body.get("a")), _find(space, body.get("b"))
    ea = {e["ref"]: e for e in a["entries"]}
    eb = {e["ref"]: e for e in b["entries"]}
    current = {e["ref"]: e for e in entries}
    def safe(entry):
        now = current.get(entry["ref"])
        if now and now["hash"] == entry["hash"]:
            return _brief(now)
        return dict(ref=entry["ref"], card=entry["card"], kind="Record",
                    title="Source unavailable", date="", href="")
    added = [safe(eb[r]) for r in eb if r not in ea]
    removed = [safe(ea[r]) for r in ea if r not in eb]
    corrected = [safe(eb[r]) for r in eb if r in ea and eb[r]["hash"] != ea[r]["hash"]]
    return {"ok": True, "op": "diff", "a": a["id"], "b": b["id"],
            "a_captured_at": a["captured_at"], "b_captured_at": b["captured_at"],
            "counts": {"added": len(added), "corrected": len(corrected),
                       "removed": len(removed)},
            "added": added[:LIST_LIMIT], "corrected": corrected[:LIST_LIMIT],
            "removed": removed[:LIST_LIMIT],
            "truncated": any(len(x) > LIST_LIMIT for x in (added, corrected, removed))}


def _parse_as_of(value):
    now = _utc_now()
    if value in (None, ""):
        return now
    if not isinstance(value, str) or len(value) > 40:
        raise BadRequest("as_of must be a date like 2025-06-01")
    text = value.strip().replace("Z", "+00:00")
    try:
        if _DAY.match(text):
            day = _dt.datetime.strptime(text, "%Y-%m-%d")
            cutoff = day.replace(hour=23, minute=59, second=59, microsecond=999999,
                                 tzinfo=_dt.timezone.utc)
            if cutoff.date() == now.date():
                return now
        else:
            cutoff = _dt.datetime.fromisoformat(text)
            if cutoff.tzinfo is None:
                cutoff = cutoff.replace(tzinfo=_dt.timezone.utc)
    except ValueError:
        raise BadRequest("as_of must be a date like 2025-06-01")
    if cutoff > now:
        raise BadRequest("as_of is in the future")
    return cutoff.astimezone(_dt.timezone.utc)


def _excerpt(text: str, needle: str) -> str:
    low, n = text.lower(), needle.lower()
    i = low.find(n)
    if i < 0:
        return text[:EXCERPT_CHARS]
    start = max(0, i - EXCERPT_CHARS // 3)
    return ("…" if start else "") + text[start:start + EXCERPT_CHARS]


def _ask(rc, body, space, entries, texts):
    q = body.get("q")
    if not isinstance(q, str) or not q.strip():
        raise BadRequest("a question is required")
    if len(q) > QUESTION_CHARS:
        raise BadRequest("the question is too long")
    cutoff = _parse_as_of(body.get("as_of"))
    tokens, seen = [], set()
    for w in _WORD.findall(q.lower()):
        if len(w) >= 3 and w not in _STOP and w not in seen:
            seen.add(w)
            tokens.append(w)
        if len(tokens) >= QUERY_TOKENS:
            break
    snaps = [s for s in _snapshots(space) if s["captured_ts"] <= cutoff.timestamp()]
    # Use the last complete snapshot at the cutoff, not the union of history.
    known, first = {}, {}
    for s in sorted(snaps, key=lambda x: x["captured_ts"]):
        known = {}
        for e in s["entries"]:
            stamp, ident = first.setdefault((e["ref"], e["hash"]), (s["captured_ts"], s["id"]))
            known[e["ref"]] = (e, stamp, ident)
    current = {e["ref"]: e for e in entries if not e["ai"]}
    not_yet_known = sum(1 for r in current if r not in known)
    hidden = sum(1 for r in known if r not in current)
    undated = changed = 0
    hits = []
    as_of_day = cutoff.strftime("%Y-%m-%d")
    for ref, (snap_entry, ts, snap_id) in known.items():
        cur = current.get(ref)
        if cur is None:
            continue  # deleted / permission lost: hidden, never resurrected
        if snap_entry["hash"] != cur["hash"]:
            changed += 1
            continue
        event = cur["date"]
        if not event:
            undated += 1
            continue
        if event > as_of_day:
            continue
        title = cur["title"].lower()
        raw_text = texts.get(ref, "")
        text = raw_text.lower()
        matched = [t for t in tokens if t in title or t in text]
        if not matched:
            continue
        score = 2 * sum(t in title for t in matched) + sum(t in text for t in matched)
        first_known = _iso(_dt.datetime.fromtimestamp(ts, _dt.timezone.utc))
        why = (f"Matched {' '.join(matched)}; {cur['kind']} dated {event}; "
               f"first known to BALM {first_known} (snapshot {snap_id})")
        hits.append({"score": score, "ref": ref, "card": cur["card"],
                     "kind": cur["kind"], "title": cur["title"], "date": event,
                     "href": cur["href"], "ai": False,
                     "first_known": first_known,
                     "excerpt": _excerpt(raw_text, matched[0]) if raw_text else "",
                     "why": why})
    hits.sort(key=lambda h: (-h["score"], h["ref"]))
    top = hits[:RESULTS_LIMIT]
    for i, src in enumerate(top, 1):
        src["key"] = f"S{i}"
    now = _utc_now()
    return {"ok": True, "op": "ask", "as_of": _iso(cutoff),
            "sources": top, "matched_total": len(hits),
            "not_yet_known": not_yet_known, "hidden_unavailable": hidden,
            "undated_excluded": undated, "changed_excluded": changed,
            "expires_in_seconds": QUESTION_TTL_SECONDS,
            "expires_at": _iso(now + _dt.timedelta(seconds=QUESTION_TTL_SECONDS)),
            "note": "answers come only from records BALM had by the date asked; "
                    "no AI was used"}


def handle(rc, body, records, space):
    """The desk contract: parent authenticates and scopes `space`, builds
    `records` (corpus.Record list) for this person, and persists `space`
    after any non-view op. Views never mutate."""
    if not isinstance(body, dict):
        raise BadRequest("bad request")
    op = body.get("op")
    if not isinstance(op, str) or not op:
        raise BadRequest("op required")
    _check_account(rc, space)
    entries, texts = [], {}
    for rec in records:
        e = _entry(rec)
        if e:
            entries.append(e)
            texts[e["ref"]] = _get(rec, "text")
    if op == "view":
        return _view(rc, space, entries)
    if op == "capture":
        _check_rev(body, space)
        return _capture(rc, body, space, entries)
    if op == "diff":
        if not isinstance(body.get("a"), str) or not isinstance(body.get("b"), str):
            raise BadRequest("both snapshots are required")
        return _diff(body, space, entries)
    if op == "ask":
        return _ask(rc, body, space, entries, texts)
    if op == "delete":
        _check_rev(body, space)
        snap = _find(space, body.get("snapshot_id"))
        space["snapshots"] = [s for s in _snapshots(space) if s is not snap]
        _bump(space)
        return {"ok": True, "op": "delete", "removed": snap["id"]}
    if op == "purge":
        _check_rev(body, space)
        if body.get("confirm") is not True:
            raise BadRequest("clearing history needs an explicit confirm")
        space["snapshots"] = []
        _bump(space)
        return {"ok": True, "op": "purge", "cleared": True}
    raise BadRequest("unknown op")