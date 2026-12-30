# ---------------------------------------------------------------------------
# VENDORED COPY of lanes/l4-swarm/attending/chain.py for the standalone case runtime.
# Source sha256: ab2e438a38d5ffdbb50fbe7d18154fec979542d62b9b2d7761bed3b55d73b05a
# ---------------------------------------------------------------------------
"""Ezra-format hash-chained append-only JSONL log (lane-local).

Record format copied READ-ONLY from
~/balm-suite/l1-casestore/provenance_bridge.py (which mirrors
~/BALM/balm/scribe.py — never written to):
    record = {case_id, ts, event, payload, prev, hash}
    hash   = sha256(json.dumps(record_without_hash, sort_keys=True, default=str))
    prev   = previous record hash, "GENESIS" for the first.
Same algorithm, so Scribe.verify_chain cross-verifies (as proven in S2-L1b).
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

GENESIS = "GENESIS"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _hash(rec: dict) -> str:
    return hashlib.sha256(json.dumps(rec, sort_keys=True, default=str).encode()).hexdigest()


class EzraChain:
    """Lane-local append-only log in Ezra's exact format."""

    def __init__(self, path: Path | str, case_id: str):
        self.path = Path(path)
        self.case_id = case_id
        self._prev = self._tail_hash()

    def _tail_hash(self) -> str:
        return self.chain_head(self.path)

    def log(self, event: str, payload: Any) -> dict:
        rec = {"case_id": self.case_id, "ts": _now(), "event": event,
               "payload": payload, "prev": self._prev}
        rec["hash"] = _hash(rec)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str) + "\n")
        self._prev = rec["hash"]
        return rec

    @staticmethod
    def verify_chain(path: Path | str) -> bool:
        prev = GENESIS
        p = Path(path)
        if not p.exists():
            return True
        with p.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                claimed = rec.pop("hash")
                if rec.get("prev") != prev:
                    return False
                if _hash(rec) != claimed:
                    return False
                prev = claimed
        return True

    @staticmethod
    def chain_head(path: Path | str) -> str:
        p = Path(path)
        head = GENESIS
        if not p.exists():
            return head
        with p.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        head = json.loads(line)["hash"]
                    except Exception:
                        pass
        return head

    @staticmethod
    def events(path: Path | str) -> list:
        out = []
        with Path(path).open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return out
