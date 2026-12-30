"""Synthetic record-only Helper veto: a true number with the wrong unit or day is still wrong."""
import pytest
from balm.lanes.helper import check

@pytest.mark.parametrize('form',['report','my_labs'])
@pytest.mark.parametrize('words,ok',[
 ('Glucose: 91 mg/dL on 2026-04-02',False),('Glucose: 106 mg/dL on 2026-04-02',True),
 ('Glucose: 106 mmol/L on 2026-04-02',False),('Sodium: 106 mmol/L on 2026-04-02',False),
 ('Sodium: 139 mmol/L on 2026-04-02',True),('Glucose: 91 mg/dL on 2026-01-09',True),
])
def test_helper_binding(form,words,ok):
    b=check.SourceBook()
    for day,name,value in [('2026-01-09','Glucose','91 mg/dL'),('2026-04-02','Glucose','106 mg/dL'),('2026-04-02','Sodium','139 mmol/L')]:
        panel=form=='report'
        b.add(card='labs',title='Panel' if panel else name,date=day,href='/app/labs',text=(f'{name}: {value}' if panel else f'{name} {value} range   {day}'))
    failures,checked=check.verify(words+' [S1][S2][S3].',b)
    assert checked==1 and (not failures) is ok
    assert all('text' not in v for v in b.public(['S1']))
