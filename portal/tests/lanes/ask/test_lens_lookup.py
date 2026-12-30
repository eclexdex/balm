"""Questions naming a test should reach the printed label without fabricating extra source text."""
from types import SimpleNamespace
import json
import pytest
from balm.lanes.ask import answer, corpus, retrieve


def make(labels):
    reports=[];facts=[]
    for i,name in enumerate(labels,1):
        rid=f'r{i:02d}';day=f'2026-01-{i:02d}'
        reports.append(dict(id=rid,collected_at=day,panel='Panel'))
        facts.append(dict(report_id=rid,collected=day,name_raw=name,value_raw='13',unit_raw='g/dL',needs_confirm=False))
    blob=json.dumps(dict(reports=reports,facts=facts)).encode()
    return corpus.build(SimpleNamespace(lanes={'labs':SimpleNamespace(export=lambda _: {'labs.json':blob})},ctx_factory=lambda _:None),cards=['labs'])


@pytest.mark.parametrize('abbr,full',[('Hgb','Hemoglobin'),('Hct','Hematocrit'),('PLT','Platelets'),('BUN','Urea Nitrogen'),('Na','Sodium'),('K','Potassium'),('MCV','Mean Corpuscular Volume'),('MCH','Mean Corpuscular Hemoglobin')])
@pytest.mark.parametrize('reverse',[True,False])
def test_question_names(abbr,full,reverse):
    asked,printed=(full,abbr) if reverse else (abbr,full)
    cp=make([printed,'Ferritin','Calcium','Bilirubin'])
    chosen=retrieve.search(cp,'What was my '+asked+'?','2026-03-01').excerpts
    assert len(chosen)==1 and printed+':' in chosen[0].text and asked+':' not in chosen[0].text


@pytest.mark.parametrize('question,printed',[('What was my WBC?','Leukocytes'),('What was my RBC?','Erythrocytes'),('Is vitamin K mentioned?','Potassium'),('What was my vitamin K?','Potassium'),('What was my K?','Vitamin K'),('What was my Hgb?','Hemoglobin A1c')])
def test_no_unsafe_expansion(question,printed):
    assert not retrieve.search(make([printed]),question,'2026-03-01').excerpts


def test_coverage_note():
    class Writer:
        def chat(self,*a,**kw):
            return SimpleNamespace(text=json.dumps({'sentences':[{'text':'Hemoglobin: 13 g/dL.','sources':['S1']}],'not_in_records':[]}),model='fixture')
    reply=answer.ask('List all my hemoglobin results.',corpus=make(['Hemoglobin']*30),today='2026-03-01',user_id='synthetic',ai=Writer())
    assert reply['retrieved']==24 and reply['sentences']
    assert '24 of 30 matching excerpts' in reply['note']
