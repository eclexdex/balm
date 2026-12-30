"""ERRATA E41, swarm group: a job kind may say how many of its jobs run at once
(`max_running`), so that long jobs cannot hold every worker (bug hunt 2026-11-24:
two Swarm reviews held both workers and nobody's document was read). Invented data only."""
from __future__ import annotations

import threading
import time

from balm.core import db, jobs
from balm.testing import make_harness


def _status(job_id):
    return db.get_db().execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()["status"]


def test_a_kind_at_its_cap_waits_and_every_other_kind_is_claimed_meanwhile():
    h = make_harness(lanes=[])
    gate = threading.Event()
    started = []

    def long_job(ctx):
        started.append(ctx.job_id)
        gate.wait(timeout=20)
        return {}

    def short_job(ctx):
        return {}

    long_job.max_running = 1
    jobs.register("e41.long", long_job)
    jobs.register("e41.short", short_job)
    try:
        ac = h.login()
        uid = ac.user["id"]
        first = jobs.submit("e41.long", uid, {})
        second = jobs.submit("e41.long", uid, {})
        other = jobs.submit("e41.short", uid, {})
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and _status(other) != "done":
            time.sleep(0.05)
        # jobs of the same second are taken in id order: either long job may be the one that runs
        assert sorted((_status(first), _status(second))) == ["queued", "running"] and _status(other) == "done"
        assert len(started) == 1, "the other long job is not started while one runs"
        gate.set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and {_status(first), _status(second)} != {"done"}:
            time.sleep(0.05)
        assert (_status(first), _status(second)) == ("done", "done") and sorted(started) == sorted([first, second])
        assert jobs._RUNNING == {}
    finally:
        gate.set()
        h.close()
        jobs._HANDLERS.pop("e41.long", None)
        jobs._HANDLERS.pop("e41.short", None)


def test_a_kind_without_a_cap_is_claimed_as_before():
    h = make_harness(lanes=[])
    gate = threading.Event()

    def held(ctx):
        gate.wait(timeout=20)
        return {}

    jobs.register("e41.free", held)
    try:
        ac = h.login()
        a, b = (jobs.submit("e41.free", ac.user["id"], {}) for _ in range(2))
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and (_status(a), _status(b)) != ("running", "running"):
            time.sleep(0.05)
        assert (_status(a), _status(b)) == ("running", "running"), "both workers take it"
    finally:
        gate.set()
        h.close()
        jobs._HANDLERS.pop("e41.free", None)
