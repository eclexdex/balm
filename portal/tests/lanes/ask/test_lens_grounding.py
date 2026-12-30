"""Challenge the final Ask filter with synthetic lab claims that change one relation."""
import pytest
from balm.lanes.ask import corpus, guard


def records():
    import json
    doc = {'reports': [{'id': 'a', 'collected_at': '2026-01-09'}, {'id': 'b', 'collected_at': '2026-04-02'}], 'facts': []}
    for rid, lab, value, unit in [('a','Glucose','91','mg/dL'),('b','Glucose','106','mg/dL'),('b','Sodium','139','mmol/L')]:
        doc['facts'].append(dict(report_id=rid, name_raw=lab, value_raw=value, unit_raw=unit, needs_confirm=False))
    rows = corpus._labs({'labs.json': doc})
    assert len(rows) == 2
    return {k: corpus.Excerpt(r,1,1,r.text,k) for k,r in zip(['S1','S2'],rows)}


@pytest.mark.parametrize('text,accept', [
    ('Glucose: 91 mg/dL on 2026-04-02.',False),('Glucose: 106 mg/dL on 2026-01-09.',False),
    ('Glucose: 106 mmol/L on 2026-04-02.',False),('Sodium: 139 mg/dL on 2026-04-02.',False),
    ('The latest glucose was 91 mg/dL on 2026-04-02.',False),('Glucose: 91 mg/dL on 2026-01-09.',True),
    ('Glucose: 106 mg/dL on 2026-04-02.',True),('Sodium: 139 mmol/L on 2026-04-02.',True),
    ('Glucose: 91 mg/dL on 2026-01-09; Glucose: 106 mg/dL on 2026-04-02.',True),
    ('Glucose: 91 mg/dL on 2026-04-02; Glucose: 106 mg/dL on 2026-01-09.',False),
])
def test_bound(text,accept):
    kept,dropped=guard.apply([{'text':text,'sources':['S1','S2']}], records())
    assert bool(kept) is accept
