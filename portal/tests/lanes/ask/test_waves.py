"""Synthetic native-API acceptance of the cross-card desk and Cortex."""
import json
import pytest
from balm.core import consent, audit, db, ai
from balm.core.web import RequestContext, User
from balm.lanes.ask import routes
from ask_synth import seed, data, script

BASE='/api/ask/'

def post(c,path,code=200,**body):
    r=c.post(BASE+path,json=body)
    assert r.status_code==code,(r.status_code,r.text[:240]);return r.json().get('data')

def toggle(c,scope,v):
    uid=c.user['id'];consent.set_consent(uid,scope,v,actor_id=uid)

def test_desk_api_owner_rev_export_and_erasure(harness,member,other,monkeypatch):
    from balm.lanes.ask import desk
    def handler(rc,body,records,space):
        if body['op']=='save':space['note']=body['note']
        return {'note':space.get('note',''),'count':len(records)}
    monkeypatch.setitem(desk.HANDLERS,'roundtable',handler)
    path='desk/roundtable';seed(member)
    assert harness.client.post(BASE+path,json={'op':'view'}).status_code in (401,403)
    a=post(member,path,op='view');b=post(other,path,op='view');assert a['count']>0 and b['count']==0
    assert a['rev']!=b['rev']
    post(other,path,409,op='save',rev=a['rev'],note='stale')
    saved=post(member,path,op='save',rev=a['rev'],note='Amber Canary');assert saved['rev']!=a['rev']
    assert post(member,path,op='view')['note']=='Amber Canary'
    assert not post(other,path,op='view')['note']
    post(member,path,409,op='save',rev=a['rev'],note='Other')
    post(member,'desk/unknown',404,op='view')
    uid=member.user['id'];con=db.get_db();row=con.execute('SELECT body_enc FROM ask_desk WHERE user_id=?',(uid,)).fetchone()
    assert row is not None and b'Amber Canary' not in row[0]
    assert 'Amber Canary' not in str(audit.for_subject(uid))
    rc=RequestContext(None,settings=harness.settings,app=harness.app,user=User(uid,'demo@example.test','Sample','member'))
    assert b'Amber Canary' in routes.account_export(rc)['workspace.txt']
    assert not harness.fake_ai.calls
    toggle(member,'swarm',False);post(member,path,409,op='view');toggle(member,'swarm',True)
    post(member,path,409,op='save',rev=saved['rev'],note='stale')
    fresh=post(member,path,op='view');post(member,path,op='clear_workspace',rev=fresh['rev'])
    assert 'workspace.txt' not in routes.account_export(rc)
    assert routes.LANE.on_user_delete is not None
    routes.LANE.on_user_delete(uid)
    assert not con.execute('SELECT 1 FROM ask_desk WHERE user_id=?',(uid,)).fetchone()


def test_cortex_guard_scope_private_audit(harness,member,other,monkeypatch):
    seed(member);calls=[]
    def score(q,docs,*,purpose,user_id):
        calls.append((q,docs,purpose,user_id));return [0.99 if 'eye examination' in d else 0.01 for d in docs]
    monkeypatch.setattr(harness.fake_ai,'rerank',score,raising=False)
    query='Where was my eyesight assessed?'
    results=post(member,'cortex',q=query,card='visit')
    assert results['mode']=='hybrid' and 'eye examination' in results['sources'][0]['excerpt']
    assert all(s['card']=='visit' and s['href'].startswith('/app/visit') for s in results['sources'])
    assert all('Metformin' not in str(docs) for q,docs,_,uid in calls)
    assert len(calls)==1 and calls[0][-1]==member.user['id']
    assert not post(other,'cortex',q=query)['sources'] and len(calls)==1
    post(member,'cortex',400,q=query,card='secret')
    assert query not in str(audit.for_subject(member.user['id']))
    assert not data(member.get('/api/ask/threads'))['threads']
    toggle(member,'ai_processing',False);post(member,'cortex',409,q=query)
    assert post(member,'cortex',q='I have chest pain right now')['emergency']['level']=='now'
    assert len(calls)==1


def test_cortex_keyword_degradation_revoked_result_and_no_reallow(harness,member,monkeypatch):
    seed(member)
    def down(*a,**kw):raise ai.AIUnavailable('not available')
    monkeypatch.setattr(harness.fake_ai,'rerank',down,raising=False)
    out=post(member,'cortex',q='Glucose',card='labs')
    assert out['mode']=='keyword' and out['sources'] and all(s['card']=='labs' for s in out['sources'])
    def revoke(q,docs,**kw):
        toggle(member,'swarm',False);toggle(member,'swarm',True);return [.9]*len(docs)
    monkeypatch.setattr(harness.fake_ai,'rerank',revoke)
    post(member,'cortex',409,q='What did my ankle MRI say?')
    assert not data(member.get('/api/ask/threads'))['threads']


def test_explicit_cortex_uses_ask_guard_and_preserves_default(harness,member,monkeypatch):
    seed(member);calls=[]
    def rank(q,docs,**kw):
        calls.append(q);return [.998 if 'eye examination' in t else .01 for t in docs]
    monkeypatch.setattr(harness.fake_ai,'rerank',rank,raising=False)
    script(harness,[('Routine eye examination.', ['S1']),('Glucose was 9999 mg/dL.', ['S1'])])
    out=post(member,'questions',question='Where was my eyesight assessed?',cortex=True)['turn']
    assert out['retrieval_mode']=='hybrid' and len(calls)==1
    assert out['sources'] and 'eye examination' in out['sources'][0]['excerpt'] and '9999' not in out['text']
    script(harness,[]);post(member,'questions',question='Glucose');assert len(calls)==1
    post(member,'questions',400,question='Glucose',cortex='yes')
    post(member,'questions',question='I have chest pain right now',cortex=True);assert len(calls)==1


def test_cortex_answer_never_publishes_stale_turn(harness,member,monkeypatch):
    ids=seed(member);script(harness,[('Routine eye examination.', ['S1'])]);original=harness.fake_ai.chat
    def mutate(*args,**kw):
        reply=original(*args,**kw)
        data(member.delete('/api/visit/visits/'+ids['visit3']))
        return reply
    monkeypatch.setattr(harness.fake_ai,'chat',mutate)
    post(member,'questions',409,question='eye examination',cortex=True)
    assert not data(member.get('/api/ask/threads'))['threads']


def test_meeting_clip_is_local_consent_bound_and_never_retained(harness,member,monkeypatch):
    from balm.core import onboard_voice as voice
    import base64, wave, io
    f=io.BytesIO()
    with wave.open(f, 'wb') as wf:
        wf.setframerate(16000);wf.setsampwidth(2);wf.setnchannels(1);wf.writeframes(bytes(32000))
    payload=dict(audio_b64=base64.b64encode(f.getvalue()).decode(),sample_rate=16000,retain_audio=False,participants_agree=True)
    called=[]
    def asr(cfg, wav, rate):
        assert cfg.asr_base=='http://127.0.0.1:1' and not cfg.retain_allowed
        called.append(rate)
        return voice.AsrResult('ok','Fictional archipelago')
    monkeypatch.setattr(voice,'transcribe',asr)
    for k,v in [('retain_audio',True),('participants_agree',False),('participants_agree',1)]:
        post(member,'visit-clip',400,**dict(payload,**{k:v}))
    monkeypatch.setattr(voice,'voice_config',lambda s: voice.VoiceConfig('https://external.invalid','',False))
    post(member,'visit-clip',503,**payload);assert not called
    monkeypatch.setattr(voice,'voice_config',lambda s: voice.VoiceConfig('http://127.0.0.1:1','',True))
    assert post(member,'visit-clip',**payload)==dict(text='Fictional archipelago',outcome='ok',kept=False)
    assert 'Fictional archipelago' not in str(audit.for_subject(member.user['id']))
    assert called==[16000] and not db.get_db().execute('SELECT 1 FROM ask_desk').fetchone()
    def withdraw(*args):
        toggle(member,'ai_processing',False);toggle(member,'ai_processing',True)
        return voice.AsrResult('ok','Do not deliver')
    monkeypatch.setattr(voice,'transcribe',withdraw);post(member,'visit-clip',409,**payload)
