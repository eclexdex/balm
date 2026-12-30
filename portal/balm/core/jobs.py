"""balm.core.jobs — background jobs (CONTRACT §3).

register(kind, handler); submit(kind, user_id, payload) -> job_id (payload
stored encrypted); get(job_id, user_id) -> Job (status queued|running|done|
failed); a worker pool (2 threads) runs handlers; jobs survive restarts
(queued/running rows restart as queued), except a kind whose handler says
`rerun_after_restart = False`: one of those that was running when the process
stopped ends as failed with the code `interrupted` and is never started again
by itself (see restart_requeue).

A job that cannot start yet waits in the queue, never in a worker (ERRATA
E41): the two workers serve every job of every person, so one that sat
waiting held all the others up. A handler with `can_start()` keeps the jobs
of its kind in the queue while it answers False (_claim); a handler that
finds, once started, that it cannot go on yet raises Later before doing any
work, and its job goes back to the queue as it was (_run).
"""
from __future__ import annotations

import base64
import json
import secrets
import sys
import threading
from dataclasses import dataclass

from . import crypto, db

WORKER_COUNT = 2
# Workers must never sit inside a DB call longer than stop()'s join budget,
# otherwise closing connections at harness teardown races their statements
# (sqlite use-after-free). 2 s << 2 x 3 s join rounds.
WORKER_BUSY_TIMEOUT_MS = 2000


# jobs.error of a job that was cut off by a stop or a restart and is not run
# again by itself. A fixed code, with no sealed detail: the pages say it in words.
INTERRUPTED = "interrupted"


class JobNotFound(Exception):
    """Unknown job OR a job owned by another user (404, never 403)."""


class Interrupted(Exception):
    """Raised inside a handler that gave its work up because the server is
    stopping (JobContext.checkpoint). The job ends as failed, `interrupted`."""


class Later(Exception):
    """Raised by a handler, before it has done any work, that cannot start
    yet because something that runs one at a time is taken (the account
    export builds one archive at a time). The job goes back to the queue as
    it was and the worker is free at once. The handler's `can_start()` says
    when it can start: until then no worker takes a job of its kind."""


@dataclass
class Job:
    id: str
    kind: str
    status: str
    progress: int
    result: object
    error: str | None
    created: str
    updated: str


class JobContext:
    def __init__(self, user_id: str, payload: dict, ukey, ai, lit, blobs, job_id: str):
        self.user_id = user_id
        self.payload = payload
        self.ukey = ukey
        self.ai = ai
        self.lit = lit
        self.blobs = blobs
        self.job_id = job_id

    def progress(self, pct: int, stage: str) -> None:
        con = db.get_db()
        pct = max(0, min(100, int(pct)))
        with db.tx(con):
            con.execute(
                "UPDATE jobs SET progress_pct=?, progress_stage=?, updated=?"
                " WHERE id=?",
                (pct, stage[:64], db.now_iso(), self.job_id),
            )

    def checkpoint(self) -> None:
        """For a long handler, between pieces of its work: raises Interrupted
        once the server is stopping, so the worker does not hold the stop up."""
        if _STOP.is_set():
            raise Interrupted()


_HANDLERS: dict[str, object] = {}
_LOCK = threading.Lock()
_STOP = threading.Event()
_THREADS: list[threading.Thread] = []
_WAKE = threading.Event()
_APP = None  # app ref for ai/lit state
# The jobs this process's workers are running now, job id -> kind. A handler may carry
# `max_running = n`: at most n jobs of its kind run at once in this process; a further one waits in
# the queue while every other kind is claimed as before. A Swarm review holds a worker for 20 to 45
# minutes, and two of them held both, so nobody's document was read meanwhile (bug hunt 2026-11-24).
_RUNNING: dict[str, str] = {}
_CLAIM_LOCK = threading.Lock()


def running_now(job_id: str) -> bool:
    """A worker of this process is running this job at this moment. A row
    that says running while this is False was left so by a final state write
    that failed: nothing is going to finish it before the next start."""
    return job_id in _RUNNING


def register(kind: str, handler) -> None:
    _HANDLERS[kind] = handler


def handlers() -> dict:
    return dict(_HANDLERS)


def restart_requeue() -> None:
    """Restart semantics: queued stays queued, running restarts as queued.

    Not every job may be started again by itself. One that was running when
    the process died may be the reason it died (the account export of a large
    account once took more memory than the service is allowed); queued again
    at every start, it would kill the server at every start. A handler that
    carries `rerun_after_restart = False` is run at most once per request: its
    interrupted job ends here as failed with the code `interrupted`, and the
    person asks for it again. A job of such a kind that was still waiting in
    the queue has not been tried yet and stays queued."""
    con = db.get_db()
    once = sorted(kind for kind, handler in _HANDLERS.items()
                  if getattr(handler, "rerun_after_restart", True) is False)
    now = db.now_iso()
    with db.tx(con):
        if once:
            con.execute(
                "UPDATE jobs SET status='failed', error=?, error_enc=NULL, updated=?"
                f" WHERE status='running' AND kind IN ({','.join('?' * len(once))})",
                (INTERRUPTED, now, *once),
            )
        con.execute(
            "UPDATE jobs SET status='queued', updated=? WHERE status IN"
            " ('queued','running')",
            (now,),
        )


def bind(app) -> None:
    """Attach to an app instance; requeue interrupted jobs (restart semantics)."""
    global _APP
    _APP = app
    for kind, handler in getattr(app.state, "lane_jobs", {}).items():
        register(kind, handler)
    restart_requeue()  # after the handlers are known: they say what may be run again


def start(app=None) -> None:
    if app is not None:
        bind(app)
    with _LOCK:
        # reuse threads that a previous stop() failed to join (they are
        # healthy workers parked on _STOP) instead of stacking new ones
        alive = [t for t in _THREADS if t.is_alive()]
        _THREADS[:] = alive
        if _THREADS:
            _STOP.clear()
            _WAKE.set()
            return
        _STOP.clear()
        for i in range(WORKER_COUNT):
            t = threading.Thread(target=_worker_loop, name=f"balm-job-{i}", daemon=True)
            t.start()
            _THREADS.append(t)


def stop() -> None:
    """Stop the worker pool and JOIN it. Bounded: a worker never blocks on
    the DB longer than WORKER_BUSY_TIMEOUT_MS, so two join rounds are
    decisive; a survivor (only possible with a stuck handler) is reported
    on stderr and kept in _THREADS for the next start() to reuse."""
    _STOP.set()
    _WAKE.set()
    with _LOCK:
        for _round in range(2):
            for t in _THREADS:
                if t.is_alive():
                    t.join(timeout=3.0)
        for t in _THREADS:
            if t.is_alive():
                print(
                    f"balm.jobs: worker {t.name} did not stop within 6s; "
                    "its connection is NOT safe to close",
                    file=sys.stderr,
                )
        if any(t.is_alive() for t in _THREADS):
            raise RuntimeError("jobs workers still active; database close refused")


def operational_snapshot() -> dict:
    """Fixed state counts and actual worker liveness, without identities/kind labels.

    'done' means task completion, not success or clinical validity. A failed
    observation is unknown, never a fabricated empty/healthy queue.
    """
    with _LOCK:
        live = sum(t.is_alive() for t in _THREADS)
    value = {"source_status": "unknown", "observed_at": db.now_iso(),
             "live_workers": live, "expected_workers": WORKER_COUNT,
             "pool_state": "running" if live else "stopped",
             "counts": None, "completed_with_error": None}
    try:
        rows = db.get_db().execute(
            "SELECT status,COUNT(*) AS n,SUM(CASE WHEN error IS NOT NULL"
            " OR error_enc IS NOT NULL THEN 1 ELSE 0 END) AS errors"
            " FROM jobs GROUP BY status"
        ).fetchall()
        counts = dict.fromkeys(("queued", "running", "done", "failed", "other"), 0)
        with_error = 0
        for row in rows:
            status = row["status"] if row["status"] in counts else "other"
            counts[status] += int(row["n"])
            if status == "done":
                with_error += int(row["errors"] or 0)
        value.update(source_status="observed", counts=counts,
                     completed_with_error=with_error)
    except Exception:
        pass  # no exception values in this operational observation
    return value


def _services():
    ai = getattr(_APP.state, "ai", None) if _APP is not None else None
    lit = getattr(_APP.state, "lit", None) if _APP is not None else None
    blobs = getattr(_APP.state, "blobs", None) if _APP is not None else None
    return ai, lit, blobs


def submit(kind: str, user_id: str, payload: dict) -> str:
    if kind not in _HANDLERS:
        raise KeyError(f"no handler registered for job kind {kind!r}")
    job_id = "j_" + secrets.token_hex(12)
    con = db.get_db()
    now = db.now_iso()
    with db.tx(con):
        crypto.require_active_user(user_id, con)
        ukey = crypto.keyring.for_user(user_id)
        payload_enc = ukey.seal_json(payload, f"job:{job_id}:payload")
        con.execute(
            "INSERT INTO jobs(id, kind, user_id, status, payload_enc, created,"
            " updated) VALUES(?,?,?,?,?,?,?)",
            (job_id, kind, user_id, "queued", payload_enc, now, now),
        )
    _WAKE.set()
    return job_id


def _load_job(row) -> Job:
    result = None
    if row["result_enc"] is not None:
        try:
            ukey = crypto.keyring.for_user(row["user_id"])
            env = ukey.open_json(row["result_enc"], f"job:{row['id']}:result")
            result = (
                base64.b64decode(env["d"]) if env.get("t") == "bytes"
                else env.get("d")
            )
        except crypto.CryptoError:
            result = None
    error = row["error"]
    keys = row.keys()
    if error is not None and "error_enc" in keys and row["error_enc"] is not None:
        try:
            # QL-3: the owner sees the full detail; at rest it is sealed
            error = crypto.master_open(
                bytes(row["error_enc"]), f"job:{row['id']}:error"
            ).decode("utf-8", "replace")
        except crypto.CryptoError:
            error = row["error"]  # machine code only
    return Job(
        id=row["id"],
        kind=row["kind"],
        status=row["status"],
        progress=row["progress_pct"],
        result=result,
        error=error,
        created=row["created"],
        updated=row["updated"],
    )


def get(job_id: str, user_id: str) -> Job:
    con = db.get_db()
    row = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if row is None or row["user_id"] != user_id:
        raise JobNotFound(job_id)  # other user's job -> NotFound, never 403
    return _load_job(row)


def _worker_db():
    """The calling worker's thread-local connection, with a SHORT busy
    timeout so a blocked claim can never outlive stop()'s join budget."""
    con = db.get_db()
    con.execute(f"PRAGMA busy_timeout={WORKER_BUSY_TIMEOUT_MS}")
    return con


def _waiting_kinds() -> list[str]:
    """The kinds whose handler says, through `can_start()`, that none of its
    jobs can start now. A check that fails holds its own kind, never others.
    Asked inside the claim's transaction, so a job put back by another
    worker is seen together with the reason it was put back; a check must be
    quick and must not block."""
    held = []
    for kind, handler in list(_HANDLERS.items()):
        can_start = getattr(handler, "can_start", None)
        if can_start is None:
            continue
        try:
            ready = bool(can_start())
        except Exception:  # noqa: BLE001
            ready = False
        if not ready:
            held.append(kind)
    return sorted(held)


def _full_kinds() -> list[str]:
    """The kinds whose `max_running` jobs are all running in this process now."""
    running: dict[str, int] = {}
    for kind in _RUNNING.values():
        running[kind] = running.get(kind, 0) + 1
    return sorted(kind for kind, handler in _HANDLERS.items()
                  if type(getattr(handler, "max_running", None)) is int
                  and running.get(kind, 0) >= max(1, handler.max_running))


def _claim() -> str | None:
    con = _worker_db()
    row = None
    with _CLAIM_LOCK:  # one claim at a time in this process: a kind's count is read and raised together
        try:
            with db.tx(con):
                held = sorted(set(_waiting_kinds()) | set(_full_kinds()))
                row = con.execute(
                    "SELECT j.id, j.kind FROM jobs j JOIN users u ON u.id=j.user_id"
                    " WHERE j.status='queued' AND u.disabled=0"
                    " AND NOT EXISTS (SELECT 1 FROM user_shredded s WHERE s.user_id=j.user_id)"
                    + (f" AND j.kind NOT IN ({','.join('?' * len(held))})" if held else "")
                    + " ORDER BY j.created, j.id LIMIT 1", held
                ).fetchone()
                if row is None:
                    return None
                cur = con.execute(
                    "UPDATE jobs SET status='running', updated=? WHERE id=? AND status='queued'",
                    (db.now_iso(), row["id"]),
                )
                if cur.rowcount != 1:
                    return None
                # running_now() says so before any other connection can read the row.
                _RUNNING[row["id"]] = row["kind"]
        except BaseException:
            # A commit that fails leaves the row queued: it is not running, and it must not
            # count against its kind's `max_running`.
            if row is not None:
                _RUNNING.pop(row["id"], None)
            raise
        return row["id"]


def _run(job_id: str) -> None:
    con = _worker_db()
    row = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if row is None:
        return
    handler = _HANDLERS.get(row["kind"])
    if handler is None:
        with db.tx(con):
            con.execute(
                "UPDATE jobs SET status='failed', error='no handler', updated=?"
                " WHERE id=?",
                (db.now_iso(), job_id),
            )
        return
    try:
        ukey = crypto.keyring.for_user(row["user_id"])
        payload = ukey.open_json(row["payload_enc"], f"job:{job_id}:payload")
        ai, lit, blobs = _services()
        ctx = JobContext(row["user_id"], payload, ukey, ai, lit, blobs, job_id)
        result = handler(ctx)
        if isinstance(result, dict):
            env = {"t": "json", "d": result}
        else:
            env = {"t": "bytes", "d": base64.b64encode(bytes(result or b"")).decode()}
        with db.tx(con):
            con.execute(
                "UPDATE jobs SET status='done', result_enc=?, progress_pct=100,"
                " updated=? WHERE id=?",
                (ukey.seal_json(env, f"job:{job_id}:result"), db.now_iso(), job_id),
            )
    except Later:
        # It could not start yet: back in the queue as it was asked for, and
        # this worker is free for the next job.
        with db.tx(con):
            con.execute(
                "UPDATE jobs SET status='queued', progress_pct=0, progress_stage=NULL,"
                " updated=? WHERE id=? AND status='running'",
                (db.now_iso(), job_id),
            )
    except Exception as e:  # noqa: BLE001 — job errors are recorded, not raised
        # QL-3: exception text routinely embeds user values (parse errors
        # quote the offending input); store a machine code in the plaintext
        # column and seal the detail for the owner under the master key.
        code = type(e).__name__[:64]
        try:
            detail = crypto.master_seal(
                f"{type(e).__name__}: {e}"[:500].encode("utf-8", "replace"),
                f"job:{job_id}:error",
            )
        except crypto.CryptoError:
            detail = None
        if isinstance(e, Interrupted):
            code, detail = INTERRUPTED, None
        with db.tx(con):
            con.execute(
                "UPDATE jobs SET status='failed', error=?, error_enc=?,"
                " updated=? WHERE id=?",
                (code, detail, db.now_iso(), job_id),
            )


def _worker_loop() -> None:
    while not _STOP.is_set():
        try:
            job_id = _claim()
        except Exception:  # db not ready yet; never dump exception/request values
            print("balm.jobs worker: claim_failed", file=sys.stderr)
            job_id = None
        if job_id is None:
            _WAKE.wait(timeout=0.25)
            _WAKE.clear()
            continue
        try:
            _run(job_id)
        except Exception:  # failed reads/state writes must not expose values or kill the pool
            print("balm.jobs worker: run_failed", file=sys.stderr)
            # A claimed job with unavailable state remains unknown/running for
            # reconciliation; never fabricate a successful result.
        finally:
            with _CLAIM_LOCK:
                _RUNNING.pop(job_id, None)
            _WAKE.set()  # a job of a capped kind, or one whose check now passes, may be claimed


# Connections must never be closed underneath a worker statement (sqlite
# use-after-free -> SIGSEGV). db.open()/close_all() run this before closing.
db.set_close_guard(stop)
