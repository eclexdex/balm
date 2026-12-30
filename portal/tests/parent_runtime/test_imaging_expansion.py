"""Real imaging intake's shared expanded budget; small fixtures are not native capacity proof."""
import io
import secrets
import zipfile

from balm.core import db
from balm.lanes.imaging.engine import zipsafe


def archive(size):
    block = secrets.token_bytes(16384)  # below DEFLATE's 32KiB window; ratio stays under 200
    payload = (block * (size // len(block) + 1))[:size]
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('wholly-generated-opaque.dcm', payload)
    return output.getvalue()


def test_default_budget_is_debited_between_actual_archives(full_app, monkeypatch):
    owner = full_app.account()
    assert full_app.settings.upload_max_mb == 512
    calls = []
    original = zipsafe.read_zip
    def observed(data, **kwargs):
        calls.append(kwargs.get('max_total'))
        return original(data, **kwargs)
    monkeypatch.setattr(zipsafe, 'read_zip', observed)
    response = full_app.client.post('/api/imaging/upload', headers=owner.headers,
        files=[('file', ('one.zip', archive(1024), 'application/zip')),
               ('file', ('two.zip', archive(2048), 'application/zip'))])
    assert response.status_code == 200
    assert response.json()['data']['accepted'] == 2
    assert calls == [512 * 1024 * 1024, 512 * 1024 * 1024 - 1024]


def test_expansion_over_configured_aggregate_refuses_before_any_custody(full_app):
    owner = full_app.account()
    # Explicit isolated 1MiB Settings fixture to execute the real boundary
    # cheaply. Shipping default remains 512MiB and needs its native witness.
    object.__setattr__(full_app.settings, 'upload_max_mb', 1)
    con = db.get_db()
    before = tuple(con.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
                   for table in ('blobs', 'jobs'))
    response = full_app.client.post('/api/imaging/upload', headers=owner.headers,
        files=[('file', ('one.zip', archive(600000), 'application/zip')),
               ('file', ('two.zip', archive(600000), 'application/zip'))])
    assert response.status_code == 413
    assert response.json()['error']['code'] == 'upload_too_large'
    after = tuple(con.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
                  for table in ('blobs', 'jobs'))
    assert after == before


def test_exact_configured_expanded_aggregate_remains_supported(full_app):
    owner = full_app.account()
    object.__setattr__(full_app.settings, 'upload_max_mb', 1)
    response = full_app.client.post('/api/imaging/upload', headers=owner.headers,
        files=[('file', ('one.zip', archive(512 * 1024), 'application/zip')),
               ('file', ('two.zip', archive(512 * 1024), 'application/zip'))])
    assert response.status_code == 200
    assert response.json()['data']['accepted'] == 2
