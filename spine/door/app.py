"""BALM synthetic registration door; fixed localhost bindings, no LLM calls."""
from __future__ import annotations
import hmac
import json
import os
import re
import threading
import time
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from audit import Chain
from medplum import Medplum, StoreUnavailable, SYN_SYSTEM
from runtime import Runtime, RuntimeUnavailable
from state import State

ROOT = Path(__file__).resolve().parent

class Register(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=5, max_length=64)
    email: str = Field(max_length=72)
    preferred_contact: Literal['email', 'portal', 'none']
    # ANKLE-GATE round 4: subject_mode selects who is registering. synthetic (default) keeps the
    # SYN- demo fixture rules; real (the operator's own registration, POSTed locally) accepts a
    # real name and email and builds the ERRATA-2 §2 real identity (Medplum Patient UUID, no
    # synthetic identifier).
    subject_mode: Literal['synthetic', 'real'] = 'synthetic'

    @field_validator('email')
    @classmethod
    def normalized_email(cls, value):
        return value.lower()

    @model_validator(mode='after')
    def mode_rules(self):
        if self.subject_mode == 'synthetic':
            if not re.fullmatch(r'SYN-[A-Za-z0-9 _-]+', self.name):
                raise ValueError('Synthetic demo names must be SYN- prefixed fixtures.')
            if not re.fullmatch(r'syn-[a-z0-9._+-]+@example\.invalid', self.email):
                raise ValueError('Synthetic demo registrations use a SYN- email at example.invalid.')
        else:
            # ANKLE-GATE2 amendment: SYN markers are the synthetic lane's fixture grammar. A
            # real-subject registration carrying them would be a mislabel of exactly the record
            # that must be truthful, so refuse them here too (belt to state.py's REAL- prefix).
            if self.name.startswith('SYN-') or self.email.startswith('syn-'):
                raise ValueError('SYN- markers belong to synthetic demo registrations; a real-subject '
                                 'registration must use the real name and email.')
            if not re.fullmatch(r'[ -~]{5,64}', self.name):
                raise ValueError('Name must be 5-64 printable ASCII characters.')
            if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', self.email):
                raise ValueError('A valid email address is required.')
        return self

class Profile(BaseModel):
    model_config = ConfigDict(extra='forbid')
    birth_date: date | None = None
    gender: Literal['male', 'female', 'other', 'unknown'] | None = None
    language: Literal['en', 'es', 'fr', 'und'] | None = None

    @field_validator('birth_date')
    @classmethod
    def birth_valid(cls, value):
        if value and (value > date.today() or value.year < 1900):
            raise ValueError('Use a valid fictional date of birth, from 1900 through today')
        return value

def create_app(directory=None, medplum=None, runtime=None, door_token=None):
    data = Path(directory) if directory else ROOT / 'data'
    if not data.resolve().is_relative_to(ROOT):
        raise RuntimeError('Door state must remain inside its own lane')
    admission = door_token if door_token is not None else os.environ.get('DOOR_TOKEN', '')
    if len(admission) < 16:
        raise RuntimeError('DOOR_TOKEN must be sourced from SPINE-CREDS.env')
    app = FastAPI(title='BALM synthetic door', version='1.0.0', docs_url=None, redoc_url=None)
    app.state.db = State(data)
    app.state.chain = Chain((data if directory else ROOT) / 'chain' / 'chain.jsonl')
    app.state.chain.verify()  # Fail startup if audit history was corrupted.
    app.state.medplum = medplum or Medplum()
    app.state.runtime = runtime or Runtime(os.environ.get('RUNTIME_TOKEN', ''))
    write_lock = threading.Lock()
    # ---- ERRATA-2 §1/§2 integration glue (LEAD-INTEGRATION, wave 3) -------------------------
    consent_token = os.environ.get('CONSENT_TOKEN', '')
    interview_token = os.environ.get('INTERVIEW_TOKEN', '')
    consent_links = {}  # subject_id -> (url, expires_ts); RAM only, never written to disk
    case_lock = threading.Lock()

    def local_client(timeout=8):
        return httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False)

    def mint_consent_link(obj, via):
        """Per-subject consent token = the custody service's signing ticket (HMAC, bound to this
        subject_ref, single-use, TTL), minted server-side through bearer-only POST /sign/link.
        CONSENT_TOKEN never leaves this process; the browser only sees the ticket URL.
        ANKLE-GATE: real-subject registrations mint a real-mode link (m=real) so the consent form
        offers the real_self scope."""
        if not consent_token:
            return None, None
        payload = {'subject_ref': obj['patient_ref']}
        if obj.get('subject_mode') == 'real':
            payload['subject_mode'] = 'real'
        try:
            with local_client(5) as client:
                r = client.post('http://127.0.0.1:18910/sign/link', json=payload,
                                headers={'Authorization': 'Bearer ' + consent_token})
            body = r.json()
            rel = body.get('url', '') if isinstance(body, dict) else ''
            if r.status_code != 201 or not rel.startswith('/sign?') or not body.get('ticket_id'):
                raise ValueError('signing link refused')
        except (httpx.HTTPError, ValueError):
            app.state.chain.log(obj['subject_id'], 'consent.link_unavailable', {'via': via})
            return None, None
        url, exp = 'http://127.0.0.1:18910' + rel, body.get('expires_ts')
        consent_links[obj['subject_id']] = (url, exp)
        app.state.chain.log(obj['subject_id'], 'consent.link_minted', {'via': via, 'ticket_id': body['ticket_id'], 'expires_ts': exp})
        return url, exp

    def consent_link(obj, via):
        cached = consent_links.get(obj['subject_id'])
        margin = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() + 120))
        if cached and isinstance(cached[1], str) and cached[1] > margin:
            return cached
        return mint_consent_link(obj, via)

    def active_consent(obj):
        try:
            with local_client(5) as client:
                r = client.get('http://127.0.0.1:18910/consent', params={'subject_ref': obj['patient_ref']})
            records = r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            records = None
        if not isinstance(records, list):
            raise HTTPException(503, 'Permission records could not be checked. Nothing was opened.')
        active = [x for x in records if isinstance(x, dict) and x.get('status') == 'active' and x.get('subject_ref') == obj['patient_ref']]
        return sorted(active, key=lambda x: x.get('signed_ts') or '')[-1] if active else None

    def ensure_case(obj):
        """Registered + consented (genome_analysis) subject -> exactly one open runtime case, status
        intake, canonical patient_ref (Medplum UUID), SYN identity attested in the bundle sidecar.
        ANKLE-GATE: real-subject cases are NOT provisioned here - the operator POSTs them locally
        against the runtime with a real bundle (subject_mode=real, synthetic=false)."""
        if obj.get('subject_mode') == 'real':
            app.state.chain.log(obj['subject_id'], 'case.not_provisioned',
                                {'reason': 'real_subject_operator_provisioned'})
            raise HTTPException(409, 'Real-subject cases are provisioned by the operator directly '
                                     'against the runtime with a real bundle (ANKLE-GATE). '
                                     'No case was opened here.')
        consent = active_consent(obj)
        if not consent or 'genome_analysis' not in consent.get('allowed', []):
            app.state.chain.log(obj['subject_id'], 'case.not_provisioned', {'reason': 'no_active_genome_consent'})
            raise HTTPException(409, 'A case opens only after permission that includes genome analysis is recorded. No case was opened.')
        with case_lock:
            try:
                existing = app.state.runtime.cases(obj['patient_ref'])
            except RuntimeUnavailable:
                raise HTTPException(503, 'The review service could not be checked. No case was opened.')
            open_cases = [c for c in existing if c['status'] not in ('resolved', 'revoked')]
            if open_cases:
                return {'case_id': open_cases[0]['case_id'], 'status': open_cases[0]['status'], 'created': False, 'consent_id': consent['consent_id']}
            bundle = json.loads((ROOT / os.environ.get('DOOR_CASE_BUNDLE', 'case_bundle.syn.json')).read_text())
            bundle.update(subject_synthetic_id=obj['subject_id'], requires_interview=True)
            try:
                r = app.state.runtime.client.post('/cases', json={'patient_ref': obj['patient_ref'], 'status': 'intake', 'consent_id': consent['consent_id'], 'bundle': bundle})
                case = r.json()
                if r.status_code != 201 or case.get('patient_ref') != obj['patient_ref'] or case.get('status') != 'intake':
                    raise ValueError('runtime refused case')
            except (httpx.HTTPError, ValueError, AttributeError):
                app.state.chain.log(obj['subject_id'], 'case.provision_failed', {'patient_ref': obj['patient_ref']})
                raise HTTPException(503, 'The review service did not open a case. Nothing is marked complete.')
            app.state.chain.log(obj['subject_id'], 'case.provisioned', {'case_id': case['case_id'], 'patient_ref': obj['patient_ref'], 'consent_id': consent['consent_id']})
            return {'case_id': case['case_id'], 'status': case['status'], 'created': True, 'consent_id': consent['consent_id']}

    @app.middleware('http')
    async def safeguards(request, call_next):
        if request.headers.get('host', '').split(':')[0] not in ('127.0.0.1', 'localhost', 'testserver'):
            return JSONResponse({'detail': 'Local access only.'}, status_code=400)
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            origin = request.headers.get('origin')
            if origin and origin != str(request.base_url).rstrip('/'):
                return JSONResponse({'detail': 'Cross-origin requests are not allowed.'}, status_code=403)
            if not request.headers.get('content-type', '').startswith('application/json'):
                return JSONResponse({'detail': 'Send JSON.'}, status_code=415)
            try:
                if int(request.headers.get('content-length', '0')) > 8192 or len(await request.body()) > 8192:
                    return JSONResponse({'detail': 'Request is too large.'}, status_code=413)
            except ValueError:
                return JSONResponse({'detail': 'Invalid request size.'}, status_code=400)
        response = await call_next(request)
        response.headers['Content-Security-Policy'] = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; font-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return JSONResponse({'detail': 'Check the form. Synthetic demo registrations use a SYN- name '
                                       'and a SYN- email at example.invalid; real-subject registrations '
                                       '(subject_mode=real) use a real name and email.'}, status_code=422)

    @app.exception_handler(StoreUnavailable)
    async def store_error(request, exc):
        return JSONResponse({'detail': 'The record store could not confirm this step. Nothing is marked complete. Please retry with the same demo details.', 'code': 'store_unavailable'}, status_code=503)

    def bearer(request: Request):
        header = request.headers.get('authorization', '')
        if not header.startswith('Bearer ') or len(header) > 512:
            raise HTTPException(401, 'Please register or reopen your active demo tab.')
        return header[7:]

    def subject(request: Request):
        obj = app.state.db.subject(bearer(request))
        if not obj:
            raise HTTPException(401, 'Your demo session is missing or has expired.')
        return obj

    @app.get('/health')
    def health():
        return {'service': 'spine-door', 'ok': True, 'version': '1.1.0-ankle-gate',
                'subject_modes': ['synthetic', 'real'], 'default_mode': 'synthetic'}

    @app.post('/register', status_code=201)
    def register(body: Register, request: Request):
        if not hmac.compare_digest(bearer(request), admission):
            raise HTTPException(401, 'The demo access code was not accepted.')
        fields = body.model_dump()
        with write_lock:
            try:
                obj = app.state.db.reserve(fields)
            except ValueError as e:
                raise HTTPException(409, str(e))
            chain = app.state.chain
            chain.log(obj['subject_id'], 'registration.requested', {})
            try:
                if not obj.get('patient_ref'):
                    obj['patient_ref'] = app.state.medplum.create_patient(obj)
                    app.state.db.save(obj)
                    chain.log(obj['subject_id'], 'patient.created', {'patient_ref': obj['patient_ref']})
                if not obj.get('user_ref'):
                    obj['user_ref'], obj['membership_ref'] = app.state.medplum.invite(obj)
                    app.state.db.save(obj)
                    chain.log(obj['subject_id'], 'user.linked', {'patient_ref': obj['patient_ref'], 'user_ref': obj['user_ref'], 'membership_ref': obj['membership_ref']})
                stored = app.state.medplum.patient(obj['patient_ref'])
                if obj.get('subject_mode') == 'real':
                    # ERRATA-2 §2 real identity: the Medplum Patient UUID IS the identity; a SYN
                    # marker on a real subject would be a mislabel.
                    if stored.get('resourceType') != 'Patient' or any(
                            x.get('system') == SYN_SYSTEM for x in stored.get('identifier', [])):
                        raise StoreUnavailable('real Patient readback')
                elif stored.get('resourceType') != 'Patient' or not any(
                        x.get('system') == SYN_SYSTEM and x.get('value') == obj['subject_id']
                        for x in stored.get('identifier', [])):
                    raise StoreUnavailable('synthetic Patient readback')
                app.state.db.save(obj, ready=True)
                chain.log(obj['subject_id'], 'registration.verified',
                          {'patient_ref': obj['patient_ref'], 'user_ref': obj['user_ref'],
                           'subject_mode': obj.get('subject_mode', 'synthetic')})
                token = app.state.db.session(obj['subject_id'])
            except StoreUnavailable as e:
                chain.log(obj['subject_id'], 'registration.incomplete', {'operation': e.operation, 'http_status': e.status})
                raise
        url, exp = mint_consent_link(obj, 'register')
        return {'door_token': token, 'token_type': 'Bearer', 'expires_in': 86400,
                'subject_id': obj['subject_id'], 'patient_ref': obj['patient_ref'], 'user_ref': obj['user_ref'],
                'subject_mode': obj.get('subject_mode', 'synthetic'),
                'consent_url': url, 'consent_url_expires_ts': exp}

    def patient_summary(obj):
        p = app.state.medplum.patient(obj['patient_ref'])
        return {'birth_date': p.get('birthDate', ''), 'gender': p.get('gender', ''),
                'language': p.get('communication', [{}])[0].get('language', {}).get('coding', [{}])[0].get('code', '')}

    @app.get('/me')
    def me(obj=Depends(subject)):
        url, exp = consent_link(obj, 'me')
        mode = obj.get('subject_mode', 'synthetic')
        return {'subject_id': obj['subject_id'], 'name': obj['name'], 'email': obj['email'],
                'preferred_contact': obj['preferred_contact'], 'patient_ref': obj['patient_ref'],
                'profile': patient_summary(obj), 'synthetic_only': mode != 'real',
                'subject_mode': mode,
                'consent_url': url, 'consent_url_expires_ts': exp}

    @app.post('/consent-link')
    def new_consent_link(obj=Depends(subject)):
        url, exp = mint_consent_link(obj, 'consent_link')
        if not url:
            raise HTTPException(503, 'A signing link could not be issued right now. Nothing was signed.')
        return {'consent_url': url, 'consent_url_expires_ts': exp}

    @app.post('/case')
    def provision_case(obj=Depends(subject)):
        return ensure_case(obj)

    @app.post('/profile')
    def profile(body: Profile, obj=Depends(subject)):
        values = body.model_dump(mode='json', exclude_none=True)
        if not values:
            raise HTTPException(422, 'Choose at least one fictional detail to save.')
        with write_lock:
            app.state.chain.log(obj['subject_id'], 'profile.requested', {'patient_ref': obj['patient_ref'], 'fields': sorted(values)})
            try:
                app.state.medplum.patch_profile(obj['patient_ref'], values)
            except StoreUnavailable:
                app.state.chain.log(obj['subject_id'], 'profile.unconfirmed', {'patient_ref': obj['patient_ref']})
                raise
            app.state.chain.log(obj['subject_id'], 'profile.verified', {'patient_ref': obj['patient_ref'], 'fields': sorted(values)})
        return {'saved': True, 'profile': patient_summary(obj)}

    @app.post('/start-interview')
    def start_interview(obj=Depends(subject)):
        # ERRATA-2 §3: interview owner published POST /sessions -> deep_link_path /i/<sid>#t=<session key>
        # (interview CORE-REQUEST 3). Door opens the case first (registered+consented), then the session.
        case = ensure_case(obj)
        consent = active_consent(obj)
        if not consent or 'interview' not in consent.get('allowed', []):
            raise HTTPException(409, 'Permission for the interview is not recorded. No interview has started.')
        if not interview_token:
            raise HTTPException(503, 'The interview page is not connected yet. No interview has started. Your saved details are safe.')
        try:
            with local_client(30) as client:
                r = client.post('http://127.0.0.1:18914/sessions', json={'subject_ref': obj['patient_ref'], 'section': 'background', 'case_id': case['case_id']},
                                headers={'Authorization': 'Bearer ' + interview_token})
            body = r.json()
            link = body.get('deep_link_path', '') if isinstance(body, dict) else ''
            if r.status_code not in (200, 201) or not re.fullmatch(r'/i/IVS-\d{8}-[0-9a-f]{6}#t=[A-Za-z0-9_\-]+', link):
                raise ValueError('Not a working interview session')
        except (httpx.HTTPError, ValueError):
            app.state.chain.log(obj['subject_id'], 'interview.handoff_unavailable', {'reason': 'session_create_failed', 'case_id': case['case_id']})
            raise HTTPException(503, 'The interview page is not available right now. No interview has started.')
        app.state.chain.log(obj['subject_id'], 'interview.handoff_offered', {'patient_ref': obj['patient_ref'], 'case_id': case['case_id'], 'session_id': body.get('session_id')})
        return {'interview_url': 'http://127.0.0.1:18914' + link, 'started': False, 'case_id': case['case_id']}

    @app.get('/status')
    def status(obj=Depends(subject)):
        try:
            cases = app.state.runtime.cases(obj['patient_ref'])
        except RuntimeUnavailable:
            raise HTTPException(503, 'Your case history is unavailable right now. No progress has been assumed. Try again shortly.')
        return {'available': True, 'total': len(cases), 'cases': cases,
                'empty_message': 'No case yet — nothing has run.' if not cases else None,
                'timeline_note': 'Shows when each case opened and its latest reported state, not a full activity log.'}

    @app.post('/logout')
    def logout(request: Request, obj=Depends(subject)):
        app.state.db.logout(bearer(request))
        app.state.chain.log(obj['subject_id'], 'session.ended', {})
        return {'signed_out': True}

    app.mount('/static', StaticFiles(directory=ROOT / 'static'), name='static')
    @app.get('/')
    def index():
        return FileResponse(ROOT / 'static' / 'index.html')
    return app
