"""Chain — EzraChain event log per CONTRACT-SPINE.md (FROZEN).

Record: {"case_id": str, "ts": iso8601-UTC, "event": str, "payload": dict,
         "prev": sha256hex, "hash": sha256hex}
hash = sha256 of canonical JSON of all fields except hash
(canonical = json.dumps(rec, sort_keys=True, default=str) — mirrors the
l4-swarm/attending/chain.py reference algorithm).
First event prev = 64 zeros ("0"*64) per CONTRACT-SPINE.md.
NOTE: the l4 reference chain.py uses the string "GENESIS" as first prev —
that contradicts the frozen contract text; the contract wins here (see
Pushback in RECEIPT.md). verify() accepts both genesis forms but the lane
chain is written with 64 zeros.
Single chain file per lane: <lane>/chain/chain.jsonl (contract), records
carry case_id; appends are thread-locked.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

GENESIS = "0" * 64
_ALT_GENESIS = "GENESIS"  # l4 reference form, accepted on verify only


def _hash(rec: dict) -> str:
    return hashlib.sha256(json.dumps(rec, sort_keys=True, default=str).encode()).hexdigest()


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class LaneChain:
    """Append-only lane-level hash chain (one file, many case_ids)."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._prev = self._tail_hash()

    def _tail_hash(self) -> str:
        head = GENESIS
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line:
                    try:
                        head = json.loads(line)["hash"]
                    except Exception:
                        pass
        return head

    def log(self, case_id: str, event: str, payload: dict) -> dict:
        with self._lock:
            rec = {"case_id": case_id, "ts": _now(), "event": event,
                   "payload": payload, "prev": self._prev}
            rec["hash"] = _hash(rec)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, default=str) + "\n")
            self._prev = rec["hash"]
            return rec

    @staticmethod
    def verify(path: Path | str) -> tuple[bool, str]:
        p = Path(path)
        if not p.exists():
            return True, "empty chain (no file) is valid"
        prev = GENESIS
        n = 0
        with p.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                claimed = rec.pop("hash")
                if n == 0 and rec.get("prev") == _ALT_GENESIS:
                    prev = _ALT_GENESIS  # tolerate l4-reference genesis
                if rec.get("prev") != prev:
                    return False, f"record {n}: prev mismatch (want {prev}, got {rec.get('prev')})"
                if _hash(rec) != claimed:
                    return False, f"record {n}: hash mismatch"
                prev = claimed
                n += 1
        return True, f"verified {n} records"

    @staticmethod
    def head(path: Path | str) -> str | None:
        p = Path(path)
        if not p.exists():
            return None
        head = None
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    head = json.loads(line)["hash"]
                except Exception:
                    pass
        return head


if __name__ == "__main__":
    import sys
    ok, msg = LaneChain.verify(sys.argv[1] if len(sys.argv) > 1 else "chain/chain.jsonl")
    print(("CHAIN_OK " if ok else "CHAIN_FAIL ") + msg)
    sys.exit(0 if ok else 1)
