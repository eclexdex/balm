"""Shared fixtures for core tests."""
from __future__ import annotations
import sys as _orch_sys; _orch_sys.modules.setdefault("core_conftest", _orch_sys.modules[__name__])  # ORCH alias (whole-tree collection fix)

import os
import secrets

import pytest

from balm.core import audit as audit_mod
from balm.core import crypto as crypto_mod
from balm.core import db as db_mod
from balm.core.config import Settings
from balm.testing import make_harness


@pytest.fixture()
def harness():
    h = make_harness()
    yield h
    h.close()


@pytest.fixture()
def core(tmp_path):
    """A configured core environment (db + crypto + audit) on a temp dir.
    Restores the migration registry after the test so lane migrations
    registered by one test never leak into another."""
    saved_registry = {k: list(v) for k, v in db_mod._REGISTRY.items()}
    data = tmp_path / "data"
    data.mkdir()
    key = tmp_path / "master.key"
    key.write_bytes(secrets.token_bytes(32))
    os.chmod(key, 0o400)
    crypto_mod.configure(str(key))
    db_mod.open(str(data / "balm.db"))
    audit_mod.configure(str(data))
    settings = Settings(
        env="test", data_dir=str(data), master_key_file=str(key),
        public_origin="http://testserver",
        ai_base="http://ai-gate.test:8443", lit_base="http://lit.test:8443",
        ai_allowlist=("ai-gate.test:8443", "lit.test:8443"),
    )
    yield {"settings": settings, "data": data, "key": key}
    db_mod._REGISTRY.clear()
    db_mod._REGISTRY.update(saved_registry)


_counter = {"n": 0}


@pytest.fixture()
def lane_harness():
    """Harness with the shared dummy lane loaded (util_lane.make_test_lane)."""
    from util_lane import make_test_lane

    h = make_harness(lanes=[make_test_lane()])
    yield h
    h.close()


@pytest.fixture()
def harness_lane():
    """Alias of lane_harness for home tests."""
    from util_lane import make_test_lane

    h = make_harness(lanes=[make_test_lane()])
    yield h
    h.close()


def mkuser(user_id: str | None = None) -> str:
    """Insert a minimal users row (user_keys/blobs FK-target)."""
    uid = user_id or f"u_test_{secrets.token_hex(4)}"
    con = db_mod.get_db()
    with db_mod.tx(con):
        con.execute(
            "INSERT OR IGNORE INTO users(id, email, display_name, role,"
            " password_hash, created) VALUES(?,?,?,?,?,?)",
            (uid, f"{uid}@example.test", "Test", "member", "x",
             db_mod.now_iso()),
        )
    return uid
