"""Offline observations of cross-zone gaps; expected red gates are separate."""
import io
import json
import logging
import os
from pathlib import Path
import threading
import traceback

import pytest

from balm.core import crypto, jobs, logs


def test_request_logging_survives_unavailable_hash_key(core, caplog, sensitive, monkeypatch, no_leak):
    def missing(purpose):
        raise crypto.CryptoError(sensitive.provider)
    monkeypatch.setattr(crypto, 'secret', missing)
    with caplog.at_level(logging.INFO, logger='balm.req'):
        logs.request_line('POST', '/api/observe/crypto', 500, 3, sensitive.clinical)
    no_leak(caplog.text, [sensitive.clinical, sensitive.provider])
    assert 'POST /api/observe/crypto 500 3ms user=unavailable' in caplog.text


def test_real_worker_run_failure_does_not_escape_to_thread_traceback(production, sensitive, monkeypatch, capsys):
    # Retained counterexample, converted after the parent's reproduced fix.
    stop = threading.Event()
    capture = io.StringIO()
    escaped = []
    def claim():
        return 'j_synthetic_owned'
    def broken_db():
        stop.set()
        raise RuntimeError(sensitive.provider + sensitive.clinical)
    def hook(args):
        escaped.append(type(args.exc_value).__name__)
        traceback.print_exception(args.exc_type, args.exc_value, args.exc_traceback, file=capture)
    monkeypatch.setattr(jobs, '_STOP', stop)
    monkeypatch.setattr(jobs, '_claim', claim)
    monkeypatch.setattr(jobs, '_worker_db', broken_db)
    monkeypatch.setattr(threading, 'excepthook', hook)
    worker = threading.Thread(target=jobs._worker_loop, name='observe-owned-counterexample')
    worker.start()
    worker.join(timeout=3)
    try:
        assert not worker.is_alive()
        assert escaped == []
        trace = capture.getvalue()
        assert not trace
        output = capsys.readouterr()
        assert sensitive.provider not in output.out + output.err
        assert sensitive.clinical not in output.out + output.err
        assert 'balm.jobs worker: run_failed' in output.err
        report = {'classification': 'FIXED_PARENT_JOBS', 'worker_stopped_normally': True,
                  'exception_values_reach_default_thread_traceback': False,
                  'captured_values_persisted': False,
                  'required_parent_scope': 'balm/core/jobs.py:_worker_loop/_run'}
        directory = os.environ.get('OBSERVE_ORIGINS')
        if directory:
            (Path(directory) / 'worker-gap.json').write_text(json.dumps(report, indent=2) + '\n')
    finally:
        stop.set()
        worker.join(timeout=3)
        capture.close()


def test_admin_health_is_not_worker_or_model_readiness(production, monkeypatch):
    # Existing admin-only API reports connectivity, not backlog/model provisioning.
    from balm.core import admin
    u = production.account(role='admin')
    attempts = []
    monkeypatch.setattr(admin.ai_mod, '_http_get', lambda *args, **kwargs: attempts.append(args))
    response = production.client.get('/api/admin/health', headers=u.headers)
    assert response.status_code == 200
    health = response.json()['data']['health']
    assert health['gate'] == 'unset' and health['litsearch'] == 'unset'
    assert not attempts
    assert 'workers' not in health and 'backlog' not in health and 'metrics' not in health
    member = production.account()
    assert production.client.get('/api/admin/health', headers=member.headers).status_code == 403
