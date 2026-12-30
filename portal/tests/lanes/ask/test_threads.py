"""Synthetic-only context, scoped reads and withheld AI claims."""
import pytest
from balm.lanes.ask import corpus,guard,routes
from ask_synth import script, ask


def evidence(note):
    record=corpus.Record(ref='visit:visit:v',card='visit',kind='Visit',title='Visit',date='2026-01-09',text=note)
    return corpus.Excerpt(record,1,1,note,'S1')


@pytest.mark.parametrize('note', ['Family history of asthma.', 'Rule out asthma.', 'History of asthma.', 'Possible asthma.', 'If asthma returns.'])
def test_no_strengthening(note):
    assert not guard.check('Asthma.',[evidence(note)]).ok


def visit(member,sentence,day='2026-01-09'):
    r=member.post('/api/visit/visits',json={'visit_date':day,'reason':'Review','facility':'Example','summary':sentence})
    assert r.status_code in (200,201)


def search(ac,term='asthma'):
    return ac.post('/api/ask/context',json={'term':term})


def test_api_scoped(harness,member):
    visit(member,'Family history of asthma.')
    visit(member,'Possible asthma.','2026-02-01')
    visit(member,'No asthma.','2026-02-27')
    r=search(member);assert r.status_code==200,r.text[:140]
    d=r.json()['data']; assert d['total']==3 and not d['limited']
    assert [i['label'] for i in d['mentions']]==['negated','possible','family']
    assert all(i['href'].startswith('/app/visit#open=visit:') for i in d['mentions'])
    other=harness.login('member');assert search(other).json()['data']['mentions']==[]
    assert member.get('/api/ask/threads').json()['data']['threads']==[]
    assert not harness.fake_ai.calls and not harness.fake_lit.calls


def test_bad_input_and_emergency(harness,member,monkeypatch):
    def no_read(*a,**kw):raise AssertionError('must not read records')
    monkeypatch.setattr(routes.corpus,'build',no_read)
    for term in ('',' ','.*','x'*70,'<script>',None,{},'fever\nother'):
        assert search(member,term).status_code==400
    result=search(member,'I have chest pain right now'); assert result.status_code==200
    assert result.json()['data']['emergency']['level']=='now'


@pytest.mark.parametrize('scope',routes.REQUIRED_CONSENTS)
def test_off(harness,scope):
    c=harness.login('member',consents=tuple(s for s in routes.REQUIRED_CONSENTS if s!=scope))
    if scope=='store':  # New BALM accounts already consent to storage; revoke explicitly.
        from balm.core import consent
        consent.set_consent(c.user['id'],'store',False,actor_id=c.user['id'])
    result=search(c);assert result.status_code==409,result.text[:140]


def test_withdrawal(harness,member,monkeypatch):
    from balm.core import consent
    visit(member,'Possible asthma.')
    build=routes.corpus.build
    def withdraw(*a,**kw):
        data=build(*a,**kw);uid=member.user['id'];consent.set_consent(uid,'swarm',False,actor_id=uid);return data
    monkeypatch.setattr(routes.corpus,'build',withdraw)
    r=search(member);assert r.status_code==409 and 'Possible asthma' not in r.text


def test_ai_history_veto(harness,member):
    visit(member,'Family history of asthma.')
    script(harness,[('Asthma.', ['S1'])]);result=ask(member,'What notes mention asthma?')
    assert result['turn']['sentences']==[] and result['turn']['dropped']['reasons'].get('context')==1
    assert 'could not verify' in result['turn']['text'].lower()
    assert not member.get('/api/ask/threads/'+result['thread_id']).json()['data']['turns'][0]['sentences']
    script(harness,[('Family history of asthma.', ['S1'])]);good=ask(member,'What notes mention asthma?')
    assert good['turn']['sentences'][0]['text']=='Family history of asthma.'


CASES=[('denial', 'No evidence of pneumonia.', 'pneumonia', 'negated'), ('family', 'Family history of diabetes.', 'diabetes', 'family'), ('plan', 'Rule out asthma.', 'asthma', 'possible'), ('past', 'Previously diagnosed with asthma.', 'asthma', 'historical'), ('plain', 'Asthma noted.', 'asthma', 'unmarked'), ('neg', 'Patient denies headache.', 'headache', 'negated'), ('uncertain', 'Cannot exclude pneumonia.', 'pneumonia', 'possible'), ('back', 'Pneumonia was ruled out.', 'pneumonia', 'negated'), ('double', 'Pneumonia was not ruled out.', 'pneumonia', 'possible'), ('screen', 'Evaluate for asthma.', 'asthma', 'possible'), ('if', 'If cough returns, call.', 'cough', 'hypothetical'), ('hx', 'Past medical history: asthma.', 'asthma', 'historical'), ('mother', 'Mother had diabetes.', 'diabetes', 'family'), ('scope', 'No fever but cough persists.', 'cough', 'unmarked'), ('scope2', 'Mother has asthma; patient has eczema.', 'eczema', 'unmarked'), ('past2', 'History of asthma. Now cough.', 'cough', 'unmarked'), ('sibling', 'Her sister has migraine.', 'migraine', 'family'), ('notonly', 'Not only cough but also fever.', 'cough', 'unmarked'), ('stable', 'No change in asthma.', 'asthma', 'unmarked'), ('notex', 'Asthma cannot be excluded.', 'asthma', 'possible'), ('risk', 'At risk for diabetes.', 'diabetes', 'hypothetical'), ('active', 'Active asthma.', 'asthma', 'unmarked'), ('negative', 'Testing was negative for influenza.', 'influenza', 'negated'), ('had', 'History of pneumonia.', 'pneumonia', 'historical'), ('familyafter', 'Diabetes in her mother.', 'diabetes', 'family'), ('resolved', 'Pneumonia now resolved.', 'pneumonia', 'historical'), ('notknown', 'Concern for pneumonia.', 'pneumonia', 'possible'), ('potential', 'Possible anemia.', 'anemia', 'possible'), ('prefix', 'No evidence of pneumonia, but possible asthma.', 'asthma', 'possible'), ('follow', 'Patient returns for asthma follow-up.', 'asthma', 'unmarked')]


@pytest.mark.parametrize('cid,note,term,expected',CASES,ids=[c[0] for c in CASES])
def test_context(cid,note,term,expected):
    from balm.lanes.ask import threads
    one,=threads.mentions(note,term)
    assert one['label']==expected,one
    assert one['match'].lower()==term.lower() and one['before']+one['match']+one['after'] in note


def test_not_cherry_picked():
    from balm.lanes.ask import threads
    text='Mother had asthma. No asthma on review. Possible asthma.'
    assert [v['label'] for v in threads.mentions(text,'asthma')]==['family','negated','possible']
    assert not list(threads.mentions('Preasthma or asthmatic.','asthma'))
    assert not list(threads.mentions('🫁 assessment','asthma'))
    assert list(threads.mentions('🫁 No asthma.','asthma'))[0]['label']=='negated'
    assert set(next(threads.mentions('No family history of asthma.','asthma'))['flags']) >= {'family','negated'}


def test_overflow_scope():
    from balm.lanes.ask import threads
    row=evidence('Asthma.').record
    d=threads.collect(corpus.Corpus(records=[row]*103), 'asthma');assert d['total']==103 and len(d['mentions'])==80 and d['limited']
    row.ai=True;assert not threads.collect(corpus.Corpus(records=[row]),'asthma')['mentions']

@pytest.mark.parametrize('original,claim,accepted',[
    ('Family history of diabetes.','Diabetes.',False),
    ('Family history of diabetes.','Family history of diabetes.',True),
    ('If pneumonia is suspected.','Pneumonia.',False),
    ('Rule out asthma.','Asthma.',False),
    ('History of asthma.','History of asthma.',True),
    ('Pneumonia was not ruled out.','Pneumonia was ruled out.',False),
    ('No asthma.','No asthma.',True),
])
def test_helper(original,claim,accepted):
    from balm.lanes.helper import check
    book=check.SourceBook();book.add(card='visit',title='Visit',href='/app/visit',date='2026-01-01',text=original)
    failures,n=check.verify(claim.rstrip('.')+' [S1].',book)
    assert n==1 and bool(failures) != accepted


def test_audited_counts_only(member):
    from balm.core.audit import for_subject
    visit(member,'Family history of asthma.')
    result=search(member);assert result.status_code==200
    rows=[r for r in for_subject(member.user['id']) if r['action']=='ask.context']
    assert len(rows)==1 and rows[0]['meta']=={'scanned':1,'mentions':1,'limited':False}
    assert 'asthma' not in str(rows).lower()


def test_sources_stay_separate():
    assert not guard.check('Asthma.',[evidence('History of asthma.'),evidence('Asthma.')]).ok
    assert guard.check('Asthma.',[evidence('Asthma.')]).ok


@pytest.mark.parametrize('text,term,expected',[
    ('No family history of stroke.','stroke',{'negated','family'}),
    ('Family history:\nDiabetes\nAssessment:\nAsthma','Asthma',set()),
    ('Past medical history:\nMigraine','migraine',{'historical'}),
    ('Mother had diabetes, patient has asthma.','asthma',set()),
    ('History of present illness: asthma.','asthma',set()),
    ('Pneumonia cannot be ruled out.','pneumonia',{'possible'}),
    ('Pneumonia is unlikely.','pneumonia',{'possible'}),
    ('No change in previously diagnosed asthma.','asthma',{'historical'}),
    ('Asthma ruled out.','asthma',{'negated'}),
    ('Family history of asthma. The patient denies cough.','cough',{'negated'}),
])
def test_secondary_flags(text,term,expected):
    from balm.lanes.ask import threads
    item,=threads.mentions(text,term)
    assert expected == set(item['flags'])


@pytest.mark.parametrize('text,expected', [
    ('The patient does not deny chest pain.', 'unmarked'),
    ("The patient doesn't deny chest pain.", 'unmarked'),
    ('The patient did not deny chest pain.', 'unmarked'),
    ('The patient denies chest pain.', 'negated'),
    ('The patient cannot deny chest pain.', 'unmarked'),
    ('The patient does not deny a history of chest pain.', 'historical'),
    ('Chest pain was ruled out during the last admission.', 'negated'),
    ('Rule out chest pain.', 'possible'),
])
def test_double_negative_is_not_a_positive_finding(text,expected):
    from balm.lanes.ask import threads
    result,=threads.mentions(text,'chest pain')
    assert result['label']==expected
