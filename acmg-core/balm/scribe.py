"""Ezra — the Scribe. Append-only, hash-chained event log: lightweight attestation.

Every record carries the hash of the previous record, so any insertion, deletion,
or edit anywhere in the chain breaks verification downstream. This is the Edge-tier
form of the spec's immutable attestation substrate (Sigstore/Rekor at Sanctuary)."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any

GENESIS = "GENESIS"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _hash(rec: dict) -> str:
    return hashlib.sha256(json.dumps(rec, sort_keys=True, default=str).encode()).hexdigest()


class Scribe:
    def __init__(self, path: Path, case_id: str):
        self.path = Path(path)
        self.case_id = case_id
        self._lock = threading.Lock()
        self._prev = self._tail_hash()

    def _tail_hash(self) -> str:
        if not self.path.exists():
            return GENESIS
        last = GENESIS
        with self.path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        last = json.loads(line)["hash"]
                    except Exception:
                        pass
        return last

    def log(self, event: str, payload: Any) -> dict:
        with self._lock:
            rec = {
                "case_id": self.case_id,
                "ts": _now(),
                "event": event,
                "payload": payload,
                "prev": self._prev,
            }
            rec["hash"] = _hash(rec)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, default=str) + "\n")
            self._prev = rec["hash"]
            return rec

    @staticmethod
    def verify_chain(path: Path) -> bool:
        """Return True iff the on-disk chain is intact and untampered."""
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
    def chain_head(path: Path) -> str:
        """Return the hash of the LAST record in the chain (the chain-head / provenance
        hash). This single SHA-256 attests the entire ordered log: changing any earlier
        record changes every subsequent hash, so the head is a tamper-evident fingerprint
        of the whole case. Returns GENESIS for an empty/absent log."""
        p = Path(path)
        if not p.exists():
            return GENESIS
        head = GENESIS
        with p.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    head = json.loads(line)["hash"]
                except Exception:
                    pass
        return head
