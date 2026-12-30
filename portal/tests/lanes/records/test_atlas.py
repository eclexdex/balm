"""In-process synthetic Atlas contract, never a real workspace."""
from balm.core import audit, consent, db
from balm.lanes.records import LANE

BASE='/api/records/atlas'
DOC='/api/records/documents'


def state(c):
    res=c.get(BASE)
    assert res.status_code==200,res.status_code
    return res.json()['data']


def post(c,op,v=None,code=200,**kw):
    rev=state(c)['rev'] if v is None else v
    res=c.post(BASE,json=dict(op=op,rev=rev,**kw))
    assert res.status_code==code,(op,res.status_code,res.text[:155])
    return res.json()['data'] if code==200 else None


def upload(c,body='Synthetic example document'):
    ids={r['id'] for r in state(c)['rows']}
    assert c.upload(DOC,files=[('file',('report.txt',body.encode(),'text/plain'))]).status_code==200
    row,=[r for r in state(c)['rows'] if r['id'] not in ids]
    return row['id']


def test_first_collection_and_note(member,other,harness):
    assert state(member)['rows']==[]
    did=upload(member);other_id=upload(other)
    old=state(member)['rev']
    post(member,'save',id=did,patch={'title':'Amber file','collections':['Visit/Review','Personal'],'tags':['topic/one'],'favorite':True,'note':'An annotation.'})
    post(member,'save',v=old,id=did,patch={'title':'Stale'},code=409)
    post(member,'new',patch={'title':'Questions','note':'See [[Amber file]]','pos':[900,500],'links':[{'to':did,'type':'question','why':'Which date?'}]})
    rows=state(member)['rows'];assert len(rows)==2
    doc,=[r for r in rows if r['id']==did];assert doc['tags']==['topic/one'] and doc['favorite'] and doc['note']=='An annotation.'
    assert member.get(DOC+'/'+did+'/file').content==b'Synthetic example document'
    assert state(other)['rows'][0]['id']==other_id and not state(other)['rows'][0]['note']
    post(other,'save',id=did,patch={'title':'No'},code=404)
    post(other,'save',id=other_id,patch={'links':[{'to':did,'type':'related','why':'No'}]},code=404)
    post(member,'searches',saved=['tag:topic/one','in:Visit']);assert len(state(member)['saved'])==2 and state(other)['saved']==[]
    assert not harness.fake_ai.calls and not harness.fake_lit.calls
    assert member.delete(DOC+'/'+did).status_code==200
    left,=state(member)['rows'];assert not left['links'] and left['pos']==[900,500]
    assert state(other)['rows'][0]['id']==other_id
    post(member,'remove',id=left['id']);assert state(member)['rows']==[]
    assert 'Amber file' not in str([x['meta'] for x in audit.for_subject(member.user['id'])])

def test_ai_is_optional_explicit_and_revalidated(harness,member,other,monkeypatch):
    import json
    did=upload(member,'Example ordinary line')
    post(member,'new',patch={'title':'Secret sibling','note':'Do not share with classification'})
    def classify(c,status):
        res=c.post(BASE+'/suggest',json={'id':did,'rev':state(c)['rev']})
        assert res.status_code==status,(res.status_code,res.text[:135])
        return res.json().get('data')
    classify(other,404);assert not harness.fake_ai.calls
    uid=member.user['id'];consent.set_consent(uid,'ai_processing',False,actor_id=uid)
    classify(member,409);assert not harness.fake_ai.calls
    consent.set_consent(uid,'ai_processing',True,actor_id=uid)
    harness.fake_ai.add_script(json.dumps({'category':'Imaging'}),purpose='records.atlas')
    data=classify(member,200);assert data['category']=='Imaging' and data['ai_draft'] is True
    assert not any(x['category']=='Imaging' for x in state(member)['rows'])
    assert 'Secret sibling' not in str(harness.fake_ai.calls)
    harness.fake_ai.add_script('{"category":"Untrusted"}',purpose='records.atlas');assert classify(member,200)['category'] is None
    original=harness.fake_ai.chat
    def revoke(*a,**kw):
        reply=original(*a,**kw);consent.set_consent(uid,'ai_processing',False,actor_id=uid);return reply
    monkeypatch.setattr(harness.fake_ai,'chat',revoke)
    harness.fake_ai.add_script('{"category":"Labs"}',purpose='records.atlas');classify(member,409)


def test_private_state_and_retention(member,other):
    for c in (member,other):post(c,'new',patch={'title':'Synthetic private ZEST','note':'This is my private entry'})
    rows=db.get_db().execute('SELECT body_enc FROM records_atlas').fetchall()
    assert len(rows)==2 and all(b'ZEST' not in x[0] for x in rows) and rows[0][0]!=rows[1][0]
    post(member,'new',patch={'title':'X','pos':[0,-1]},code=400)
    post(member,'new',patch={'title':'X','tags':['../foo']},code=400)
    post(member,'new',patch={'title':'X','category':'invalid'},code=400)
    uid=member.user['id'];consent.set_consent(uid,'store',False,actor_id=uid)
    assert member.get(BASE).status_code==409
    assert member.post(BASE,json={'op':'new','patch':{'title':'No'}}).status_code==409
    LANE.on_user_delete(uid);assert len(state(other)['rows'])==1
    assert db.get_db().execute('SELECT COUNT(*) FROM records_atlas WHERE user_id=?',(uid,)).fetchone()[0]==0

def test_markdown_package_stays_in_account(member,other):
    import base64,io,zipfile,json,hashlib
    did=upload(member,'Original should not travel')
    nid=post(member,'new',patch={'title':'Question','note':'# Hello','links':[{'to':did,'type':'question','why':'Compare'}]})['id']
    def export(c,ids):return c.post(BASE+'/export',json={'ids':ids,'rev':state(c)['rev']})
    assert export(other,[did]).status_code==404
    e=export(member,[did,nid]);assert e.status_code==200
    z=base64.b64decode(e.json()['data']['data']);assert b'Original should not travel' not in z and did.encode() not in z
    with zipfile.ZipFile(io.BytesIO(z)) as f:assert len(f.namelist())==3
    def send(c,raw=z,name='notes.zip',token='',status=200):
        meta=json.dumps({'rev':state(c)['rev'],'confirm':token}).encode()
        resp=c.upload(BASE+'/import',files=[('file',(name,raw,'application/octet-stream')),('file',('request.json',meta,'application/json'))]);assert resp.status_code==status,resp.text[:125];return resp.json().get('data')
    plan=send(other);assert len(plan['titles'])==2 and not state(other)['rows']
    send(other,token='invalid',status=409);assert not state(other)['rows']
    send(other,token=plan['token']);rows=state(other)['rows'];assert len(rows)==2
    link=next(r for r in rows if r['title']=='Question')['links'][0]
    assert link['to']!=did and link['to'] in [r['id'] for r in rows] and not any(r['source'] for r in rows)
    send(other,token=plan['token'],status=409)
    send(other,b'not a package',status=400);assert len(state(other)['rows'])==2
    md=b'# Field note\nText [[Question]]';a=send(member,md,'field.md');send(member,md,'field.md',a['token'])
    assert any(r['note']==md.decode() for r in state(member)['rows'])
    assert len(state(other)['rows'])==2

def test_empty_workspace_revision_is_account_bound(member, other):
    # A pending first save from an empty library cannot move to a different login.
    rev=state(member)['rev']
    post(other,'new',v=rev,patch={'title':'First note'},code=409)
    assert state(other)['rows']==[]


def test_saved_zip_and_context_erasure(member, other):
    from balm.lanes.records import routes
    from balm.core import crypto
    from types import SimpleNamespace
    import json
    rc=lambda x: SimpleNamespace(user=SimpleNamespace(id=x.user['id']),db=db.get_db(),ukey=crypto.keyring.for_user(x.user['id']))
    assert 'atlas.json' not in routes.account_export(rc(member))
    note=post(member,'new',patch={'title':'Private heading','note':'Private words'})['id']
    assert json.loads(routes.account_export(rc(member))['atlas.json'])['notes'][note]['note']=='Private words'
    assert 'atlas.json' not in routes.account_export(rc(other))
    post(member,'remove',id=note);assert b'Private words' not in routes.account_export(rc(member))['atlas.json']


def test_file_and_overlay_updates_leave_other_state_intact(member):
    key=upload(member)
    post(member,'save',id=key,patch={'collections':['A/B','A/C','A/B','Other'],'note':'Private body'})
    post(member,'save',id=key,patch={'collections':['Other']})
    row,=state(member)['rows'];assert row['collections']==['Other'] and row['note']=='Private body'
    assert member.get(DOC+'/'+key+'/file').content==b'Synthetic example document'
    post(member,'remove',id=key,code=400)
