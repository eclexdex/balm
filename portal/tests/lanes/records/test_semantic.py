"""Account-local retrieval behavior with deterministic, non-semantic vector fixtures."""
from __future__ import annotations
import json
import pytest
from balm.core import ai, audit, db, consent
from balm.lanes.records import LANE

BASE='/api/records/atlas'
SEM=BASE+'/semantic'

def state(c):return c.get(BASE).json()['data']
def change(c,op,**kw):
    r=c.post(BASE,json=dict(op=op,rev=state(c)['rev'],**kw));assert r.status_code==200
    return r.json()['data']['id']

def add(c,title,note=''):
    return change(c,'new',patch=dict(title=title,note=note))

def run(c,op,code=200,rev=None,**kw):
    r=c.post(SEM,json=dict(op=op,rev=state(c)['rev'] if rev is None else rev,**kw))
    assert r.status_code==code,(r.status_code,r.text[:125]);return r.json().get('data')

def count(c):
    return db.get_db().execute('SELECT COUNT(*) FROM records_atlas_vectors WHERE user_id=?',(c.user['id'],)).fetchone()[0]

class Engines:
    def __init__(self):self.calls=[];self.after=None;self.fail=''
    def semantic_embed(self,texts,*,purpose,user_id):
        self.calls.append((purpose,user_id,texts))
        if self.fail==purpose:raise ai.AIUnavailable('synthetic unavailable')
        if self.after:self.after(purpose)
        def vec(t):
            import hashlib
            v=[0.0]*3072;v[0]=1;v[1]=0.1 if 'chart' in t or 'ocean' in t else 1;v[2500]=0.5
            v[2700]=int(hashlib.sha256(t.encode()).hexdigest()[:6],16)*1e-10
            return v
        return [vec(t) for t in texts]
    def rerank(self,query,documents,*,purpose,user_id):
        self.calls.append((purpose,user_id,documents))
        if self.fail==purpose:raise ai.AIUnavailable('synthetic unavailable')
        if self.after:self.after(purpose)
        return [.99 if 'nautical' in s.lower() else .02 for s in documents]

@pytest.fixture
def worker(harness):
    h=Engines();harness.app.state.ai=h;return h


def test_isolated_build_rank_filter_and_reuse(member,other,worker):
    a=add(member,'Sailing','nautical chart');b=add(member,'Tools','garden trowel');foreign=add(other,'Never send this')
    assert run(member,'status')['indexed']==0 and worker.calls==[]
    out=run(member,'index');assert out['indexed']==2 and out['pending']==0
    assert count(member)==2 and count(other)==0 and 'Never send' not in str(worker.calls)
    n=len(worker.calls);run(member,'index');assert len(worker.calls)==n
    data=run(member,'search',q='ocean navigation');assert data['mode']=='reranked' and data['hits'][0]['id']==a
    assert 'embedding' not in json.dumps(data) and 'nautical' not in json.dumps(data)
    assert run(member,'search',q='ocean',ids=[b])['hits'][0]['id']==b
    assert run(member,'related',seed=b)['hits'][0]['id']==a
    assert run(other,'search',q='ocean')['hits']==[]
    run(other,'related',seed=a,code=404);run(member,'index',ids=[foreign],code=404)
    assert 'ocean' not in str([r['meta'] for r in audit.for_subject(member.user['id'])])
    change(member,'save',id=a,patch={'note':'Different words'});assert count(member)==1
    assert run(member,'status')['pending']==1
    change(member,'remove',id=b);assert count(member)==0

@pytest.mark.parametrize('scope',['store','ai_processing'])
def test_withdraw_reallow_purges_without_affecting_other(scope,member,other,worker):
    add(member,'Personal chart');add(other,'Isolated document')
    for c in [member,other]:run(c,'index')
    uid=member.user['id'];rev=state(member)['rev'];n=len(worker.calls)
    consent.set_consent(uid,scope,False,actor_id=uid)
    assert count(member)==0 and count(other)==1
    for op in ('index','status','search','related'):
        run(member,op,409,rev=rev,q='chart')
    assert len(worker.calls)==n
    consent.set_consent(uid,scope,True,actor_id=uid)
    assert run(member,'status')['indexed']==0
    run(member,'index');assert count(member)==1
    assert run(member,'clear')['mode']=='cleared' and count(member)==0 and count(other)==1
    LANE.on_user_delete(other.user['id']);assert count(other)==0


@pytest.mark.parametrize('purpose',['atlas.index','atlas.verify','atlas.query','atlas.rerank'])
def test_withdrawal_between_call_and_publish(member,worker,purpose):
    add(member,'Port chart');add(member,'Museum exhibit')
    if purpose in ('atlas.query','atlas.rerank'):run(member,'index')
    uid=member.user['id']
    def revoke(phase):
        if purpose==phase:consent.set_consent(uid,'ai_processing',False,actor_id=uid)
    worker.after=revoke
    run(member,'search' if purpose in ('atlas.query','atlas.rerank') else 'index',409,q='ocean')
    assert count(member)==0 and worker.calls[-1][0]==purpose


def test_reallow_during_same_operation_does_not_restore_pending_dispatch(member,worker):
    add(member,'Archive');uid=member.user['id']
    def reset(purpose):
        for v in (False,True):consent.set_consent(uid,'ai_processing',v,actor_id=uid)
    worker.after=reset
    run(member,'index',409);assert not count(member) and len(worker.calls)==1


def test_stale_editor_and_filtered_fallback(member,worker):
    a=add(member,'Ocean chart');b=add(member,'Ocean compass');c=add(member,'Grocery list')
    run(member,'index');worker.fail='atlas.rerank'
    r=run(member,'search',q='ocean',ids=[a,c]);assert r['mode']=='cosine' and r['hits'][0]['id']==a
    assert 'compass' not in str(worker.calls[-1])
    worker.fail='atlas.query';r=run(member,'search',q='ocean',ids=[b,c]);assert r['mode']=='keyword' and [v['id'] for v in r['hits']]==[b]
    worker.fail='';old=state(member)['rev']
    def stale(phase):
        if phase=='atlas.rerank':change(member,'remove',id=a)
    worker.after=stale
    run(member,'search',409,q='ocean');assert count(member)==2
    run(member,'search',409,q='ocean',rev=old)


def test_failed_verification_never_publishes(member,worker):
    add(member,'Harbour');original=worker.semantic_embed
    def flip(texts,*,purpose,user_id):
        out=original(texts,purpose=purpose,user_id=user_id)
        if purpose=='atlas.verify':out[0][0]=-1
        return out
    worker.semantic_embed=flip
    assert run(member,'index')['mode']=='unavailable';assert not count(member)


def test_authenticated_storage_and_account_swap(member,other,worker):
    for c in (member,other):add(c,'Private nautical chart');run(c,'index')
    con=db.get_db();a,b=con.execute('SELECT user_id,prefix_enc,full_enc FROM records_atlas_vectors').fetchall()
    assert a[1]!=b[1] and a[2]!=b[2] and b'nautical' not in a[1]+a[2]
    with db.tx(con):con.execute('UPDATE records_atlas_vectors SET prefix_enc=?,full_enc=? WHERE user_id=?',(b[1],b[2],a[0]))
    selected=member if member.user['id']==a[0] else other
    assert run(selected,'status')['pending']==1


def test_stored_text_refresh_and_doc_delete(member,worker):
    import time
    path='/api/records/documents'
    added=member.upload(path,files=[('file',('sample.txt',b'A nautical chart of the northern passage, synthetic.', 'text/plain'))]);assert added.status_code==200
    item=added.json()['data'][0]['document']['id']
    until=time.monotonic()+15
    while time.monotonic()<until:
        if member.get(path+'/'+item).json()['data']['document']['read_state']=='text_read':break
        time.sleep(.05)
    out=run(member,'index');assert out['indexed']==1 and 'northern passage' in str(worker.calls[0])
    assert run(member,'search',q='ocean')['hits'][0]['source']=='document'
    assert member.delete(path+'/'+item).status_code==200 and not count(member)


def test_multi_batch_and_truncation(member,worker):
    for i in range(18):add(member,'Map '+str(i),'Gulls and sea '+str(i))
    original=worker.semantic_embed
    def distinct(texts,*,purpose,user_id):
        import hashlib
        out=original(texts,purpose=purpose,user_id=user_id)
        for t,v in zip(texts,out):v[5+int(hashlib.sha256(t.encode()).hexdigest()[:8],16)%3000]=.9
        return out
    worker.semantic_embed=distinct
    assert run(member,'index')['pending']==2 and run(member,'index')['pending']==0
    data=run(member,'search',q='coast');assert len(data['hits'])==8 and len(worker.calls[-1][-1])==12

def test_low_signal_rerank_cannot_overturn_a_large_vector_lead(member,worker):
    a=add(member,'ocean chart');b=add(member,'Concert programme')
    assert run(member,'index')['indexed']==2
    def scorer(q,docs,**kw):return [.00276 if 'chart' in s else .00422 for s in docs]
    worker.rerank=scorer
    assert run(member,'search',q='ocean')['hits'][0]['id']==a
    worker.rerank=lambda q,docs,**kw: [0 if 'chart' in s else .99 for s in docs]
    assert run(member,'search',q='ocean')['hits'][0]['id']==b


def test_distinct_sources_returning_identical_vectors_abort_index(member,worker):
    add(member,'Polar ice');add(member,'City lights')
    worker.semantic_embed=lambda texts,**kw:[[1.0]+[0.0]*3071 for _ in texts]
    assert run(member,'index')['mode']=='unavailable' and count(member)==0


def test_duplicate_input_reuses_encoding_without_merging_documents(member,worker):
    add(member,'Ocean');add(member,'Ocean')
    assert run(member,'index')['indexed']==2 and len(worker.calls[0][-1])==1


def test_document_change_after_shortlist_stops_egress(member,worker):
    add(member,'Ocean chart');new=add(member,'Tickets');run(member,'index')
    def remove(phase):
        if phase=='atlas.query':change(member,'remove',id=new)
    worker.after=remove;run(member,'search',409,q='ocean');assert worker.calls[-1][0]=='atlas.query'


@pytest.mark.parametrize('boundary', ['atlas.index', 'atlas.query', 'atlas.rerank'])
def test_lost_key_binding_stops_dispatch_and_publication(member,worker,boundary):
    add(member,'Ocean chart');add(member,'Compass')
    indexing=boundary=='atlas.index'
    if not indexing:run(member,'index')
    con=db.get_db();uid=member.user['id']
    original=con.execute('SELECT wrapped FROM user_keys WHERE user_id=?',(uid,)).fetchone()[0]
    def invalidate(phase):
        if phase==boundary:
            with db.tx(con):
                con.execute('UPDATE user_keys SET wrapped=zeroblob(length(wrapped)) WHERE user_id=?',(uid,))
    worker.after=invalidate
    try:
        run(member,'index' if indexing else 'search',409,q='navigation')
        assert worker.calls[-1][0]==boundary
        if indexing:assert count(member)==0
    finally:
        with db.tx(con):con.execute('UPDATE user_keys SET wrapped=? WHERE user_id=?',(original,uid))
