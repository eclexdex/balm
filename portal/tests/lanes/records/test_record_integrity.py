"""Synthetic cross-boundary regressions for Records. No external services."""
from __future__ import annotations

import io
import json
from pathlib import Path
import threading
import time
import zipfile

import pytest

from balm.core import account_export, audit, consent, crypto, db, timeline
from balm.lanes.records import engine, reader, textread

DOCS = '/api/records/documents'
ITEMS = '/api/records/items'
PROPOSALS = '/api/records/proposals'


def data(response):
    assert response.status_code == 200
    return response.json()['data']


@pytest.mark.parametrize('upload', [False, True])
def test_invalid_fhir_entries_never_become_active_or_round_trip(harness, member, upload):
    entries = []
    for kind in ('Condition', 'AllergyIntolerance'):
        for status in ('entered-in-error', 'confirmed'):
            resource = {'resourceType': kind, 'code': {'text': kind + ' ' + status},
                        'verificationStatus': {'coding': [{'code': status}]}}
            if status == 'confirmed':
                resource['clinicalStatus'] = {'coding': [{'code': 'active'}]}
            entries.append({'resource': resource})
    bundle = {'resourceType': 'Bundle', 'type': 'collection', 'entry': entries}
    raw = json.dumps(bundle, indent=1).encode()
    if upload:
        out, = data(member.upload(DOCS, [('file', ('test.json', raw, 'application/json'))]))
        assert out['imported']
    else:
        out = data(member.post('/api/records/fhir', json={'bundle': bundle}))
    assert out['report']['skipped'] == out['document']['import_report']['skipped'] == 2
    assert out['report']['created'] == 2
    assert out['report']['excluded_verification'] == 2
    kept = data(member.get(DOCS + '/' + out['document']['id']))['document']
    assert kept['import_report']['excluded_verification'] == 2
    original = member.get(DOCS + '/' + out['document']['id'] + '/file')
    assert original.json() == bundle
    if upload:
        assert original.content == raw
    rows = data(member.get(ITEMS))['items']
    assert len(rows) == 2 and {r['kind'] for r in rows} == {'problem', 'allergy'}
    assert all(r['status'] == 'active' and r['display'].endswith('confirmed') for r in rows)
    exported = member.get('/api/records/export/fhir').json()
    assert 'entered-in-error' not in json.dumps(exported)
    second = harness.login('member')
    result = data(second.post('/api/records/fhir', json={'bundle': exported}))
    assert result['report']['created'] == 2 and data(second.get(ITEMS))['count'] == 2


@pytest.mark.parametrize('verification', [
    {'coding': [{'code': 'confirmed'}, {'code': 'entered-in-error'}]},
    {'text': 'Entered in Error'}, 'entered-in-error', {'coding': [{'code': 'refuted'}]},
])
def test_explicit_negative_verification_wins_over_active(verification):
    resource = {'resourceType': 'Condition', 'verificationStatus': verification,
                'clinicalStatus': {'coding': [{'code': 'active'}]}, 'code': {'text': 'Synthetic'}}
    assert engine.parse_fhir_entry(resource) is None


def wait_for(read):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = read()
        if result:
            return result
        time.sleep(.02)
    pytest.fail('timed out waiting for local synthetic document job')


def upload_text(member):
    raw = b'Current Medications:\n- Synthdrugol 10 mg tablet, once daily\n'
    doc, = data(member.upload(DOCS, [('file', ('synthetic.txt', raw, 'text/plain'))]))
    did = doc['document']['id']
    wait_for(lambda: all(d['read_state'] != 'reading' for d in data(member.get(DOCS))['documents']))
    return did


def store(member):
    uid = member.user['id']
    return engine.Store(uid, db.get_db(), crypto.keyring.for_user(uid))


def archive_state(harness, member, did, contents):
    buf = io.BytesIO()
    account_export.write_archive(harness.app, member.user, buf)
    with zipfile.ZipFile(buf) as archive:
        files = [archive.read(n) for n in archive.namelist() if n.startswith('blobs/')]
        linked = any(e['ref_id'] == did for e in json.loads(archive.read('timeline.json')))
        return [blob in files for blob in contents], linked


def test_delete_rolls_back_custody_files_and_timeline_together(harness, member, monkeypatch):
    did = upload_text(member)
    blobs = harness.app.state.blobs
    uid = member.user['id']
    doc = store(member).get_document(did)
    contents = [blobs.get(uid, doc[k]) for k in ('blob_id', 'text_blob')]
    assert archive_state(harness, member, did, contents) == ([True, True], True)

    def interrupt(*a, **kw):
        raise OSError('synthetic timeline interruption')

    with monkeypatch.context() as mp:
        mp.setattr(timeline, 'remove', interrupt)
        assert member.delete(DOCS + '/' + did).status_code == 500
    assert member.get(DOCS + '/' + did).status_code == 200
    assert archive_state(harness, member, did, contents) == ([True, True], True)
    assert member.delete(DOCS + '/' + did).status_code == 200
    assert archive_state(harness, member, did, contents) == ([False, False], False)


@pytest.mark.parametrize('blocked', ['blob_id', 'text_blob'])
def test_unlink_retry_survives_restart_without_export_leak(harness, member, monkeypatch, blocked):
    did = upload_text(member)
    uid = member.user['id']
    blobs = harness.app.state.blobs
    doc = store(member).get_document(did)
    contents = [blobs.get(uid, doc[k]) for k in ('blob_id', 'text_blob')]
    item = store(member).create_item({'kind': 'problem', 'display': 'Independent item'}, document_id=did)
    path = blobs._path(doc[blocked])
    original = Path.unlink

    def fail_one(self, *args, **kwargs):
        if self == path:
            raise OSError('synthetic I/O interruption')
        return original(self, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Path, 'unlink', fail_one)
        assert member.delete(DOCS + '/' + did).status_code == 200
    assert path.exists()
    assert archive_state(harness, member, did, contents) == ([False, False], False)
    assert not store(member).get(item['id'])['document_id']
    assert member.delete(DOCS + '/' + did).status_code == 404
    # Fresh store and another application lifespan, not an in-memory retry.
    from starlette.testclient import TestClient
    from balm.core.blobs import BlobStore
    harness.client.__exit__(None, None, None)
    harness.app.state.blobs = BlobStore(str(blobs.data_dir))
    harness.client = TestClient(harness.app)
    harness.client.__enter__()
    assert not path.exists()
    assert db.get_db().execute('SELECT COUNT(*) FROM blob_unlinks').fetchone()[0] == 0


def start_read(member, did):
    return data(member.post(f'{DOCS}/{did}/read', json={'ai': False}))['job_id']


def finish_read(member, job_id):
    def status():
        job = data(member.get('/api/records/jobs/' + job_id))
        return job['status'] if job['status'] in ('done', 'failed') else None
    return wait_for(status)


def proposals(member, did):
    return data(member.get(PROPOSALS, params={'document_id': did, 'status': 'all'}))['proposals']


@pytest.mark.parametrize('boundary', ['timeline', 'resolve', 'audit'])
def test_failed_confirmation_retries_exactly_once(harness, member, monkeypatch, boundary):
    did = upload_text(member)
    assert finish_read(member, start_read(member, did)) == 'done'
    proposal, = proposals(member, did)
    url = PROPOSALS + '/' + proposal['id'] + '/confirm'
    assert proposal['status'] == 'pending' and data(member.get(ITEMS))['count'] == 0
    real_record = audit.record

    def fail(*args, **kwargs):
        raise RuntimeError('simulated interruption')

    def fail_confirm(*args, **kwargs):
        if 'records.proposal_confirm' in args or kwargs.get('action') == 'records.proposal_confirm':
            fail()
        return real_record(*args, **kwargs)

    with monkeypatch.context() as mp:
        if boundary == 'timeline':
            mp.setattr(timeline, 'emit', fail)
        elif boundary == 'resolve':
            mp.setattr(engine.Store, 'resolve_proposal', fail)
        else:
            mp.setattr(audit, 'record', fail_confirm)
        assert member.post(url, json={}).status_code == 500
    assert data(member.get(ITEMS))['count'] == 0
    assert proposals(member, did)[0]['status'] == 'pending'
    assert audit.verify_chain().ok
    made = data(member.post(url, json={}))['item']
    assert member.post(url, json={}).status_code == 400
    assert data(member.get(ITEMS))['count'] == 1
    assert proposals(member, did)[0]['status'] == 'confirmed'
    uid = member.user['id']
    assert len([e for e in timeline.list(uid) if e['ref_id'] == made['id']]) == 1
    for action in ('records.item_add', 'records.proposal_confirm'):
        assert db.get_db().execute('SELECT COUNT(*) FROM audit_log WHERE action=? AND subject_user_id=?',
                                   (action, uid)).fetchone()[0] == 1
    assert audit.verify_chain().ok


def test_failed_outer_write_restores_only_its_own_mirror_lines(harness, member):
    uid = member.user['id']
    before = audit.verify_chain()
    assert before.ok
    with pytest.raises(RuntimeError, match='cancel synthetic write'):
        with db.tx():
            audit.record(uid, 'test.one')
            with db.tx():
                audit.record(uid, 'test.two')
            raise RuntimeError('cancel synthetic write')
    after = audit.verify_chain()
    assert after.ok and after.checked == before.checked


def test_withdrawal_before_publication_blocks_inflight_read(harness, member, monkeypatch):
    uid = member.user['id']
    did = upload_text(member)
    previous = store(member).get_document(did)
    files = {b.id for b in harness.app.state.blobs.list(uid)}
    assert not proposals(member, did)
    paused = threading.Event()
    resume = threading.Event()
    real_save = reader.save_text
    observed = []

    def pause(*args, **kwargs):
        paused.set()
        if not resume.wait(10):
            raise RuntimeError('timeout waiting for test revocation')
        observed.append(consent.is_allowed(uid, 'store'))
        return real_save(*args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(reader, 'save_text', pause)
        job = start_read(member, did)
        try:
            assert paused.wait(5)
            response = member.put('/api/account/consents', json={'consents': {'store': False}})
            assert data(response)['consents']['store'] is False
        finally:
            resume.set()
        result = finish_read(member, job)
    assert observed == [False]
    assert result == 'failed'
    current = store(member).get_document(did)
    assert current['text_blob'] == previous['text_blob']
    assert current['read'] == previous['read'] and proposals(member, did) == []
    assert {b.id for b in harness.app.state.blobs.list(uid)} == files
    assert member.get(f'{DOCS}/{did}/file').status_code == 200
    assert member.post(f'{DOCS}/{did}/read', json={'ai': False}).status_code == 409
    data(member.put('/api/account/consents', json={'consents': {'store': True}}))
    assert finish_read(member, start_read(member, did)) == 'done'
    assert len(proposals(member, did)) == 1


def test_read_state_is_not_visible_before_its_audit(harness, member, monkeypatch):
    # Hold the last audit boundary and look through the requester's connection.
    # A completed state must not race ahead of its normal audit event.
    paused, resume = threading.Event(), threading.Event()
    original = textread._audit
    observer = store(member)

    def hold(*args, **kwargs):
        paused.set()
        if not resume.wait(10):
            raise RuntimeError('audit barrier timed out')
        return original(*args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(textread, 'ensure', lambda *a, **kw: None)
        entry, = data(member.upload(DOCS, [('file', ('control.txt', b'Synthetic test text.', 'text/plain'))]))
        did = entry['document']['id']
    monkeypatch.setattr(textread, '_audit', hold)
    job = textread.ensure(member.user['id'])
    assert job
    try:
        assert paused.wait(5)
        visible = observer.get_document(did)['read_state']
    finally:
        resume.set()
    assert finish_read(member, job) == 'done'
    assert visible == 'reading'
    assert observer.get_document(did)['read_state'] == 'text_read'
    events = [e for e in audit.for_subject(member.user['id']) if e['action'] == 'records.text_read']
    assert len(events) == 1 and events[0]['target_id'] == did


def test_auto_read_cannot_save_after_store_consent_off(harness, member, monkeypatch):
    uid = member.user['id']
    blobs = harness.app.state.blobs
    with monkeypatch.context() as mp:
        mp.setattr(textread, 'ensure', lambda *a, **kw: None)
        doc, = data(member.upload(DOCS, [('file', ('synthetic.txt', b'Synthetic text only.', 'text/plain'))]))
        did = doc['document']['id']
    original = reader.save_text

    def withdraw(*args, **kw):
        consent.set_consent(uid, 'store', False)
        return original(*args, **kw)

    monkeypatch.setattr(reader, 'save_text', withdraw)
    with pytest.raises(ValueError, match='consent_required'):
        textread.read_one(store(member), blobs, uid, did)
    assert not store(member).get_document(did)['text_blob']
    assert not blobs.list(uid, kind='records_text')


def test_read_publication_failure_preserves_prior_text_and_queue(harness, member, monkeypatch):
    did = upload_text(member)
    assert finish_read(member, start_read(member, did)) == 'done'
    before = store(member).get_document(did)
    previous = proposals(member, did)
    assert previous and before['text_blob']
    blobs = harness.app.state.blobs
    old = blobs.get(member.user['id'], before['text_blob'])
    paths = set((blobs.data_dir / 'blobs').rglob('*.bin'))

    def fail(*args, **kwargs):
        raise RuntimeError('synthetic proposal failure')

    monkeypatch.setattr(engine.Store, 'add_proposals', fail)
    assert finish_read(member, start_read(member, did)) == 'failed'
    after = store(member).get_document(did)
    assert after['text_blob'] == before['text_blob']
    assert blobs.get(member.user['id'], before['text_blob']) == old
    assert proposals(member, did) == previous
    assert set((blobs.data_dir / 'blobs').rglob('*.bin')) == paths


@pytest.mark.parametrize('target', ['visit', 'labs', 'imaging_report'])
def test_confirm_retry_keeps_one_cross_card_result(target, monkeypatch):
    import records_synth as synthetic
    from balm.lanes import imaging, labs, records, visit
    from balm.lanes.imaging.engine import store as imaging_store
    from balm.testing import make_harness

    dest = {'visit': visit, 'labs': labs, 'imaging_report': imaging}[target]
    app = make_harness(lanes=[records.LANE, dest.LANE])
    try:
        member = app.login(consents=('store',))
        uid = member.user['id']
        did = upload_text(member)
        extra = {}
        if target == 'imaging_report':
            upload = data(member.upload('/api/imaging/upload', [
                ('file', ('synthetic.dcm', synthetic.dicom(), 'application/dicom'))]))

            def study():
                job = data(member.get('/api/imaging/jobs/' + upload['job_id']))
                return job['result']['studies'][0]['study_id'] if job['status'] == 'done' else None

            extra['study_id'] = wait_for(study)

        def results():
            if target == 'visit':
                return data(member.get('/api/visit/visits'))['visits']
            if target == 'labs':
                return data(member.get('/api/labs/reports'))
            return imaging_store.notes_through(uid, crypto.keyring.for_user(uid), extra['study_id'])

        proposal, = store(member).add_proposals(did, [{
            'kind': target, 'target': target, 'display': 'Synthetic', 'quote': 'Synthetic',
            'effective_dt': '2026-03-04', 'extra': extra, 'value': {'reason': 'Synthetic'},
        }])
        url = PROPOSALS + '/' + proposal['id'] + '/confirm'
        assert not results()
        files = {b.id for b in app.app.state.blobs.list(uid)}
        called = []

        def fail(*args, **kwargs):
            called.append(True)
            raise RuntimeError('interrupt after creating the linked result')

        with monkeypatch.context() as mp:
            mp.setattr(engine.Store, 'resolve_proposal', fail)
            assert member.post(url, json={}).status_code == 500
        assert called and not results()
        assert {b.id for b in app.app.state.blobs.list(uid)} == files
        assert audit.verify_chain().ok
        assert store(member).get_proposal(proposal['id'])['status'] == 'pending'
        if target == 'labs':
            assert not db.get_db().execute("SELECT 1 FROM jobs WHERE kind='labs.intake'").fetchone()
        data(member.post(url, json={}))
        assert member.post(url, json={}).status_code == 400
        assert len(results()) == 1
        assert store(member).get_proposal(proposal['id'])['status'] == 'confirmed'
    finally:
        app.close()
