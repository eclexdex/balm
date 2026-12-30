"""Alpha-enabled real PDF custody + deferred genomic processing boundaries.

Public/synthetic fixtures only. New actual-prod/full18 fixture uses shipping
AIClient/LitClient and fresh master/member sessions, never balm.testing fakes.
No network/server. Large native tests live in the separately staged standalone
probe; these tests do not relabel the historical genotype failures.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import sys
from types import SimpleNamespace
from typing import Any

import pytest
import pypdfium2
from starlette.testclient import TestClient

from balm import lanes
from balm.core import ai, audit, auth, consent, crypto, db, jobs, onboard_tune, sessions, web
from balm.core.config import Settings
from balm.lanes.genomics import routes as genomics
from balm.lanes.genomics.engine import reader, storage
from balm.lanes.records import engine as records

MIB = 1024 * 1024
ROOT = Path(__file__).resolve().parents[2]
MARKER = b'ALPHA_SYNTHETIC_PDF_PRIVATE_MARKER_84361'
PASSWORD = 'Alpha-Synthetic-Custody-Member-42!'
PRODUCERS = ['/upload', '/rna/upload', '/rna/compare', '/pgx/run', '/seq', '/explain']


def pdf_bytes(size=2 * MIB):
    """One blank page and unreferenced padding stream, with valid exact xref."""
    lead = b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n% ' + MARKER + b'\n'
    offsets = []
    for number, value in enumerate((b'<< /Type /Catalog /Pages 2 0 R >>',
            b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << >> >>'), 1):
        offsets.append(len(lead))
        lead += f'{number} 0 obj\n'.encode() + value + b'\nendobj\n'
    offsets.append(len(lead))
    padding = size - 600
    for _ in range(20):
        prefix = lead + f'4 0 obj\n<< /Length {padding} >>\nstream\n'.encode()
        endstream = b'\nendstream\nendobj\n'
        xref = len(prefix) + padding + len(endstream)
        suffix = (endstream + b'xref\n0 5\n0000000000 65535 f \n'
                  + b''.join(f'{offset:010d} 00000 n \n'.encode() for offset in offsets)
                  + b'trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n' + str(xref).encode() + b'\n%%EOF\n')
        needed = size - len(prefix + suffix)
        if needed == padding:
            return prefix + b'S' * padding + suffix
        padding = needed
    raise AssertionError('exact PDF layout failed')


@dataclass
class Production:
    app: object
    client: TestClient
    settings: Settings
    owner: dict
    other: dict

    def headers(self, account=None):
        account = account or self.owner
        return {'Cookie': '__Host-balm_s=' + account['id'], 'Origin': self.settings.public_origin,
                'X-BALM-CSRF': account['csrf']}


@pytest.fixture(autouse=True)
def offline_and_origins(monkeypatch):
    original = socket.socket.connect
    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise AssertionError('offline INET prohibited')
        return original(sock, address)
    def refuse(*args, **kwargs):
        raise AssertionError('offline DNS prohibited')
    monkeypatch.setattr(socket.socket, 'connect', connect)
    monkeypatch.setattr(socket.socket, 'connect_ex', refuse)
    monkeypatch.setattr(socket, 'getaddrinfo', refuse)
    yield
    proof = {}
    for name, module in tuple(sys.modules.items()):
        if name == 'balm' or name.startswith('balm.'):
            filename = getattr(module, '__file__', None)
            assert isinstance(filename, str), 'missing actual module source origin'
            path = Path(filename).resolve()
            assert path.is_relative_to(ROOT), 'actual imported source outside candidate'
            proof[name] = {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
    output = os.environ.get('ALPHA_INTAKE_ORIGINS')
    if output:
        Path(output).write_text(json.dumps(proof, indent=2, sort_keys=True) + '\n')


@pytest.fixture
def production(tmp_path):
    # Register lazy core-mounted migrations BEFORE registry snapshot/restore.
    db.register_migrations(onboard_tune.PREFIX, onboard_tune.MIGRATIONS)
    registry = {name: list(entries) for name, entries in db._REGISTRY.items()}
    old_app, handlers = jobs._APP, dict(jobs._HANDLERS)
    key = tmp_path / 'generated-synthetic-master.key'
    key.write_bytes(secrets.token_bytes(32))
    key.chmod(0o400)
    settings = Settings(env='prod', data_dir=str(tmp_path / 'data'), master_key_file=str(key),
        public_origin='https://alpha-intake.fixture.test', ai_base='', ai_key_file='', lit_base='',
        ai_allowlist=(), asr_base='', tts_base='', upload_max_mb=512, anchor_mode='prepare')
    app = web.create_app(settings)
    assert [lane.id for lane in app.state.lanes] == lanes.ENABLED and len(app.state.lanes) == 21
    assert type(app.state.ai) is ai.AIClient and type(app.state.lit) is ai.LitClient
    try:
        with TestClient(app, base_url=settings.public_origin, raise_server_exceptions=False) as client:
            accounts = []
            for label in ('owner', 'other'):
                user = auth._create_user(label + '@alpha-intake.fixture.test', 'member', 'Synthetic ' + label, PASSWORD)
                crypto.keyring.for_user(user['id'])
                session = sessions.create(user['id'], idle_s=settings.session_idle_s, abs_s=settings.session_abs_s)
                accounts.append(dict(session, user_id=user['id']))
            yield Production(app, client, settings, *accounts)
    finally:
        jobs.stop()
        assert not any(thread.is_alive() for thread in jobs._THREADS), 'owned job worker survived cleanup'
        assert web.UPLOAD_ADMISSION.active == web.UPLOAD_ADMISSION.reserved == 0
        db.close_all()
        jobs._APP = old_app
        jobs._HANDLERS.clear()
        jobs._HANDLERS.update(handlers)
        db._REGISTRY.clear()
        db._REGISTRY.update(registry)


@pytest.mark.parametrize('size', [1024, 4096, 2 * MIB])
def test_fixture_is_valid_exactsize_one_blank_page_pdf(size):
    data = pdf_bytes(size)
    assert len(data) == size
    document = pypdfium2.PdfDocument(data)
    try:
        assert len(document) == 1
        page = document[0]
        try:
            assert page.get_size() == (612.0, 792.0)
        finally:
            page.close()
    finally:
        document.close()


def test_alpha_pdf2mib_plus_field1mib_real_encrypted_custody(production, caplog):
    p = production
    data = pdf_bytes()
    digest = hashlib.sha256(data).hexdigest()
    filename = 'SYNTHETIC_PRIVATE_CUSTODY_FILENAME.pdf'
    response = p.client.post('/api/records/documents', headers=p.headers(),
        files=[('file', (filename, data, 'application/pdf'))], data={'padding': 'S' * MIB})
    assert response.status_code == 200, response.text
    doc = response.json()['data'][0]['document']
    did, uid = doc['id'], p.owner['user_id']
    assert doc['sha256'] == digest and doc['size'] == len(data)
    assert doc['ocr_status'] == 'none' and not doc['ocr_job_id']
    con = db.get_db()
    row = con.execute('SELECT * FROM records_documents WHERE id=?', (did,)).fetchone()
    ukey = crypto.keyring.for_user(uid)
    meta = ukey.open_json(row['meta_enc'], f'records_doc:{did}:{uid}')
    assert meta['filename'] == filename and meta['sha256'] == digest
    assert filename.encode() not in row['meta_enc'] and MARKER not in row['meta_enc']
    with pytest.raises(crypto.CryptoError):
        ukey.open_json(row['meta_enc'], f'records_doc:{did}:wrong-owner')
    with pytest.raises(crypto.CryptoError):
        crypto.keyring.for_user(p.other['user_id']).open_json(row['meta_enc'], f'records_doc:{did}:{uid}')
    blob = con.execute('SELECT * FROM blobs WHERE id=?', (row['blob_id'],)).fetchone()
    path = p.app.state.blobs._path(blob['id'])
    assert blob['kind'] == 'records_doc' and blob['size'] == len(data)
    assert path.stat().st_size == len(data) + 29
    assert MARKER not in path.read_bytes() and filename.encode() not in blob['meta_enc']
    assert p.app.state.blobs.get(uid, blob['id']) == data
    readback = p.client.get(f'/api/records/documents/{did}/file', headers=p.headers())
    assert readback.status_code == 200 and hashlib.sha256(readback.content).hexdigest() == digest
    assert readback.headers['content-type'].startswith('application/pdf')
    for method, suffix in [('get', ''), ('get', '/file'), ('delete', '')]:
        foreign = getattr(p.client, method)(f'/api/records/documents/{did}{suffix}', headers=p.headers(p.other))
        absent = getattr(p.client, method)(f'/api/records/documents/missing{suffix}', headers=p.headers(p.other))
        assert foreign.status_code == absent.status_code == 404 and foreign.json() == absent.json()
    # ERRATA E22 amendment (2026-11-10): storing a document queues one text job that reads its text
    # without a model (records.text). Nothing else may be queued: no model reading, no analysis.
    kinds = [r[0] for r in con.execute('SELECT kind FROM jobs')]
    assert [k for k in kinds if k != 'records.text'] == [], 'custody must not queue model reading or analysis'
    assert kinds.count('records.text') <= 1
    assert con.execute("SELECT COUNT(*) FROM timeline_events WHERE user_id=? AND card='records' AND ref_id=?", (uid, did)).fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM audit_log WHERE action='records.document_add' AND target_id=?", (did,)).fetchone()[0] == 1
    assert MARKER.decode() not in caplog.text and filename not in caplog.text
    for path_db in Path(p.settings.data_dir).glob('balm.db*'):
        assert MARKER not in path_db.read_bytes() and filename.encode() not in path_db.read_bytes()
    deleted = p.client.delete(f'/api/records/documents/{did}', headers=p.headers())
    assert deleted.status_code == 200 and not path.exists()
    assert con.execute('SELECT COUNT(*) FROM records_documents').fetchone()[0] == 0
    assert con.execute('SELECT COUNT(*) FROM blobs').fetchone()[0] == 0
    assert audit.verify_chain().ok


def test_pdf_custody_requires_real_store_consent_and_recovers(production):
    p = production
    uid = p.owner['user_id']
    consent.set_consent(uid, 'store', False, actor_id=uid)
    args = {'headers': p.headers(), 'files': [('file', ('synthetic.pdf', pdf_bytes(4096), 'application/pdf'))]}
    refused = p.client.post('/api/records/documents', **args)
    assert refused.status_code == 409 and refused.json()['error']['code'] == 'consent_required'
    assert db.get_db().execute('SELECT COUNT(*) FROM blobs').fetchone()[0] == 0
    assert db.get_db().execute('SELECT COUNT(*) FROM records_documents').fetchone()[0] == 0
    consent.set_consent(uid, 'store', True, actor_id=uid)
    response = p.client.post('/api/records/documents', **args)
    assert response.status_code == 200 and 'document' in response.json()['data'][0]


async def invoke(production, path, mode='body', headers=None):
    calls, sent = 0, []
    async def receive():
        nonlocal calls
        calls += 1
        if mode == 'cancel':
            raise asyncio.CancelledError()
        if mode == 'disconnect':
            return {'type': 'http.disconnect'}
        return {'type': 'http.request', 'body': b'{"env":"dev","enabled":true}', 'more_body': False}
    async def send(message):
        sent.append(message)
    headers = headers if headers is not None else production.headers()
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'scheme': 'https',
             'method': 'POST', 'path': path, 'raw_path': path.encode(), 'query_string': b'enabled=true&env=dev',
             'root_path': '', 'headers': [(k.lower().encode(), v.encode()) for k, v in headers.items()],
             'client': ('127.0.0.1', 30000), 'server': ('alpha-intake.fixture.test', 443)}
    await production.app(scope, receive, send)
    status = next(message['status'] for message in sent if message['type'] == 'http.response.start')
    body = b''.join(message.get('body', b'') for message in sent if message['type'] == 'http.response.body')
    return status, json.loads(body), calls


def state_counts():
    return {name: db.get_db().execute('SELECT COUNT(*) FROM ' + name).fetchone()[0]
            for name in ('jobs', 'blobs', 'genomics_files', 'genomics_variants', 'timeline_events', 'audit_log')}


@pytest.mark.parametrize('path', PRODUCERS)
@pytest.mark.parametrize('mode', ['body', 'cancel', 'disconnect'])
def test_alpha_genomic_producers_refuse503_before_receive0_no_work(production, path, mode):
    before = state_counts()
    headers = dict(production.headers(), **{'Content-Type': 'multipart/form-data; boundary=unfinished',
                                          'Content-Length': '999999999999999999999'})
    response, body, calls = asyncio.run(invoke(production, '/api/genomics' + path, mode, headers))
    assert (response, body['error']['code'], calls) == (503, 'feature_unavailable', 0)
    assert state_counts() == before
    assert web.UPLOAD_ADMISSION.active == web.UPLOAD_ADMISSION.reserved == 0


def test_alpha_genomic_auth_csrf_and_visible_unavailable_status(production):
    p = production
    for path in PRODUCERS:
        response, body, calls = asyncio.run(invoke(p, '/api/genomics' + path, headers={'Origin': p.settings.public_origin}))
        assert (response, body['error']['code'], calls) == (401, 'auth_required', 0)
        headers = p.headers()
        headers.pop('X-BALM-CSRF')
        response, body, calls = asyncio.run(invoke(p, '/api/genomics' + path, headers=headers))
        assert (response, body['error']['code'], calls) == (403, 'csrf', 0)
    response = p.client.get('/api/genomics/availability', headers=p.headers())
    assert response.status_code == 200
    value = response.json()['data']
    assert value['available'] is False and value['status'] == 'coming_soon' and value['legacy_tools_enabled'] is False
    assert value['report_custody']['href'] == '/app/records'
    assert [row['value'] for row in value['rows']] == ['Not commissioned', 'Cataloged, not serving', 'Pending']
    summary = genomics.summary(SimpleNamespace(settings=p.settings))
    assert summary['badge'] == {'text': 'Coming soon', 'tone': 'hold'} and summary['rows'] == value['rows']
    assert [lane.id for lane in p.app.state.lanes] == lanes.ENABLED and len(p.app.state.lanes) == 21


def seed_existing_genomics(p, account):
    """Valid already-encrypted synthetic data via real public crypto/storage.

    This is NOT a production HTTP workflow positive. Keep schema/active-owner
    guards intact and use exactly the shipping sealed INSERT shapes. All three
    payload-bearing parents and variant use real AAD; no trigger bypasses.
    """
    con, uid = db.get_db(), account['user_id']
    key = crypto.keyring.for_user(uid)
    index = storage.index_key(con, key, uid)
    stamp = db.now_iso()
    ids = {name: 'synthetic_' + name + '_' + secrets.token_hex(4) for name in ('file', 'rna', 'comparison', 'pgx')}
    blob = p.app.state.blobs.put(uid, 'genomics', b'SYNTHETIC_EXISTING_ENCRYPTED_GENOMICS', mime='text/plain')
    rna_blob = p.app.state.blobs.put(uid, 'genomics_rna', b'{"synthetic_existing":true}', mime='application/json')
    comp_blob = p.app.state.blobs.put(uid, 'genomics_comparison', b'{"synthetic_existing":true}', mime='application/json')
    pgx_blob = p.app.state.blobs.put(uid, 'genomics_pgx', b'{"synthetic_existing":true}', mime='application/json')
    with db.tx(con):
        storage.require_active(con, uid)
        enc = storage.seal_record(key, 'files', uid, ids['file'], {'name': 'synthetic-existing.vcf', 'sample': None, 'meta': {}})
        con.execute("INSERT INTO genomics_files(id,user_id,kind,name,blob_id,status,meta,created,updated,payload_enc)"
                    " VALUES(?,?,'vcf','',?,'parsing','{}',?,?,?)", (ids['file'], uid, blob.id, stamp, stamp, enc))
    values: dict[str, Any] = {name: None for name in storage.VARIANT_FIELDS}
    values.update(chrom='1', pos=101, ref='A', alt='G', rsid='rs123456789', gene='SYNTHETIC',
                  genotype='0/1', zygosity='het', phased=0, symbolic=0, annotation={})
    storage.insert_variants(con, [(ids['file'], uid, *(values[name] for name in storage.VARIANT_FIELDS))],
                            ukey=key, key=index, budget=reader.WorkBudget())
    with db.tx(con):
        storage.require_active(con, uid)
        enc = storage.seal_record(key, 'rna_sets', uid, ids['rna'],
            {'name': 'Synthetic existing RNA', 'units': 'TPM', 'samples': ['synthetic'], 'warnings': []})
        con.execute("INSERT INTO genomics_rna_sets(id,user_id,name,units,blob_id,n_genes,n_samples,samples,warnings,created,payload_enc)"
                    " VALUES(?,?,'','',?,1,1,'[]',NULL,?,?)", (ids['rna'], uid, rna_blob.id, stamp, enc))
        enc = storage.seal_record(key, 'comparisons', uid, ids['comparison'], {'group_a': ['synthetic-a'], 'group_b': ['synthetic-b']})
        con.execute("INSERT INTO genomics_comparisons(id,user_id,set_id,group_a,group_b,n_genes,n_sig,blob_id,created,payload_enc)"
                    " VALUES(?,?,?,'[]','[]',1,0,?,?,?)", (ids['comparison'], uid, ids['rna'], comp_blob.id, stamp, enc))
        con.execute('INSERT INTO genomics_pgx_reports(id,user_id,table_version,n_actionable,blob_id,created) VALUES(?,?,?,?,?,?)',
                    (ids['pgx'], uid, 'synthetic-fixture-only', 0, pgx_blob.id, stamp))
    return ids


def test_unavailable_lane_retains_existing_cipherdata_tenant_export_and_delete_hooks(production):
    p = production
    owner, other = seed_existing_genomics(p, p.owner), seed_existing_genomics(p, p.other)
    con = db.get_db()
    before_other = {table: [tuple(row) for row in con.execute('SELECT * FROM genomics_' + table + ' WHERE user_id=? ORDER BY rowid', (p.other['user_id'],))]
                    for table in ('files', 'variants', 'rna_sets', 'comparisons', 'pgx_reports', 'secrets')}
    for suffix in ('files/' + owner['file'], 'rna/datasets/' + owner['rna'], 'rna/comparisons/' + owner['comparison']):
        response = p.client.get('/api/genomics/' + suffix, headers=p.headers(p.other))
        assert response.status_code == 404
    variant = con.execute('SELECT * FROM genomics_variants WHERE user_id=?', (p.owner['user_id'],)).fetchone()
    assert storage.open_variant(crypto.keyring.for_user(p.owner['user_id']), variant)['gene'] == 'SYNTHETIC'
    assert all(variant[field] is None for field in storage.VARIANT_FIELDS) and variant['payload_enc'] is not None
    export = p.client.get('/api/genomics/export', headers=p.headers())
    assert export.status_code == 200 and b'SYNTHETIC' in export.content
    lane = next(lane for lane in p.app.state.lanes if lane.id == 'genomics')
    assert lane.export is genomics.export_lane and lane.on_user_delete is storage.on_user_delete
    assert lane.on_startup is storage.migrate_at_rest and lane.migrations
    rc = web.RequestContext(None, settings=p.settings, app=p.app,
                           user=web.User(p.owner['user_id'], 'owner@alpha-intake.fixture.test', 'Synthetic owner', 'member'))
    files = lane.export(rc)
    assert {'variants.csv', 'rna-datasets.csv', 'pgx-report.json'} <= files.keys()
    assert b'SYNTHETIC' in files['variants.csv'] and b'Synthetic existing RNA' in files['rna-datasets.csv']
    lane.on_user_delete(p.owner['user_id'])
    for table, rows in before_other.items():
        assert con.execute('SELECT COUNT(*) FROM genomics_' + table + ' WHERE user_id=?', (p.owner['user_id'],)).fetchone()[0] == 0
        assert [tuple(row) for row in con.execute('SELECT * FROM genomics_' + table + ' WHERE user_id=? ORDER BY rowid', (p.other['user_id'],))] == rows
    assert owner != other and audit.verify_chain().ok
