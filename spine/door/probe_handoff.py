"""Read-only handoff readiness; does not sign, invite, start or mutate a case."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
import httpx
ROOT=Path(__file__).resolve().parent
proof=json.loads((ROOT/'logs/live-proof.json').read_text())
url='http://127.0.0.1:18910/sign?'+urlencode({'subject_ref':proof['patient_ref']})
result={'checked_ts':datetime.now(timezone.utc).isoformat(),'subject_ref':proof['patient_ref'],
        'live_status_http_last_acceptance':proof['live_status_http'],
        'live_interview_handoff_http_last_acceptance':proof['live_interview_handoff_http']}
try:
    r=httpx.get(url,timeout=5,trust_env=False,follow_redirects=False)
    result.update(consent_sign_http=r.status_code,consent_content_type=r.headers.get('content-type',''),
        consent_is_html_form=r.status_code==200 and '<form' in r.text.lower(),
        consent_has_subject_ref=proof['patient_ref'] in r.text,
        consent_has_token_input='type="password"' in r.text or "type='password'" in r.text)
except httpx.HTTPError:
    result['consent_sign_http']=None
    result['consent_error']='Local service unavailable; no signature attempted'
(ROOT/'logs/upstream-proof.json').write_text(json.dumps(result,indent=2)+'\n')
print('READ-ONLY HANDOFF:',json.dumps(result,sort_keys=True))
manifest=json.loads((ROOT/'logs/source-manifest.json').read_text())
for name,expected in manifest.items():
    assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==expected, name
print('SOURCE PARITY:',len(manifest),'files verified against the-workstation manifest')
