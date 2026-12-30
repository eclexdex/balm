"""Composed synthetic acceptance across real routed cards, not lane stand-ins."""
from ask_synth import seed, data
from balm.core import audit, db
from balm.lanes.ask import rewind


def send(c, route, code=200, **body):
    r = c.post('/api/ask/' + route, json=body)
    assert r.status_code == code, (r.status_code, r.text[:180])
    return r.json().get('data')


def test_rewind_revision_roundtrip(member, other):
    seed(member)
    url='desk/rewind'
    first=send(member,url,op='view')
    result=send(member,url,op='capture',rev=first['rev'])
    assert result['snapshot_id']
    send(member,url,409,op='capture',rev=first['rev'])
    again=send(member,url,op='capture',rev=result['rev'])
    assert again['unchanged']
    assert not send(other,url,op='view')['snapshots']
    query=send(member,url,op='ask',q='examination',rev=again['rev'],as_of=rewind._utc_now().date().isoformat())
    assert query['sources'] and 'eye examination' in query['sources'][0]['excerpt']
    send(member,url,op='delete',rev=again['rev'],snapshot_id=result['snapshot_id'])
    assert not send(member,url,op='view')['snapshots']


def test_rewind_never_uses_newer_text_for_historical_match():
    from types import SimpleNamespace
    from balm.lanes.ask.corpus import Record
    rc=SimpleNamespace(user=SimpleNamespace(id='synthetic'))
    space={}
    before=Record('visit:visit:x','visit','Visit','Office','2024-02-02','original language')
    after=Record('visit:visit:x','visit','Visit','Office','2024-02-02','hindsight canary')
    rewind.handle(rc,{'op':'capture'},[before],space)
    q={'op':'ask','q':'hindsight'}
    out=rewind.handle(rc,q,[after],space)
    assert not out['sources'] and out['changed_excluded']==1
    rewind.handle(rc,{'op':'capture','rev':space['rev']},[after],space)
    assert rewind.handle(rc,q,[after],space)['sources']
    restored=rewind.handle(rc,{'op':'capture','rev':space['rev']},[before],space)
    assert not restored['unchanged'] and len(space['snapshots'])==3


def test_atlas_to_cortex_native_account_scope(harness, member, other, monkeypatch):
    url='/api/records/atlas'
    def save(op,**kwargs):
        return data(member.post(url,json=dict(op=op,rev=data(member.get(url))['rev'],**kwargs)))
    item=save('new',patch={'title':'Fictional ledger','note':'my nautical canary'})['id']
    def embed(texts,**kwargs):return [[0.8,0.6]+[0.0]*3070 for _ in texts]
    monkeypatch.setattr(harness.fake_ai,'semantic_embed',embed,raising=False)
    monkeypatch.setattr(harness.fake_ai,'rerank',lambda q,docs,**k:[.98]*len(docs),raising=False)
    assert data(member.post(url+'/semantic',json={'op':'index','rev':data(member.get(url))['rev']}))['mode']=='ready'
    out=send(member,'cortex',q='Where did we go sailing?',card='records')
    assert out['atlas']=='reranked' and out['sources'][0]['kind']=='Personal Atlas note'
    assert out['sources'][0]['ref']=='records:note:'+item and 'nautical' in out['sources'][0]['excerpt']
    assert not send(other,'cortex',q='nautical',card='records')['sources']
    long=send(member,'cortex',q='nautical '+('ordinary words ' * 29),card='records')
    assert long['sources'] and long['atlas']=='reranked'
    assert 'nautical' not in str(audit.for_subject(member.user['id']))


def test_overlay_revision_invalidates_pending_result(harness, member, monkeypatch):
    url='/api/records/atlas'
    def save(op,**kwargs):
        return data(member.post(url,json=dict(op=op,rev=data(member.get(url))['rev'],**kwargs)))
    item=save('new',patch={'title':'Synthetic note','note':'the same search text'})['id']
    def change_during_rank(q,docs,**kw):
        save('save',id=item,patch={'tags':['reclassified']})
        return [.99]*len(docs)
    monkeypatch.setattr(harness.fake_ai,'rerank',change_during_rank,raising=False)
    send(member,'cortex',409,q='search text',card='records')


def test_swarm_scoped_suggestion_uses_original_visit_and_never_runs(member,other):
    ids=seed(member)
    route='/api/swarm/records/suggest'
    body=dict(q='routine eye examination',card='visit')
    offered=data(member.get('/api/swarm/records'))['events']
    out=data(member.post(route,json=body))
    wanted=[str(v['id']) for v in offered if v.get('ref_id')==ids['visit3']]
    assert wanted and out['suggestions'] and out['suggestions'][0]['id'] in wanted
    assert out['suggestions'][0]['ref']=='visit:visit:'+ids['visit3']
    assert not data(other.post(route,json=body))['suggestions']
    assert not db.get_db().execute('SELECT 1 FROM swarm_runs').fetchone()


def test_real_helper_uses_eligible_visit_and_rejects_reallow(monkeypatch):
    from balm.lanes import helper
    from balm.core import consent
    from balm.testing import make_harness
    from ask_synth import LANES
    import json
    h=make_harness(lanes=[*LANES,helper.LANE])
    try:
        member=h.login();uid=member.user['id'];ids=seed(member)
        def chat():
            h.fake_ai.add_script(json.dumps({'reply':'Routine eye examination. [S1]'}),purpose='helper.chat')
            return data(member.post('/api/helper/chat',json={'messages':[{'role':'user','content':'Where was my routine eye examination?'}],'card':'visit','cortex':True}))
        ok=chat()
        assert ok['cortex']['attached'] and any(s.get('ref')=='visit:visit:'+ids['visit3'] for s in ok['sources'])
        orig=h.fake_ai.chat
        def changed(*a,**kw):
            reply=orig(*a,**kw)
            for val in [False,True]: consent.set_consent(uid,'swarm',val,actor_id=uid)
            return reply
        monkeypatch.setattr(h.fake_ai,'chat',changed)
        aborted=chat()
        assert not aborted['saved'] and not aborted['sources'] and aborted['cortex']['status']=='revoked'
        assert 'examination' not in aborted['reply'].lower()
    finally:h.close()


def test_reconcile_native_export_and_stale_write(member,other):
    for value in ('rash','hives'):
        data(member.post('/api/records/items',json={'kind':'allergy','display':'Fictional allergen','status':'active','value':{'reaction':value},'source':'manual'}))
    url='desk/reconcile'
    view=send(member,url,op='view')
    assert view['conflicts'],view['counts']
    assert not send(other,url,op='view')['conflicts']
    pair=view['conflicts'][0]
    payload=dict(rev=view['rev'],conflict_id=pair['id'],hashes=[s['hash'] for s in pair['sources']])
    assert send(member,url,op='question',**payload)['question']
    assert send(member,url,op='clarify',note='Private note',**payload)['saved']
    send(member,url,409,op='reopen',**payload)
    assert send(member,url,op='view')['conflicts'][0]['status']=='clarified'