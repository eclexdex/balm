"""Exercise actual UI modules against live in-process production API over stdio."""
import json
import os
from pathlib import Path
import selectors
import subprocess
import time

from .conftest import ROOT


def test_actual_lane_ui_modules_use_real_production_api(production, tmp_path):
    member = production.member()
    ledger, result = [], None
    stderr = tmp_path / 'ui-rpc-stderr.log'
    env = dict(os.environ)
    env['ADVOCACY_JS_IMPORTS'] = str(tmp_path / 'js-loaded-origins.jsonl')
    argv = ['node', '--experimental-loader', str(ROOT / 'tests/specialist_advocacy/source_loader.mjs'), str(ROOT / 'tests/specialist_advocacy/ui_rpc.mjs')]
    with stderr.open('w') as error_log:
        child = subprocess.Popen(argv, cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=error_log, text=True, bufsize=1)
        try:
            assert child.stdout is not None and child.stdin is not None
            selector = selectors.DefaultSelector()
            selector.register(child.stdout, selectors.EVENT_READ)
            deadline = time.monotonic() + 30
            buffered = b''
            while time.monotonic() < deadline:
                if b'\n' not in buffered:
                    if not selector.select(timeout=.1):
                        if child.poll() is not None:
                            break
                        continue
                    chunk = os.read(child.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    buffered += chunk
                    if b'\n' not in buffered:
                        continue
                line, buffered = buffered.split(b'\n', 1)
                message = json.loads(line)
                if 'result' in message:
                    result = message['result']
                    break
                request = message['request']
                # This bridge exposes only the assigned lane API, never auth/secrets.
                assert request['path'].startswith(('/api/case/', '/api/visit/', '/api/careteam/'))
                kwargs = {'json': request['body']} if 'body' in request else {}
                response = member.request(request['method'], request['path'], **kwargs)
                ledger.append({'method': request['method'], 'path': request['path'], 'status': response.status_code})
                payload = response.json()
                reply = {'id': request['id'], 'ok': payload['ok']}
                if payload['ok']:
                    reply['data'] = payload['data']
                else:
                    reply['error'] = {**payload['error'], 'status': response.status_code}
                child.stdin.write(json.dumps(reply) + '\n')
                child.stdin.flush()
            selector.close()
            child.stdin.close()
            code = child.wait(timeout=10)
            assert code == 0, stderr.read_text()
            assert result is not None, 'actual UI did not finish within bounded deadline'
            assert len(result['checks']) == 10
            assert result['browser'] is False
            assert ledger and all(row['status'] == 200 for row in ledger)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)
            safe = {'argv': argv, 'pid': child.pid, 'exit': child.returncode, 'waited': True,
                'api_ledger': ledger, 'result': result}
            directory = os.environ.get('ADVOCACY_UI_RPC_EVIDENCE')
            if directory:
                target = Path(directory)
                target.mkdir(parents=True, exist_ok=True)
                (target / 'ui-rpc-result.json').write_text(json.dumps(safe, indent=2) + '\n')
                (target / 'ui-rpc-stderr.log').write_text(stderr.read_text())
                imports = tmp_path / 'js-loaded-origins.jsonl'
                if imports.exists():
                    (target / 'js-loaded-origins.jsonl').write_bytes(imports.read_bytes())
