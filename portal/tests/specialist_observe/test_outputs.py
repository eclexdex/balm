"""Exercise actual request/AI/job/error outputs with unique synthetic markers."""
import asyncio
from dataclasses import replace
import io
import logging
from pathlib import Path
import sqlite3
import threading
from types import SimpleNamespace

import pytest
from starlette.datastructures import Headers

from balm.core import ai, audit, consent, crypto, db, jobs, logs, web


def no_leak(text, values):
    if any(value and value in text for value in values):
        raise AssertionError('operational output disclosed synthetic sensitive data')


def output(caplog, capsys):
    captured = capsys.readouterr()
    return caplog.text + captured.out + captured.err


@pytest.mark.parametrize('kind', ['request', 'sql', 'crypto', 'upload', 'ai', 'auth', 'consent', 'unknown', 'csrf'])
def test_actual_production_requests_redact_output(production, sensitive, caplog, capsys, monkeypatch, kind):
    p = production
    u = p.account(scopes=('ai_processing',) if kind == 'ai' else ())
    values = [sensitive.clinical, sensitive.token, sensitive.password, sensitive.provider,
              sensitive.filename, u.uid]
    def provider_error(*args, **kwargs):
        raise ai.AIUnavailable(sensitive.provider + sensitive.clinical)
    monkeypatch.setattr(ai, '_http_post', provider_error)
    with caplog.at_level(logging.INFO, logger='balm.req'):
        if kind == 'request':
            response = p.client.post('/api/observe/fail/' + sensitive.clinical + '?secret=' + sensitive.token,
                                     json={'text': sensitive.clinical, 'token': sensitive.password}, headers=u.headers)
            expected = 500
        elif kind in ('sql', 'crypto'):
            response = p.client.post('/api/observe/' + kind, json={'text': sensitive.clinical}, headers=u.headers)
            expected = 500
        elif kind == 'upload':
            response = p.client.post('/api/observe/upload?secret=' + sensitive.token,
                                     files={'file': (sensitive.filename, sensitive.clinical.encode(), 'application/pdf')},
                                     headers=u.headers)
            expected = 500
        elif kind in ('ai', 'consent'):
            response = p.client.post('/api/observe/ai', json={'text': sensitive.clinical}, headers=u.headers)
            expected = 503 if kind == 'ai' else 409
        elif kind == 'auth':
            p.client.cookies.clear()
            response = p.client.post('/api/auth/login', json={'email': sensitive.clinical + '@fixture.test',
                                    'password': sensitive.password}, headers={'Origin': p.settings.public_origin})
            expected = 401
        elif kind == 'unknown':
            response = p.client.get('/api/' + sensitive.clinical + '?token=' + sensitive.token)
            expected = 404
        else:
            response = p.client.post('/api/observe/sql?secret=' + sensitive.token,
                                     json={'text': sensitive.clinical}, headers={**u.headers, 'X-BALM-CSRF': sensitive.token})
            expected = 403
    assert response.status_code == expected
    no_leak(output(caplog, capsys), values)
    req = [record for record in caplog.records if record.name == 'balm.req']
    assert req and req[-1].args[2] == expected
    assert req[-1].exc_info is None and req[-1].stack_info is None
    assert req[-1].args[3] >= 0
    if kind == 'request':
        assert req[-1].args[1] == '/api/observe/fail/{item_id}'
    if kind in ('sql', 'request', 'upload'):
        assert any(record.getMessage() == 'request_failed' for record in caplog.records)
    if kind == 'crypto':
        assert any(record.getMessage() == 'request_crypto_failure' for record in caplog.records)
    # Audit is a subject-scoped custody record, NOT operational telemetry: IDs remain by contract.
    rows = db.get_db().execute('SELECT action, meta_json, ip_hmac FROM audit_log').fetchall()
    no_leak(str([tuple(row) for row in rows]), values)
    assert audit.verify_chain().ok


def test_leak_detector_negative_control(sensitive):
    with pytest.raises(AssertionError, match='disclosed'):
        no_leak('deliberately unsafe sink: ' + sensitive.token, [sensitive.token])


@pytest.mark.parametrize('fault', ['provider_error', 'model_injection', 'success'])
def test_real_ai_serialization_audit_is_bounded(production, sensitive, monkeypatch, caplog, capsys, fault):
    u = production.account()
    import httpx
    import json
    calls = []
    def transport(request):
        calls.append(json.loads(request.content))
        if fault == 'provider_error':
            raise httpx.ConnectError(sensitive.provider + sensitive.token)
        data = {'model': sensitive.provider if fault == 'model_injection' else ai.MODELS['chat'],
                'choices': [{'message': {'content': sensitive.clinical}}],
                'usage': {'prompt_tokens': 13, 'completion_tokens': 7}}
        return httpx.Response(200, json=data, headers={'x-litellm-model-id': ai.CHAT_DEPLOYMENT_ID})
    real_client = httpx.Client
    def client_factory(*args, **kwargs):
        kwargs['transport'] = httpx.MockTransport(transport)
        return real_client(*args, **kwargs)
    monkeypatch.setattr(ai.httpx, 'Client', client_factory)
    monkeypatch.setattr(ai, '_auth_header', lambda: {'Authorization': 'Bearer ' + sensitive.token})
    settings = replace(production.settings, ai_base='https://synthetic.invalid', ai_allowlist=('synthetic.invalid:443',))
    monkeypatch.setattr(ai, '_SETTINGS', settings)
    client = ai.AIClient(settings)
    if fault == 'success':
        result = client.chat([{'role': 'user', 'content': sensitive.clinical}], purpose='observe.chat', user_id=u.uid)
        assert result.text == sensitive.clinical
    else:
        with pytest.raises(ai.AIUnavailable):
            client.chat([{'role': 'user', 'content': sensitive.clinical}], purpose='observe.chat', user_id=u.uid)
    assert calls and calls[0]['messages'][0]['content'] == sensitive.clinical
    rows = db.get_db().execute("SELECT meta_json FROM audit_log WHERE action='ai.call'").fetchall()
    assert len(rows) == 1
    import json
    meta = json.loads(rows[0]['meta_json'])
    assert meta['model'] == ai.MODELS['chat'] and meta['purpose'] == 'observe.chat'
    assert meta['ok'] is (fault == 'success')
    no_leak(str(meta) + output(caplog, capsys), [sensitive.clinical, sensitive.token, sensitive.provider, u.uid])


@pytest.mark.parametrize('fault', ['handler', 'key_missing', 'claim'])
def test_job_failures_preserve_outcome_without_operational_values(production, sensitive, monkeypatch, caplog, capsys, fault):
    u = production.account()
    if fault == 'claim':
        stopped = threading.Event()
        def broken_claim():
            stopped.set()
            raise sqlite3.OperationalError(sensitive.clinical + sensitive.token)
        monkeypatch.setattr(jobs, '_STOP', stopped)
        monkeypatch.setattr(jobs, '_claim', broken_claim)
        jobs._worker_loop()
        text = output(caplog, capsys)
        assert 'claim_failed' in text
        no_leak(text, [sensitive.clinical, sensitive.token, u.uid])
        return
    def fail(ctx):
        raise RuntimeError(ctx.payload['text'] + sensitive.filename + sensitive.provider)
    monkeypatch.setitem(jobs._HANDLERS, 'observe.failure', fail)
    job_id = jobs.submit('observe.failure', u.uid, {'text': sensitive.clinical})
    if fault == 'key_missing':
        monkeypatch.setattr(crypto, '_MASTER', None)
    jobs._run(job_id)
    row = db.get_db().execute('SELECT status,error,error_enc FROM jobs WHERE id=?', (job_id,)).fetchone()
    assert row['status'] == 'failed'
    assert row['error'] == ('CryptoError' if fault == 'key_missing' else 'RuntimeError')
    no_leak(row['error'] + output(caplog, capsys), [sensitive.clinical, sensitive.filename, sensitive.provider, u.uid])
    if fault == 'handler':
        owner = jobs.get(job_id, u.uid)
        assert sensitive.clinical in owner.error  # sealed owner detail is not an operational log
        other = production.account()
        with pytest.raises(jobs.JobNotFound):
            jobs.get(job_id, other.uid)


@pytest.mark.parametrize('fault', ['cancel', 'disconnect', 'truncated'])
def test_upload_abort_never_logs_filename_or_body(production, sensitive, caplog, capsys, fault):
    from starlette.requests import ClientDisconnect
    from balm.core.upload_sink import UPLOAD_ADMISSION
    class Request:
        headers = Headers({'Content-Type': 'multipart/form-data; boundary=observe'})
        async def stream(self):
            yield ('--observe\r\nContent-Disposition: form-data; name="file"; filename="' + sensitive.filename + '"\r\n\r\n').encode()
            yield sensitive.clinical.encode()
            if fault == 'cancel':
                raise asyncio.CancelledError()
            if fault == 'disconnect':
                raise ClientDisconnect()
    error = asyncio.CancelledError if fault == 'cancel' else ClientDisconnect if fault == 'disconnect' else web.BadRequest
    with pytest.raises(error):
        asyncio.run(web._parse_uploads(Request(), production.settings))
    lease = UPLOAD_ADMISSION.acquire(production.settings.upload_max_mb * 1024 * 1024 + web.JSON_MAX_BYTES)
    lease.release()
    no_leak(output(caplog, capsys), [sensitive.filename, sensitive.clinical])


def test_audit_subject_scope_and_erasure_retention(production, sensitive, caplog, capsys):
    owner, other = production.account(), production.account()
    first = audit.record(owner.uid, 'observe.view', subject_user_id=owner.uid, target_type='blob', target_id='synthetic-id')
    audit.record(other.uid, 'observe.view', subject_user_id=other.uid)
    crypto.keyring.for_user(owner.uid)
    crypto.keyring.shred(owner.uid)
    erased = audit.record(owner.uid, 'account.delete', subject_user_id=owner.uid, meta={'blobs_deleted': 0})
    result = audit.for_subject(owner.uid)
    assert {row['seq'] for row in result} == {first, erased}
    assert all(row['subject_user_id'] == owner.uid for row in result)
    assert len(audit.for_subject(other.uid)) == 1
    assert audit.verify_chain().ok
    no_leak(output(caplog, capsys), [owner.uid, other.uid, sensitive.token])
