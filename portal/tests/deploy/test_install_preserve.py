"""Installer copy is non-destructive; synthetic paths only."""
from pathlib import Path
import re

from test_install_upgrade import fake_env, invoke, make_release

ROOT = Path(__file__).resolve().parents[2]


def test_install_preserves_preexisting_operator_ops_file(tmp_path, fake_env):
    root, env = fake_env
    preserved = root / "usr/local/lib/balm-ops/operator-preserved.note"
    preserved.parent.mkdir(parents=True)
    preserved.write_bytes(b"SYNTHETIC_OPERATOR_KEEP\n")
    archive, checksum = make_release(tmp_path, "preserve")
    result = invoke("install.sh", "--tarball", archive, "--sha256", checksum, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert preserved.read_bytes() == b"SYNTHETIC_OPERATOR_KEEP\n"
    assert (preserved.parent / "ops.py").read_bytes() == (ROOT / "deploy/ops.py").read_bytes()



def test_installer_ops_copy_does_not_request_destination_deletion():
    source = (ROOT / "deploy/install.sh").read_text()
    # A source-policy witness, not permission to execute a destructive baseline.
    assert not re.search(r"(?m)^\s*rsync\s+[^\n]*--delete", source), (
        "installer must preserve destination extras, not request directory deletion"
    )
