"""File-handling specialist: real prod custody and bounded adversarial fixtures.

No production configuration, external sockets, fake app engines or reduced
shipping upload limits. ROOT is derived from this file for candidate portability.
Large native workloads belong to the separately transferred source-bound probe.
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sys
import threading
from types import SimpleNamespace
import zipfile

import pytest
from starlette.testclient import TestClient

from balm import lanes
from balm.core import ai, auth, crypto, db, jobs, onboard_tune, sessions, web
from balm.core import upload_sink as sink
from balm.core.config import Settings
from balm.lanes.imaging.engine import zipsafe

ROOT = Path(__file__).resolve().parents[2]
MIB = 1024 * 1024
MARKER = b'FILEOPS_SYNTHETIC_PRIVATE_CUSTODY_MARKER_4821'
BOUNDARY = b'fileops-synthetic-boundary'
CTYPE = b'multipart/form-data; boundary=' + BOUNDARY


@pytest.fixture(autouse=True)
def offline_origins(monkeypatch):
    original = socket.socket.connect

    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise AssertionError('fileops offline INET connection refused')
        return original(sock, address)

    def refuse(*args, **kwargs):
        raise AssertionError('fileops offline DNS/INET connection refused')

    monkeypatch.setattr(socket.socket, 'connect', connect)
    monkeypatch.setattr(socket.socket, 'connect_ex', refuse)
    monkeypatch.setattr(socket, 'getaddrinfo', refuse)
    yield
    origins = {}
    for name, module in tuple(sys.modules.items()):
        if name == 'balm' or name.startswith('balm.'):
            filename = getattr(module, '__file__', None)
            assert isinstance(filename, str), 'module has no source origin'
            path = Path(filename).resolve()
            assert path.is_relative_to(ROOT), 'actual import outside private candidate'
            origins[name] = {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
    if os.environ.get('FILEOPS_ORIGINS'):
        Path(os.environ['FILEOPS_ORIGINS']).write_text(json.dumps(origins, indent=2, sort_keys=True) + '\n')


@pytest.fixture
def production(tmp_path):
    db.register_migrations(onboard_tune.PREFIX, onboard_tune.MIGRATIONS)
    registry = {name: list(steps) for name, steps in db._REGISTRY.items()}
    old_app, handlers = jobs._APP, dict(jobs._HANDLERS)
    key = tmp_path / 'generated-synthetic-master.key'
    key.write_bytes(secrets.token_bytes(32))
    key.chmod(0o400)
    settings = Settings(
        env='prod', data_dir=str(tmp_path / 'data'), master_key_file=str(key),
        public_origin='https://fileops.synthetic.invalid', ai_base='', ai_key_file='', lit_base='',
        ai_allowlist=(), asr_base='', tts_base='', upload_max_mb=512, anchor_mode='prepare')
    app = web.create_app(settings)
    try:
        with TestClient(app, base_url=settings.public_origin, raise_server_exceptions=False) as client:
            assert [lane.id for lane in app.state.lanes] == lanes.ENABLED and len(lanes.ENABLED) == 21
            assert type(app.state.ai) is ai.AIClient and type(app.state.lit) is ai.LitClient
            assert settings.upload_max_mb == 512 and web.UPLOAD_ADMISSION.max_requests == 16  # ERRATA E38
            assert web.UPLOAD_ADMISSION.max_bytes == 513 * MIB
            accounts = []
            for label in ('owner', 'foreign'):
                user = auth._create_user(label + '@fileops.synthetic.invalid', 'member',
                                         'Synthetic fileops ' + label, secrets.token_urlsafe(32))
                crypto.keyring.for_user(user['id'])
                session = sessions.create(user['id'], idle_s=settings.session_idle_s, abs_s=settings.session_abs_s)
                accounts.append(dict(session, user_id=user['id']))
            yield SimpleNamespace(app=app, client=client, settings=settings, owner=accounts[0], other=accounts[1])
    finally:
        jobs.stop()
        assert not any(t.is_alive() for t in jobs._THREADS)
        db.close_all()
        jobs._APP = old_app
        jobs._HANDLERS.clear()
        jobs._HANDLERS.update(handlers)
        db._REGISTRY.clear()
        db._REGISTRY.update(registry)
        assert web.UPLOAD_ADMISSION.active == web.UPLOAD_ADMISSION.reserved == 0
        # Only this fixture's generated private runtime, never raw evidence.
        shutil.rmtree(tmp_path)


def headers(p, account=None):
    account = account or p.owner
    return {'Cookie': '__Host-balm_s=' + account['id'], 'Origin': p.settings.public_origin,
            'X-BALM-CSRF': account['csrf']}


def pdf_bytes():
    # Custody-only PDF marker. Structural validity of the exact-size one-page
    # workload is independently qualified by the transferred native probe.
    return b'%PDF-1.4\n% ' + MARKER + b'\n%%EOF\n'


def upload(p, *, filename='synthetic.pdf', mime='application/pdf', data=None):
    response = p.client.post('/api/records/documents', headers=headers(p),
        files=[('file', (filename, pdf_bytes() if data is None else data, mime))])
    assert response.status_code == 200
    return response.json()['data'][0]


@pytest.mark.parametrize('operation', ['get', 'meta'])
def test_missing_ciphertext_is_owned_notfound(production, operation):
    from balm.core.blobs import BlobNotFound
    p = production
    doc = upload(p)['document']
    bid = db.get_db().execute('SELECT blob_id FROM records_documents WHERE id=?', (doc['id'],)).fetchone()[0]
    p.app.state.blobs._path(bid).unlink()
    with pytest.raises(BlobNotFound):
        getattr(p.app.state.blobs, operation)(p.owner['user_id'], bid)
    response = p.client.get('/api/records/documents/' + doc['id'] + '/file', headers=headers(p))
    assert response.status_code == 404 and response.json()['error']['code'] == 'not_found'


def test_missing_ciphertext_http_contract_without_direct_store_shortcircuit(production):
    p = production
    doc = upload(p)['document']
    bid = db.get_db().execute('SELECT blob_id FROM records_documents WHERE id=?', (doc['id'],)).fetchone()[0]
    p.app.state.blobs._path(bid).unlink()
    response = p.client.get('/api/records/documents/' + doc['id'] + '/file', headers=headers(p))
    assert response.status_code == 404 and response.json()['error']['code'] == 'not_found'


def test_permission_failure_is_not_relabelled_missing(production, monkeypatch):
    p = production
    doc = upload(p)['document']
    bid = db.get_db().execute('SELECT blob_id FROM records_documents WHERE id=?', (doc['id'],)).fetchone()[0]
    path = p.app.state.blobs._path(bid)
    original = Path.read_bytes
    def fail_owned_ciphertext(file):
        if file == path:
            raise PermissionError('synthetic permission failure')
        return original(file)
    monkeypatch.setattr(Path, 'read_bytes', fail_owned_ciphertext)
    with pytest.raises(PermissionError):
        p.app.state.blobs.get(p.owner['user_id'], bid)
    response = p.client.get('/api/records/documents/' + doc['id'] + '/file', headers=headers(p))
    assert response.status_code == 500 and response.json()['error']['message'] == 'unexpected error'


@pytest.mark.parametrize('mutation', ['ciphertext', 'dek', 'metadata', 'aad'])
def test_actual_custody_tamper_never_yields_plaintext(production, mutation):
    p = production
    doc = upload(p)['document']
    con = db.get_db()
    row = con.execute('SELECT b.* FROM blobs b JOIN records_documents d ON d.blob_id=b.id WHERE d.id=?',
                      (doc['id'],)).fetchone()
    path = p.app.state.blobs._path(row['id'])
    if mutation == 'ciphertext':
        value = bytearray(path.read_bytes())
        value[-1] ^= 1
        path.write_bytes(value)
    else:
        column = {'dek': 'dek_wrapped', 'metadata': 'meta_enc', 'aad': 'kind'}[mutation]
        value = 'different-kind' if mutation == 'aad' else bytes(row[column][:-1]) + bytes([row[column][-1] ^ 1])
        with db.tx(con):
            con.execute('UPDATE blobs SET ' + column + '=? WHERE id=?', (value, row['id']))
    with pytest.raises(crypto.CryptoError):
        p.app.state.blobs.get(p.owner['user_id'], row['id'])
    response = p.client.get('/api/records/documents/' + doc['id'] + '/file', headers=headers(p))
    assert response.status_code == 500 and response.json()['error']['message'] == 'crypto failure'
    assert MARKER not in response.content
    foreign = p.client.get('/api/records/documents/' + doc['id'] + '/file', headers=headers(p, p.other))
    assert foreign.status_code == 404


@pytest.mark.parametrize('filename', ['../../synthetic-private.pdf', 'C:\\synthetic\\name.pdf',
                                     'synthetic\r\nInjected: true.pdf'])
def test_name_and_declared_mime_do_not_control_disk_or_download(production, filename):
    p = production
    doc = upload(p, filename=filename, mime='text/html')['document']
    assert doc['mime'] == 'application/pdf'
    row = db.get_db().execute('SELECT * FROM blobs WHERE user_id=?', (p.owner['user_id'],)).fetchone()
    path = p.app.state.blobs._path(row['id'])
    assert path.relative_to(Path(p.settings.data_dir)).parts == ('blobs', row['id'][:2], row['id'][2:4], row['id'] + '.bin')
    assert MARKER not in path.read_bytes()
    response = p.client.get('/api/records/documents/' + doc['id'] + '/file', headers=headers(p))
    assert response.status_code == 200 and response.content == pdf_bytes()
    assert response.headers['content-disposition'] == 'attachment; filename="record.pdf"'
    assert response.headers['content-type'] == 'application/pdf'
    assert response.headers['x-content-type-options'] == 'nosniff'
    deleted = p.client.delete('/api/records/documents/' + doc['id'], headers=headers(p))
    assert deleted.status_code == 200 and not path.exists()


def test_declared_pdf_with_wrong_magic_creates_no_custody(production):
    p = production
    result = upload(p, data=b'<script>SYNTHETIC</script>')
    # The records lane takes a PDF or a PNG/JPEG photo by its first bytes, so a
    # file that is none of them is "unsupported_type" (it was "not_a_pdf" while
    # only PDFs were accepted). The custody rule is unchanged: nothing is stored.
    assert result['error'] == 'unsupported_type'
    assert 'document' not in result
    for table in ('blobs', 'records_documents', 'jobs'):
        assert db.get_db().execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0


@pytest.mark.parametrize('state', ['disabled', 'shredded'])
def test_cached_owner_blob_write_guard_remains_in_transaction(production, monkeypatch, state):
    p = production
    uid = p.owner['user_id']
    cached = crypto.keyring.for_user(uid)
    con = db.get_db()
    if state == 'disabled':
        with db.tx(con):
            con.execute('UPDATE users SET disabled=1 WHERE id=?', (uid,))
    else:
        crypto.keyring.shred(uid)
    real = crypto.keyring.for_user
    monkeypatch.setattr(crypto.keyring, 'for_user', lambda user_id: cached if user_id == uid else real(user_id))
    with pytest.raises(crypto.KeyShredded):
        p.app.state.blobs.put(uid, 'records_doc', pdf_bytes(), mime='application/pdf')
    assert con.execute('SELECT COUNT(*) FROM blobs WHERE user_id=?', (uid,)).fetchone()[0] == 0
    assert not list((Path(p.settings.data_dir) / 'blobs').rglob('*.bin'))


def archive(entries, *, compression=zipfile.ZIP_STORED):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', compression=compression) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return output.getvalue()


# The ratio rule is on the whole archive (engine/zipsafe.py): it may unpack to
# RATIO_FREE_BYTES plus MAX_RATIO times its own size, and not one byte more.
# It was per entry (file_size <= 200 * compress_size), which refused a study
# for one blank slice. The boundary is pinned the same way as before: exactly
# on the line is read, a fraction over it is refused, at the shipping limits.
@functools.lru_cache(maxsize=None)
def ratio_line_archive(over):
    """(zip, unpacked size) of one deflated entry that unpacks to exactly `over`
    bytes more than the shipping ratio rule allows the zip that holds it."""
    size = zipsafe.RATIO_FREE_BYTES + 1
    for _ in range(40):
        data = archive([('synthetic.dcm', b'A' * size)], compression=zipfile.ZIP_DEFLATED)
        allowed = zipsafe.RATIO_FREE_BYTES + zipsafe.MAX_RATIO * len(data)
        if size == allowed + over:
            return data, size
        size = allowed + over
    raise AssertionError('no archive found on the ratio line')


def test_fractional_zip_ratio_over_limit_is_rejected(monkeypatch):
    data, size = ratio_line_archive(1)
    assert size == zipsafe.RATIO_FREE_BYTES + zipsafe.MAX_RATIO * len(data) + 1
    assert size // len(data) == (zipsafe.RATIO_FREE_BYTES + zipsafe.MAX_RATIO * len(data)) // len(data), \
        'one byte over: a rule that rounded the ratio down would let it through'
    def forbidden(*args, **kwargs):
        raise AssertionError('entry was unpacked before the refusal')
    monkeypatch.setattr(zipfile.ZipFile, 'open', forbidden)
    monkeypatch.setattr(zipfile.ZipFile, 'read', forbidden)
    with pytest.raises(zipsafe.ZipRejected) as caught:
        zipsafe.read_zip(data)
    assert caught.value.code == 'zip_ratio'


def test_exact_zip_ratio_boundary_and_default_limits_remain_supported():
    data, size = ratio_line_archive(0)
    assert size == zipsafe.RATIO_FREE_BYTES + zipsafe.MAX_RATIO * len(data)
    assert zipsafe.read_zip(data) == [('synthetic.dcm', b'A' * size)]
    assert (zipsafe.MAX_TOTAL_BYTES, zipsafe.MAX_ENTRY_BYTES, zipsafe.MAX_RATIO, zipsafe.MAX_ENTRIES) == (512 * MIB, 64 * MIB, 200, 5000)
    assert zipsafe.RATIO_FREE_BYTES == 32 * MIB


def test_per_entry_ratio_no_longer_refuses_a_blank_slice_beside_real_ones():
    # the entry the per-entry rule refused at the old boundary, and a blank
    # 512 x 512 16-bit slice (about 1,000 to 1), in an ordinary small archive
    blank = bytes(512 * 512 * 2)
    entries = [('synthetic-0.dcm', b'A' * 4401), ('synthetic-1.dcm', blank), ('synthetic-2.dcm', MARKER * 400)]
    data = archive(entries, compression=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert all(info.file_size > 200 * info.compress_size for info in zf.infolist()[:2])
    assert zipsafe.read_zip(data) == entries


@pytest.mark.parametrize('name', ['../escape.dcm', '..\\escape.dcm', '/absolute.dcm', 'a/../../escape.dcm', '~/escape.dcm'])
def test_zip_traversal_rejected_before_entry_read(monkeypatch, name):
    data = archive([(name, b'synthetic')])
    def forbidden(*args, **kwargs):
        raise AssertionError('unsafe entry was read')
    monkeypatch.setattr(zipfile.ZipFile, 'read', forbidden)
    monkeypatch.setattr(zipfile.ZipFile, 'open', forbidden)     # read_zip unpacks through open()
    with pytest.raises(zipsafe.ZipRejected) as caught:
        zipsafe.read_zip(data)
    assert caught.value.code == 'zip_unsafe_name'


@pytest.mark.parametrize('case', ['entries', 'entry', 'expanded', 'ratio', 'crc'])
def test_zip_adversaries_fail_closed_with_valid_small_payloads(case):
    kwargs = {}
    if case == 'entries':
        data = archive([(f'synthetic-{i}.dcm', b'X') for i in range(5001)])
        expected = 'zip_too_many_entries'
    elif case == 'ratio':
        # one small entry that unpacks to the most one entry may be (about 64 KB sent)
        data = archive([('synthetic.dcm', b'X' * zipsafe.MAX_ENTRY_BYTES)], compression=zipfile.ZIP_DEFLATED)
        assert len(data) < 100 * 1024
        expected = 'zip_ratio'
    elif case == 'crc':
        data = bytearray(archive([('synthetic.dcm', MARKER)]))
        offset = data.index(MARKER)
        data[offset] ^= 1
        data = bytes(data)
        expected = 'zip_invalid'
    elif case == 'entry':
        # Exercise the explicit library budget argument, not a lowered global
        # shipping upload setting. Native default-size stress is parent-only.
        data = archive([('synthetic.dcm', b'X' * 65)])
        kwargs = {'max_entry': 64}
        expected = 'zip_entry_too_large'
    else:
        data = archive([('one.dcm', b'X' * 40), ('two.dcm', b'Y' * 40)])
        kwargs = {'max_total': 79}
        expected = 'zip_too_large'
    with pytest.raises(zipsafe.ZipRejected) as caught:
        zipsafe.read_zip(data, **kwargs)
    assert caught.value.code == expected


@pytest.mark.parametrize('case', ['traversal', 'ratio', 'fractional'])
def test_real_imaging_zip_refusal_creates_no_blob_or_job(production, case):
    p = production
    if case == 'traversal':
        data = archive([('../escape.dcm', MARKER)])
        expected = 'zip_unsafe_name'
    elif case == 'fractional':
        data = ratio_line_archive(1)[0]         # one byte over the ratio line
        expected = 'zip_ratio'
    else:
        data = archive([('synthetic.dcm', b'A' * zipsafe.MAX_ENTRY_BYTES)], compression=zipfile.ZIP_DEFLATED)
        expected = 'zip_ratio'
    response = p.client.post('/api/imaging/upload', headers=headers(p),
        files=[('file', ('synthetic.zip', data, 'application/zip'))])
    assert response.status_code == 200
    result = response.json()['data']
    assert result['accepted'] == 0 and result['job_id'] is None
    assert len(result['rejected']) == 1 and result['rejected'][0]['code'] == expected
    for table in ('blobs', 'jobs'):
        assert db.get_db().execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0
    assert not list((Path(p.settings.data_dir) / 'blobs').rglob('*.bin'))


async def asgi_post(p, body):
    raw_headers = [(name.lower().encode(), value.encode()) for name, value in headers(p).items()]
    raw_headers += [(b'host', b'fileops.synthetic.invalid'), (b'content-type', CTYPE)]
    scope = {'type': 'http', 'asgi': {'version': '3.0', 'spec_version': '2.4'},
             'http_version': '1.1', 'scheme': 'https', 'method': 'POST',
             'path': '/api/records/documents', 'raw_path': b'/api/records/documents',
             'query_string': b'', 'root_path': '', 'headers': raw_headers,
             'server': ('fileops.synthetic.invalid', 443), 'client': ('127.0.0.1', 49000)}
    response = {'receive_calls': 0, 'messages': []}
    sent = False
    async def receive():
        nonlocal sent
        response['receive_calls'] += 1
        if sent:
            return {'type': 'http.disconnect'}
        sent = True
        return {'type': 'http.request', 'body': body, 'more_body': False}
    async def send(message):
        response['messages'].append(message)
    await p.app(scope, receive, send)
    return response


def test_cancelled_real_encrypted_handler_holds_lease_until_downstream_finish(production, monkeypatch):
    from balm.core.blobs import BlobStore
    p = production
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    original_put, original_run = BlobStore.put, sink.UploadBatch.run
    results, batches, paths = [], [], []
    def observe_put(store, *args, **kwargs):
        ref = original_put(store, *args, **kwargs)
        paths.append(store._path(ref.id))
        entered.set()
        if not release.wait(10):
            raise AssertionError('owned test failed to release real encrypted handler')
        return ref
    def observe_run(batch, handler, rc):
        batches.append(batch)
        try:
            result = original_run(batch, handler, rc)
            results.append(result)
            return result
        finally:
            finished.set()
    monkeypatch.setattr(BlobStore, 'put', observe_put)
    monkeypatch.setattr(sink.UploadBatch, 'run', observe_run)
    monkeypatch.setattr(web.UPLOAD_ADMISSION, 'wait_s', 0.3)  # ERRATA E38: a full one waits, then is busy
    body = (b'--' + BOUNDARY + b'\r\nContent-Disposition: form-data; name="file"; '
            b'filename="synthetic.pdf"\r\nContent-Type: application/pdf\r\n\r\n' + pdf_bytes()
            + b'\r\n--' + BOUNDARY + b'--\r\n')
    async def scenario():
        task = asyncio.create_task(asgi_post(p, body))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            assert len(paths) == 1 and MARKER not in paths[0].read_bytes()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert web.UPLOAD_ADMISSION.active == 1
            assert web.UPLOAD_ADMISSION.reserved == 513 * MIB
            assert batches[0]._running and not batches[0]._closed and batches[0][0].data == pdf_bytes()
            for _ in range(2):
                response = await asgi_post(p, b'MUST_REMAIN_UNREAD')
                assert response['receive_calls'] == 0
                assert response['messages'][0]['status'] == 503
                assert b'upload_busy' in response['messages'][1]['body']
        finally:
            release.set()
            assert await asyncio.to_thread(finished.wait, 5)
            await asyncio.gather(task, return_exceptions=True)
        assert web.UPLOAD_ADMISSION.active == web.UPLOAD_ADMISSION.reserved == 0
        assert batches[0]._closed and not batches[0]._running and not batches[0]
    asyncio.run(scenario())
    assert len(results) == 1 and len(results[0]) == 1
    doc = results[0][0]['document']
    response = p.client.get('/api/records/documents/' + doc['id'] + '/file', headers=headers(p))
    assert response.status_code == 200 and response.content == pdf_bytes()
    foreign = p.client.get('/api/records/documents/' + doc['id'] + '/file', headers=headers(p, p.other))
    assert foreign.status_code == 404
    assert p.client.delete('/api/records/documents/' + doc['id'], headers=headers(p)).status_code == 200
    assert not paths[0].exists()
