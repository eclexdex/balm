"""Lane EzraChain for spine-runtime: chain/chain.jsonl (ONE chain per lane, all cases).

CONTRACT-SPINE (frozen) record: {"case_id", "ts" iso8601-UTC, "event", "payload": dict, "prev", "hash"}
hash = sha256 of canonical JSON of all fields except hash.
ERRATA-1 (the-operator-agent 2026-11-03 ~03:10 ET, binding): genesis is NOT 64 zeros any more — canonical is
byte-compatible with l4-swarm/attending/chain.py and its GENESIS sentinel; cross-lane verifiers must
use that code path. So this module:
  * writes with the vendored l4 `_hash` / `_now` and prev = vendor.chain.GENESIS ("GENESIS") first;
  * verifies with vendor.chain.EzraChain.verify_chain (the l4 code path) AND contract-shape checks.
Writers serialize through fcntl.flock on chain.jsonl.lock and re-read the on-disk tail under the
lock, so linkage holds across threads AND processes.
Pre-errata chains (first prev = 64 zeros) are migrated by `migrate`: the old file is renamed
byte-for-byte into chain/archive/ and the new chain opens with a `chain_migrated` event that pins
the archived file's sha256, length and head (tamper-evident continuity, nothing rewritten).
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Optional

from vendor.chain import GENESIS as L4_GENESIS   # "GENESIS" — vendored copy, not a cross-lane import
from vendor.chain import EzraChain as L4EzraChain
from vendor.chain import _hash as l4_hash
from vendor.chain import _now as l4_now

GENESIS = L4_GENESIS
LEGACY_GENESIS64 = "0" * 64      # pre-ERRATA-1 contract text; only recognised by `migrate`
KEYS = ("case_id", "ts", "event", "payload", "prev", "hash")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")
LANE_EVENT_ID = "spine-runtime-lane"


def canonical_hash(rec_without_hash: dict) -> str:
    return l4_hash(rec_without_hash)


def _last_line(path: Path) -> Optional[str]:
    """Return the last non-empty line of a file without reading it all."""
    if not path.exists():
        return None
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        end = f.tell()
        if end == 0:
            return None
        buf = b""
        pos = end
        while pos > 0:
            step = min(65536, pos)
            pos -= step
            f.seek(pos)
            buf = f.read(step) + buf
            stripped = buf.rstrip(b"\n")
            if b"\n" in stripped:
                return stripped.rsplit(b"\n", 1)[1].decode("utf-8")
        stripped = buf.rstrip(b"\n")
        return stripped.decode("utf-8") if stripped else None


class LaneChain:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self._tlock = threading.Lock()

    def tail_hash(self) -> str:
        line = _last_line(self.path)
        if not line:
            return GENESIS
        return json.loads(line)["hash"]

    def append(self, case_id: str, event: str, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise TypeError("chain payload must be a dict (contract)")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._tlock, self.lock_path.open("a") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            try:
                rec = {"case_id": case_id, "ts": l4_now(), "event": event,
                       "payload": payload, "prev": self.tail_hash()}
                rec["hash"] = canonical_hash(rec)
                line = json.dumps(rec, default=str) + "\n"
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
                    os.fsync(f.fileno())
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)
        return rec

    # ---- verification: l4 code path (ERRATA-1) + contract shape checks ----
    @staticmethod
    def verify(path: Path | str) -> dict:
        p = Path(path)
        out = {"ok": True, "n": 0, "head": GENESIS, "error": None, "cases": 0,
               "l4_verify_chain": True}
        if not p.exists():
            return out
        out["l4_verify_chain"] = bool(L4EzraChain.verify_chain(p))
        prev = GENESIS
        cases = set()
        with p.open("r", encoding="utf-8") as f:
            for i, raw in enumerate(f, 1):
                line = raw.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError as e:
                    return {**out, "ok": False, "error": f"line {i}: bad json {e}"}
                if tuple(sorted(rec.keys())) != tuple(sorted(KEYS)):
                    return {**out, "ok": False, "error": f"line {i}: keys {sorted(rec.keys())} != contract"}
                if not isinstance(rec["payload"], dict):
                    return {**out, "ok": False, "error": f"line {i}: payload not dict"}
                if not _TS.match(str(rec["ts"])):
                    return {**out, "ok": False, "error": f"line {i}: ts not iso8601-UTC"}
                claimed = rec.pop("hash")
                if not _HEX64.match(str(claimed)):
                    return {**out, "ok": False, "error": f"line {i}: hash not sha256hex"}
                if rec["prev"] != prev:
                    return {**out, "ok": False, "error": f"line {i}: prev linkage broken"}
                if canonical_hash(rec) != claimed:
                    return {**out, "ok": False, "error": f"line {i}: hash mismatch (tamper)"}
                prev = claimed
                cases.add(rec["case_id"])
                out["n"] += 1
        out["head"] = prev
        out["cases"] = len(cases)
        if not out["l4_verify_chain"]:
            return {**out, "ok": False, "error": "l4 EzraChain.verify_chain rejected the chain"}
        return out

    @staticmethod
    def events(path: Path | str, case_id: Optional[str] = None) -> list:
        p = Path(path)
        if not p.exists():
            return []
        out = []
        with p.open("r", encoding="utf-8") as f:
            for raw in f:
                raw = raw.strip()
                if raw:
                    rec = json.loads(raw)
                    if case_id is None or rec.get("case_id") == case_id:
                        out.append(rec)
        return out


def migrate_legacy(path: Path | str) -> dict:
    """ERRATA-1 migration of a pre-errata chain (first prev = 64 zeros). Caller must stop writers."""
    p = Path(path)
    first = None
    if p.exists():
        with p.open("r", encoding="utf-8") as f:
            for raw in f:
                if raw.strip():
                    first = json.loads(raw)
                    break
    if not first or first.get("prev") != LEGACY_GENESIS64:
        return {"migrated": False, "reason": "chain absent, empty, or already l4-genesis"}
    raw_bytes = p.read_bytes()
    lines = [json.loads(x) for x in raw_bytes.decode().splitlines() if x.strip()]
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    arch = p.parent / "archive" / f"chain-genesis64-{stamp}.jsonl"
    arch.parent.mkdir(parents=True, exist_ok=True)
    os.replace(p, arch)                                   # byte-for-byte; nothing rewritten
    rec = LaneChain(p).append(LANE_EVENT_ID, "chain_migrated", {
        "reason": "ERRATA-1: genesis is the l4 GENESIS sentinel, not 64 zeros",
        "archived_path": str(arch), "archived_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "archived_n": len(lines), "archived_head": lines[-1]["hash"],
        "archived_cases": sorted({r["case_id"] for r in lines})})
    return {"migrated": True, "archive": str(arch), "archived_n": len(lines), "new_first": rec["hash"]}


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "verify":
        res = LaneChain.verify(argv[1])
        print(json.dumps(res))
        return 0 if res["ok"] else 1
    if len(argv) >= 2 and argv[0] == "migrate":
        print(json.dumps(migrate_legacy(argv[1])))
        return 0
    print("usage: python -m runtime.chainlog verify|migrate <chain.jsonl>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
