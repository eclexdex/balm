"""Regex/grep-equivalent source scan: no remote fetches, CDNs or trackers."""
import json
import re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
forbidden=re.compile(r'''(?:https?|wss?|ftp)://|(?:src|href)\s*=\s*["']\s*//|@import|url\(\s*["']?\s*//|\b(?:sendBeacon|WebSocket|EventSource|serviceWorker)\b''',re.I)
findings=[]
files=sorted((ROOT/'static').glob('*'))
assert len(files)==3
for path in files:
    for number,line in enumerate(path.read_text().splitlines(),1):
        if forbidden.search(line): findings.append(f'{path.name}:{number}')
assert not findings, 'External network reference locations: '+', '.join(findings)
html=(ROOT/'static'/'index.html').read_text()
assert '<meta name="viewport"' in html and 'width=device-width' in html
assert 'innerHTML' not in (ROOT/'static'/'app.js').read_text()
result={'files_scanned':[p.name for p in files],'third_party_network_refs':0,'unsafe_html_sinks':0}
(ROOT/'logs'/'static-scan.json').write_text(json.dumps(result,indent=2)+'\n')
print('STATIC SCAN:',json.dumps(result,sort_keys=True))
