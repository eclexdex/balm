import json
import secrets
import tempfile
from pathlib import Path
from contextlib import contextmanager
import httpx
from fastapi.testclient import TestClient
from app import create_app, ROOT
from runtime import Runtime

ADMISSION = 'SYN-test-admission-not-a-production-secret'

class FakeStore:
    def __init__(self):
        self.patients = {}
        self.invites = 0
        self.fail_invite = False
    def create_patient(self, obj):
        # ANKLE-GATE: real-mode registrations create a Patient with NO synthetic identifier.
        # ANKLE-GATE2: mirror production - the real Patient id is a Medplum-style UUID with the
        # door email identifier as dedupe key (never a SYN marker).
        if obj.get('subject_mode') == 'real':
            ref = 'Patient/33333333-3333-4333-8333-33333333333' + secrets.token_hex(1)[-1:]
            self.patients[ref] = {'resourceType': 'Patient', 'id': ref.split('/', 1)[1],
                                  'name': [{'text': obj['name']}],
                                  'identifier': [{'system': 'urn:balm:door:email',
                                                  'value': obj['email']}]}
            return ref
        ref = 'Patient/' + obj['subject_id']
        self.patients[ref] = {'resourceType': 'Patient', 'id': obj['subject_id'], 'identifier': [
            {'system': 'urn:balm:synthetic-subject', 'value': obj['subject_id']}]}
        return ref
    def invite(self, obj):
        from medplum import StoreUnavailable
        self.invites += 1
        if self.fail_invite:
            raise StoreUnavailable('test invite', 503)
        return 'User/' + obj['subject_id'], 'ProjectMembership/' + obj['subject_id']
    def patient(self, ref):
        return self.patients[ref]
    def patch_profile(self, ref, values):
        p = self.patients[ref]
        if 'gender' in values: p['gender'] = values['gender']
        if 'birth_date' in values: p['birthDate'] = values['birth_date']
        if 'language' in values: p['communication'] = [{'language': {'coding': [{'code': values['language']}]}}]
        return p

class RuntimeFeed:
    def __init__(self):
        self.body = {'cases': [], 'total': 0}
        self.status = 200
        self.requests = []
    def handle(self, request):
        assert request.url.host == '127.0.0.1' and request.url.port == 18911 and request.url.path == '/cases'
        self.requests.append(request.url.path)
        return httpx.Response(self.status, json=self.body)

def case(ref, i=0, status='intake'):
    return {'case_id': f'BS-20261103-{i:04x}', 'created_ts': '2026-11-03T00:00:00Z',
        'updated_ts': '2026-11-03T01:00:00Z', 'status': status, 'patient_ref': ref,
        'consent_id': None, 'interview_id': None, 'questionnaire_response_refs': [],
        'observation_refs': [], 'document_refs': [], 'phase': None, 'fsm_chain_head': None}

@contextmanager
def rig():
    base = ROOT / 'tests' / '.runs'
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='SYN-', dir=base) as directory:
        store, feed = FakeStore(), RuntimeFeed()
        app = create_app(directory, medplum=store,
            runtime=Runtime('SYN-runtime-test', httpx.MockTransport(feed.handle)), door_token=ADMISSION)
        with TestClient(app) as client:
            yield app, client, store, feed

def register(client, suffix='one'):
    response = client.post('/register', headers={'Authorization': 'Bearer ' + ADMISSION}, json={
        'name': 'SYN-Demo-' + suffix, 'email': 'SYN-' + suffix + '@example.invalid', 'preferred_contact': 'portal'})
    assert response.status_code == 201
    obj = response.json()
    return obj, {'Authorization': 'Bearer ' + obj['door_token']}
