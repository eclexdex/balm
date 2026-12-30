"""Real in-process production API journey and negative boundaries; no model calls."""
from __future__ import annotations
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import zipfile

import pytest
from balm.core import audit, crypto, db, jobs
from balm.lanes.case.engine import Store as CaseStore
from balm.lanes.visit.engine import Store as VisitStore
from balm.lanes.careteam.engine import Store as TeamStore
from .test_boundaries import data, new_case, new_allow, wait_pack

HOSTILE = '<script>alert("SYNTHETIC-ADVOCACY-ONLY")</script>'
QUESTION = 'Supplied source dated 2026-10-12 says the next review date is unknown. Which date should I record?'
REQUEST = 'DRAFT — Please provide the record dated 2026-10-12 for my review. Please tell me how to make this request. No deadline or legal entitlement is asserted.'


def wait_job(job_id, uid):
    until = time.monotonic() + 10
    while time.monotonic() < until:
        job = jobs.get(job_id, uid)
        if job.status in ('done', 'failed'):
            assert job.status == 'done', 'real application job failed'
            return job
        time.sleep(.02)
    raise AssertionError('owned synthetic job deadline exceeded')


def replay_payload_in_ui(payloads, tmp_path):
    """Mount the actual case, visit and careteam pages on what the real API just
    returned (tests/specialist_advocacy/api_payload.test.mjs). That file skips
    itself when it is given no payload, so a skip here would be a silent pass."""
    payload = tmp_path / 'synthetic-owned-api.json'
    payload.write_text(json.dumps(payloads, indent=2) + '\n')
    root = Path(__file__).resolve().parents[2]
    node = shutil.which('node') or 'node'
    result = subprocess.run([node, '--test', 'tests/specialist_advocacy/api_payload.test.mjs'], cwd=root,
        env={**os.environ, 'ADVOCACY_UI_PAYLOAD': str(payload)}, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    counts = dict(re.findall(r'(?m)^\S+ (pass|skipped) (\d+)$', result.stdout))
    assert counts.get('skipped') == '0' and int(counts.get('pass', '0')) >= 3, result.stdout


def test_production_owned_advocacy_journey_and_full_account_export(production, tmp_path):
    member = production.member()
    case = new_case(member)
    root = f"/api/case/cases/{case['id']}"
    data(member.request('PATCH', root, json={'title': 'Synthetic Rowan source review ' + HOSTILE}))
    source = production.app.state.blobs.put(member.uid, 'records_doc', b'Synthetic supplied source 2026-10-12: follow-up date unknown.', mime='text/plain', name_hint='synthetic-source.txt')
    link = data(member.request('POST', root + '/links', json={'step_n': 5, 'kind': 'blob', 'ref_id': source.id, 'label': 'Supplied source dated 2026-10-12'}))['link']
    assert link['ref_id'] == source.id
    note = data(member.request('POST', root + '/notes', json={'body': 'Patient-authored concern: supplied note does not give a review date. ' + HOSTILE, 'on_sheet': True}))['note']
    assert note['created'] and note['updated']
    data(member.request('POST', root + '/steps/5', json={'state': 'done', 'note': 'Supplied source lists no follow-up date; this remains unknown.'}))
    sheet = data(member.request('POST', root + '/sheet', json={'questions': [QUESTION], 'next_steps': [REQUEST]}))['sheet']
    assert sheet['released_at'] is None
    assert sheet['payload']['questions'] == [QUESTION]
    assert sheet['payload']['next_steps'] == [REQUEST]
    assert f'blob:{source.id}' in sheet['payload']['evidence_refs']
    assert sheet['payload']['generated_ts']
    # Case state stays persisted across new HTTP reads; no client-only status.
    data(member.request('POST', root + '/status', json={'status': 'halted', 'reason': 'Human wants to verify supplied source first'}))
    refused = member.request('POST', root + '/notes', json={'body': 'must not save'})
    assert refused.status_code == 409
    assert member.request('POST', f"/api/case/sheets/{sheet['id']}/release", json={'confirm': True}).status_code == 409
    data(member.request('POST', root + '/status', json={'status': 'active'}))
    assert data(member.request('GET', root))['notes'][0]['id'] == note['id']
    for confirm in (None, False, 'true', 1):
        response = member.request('POST', f"/api/case/sheets/{sheet['id']}/release", json={'confirm': confirm})
        assert response.status_code == 400
    released = data(member.request('POST', f"/api/case/sheets/{sheet['id']}/release", json={'confirm': True}))['sheet']
    assert released['released_at']
    assert member.request('POST', f"/api/case/sheets/{sheet['id']}/release", json={'confirm': True}).status_code == 409
    printable = member.request('GET', f"/api/case/sheets/{sheet['id']}/print")
    assert printable.status_code == 200 and printable.headers['content-type'].startswith('text/plain')
    assert QUESTION in printable.text and REQUEST in printable.text
    person, allow = new_allow(member, {'kind': 'class', 'cls': 'records'})
    data(member.request('PATCH', f"/api/careteam/people/{person['id']}", json={'notes': 'Patient-supplied contact only; not a verified clinical relationship. ' + HOSTILE}))
    visit = data(member.request('POST', '/api/visit/visits', json={
        'visit_date': '2026-12-10', 'provider_contact_id': person['id'], 'reason': 'Agenda: ' + QUESTION, 'summary': REQUEST}))['visit']
    vroot = f"/api/visit/visits/{visit['id']}"
    data(member.request('PATCH', vroot, json={'summary': REQUEST + '\nSecond-opinion request DRAFT: please review only the supplied record. No diagnosis or treatment is proposed.'}))
    fup = data(member.request('POST', vroot + '/followups', json={'text': 'Human to review the draft records request; no message sent', 'due': '2026-12-11'}))['followup']
    for done in (True, False):
        data(member.request('PATCH', f"/api/visit/followups/{fup['id']}", json={'done': done}))
        assert data(member.request('GET', vroot))['followups'][0]['done'] is done
    pack = data(member.request('POST', f"/api/careteam/allows/{allow['id']}/packs", json={'note': 'Human-held source review only'}))['pack']
    ready = wait_pack(member, pack)
    assert ready['status'] == 'ready' and ready['delivered_at'] is None
    downloaded = member.request('GET', ready['download_href'])
    assert downloaded.status_code == 200
    assert member.request('GET', ready['download_href']).status_code == 404
    delivered = data(member.request('POST', f"/api/careteam/packs/{pack['id']}/deliver", json={'note': 'Synthetic human recorded a handover', 'method': 'in person'}))['pack']
    assert delivered['delivered_at'] and delivered['delivery_note'] == 'Synthetic human recorded a handover'
    data(member.request('POST', f"/api/careteam/allows/{allow['id']}/revoke", json={}))
    assert member.request('POST', f"/api/careteam/allows/{allow['id']}/packs", json={}).status_code == 400
    started = member.request('POST', '/api/account/export', json={})
    assert started.status_code == 202
    job_id = started.json()['data']['job_id']
    wait_job(job_id, member.uid)
    exported = member.request('GET', f'/api/account/export/{job_id}')
    assert exported.status_code == 200
    assert member.request('GET', f'/api/account/export/{job_id}').status_code == 404
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        assert {'case/cases.json', 'visit/visits.json', 'visit/followups.txt', 'careteam/people.json', 'careteam/allows.json', 'careteam/packs.json'} <= set(archive.namelist())
        assert not any(name.endswith('/ERROR.txt') for name in archive.namelist())
        manifest = json.loads(archive.read('manifest.json'))
        assert all(hashlib.sha256(archive.read(name)).hexdigest() == sha for name, sha in manifest['files'].items())
        assert json.loads(archive.read('visit/visits.json'))[0]['followups'][0]['done'] is False
    # Deliberate discard of a draft note is local removal, not an outbound action.
    data(member.request('DELETE', f"/api/case/notes/{note['id']}"))
    assert data(member.request('GET', root))['notes'] == []
    assert audit.verify_chain().ok
    assert db.get_db().execute("SELECT count(*) FROM audit_log WHERE action='ai.call'").fetchone()[0] == 0
    payloads = {'caseList': data(member.request('GET', '/api/case/cases')),
        'caseDetail': data(member.request('GET', root)),
        'visitList': data(member.request('GET', '/api/visit/visits')),
        'visitDetail': data(member.request('GET', vroot)),
        'visitSummary': data(member.request('GET', '/api/visit/summary')),
        'people': data(member.request('GET', '/api/careteam/people')),
        'allows': data(member.request('GET', '/api/careteam/allows')),
        'packs': data(member.request('GET', '/api/careteam/packs')),
        'teamSummary': data(member.request('GET', '/api/careteam/summary'))}
    # The same payload, replayed into the actual lane pages (it used to be a
    # manual second command that only ran when a directory was named).
    replay_payload_in_ui(payloads, tmp_path)
    directory = os.environ.get('ADVOCACY_UI_PAYLOADS')
    if directory:
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        (target / 'synthetic-owned-api.json').write_text(json.dumps(payloads, indent=2) + '\n')


def test_nonowner_exact_404_despite_careteam_relationship(production):
    owner, other = production.member(), production.member()
    case = new_case(owner)
    note = data(owner.request('POST', f"/api/case/cases/{case['id']}/notes", json={'body': 'SYNTHETIC OWNER ONLY'}))['note']
    sheet = data(owner.request('POST', f"/api/case/cases/{case['id']}/sheet", json={}))['sheet']
    person, allow = new_allow(owner, {'kind': 'all'})
    pack = data(owner.request('POST', f"/api/careteam/allows/{allow['id']}/packs", json={}))['pack']
    wait_pack(owner, pack)
    visit = data(owner.request('POST', '/api/visit/visits', json={'visit_date': '2026-12-01', 'provider_contact_id': person['id']}))['visit']
    fup = data(owner.request('POST', f"/api/visit/visits/{visit['id']}/followups", json={'text': 'SYNTHETIC FOLLOWUP', 'due': '2026-12-02'}))['followup']
    targets = [f"/api/case/cases/{case['id']}", f"/api/case/sheets/{sheet['id']}", f"/api/case/sheets/{sheet['id']}/print",
        f"/api/visit/visits/{visit['id']}", f"/api/careteam/people/{person['id']}", f"/api/careteam/contacts/{person['id']}",
        f"/api/careteam/allows/{allow['id']}", f"/api/careteam/packs/{pack['id']}"]
    for target in targets:
        foreign = other.request('GET', target)
        unknown = other.request('GET', target.rsplit('/', 1)[0] + '/missing000000') if not target.endswith('/print') else other.request('GET', '/api/case/sheets/missing000000/print')
        assert foreign.status_code == unknown.status_code == 404
        assert foreign.json()['error']['code'] == unknown.json()['error']['code'] == 'not_found'
    assert other.request('PATCH', f"/api/case/notes/{note['id']}", json={'on_sheet': True}).status_code == 404
    assert other.request('PATCH', f"/api/visit/followups/{fup['id']}", json={'done': True}).status_code == 404
    assert other.request('POST', f"/api/careteam/allows/{allow['id']}/packs", json={}).status_code == 404
    other.consent(share_clinician=False)
    assert other.request('POST', f"/api/careteam/packs/{pack['id']}/deliver", json={'note': 'not authorized'}).status_code == 404


@pytest.mark.parametrize('scope,method,path,body', [
    ('store', 'POST', '/api/case/cases', {'title': 'must not save'}),
    ('store', 'POST', '/api/visit/visits', {'visit_date': '2026-12-01'}),
    ('store', 'POST', '/api/careteam/people', {'name': 'must not save', 'role': 'other'}),
])
def test_current_consent_required_for_new_advocacy_rows(production, scope, method, path, body):
    member = production.member()
    member.consent(**{scope: False})
    response = member.request(method, path, json=body)
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'consent_required'


def test_release_requires_current_sharing_consent(production):
    member = production.member()
    case = new_case(member)
    sheet = data(member.request('POST', f"/api/case/cases/{case['id']}/sheet", json={}))['sheet']
    member.consent(share_clinician=False)
    response = member.request('POST', f"/api/case/sheets/{sheet['id']}/release", json={'confirm': True})
    assert response.status_code == 409
    assert data(member.request('GET', f"/api/case/sheets/{sheet['id']}"))['sheet']['released_at'] is None


def test_account_deletion_purges_advocacy_and_refuses_cached_late_writers(production):
    member, other = production.member(), production.member()
    case = new_case(member)
    other_case = new_case(other)
    # the case runtime's working state and history (kept in the case's sealed meta) go with the account too
    data(member.request('PATCH', f"/api/case/cases/{case['id']}", json={'question': 'SYNTHETIC which date is right?'}))
    data(member.request('POST', f"/api/case/cases/{case['id']}/sheet", json={}))
    uid = member.uid
    kept = data(member.request('GET', f"/api/case/cases/{case['id']}"))
    assert kept['state']['question'] == 'SYNTHETIC which date is right?' and len(kept['history']) == 2
    key = crypto.keyring.for_user(uid)
    con = db.get_db()
    cases, visits, team = CaseStore(uid, con, key), VisitStore(uid, con, key), TeamStore(uid, con, key)
    person = data(member.request('POST', '/api/careteam/people', json={'name': 'Synthetic owned contact', 'role': 'other'}))['person']
    visit = data(member.request('POST', '/api/visit/visits', json={'visit_date': '2026-12-01'}))['visit']
    data(member.request('POST', f"/api/visit/visits/{visit['id']}/followups", json={'text': 'Synthetic human action', 'due': '2026-12-02'}))
    before = data(other.request('GET', f"/api/case/cases/{other_case['id']}"))
    deleted = member.delete()
    assert deleted.status_code == 200, deleted.status_code
    assert not crypto.keyring.has_key(uid)
    for table in ('case_cases', 'case_steps', 'case_links', 'case_notes', 'case_sheets', 'visit_visits', 'visit_followups', 'visit_attachments', 'careteam_people', 'careteam_allows', 'careteam_packs'):
        assert con.execute(f'SELECT count(*) FROM {table} WHERE user_id=?', (uid,)).fetchone()[0] == 0
    with pytest.raises(crypto.KeyShredded):
        cases.create('Synthetic late case', '', uid)
    with pytest.raises(crypto.KeyShredded):
        visits.create({'visit_date': '2026-12-03'})
    with pytest.raises(crypto.KeyShredded):
        team.create_person({'name': 'Synthetic late person', 'role': 'other'})
    assert member.request('GET', '/api/case/cases').status_code == 401
    assert data(other.request('GET', f"/api/case/cases/{other_case['id']}")) == before
    assert audit.verify_chain().ok


def test_sensitive_text_absent_from_owned_database_audit_and_ciphertext_files(production):
    member = production.member()
    marker = 'SYNTHETIC_ADVOCACY_PLAINTEXT_VECTOR_903'
    case = data(member.request('POST', '/api/case/cases', json={'title': marker}))['case']
    data(member.request('POST', f"/api/case/cases/{case['id']}/notes", json={'body': marker, 'on_sheet': True}))
    data(member.request('POST', '/api/visit/visits', json={'visit_date': '2026-12-01', 'reason': marker, 'summary': marker}))
    data(member.request('POST', '/api/careteam/people', json={'name': marker, 'role': 'other', 'notes': marker}))
    root = Path(production.settings.data_dir)
    safe_files = [root / 'balm.db', root / 'balm.db-wal', *root.glob('audit/*.jsonl'), *root.glob('blobs/*/*/*.bin')]
    for path in safe_files:
        if path.exists():
            assert marker.encode() not in path.read_bytes(), 'sensitive text leaked at rest'
    assert marker not in json.dumps(audit.for_subject(member.uid, limit=200))
