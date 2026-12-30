"""How much a swarm run may use, and how its model calls share the gate.

Limits are settings (balm.core.config: BALM_SWARM_RUN_TOKENS, BALM_SWARM_MAX_ROUNDS,
BALM_SWARM_REFEREE_RUNS, BALM_SWARM_PARALLEL_CHAT, BALM_SWARM_PARALLEL_REASON), so
the operator can raise them when the gate's own limits are raised. The per-call
output limit and deadline are the AI client's (balm.core.ai, per role).

Independent calls of one round run at the same time, at most `parallel` in
flight on each model backend ("chat" = the text model, "reason" = the reasoning
model). The count is per backend for the whole process, not per run: two runs
going at once share it, because the limit is the gate operator's.

Calls run on a small standing pool of threads (like the home page's card pool):
each keeps one database connection for the audit rows the AI client writes, so
the number of connections is bounded. A run always waits for every call it
started before it returns or fails, so no connection is ever closed under a
call in flight.
"""
from __future__ import annotations

import concurrent.futures
import queue
import threading
from dataclasses import dataclass
from typing import Callable

from balm.core import config as config_mod

BACKENDS = ("chat", "reason")


@dataclass(frozen=True)
class Limits:
    run_tokens: int = config_mod.SWARM_RUN_TOKENS_DEFAULT
    max_rounds: int = config_mod.SWARM_MAX_ROUNDS_DEFAULT
    referee_runs: int = config_mod.SWARM_REFEREE_RUNS_DEFAULT
    parallel_chat: int = config_mod.SWARM_PARALLEL_DEFAULT
    parallel_reason: int = config_mod.SWARM_PARALLEL_DEFAULT
    tournament_rows: int = config_mod.SWARM_TOURNAMENT_ROWS_DEFAULT  # 0 or 1 = no pairwise comparison

    def parallel(self, backend: str) -> int:
        return self.parallel_reason if backend == "reason" else self.parallel_chat

    @property
    def serial(self) -> bool:
        """One call at a time on both backends: calls then run in order on the
        calling thread, exactly as they are listed."""
        return self.parallel_chat <= 1 and self.parallel_reason <= 1


def _bounded(value, default: int, low: int, high: int) -> int:
    if type(value) is not int:
        return default
    return max(low, min(high, value))


def from_settings(settings) -> Limits:
    """The run's limits from the app's Settings; a missing or odd value falls
    back to the default (Settings.validate_for_start refuses odd values at start)."""
    c = config_mod
    return Limits(
        run_tokens=_bounded(getattr(settings, "swarm_run_tokens", None), c.SWARM_RUN_TOKENS_DEFAULT,
                            1, c.SWARM_RUN_TOKENS_MAX),
        max_rounds=_bounded(getattr(settings, "swarm_max_rounds", None), c.SWARM_MAX_ROUNDS_DEFAULT,
                            c.SWARM_MAX_ROUNDS_MIN, c.SWARM_MAX_ROUNDS_MAX),
        referee_runs=_bounded(getattr(settings, "swarm_referee_runs", None), c.SWARM_REFEREE_RUNS_DEFAULT,
                              c.SWARM_REFEREE_RUNS_MIN, c.SWARM_REFEREE_RUNS_MAX),
        parallel_chat=_bounded(getattr(settings, "swarm_parallel_chat", None), c.SWARM_PARALLEL_DEFAULT,
                               c.SWARM_PARALLEL_MIN, c.SWARM_PARALLEL_MAX),
        parallel_reason=_bounded(getattr(settings, "swarm_parallel_reason", None), c.SWARM_PARALLEL_DEFAULT,
                                 c.SWARM_PARALLEL_MIN, c.SWARM_PARALLEL_MAX),
        tournament_rows=_bounded(getattr(settings, "swarm_tournament_rows", None), c.SWARM_TOURNAMENT_ROWS_DEFAULT,
                                 c.SWARM_TOURNAMENT_ROWS_MIN, c.SWARM_TOURNAMENT_ROWS_MAX),
    )


class _Gate:
    """At most `limit` calls in flight on one backend, across every run."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self.in_flight = 0
        self.peak = 0

    def enter(self, limit: int) -> None:
        with self._cond:
            while self.in_flight >= max(1, limit):
                self._cond.wait()
            self.in_flight += 1
            self.peak = max(self.peak, self.in_flight)

    def leave(self) -> None:
        with self._cond:
            self.in_flight -= 1
            self._cond.notify_all()


GATES: dict[str, _Gate] = {name: _Gate() for name in BACKENDS}

# Two job workers can each run a swarm, each with up to SWARM_PARALLEL_MAX calls
# in flight on each of the two backends; a thread waiting for its backend's
# gate costs nothing.
_POOL = concurrent.futures.ThreadPoolExecutor(
    max_workers=config_mod.SWARM_PARALLEL_MAX * len(BACKENDS) * 2, thread_name_prefix="balm-swarm")


@dataclass
class Task:
    """One model call of a round: `fn()` makes it and returns whatever the round
    needs; `backend` says whose gate it waits at; `key` names it to the round."""
    key: str
    backend: str
    fn: Callable[[], object]


@dataclass
class Outcome:
    key: str
    value: object = None
    error: BaseException | None = None


class NotStarted(Exception):
    """The call was never made: the round was stopped before its turn came."""


EVENT_ERROR = "__event_error__"


def run_tasks(tasks: list[Task], limits: Limits,
              on_event: Callable[[str, str], None] | None = None,
              fatal: Callable[[BaseException], bool] | None = None) -> dict[str, Outcome]:
    """Run every task and return {key: Outcome}, always for all of them.

    `on_event(kind, key)` is called on the CALLING thread, kind "start" when a
    call goes in flight and "done" when it has come back, so the caller can
    store progress from its own thread. Nothing is raised here: a task's
    exception is its Outcome's `error`. When a task ends with an error that
    `fatal` says stops the run (a withdrawn consent, a spent budget), or when
    `on_event` itself raises (its error is the outcome under EVENT_ERROR), the
    calls not yet in flight are not made (NotStarted); the ones in flight are
    always waited for, so every task has finished by the time this returns."""
    out: dict[str, Outcome] = {}
    if not tasks:
        return out
    stop = threading.Event()

    def one(task: Task, started: Callable[[], None]) -> Outcome:
        gate = GATES["reason" if task.backend == "reason" else "chat"]
        gate.enter(limits.parallel(task.backend))
        try:
            if stop.is_set():
                return Outcome(task.key, error=NotStarted(task.key))
            started()
            try:
                return Outcome(task.key, value=task.fn())
            except BaseException as exc:  # noqa: BLE001 — handed to the caller as the task's outcome
                if fatal is not None and fatal(exc):
                    stop.set()
                return Outcome(task.key, error=exc)
        finally:
            gate.leave()

    def tell(kind: str, key: str) -> None:
        nonlocal on_event
        if on_event is None:
            return
        try:
            on_event(kind, key)
        except BaseException as exc:  # noqa: BLE001 — e.g. consent withdrawn while storing progress
            on_event = None
            stop.set()
            out.setdefault(EVENT_ERROR, Outcome(EVENT_ERROR, error=exc))

    if limits.serial or len(tasks) == 1:
        for task in tasks:
            out[task.key] = one(task, lambda task=task: tell("start", task.key))
            tell("done", task.key)
        return out

    events: queue.Queue = queue.Queue()

    def work(task: Task) -> None:
        outcome = one(task, lambda: events.put(("start", task.key, None)))
        events.put(("done", task.key, outcome))

    for task in tasks:
        _POOL.submit(work, task)
    pending = len(tasks)
    while pending:
        kind, key, outcome = events.get()
        if kind == "done":
            out[key] = outcome
            pending -= 1
        tell(kind, key)
    return out
