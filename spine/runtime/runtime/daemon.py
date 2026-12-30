"""Daemon: the loop that makes cases LOOP.

One thread inside the API process. Singleton per RUNTIME_HOME via fcntl.flock(run/daemon.lock);
a second instance on the same home serves the API but never claims work.
Tick order: (1) human replies for awaiting_human/halted_flagged cases; (2) resume orphaned
status=running cases (left by a crash/restart - we hold the lock, so nobody else is running
them); (3) claim the oldest status=ready case and drive it to a gate. One case at a time:
gate calls from this lane are serialized (board: leads serialize their gate calls).
"""
from __future__ import annotations

import fcntl
import json
import os
import threading
import time
import traceback
from typing import Optional

from .casestore import now_iso
from .engine import Engine


class Daemon(threading.Thread):
    def __init__(self, engine: Engine, poll_s: float = 2.0):
        super().__init__(name="spine-runtime-daemon", daemon=True)
        self.engine = engine
        self.poll_s = poll_s
        self.stop_evt = threading.Event()
        self.active = False
        self.lock_held = False
        self.ticks = 0
        self.last_tick_ts: Optional[str] = None
        self.last_error: Optional[str] = None
        self._lockf = None

    # ---------------------------------------------------------------- lifecycle
    def _acquire(self) -> bool:
        s = self.engine.s
        (s.home / "run").mkdir(parents=True, exist_ok=True)
        self._lockf = open(s.home / "run" / "daemon.lock", "a+")
        try:
            fcntl.flock(self._lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._lockf.close()
            self._lockf = None
            return False
        self._lockf.seek(0)
        self._lockf.truncate()
        self._lockf.write(str(os.getpid()))
        self._lockf.flush()
        return True

    def run(self) -> None:
        self.lock_held = self._acquire()
        if not self.lock_held:
            self._log("daemon lock held by another process: API-only mode")
            return
        self.active = True
        self._log(f"daemon start pid={os.getpid()} home={self.engine.s.home}")
        while not self.stop_evt.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - never die silently; log and keep looping
                self.last_error = traceback.format_exc()[-1500:]
                self._log("tick error:\n" + self.last_error)
            self.stop_evt.wait(self.poll_s)
        self.active = False
        self._log("daemon stop")

    def stop(self) -> None:
        from .workers import kill_children
        self.stop_evt.set()
        n = kill_children()
        if n:
            self._log(f"stop: terminated {n} BALM child process group(s) we started")

    # ---------------------------------------------------------------- work
    def tick(self) -> None:
        e = self.engine
        for c in e.store.by_status(["awaiting_human", "halted_flagged"]):
            e.poll_reply(c["case_id"])
        for c in sorted(e.store.by_status(["running"]), key=lambda c: c["updated_ts"]):
            if self.stop_evt.is_set():
                return
            e.run_case(c["case_id"])
        ready = sorted(e.store.by_status(["ready"]), key=lambda c: (c["created_ts"], c["case_id"]))
        if ready and not self.stop_evt.is_set():
            cid = ready[0]["case_id"]
            if e.claim(cid):
                self._heartbeat()
                e.run_case(cid)
        self.ticks += 1
        self.last_tick_ts = now_iso()
        self._heartbeat()

    def _heartbeat(self) -> None:
        s = self.engine.s
        doc = {"pid": os.getpid(), "ts": now_iso(), "ticks": self.ticks,
               "current": self.engine.current}
        tmp = s.home / "run" / f".daemon.json.tmp-{os.getpid()}"
        tmp.write_text(json.dumps(doc))
        os.replace(tmp, s.home / "run" / "daemon.json")

    def _log(self, msg: str) -> None:
        p = self.engine.s.home / "logs" / "daemon.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(f"{now_iso()} {msg}\n")

    def snapshot(self) -> dict:
        return {"active": self.active, "lock_held": self.lock_held, "ticks": self.ticks,
                "last_tick_ts": self.last_tick_ts, "current": self.engine.current,
                "poll_s": self.poll_s, "last_error": (self.last_error or "")[-300:] or None}
