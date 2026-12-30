from pathlib import Path
from deploy import release

ROOT=Path(__file__).resolve().parents[2]


def test_spatial_assets_and_review_support_are_in_the_real_allowlist():
    listed=(ROOT/'deploy/release-paths.txt').read_text().splitlines()
    expected=['static/lanes/swarm/'+name+ext for name in ['challenge','compare','review','spatial'] for ext in ['.js','.css']]
    expected+=['static/lanes/swarm/vendor/'+f for f in ('three.module.min.js','three.core.min.js','THREE-LICENSE')]
    expected+=['balm/lanes/swarm/engine/'+f+'.py' for f in ['chronicle','alternate']]
    for name in expected:
        assert listed.count(name)==1 and release.allowed(name) and (ROOT/name).is_file(),name
    assert not release.allowed('static/lanes/swarm/vendor/OTHER-LICENSE')
    assert not release.allowed('static/other/THREE-LICENSE')
    assert 'MIT License' in (ROOT/'static/lanes/swarm/vendor/THREE-LICENSE').read_text()
