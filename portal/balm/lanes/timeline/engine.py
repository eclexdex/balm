"""balm.lanes.timeline.engine — pure library for the Timeline card (CONTRACT §8).

No DB, no crypto: everything here operates on the decrypted event dicts that
`balm.core.timeline.list()` returns, so it is trivially unit-testable.

Event shape (from core): {id:int, card:str, kind:str, occurred_at:str,
title:str, ref_type:str, ref_id:str, created:str}. Ordering contract used
everywhere: descending by (occurred_at, id) — string compare on the ISO
timestamp, integer compare on id — matching core's SQL
`ORDER BY occurred_at DESC, id DESC`.

Follow-up convention (posted to the BOARD): a lane provides a follow-up by
emitting a future-dated event with kind="followup" (occurred_at = due date).
"""
from __future__ import annotations

import base64
import binascii
import csv
import io
import json
import re
from datetime import datetime, timezone
from urllib.parse import quote

# Guarded server-side scan cap: we never decrypt more than this many events
# per request even if a user begs for a bigger limit.
SCAN_CAP = 1000
# Page size bounds for the events endpoint.
LIMIT_MIN = 1
LIMIT_MAX = 200
LIMIT_DEFAULT = 50

_TS_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}"                      # ISO date
    r"(T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?"       # optional time
    r"(Z|[+-]\d{2}:?\d{2})?)?$"                 # optional zone
)
_TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9_ -]*$")
_CARD_RE = re.compile(r"^[a-z][a-z0-9-]*$")
_CSV_DANGER = ("=", "+", "-", "@", "\t", "\r")

FOLLOWUP_KIND = "followup"


class BadParam(ValueError):
    """A query parameter failed validation -> HTTP 400."""


# --------------------------------------------------------------- validation
def check_ts(name: str, value: str) -> str:
    v = (value or "").strip()
    if not _TS_RE.match(v):
        raise BadParam(f"{name} must be an ISO date or datetime")
    # shape is right; now the calendar must be real (2026-13-01 etc. rejected)
    probe = v.replace("Z", "+00:00")
    try:
        if len(probe) == 10 and "T" not in probe:
            datetime.strptime(probe, "%Y-%m-%d")
        else:
            datetime.fromisoformat(probe)
    except ValueError:
        raise BadParam(f"{name} must be a real ISO date or datetime")
    return v


def check_card_list(raw: str | None) -> list[str] | None:
    """Comma-separated card ids -> validated list (or None = no filter)."""
    if raw is None or raw.strip() == "":
        return None
    cards = []
    for part in raw.split(","):
        c = part.strip()
        if not _CARD_RE.match(c):
            raise BadParam(f"bad card filter: {c!r}")
        cards.append(c)
    return cards or None


def check_kind_list(raw: str | None) -> list[str] | None:
    """Comma-separated kinds -> validated lower-cased list (or None)."""
    if raw is None or raw.strip() == "":
        return None
    kinds = []
    for part in raw.split(","):
        k = part.strip().lower()
        if not k or len(k) > 64 or not _TOKEN_RE.match(k):
            raise BadParam(f"bad kind filter: {k!r}")
        kinds.append(k)
    return kinds or None


def check_limit(raw) -> int:
    try:
        n = int(raw)
    except (TypeError, ValueError):
        raise BadParam("limit must be an integer")
    if n < LIMIT_MIN or n > LIMIT_MAX:
        raise BadParam(f"limit must be {LIMIT_MIN}..{LIMIT_MAX}")
    return n


# ------------------------------------------------------------------ cursor
def encode_cursor(occurred_at: str, event_id: int) -> str:
    """Opaque keyset cursor: base64url of 'occurred_at|id'."""
    raw = f"{occurred_at}|{int(event_id)}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, int]:
    """Strict inverse of encode_cursor; raises BadParam on anything else."""
    if not cursor or len(cursor) > 128:
        raise BadParam("bad cursor")
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise BadParam("bad cursor")
    ts, sep, sid = raw.rpartition("|")
    if not sep or not sid.isdigit() or not _TS_RE.match(ts):
        raise BadParam("bad cursor")
    return ts, int(sid)


# -------------------------------------------------------------- filtering
def sort_events(events: list[dict]) -> list[dict]:
    """Newest first; id DESC breaks ties (same contract as core SQL)."""
    return sorted(
        events,
        key=lambda e: (str(e.get("occurred_at", "")), int(e.get("id", 0))),
        reverse=True,
    )


def filter_events(
    events: list[dict],
    *,
    cards: list[str] | None = None,
    kinds: list[str] | None = None,
    since: str | None = None,
    until: str | None = None,
    q: str | None = None,
) -> list[dict]:
    """Filter decrypted events in memory (server-side; titles never leave).

    `since`/`until` are inclusive bounds; a plain date is the whole day
    (mirrors core's _norm_bound semantics without touching the DB layer).
    """
    def _norm_bound(v: str, end: bool) -> str:
        if len(v) == 10 and v[4] == "-" and "T" not in v:
            return v + ("T23:59:59" if end else "T00:00:00")
        return v

    lo = _norm_bound(since, False) if since else None
    hi = _norm_bound(until, True) if until else None
    cards_l = [c.lower() for c in (cards or [])]
    kinds_l = [k.lower() for k in (kinds or [])]
    needle = (q or "").strip().lower()

    out = []
    for e in events:
        # a date-only occurred_at ("2026-10-15") means the whole day: normalize
        # it before comparing against normalized bounds, else string compare
        # against "2026-10-15T00:00:00" wrongly excludes it
        ts = _norm_bound(str(e.get("occurred_at", "")), False)
        if cards_l and str(e.get("card", "")).lower() not in cards_l:
            continue
        if kinds_l and str(e.get("kind", "")).lower() not in kinds_l:
            continue
        if lo is not None and ts < lo:
            continue
        if hi is not None and ts > hi:
            continue
        if needle and needle not in str(e.get("title", "")).lower():
            continue
        out.append(e)
    return sort_events(out)


def paginate(events: list[dict], *, cursor: str | None, limit: int) -> dict:
    """Keyset pagination over the desc-sorted event list.

    A cursor names the LAST item of the previous page; the next page keeps
    only events strictly after it in sort order (i.e. strictly OLDER, or same
    timestamp with a smaller id). Because position is keyed on
    (occurred_at, id) — not OFFSET — inserting a brand-new event between page
    fetches (new ids sort to the top) never shifts or duplicates what the
    caller already saw.
    """
    limit = max(LIMIT_MIN, min(LIMIT_MAX, limit))
    events = sort_events(events)  # defensive: never trust caller order
    key = decode_cursor(cursor) if cursor else None
    kept = []
    for e in events:
        if key is not None:
            k = (str(e.get("occurred_at", "")), int(e.get("id", 0)))
            if not (k < key):
                continue
        kept.append(e)
        if len(kept) > limit:
            break
    has_more = len(kept) > limit
    page = kept[:limit]
    next_cursor = (
        encode_cursor(page[-1]["occurred_at"], int(page[-1]["id"]))
        if has_more and page else None
    )
    return {"events": page, "next_cursor": next_cursor}


# ---------------------------------------------------------------- summary
def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def is_followup(e: dict) -> bool:
    return (
        str(e.get("kind", "")).lower() == FOLLOWUP_KIND
        or str(e.get("ref_type", "")).lower() == FOLLOWUP_KIND
    )


def summarize(events: list[dict], *, now: datetime | None = None) -> dict:
    """Card summary: events this (calendar) month, last event, next follow-up.

    Calendar month uses UTC so the card is stable regardless of server TZ.
    """
    now = now or _now_utc()
    month_prefix = now.strftime("%Y-%m")
    today = now.strftime("%Y-%m-%d")
    evs = sort_events(events)

    # "this month" counts events that have already happened (a follow-up
    # scheduled for later this month is not an event yet)
    this_month = sum(
        1 for e in evs
        if str(e.get("occurred_at", "")).startswith(month_prefix)
        and str(e.get("occurred_at", ""))[:10] <= today
    )

    last = evs[0] if evs else None
    last_value = "—"
    last_hint = "no events yet"
    if last is not None:
        title = str(last.get("title", "")).strip() or "(untitled)"
        last_value = title if len(title) <= 48 else title[:47].rstrip() + "…"
        last_hint = str(last.get("occurred_at", ""))

    # earliest future-dated follow-up (>= today), newest-first list -> scan back
    followup = None
    for e in reversed(evs):
        if is_followup(e) and str(e.get("occurred_at", ""))[:10] >= today:
            followup = e
            break
    if followup is not None:
        fu_value = str(followup.get("title", "")).strip() or "Follow-up due"
        if len(fu_value) > 48:
            fu_value = fu_value[:47].rstrip() + "…"
        fu_hint = str(followup.get("occurred_at", ""))
    else:
        fu_value, fu_hint = "—", "none scheduled"

    return {
        "rows": [
            {"label": "Events this month", "value": str(this_month)},
            {"label": "Last event", "value": last_value, "hint": last_hint},
            {"label": "Next follow-up", "value": fu_value, "hint": fu_hint},
        ],
        "source": "balm timeline",
        "as_of": now.isoformat(timespec="seconds"),
        "stale": False,
    }


# ---------------------------------------------------------------- then/now
def _card_href(card: str, ref_id: str) -> str:
    return f"/app/{card}?focus={quote(str(ref_id), safe='')}"


def compare_href(card: str, then_ref: str, now_ref: str, kind: str) -> str:
    """Per-card compare-view link for a then/now pair (CONTRACT §8).

    imaging -> the viewer's series-compare mode; labs -> the analyte trend;
    anything else -> the lane page with both refs (the lane decides what to
    do with them).
    """
    card = str(card or "").lower()
    if card == "imaging":
        return (
            "/app/imaging?compare="
            f"{quote(str(then_ref), safe='')},{quote(str(now_ref), safe='')}"
        )
    if card == "labs":
        return f"/app/labs?analyte={quote(str(kind), safe='')}"
    return (
        f"/app/{card or 'timeline'}"
        f"?then={quote(str(then_ref), safe='')}"
        f"&now={quote(str(now_ref), safe='')}"
    )


def pair_events(events: list[dict]) -> list[dict]:
    """Pair the two most recent events of the same (card, kind).

    Returns pairs newest-group-first, e.g. two imaging studies of the same
    body part (same kind string) or two results panels of the same name.
    Groups with fewer than two events yield no pair.
    """
    evs = sort_events(events)
    groups: dict[tuple[str, str], list[dict]] = {}
    order: list[tuple[str, str]] = []
    for e in evs:
        gk = (str(e.get("card", "")).lower(), str(e.get("kind", "")).lower())
        if gk not in groups:
            groups[gk] = []
            order.append(gk)
        if len(groups[gk]) < 2:  # only the two most recent matter
            groups[gk].append(e)
    pairs = []
    for gk in order:
        members = groups[gk]
        if len(members) < 2:
            continue
        now_e, then_e = members[0], members[1]
        card = now_e.get("card", "")
        kind = now_e.get("kind", "")
        pairs.append(
            {
                "card": card,
                "kind": kind,
                "then": _pair_member(then_e),
                "now": _pair_member(now_e),
                "compare_href": compare_href(
                    card, then_e.get("ref_id", ""), now_e.get("ref_id", ""), kind
                ),
            }
        )
    return pairs


def _pair_member(e: dict) -> dict:
    title = str(e.get("title", "")).strip() or "(untitled)"
    return {
        "id": e.get("id"),
        "title": title if len(title) <= 64 else title[:63].rstrip() + "…",
        "occurred_at": e.get("occurred_at", ""),
        "ref_id": e.get("ref_id", ""),
        "href": _card_href(e.get("card", ""), e.get("ref_id", "")),
    }


# ------------------------------------------------------------------ export
def _csv_safe(value: str) -> str:
    """Defang spreadsheet formula injection (=, +, -, @, tab, CR prefixes)."""
    v = str(value)
    if v.startswith(_CSV_DANGER):
        return "'" + v
    return v


CSV_COLUMNS = ("id", "card", "kind", "occurred_at", "title",
               "ref_type", "ref_id", "created")


def export_csv(events: list[dict]) -> bytes:
    """CSV export: RFC 4180 quoting, CRLF rows, UTF-8 BOM for Excel."""
    buf = io.StringIO()
    w = csv.writer(buf, quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    w.writerow(CSV_COLUMNS)
    for e in sort_events(events):
        w.writerow([
            e.get("id"), e.get("card"), e.get("kind"), e.get("occurred_at"),
            _csv_safe(e.get("title", "")), e.get("ref_type"), e.get("ref_id"),
            e.get("created"),
        ])
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")


def export_json(events: list[dict], *, now: datetime | None = None) -> bytes:
    """JSON export of the same rows the CSV carries."""
    payload = {
        "exported_at": (now or _now_utc()).isoformat(timespec="seconds"),
        "count": len(events),
        "events": sort_events(events),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")
