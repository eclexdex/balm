"""balm.lanes.proof.engine — pure library for the Proof & integrity card.

Three views over CORE + ANCHOR public APIs (no direct table writes; reads go
through balm.core.audit / balm.anchor.service callables passed in by routes):

1. "Who touched my data" — filtered views of the caller's OWN audit slice
   (audit.for_subject) with a chain-ok badge computed from the slice alone
   (members never see another user's rows; global verify is admin-only).
2. Anchor checkpoints — anchor rows that cover at least one of the caller's
   audit seqs, plus how many of their events are still awaiting an anchor.
3. Evidence pack — select blobs -> sha256 manifest + audit-chain slice +
   inclusion proofs -> deterministic zip (built by the job in routes.py),
   verified offline by verify_pack.py (stdlib, shipped inside every pack).

Hash format is CONTRACT §3 (replicated here so the library stays core-free):
  hash = sha256(canonical(event_without_hash))
  canonical = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
  prev_hash of seq 1 = 64 zeros.
"""
from __future__ import annotations

import json
import re
import zoneinfo
from datetime import datetime, timezone

ZERO_HASH = "0" * 64
TITLE_MAX = 120

# pack caps (kept modest: job result is a blob; zips live in memory)
PACK_MAX_FILES = 200
PACK_MAX_BYTES = 64 * 1024 * 1024
PACK_MAX_EVENTS = 2000
PACK_MAX_PROOFS = 100

PACK_FORMAT = "balm-evidence-pack/1"

_KIND_RE = re.compile(r"^[a-z][a-z0-9_.]{0,63}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ACTOR_VALUES = ("me", "others")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class BadParam(Exception):
    """Invalid query/body parameter -> 400."""


class PackTooLarge(Exception):
    """Selection exceeds a pack cap -> 400 with which cap."""


class NotFound(Exception):
    """Row/job not found OR owned by someone else -> 404, never 403."""


# --------------------------------------------------------------- hashing
def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True)


def event_hash(event: dict) -> str:
    import hashlib

    body = {k: v for k, v in event.items() if k != "hash"}
    return hashlib.sha256(canonical(body).encode("ascii")).hexdigest()


# ------------------------------------------------------------ chain slice
def chain_slice_ok(events: list[dict]) -> dict:
    """Verify the caller's slice from the slice ALONE (CONTRACT ownership:
    no other rows are read). Checks every event's hash recomputes and that
    seq-adjacent events link (prev_hash == previous hash). Gaps between the
    caller's events are expected (other people's rows live there) and are
    counted, not failed. The first event's prev_hash is accepted (it points
    at a row outside the slice) unless it is seq 1 (must be 64 zeros).
    """
    events = sorted(events, key=lambda e: e["seq"])
    checked = 0
    gaps = 0
    links = 0
    prev = None
    for ev in events:
        if event_hash(ev) != ev.get("hash"):
            return {"ok": False, "checked": checked, "links": links,
                    "gaps": gaps, "first_bad_seq": ev["seq"]}
        if prev is not None:
            if ev["seq"] == prev["seq"] + 1:
                if ev.get("prev_hash") != prev["hash"]:
                    return {"ok": False, "checked": checked, "links": links,
                            "gaps": gaps, "first_bad_seq": ev["seq"]}
                links += 1
            else:
                gaps += 1
        elif ev["seq"] == 1 and ev.get("prev_hash") != ZERO_HASH:
            return {"ok": False, "checked": checked, "links": links,
                    "gaps": gaps, "first_bad_seq": 1}
        prev = ev
        checked += 1
    return {"ok": True, "checked": checked, "links": links, "gaps": gaps,
            "first_bad_seq": None}


# -------------------------------------------------------------- filtering
def check_kind(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    v = v.strip().lower()
    if not _KIND_RE.match(v):
        raise BadParam("kind must match [a-z][a-z0-9_.]{0,63}")
    return v


def check_actor(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    v = v.strip().lower()
    if v not in _ACTOR_VALUES:
        raise BadParam("actor must be 'me' or 'others'")
    return v


def check_date(v: str | None, name: str) -> str | None:
    if v is None or v == "":
        return None
    v = v.strip()
    if not _DATE_RE.match(v):
        raise BadParam(f"{name} must be YYYY-MM-DD")
    from datetime import date

    try:
        date.fromisoformat(v)  # rejects 2026-13-07 etc.
    except ValueError:
        raise BadParam(f"{name} is not a real date") from None
    return v


def check_limit(v: str | None, default: int = 50, hi: int = 200) -> int:
    if v is None or v == "":
        return default
    try:
        n = int(v)
    except ValueError:
        raise BadParam("limit must be an integer") from None
    if not 1 <= n <= hi:
        raise BadParam(f"limit must be 1..{hi}")
    return n


def check_before(v: str | None) -> int | None:
    if v is None or v == "":
        return None
    try:
        n = int(v)
    except ValueError:
        raise BadParam("before must be an integer seq") from None
    if n < 1:
        raise BadParam("before must be >= 1")
    return n


def local_day(ts: str, tz: str = "UTC") -> str:
    """The calendar day (YYYY-MM-DD) of an ISO timestamp in zone `tz`, the
    person's own (core's validated X-BALM-TZ); the UTC day when the zone is UTC
    or unknown, or the time cannot be read."""
    ts = str(ts or "")
    if tz and tz != "UTC":
        try:
            moment = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            return moment.astimezone(zoneinfo.ZoneInfo(tz)).date().isoformat()
        except Exception:  # noqa: BLE001 — unknown zone or unreadable time
            pass
    return ts[:10]


def filter_events(events: list[dict], *, user_id: str, kind: str | None,
                  actor: str | None, date_from: str | None,
                  date_to: str | None, before: int | None,
                  limit: int, tz: str = "UTC") -> tuple[list[dict], bool]:
    """Filter + paginate a member slice (newest first). From/To are days in
    zone `tz`, the person's own: the page shows each entry's local time, and
    an evening entry in the Americas is already the next day in UTC. Returns
    (page, has_more)."""
    out = []
    for ev in sorted(events, key=lambda e: e["seq"], reverse=True):
        if before is not None and ev["seq"] >= before:
            continue
        if kind is not None and not ev["action"].startswith(kind):
            continue
        if actor == "me" and ev.get("actor_id") != user_id:
            continue
        if actor == "others" and ev.get("actor_id") == user_id:
            continue
        day = local_day(ev["ts"], tz) if (date_from or date_to) else ""
        if date_from and day < date_from:
            continue
        if date_to and day > date_to:
            continue
        out.append(ev)
    has_more = len(out) > limit
    return out[:limit], has_more


def actor_label(ev: dict, user_id: str) -> str:
    a = ev.get("actor_id")
    if a is None:
        return "system"
    return "you" if a == user_id else "someone else"


# ------------------------------------------------------- anchor checkpoints
def user_anchor_view(my_seqs: list[int], anchors: list[dict],
                     *, mode: str, env: str) -> dict:
    """Which anchor checkpoints cover the caller's events.

    Pure: my_seqs = the caller's audit seqs (from their own slice only),
    anchors = anchor rows (public fields). An anchor is "mine" iff its
    [from_seq, to_seq] covers >= 1 of my seqs — that leaks nothing about
    other users.
    """
    seqs = sorted(set(int(s) for s in my_seqs))
    covered = set()
    checkpoints = []
    for a in sorted(anchors, key=lambda r: int(r["id"]), reverse=True):
        lo, hi = int(a["from_seq"]), int(a["to_seq"])
        mine = [s for s in seqs if lo <= s <= hi]
        if not mine:
            continue
        covered.update(mine)
        checkpoints.append({
            "id": int(a["id"]),
            "from_seq": lo,
            "to_seq": hi,
            "root_hex": a["root_hex"],
            "payload_hex": a.get("payload_hex"),
            "mode": a.get("mode"),
            "status": a.get("status"),
            "txid": a.get("txid"),
            "created": a.get("created"),
            "my_events": len(mine),
            "my_first_seq": mine[0],
            "my_last_seq": mine[-1],
            "my_provable_seqs": mine,  # per-event proof fetch hints
        })
    last_to = max((int(a["to_seq"]) for a in anchors), default=0)
    pending = [s for s in seqs if s > last_to]
    return {
        "mode": mode,
        "dev_mode": env != "prod",
        "my_events": len(seqs),
        "covered": len(covered),
        "pending": len(pending),
        "pending_from_seq": pending[0] if pending else None,
        "last_anchored_to_seq": last_to,
        "checkpoints": checkpoints,
    }


# ------------------------------------------------------------ pack naming
MEMBER_NAME_MAX = 60
_EXT_RE = re.compile(r"[A-Za-z0-9]{1,10}")
# the type of a stored file that came with a name without one (a DICOM UID,
# BALM's own text read of a document)
_MIME_EXT = {
    "application/pdf": ".pdf", "application/dicom": ".dcm", "text/plain": ".txt",
    "application/json": ".json", "text/csv": ".csv", "application/xml": ".xml",
    "text/xml": ".xml", "image/png": ".png", "image/jpeg": ".jpg",
    "image/tiff": ".tif", "image/gif": ".gif", "image/webp": ".webp",
    "image/heic": ".heic", "application/zip": ".zip",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
}


def sanitize_member_name(name: str | None, fallback: str,
                         mime: str | None = None) -> str:
    """Safe zip member basename: no separators, no leading dot, strict
    charset — kills ../ and absolute-path traversal — at most 60 characters,
    and the file keeps its type: the extension is split off BEFORE the name is
    cut or cleaned (a long or non-Latin name used to lose it), and comes from
    the mime type when the name has none."""
    raw = (name or "").strip()
    base, ext = raw, ""
    dot = raw.rfind(".")
    tail = raw[dot + 1:] if dot > 0 else ""
    if _EXT_RE.fullmatch(tail) and not tail.isdigit():  # "UID.271" is no type
        base, ext = raw[:dot], "." + tail
    if not ext:
        ext = _MIME_EXT.get(str(mime or "").split(";")[0].strip().lower(), "")
    base = _SAFE_NAME_RE.sub("-", base).strip("-.")
    room = MEMBER_NAME_MAX - len(ext)
    if len(base) > room:
        base = base[:room].rpartition("-")[0] or base[:room]
    base = base.rstrip("-.") or "record"
    return f"{base}{ext}"


def member_path(idx: int, name: str | None, fallback: str,
                mime: str | None = None) -> str:
    return f"records/{idx:03d}-{sanitize_member_name(name, fallback, mime)}"


# ------------------------------------------------------------ pack manifest
def check_blob_ids(v) -> list[str] | None:
    """None (or absent) = all the caller's blobs; else a list of ids."""
    if v is None:
        return None
    if not isinstance(v, list):
        raise BadParam("blob_ids must be a list")
    if len(v) > PACK_MAX_FILES:
        raise PackTooLarge(f"too many files (max {PACK_MAX_FILES})")
    ids: list[str] = []
    for x in v:
        if not isinstance(x, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", x):
            raise BadParam("blob_ids entries must be [A-Za-z0-9_-]{1,64}")
        if x not in ids:
            ids.append(x)
    return ids


def check_pack_selection(metas: list[dict]) -> None:
    """Enforce caps BEFORE any decryption (fail fast, honest error)."""
    if len(metas) > PACK_MAX_FILES:
        raise PackTooLarge(f"too many files (max {PACK_MAX_FILES})")
    total = sum(int(m["size"]) for m in metas)
    if total > PACK_MAX_BYTES:
        raise PackTooLarge(
            f"selection too large ({total} bytes > {PACK_MAX_BYTES})")


def build_manifest(*, generated: str, user_id: str, files: list[dict],
                   audit_events: list[dict] | None,
                   anchors: list[dict], proofs: list[dict],
                   truncated_notes: dict | None = None) -> dict:
    evs = sorted(audit_events or [], key=lambda e: e["seq"])
    if len(evs) > PACK_MAX_EVENTS:
        evs = evs[-PACK_MAX_EVENTS:]
    m = {
        "format": PACK_FORMAT,
        "generated": generated,
        "user_id": user_id,
        "files": files,
        "audit": {
            "included": audit_events is not None,
            "events": evs,
            "note": ("earliest events dropped (pack cap "
                      f"{PACK_MAX_EVENTS})") if (audit_events is not None
                      and len(audit_events) > PACK_MAX_EVENTS) else None,
        },
        "anchors": [
            {"id": int(a["id"]), "from_seq": int(a["from_seq"]),
             "to_seq": int(a["to_seq"]), "root_hex": a["root_hex"],
             "payload_hex": a.get("payload_hex"), "mode": a.get("mode"),
             "status": a.get("status"), "txid": a.get("txid"),
             "created": a.get("created")}
            for a in sorted(anchors, key=lambda r: int(r["id"]))
        ],
        "proofs": proofs,
    }
    if truncated_notes:
        m["truncated"] = truncated_notes
    return m


def build_readme(*, manifest_sha256: str, n_files: int, total_bytes: int,
                 mode: str, env: str, generated: str) -> str:
    # Production can only prepare anchors (deploy/validate.py): promise
    # nothing a prepared anchor does not give (ERRATA E41).
    dev = ("PREPARE MODE: anchors are recorded on the BALM server only and are\n"
           "NOT broadcast to BSV, so no checkpoint carries a txid. They\n"
           "prove nothing to someone outside BALM: whoever runs the server\n"
           "could rebuild them. Keep this zip and its sha256 to compare later."
           if mode == "prepare" else
           f"Anchors are broadcast to BSV ({mode}); check the txid on any BSV\n"
           "explorer: its OP_RETURN must equal the checkpoint's payload_hex.")
    return f"""BALM evidence pack
==================

Generated : {generated}
Files     : {n_files} ({total_bytes} bytes of records)
Pack mode : anchor={mode} env={env}
Manifest sha256 (of manifest.json): {manifest_sha256}

What this is
------------
A self-verifying snapshot of selected records from your BALM account,
bound to the tamper-evident audit chain:

  * records/       your selected files, byte-for-byte as stored
  * manifest.json  sha256 + size of every file, your audit-chain slice
                   (seq, hash, prev_hash per event), the anchor checkpoints
                   covering it, and RFC 6962 inclusion proofs
  * verify_pack.py a dependency-free verifier (stdlib Python 3 only)
  * verify_proof.py the anchor lane's standalone proof verifier (stdlib)

Verify offline (nothing is sent anywhere)
-----------------------------------------
  python3 verify_pack.py balm-evidence-pack.zip

It recomputes every file hash against the manifest, re-derives every audit
event hash and the seq-adjacent prev_hash links, re-derives each anchor's
OP_RETURN payload binding (BALM magic || version || merkle root || to_seq)
and verifies every inclusion proof against its recorded root and against
the entry it names, and says which entries carry no proof.

Single event proof (the same JSON is downloadable per event from the app):
  python3 verify_proof.py <proof.json>

{dev}

Honesty
-------
* In-pack chain checks cover YOUR events. A gap between two of them is an
  entry that is not in this pack (in a pack as BALM built it, another
  account's); gaps are counted, not guessed. Only an entry with an inclusion
  proof is tied to an anchor.
* Any entry, proven or not, can be taken out together with its proof and
  leaves at most a gap. This check does not show that the pack holds all
  of your entries.
* An entry not covered by an anchor in this pack may still be anchored on
  the BALM server: a pack does not always list every anchor.
* A verified pack proves the records + chain state AT PACK TIME. Keep the
  zip and its sha256 to make later comparison meaningful.
* All data in this pack is synthetic in non-prod environments.
"""


MIGRATIONS: list[tuple[int, str]] = [
    (1, """
CREATE TABLE IF NOT EXISTS proof_pack_downloads (
    job_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    blob_id TEXT NOT NULL,
    downloaded_at TEXT NOT NULL
);
"""),
]
