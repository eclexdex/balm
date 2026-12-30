import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pytest
from audit import Chain, GENESIS, verify_lines
from medplum import StoreUnavailable
from runtime import STATUS_LABELS
from support import rig, register, case, ADMISSION


def test_auth_identity_and_no_extra_fields():
    with rig() as (app, c, store, feed):
        for path in ['/me', '/status']:
            assert c.get(path).status_code == 401
            assert c.get(path, headers={'Authorization': 'Bearer ' + ADMISSION}).status_code == 401
        for path in ['/register', '/profile', '/start-interview', '/logout']:
            assert c.post(path, json={}).status_code in (401,422)
        fields = {'name':'SYN-Test', 'email':'SYN-test@example.invalid','preferred_contact':'email'}
        assert c.post('/register',json=fields).status_code == 401
        fields['name'] = 'Non-synthetic'
        assert c.post('/register',headers={'Authorization':'Bearer '+ADMISSION},json=fields).status_code == 422
        obj, auth = register(c)
        me = c.get('/me', headers=auth).json()
        assert me['patient_ref'] == obj['patient_ref']
        assert me['name'].startswith('SYN-')
        assert obj['door_token'] not in app.state.db.path.read_bytes().decode(errors='ignore')
        assert c.post('/profile',headers=auth,json={'patient_ref':'Patient/SYN-other','gender':'male'}).status_code == 422
        assert c.post('/profile',headers=auth,json={'address':'not allowed'}).status_code == 422
        assert c.post('/register',headers={'Authorization':'Bearer '+ADMISSION},json={'name':'SYN-Demo-one','email':'SYN-one@example.invalid','preferred_contact':'portal'}).status_code == 409


def test_profile_and_session_revocation():
    with rig() as (app,c,store,feed):
        obj,auth = register(c)
        assert c.post('/profile',headers=auth,json={'birth_date':'1990-01-02','gender':'other','language':'en'}).status_code == 200
        assert c.get('/me',headers=auth).json()['profile'] == {'birth_date':'1990-01-02','gender':'other','language':'en'}
        for body in [{'birth_date':'2039-01-01'},{'birth_date':'bad'},{'gender':'invalid'},{}]:
            assert c.post('/profile',headers=auth,json=body).status_code == 422
        assert c.post('/logout',headers=auth,json={}).status_code == 200
        assert c.get('/me',headers=auth).status_code == 401
        _,auth2 = register(c,'two')
        with app.state.db.db() as db:
            db.execute('UPDATE sessions SET expires=0')
        assert c.get('/me',headers=auth2).status_code == 401


@pytest.mark.parametrize('n', [0,1,8,37])
def test_runtime_zero_one_many_and_isolation(n):
    with rig() as (app,c,store,feed):
        obj,auth = register(c)
        statuses = list(STATUS_LABELS)
        rows = [case(obj['patient_ref'],i,statuses[i % len(statuses)]) for i in range(n)]
        rows += [case('Patient/SYN-other-tenant', 999, 'resolved')]
        feed.body = {'cases':rows, 'total':len(rows)}
        r = c.get('/status',headers=auth)
        assert r.status_code == 200
        data = r.json()
        assert data['total'] == n and len(data['cases']) == n
        assert 'SYN-other-tenant' not in json.dumps(data)
        if n == 0:
            assert data['empty_message'] == 'No case yet — nothing has run.'
        else:
            assert data['empty_message'] is None
            assert all(item['label'] == STATUS_LABELS[item['status']][0] for item in data['cases'])
        assert feed.requests == ['/cases']


@pytest.mark.parametrize('payload', [None,{}, {'cases':[],'total':2}, {'cases':[],'has_more':True}, {'cases':[],'next_cursor':'SYN-next'}, {'cases':[{'patient_ref':42}]}, {'cases':[{'patient_ref':'Patient/SYN-bad'}]}])
def test_no_false_empty_when_bad_response(payload):
    with rig() as (app,c,store,feed):
        obj,auth = register(c)
        feed.body = payload
        # Malformed case for a different subject can be safely discarded, but
        # malformed own cases must fail, not look empty.
        if payload == {'cases':[{'patient_ref':'Patient/SYN-bad'}]}:
            feed.body = {'cases':[{'patient_ref':obj['patient_ref']}]} 
        assert c.get('/status',headers=auth).status_code == 503


def test_outage_duplicate_case_and_naive_dates():
    with rig() as (app,c,store,feed):
        obj,auth = register(c)
        feed.status = 503
        assert c.get('/status',headers=auth).status_code == 503
        feed.status = 200
        row = case(obj['patient_ref'])
        feed.body = [row,row]
        assert c.get('/status',headers=auth).status_code == 503
        row['created_ts'] = '2026-11-03T00:00:00'
        feed.body = [row]
        assert c.get('/status',headers=auth).status_code == 503


def test_registration_resume_does_not_duplicate_patient():
    with rig() as (app,c,store,feed):
        store.fail_invite = True
        body={'name':'SYN-retry','email':'SYN-retry@example.invalid','preferred_contact':'portal'}
        auth={'Authorization':'Bearer '+ADMISSION}
        assert c.post('/register',headers=auth,json=body).status_code == 503
        assert len(store.patients) == 1
        store.fail_invite = False
        assert c.post('/register',headers=auth,json=body).status_code == 201
        assert len(store.patients) == 1
        assert app.state.chain.verify()[1] > 0


def test_interview_missing_route_is_honest(monkeypatch):
    # ERRATA-2 §3 (LEAD-INTEGRATION): the interview owner published its deep link, so the old
    # "route unpublished -> 503" no longer applies. The honesty invariant is unchanged: with no
    # recorded permission (rig subject never signed) no case, session or link is fabricated.
    monkeypatch.delenv('INTERVIEW_UI_PATH',raising=False)
    with rig() as (app,c,store,feed):
        _,auth=register(c)
        # Exercise missing consent deterministically without contacting a live ledger.
        import httpx
        reads = []
        def empty_ledger(self, url, **kwargs):
            assert url == 'http://127.0.0.1:18910/consent'
            assert kwargs['params']['subject_ref'].startswith('Patient/')
            reads.append(url)
            return httpx.Response(200, json=[])
        monkeypatch.setattr(httpx.Client, 'get', empty_ledger)
        result=c.post('/start-interview',headers=auth,json={})
        assert len(reads) == 1
        assert result.status_code == 409
        assert 'interview_url' not in result.json()
        assert ('No case was opened' in result.json()['detail'] or 'No interview has started' in result.json()['detail']
                or 'Nothing was opened' in result.json()['detail'])


def test_security_headers_csrf_body_bound():
    with rig() as (app,c,store,feed):
        _,auth=register(c)
        response=c.get('/')
        assert response.status_code == 200
        assert "connect-src 'self'" in response.headers['content-security-policy']
        assert response.headers['referrer-policy'] == 'no-referrer'
        assert c.post('/profile',headers={**auth,'Origin':'https://external.invalid'},json={'gender':'other'}).status_code == 403
        assert c.post('/profile',headers=auth,content='gender=other').status_code == 415
        assert c.post('/profile',headers=auth,json={'data':'x'*9000}).status_code == 413
        assert c.get('/',headers={'Host':'external.invalid'}).status_code == 400


def test_chain_serialization_concurrency_and_tamper():
    with rig() as (app,c,store,feed):
        chain=app.state.chain
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda i: chain.log('SYN-audit','test',{'i':i}),range(40)))
        head,count=chain.verify()
        assert count == 40 and len(head)==64
        lines=chain.path.read_text().splitlines()
        assert json.loads(lines[0])['prev']==GENESIS
        row=json.loads(lines[10]);row['payload']['i']=999;lines[10]=json.dumps(row)
        with pytest.raises(ValueError): verify_lines(lines)


def test_real_mode_registration_identity_and_guards():
    # ANKLE-GATE round 4: subject_mode=real builds the ERRATA-2 §2 real identity (no SYN
    # identifier, REAL- door handle), refuses door-side case provisioning, and leaves the
    # synthetic default (absent subject_mode) byte-identical.
    with rig() as (app, c, store, feed):
        auth = {'Authorization': 'Bearer ' + ADMISSION}
        bad = c.post('/register', headers=auth, json={'name': 'Real Fixture Person',
                                                      'email': 'real-fixture@example.invalid',
                                                      'preferred_contact': 'email',
                                                      'subject_mode': 'banana'})
        assert bad.status_code == 422
        r = c.post('/register', headers=auth, json={'name': 'Real Fixture Person',
                                                    'email': 'Real-Fixture@Example.Invalid',
                                                    'preferred_contact': 'email',
                                                    'subject_mode': 'real'})
        assert r.status_code == 201, r.text
        o = r.json()
        assert o['subject_id'].startswith('REAL-')
        assert o['subject_mode'] == 'real'
        p = store.patient(o['patient_ref'])
        assert not any(x.get('system') == 'urn:balm:synthetic-subject'
                       for x in p.get('identifier', [])), 'real Patient must carry NO synthetic identifier'
        assert p['name'][0]['text'] == 'Real Fixture Person'
        sauth = {'Authorization': 'Bearer ' + o['door_token']}
        me = c.get('/me', headers=sauth).json()
        assert me['subject_mode'] == 'real' and me['synthetic_only'] is False
        case = c.post('/case', headers=sauth, json={})
        assert case.status_code == 409 and 'operator' in case.json()['detail']
        iv = c.post('/start-interview', headers=sauth, json={})
        assert iv.status_code == 409 and 'No case was opened' in iv.json()['detail']
        # synthetic default unchanged: SYN fixture rules still enforced when subject_mode absent
        syn = c.post('/register', headers=auth, json={'name': 'Non-synthetic',
                                                      'email': 'x@example.invalid',
                                                      'preferred_contact': 'email'})
        assert syn.status_code == 422
        ok_syn = c.post('/register', headers=auth, json={'name': 'SYN-Still-Works',
                                                         'email': 'SYN-still@example.invalid',
                                                         'preferred_contact': 'portal'})
        assert ok_syn.status_code == 201
        assert ok_syn.json()['subject_id'].startswith('SYN-')
        assert ok_syn.json()['subject_mode'] == 'synthetic'
        # real-mode pattern rules: bad email for real -> 422
        badreal = c.post('/register', headers=auth, json={'name': 'Real Fixture Two',
                                                          'email': 'not-an-email',
                                                          'preferred_contact': 'email',
                                                          'subject_mode': 'real'})
        assert badreal.status_code == 422


def test_real_mode_mislabel_guards():
    # ANKLE-GATE2 amendment: SYN- markers are the synthetic lane's grammar. A real-subject
    # registration that carries them is a mislabel of the one record that must be truthful.
    with rig() as (app, c, store, feed):
        auth = {'Authorization': 'Bearer ' + ADMISSION}
        mis_name = c.post('/register', headers=auth, json={'name': 'SYN-Not-A-Fixture',
                                                           'email': 'real-fixture-x@example.invalid',
                                                           'preferred_contact': 'email',
                                                           'subject_mode': 'real'})
        assert mis_name.status_code == 422, mis_name.text
        mis_email = c.post('/register', headers=auth, json={'name': 'Real Fixture Three',
                                                            'email': 'syn-fixture@example.invalid',
                                                            'preferred_contact': 'email',
                                                            'subject_mode': 'real'})
        assert mis_email.status_code == 422, mis_email.text
        # and the clean real fixture still passes on the same build
        ok = c.post('/register', headers=auth, json={'name': 'Real Fixture Three',
                                                     'email': 'real-fixture-3@example.invalid',
                                                     'preferred_contact': 'email',
                                                     'subject_mode': 'real'})
        assert ok.status_code == 201 and ok.json()['subject_id'].startswith('REAL-')
        # real Patient identity is a UUID (ERRATA-2 §2), with the door email identifier only
        pid = ok.json()['patient_ref'].split('/', 1)[1]
        import re as _re
        assert _re.fullmatch(r'[0-9a-f-]{36}', pid), pid
        p = store.patient(ok.json()['patient_ref'])
        assert not any(x.get('system') == 'urn:balm:synthetic-subject' for x in p.get('identifier', []))
        assert any(x.get('system') == 'urn:balm:door:email' for x in p.get('identifier', []))
