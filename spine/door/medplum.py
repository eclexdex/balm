"""Read existing casestore credentials; never write or rotate them.
Medplum v5.2.9 project-admin invite (sendEmail=False) creates a real User linked
by ProjectMembership to an already-created synthetic Patient. No /auth/newuser,
no email, no external breach-check endpoint, no container/configuration writes.
"""
from __future__ import annotations
import base64
import hashlib
import json
import secrets
import threading
import time
from pathlib import Path
import httpx

BASE = 'http://127.0.0.1:18800'
PROJECT = 'e5bed1e6-ac11-43b8-9f34-363355989dd4'
L1 = Path('~/balm-suite/l1-casestore')
SYN_SYSTEM = 'urn:balm:synthetic-subject'
# ANKLE-GATE2: door-local dedupe key for real-subject Patients (NOT a synthetic marker; the
# real identity remains the Medplum Patient UUID per ERRATA-2 §2).
EMAIL_SYSTEM = 'urn:balm:door:email'

class StoreUnavailable(Exception):
    def __init__(self, operation, status=None):
        self.operation, self.status = operation, status
        super().__init__(f'Medplum {operation} unavailable' + (f' (HTTP {status})' if status else ''))

class Medplum:
    def __init__(self):
        self.client = httpx.Client(base_url=BASE, timeout=20, trust_env=False, follow_redirects=False)
        self.tokens = {}
        self.lock = threading.Lock()

    def _request(self, method, path, **kwargs):
        if not path.startswith('/') or path.startswith('//'):
            raise ValueError('Only fixed local Medplum routes are allowed')
        try:
            r = self.client.request(method, path, **kwargs)
            if r.status_code not in (200, 201):
                raise StoreUnavailable('request', r.status_code)
            return r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise StoreUnavailable('connection') from e

    def token(self, admin=False):
        with self.lock:
            value, expiry = self.tokens.get(admin, ('', 0))
            if value and expiry > time.time() + 60:
                return value
            if admin:
                verifier = secrets.token_urlsafe(48)
                challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
                try:
                    password = (L1 / '.bootstrap-pass').read_text().strip()
                except OSError as e:
                    raise StoreUnavailable('admin credential') from e
                login = self._request('POST', '/auth/login', json={
                    'email': 'root@balm.test', 'password': password, 'projectId': PROJECT,
                    'codeChallenge': challenge, 'codeChallengeMethod': 'S256',
                    'scope': 'openid profile', 'redirectUri': 'http://127.0.0.1:18801/'})
                if not login.get('code'):
                    raise StoreUnavailable('admin login')
                tok = self._request('POST', '/oauth2/token', data={
                    'allow_type': 'authorization_code', 'code': login['code'],
                    'redirect_uri': 'http://127.0.0.1:18801/', 'code_verifier': verifier})
            else:
                try:
                    creds = json.loads((L1 / 'client-credentials-s2.json').read_text())
                    form = {'allow_type': 'client_credentials', 'client_id': creds['client_id'], 'client_secret': creds['client_secret']}
                except (OSError, ValueError, KeyError) as e:
                    raise StoreUnavailable('client credential') from e
                tok = self._request('POST', '/oauth2/token', data=form)
            if not tok.get('access_token'):
                raise StoreUnavailable('token')
            self.tokens[admin] = tok['access_token'], time.time() + int(tok.get('expires_in', 3600))
            return tok['access_token']

    def fhir(self, method, path, body=None, admin=False, headers=None):
        kwargs = {'headers': {'Authorization': 'Bearer ' + self.token(admin),
                             'Content-Type': 'application/json-patch+json' if method == 'PATCH' else 'application/fhir+json',
                             **(headers or {})}}
        if body is not None:
            kwargs['json'] = body
        return self._request(method, '/fhir/R4/' + path, **kwargs)

    def patient(self, ref):
        return self.fhir('GET', ref)

    def create_patient(self, subject):
        # ANKLE-GATE round 4: real subjects get the ERRATA-2 §2 real identity - the Medplum
        # Patient UUID with NO synthetic identifier and their own name. Synthetic fixtures keep
        # the urn:balm:synthetic-subject marker + idempotent If-None-Exist dedupe.
        # ANKLE-GATE2 amendment: the real path gets the SAME idempotency mechanism keyed on the
        # (door-unique) email instead of the SYN id - a crash between Patient create and the
        # door's db.save must not mint a duplicate real Patient on registration resume.
        real = subject.get('subject_mode') == 'real'
        from urllib.parse import urlencode
        if real:
            body = {'resourceType': 'Patient', 'active': True,
                    'identifier': [{'system': EMAIL_SYSTEM, 'value': subject['email']}],
                    'name': [{'text': subject['name']}],
                    'telecom': [{'system': 'email', 'value': subject['email'], 'use': 'home'}],
                    'extension': [{'url': 'urn:balm:door:preferred-contact',
                                   'valueCode': subject['preferred_contact']}]}
            p = self.fhir('POST', 'Patient', body, headers={
                'If-None-Exist': urlencode({'identifier': EMAIL_SYSTEM + '|' + subject['email']})})
        else:
            body = {'resourceType': 'Patient', 'active': True,
                    'identifier': [{'system': SYN_SYSTEM, 'value': subject['subject_id']}],
                    'name': [{'text': subject['name'], 'given': [subject['name']], 'family': 'SYN-Demo'}],
                    'telecom': [{'system': 'email', 'value': subject['email'], 'use': 'home'}],
                    'extension': [{'url': 'urn:balm:door:preferred-contact', 'valueCode': subject['preferred_contact']}]}
            from urllib.parse import urlencode
            p = self.fhir('POST', 'Patient', body, headers={
                'If-None-Exist': urlencode({'identifier': SYN_SYSTEM + '|' + subject['subject_id']})})
        if p.get('resourceType') != 'Patient' or not p.get('id'):
            raise StoreUnavailable('Patient create')
        return 'Patient/' + p['id']

    def invite(self, subject):
        if subject.get('subject_mode') == 'real':
            parts = subject['name'].split()
            first = parts[0]
            last = parts[-1] if len(parts) > 1 else parts[0]
        else:
            first, last = subject['name'], 'SYN-Demo'
        membership = self._request('POST', f'/admin/projects/{PROJECT}/invite',
            headers={'Authorization': 'Bearer ' + self.token(admin=True)}, json={
                'resourceType': 'Patient', 'firstName': first, 'lastName': last,
                'email': subject['email'], 'sendEmail': False, 'admin': False,
                'scope': 'project', 'membership': {'profile': {'reference': subject['patient_ref']}, 'admin': False}})
        if membership.get('resourceType') != 'ProjectMembership' or not membership.get('user', {}).get('reference', '').startswith('User/'):
            raise StoreUnavailable('User invitation')
        if membership.get('profile', {}).get('reference') != subject['patient_ref'] or membership.get('admin', False):
            raise StoreUnavailable('User linkage')
        # Verify exact persisted membership, not merely the write response.
        stored = self._request('GET', f'/admin/projects/{PROJECT}/members/{membership["id"]}',
                              headers={'Authorization': 'Bearer ' + self.token(admin=True)})
        if stored.get('user') != membership.get('user') or stored.get('profile') != membership.get('profile'):
            raise StoreUnavailable('User membership readback')
        return membership['user']['reference'], 'ProjectMembership/' + membership['id']

    def read_user(self, ref):
        return self.fhir('GET', ref, admin=True)

    def patch_profile(self, ref, values):
        patch = []
        if 'birth_date' in values:
            patch.append({'op': 'add', 'path': '/birthDate', 'value': values['birth_date']})
        if 'gender' in values:
            patch.append({'op': 'add', 'path': '/gender', 'value': values['gender']})
        if 'language' in values:
            patch.append({'op': 'add', 'path': '/communication', 'value': [{
                'language': {'coding': [{'system': 'urn:ietf:bcp:47', 'code': values['language']}]}, 'preferred': True}]})
        self.fhir('PATCH', ref, patch)
        stored = self.patient(ref)
        if 'birth_date' in values and stored.get('birthDate') != values['birth_date']:
            raise StoreUnavailable('birth date readback')
        if 'gender' in values and stored.get('gender') != values['gender']:
            raise StoreUnavailable('gender readback')
        if 'language' in values and stored.get('communication', [{}])[0].get('language', {}).get('coding', [{}])[0].get('code') != values['language']:
            raise StoreUnavailable('language readback')
        return stored
