import sys as _orch_sys; _orch_sys.modules.setdefault("anchor_conftest", _orch_sys.modules[__name__])  # ORCH alias (whole-tree collection fix)
import os
import sqlite3
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from balm.anchor import keys as keys_mod  # noqa: E402
from balm.anchor.merkle import hash_leaf  # noqa: E402
from balm.anchor.service import AuditLeaf, ensure_schema  # noqa: E402

# Deterministic throwaway key used across tests. NEVER funded, NEVER real.
TEST_KEY_HEX = "1000000000000000000000000000000000000000000000000000000000000001"
FUNDING_TXID = "aa" * 32
FUNDING_SATOSHIS = 100_000


@pytest.fixture()
def tmpdir(tmp_path):
    return str(tmp_path)


class FakeDb:
    """Minimal sqlite-backed db for the service (same shape as core's)."""

    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            "CREATE TABLE audit ("
            " seq INTEGER PRIMARY KEY, subject_user_id TEXT, hash TEXT,"
            " action TEXT NOT NULL DEFAULT 'labs.view');"
        )
        ensure_schema(self.conn)

    def execute(self, sql, params=()):
        return self.conn.execute(sql, params)

    def commit(self):
        self.conn.commit()

    def executescript(self, sql):
        self.conn.executescript(sql)

    def add_audit(self, seq, subject, hash_hex, action="labs.view"):
        self.conn.execute(
            "INSERT INTO audit VALUES (?,?,?,?)", (seq, subject, hash_hex, action)
        )
        self.conn.commit()


class Deps:
    """Fake AnchorDeps. With feed_audit=True, audited actions re-enter the
    fetchable log (models core: run_once's own anchor.created rows become
    leaves of the next run — the loop ERRATA E5 breaks)."""

    def __init__(self, db, feed_audit=False):
        self.db = db
        self.events = []
        self.feed_audit = feed_audit

    def fetch_audit(self, after_seq):
        rows = self.db.execute(
            "SELECT seq, subject_user_id, hash, action FROM audit WHERE seq > ?"
            " ORDER BY seq",
            (after_seq,),
        ).fetchall()
        return [AuditLeaf(r["seq"], r["subject_user_id"], r["hash"],
                          r["action"]) for r in rows]

    def audit(self, action, meta):
        self.events.append((action, meta))
        if self.feed_audit:
            seq = self.db.execute(
                "SELECT COALESCE(MAX(seq), 0) AS m FROM audit"
            ).fetchone()["m"] + 1
            self.db.add_audit(
                seq, None, hash_leaf(f"synthetic-{action}-{seq}".encode()).hex(),
                action,
            )


@pytest.fixture()
def fakedb(tmpdir):
    return FakeDb(os.path.join(tmpdir, "t.db"))


@pytest.fixture()
def deps(fakedb):
    return Deps(fakedb)


def add_events(db, n, first_seq=1, subject="u1"):
    """Append n synthetic audit events; returns their hex hashes."""
    out = []
    for seq in range(first_seq, first_seq + n):
        h = hash_leaf(f"synthetic-audit-event-{seq}".encode()).hex()
        db.add_audit(seq, subject if seq % 2 == 0 else None, h)
        out.append(h)
    return out


@pytest.fixture()
def anchor_key(tmpdir, monkeypatch):
    """Write the deterministic test key to tmpdir as a proper 0400 WIF file."""
    from bsv import Network
    from bsv.keys import PrivateKey

    # SDK repr contains WIF/scalar. Even unfunded test keys stay out of RED logs.
    monkeypatch.setattr(PrivateKey, "__repr__", lambda _self: "<synthetic test key redacted>")
    priv = PrivateKey(bytes.fromhex(TEST_KEY_HEX), network=Network.TESTNET)
    os.makedirs(os.path.join(tmpdir, "anchor"), exist_ok=True)
    path = keys_mod.key_path(tmpdir)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(priv.wif() + "\n")
    os.chmod(path, 0o400)
    return priv


class FakeOkTransport:
    name = "fake-ok"

    def __init__(self):
        self.calls = []
        self.txids = []

    def broadcast(self, raw_hex):
        from balm.anchor.broadcast import BroadcastResult

        self.calls.append(raw_hex)
        digest = __import__("hashlib").sha256(
            __import__("hashlib").sha256(bytes.fromhex(raw_hex)).digest()
        ).digest()
        txid = digest[::-1].hex()
        self.txids.append(txid)
        return BroadcastResult(True, txid, self.name, "accepted")


class FakeFailTransport:
    name = "fake-fail"

    def __init__(self, detail="status 500: nope"):
        self.detail = detail
        self.calls = 0

    def broadcast(self, raw_hex):
        from balm.anchor.broadcast import BroadcastResult

        self.calls += 1
        return BroadcastResult(False, None, self.name, self.detail)


@pytest.fixture()
def fake_ok():
    return FakeOkTransport()


@pytest.fixture()
def fake_fail():
    return FakeFailTransport()
