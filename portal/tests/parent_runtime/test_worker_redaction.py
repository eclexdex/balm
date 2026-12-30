"""A failed worker read must not leak exception values or kill the pool."""
import threading
import time

from balm.core import db, jobs


def test_actual_worker_read_failure_is_redacted_and_next_job_runs(full_app, monkeypatch, capsys):
    owner = full_app.account()
    # Register real jobs. Only the DB failure seam is injected; actual _claim,
    # _run and queue/status/encryption machinery execute.
    jobs.register('parent.read_failure', lambda ctx: {'must_not_run': True})
    jobs.register('parent.next', lambda ctx: {'completed': True})
    failing_job = jobs.submit('parent.read_failure', owner.uid, {})
    stop, wake = threading.Event(), threading.Event()
    original = jobs._worker_db
    calls, escaped = [], []
    marker = 'SYNTHETIC_EXCEPTION_VALUE_MUST_NOT_REACH_STDERR'
    def once_broken():
        calls.append(True)
        if len(calls) == 2:  # first real claim succeeds; _run's pre-try read fails
            raise RuntimeError(marker)
        return original()
    def exception_hook(args):
        escaped.append(type(args.exc_value).__name__)
    monkeypatch.setattr(jobs, '_STOP', stop)
    monkeypatch.setattr(jobs, '_WAKE', wake)
    monkeypatch.setattr(jobs, '_worker_db', once_broken)
    monkeypatch.setattr(threading, 'excepthook', exception_hook)
    worker = threading.Thread(target=jobs._worker_loop, name='parent-owned-worker-witness')
    worker.start()
    try:
        deadline = time.monotonic() + 3
        while len(calls) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(calls) >= 2
        next_job = jobs.submit('parent.next', owner.uid, {})
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and jobs.get(next_job, owner.uid).status != 'done':
            time.sleep(0.01)
        assert not escaped, 'worker runtime exception escaped to the thread hook'
        assert worker.is_alive()
        assert jobs.get(next_job, owner.uid).result == {'completed': True}
        assert jobs.get(failing_job, owner.uid).status != 'done'
        output = capsys.readouterr()
        assert marker not in output.out + output.err
        assert output.err.count('balm.jobs worker: run_failed') == 1
    finally:
        stop.set()
        wake.set()
        worker.join(timeout=3)
        assert not worker.is_alive()
