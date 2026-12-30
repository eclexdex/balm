"""Real strict restore drill from the exact extracted production allowlist."""
import json
from pathlib import Path
import subprocess
import sys

from deploy import release

ROOT = Path(__file__).resolve().parents[2]


def test_strict_drill_from_exact_extracted_package_without_qa(tmp_path):
    paths = ROOT / "deploy/release-paths.txt"
    names = {name for name in paths.read_text().splitlines() if name and not name.startswith("#")}
    archive = tmp_path / "synthetic-exact-package.tar.gz"
    release.build(ROOT, archive, paths, "a" * 40)
    checksum = release.digest(archive.read_bytes())
    manifest, contents = release.archive_contents(archive, checksum)
    assert set(contents) == names
    assert "balm/testing.py" not in contents
    for name in ("deploy/ops.py", "deploy/selftest_fixture.py", "deploy/app_probe.py",
                 "static/brand/brand-hero.png", "static/kit/balm-logo.css",
                 "balm/core/upload_sink.py", "balm/lanes/lifecycle.py"):
        assert contents[name] == (ROOT / name).read_bytes()
    assert release.digest(contents["static/brand/brand-hero.png"]) == (
        "4f3d712a4445531b109d4e4a9bcaaf2e9cd9301090a787207f3111df6514655f")
    releases = tmp_path / "releases"
    release.unpack(archive, releases, checksum)
    identity = manifest["source_commit"][:12] + "-" + release.digest(release.encoded(manifest))[:16]
    extracted = releases / identity
    assert release.verify_tree(extracted) == manifest
    assert not (extracted / "balm/testing.py").exists()
    for name, content in contents.items():
        assert (extracted / name).read_bytes() == content
        assert (extracted / name).stat().st_mode & 0o777 == manifest["files"][name]["mode"]
    drill_temp = tmp_path / "drill-temp"
    drill_temp.mkdir(mode=0o700)
    empty_root = tmp_path / "empty-ops-root"
    empty_root.mkdir(mode=0o700)
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    # A clean environment and fake root forbid inherited endpoints and host
    # /etc/balm/balm.env reads. No CLI, ASGI, crypto or verifier is shimmed.
    env = {"PATH": str(Path(sys.executable).parent) + ":/usr/bin:/bin:/usr/sbin:/sbin",
           "HOME": str(home), "TMPDIR": str(drill_temp), "DESTDIR": str(empty_root),
           "BALM_PYTHON": sys.executable, "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run(["bash", str(extracted / "deploy/restore-drill.sh"), "--selftest", "--strict"],
                            cwd=extracted, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    for expected in ("audit_rows=25 blobs=2 encrypted=true",
                     "app audit-verify ok=true checked=25 first_bad_seq=-",
                     "real blob-verify decrypts=2",
                     "real ASGI app: session=401 login=200 headers=single",
                     "audit mutant killed: independent=reject app_exit=1 first_bad_seq=1",
                     "DRILL PASS: real snapshot, mirror, decrypts, ASGI, both mutant verifiers"):
        assert expected in result.stdout
    assert not list(drill_temp.iterdir())
    assert release.verify_tree(extracted) == manifest
    assert json.loads((extracted / release.MANIFEST).read_text()) == manifest
