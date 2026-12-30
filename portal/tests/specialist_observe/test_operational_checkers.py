"""Cross-zone operational checker gaps using only generated roots/stubbed network."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_healthcheck_refuses_corruption_without_raw_sqlite_diagnostic(tmp_path, sensitive, no_leak, record_property):
    sqlite_cli = shutil.which('sqlite3')
    assert sqlite_cli, 'sqlite3 prerequisite missing; this is not a passed proof'
    data = tmp_path / 'data'
    data.mkdir()
    database = data / 'balm.db'
    # A real SQLite integrity diagnostic contains its table name. Never substitute
    # a made-up SQLite response for this generated-database counterexample.
    with closing(sqlite3.connect(database)) as con, con:
        con.execute('CREATE TABLE "' + sensitive.clinical + '" (n INT)')
        con.execute('INSERT INTO "' + sensitive.clinical + '" VALUES(NULL)')
        con.execute('PRAGMA writable_schema=ON')
        con.execute("UPDATE sqlite_master SET sql=replace(sql, 'n INT)', 'n INT NOT NULL)') WHERE type='table'")
    safe_env = {'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'HOME': str(tmp_path), 'TMPDIR': str(tmp_path)}
    prerequisite = subprocess.run([sqlite_cli, '-init', '/dev/null', str(database), 'PRAGMA quick_check;'],
                                  env=safe_env, capture_output=True, text=True, timeout=5)
    assert prerequisite.returncode == 0 and sensitive.clinical in prerequisite.stdout, 'real SQLite corruption fixture is not qualified'
    readonly = subprocess.run([sqlite_cli, '-init', '/dev/null', 'file:' + str(database) + '?mode=ro', 'PRAGMA quick_check;'],
                              env=safe_env, capture_output=True, text=True, timeout=5)
    assert readonly.returncode == 0 and sensitive.clinical in readonly.stdout, 'exact read-only SQLite fixture is not qualified'
    fixture = tmp_path / 'public-synthetic-override.conf'
    fixture.write_text('BALM_DB_PATH="' + str(database) + '"\nBALM_DATA_DIR="' + str(data) + '"\nBALM_BIND_PORT=8700\n')
    fake_root = tmp_path / 'fake-root'
    fake_root.mkdir()
    bin_dir = tmp_path / 'synthetic-bin'
    bin_dir.mkdir()
    # The real health script runs, but absolutely no HTTP call or system query
    # outside generated data is permitted. Stub only listener/disk inputs.
    (bin_dir / 'curl').write_text('#!/bin/sh\nprintf 401\n')
    (bin_dir / 'df').write_text('#!/bin/sh\nprintf "Filesystem Size Used Avail Capacity Mounted\\nsynthetic 1G 1M 999M 1%% synthetic\\n"\n')
    (bin_dir / 'sqlite3').write_text('#!/bin/sh\nexec ' + sqlite_cli + ' -init /dev/null "$@"\n')
    for path in bin_dir.iterdir():
        path.chmod(0o700)
    env = dict(safe_env, DESTDIR=str(fake_root), BALM_ENV_OVERRIDE_FILE=str(fixture),
               PATH=str(bin_dir) + ':' + safe_env['PATH'])
    completed = subprocess.run(['bash', str(ROOT / 'deploy/health-check.sh')], cwd=ROOT,
                               env=env, capture_output=True, text=True, timeout=10)
    record_property('child_exit', completed.returncode)
    record_property('stdout_has_diagnostic', sensitive.clinical in completed.stdout)
    record_property('stderr_has_diagnostic', sensitive.clinical in completed.stderr)
    record_property('has_sqlite_check', 'sqlite quick_check' in completed.stdout)
    record_property('stderr_is_env_warning', 'using kit template values' in completed.stderr)
    record_property('stderr_mentions_denied', 'denied' in completed.stderr.lower())
    assert completed.returncode == 1
    no_leak(completed.stdout + completed.stderr, [sensitive.clinical])
    assert 'sqlite_quick_check_failed' in completed.stdout
    directory = os.environ.get('OBSERVE_ORIGINS')
    if directory:
        (Path(directory) / 'healthcheck-gap.json').write_text(json.dumps({
            'classification': 'FIXED_PARENT_DEPLOY_HEALTH', 'exit': completed.returncode,
            'real_sqlite_diagnostic_leaked': False, 'http_stubbed': True, 'disk_stubbed': True,
            'database_wholly_generated': True, 'raw_diagnostic_persisted': False,
            'required_parent_scope': 'deploy/health-check.sh:43'}, indent=2) + '\n')


def test_logrotate_contract_is_unchanged():
    text = (ROOT / 'deploy/logrotate/balm').read_text()
    directives = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith('#')]
    assert directives == ['/var/log/balm/*.log {', 'daily', 'rotate 14', 'compress', 'delaycompress',
                          'missingok', 'notifempty', 'copytruncate', 'create 0640 balm balm', 'su balm balm', '}']
