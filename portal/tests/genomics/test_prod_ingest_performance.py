"""Portable synthetic genomics performance/guard regressions; no QA or network.

Callcount assertions target avoidable annotation work, not machine speed.
Real prod/full18 ingestion and encryption are exercised in the fixtures below.
"""
from __future__ import annotations

import asyncio
import cProfile
import hashlib
import json
from pathlib import Path
import secrets
import socket
import sqlite3
import sys
import threading

import pytest

from balm import lanes
from balm.core import ai, auth, crypto, db, jobs, onboard_tune, web
from balm.core.config import Settings
from balm.lanes.genomics.engine import annotate, ingest, pgx, reader, storage
from balm.lanes.genomics.engine.reference import RefDB

ROOT = Path(__file__).resolve().parents[2]
ROW = b'1\t1000\trsSYN0\tA\tC,G\t50\tPASS\tDP=40;AF=0.10,0.20\tGT:AD\t1/2:20,10,10\n'
HEADER = (b'##fileformat=VCFv4.2\n##reference=GRCh38\n'
          b'##FORMAT=<ID=GT,Number=1,Type=String,Description="genotype">\n'
          b'##FORMAT=<ID=AD,Number=R,Type=Integer,Description="depths">\n'
          b'#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tSYNBIG\n')


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def refused(*args, **kwargs):
        raise AssertionError('offline regression must not use INET/DNS')
    monkeypatch.setattr(socket, 'create_connection', refused)
    monkeypatch.setattr(socket, 'getaddrinfo', refused)
    monkeypatch.setattr(socket.socket, 'connect', refused)
    monkeypatch.setattr(socket.socket, 'connect_ex', refused)


@pytest.fixture
def production(tmp_path):
    # This core-mounted feature registers lazily at import. Capture a complete
    # baseline: removing its registry entry while leaving its module cached
    # makes a later app attempt schema DDL inside account-delete rollback.
    db.register_migrations(onboard_tune.PREFIX, onboard_tune.MIGRATIONS)
    saved = {name: list(entries) for name, entries in db._REGISTRY.items()}
    material = tmp_path / 'generated-synthetic-master.bin'
    material.write_bytes(secrets.token_bytes(32))
    material.chmod(0o400)
    settings = Settings(env='prod', data_dir=str(tmp_path / 'data'), master_key_file=str(material),
                        public_origin='https://perf.fixture.invalid', ai_base='', ai_key_file='',
                        lit_base='', ai_allowlist=(), asr_base='', tts_base='', anchor_mode='prepare',
                        upload_max_mb=512)
    app = web.create_app(settings)
    assert [lane.id for lane in app.state.lanes] == lanes.ENABLED
    assert len(app.state.lanes) == 21
    assert type(app.state.ai) is ai.AIClient
    assert type(app.state.lit) is ai.LitClient

    async def enter():
        lifecycle = app.router.lifespan_context(app)
        await lifecycle.__aenter__()
        return lifecycle

    lifecycle = asyncio.run(enter())
    jobs.stop()
    assert not any(thread.is_alive() for thread in jobs._THREADS)
    try:
        user = auth._create_user('performance@fixture.invalid', 'member', 'Synthetic performance', secrets.token_urlsafe(24))
        uid = user['id']
        ukey = crypto.keyring.for_user(uid)
        con = db.get_db()
        key = storage.index_key(con, ukey, uid)
        fid = 'gf_synthetic_perf'
        enc = storage.seal_record(ukey, 'files', uid, fid, {'name': 'synthetic.vcf', 'sample': None, 'meta': {}})
        with db.tx(con):
            con.execute("INSERT INTO genomics_files(id,user_id,kind,name,blob_id,created,updated,payload_enc)"
                        " VALUES(?,?,?,'',?,'','',?)", (fid, uid, 'vcf', 'synthetic', enc))
        yield app, con, uid, fid, ukey, key, tmp_path
    finally:
        asyncio.run(lifecycle.__aexit__(None, None, None))
        jobs.stop()
        assert not any(thread.is_alive() for thread in jobs._THREADS)
        db.close_all()
        db._REGISTRY.clear()
        db._REGISTRY.update(saved)


def test_representative_shipping_encrypted_ingestion(production):
    app, con, uid, fid, ukey, key, path = production
    records = 2_000
    meta = ingest.ingest_vcf(HEADER + ROW * records, con, file_id=fid, user_id=uid,
                            refdb=RefDB(str(path / 'absent-reference.sqlite')),
                            ukey=ukey, index_key=key)
    assert meta['variants'] == records * 2
    rows = con.execute('SELECT * FROM genomics_variants ORDER BY id').fetchall()
    assert len(rows) == records * 2
    assert all(row['payload_enc'] is not None for row in rows)
    assert all(all(row[field] is None for field in storage.VARIANT_FIELDS) for row in rows)
    first = storage.open_variant(ukey, rows[0])
    assert first['genotype'] == '1/2'
    assert first['alt'] == 'C'
    assert first['vaf'] == pytest.approx(1 / 3)
    # Ciphertext is independently AAD-bound to tenant, row and parent file.
    for field, replacement in [('user_id', 'other'), ('id', rows[-1]['id']), ('file_id', 'other')]:
        wrong = dict(rows[0])
        wrong[field] = replacement
        with pytest.raises(crypto.CryptoError):
            storage.open_variant(ukey, wrong)


def test_documented_work_limits_not_reduced():
    assert reader.MAX_DECOMPRESSED_BYTES == 2 * 1024 * 1024 * 1024
    assert reader.MAX_INPUT_LINES == 12_000_000
    assert reader.MAX_RECORDS == 10_000_000
    assert reader.MAX_LINE_BYTES == 4 * 1024 * 1024
    assert reader.MAX_ELAPSED_SECONDS == 480.0
    assert ingest.BATCH == 2_000


@pytest.mark.parametrize('kind', ['vcf', 'maf', 't23', 'ancestry'])
def test_stream_annotation_avoids_redundant_json_roundtrip(production, kind):
    app, con, uid, fid, ukey, key, path = production
    refdb = RefDB(str(path / 'absent-reference.sqlite'))

    profile = cProfile.Profile()
    profile.enable()
    try:
        if kind == 'vcf':
            expected = 8
            meta = ingest.ingest_vcf(HEADER + ROW * 4, con, file_id=fid, user_id=uid,
                                    refdb=refdb, ukey=ukey, index_key=key)
        elif kind == 'maf':
            expected = 4
            body = (b'Hugo_Symbol\tChromosome\tStart_Position\tReference_Allele\tTumor_Seq_Allele2\n'
                    + b'SYN_GENE\t1\t1000\tA\tC\n' * expected)
            meta = ingest.ingest_maf(body, con, file_id=fid, user_id=uid,
                                    refdb=refdb, ukey=ukey, index_key=key)
        else:
            expected = 4
            body = b'# 23andMe synthetic\n' if kind == 't23' else b'# AncestryDNA synthetic\n'
            body += b''.join(f'rs{900000000000 + i}\t1\t1000\t'.encode() + (b'AC\n' if kind == 't23' else b'A\tC\n')
                             for i in range(expected))
            meta = ingest.ingest_consumer(body, con, kind=kind, file_id=fid, user_id=uid,
                                         refdb=refdb, ukey=ukey, index_key=key)
    finally:
        profile.disable()
    assert meta['variants'] == expected
    loads = sum(entry.callcount for entry in profile.getstats()
                if not isinstance(entry.code, str) and entry.code is json.loads.__code__)
    dumps = sum(entry.callcount for entry in profile.getstats()
                if not isinstance(entry.code, str) and entry.code is json.dumps.__code__)
    assert loads == 0, 'streamed annotation must not serialize only to parse it again'
    assert dumps == expected, 'each variant still requires exactly one real sealed JSON payload'
    first = con.execute('SELECT * FROM genomics_variants ORDER BY id LIMIT 1').fetchone()
    annotation = storage.open_variant(ukey, first)['annotation']
    assert annotation['significance'] is None
    if kind in ('vcf', 'maf'):
        assert annotation == {'significance': None, 'review': None,
                              'gene_resolved': None if kind == 'vcf' else 'SYN_GENE', 'pgx_marker': None}
    else:
        assert annotation == {'significance': None, 'gene_resolved': None, 'letters_zygosity': 'het'}


def test_pgx_normalizes_input_once_without_patient_cache():
    class Meter(str):
        calls = 0
        def lower(self):
            self.calls += 1
            return super().lower()
    rsid = Meter('rsSYNTHETIC_NO_MATCH')
    assert annotate._pgx_marker_lookup(rsid, 'SYNTHETIC', -1) is None
    assert rsid.calls <= 1, 'immutable public marker normalization must not repeat per marker/variant'


def _legacy_pgx(rsid, chrom, pos):
    for gene, gdef in pgx.GENES.items():
        for marker, definition in gdef['markers'].items():
            if (rsid and marker.lower() == rsid.lower()) or (
                    definition.get('pos') and pos == definition['pos'] and chrom == gdef['chrom']):
                return {'gene': gene, 'marker': marker, 'ref': definition['ref'],
                        'alt': definition['alt'], 'note': definition.get('note', '')}
    return None


def test_public_pgx_marker_semantics_priority_and_fresh_results():
    markers = [(gene, definition['chrom'], marker, info)
               for gene, definition in pgx.GENES.items() for marker, info in definition['markers'].items()]
    for gene, chrom, marker, info in markers:
        for rsid, chromosome, position in [(marker.upper(), 'other', -1), ('', chrom, info.get('pos')),
                                            ('no-match', chrom, info.get('pos')), ('', 'other', -1)]:
            expected = _legacy_pgx(rsid, chromosome, position)
            actual = annotate._pgx_marker_lookup(rsid, chromosome, position)
            assert actual == expected
            if actual is not None:
                actual['gene'] = 'changed-local-only'
                assert annotate._pgx_marker_lookup(rsid, chromosome, position) == expected
        # An earlier coordinate match must still win over a later rsID match.
        for _, other_chrom, other_marker, other_info in markers:
            assert annotate._pgx_marker_lookup(marker.upper(), other_chrom, other_info.get('pos')) == (
                _legacy_pgx(marker.upper(), other_chrom, other_info.get('pos')))


def _row(fid, uid):
    return (fid, uid, '1', 1000, 'A', 'C', 'rsSYN0', None, None, None,
            'het', False, '1/2', None, None, None, 1/3, None, False, 'PASS',
            {'significance': None, 'review': None, 'gene_resolved': None, 'pgx_marker': None})


@pytest.mark.parametrize('state', ['disabled', 'shredded'])
def test_cached_keys_refuse_inactive_owner_with_valid_parent(production, state):
    app, con, uid, fid, ukey, key, path = production
    with db.tx(con):
        if state == 'disabled':
            con.execute('UPDATE users SET disabled=1 WHERE id=?', (uid,))
        else:
            con.execute('INSERT INTO user_shredded(user_id,shredded_at) VALUES(?,?)', (uid, db.now_iso()))
    assert con.execute('SELECT status FROM genomics_files WHERE id=?', (fid,)).fetchone()[0] == 'parsing'
    with pytest.raises(ValueError, match='^account_unavailable$'):
        storage.insert_variants(con, [_row(fid, uid)], ukey=ukey, key=key, budget=reader.WorkBudget())
    assert con.execute('SELECT COUNT(*) FROM genomics_variants').fetchone()[0] == 0


@pytest.mark.parametrize('state', ['missing', 'ready', 'foreign'])
def test_parent_guard_alone_refuses_with_active_owner_and_valid_cipher(production, state):
    app, con, uid, fid, ukey, key, path = production
    with db.tx(con):
        if state == 'missing':
            con.execute('DELETE FROM genomics_files WHERE id=?', (fid,))
        elif state == 'ready':
            con.execute("UPDATE genomics_files SET status='ready' WHERE id=?", (fid,))
        else:
            con.execute("UPDATE genomics_files SET user_id='synthetic-other' WHERE id=?", (fid,))
    with pytest.raises(ValueError, match='^genomics_file_unavailable$'):
        storage.insert_variants(con, [_row(fid, uid)], ukey=ukey, key=key, budget=reader.WorkBudget())
    assert con.execute('SELECT COUNT(*) FROM genomics_variants').fetchone()[0] == 0


def test_mixed_batch_owner_guard_alone_rolls_back_valid_first_row(production):
    app, con, uid, fid, ukey, key, path = production
    other = _row(fid, 'synthetic-other')
    with pytest.raises(ValueError, match='^genomics_owner_mismatch$'):
        storage.insert_variants(con, [_row(fid, uid), other], ukey=ukey, key=key, budget=reader.WorkBudget())
    assert con.execute('SELECT COUNT(*) FROM genomics_variants').fetchone()[0] == 0


def test_write_budget_alone_refuses_with_valid_owner_parent_and_key(production, monkeypatch):
    app, con, uid, fid, ukey, key, path = production
    budget = reader.WorkBudget()
    budget.started -= budget.max_seconds + 1
    original = ukey.seal_json
    encrypted = []
    def witness(value, aad):
        encrypted.append(True)
        return original(value, aad)
    monkeypatch.setattr(ukey, 'seal_json', witness)
    with pytest.raises(reader.IngestLimit, match='^genomics_time_budget$'):
        storage.insert_variants(con, [_row(fid, uid)], ukey=ukey, key=key, budget=budget)
    assert encrypted == [], 'pre-write budget must refuse before real encryption/SQL'
    assert con.execute('SELECT COUNT(*) FROM genomics_variants').fetchone()[0] == 0


def test_post_write_budget_alone_rolls_back_real_encryption_and_sql(production, monkeypatch):
    app, con, uid, fid, ukey, key, path = production
    budget = reader.WorkBudget()
    original = ukey.seal_json
    calls = []
    def encrypt_then_expire(value, aad):
        result = original(value, aad)
        calls.append(True)
        budget.started -= budget.max_seconds + 1
        return result
    monkeypatch.setattr(ukey, 'seal_json', encrypt_then_expire)
    with pytest.raises(reader.IngestLimit, match='^genomics_time_budget$'):
        storage.insert_variants(con, [_row(fid, uid)], ukey=ukey, key=key, budget=budget)
    assert calls == [True], 'failure must follow actual encryption, not a fixture precondition'
    assert con.execute('SELECT COUNT(*) FROM genomics_variants').fetchone()[0] == 0


def test_inflight_cached_writer_checks_active_owner_after_write_lock(production):
    app, con, uid, fid, ukey, key, path = production
    attempted = threading.Event()
    result = []
    def writer():
        worker_con = db.get_db()
        worker_con.set_trace_callback(lambda sql: attempted.set() if sql == 'BEGIN IMMEDIATE' else None)
        try:
            storage.insert_variants(worker_con, [_row(fid, uid)], ukey=ukey, key=key, budget=reader.WorkBudget())
            result.append('unsafe-write')
        except ValueError as exc:
            result.append(str(exc))
        finally:
            worker_con.set_trace_callback(None)
    thread = threading.Thread(target=writer, name='perf-owned-cached-writer')
    try:
        with db.tx(con):
            thread.start()
            assert attempted.wait(3), 'worker did not reach actual write-lock acquisition'
            con.execute('UPDATE users SET disabled=1 WHERE id=?', (uid,))
        thread.join(5)
        assert not thread.is_alive(), 'owned writer must finish after lock release'
        assert result == ['account_unavailable']
        assert con.execute('SELECT COUNT(*) FROM genomics_variants').fetchone()[0] == 0
    finally:
        if thread.ident is not None:
            thread.join(5)
        assert not thread.is_alive(), 'never close a DB underneath a live owned writer'
