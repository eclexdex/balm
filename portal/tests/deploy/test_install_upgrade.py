"""Installer/upgrade/rollback and firewall fake-root gates; no host mutations."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from deploy import release

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / "deploy"


class SafeEnv(dict):
    def __repr__(self):
        return "<subprocess environment values omitted>"


def make_release(tmp_path, label):
    source = tmp_path / ("source-" + label)
    names = ["balm/__init__.py", "balm/core/__init__.py", "balm/core/config.py", "deploy/validate.py", "requirements.lock"]
    for name in names:
        dest = source / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((ROOT / name).read_bytes())
    (source / "balm/__init__.py").write_text((source / "balm/__init__.py").read_text() + "\n# synthetic release " + label + "\n")
    paths = tmp_path / (label + "-reviewed.txt")
    paths.write_text("\n".join(names) + "\n")
    archive = tmp_path / (label + ".tar.gz")
    release.build(source, archive, paths, "a" * 40)
    return archive, hashlib.sha256(archive.read_bytes()).hexdigest()


def invoke(script, *args, env):
    return subprocess.run(["bash", str(KIT / script), *map(str, args)], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=120)


@pytest.fixture
def fake_env(tmp_path):
    root = tmp_path / "root"
    override = tmp_path / "synthetic-ops.conf"
    override.write_text('BALM_SKIP_VENV="1"\nBALM_AI_BASE=""\nBALM_LIT_BASE=""\nBALM_AI_ALLOWLIST=""\nBALM_AI_KEY_FILE=""\n')
    env = SafeEnv({**os.environ, "DESTDIR": str(root), "BALM_SKIP_VENV": "1", "BALM_PYTHON": sys.executable,
                   "BALM_ENV_OVERRIDE_FILE": str(override), "PYTHONDONTWRITEBYTECODE": "1"})
    env.pop("PYTHONPATH", None)
    return root, env


def test_first_install_reinstall_upgrade_and_exact_rollback(tmp_path, fake_env):
    root, env = fake_env
    first, first_sha = make_release(tmp_path, "first")
    installed = invoke("install.sh", "--tarball", first, "--sha256", first_sha, env=env)
    assert installed.returncode == 0, installed.stdout + installed.stderr
    current = root / "opt/balm/current"
    old = current.resolve()
    assert old.is_dir() and old.parent == root / "opt/balm/releases"
    config = root / "etc/balm/balm.env"
    config.write_text(config.read_text() + '\n# synthetic operator-preserved line\n')
    again = invoke("install.sh", "--tarball", first, "--sha256", first_sha, env=env)
    assert again.returncode == 0, again.stdout + again.stderr
    assert current.resolve() == old
    assert "operator-preserved" in config.read_text()
    second, second_sha = make_release(tmp_path, "second")
    upgraded = invoke("install.sh", "--tarball", second, "--sha256", second_sha, env=env)
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    new = current.resolve()
    assert old != new and old.is_dir()
    assert not (old / "current").exists() and not (new / "current").exists()
    unit = root / "etc/systemd/system/balm-portal.service"
    assert unit.read_bytes() == (KIT / "systemd/balm-portal.service").read_bytes()
    assert "BALM_APP_MODULE" not in unit.read_text()
    assert root.joinpath("var/lib/balm").stat().st_mode & 0o777 == 0o700
    assert config.stat().st_mode & 0o777 == 0o640
    # No key: a guarded service start or rollback may not mutate current/start.
    invalid = invoke("start-services.sh", env=env)
    assert invalid.returncode != 0
    assert "systemctl" not in invalid.stdout
    missing = invoke("rollback.sh", "--to", old.name, "--confirm", env=env)
    assert missing.returncode != 0 and current.resolve() == new
    for name in ("master.key", "backup.key"):
        key = root / "etc/balm" / name
        key.write_bytes(os.urandom(32))
        key.chmod(0o400)
    rollback = invoke("rollback.sh", "--to", old.name, "--confirm", env=env)
    assert rollback.returncode == 0, rollback.stdout + rollback.stderr
    assert current.resolve() == old
    start = invoke("start-services.sh", env=env)
    assert start.returncode == 0, start.stdout + start.stderr
    assert start.stdout.index("validated") < start.stdout.index("systemctl enable")


def test_checksum_mismatch_and_injected_code_cannot_activate(tmp_path, fake_env):
    root, env = fake_env
    archive, checksum = make_release(tmp_path, "guard")
    bad = invoke("install.sh", "--tarball", archive, "--sha256", "0" * 64, env=env)
    assert bad.returncode != 0 and not (root / "opt/balm/current").exists()
    releases = root / "opt/balm/releases"
    release.unpack(archive, releases, checksum)
    # The release root must be traversable by the service user (0755), not mkdtemp's 0700.
    for entry in releases.iterdir():
        if entry.is_dir() and not entry.name.startswith('.'):
            assert oct(entry.stat().st_mode & 0o777) == '0o755', entry
    selected = next(p for p in releases.iterdir() if not p.name.startswith("."))
    (selected / "balm/injected.py").write_text("# synthetic unreviewed source\n")
    with pytest.raises(ValueError, match="membership|unexpected"):
        release.switch(selected, root / "opt/balm/current")


@pytest.mark.parametrize("source,expected", [("192.0.2.10 43210 22", 1), ("198.18.0.10 43210 22", 0), ("", 1)])
def test_firewall_guard_precedes_every_mutation(fake_env, source, expected):
    _root, env = fake_env
    env = {**env, "SSH_CLIENT": source, "SSH_CONNECTION": ""}
    result = invoke("ufw.sh", "--dry-run", env=env)
    assert result.returncode == expected, result.stdout + result.stderr
    if expected:
        assert "ufw --force reset" not in result.stdout
    else:
        assert result.stdout.index("validated") < result.stdout.index("ufw --force reset")
        assert "allow 8700" not in result.stdout and "allow 22/tcp" not in result.stdout


def test_release_policy_rejects_secret_and_traversal_names_before_reading():
    for name in ("deploy/master.key", "balm/user.db", "deploy/.env", "../secret.py", "/balm/x.py", "balm/fixtures/patient.py", "seats/transcript.py", "tmp/run.py"):
        assert not release.allowed(name)
