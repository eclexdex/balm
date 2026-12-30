"""Transferable offline TLS/skip-host-packages regressions; ROOT is candidate-derived.

Put this file at tests/deploy/test_install_tls_preserve.py in the candidate.
All invocations use DESTDIR + BALM_SKIP_VENV, no host actions/package installs.
"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / 'deploy'
sys.path.insert(0, str(ROOT))
from deploy import release

REQUIRED_HOST = ('python3.12', 'nginx', 'openssl', 'sqlite3', 'tesseract', 'fail2ban-client',
                 'ufw', 'rsync', 'curl', 'getent', 'groupadd', 'useradd', 'runuser', 'systemctl')


class SafeEnv(dict):
    def __repr__(self):
        return '<synthetic environment values omitted>'


@pytest.fixture
def layout(tmp_path):
    source = tmp_path / 'source'
    names = ['balm/__init__.py', 'balm/core/__init__.py', 'balm/core/config.py',
             'deploy/validate.py', 'requirements.lock']
    for name in names:
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / name).read_bytes())
    paths = tmp_path / 'reviewed.txt'
    paths.write_text('\n'.join(names) + '\n')
    archive = tmp_path / 'synthetic-code.tar.gz'
    release.build(source, archive, paths, 'a' * 40)
    root = tmp_path / 'root'
    override = tmp_path / 'synthetic-override.sh'
    override.write_text('BALM_DOMAIN="balm.example.org"\nBALM_AI_BASE=""\n'
                        'BALM_AI_KEY_FILE=""\nBALM_LIT_BASE=""\nBALM_AI_ALLOWLIST=""\n')
    env = SafeEnv({k: v for k, v in os.environ.items() if not k.startswith('BALM_') and k != 'PYTHONPATH'})
    env.update(DESTDIR=str(root), BALM_SKIP_VENV='1', BALM_PYTHON=sys.executable,
               BALM_ENV_OVERRIDE_FILE=str(override), PYTHONDONTWRITEBYTECODE='1')
    return root, env, archive


def invoke(layout, **flags):
    root, env, archive = layout
    env = SafeEnv({**env, **flags})
    result = subprocess.run(['/bin/bash', str(KIT / 'install.sh'), '--tarball', str(archive),
                             '--sha256', hashlib.sha256(archive.read_bytes()).hexdigest()],
                            cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    return result


@pytest.mark.parametrize('kind', ['regular', 'symlink', 'existing-balm-name'])
def test_preservation_does_not_change_tls_or_enable_links(layout, kind):
    root, _env, _archive = layout
    available = root / 'etc/nginx/sites-available'
    enabled = root / 'etc/nginx/sites-enabled'
    available.mkdir(parents=True)
    enabled.mkdir(parents=True)
    site = available / ('balm.conf' if kind == 'regular' else 'balm')
    original = b'# SYNTHETIC existing balm TLS cert/options/ACME extras\n'
    site.write_bytes(original)
    site.chmod(0o640)
    if kind == 'symlink':
        (available / 'balm.conf').symlink_to('balm')
    link = enabled / 'balm'
    link.symlink_to('../sites-available/' + site.name)
    old_target = os.readlink(link)
    for _ in range(2):
        result = invoke(layout, BALM_PRESERVE_NGINX='1')
        assert result.returncode == 0, result.stdout + result.stderr
        assert site.read_bytes() == original
        assert site.stat().st_mode & 0o777 == 0o640
        assert os.readlink(link) == old_target
        assert not (enabled / 'balm.conf').exists()
        if kind == 'existing-balm-name':
            assert not (available / 'balm.conf').exists()
        candidate = root / 'usr/local/lib/balm-ops/nginx/balm-site.conf.candidate'
        assert 'server_name balm.example.org;' in candidate.read_text()
        assert 'http://127.0.0.1:8700' in candidate.read_text()


def test_default_layout_still_generates_site_and_preserves_ops_extras(layout):
    root, _env, _archive = layout
    extra = root / 'usr/local/lib/balm-ops/operator-extra.note'
    extra.parent.mkdir(parents=True)
    extra.write_bytes(b'SYNTHETIC_KEEP\n')
    result = invoke(layout)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (root / 'etc/nginx/sites-available/balm.conf').is_file()
    assert (root / 'etc/nginx/sites-enabled/balm.conf').is_symlink()
    assert extra.read_bytes() == b'SYNTHETIC_KEEP\n'
    assert '[fake-root] skip: apt-get update' in result.stdout
    assert 'systemctl start' not in result.stdout and 'systemctl enable' not in result.stdout


@pytest.mark.parametrize('flag', ['BALM_PRESERVE_NGINX', 'BALM_SKIP_HOST_PACKAGES'])
@pytest.mark.parametrize('value', ['', 'yes', '2'])
def test_invalid_options_refuse_before_layout_or_host_steps(layout, flag, value):
    root, _env, _archive = layout
    result = invoke(layout, **{flag: value})
    assert result.returncode != 0
    assert flag in result.stderr
    assert not (root / 'opt').exists()
    assert 'apt-get' not in result.stdout and 'systemctl' not in result.stdout


def host_path(layout, missing=None):
    root, env, _archive = layout
    binaries = root.parent / 'fixture-bin'
    binaries.mkdir()
    # Only these explicit real filesystem utilities are available. Missing
    # prerequisite cannot accidentally resolve from the operator's normal PATH.
    for name in ('dirname', 'date', 'mkdir', 'chmod', 'cp', 'find', 'chown', 'ln', 'rsync', 'cat'):
        actual = shutil.which(name)
        assert actual is not None, 'fixture environment missing ' + name
        (binaries / name).symlink_to(actual)
    for name in REQUIRED_HOST:
        if name == missing or (binaries / name).exists():
            continue
        stub = binaries / name
        if name == 'python3.12':
            stub.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$FIXTURE_HOST_PROBE_LOG"\n'
                            '[ "${FIXTURE_FAIL_MODULE:-}" != "$2" ] || exit 42\nexit 0\n')
        else:
            stub.write_text('#!/bin/bash\nexit 0\n')
        stub.chmod(0o700)
    if missing and (binaries / missing).exists():
        (binaries / missing).unlink()
    env.update(PATH=str(binaries), FIXTURE_HOST_PROBE_LOG=str(root.parent / 'host-probes.log'))


def test_skip_packages_checks_prerequisites_without_apt_or_venv_install(layout):
    root, _env, _archive = layout
    host_path(layout)
    result = invoke(layout, BALM_SKIP_HOST_PACKAGES='1', BALM_PRESERVE_NGINX='1')
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'apt-get' not in result.stdout
    assert (root.parent / 'host-probes.log').read_text().splitlines() == ['-m venv --help', '-m ensurepip --version']
    assert not (root / 'opt/balm/current/.venv').exists()


@pytest.mark.parametrize('missing', ['python3.12', 'tesseract', 'systemctl'])
def test_skip_packages_missing_executable_refuses_before_layout(layout, missing):
    root, _env, _archive = layout
    host_path(layout, missing=missing)
    result = invoke(layout, BALM_SKIP_HOST_PACKAGES='1')
    assert result.returncode != 0
    assert not (root / 'opt').exists()
    assert 'apt-get' not in result.stdout and 'systemctl stop' not in result.stdout


@pytest.mark.parametrize('module', ['venv', 'ensurepip'])
def test_skip_packages_unusable_python_module_refuses_before_layout(layout, module):
    root, env, _archive = layout
    host_path(layout)
    env['FIXTURE_FAIL_MODULE'] = module
    result = invoke(layout, BALM_SKIP_HOST_PACKAGES='1')
    assert result.returncode != 0
    assert not (root / 'opt').exists()
    assert 'apt-get' not in result.stdout


def test_preservation_refuses_candidate_symlink_without_touching_its_target(layout):
    root, _env, _archive = layout
    site = root / 'etc/nginx/sites-available/balm'
    site.parent.mkdir(parents=True)
    original = b'# SYNTHETIC preserved TLS target\n'
    site.write_bytes(original)
    candidate = root / 'usr/local/lib/balm-ops/nginx/balm-site.conf.candidate'
    candidate.parent.mkdir(parents=True)
    candidate.symlink_to(site)
    result = invoke(layout, BALM_PRESERVE_NGINX='1')
    assert result.returncode != 0
    assert site.read_bytes() == original
    assert candidate.is_symlink()
