"""EzraChain — lane-local, append-only, hash-chained JSONL log for LEAD-CONSENT.

ATTRIBUTION / PROVENANCE (adapted copy, not an import):
  source: the-runtime-host:~/balm-suite/l4-swarm/attending/chain.py (lane S4-L4, 2026-10-28),
  which was itself copied read-only from l1-casestore/provenance_bridge.py, mirroring
  ~/BALM/balm/scribe.py. Read-only reference; nothing is imported across lanes.

Contract (CONTRACT-SPINE.md, FROZEN 2026-11-03):
  {"case_id": str, "ts": iso8601-UTC, "event": str, "payload": dict, "prev": sha256hex, "hash": sha256hex}
  hash = sha256 of canonical JSON of all fields except hash; first event prev = 64 zeros.

Adaptations vs the reference, and why:
  1. GENESIS = "0"*64 (contract). The reference and BALM Scribe use the literal string "GENESIS";
     verify_detail()/verify_chain() take `genesis=` so reference-format chains still verify
     (genesis=REF_GENESIS). See RECEIPT Pushback.
  2. Hash algorithm UNCHANGED from the reference: sha256(json.dumps(rec_without_hash,
     sort_keys=True, default=str)) -- that is the de-facto "canonical JSON" of the stack.
  3. Line bytes UNCHANGED: json.dumps(rec, default=str) + "\n", key order
     case_id, ts, event, payload, prev, hash.
  4. Strict verify: exact key set, field types, hex shapes, and a truncated/garbled line fail
     the chain (the reference silently tolerated some of these).
  5. append() re-reads the head from disk every time (no cached head) and fsyncs; callers
     serialize writers with an exclusive flock (store.py holds the lane custody lock).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Optional, Tuple

GENESIS = "0" * 64          # contract genesis
REF_GENESIS = "GENESIS"     # l4-swarm chain.py / BALM Scribe genesis
EVENT_KEYS = ("case_id", "ts", "event", "payload", "prev", "hash")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def canon_hash(rec: dict) -> str:
    """sha256 over the reference's canonical JSON (sort_keys, default separators)."""
    return hashlib.sha256(json.dumps(rec, sort_keys=True, default=str).encode()).hexdigest()


def read_jsonl(path: Path | str) -> list:
    """Strict reader: every non-empty line must be a JSON object."""
    p = Path(path)
    if not p.exists():
        return []
    out = []
    with p.open("r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            s = line.strip()
            if not s:
                continue
            obj = json.loads(s)  # raises on garbage -> caller reports integrity fault
            if not isinstance(obj, dict):
                raise ValueError(f"{p.name} line {lineno}: not a JSON object")
            out.append(obj)
    return out


def verify_detail(path: Path | str, genesis: str = GENESIS) -> Tuple[bool, int, str, Optional[str]]:
    """Return (ok, n_events, head_hash, error). Empty/absent chain -> (True, 0, genesis, None)."""
    p = Path(path)
    prev = genesis
    n = 0
    if not p.exists():
        return True, 0, genesis, None
    raw = p.read_bytes()
    if raw and not raw.endswith(b"\n"):
        return False, n, prev, "file does not end with newline (truncated append?)"
    for lineno, line in enumerate(raw.decode("utf-8").splitlines(), 1):
        s = line.strip()
        if not s:
            continue
        try:
            rec = json.loads(s)
        except Exception as e:  # noqa: BLE001
            return False, n, prev, f"line {lineno}: not JSON ({e.__class__.__name__})"
        if not isinstance(rec, dict):
            return False, n, prev, f"line {lineno}: not an object"
        if tuple(sorted(rec)) != tuple(sorted(EVENT_KEYS)):
            return False, n, prev, f"line {lineno}: key set {sorted(rec)} != contract {sorted(EVENT_KEYS)}"
        claimed = rec.pop("hash")
        if not (isinstance(rec["case_id"], str) and isinstance(rec["event"], str)
                and isinstance(rec["payload"], dict) and isinstance(rec["ts"], str)
                and _TS.match(rec["ts"])):
            return False, n, prev, f"line {lineno}: field types/ts format violate contract"
        if not (isinstance(claimed, str) and _HEX64.match(claimed)):
            return False, n, prev, f"line {lineno}: hash is not sha256 hex"
        if rec.get("prev") != prev:
            return False, n, prev, f"line {lineno}: prev mismatch (chain broken/reordered/deleted)"
        if canon_hash(rec) != claimed:
            return False, n, prev, f"line {lineno}: hash mismatch (record tampered)"
        prev = claimed
        n += 1
    return True, n, prev, None


def append_bytes(path: Path | str, data: bytes) -> None:
    """O_APPEND write of the whole buffer + fsync. Never seeks, never truncates, never renames."""
    fd = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
    try:
        view = memoryview(data)
        while view:
            n = os.write(fd, view)
            view = view[n:]
        os.fsync(fd)
    finally:
        os.close(fd)


def verify_chain(path: Path | str, genesis: str = GENESIS) -> bool:
    return verify_detail(path, genesis)[0]


def chain_head(path: Path | str, genesis: str = GENESIS) -> str:
    head = genesis
    for rec in read_jsonl(path):
        head = rec.get("hash", head)
    return head


class EzraChain:
    """Append-only lane chain. NOT internally locked: hold the lane custody lock when appending."""

    def __init__(self, path: Path | str, genesis: str = GENESIS):
        self.path = Path(path)
        self.genesis = genesis

    def head(self) -> str:
        return chain_head(self.path, self.genesis)

    def append(self, case_id: str, event: str, payload: dict[str, Any]) -> dict:
        rec = {"case_id": case_id, "ts": now_iso(), "event": event,
               "payload": payload, "prev": self.head()}
        rec["hash"] = canon_hash(rec)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        append_bytes(self.path, (json.dumps(rec, default=str) + "\n").encode("utf-8"))
        return rec

    def events(self) -> list:
        return read_jsonl(self.path)
