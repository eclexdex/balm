"""EzraChain — lane-local, append-only, hash-chained JSONL (spine-interview).

Mirror of the read-only reference ~/balm-suite/l4-swarm/attending/chain.py
(itself copied from l1-casestore/provenance_bridge.py, mirroring ~/BALM/balm/scribe.py),
adapted to the FROZEN contract (CONTRACT-SPINE.md):

    {"case_id": str, "ts": iso8601-UTC, "event": str, "payload": dict, "prev": sha256hex, "hash": sha256hex}
    hash = sha256 of canonical JSON of all fields except hash; first event prev = 64 zeros.

Deviation from the reference, on purpose: the reference uses prev="GENESIS" for the first
record; the frozen contract says 64 zeros, so GENESIS here is "0"*64. Canonical JSON keeps the
reference serialization exactly (json.dumps(sort_keys=True, default=str)) so the reference
_hash() reproduces every hash in this chain (cross-checked in tests/test_units.py).
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GENESIS = "0" * 64
EVENT_KEYS = ("case_id", "ts", "event", "payload", "prev", "hash")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


def canonical(rec: dict) -> str:
    return json.dumps(rec, sort_keys=True, default=str)


def rec_hash(rec_without_hash: dict) -> str:
    return hashlib.sha256(canonical(rec_without_hash).encode()).hexdigest()


class EzraChain:
    """One chain file per lane; every event carries its own case_id."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._prev = self.chain_head(self.path)

    def log(self, case_id: str, event: str, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise TypeError("payload must be a dict (frozen contract)")
        with self._lock:
            rec = {"case_id": str(case_id), "ts": utc_now(), "event": str(event),
                   "payload": payload, "prev": self._prev}
            rec["hash"] = rec_hash(rec)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(rec, default=str) + "\n"
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())
            self._prev = rec["hash"]
            return rec

    @staticmethod
    def verify_chain(path: Path | str, genesis: str = GENESIS) -> tuple[bool, int, str]:
        """Returns (ok, n_records, reason). Missing file = (True, 0, 'empty')."""
        p = Path(path)
        if not p.exists():
            return True, 0, "empty"
        prev = genesis
        n = 0
        with p.open("r", encoding="utf-8") as f:
            for lineno, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    return False, n, f"line {lineno}: not JSON"
                if tuple(sorted(rec.keys())) != tuple(sorted(EVENT_KEYS)):
                    return False, n, f"line {lineno}: keys {sorted(rec.keys())} != contract"
                if not isinstance(rec.get("payload"), dict):
                    return False, n, f"line {lineno}: payload not a dict"
                claimed = rec.pop("hash")
                if rec.get("prev") != prev:
                    return False, n, f"line {lineno}: prev mismatch"
                if rec_hash(rec) != claimed:
                    return False, n, f"line {lineno}: hash mismatch"
                prev = claimed
                n += 1
        return True, n, "ok"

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
    def events(path: Path | str) -> list[dict]:
        p = Path(path)
        if not p.exists():
            return []
        out = []
        with p.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return out


def _cli(argv: list[str]) -> int:
    import sys
    if len(argv) < 2 or argv[0] not in ("verify", "head"):
        print("usage: python -m interview.chain verify|head <chain.jsonl>", file=sys.stderr)
        return 2
    if argv[0] == "head":
        print(EzraChain.chain_head(argv[1]))
        return 0
    ok, n, reason = EzraChain.verify_chain(argv[1])
    print(json.dumps({"ok": ok, "n": n, "reason": reason, "head": EzraChain.chain_head(argv[1])}))
    return 0 if ok else 1


if __name__ == "__main__":
    import sys
    raise SystemExit(_cli(sys.argv[1:]))
