"""Scoped private-copy mutation witnesses. No shared-tree writes or servers.

Copies go under tmp/PROD-ONB-SOL/mutants, or under BALM_E2E_MUTANTS_DIR when
that names a folder inside the system temporary folder."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / 'tmp/PROD-ONB-SOL/mutants'
if os.environ.get('BALM_E2E_MUTANTS_DIR'):
    HERE = Path(os.environ['BALM_E2E_MUTANTS_DIR']).resolve()
    temp = Path(tempfile.gettempdir()).resolve()
    if temp not in HERE.parents or ROOT.resolve() in (temp, *temp.parents):
        raise SystemExit('BALM_E2E_MUTANTS_DIR must be inside the temporary folder')
NODE = 'node'
HERE.mkdir(parents=True, exist_ok=True)
env = os.environ.copy()
env.pop('PYTHONPATH', None)
env.update(PYTHONDONTWRITEBYTECODE='1', TMPDIR=str(HERE), BALM_E2E_MUTANTS_DIR=str(HERE))
env['PATH'] = str(Path(NODE).parent) + ':' + env.get('PATH', '')
results = []
source = ROOT / 'balm/core/onboard_voice.py'
shared_before = {str(source): hashlib.sha256(source.read_bytes()).hexdigest(),
                 'static/shell/app.js': hashlib.sha256((ROOT / 'static/shell/app.js').read_bytes()).hexdigest()}


def run(name, command, *, cwd=ROOT, mutant=False):
    result = subprocess.run(command, cwd=cwd, env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    (HERE / (name + '.log')).write_text(result.stdout)
    # A crashed import/syntax error is not a killed behavioral guard.
    genuine_failure = result.returncode == 1 and ('AssertionError' in result.stdout or 'ERR_ASSERTION' in result.stdout)
    passed = genuine_failure if mutant else result.returncode == 0
    summaries = [line for line in result.stdout.splitlines() if re.search(r'\d+ (failed|passed)|[ℹ#] (tests|pass|fail) ', line)]
    row = {'name': name, 'mutant': mutant, 'command': command, 'cwd': str(cwd),
           'exit_code': result.returncode, 'guard_result': 'KILLED' if mutant and passed else 'PASS' if passed else 'FAILED',
           'summary': summaries[-8:], 'log': str(HERE / (name + '.log'))}
    results.append(row)
    print(json.dumps(row), flush=True)
    (HERE / 'results.json').write_text(json.dumps(results, indent=2) + '\n')
    if not passed:
        raise RuntimeError(f'{name}: invalid control or surviving mutant; see own log')


selectors = ('unit_local_problem or uses_frozen_settings or explicitly_preserve_locality '
             'or real_canonical_script or without_the_store_consent or busy_engine')
control = HERE / 'voice-control.py'
shutil.copyfile(source, control)
probe = ROOT / 'tests/e2e/private_onboard_probe.py'
run('PY-control', [sys.executable, str(probe), str(control), selectors])
python_mutants = [
    ('PY1-cloud-locality-bypass', 'return None if is_local_voice_base(base) else "not_local"', 'return None',
     'unit_local_problem'),
    ('PY2-retain-audio-default-on', 'retain_allowed=settings.onboard_retain_audio is True', 'retain_allowed=True',
     'uses_frozen_settings'),
    ('PY3-redirect-locality-downgraded', 'local_only=True', 'local_only=False', 'explicitly_preserve_locality'),
    ('PY4-force-canonical-loader-to-fallback', 'def load_script() -> ConsultScript:',
     'def load_script() -> ConsultScript:\n    return FALLBACK', 'real_canonical_script'),
    ('PY5-save-answers-without-the-store-consent', 'if not rc.consent.allowed("store"):\n        return False',
     'if False:\n        return False', 'without_the_store_consent'),
    ('PY6-busy-engine-marked-down-for-everyone', 'if isinstance(data, dict) and data.get("busy") is True:',
     'if False:', 'busy_engine'),
]
for name, old, new, selector in python_mutants:
    text = source.read_text()
    assert text.count(old) == (2 if name.startswith('PY3') else 1), name
    private = HERE / (name + '.py')
    private.write_text(text.replace(old, new))
    run(name, [sys.executable, str(probe), str(private), selector], mutant=True)

js_files = ['static/kit/balm.js', 'tests/js/onboard_glue.test.js', 'tests/js/kit/domstub.mjs']
js_files += [str(path.relative_to(ROOT)) for path in (ROOT / 'static/shell').glob('*') if path.is_file()]


def js_tree(name, mutation=None):
    directory = HERE / name
    directory.mkdir(exist_ok=True)
    for filename in js_files:
        destination = directory / filename
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / filename, destination)
    if mutation:
        old, new = mutation
        path = directory / 'static/shell/app.js'
        text = path.read_text()
        assert text.count(old) == 1, name
        path.write_text(text.replace(old, new))
    return directory


control_dir = js_tree('JS-control')
run('JS-control', [NODE, '--test', 'tests/js/onboard_glue.test.js'], cwd=control_dir)
js_mutants = [
    ('JS1-skip-trusts-optimistic-response',
     "await request('/api/onboard/skip', { method: 'POST', body: {} });\n      if (!dead) await show(await readState());",
     "await request('/api/onboard/skip', { method: 'POST', body: {} });\n      if (!dead) await show({ state: 'done' });"),
    ('JS2-ignore-apply-readback-mismatch',
     "if (report.state_hash && saved.state_hash !== report.state_hash) throw new Error('Setup could not be confirmed');",
     '// MUTANT: ignores actual server readback mismatch'),
    ('JS3-ignore-stale-art-generation',
     "if (dead || generation !== epoch || (result && result.destroyed)) return;",
     "if (dead) return;"),
    ('JS4-skip-everything-without-asking',
     "if (!yes || dead) return;\n    }\n    await skipAll();",
     "if (dead) return;\n    }\n    await skipAll();"),
    ('JS5-escape-on-the-welcome-skips-all-of-onboarding',
     "run(() => advance('art', 'consult'));\n      });",
     "skipAll();\n      });"),
    ('JS6-setup-screen-ignores-the-profile-the-server-kept',
     "if (!profile) profile = await savedProfile();",
     "// MUTANT: a reload at setup forgets the answers"),
]
for name, old, new in js_mutants:
    directory = js_tree(name, (old, new))
    run(name, [NODE, '--test', 'tests/js/onboard_glue.test.js'], cwd=directory, mutant=True)
shared_after = {str(source): hashlib.sha256(source.read_bytes()).hexdigest(),
                'static/shell/app.js': hashlib.sha256((ROOT / 'static/shell/app.js').read_bytes()).hexdigest()}
assert shared_before == shared_after, 'shared source changed during private mutation run'
(HERE / 'source-binding.json').write_text(json.dumps(shared_before, indent=2) + '\n')
print(json.dumps({'pass': True, 'controls': sum(not r['mutant'] for r in results),
                  'killed': sum(r['mutant'] for r in results), 'shared_source_unchanged': True}))
