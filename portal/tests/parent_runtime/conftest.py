"""Parent integration witnesses using generated data and the real full registry."""
from __future__ import annotations

from types import SimpleNamespace
import secrets
import socket

import pytest
from starlette.testclient import TestClient

from balm.core import ai, audit, auth, consent, crypto, db, jobs, onboard_tune, sessions, web
from balm.core.config import Settings


@pytest.fixture(autouse=True)
def no_external_network(monkeypatch):
    attempts = []
    original = socket.socket.connect
    def refuse(*args, **kwargs):
        attempts.append(True)
        raise AssertionError('parent integration fixture attempted network access')
    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            return refuse()
        return original(sock, address)
    monkeypatch.setattr(socket.socket, 'connect', connect)
    monkeypatch.setattr(socket, 'getaddrinfo', refuse)
    yield
    assert not attempts


@pytest.fixture
def full_app(tmp_path):
    jobs.stop()
    saved_registry = {key: list(value) for key, value in db._REGISTRY.items()}
    saved_handlers, saved_app = dict(jobs._HANDLERS), jobs._APP
    db.register_migrations(onboard_tune.PREFIX, onboard_tune.MIGRATIONS)
    key = tmp_path / 'generated-master.key'
    key.write_bytes(secrets.token_bytes(32))
    key.chmod(0o400)
    settings = Settings(env='prod', data_dir=str(tmp_path / 'data'), master_key_file=str(key),
                        public_origin='https://parent.synthetic.invalid', ai_base='', lit_base='',
                        ai_key_file='', ai_allowlist=(), asr_base='', tts_base='', anchor_mode='prepare')
    app = web.create_app(settings)
    assert len(app.state.lanes) == 21
    assert type(app.state.ai) is ai.AIClient and type(app.state.lit) is ai.LitClient
    def account(role='member', scopes=('store',)):
        row = auth._create_user('parent-' + secrets.token_hex(8) + '@synthetic.invalid',
                                role, 'Generated parent fixture', 'Generated-Parent-Only-42!' + secrets.token_hex(12))
        db.get_db().execute('UPDATE users SET totp_enrolled=1 WHERE id=?', (row['id'],))
        for scope in scopes:
            consent.set_consent(row['id'], scope, True, actor_id=row['id'])
        token = sessions.create(row['id'], idle_s=1800, abs_s=43200)
        return SimpleNamespace(uid=row['id'], headers={'Cookie':'__Host-balm_s=' + token['id'],
                               'X-BALM-CSRF':token['csrf'], 'Origin':settings.public_origin})
    try:
        with TestClient(app, base_url=settings.public_origin, raise_server_exceptions=False) as client:
            jobs.stop()
            yield SimpleNamespace(app=app, client=client, account=account, settings=settings)
    finally:
        jobs.stop()
        assert not any(thread.is_alive() for thread in jobs._THREADS)
        db.close_all()
        jobs._HANDLERS.clear()
        jobs._HANDLERS.update(saved_handlers)
        jobs._APP = saved_app
        db._REGISTRY.clear()
        db._REGISTRY.update(saved_registry)
        key.unlink()
