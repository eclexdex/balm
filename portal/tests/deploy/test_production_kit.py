"""Offline regression gates; fixtures are generated here, never operator data."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy"


def run(*args, env=None):
    return subprocess.run([str(a) for a in args], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=120)


@pytest.fixture
def real_data(tmp_path):
    from balm.core import audit, crypto, db
    key = tmp_path / "synthetic-master.key"
    key.write_bytes(os.urandom(32))
    key.chmod(0o400)
    data = tmp_path / "data"
    data.mkdir(mode=0o700)
    crypto.configure(str(key))
    db.open(data / "balm.db")
    audit.configure(str(data))
    for n in range(3):
        audit.record(None, "fixture.created", meta={"n": n}, ip="192.0.2.5")
    db.close_all()
    yield data
    db.close_all()


def test_independent_verifier_uses_real_schema(real_data):
    result = run(sys.executable, DEPLOY / "verify_audit_chain.py", real_data / "balm.db")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "checked=3" in result.stdout


def test_unit_has_concrete_entry_and_no_implicit_proxy_trust():
    unit = (DEPLOY / "systemd/balm-portal.service").read_text()
    assert "${BALM_APP_MODULE}" not in unit
    assert "deploy.asgi:app" in unit
    assert "--no-proxy-headers" in unit
    assert "ExecStartPre=" in unit


def test_nginx_never_logs_raw_request_or_path():
    conf = (DEPLOY / "nginx/balm-site.conf.in").read_text()
    fmt = conf.split("log_format", 1)[1].split(";", 1)[0]
    for value in ("$request", "$uri", "$args", "$http_referer", "$http_user_agent"):
        assert value not in fmt
    assert "error_log /dev/null" in conf
    assert "$proxy_add_x_forwarded_for" not in conf
    assert "X-Forwarded-For   $remote_addr" in conf
    assert "add_header" not in conf


def test_release_rejects_unreviewed_data_and_embeds_manifest(tmp_path):
    source = tmp_path / "source"
    for name in ("balm", "static", "deploy"):
        (source / name).mkdir(parents=True)
    (source / "balm/__init__.py").write_text("# synthetic code\n")
    (source / "static/app.js").write_text("// synthetic\n")
    (source / "deploy/install.sh").write_text("#!/bin/bash\n")
    (source / "requirements.lock").write_text("# synthetic\n")
    for name in ("balm/fixture.db", "deploy/backup.key", "static/qa.json", "deploy/.env"):
        (source / name).write_text("SYNTHETIC_EXCLUDED_SENTINEL")
    archive = tmp_path / "release.tar.gz"
    reviewed = source / "reviewed.txt"
    reviewed.write_text("balm/__init__.py\nstatic/app.js\ndeploy/install.sh\nrequirements.lock\n")
    result = run("bash", DEPLOY / "make-release.sh", "--src", source, "--out", archive,
                 "--source-commit", "a" * 40, "--paths", reviewed)
    assert result.returncode == 0, result.stdout + result.stderr
    with tarfile.open(archive) as tar:
        names = tar.getnames()
        assert "RELEASE-MANIFEST.json" in names
        assert "balm/__init__.py" in names
        assert not any(n in names for n in ("balm/fixture.db", "deploy/backup.key", "static/qa.json", "deploy/.env"))


def test_first_install_does_not_require_preexisting_environment(tmp_path):
    env = {**os.environ, "DESTDIR": str(tmp_path / "root"), "BALM_SKIP_VENV": "1"}
    env.pop("BALM_ENV_OVERRIDE_FILE", None)
    result = run("bash", DEPLOY / "install.sh", "--dry-run", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "systemctl start" not in result.stdout
    assert "systemctl enable" not in result.stdout


def _git_source(tmp_path):
    source = tmp_path / "src"
    for name in ("balm", "deploy"):
        (source / name).mkdir(parents=True)
    (source / "balm/__init__.py").write_text("# synthetic\n")
    (source / "requirements.lock").write_text("# synthetic\n")
    (source / "deploy/release-paths.txt").write_text("balm/__init__.py\nrequirements.lock\n")
    g = lambda *a: run("git", "-C", source, *a)
    g("init", "-q", "-b", "main")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init", "--allow-empty")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "src")
    bare = tmp_path / "origin.git"
    run("git", "init", "-q", "--bare", bare)
    g("remote", "add", "origin", str(bare))
    return source, g


def test_make_release_records_repo_and_tag_and_refuses_unpushed(tmp_path):
    source, g = _git_source(tmp_path)
    archive = tmp_path / "r1.tar.gz"
    result = run("bash", DEPLOY / "make-release.sh", "--src", source, "--out", archive)
    assert result.returncode != 0 and "not on origin" in result.stdout + result.stderr
    g("tag", "prod-test")
    g("push", "-q", "origin", "main", "prod-test")
    result = run("bash", DEPLOY / "make-release.sh", "--src", source, "--out", archive)
    assert result.returncode == 0, result.stdout + result.stderr
    with tarfile.open(archive) as tar:
        manifest = json.load(tar.extractfile("RELEASE-MANIFEST.json"))
    assert manifest["source_tag"] == "prod-test"
    assert manifest["source_repo"].endswith("origin.git")
    (source / "balm/__init__.py").write_text("# hotpatched\n")
    result = run("bash", DEPLOY / "make-release.sh", "--src", source, "--out", tmp_path / "r2.tar.gz")
    assert result.returncode != 0 and "uncommitted" in result.stdout + result.stderr
