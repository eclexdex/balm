"""Native, synthetic review → challenge → separate review. No external providers."""
from __future__ import annotations
import json
import pytest
from balm.core import audit, consent, db
from balm.lanes.swarm.engine import store
from swarmhelpers import run_full, script_rounds, wait_run, READERS


def route(key):
    return '/api/swarm/runs/' + key


def variant(client, key, status=201, **kw):
    r = client.post(route(key) + '/variant', json=kw)
    assert r.status_code == status, (r.status_code,r.text[:180])
    return r.json().get('data')


def test_native_read_set_chronicle_owner_and_hold(harness):
    member, other = harness.login(), harness.login()
    key, detail = run_full(member, harness.fake_ai)
    assert detail['status']=='held'
    journal=detail['chronicle']
    assert journal['version']==1 and journal['events'] and journal['first'] and journal['models']
    nums=[event['seq'] for event in journal['events']]
    assert nums==sorted(set(nums))
    assert len(nums)>=4 and all(type(n) is int for n in nums)
    assert {s['role'] for s in journal['first']} >= {'historian','radiology','labs'}
    for s in journal['first']:
        for i in s['claims']:
            assert detail['claims'][i]['round']=='read' and detail['claims'][i]['agent']==s['role']
    assert {m['model'] for m in journal['models'] if m.get('model')}
    assert 'messages' not in json.dumps(journal) and 'system_prompt' not in json.dumps(journal)
    n=len(harness.fake_ai.calls)
    assert member.get(route(key)).json()['data']['chronicle']==journal
    assert other.get(route(key)).status_code==404
    assert member.get(route(key)+'/export?format=txt').status_code!=200
    assert len(harness.fake_ai.calls)==n
    row=db.get_db().execute('SELECT payload_enc FROM swarm_runs WHERE id=?',(key,)).fetchone()
    assert b'chronicle' not in row[0] and detail['question'].encode() not in row[0]
    assert key not in store.export_json(member.user['id']).decode()
    assert detail['question'] not in str(audit.for_subject(member.user['id']))


@pytest.mark.parametrize('profile',['standard','reason_panel','chat_panel'])
def test_deliberate_fork_runs_once_with_original_unchanged(harness,profile):
    member,other=harness.login(),harness.login()
    key,base=run_full(member,harness.fake_ai)
    ids=[str(r['id']) for r in base['records']]
    assert len(ids)==2 and base['status']=='held'
    opts={'profile':profile,'confirm':True}
    if profile=='standard':opts['exclude_id']=ids[1]
    variant(other,key,404,**opts)
    variant(member,key,400,**dict(opts,confirm=False))
    variant(member,key,400,**dict(opts,profile='remote-provider'))
    n=len(harness.fake_ai.calls)
    chosen=[x for x in READERS if profile!='standard' or x!='labs']
    harness.fake_ai.script.clear()
    script_rounds(harness.fake_ai,ids[0],readers=chosen)
    fork=variant(member,key,**opts)
    rid=fork['run_id']
    assert rid!=key
    d=wait_run(member,rid)
    assert d['status']=='held',(d['status'],d.get('error'))
    assert d['variant']['parent_id']==key and d['variant']['profile']==profile
    assert d['question']==base['question']
    assert [str(r['id']) for r in d['records']]==(ids[:1] if profile=='standard' else ids)
    assert d['chronicle']['events']
    assert member.get(route(key)).json()['data']==base
    assert other.get(route(rid)).status_code==404
    chat=[c for c in harness.fake_ai.calls[n:] if c['method']=='chat']
    assert chat
    if profile!='standard':assert {c['role'] for c in chat}=={profile.split('_')[0]}
    assert len(member.get('/api/swarm/runs').json()['data']['runs'])==2
    assert rid not in store.export_json(member.user['id']).decode()
    assert member.post(route(rid)+'/release',json={}).status_code==200
    assert member.get(route(rid)).json()['data']['status']=='released'
    assert member.get(route(key)).json()['data']['status']=='held'
    assert member.get('/api/swarm/audit').json()['data']['counts'].get('swarm.variant')==1


def test_unavailable_or_revoked_fork_cannot_start_jobs(harness):
    m=harness.login();uid=m.user['id'];key,d=run_full(m,harness.fake_ai)
    opts={'profile':'standard','confirm':True,'exclude_id':str(d['records'][1]['id'])}
    n=len(harness.fake_ai.calls)
    consent.set_consent(uid,'swarm',False,actor_id=uid)
    variant(m,key,409,**opts)
    consent.set_consent(uid,'swarm',True,actor_id=uid)
    assert m.post(route(key)+'/discard',json={}).status_code==200
    assert m.post(route(key)+'/variant',json=opts).status_code in (404,409)
    assert len(harness.fake_ai.calls)==n and len(store.list_runs(uid))==1

def test_reallow_during_plan_invalidates_the_whole_fork(harness,monkeypatch):
    m=harness.login();uid=m.user['id'];key,d=run_full(m,harness.fake_ai)
    original=harness.fake_ai.chat
    called=[]
    def interrupt(*a,**kw):
        called.append(kw['purpose'])
        result=original(*a,**kw)
        if len(called)==1:
            for allowed in (False,True):consent.set_consent(uid,'swarm',allowed,actor_id=uid)
        return result
    harness.fake_ai.script.clear();script_rounds(harness.fake_ai,str(d['records'][0]['id']))
    monkeypatch.setattr(harness.fake_ai,'chat',interrupt)
    created=variant(m,key,confirm=True,profile='reason_panel')
    child=wait_run(m,created['run_id'])
    assert child['status']=='failed' and not child.get('synthesis')
    assert called==['swarm.plan']
    assert m.get(route(key)).json()['data']==d


def test_comparison_rejects_stale_source_and_mixed_controls(harness,monkeypatch):
    from balm.lanes.swarm.engine import run
    m=harness.login();key,d=run_full(m,harness.fake_ai)
    n=len(harness.fake_ai.calls);rid=str(d['records'][0]['id'])
    variant(m,key,400,confirm=True,profile='reason_panel',exclude_id=rid)
    variant(m,key,400,confirm=True,profile='standard',exclude_id='missing')
    variant(m,key,400,confirm=True,profile='reason_panel',model='unapproved')
    old=run.SwarmRunner._content_blocks
    def changed(self,recs):
        blocks=old(self,recs);blocks[rid]+=' Updated.';return blocks
    monkeypatch.setattr(run.SwarmRunner,'_content_blocks',changed)
    variant(m,key,409,confirm=True,profile='reason_panel')
    assert len(harness.fake_ai.calls)==n and len(store.list_runs(m.user['id']))==1

def test_response_loss_retry_is_one_review_and_one_audit_action(harness):
    member=harness.login(); key,base=run_full(member,harness.fake_ai)
    harness.fake_ai.script.clear();script_rounds(harness.fake_ai,str(base['records'][0]['id']))
    payload={'confirm':True,'profile':'chat_panel'}
    child=variant(member,key,**payload)
    d=wait_run(member,child['run_id']);assert d['status']=='held'
    again=variant(member,key,200,**payload)
    assert again['run_id']==child['run_id'] and again['reused']
    assert member.get('/api/swarm/audit').json()['data']['counts']['swarm.variant']==1
    assert len(store.list_runs(member.user['id']))==2
    assert member.post(route(child['run_id'])+'/release',json={}).status_code==200
    exported=json.loads(store.export_json(member.user['id']))['runs']
    assert len(exported)==1 and exported[0]['variant']['parent_id']==key
    assert exported[0]['chronicle']['events']==d['chronicle']['events']
