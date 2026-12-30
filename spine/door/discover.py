"""Read-only discovery: never emit credentials, token responses or patient data."""
import json
import urllib.request
import urllib.error
import urllib.parse
from pathlib import Path

BASE = 'http://127.0.0.1:18800'
creds = json.loads(Path('~/balm-suite/l1-casestore/client-credentials-s2.json').read_text())
form = urllib.parse.urlencode({k: creds[k] for k in ('client_id', 'client_secret')} | {'allow_type': 'client_credentials'}).encode()
req = urllib.request.Request(BASE + '/oauth2/token', data=form, headers={'Content-Type': 'application/x-www-form-urlencoded'})
with urllib.request.urlopen(req, timeout=15) as r:
    token = json.load(r)['access_token']
print('client_credentials: OK')

def get(path):
    req = urllib.request.Request(BASE + '/fhir/R4/' + path, headers={'Authorization': 'Bearer ' + token})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)

s, client = get('ClientApplication/' + creds['client_id'])
print('ClientApplication safe fields:', {k:v for k,v in client.items() if k in ('resourceType','id','name','project','meta')})
project = client.get('meta', {}).get('project') or 'e5bed1e6-ac11-43b8-9f34-363355989dd4'
print('ClientApplication status:', s, 'project:', project)
if project:
    s, p = get('Project/' + project)
    print('Project status:', s, 'registration-related flags:', {k:v for k,v in p.items() if any(w in k.lower() for w in ('registration', 'invitation', 'features'))})
for rt in ('User', 'ProjectMembership'):
    s, sd = get('StructureDefinition/' + rt)
    fields = [{k: x[k] for k in ('path','min','max','type') if k in x} for x in sd.get('snapshot', {}).get('element', []) if x.get('path','').count('.') <= 1]
    print('schema', rt, s, fields)
for port in (18910,18911,18914):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/openapi.json', timeout=3) as r:
            schema = json.load(r)
        target = Path(__file__).parent / f'upstream-{port}.json'
        target.write_text(json.dumps(schema, indent=2))
        print('upstream', port, 'paths', list(schema.get('paths', {})))
    except (OSError, urllib.error.URLError):
        print('upstream', port, 'not ready')
