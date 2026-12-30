"""Append-only JSONL transcripts + atomic JSON snapshots (spine-interview).

Transcript lines are themselves hash-linked: every line carries `prev` = sha256 of the previous
line's exact bytes (64 zeros for the first). The lane chain additionally records the sha256 of
the transcript lines each audit event covers, so an edit to either file is detectable.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from .chain import utc_now

ZERO = "0" * 64


def line_sha(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def atomic_write_json(path: Path, obj: Any, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2, sort_keys=True, default=str)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


class Transcript:
    """One append-only JSONL file per session. Never rewritten, never truncated."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self.seq = 0
        self.prev = ZERO
        if self.path.exists():
            for ev, raw in self.read_raw():
                self.seq = ev["seq"]
                self.prev = line_sha(raw)

    def read_raw(self) -> list[tuple[dict, str]]:
        out = []
        if not self.path.exists():
            return out
        with self.path.open("r", encoding="utf-8") as f:
            for raw in f:
                raw = raw.rstrip("\n")
                if raw:
                    out.append((json.loads(raw), raw))
        return out

    def events(self) -> list[dict]:
        return [ev for ev, _ in self.read_raw()]

    def append(self, etype: str, **fields: Any) -> tuple[dict, str]:
        with self._lock:
            ev = {"seq": self.seq + 1, "ts": utc_now(), "type": etype, "prev": self.prev}
            for k, v in fields.items():
                if k in ev:
                    raise ValueError(f"reserved transcript field {k}")
                ev[k] = v
            raw = json.dumps(ev, sort_keys=True, default=str, ensure_ascii=False)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            new = not self.path.exists()
            with self.path.open("a", encoding="utf-8") as f:
                f.write(raw + "\n")
                f.flush()
                os.fsync(f.fileno())
            if new:
                os.chmod(self.path, 0o600)
            self.seq = ev["seq"]
            self.prev = line_sha(raw)
            return ev, line_sha(raw)

    @staticmethod
    def verify(path: Path) -> tuple[bool, int, str]:
        p = Path(path)
        if not p.exists():
            return True, 0, "empty"
        prev = ZERO
        n = 0
        with p.open("r", encoding="utf-8") as f:
            for lineno, raw in enumerate(f, 1):
                raw = raw.rstrip("\n")
                if not raw:
                    continue
                ev = json.loads(raw)
                if ev.get("seq") != n + 1:
                    return False, n, f"line {lineno}: seq {ev.get('seq')} != {n + 1}"
                if ev.get("prev") != prev:
                    return False, n, f"line {lineno}: prev link broken"
                prev = line_sha(raw)
                n += 1
        return True, n, "ok"


def append_jsonl(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, sort_keys=True, default=str) + "\n")
        f.flush()
        os.fsync(f.fileno())
