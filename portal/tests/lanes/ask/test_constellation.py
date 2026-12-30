"""Source identity is not word count. All data synthetic."""
import json
from balm.lanes.ask import corpus, threads, answer
from balm.core.audit import for_subject
from ask_synth import ask, script

LINE = 'Intermittent headache after reading under bright overhead lights in the afternoon with relief after a short rest'


def note(key, body, card='visit', ai=False, date='2026-01-02'):
    return corpus.Record(ref=f'{card}:note:{key}', card=card, kind='Visit', title='Example', date=date,
                         text=body, ai=ai, open_type='visit', open_id=key)


def test_record_identity_is_not_word_count():
    a = note('v1', LINE+'. '+LINE+'.')
    b = note('v2', LINE+'.')
    other = note('v3', 'No headache today.')
    d = threads.collect(corpus.Corpus(records=[a,b,other,note('v4',LINE,ai=True)]),'headache')
    assert d['total']==4 and len(d['mentions'])==4
    assert d['echo']['records']==3 and d['echo']['repeated']==1
    exact,=[x for x in d['echo']['groups'] if x['kind']=='exact']
    assert exact['documents']==2 and sorted(exact['members'])==[0,1,2]
    assert 'v1' not in json.dumps(d['echo']) and 'headache' not in json.dumps(d['echo'])
    assert all('doc' not in v and 'ref' not in v for v in d['mentions'])


def test_display_budget_does_not_inflate_scope():
    d=threads.collect(corpus.Corpus(records=[note('visit'+str(i),LINE) for i in range(85)]),'headache')
    assert d['limited'] and d['total']==85 and d['echo']['records']==80
    assert len(d['echo']['groups'])==1 and len(d['echo']['groups'][0]['members'])==80
    assert all(0<=i<80 for g in d['echo']['groups'] for i in g['members'])


def test_same_day_and_no_date_are_not_proof_of_origin():
    r=threads.collect(corpus.Corpus(records=[note('one',LINE),note('two',LINE,date=''),note('three',LINE)]),'headache')
    assert r['echo']['records']==3 and r['echo']['repeated']==1
    assert not ({'original','confidence','independent','earliest'} & set(r['echo']))


def test_a_later_correction_breaks_the_echo():
    row=note('one',LINE);other=note('two',LINE);cp=corpus.Corpus(records=[row,other])
    assert threads.collect(cp,'headache')['echo']['repeated']==1
    other.text='Mother reported '+LINE
    assert threads.collect(cp,'headache')['echo']['repeated']==0
    cp.records.pop();assert threads.collect(cp,'headache')['echo']['records']==1


def test_scoped_route_and_answer(harness,member,other):
    for day in ['2025-01-02','2025-04-03','2025-06-04']:
        created=member.post('/api/visit/visits',json={'visit_date':day,'facility':'Example Office','reason':'Review','summary':LINE+'.'})
        assert created.status_code in (200,201)
    def trace(c):return c.post('/api/ask/context',json={'term':'headache'}).json()['data']
    r=trace(member);assert r['echo']['records']==3 and r['echo']['repeated']==1
    assert trace(other)['echo']=={'groups':[],'records':0,'near':[],'repeated':0}
    assert not harness.fake_ai.calls
    log,=[e for e in for_subject(member.user['id']) if e['action']=='ask.context']
    assert log['meta']=={'mentions':3,'scanned':3,'limited':False}
    script(harness,[(LINE+'.',['S1','S2','S3'])]);reply=ask(member,'Which notes mention headache?')
    assert reply['turn']['sentences'] and 'Repeated wording' in reply['turn']['note']
    prompt=harness.fake_ai.calls[-1]['messages'];assert 'not independent confirmation' in prompt[0]['content']
    assert 'Repeated wording' in member.get('/api/ask/threads/'+reply['thread_id']).json()['data']['turns'][0]['note']
    assert other.get('/api/ask/threads/'+reply['thread_id']).status_code==404


def test_no_warning_for_two_parts_of_one_record():
    row=note('a',LINE+'.');ex=corpus.Excerpt(row,1,1,LINE+'.','S1')
    other=corpus.Excerpt(row,2,2,LINE+'.','S2')
    assert 'not independent confirmation' not in answer.build_messages('headache',[ex,other],'2026-01-01')[0]['content']

def test_question_is_not_a_repeated_assertion():
    left=note('a',LINE+'?');right=note('b',LINE+'.')
    d=threads.collect(corpus.Corpus(records=[left,right]),'headache')
    assert d['total']==2 and d['echo']['repeated']==0
    assert d['echo']['near']==[] and d['mentions'][0]['after'].endswith('?')


def test_repeated_line_advisory_does_not_cross_changed_numbers():
    from balm.lanes.ask.echo import repeated_lines
    def one(key,text,**kw):return corpus.Excerpt(note(key,text,**kw),1,1,text,'S'+key)
    a=one('1', LINE+' for 12 minutes.')
    assert not repeated_lines([a,one('2',LINE+' for 21 minutes.')])
    assert not repeated_lines([a,one('2',a.text,ai=True)])
    assert not repeated_lines([a,one('2',a.text,card='labs')])
    assert not repeated_lines([one('1','Reviewed as above.'),one('2','Reviewed as above.')])
    assert repeated_lines([a,one('2',a.text)])


def test_a_repeated_observation_cannot_establish_independence():
    from balm.lanes.ask.guard import check
    support=[corpus.Excerpt(note(key,LINE),1,1,LINE,'S'+key) for key in ['1','2']]
    for sentence in ['The notes independently confirm headache.', 'The reports provide independent confirmation of headache.',
                     'The headache finding was copied forward.', 'These were copied from the first note.']:
        assert not check(sentence,support).ok, sentence
    assert check('Intermittent headache after reading.',support).ok
