"""Atlas uses the existing BALM transport, with a serving-row pin on both calls."""
from dataclasses import replace
import json
import httpx
import pytest
from balm.core import ai, audit


@pytest.fixture()
def retrieval(core,monkeypatch):
    from core_conftest import mkuser
    uid=mkuser()
    cfg=replace(core['settings'],env='prod',ai_base='http://127.0.0.1:14000',ai_allowlist=('127.0.0.1:14000',))
    ai.configure(cfg)
    pending=[]; calls=[]
    real=httpx.Client
    def respond(req):
        calls.append(req)
        body,dep=pending.pop(0)
        return httpx.Response(200,json=body,headers={'x-litellm-model-id':dep} if dep else {})
    def client(**kw):
        assert not kw['trust_env'] and not kw['follow_redirects']
        return real(transport=httpx.MockTransport(respond),**kw)
    monkeypatch.setattr(httpx,'Client',client)
    monkeypatch.setattr(ai,'_auth_header',lambda:{'Authorization':'synthetic-only'})
    yield ai.AIClient(cfg),uid,pending,calls
    ai.configure(core['settings'])


def test_retrieval_wire_contract(retrieval):
    client,uid,pending,calls=retrieval
    assert hasattr(client,'semantic_embed') and hasattr(client,'rerank')
    pending.append(({'model':'embedding-model','data':[{'embedding':[v]*3072,'index':i} for i,v in [(1,0.2),(0,0.4)]], 'usage':{'prompt_tokens':21}},ai.RETRIEVAL_IDS['embedding-model']))
    vectors=client.semantic_embed(['one','two'],purpose='atlas.index',user_id=uid)
    assert [v[0] for v in vectors]==[0.4,0.2]
    pending.append(({'results':[{'index':1,'relevance_score':0.97},{'index':0,'relevance_score':0.04}],
                     'meta':{'billed_units':{'total_tokens':38}}},ai.RETRIEVAL_IDS['reranking-model']))
    assert client.rerank('needle',['hay','needle'],purpose='atlas.rerank',user_id=uid)==[0.04,0.97]
    assert [r.url.path for r in calls]==['/v1/embeddings','/v1/rerank']
    for req,model in zip(calls,['embedding-model','reranking-model']):
        payload=json.loads(req.content)
        assert uid not in str(payload) and payload['model']==model and payload['disable_fallbacks'] is True
        assert 'no-store' in req.headers['Cache-Control']
    assert json.loads(calls[1].content)['top_n']==2
    events=[r['meta'] for r in audit.for_subject(uid) if r['action']=='ai.call']
    assert sorted(e['tokens_in'] for e in events)==[21,38] and 'needle' not in str(events)


@pytest.mark.parametrize('bad',['duplicate','missing','wrong_alias','wrong_slot','unidentified','non_numeric','out_of_range','empty'])
def test_rerank_rejects_mismapping(retrieval,bad):
    client,uid,pending,_=retrieval
    rows=[dict(index=i,relevance_score=.4) for i in range(2)]
    dep=ai.RETRIEVAL_IDS['reranking-model'];body={'results':rows}
    if bad=='duplicate':rows[1]['index']=0
    if bad=='missing':rows.pop()
    if bad=='wrong_alias':body['model']='other'
    if bad=='wrong_slot':dep='wrong'
    if bad=='unidentified':dep=None
    if bad=='non_numeric':rows[0]['relevance_score']=True
    if bad=='out_of_range':rows[1]['index']=-1
    if bad=='empty':body={}
    pending.append((body,dep))
    with pytest.raises(ai.AIUnavailable):client.rerank('a',['a','b'],purpose='atlas.rerank',user_id=uid)


@pytest.mark.parametrize('bad',['missing','wrong_slot','duplicate','dim','zero','bool','wrong_alias'])
def test_reject_ambiguous_vectors(retrieval,bad):
    client,uid,pending,_=retrieval
    dep=ai.RETRIEVAL_IDS['embedding-model'];rows=[dict(index=i,embedding=[0.3]*3072) for i in range(2)]
    payload={'model':'embedding-model','data':rows}
    if bad=='missing':rows[0].pop('index')
    if bad=='wrong_slot':dep='other'
    if bad=='duplicate':rows[1]['index']=0
    if bad=='zero':rows[1]['embedding']=[0]*3072
    if bad=='dim':rows[0]['embedding'].pop()
    if bad=='bool':rows[0]['embedding'][0]=True
    if bad=='wrong_alias':payload['model']='other'
    pending.append((payload,dep))
    with pytest.raises(ai.AIUnavailable):client.semantic_embed(['a','b'],purpose='atlas.index',user_id=uid)
