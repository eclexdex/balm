"""Evidence format regressions. All PNGs/events here are generated synthetic fixtures."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys

from PIL import Image
import pytest

ROOT = Path(__file__).resolve().parents[2]
VERIFIER = ROOT / 'tmp/ONB-GLUE-A/verify_artifacts.py'


def evidence(tmp_path):
    script = tmp_path / 'verify_artifacts.py'
    shutil.copyfile(VERIFIER, script)
    shots = []
    for i in range(8):
        shot = tmp_path / f'synthetic-{i}.png'
        Image.new('RGB', (390 if i == 0 else 1280, 900), '#001c10').save(shot)
        shots.append(str(shot))
    rows = [{'seq': n, 'action': 'onboard.turn'} for n in (5, 4, 3)]
    pages = [
        {'events': [{'type': 'group', 'items': rows[:2]}],
         'page': {'has_more': True, 'next_before_seq': 4}},
        {'events': rows[2:], 'page': {'has_more': False, 'next_before_seq': None}},
    ]
    result = {'pass': True, 'errors': [], 'csp': [], 'external': [],
              'checks': ['synthetic-check'], 'shots': shots, 'audit': rows,
              # Admin verifies the global chain; subject history is only a subset.
              'auditVerify': {'ok': True, 'checked': 9, 'first_bad_seq': None}}
    return script, result, pages


def run(script, result, pages):
    here = script.parent
    (here / 'e2e-result.json').write_text(json.dumps(result))
    (here / 'audit-endpoint.json').write_text(json.dumps(pages))
    return subprocess.run([sys.executable, str(script)], capture_output=True, text=True)


def test_shots_paginated_groups_and_global_chain_count(tmp_path):
    script, result, pages = evidence(tmp_path)
    proc = run(script, result, pages)
    assert proc.returncode == 0, proc.stderr
    manifest = json.loads((tmp_path / 'artifact-manifest.json').read_text())
    assert manifest['audit_rows'] == 3
    assert manifest['audit_pages'] == 2
    assert manifest['audit_verify']['checked'] == 9
    assert len(manifest['shots']) == 8
    assert all(len(s['sha256']) == 64 for s in manifest['shots'])


@pytest.mark.parametrize('corruption', [
    'unterminated', 'missing-terminal-flag', 'duplicate-seq', 'short-chain',
    'failed-chain', 'missing-page', 'duplicate-shot', 'missing-shot', 'page-error',
])
def test_corrupt_or_incomplete_evidence_is_rejected(tmp_path, corruption):
    script, result, pages = evidence(tmp_path)
    if corruption == 'unterminated':
        pages[-1]['page']['has_more'] = True
    elif corruption == 'missing-terminal-flag':
        del pages[-1]['page']['has_more']
    elif corruption == 'duplicate-seq':
        pages[-1]['events'][0]['seq'] = 5
    elif corruption == 'short-chain':
        result['auditVerify']['checked'] = 2
    elif corruption == 'failed-chain':
        result['auditVerify']['ok'] = False
    elif corruption == 'missing-page':
        pages = []
    elif corruption == 'duplicate-shot':
        result['shots'][-1] = result['shots'][0]
    elif corruption == 'missing-shot':
        Path(result['shots'][0]).unlink()
    elif corruption == 'page-error':
        result['errors'] = ['synthetic page failure']
    assert run(script, result, pages).returncode != 0
