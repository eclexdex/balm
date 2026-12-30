"""Wholly generated production-Settings fixtures; no network or external data."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import sys
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from balm.core import ai, audit, auth, consent, crypto, db, jobs, onboard_tune, sessions, web
from balm.core.config import Settings
from balm.core.lanes import Lane, Route

ROOT = Path(__file__).resolve().parents[2]


def assert_no_leak(text, values):
    if any(value and value in text for value in values):
        raise AssertionError('operational output disclosed a synthetic sensitive value')


@pytest.fixture
def no_leak():
    return assert_no_leak


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    attempts = []
    def refuse(*args, **kwargs):
        attempts.append('dns_or_inet')
        raise AssertionError('offline test attempted DNS/INET')
    original_connect = socket.socket.connect
    original_bind = socket.socket.bind
    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            return refuse()
        return original_connect(sock, address)
    def bind(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            return refuse()
        return original_bind(sock, address)
    monkeypatch.setattr(socket.socket, 'connect', connect)
    monkeypatch.setattr(socket.socket, 'bind', bind)
    monkeypatch.setattr(socket, 'getaddrinfo', refuse)
    monkeypatch.setattr(socket.socket, 'connect_ex', refuse)
    yield
    assert not attempts, 'offline DNS/INET was attempted, even if the app caught it'
    records = {}
    for name, module in list(sys.modules.items()):
        if name == 'balm' or name.startswith('balm.') or name == 'deploy.verify_audit_chain':
            filename = module.__file__
            assert filename is not None, 'missing application source origin'
            path = Path(filename).resolve()
            assert path.is_relative_to(ROOT), 'application imported outside candidate'
            records[name] = {'origin': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
    directory = os.environ.get('OBSERVE_ORIGINS')
    if directory:
        Path(directory).mkdir(parents=True, exist_ok=True)
        (Path(directory) / 'imports.json').write_text(json.dumps(records, indent=2, sort_keys=True) + '\n')


@pytest.fixture
def sensitive():
    # Only generated test values, kept in memory; failure messages never echo them.
    return SimpleNamespace(clinical='SYNTHETIC_CLINICAL_' + secrets.token_hex(12),
                           token=secrets.token_urlsafe(32), password=secrets.token_urlsafe(28),
                           provider=secrets.token_urlsafe(32), filename='synthetic-' + secrets.token_hex(10) + '.pdf')


@pytest.fixture
def core(tmp_path):
    saved = {name: list(entries) for name, entries in db._REGISTRY.items()}
    key = tmp_path / 'generated-master.key'
    key.write_bytes(secrets.token_bytes(32))
    key.chmod(0o400)
    crypto.configure(str(key))
    data = tmp_path / 'data'
    data.mkdir(mode=0o700)
    db.open(str(data / 'balm.db'))
    audit.configure(str(data))
    try:
        yield SimpleNamespace(data=data, database=data / 'balm.db')
    finally:
        jobs.stop()
        db.close_all()
        db._REGISTRY.clear()
        db._REGISTRY.update(saved)


@pytest.fixture
def production(tmp_path):
    saved = {name: list(entries) for name, entries in db._REGISTRY.items()}
    db.register_migrations(onboard_tune.PREFIX, onboard_tune.MIGRATIONS)
    key = tmp_path / 'generated-master.key'
    key.write_bytes(secrets.token_bytes(32))
    key.chmod(0o400)
    settings = Settings(env='prod', data_dir=str(tmp_path / 'data'), master_key_file=str(key),
                        public_origin='https://observe.fixture.test', ai_base='', lit_base='',
                        ai_key_file='', ai_allowlist=(), asr_base='', tts_base='')
    def broken(rc):
        body = rc.json()
        raise RuntimeError(body.get('text', '') + body.get('token', '') + rc.query.get('secret', ''))
    def sql_failure(rc):
        rc.db.execute('SELECT * FROM nonexistent_table WHERE x=?', (rc.json().get('text'),))
    def crypto_failure(rc):
        raise crypto.CryptoError(rc.json().get('text', ''))
    def upload_failure(rc):
        item = rc.files()[0]
        raise RuntimeError(item.filename + item.data.decode('utf-8'))
    def ai_failure(rc):
        rc.consent.require('ai_processing')
        return rc.ai.chat([{'role': 'user', 'content': rc.json().get('text', '')}],
                          purpose='observe.chat', user_id=rc.user.id)
    lane = Lane(id='observe', title='Synthetic observe', card=None, routes=[
        Route('POST', 'fail/{item_id}', broken), Route('POST', 'sql', sql_failure),
        Route('POST', 'crypto', crypto_failure), Route('POST', 'upload', upload_failure, upload=True),
        Route('POST', 'ai', ai_failure)])
    app = web.create_app(settings, lanes=[lane])
    assert type(app.state.ai) is ai.AIClient and type(app.state.lit) is ai.LitClient
    def account(role='member', scopes=()):
        row = auth._create_user('synthetic-' + secrets.token_hex(6) + '@observe.fixture.test',
                                role, 'Synthetic account', 'Synthetic-Observe-Canyon-42!')
        for scope in scopes:
            consent.set_consent(row['id'], scope, True, actor_id=row['id'])
        session = sessions.create(row['id'], idle_s=1800, abs_s=43200)
        return SimpleNamespace(uid=row['id'], headers={'Cookie': '__Host-balm_s=' + session['id'],
                               'X-BALM-CSRF': session['csrf'], 'Origin': settings.public_origin})
    try:
        with TestClient(app, base_url=settings.public_origin, raise_server_exceptions=False) as client:
            jobs.stop()
            assert not any(thread.is_alive() for thread in jobs._THREADS)
            yield SimpleNamespace(app=app, client=client, settings=settings, account=account)
    finally:
        jobs.stop()
        db.close_all()
        db._REGISTRY.clear()
        db._REGISTRY.update(saved)
