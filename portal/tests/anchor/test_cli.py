"""CLI tests: keygen (mode 0400, refuses overwrite, prints address) and
run-once against a standalone sqlite file."""
import os
import sqlite3
import stat

import pytest

from balm.anchor import keys as keys_mod
from balm.anchor.cli import main
from balm.anchor.merkle import hash_leaf
from balm.anchor.service import ensure_schema


class TestKeygen:
    def test_writes_0400_and_prints_address(self, tmpdir, capsys):
        assert main(["keygen", "--network", "testnet",
                     "--data-dir", tmpdir]) == 0
        out = capsys.readouterr().out
        assert "address:" in out
        addr = [l.split(": ", 1)[1] for l in out.splitlines()
                if l.startswith("address:")][0]
        assert addr[0] in "mn"  # testnet P2PKH prefix
        path = keys_mod.key_path(tmpdir)
        mode = stat.S_IMODE(os.stat(path).st_mode)
        assert mode == 0o400
        with open(path) as f:
            wif = f.read().strip()
        assert wif and len(wif) == 52  # compressed testnet WIF

    def test_refuses_overwrite(self, tmpdir):
        assert main(["keygen", "--network", "testnet",
                     "--data-dir", tmpdir]) == 0
        with pytest.raises(OSError):
            main(["keygen", "--network", "testnet", "--data-dir", tmpdir])

    def test_rejects_unknown_network(self, tmpdir, capsys):
        with pytest.raises(SystemExit):
            main(["keygen", "--network", "signet", "--data-dir", tmpdir])


class TestRunOnceCli:
    def _db(self, path):
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        db.executescript(
            "CREATE TABLE audit (seq INTEGER PRIMARY KEY,"
            " subject_user_id TEXT, hash TEXT);")
        ensure_schema(db)
        db.execute("INSERT INTO audit VALUES (1, 'u1', ?)",
                   (hash_leaf(b"cli-evt").hex(),))
        db.commit()
        db.close()

    def test_prepare_mode(self, tmpdir, capsys):
        db_path = os.path.join(tmpdir, "standalone.db")
        self._db(db_path)
        assert main(["run-once", "--data-dir", tmpdir,
                     "--mode", "prepare", "--db", db_path]) == 0
        out = capsys.readouterr().out
        assert "'status': 'prepared'" in out
        assert "anchor.created" in out
        db = sqlite3.connect(db_path)
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM anchor_anchors").fetchone()
        assert row["to_seq"] == 1 and len(bytes.fromhex(row["payload_hex"])) == 45

    def test_broadcast_mode_without_key_reports_refusal(self, tmpdir, capsys):
        db_path = os.path.join(tmpdir, "x.db")
        self._db(db_path)
        assert main(["run-once", "--data-dir", tmpdir,
                     "--mode", "testnet", "--db", db_path]) == 0
        assert "anchor key file missing" in capsys.readouterr().out

    def test_no_new_rows(self, tmpdir, capsys):
        db_path = os.path.join(tmpdir, "y.db")
        self._db(db_path)
        db = sqlite3.connect(db_path)
        db.row_factory = sqlite3.Row
        ensure_schema(db)
        db.execute("INSERT INTO anchor_anchors (from_seq, to_seq, root_hex,"
                   " payload_hex, mode, status, created)"
                   " VALUES (1,1,'" + "ab" * 32 + "','" + "cd" * 45 + "',"
                   " 'prepare','prepared','2026-01-01T00:00:00Z')")
        db.commit()
        assert main(["run-once", "--data-dir", tmpdir, "--db", db_path]) == 0
        assert "no new audit rows" in capsys.readouterr().out

    def test_e2_service_module_entrypoint(self, tmpdir):
        # ERRATA E2 / OPS's systemd unit call `python -m balm.anchor.service
        # run-once ...` — it must delegate to the CLI, not be a silent no-op.
        import subprocess
        import sys as _sys

        db_path = os.path.join(tmpdir, "z.db")
        self._db(db_path)
        r = subprocess.run(
            [_sys.executable, "-m", "balm.anchor.service", "run-once",
             "--data-dir", tmpdir, "--db", db_path],
            capture_output=True, text=True, timeout=120,
            cwd=os.path.abspath(os.path.join(os.path.dirname(__file__),
                                             "..", "..")),
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        assert r.returncode == 0, r.stderr
        assert "'status': 'prepared'" in r.stdout
        db = sqlite3.connect(db_path)
        db.row_factory = sqlite3.Row
        assert db.execute(
            "SELECT COUNT(*) c FROM anchor_anchors").fetchone()["c"] == 1


class TestRunOnceCoreDb:
    """The ERRATA E2 timer command against a REAL core-shaped db (audit_log):
    rows fetched with their actions, anchor.* appended through core's
    hash-chained audit writer, and the E5 skip on a second idle run."""

    @pytest.fixture(autouse=True)
    def configured_core(self, tmpdir, monkeypatch):
        from balm.core import crypto, db
        from balm.core.config import ENV_DEFAULTS

        for name, default in ENV_DEFAULTS:
            monkeypatch.setenv(name, default)
        key = os.path.join(tmpdir, "synthetic-master.key")
        with open(key, "wb") as f:
            f.write(os.urandom(32))
        os.chmod(key, 0o400)
        monkeypatch.setenv("BALM_ENV", "test")
        monkeypatch.setenv("BALM_MASTER_KEY_FILE", key)
        monkeypatch.setenv("BALM_DATA_DIR", tmpdir)
        crypto.configure(key)
        yield
        db.close_all()

    def _core_db(self, path):
        from balm.core import audit as core_audit
        from balm.core import db as core_db
        core_audit.configure(os.path.dirname(path))
        core_db.open(path)
        for i in range(2):
            core_audit.record("u1", "labs.view", subject_user_id="u1",
                              target_type="lab", target_id=f"l{i}",
                              meta={"i": i})
        core_db.close_all()

    def test_crypto_is_configured_before_database_open(self, tmpdir, monkeypatch):
        from balm.anchor.cli import _core_adapters
        from balm.core import crypto, db
        events = []
        configure, open_db = crypto.configure, db.open

        def configure_spy(path):
            events.append("crypto")
            return configure(path)

        def open_spy(path):
            events.append("db")
            assert events == ["crypto", "db"]
            return open_db(path)

        crypto._MASTER = None
        monkeypatch.setattr(crypto, "configure", configure_spy)
        monkeypatch.setattr(db, "open", open_spy)
        _core_adapters(os.path.join(tmpdir, "fresh.db"), tmpdir)
        assert events == ["crypto", "db"]

    def _run(self, tmpdir, db_path):
        from balm.core import crypto
        # Model a fresh timer process, not a key left loaded by the fixture.
        crypto._MASTER = None
        assert main(["run-once", "--data-dir", tmpdir, "--db", db_path]) == 0

    def test_anchors_core_db_and_appends_audit(self, tmpdir, capsys):
        db_path = os.path.join(tmpdir, "balm.db")
        self._core_db(db_path)
        self._run(tmpdir, db_path)
        assert "'status': 'prepared'" in capsys.readouterr().out
        from balm.core import db as core_db
        con = core_db.get_db()
        row = con.execute("SELECT * FROM anchor_anchors").fetchone()
        assert row["to_seq"] == 2
        assert len(bytes.fromhex(row["payload_hex"])) == 45
        assert con.execute(
            "SELECT COUNT(*) c FROM audit_log WHERE action='anchor.created'"
        ).fetchone()["c"] == 1

    def test_second_idle_run_skips_e5(self, tmpdir, capsys):
        db_path = os.path.join(tmpdir, "balm.db")
        self._core_db(db_path)
        self._run(tmpdir, db_path)   # anchors rows 1-2, appends anchor.created
        capsys.readouterr()
        self._run(tmpdir, db_path)   # only new row is anchor.created -> E5 skip
        out = capsys.readouterr().out
        assert "'created': 0" in out
        assert "anchor.*" in out
        from balm.core import db as core_db
        con = core_db.get_db()
        assert con.execute(
            "SELECT COUNT(*) c FROM anchor_anchors").fetchone()["c"] == 1
        assert con.execute(
            "SELECT COUNT(*) c FROM audit_log WHERE action LIKE 'anchor.%'"
        ).fetchone()["c"] == 1  # no new audit event either

    def test_member_event_after_skip_covers_tail(self, tmpdir, capsys):
        db_path = os.path.join(tmpdir, "balm.db")
        self._core_db(db_path)
        self._run(tmpdir, db_path)
        self._run(tmpdir, db_path)  # skipped
        capsys.readouterr()
        from balm.core import audit as core_audit
        from balm.core import db as core_db
        tail = core_db.get_db().execute(
            "SELECT MAX(seq) m FROM audit_log").fetchone()["m"]
        core_audit.record("u1", "labs.view", subject_user_id="u1",
                          target_type="lab", target_id="l9", meta={"i": 9})
        self._run(tmpdir, db_path)
        assert "'created': 1" in capsys.readouterr().out
        row = core_db.get_db().execute(
            "SELECT * FROM anchor_anchors ORDER BY id DESC LIMIT 1").fetchone()
        assert row["from_seq"] == tail  # skipped anchor.created now covered
