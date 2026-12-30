"""Real casestore write/read proof. No tokens or full response bodies are logged."""
import json
import os
import secrets
from pathlib import Path
import httpx
from medplum import Medplum, SYN_SYSTEM
from audit import Chain
from app import ROOT


def test_live_registration_and_profile_readback():
    m=Medplum()
    suffix=secrets.token_hex(6)
    admission=os.environ['DOOR_TOKEN']
    fields={'name':'SYN-Door-'+suffix,'email':'SYN-door-'+suffix+'@example.invalid','preferred_contact':'portal'}
    with httpx.Client(base_url='http://127.0.0.1:18913',trust_env=False,timeout=60) as c:
        assert c.get('/health').json()['service']=='spine-door'
        assert c.get('/me').status_code==401
        r=c.post('/register',headers={'Authorization':'Bearer '+admission},json=fields)
        assert r.status_code==201, f'registration HTTP {r.status_code}; inspect redacted audit events, not token bodies'
        obj=r.json()
        auth={'Authorization':'Bearer '+obj['door_token']}
        patient=m.patient(obj['patient_ref'])
        assert patient['resourceType']=='Patient'
        assert any(x.get('value')==obj['subject_id'] and x.get('system')==SYN_SYSTEM for x in patient['identifier'])
        assert patient['name'][0]['text']==fields['name']
        # Genuine persisted Medplum User, not a row in the door's database.
        user=m.read_user(obj['user_ref'])
        assert user['resourceType']=='User' and 'User/'+user['id']==obj['user_ref']
        assert user['firstName']==fields['name'] and user['email']==fields['email'].lower()
        profile={'birth_date':'1991-02-03','gender':'other','language':'en'}
        updated=c.post('/profile',headers=auth,json=profile)
        assert updated.status_code==200
        stored=m.patient(obj['patient_ref'])
        assert stored['birthDate']==profile['birth_date'] and stored['gender']==profile['gender']
        assert stored['communication'][0]['language']['coding'][0]['code']=='en'
        assert stored['meta']['versionId']!=patient['meta']['versionId']
        assert c.get('/me',headers=auth).json()['profile']==profile
        status_reply=c.get('/status',headers=auth)
        assert status_reply.status_code in (200,503)
        if status_reply.status_code==503:
            assert 'No progress has been assumed' in status_reply.json()['detail']
        else:
            assert status_reply.json()['available'] is True
            assert status_reply.json()['total']==len(status_reply.json()['cases'])
        interview_reply=c.post('/start-interview',headers=auth,json={})
        # ERRATA-2 §3 (post-integration behavior): with no consent on file the honest answer is
        # 409 (no case -> no interview), not a fabricated 503 "service down". 200 = live session.
        assert interview_reply.status_code in (200,409,503), interview_reply.status_code
        if interview_reply.status_code==503:
            assert 'No interview has started' in interview_reply.json()['detail']
        elif interview_reply.status_code==409:
            detail=interview_reply.json()['detail']
            assert ('No case was opened' in detail or 'No interview has started' in detail
                    or 'Nothing was opened' in detail), detail
        else:
            from urllib.parse import urlsplit
            assert urlsplit(interview_reply.json()['interview_url']).port==18914
            assert interview_reply.json()['started'] is False
        _,count=Chain(ROOT/'chain'/'chain.jsonl').verify()
        assert count>=6
        proof={'synthetic_only':True,'patient_ref':obj['patient_ref'],'user_ref':obj['user_ref'],
            'subject_id':obj['subject_id'],'patient_readback':True,'user_readback':True,
            'profile_readback':True,'version_changed':True,'chain_entries':count,
            'live_status_http':status_reply.status_code,'live_interview_handoff_http':interview_reply.status_code}
        (ROOT/'logs'/'live-proof.json').write_text(json.dumps(proof,indent=2)+'\n')
        os.chmod(ROOT/'logs'/'live-proof.json',0o600)
        assert c.post('/logout',headers=auth,json={}).status_code==200
        assert c.get('/me',headers=auth).status_code==401
        print('LIVE PROOF:',json.dumps(proof,sort_keys=True))


def test_live_real_mode_registration():
    """ANKLE-GATE round 4 live leg: subject_mode=real against the real door + real Medplum.
    Fixture data only (no real person): proves the real identity is the Medplum Patient UUID
    with NO synthetic identifier, the user links to that Patient, and the door refuses to
    provision a runtime case for a real subject (operator provisions it locally)."""
    import re as _re
    m=Medplum()
    suffix=secrets.token_hex(6)
    admission=os.environ['DOOR_TOKEN']
    fields={'name':'Real Fixture '+suffix,'email':'real-fixture-'+suffix+'@example.invalid',
            'preferred_contact':'email','subject_mode':'real'}
    with httpx.Client(base_url='http://127.0.0.1:18913',trust_env=False,timeout=60) as c:
        r=c.post('/register',headers={'Authorization':'Bearer '+admission},json=fields)
        assert r.status_code==201, f'real registration HTTP {r.status_code}: {r.text[:200]}'
        o=r.json()
        assert o['subject_mode']=='real' and o['subject_id'].startswith('REAL-')
        auth={'Authorization':'Bearer '+o['door_token']}
        pid=o['patient_ref'].split('/',1)[1]
        assert _re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',pid), \
            f'real identity must be the Medplum Patient UUID, got {pid}'
        patient=m.patient(o['patient_ref'])
        assert patient['resourceType']=='Patient'
        assert not any(x.get('system')==SYN_SYSTEM for x in patient.get('identifier',[])), \
            'real Patient must carry NO synthetic identifier'
        assert patient['name'][0]['text']==fields['name']
        user=m.read_user(o['user_ref'])
        assert user['resourceType']=='User' and 'User/'+user['id']==o['user_ref']
        me=c.get('/me',headers=auth).json()
        assert me['subject_mode']=='real' and me['synthetic_only'] is False
        case=c.post('/case',headers=auth,json={})
        assert case.status_code==409 and 'operator' in case.json()['detail']
        consent_url=o.get('consent_url') or ''
        if consent_url:
            assert 'm=real' in consent_url, f'real consent link must carry m=real: {consent_url[:80]}'
        proof={'subject_mode':'real','patient_ref':o['patient_ref'],'user_ref':o['user_ref'],
               'subject_id':o['subject_id'],'uuid_identity':True,'no_synthetic_identifier':True,
               'user_readback':True,'door_case_refused':case.status_code,
               'consent_link_m_real':('m=real' in consent_url) if consent_url else None}
        (ROOT/'logs'/'live-proof-real.json').write_text(json.dumps(proof,indent=2)+'\n')
        os.chmod(ROOT/'logs'/'live-proof-real.json',0o600)
        assert c.post('/logout',headers=auth,json={}).status_code==200
        print('LIVE REAL-MODE PROOF:',json.dumps(proof,sort_keys=True))
