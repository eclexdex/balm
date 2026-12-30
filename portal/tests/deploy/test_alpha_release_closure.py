"""New alpha rollout module must be present in the actual reviewed release.

Generated fixtures only. This tests artifact closure, not target readiness.
"""
from pathlib import Path
import hashlib
import importlib.util
import json
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
NEW_MODULE = "balm/lanes/genomics/availability.py"


def _release():
    spec = importlib.util.spec_from_file_location("alpha_reviewed_release", ROOT / "deploy/release.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("release module is not loadable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reviewed_membership_includes_alpha_genomics_guard():
    assert (ROOT / NEW_MODULE).is_file()
    paths = {x for x in (ROOT / "deploy/release-paths.txt").read_text().splitlines()
             if x and not x.startswith("#")}
    assert NEW_MODULE in paths, "new production producer guard is absent from reviewed release membership"
    assert "balm/testing.py" not in paths
    assert not _release().allowed("balm/testing.py")


def test_real_extracted_archive_imports_and_enforces_genomics_boundary(tmp_path):
    release = _release()
    archive = tmp_path / "synthetic-closure.tar.gz"
    # Deliberate fixture commit, not an assertion that the working tree is committed.
    release.build(ROOT, archive, ROOT / "deploy/release-paths.txt", "0" * 40)
    _, contents = release.archive_contents(archive, hashlib.sha256(archive.read_bytes()).hexdigest())
    extract = tmp_path / "verified-extracted"
    extract.mkdir()
    for name, body in contents.items():
        path = extract / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    script = r'''
import json, pathlib, sys
from types import SimpleNamespace
root=pathlib.Path(sys.argv[1]).resolve()
sys.path.insert(0,str(root))
import balm.lanes.genomics.routes
from balm.lanes.genomics.availability import capability, require_available
from balm.core.web import ApiError
status=capability(SimpleNamespace(env='prod'))
if status.get('available') is not False or status.get('status')!='coming_soon':
    raise RuntimeError('archive does not expose the deferred capability honestly')
try:
    require_available(SimpleNamespace(env='prod'))
except ApiError as exc:
    if exc.code!='feature_unavailable' or exc.status!=503:
        raise RuntimeError('wrong production refusal') from exc
else:
    raise RuntimeError('production availability guard did not refuse')
origins={name:str(pathlib.Path(mod.__file__).resolve()) for name,mod in tuple(sys.modules.items())
         if (name=='balm' or name.startswith('balm.')) and getattr(mod,'__file__',None)}
if not origins or any(not pathlib.Path(p).is_relative_to(root) for p in origins.values()):
    raise RuntimeError('source fallback instead of actual extracted package')
print(json.dumps({'production_refused':True,'status':status['status'],'origins':origins}))
'''
    result = subprocess.run([sys.executable, "-I", "-c", script, str(extract)],
                            cwd=extract, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    proof = json.loads(result.stdout)
    assert proof["production_refused"] is True
    assert "balm.lanes.genomics.availability" in proof["origins"]
