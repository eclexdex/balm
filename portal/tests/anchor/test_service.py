"""service.run_once() tests: prepare/testnet/mainnet modes, key gating,
audit metadata, utxo rotation, listing/status helpers."""
import re

import pytest

from balm.anchor import keys as keys_mod
from balm.anchor.service import (AnchorSettings, anchor_covering,
                                 anchor_status, list_anchors, run_once)

from anchor_conftest import Deps, FakeFailTransport, FakeOkTransport, add_events

AUDIT_ACTION_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
META_VALUE_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")


def settings(tmpdir, mode="prepare", **kw):
    network = mode if mode != "prepare" else "mainnet"
    return AnchorSettings(mode=mode, data_dir=str(tmpdir), network=network, **kw)


class TestPrepareMode:
    def test_records_root_and_payload(self, deps, fakedb, tmpdir):
        add_events(fakedb, 5)
        out = run_once(deps, settings(tmpdir))
        assert out["created"] == 1 and out["count"] == 5
        assert out["from_seq"] == 1 and out["to_seq"] == 5
        assert out["status"] == "prepared"
        row = fakedb.execute("SELECT * FROM anchor_anchors").fetchone()
        assert row["mode"] == "prepare" and row["status"] == "prepared"
        assert row["txid"] is None and row["root_hex"] == out["root_hex"]
        assert row["payload_hex"] == out["payload_hex"]
        assert len(bytes.fromhex(row["payload_hex"])) == 45

    def test_audits_created_with_valid_meta(self, deps, fakedb, tmpdir):
        add_events(fakedb, 2)
        run_once(deps, settings(tmpdir))
        assert [a for a, _ in deps.events] == ["anchor.created"]
        action, meta = deps.events[0]
        assert AUDIT_ACTION_RE.match(action)
        assert set(meta) == {"id", "from", "to", "count", "mode", "status"}
        for v in meta.values():
            assert isinstance(v, int) or META_VALUE_RE.match(v), v

    def test_no_new_rows_is_noop(self, deps, fakedb, tmpdir):
        out = run_once(deps, settings(tmpdir))
        assert out == {"created": 0, "reason": "no new audit rows"}
        assert fakedb.execute("SELECT COUNT(*) c FROM anchor_anchors"
                              ).fetchone()["c"] == 0
        assert deps.events == []

    def test_second_run_only_new_rows(self, deps, fakedb, tmpdir):
        add_events(fakedb, 3)
        first = run_once(deps, settings(tmpdir))
        add_events(fakedb, 2, first_seq=10)
        second = run_once(deps, settings(tmpdir))
        assert second["from_seq"] == 10 and second["to_seq"] == 11
        assert second["root_hex"] != first["root_hex"]

    def test_gap_in_seq_is_contiguous_range(self, deps, fakedb, tmpdir):
        add_events(fakedb, 2)
        add_events(fakedb, 1, first_seq=9)
        out = run_once(deps, settings(tmpdir))
        assert (out["from_seq"], out["to_seq"], out["count"]) == (1, 9, 3)


class TestErrataE5TailSkip:
    """ERRATA E5: a run whose only new rows are `anchor.*` bookkeeping
    creates nothing; those rows stay covered by the next real run's tree."""

    @pytest.fixture()
    def deps(self, fakedb):
        # feed_audit=True models core: the run's own anchor.created row
        # re-enters the audit log the next fetch sees
        return Deps(fakedb, feed_audit=True)

    def test_pure_anchor_tail_creates_nothing(self, deps, fakedb, tmpdir):
        add_events(fakedb, 3)
        first = run_once(deps, settings(tmpdir))
        assert first["created"] == 1 and first["to_seq"] == 3

        second = run_once(deps, settings(tmpdir))
        assert second["created"] == 0
        assert "anchor.*" in second["reason"]
        # no anchor row, no audit event
        assert fakedb.execute(
            "SELECT COUNT(*) c FROM anchor_anchors").fetchone()["c"] == 1
        assert [a for a, _ in deps.events] == ["anchor.created"]

        # and it stays a no-op on every later idle run
        third = run_once(deps, settings(tmpdir))
        assert third["created"] == 0

    def test_skipped_tail_is_covered_by_next_real_run(self, deps, fakedb,
                                                      tmpdir):
        add_events(fakedb, 3)
        run_once(deps, settings(tmpdir))
        # the run's own anchor.created row, currently unanchored
        tail_seq = fakedb.execute(
            "SELECT MAX(seq) m FROM audit").fetchone()["m"]
        assert fakedb.execute(
            "SELECT action a FROM audit WHERE seq=?", (tail_seq,)
        ).fetchone()["a"] == "anchor.created"

        assert run_once(deps, settings(tmpdir))["created"] == 0  # E5 skip

        add_events(fakedb, 2, first_seq=tail_seq + 1)  # member activity
        out = run_once(deps, settings(tmpdir))
        assert out["created"] == 1
        # the new tree starts at the skipped anchor.created row: covered
        assert out["from_seq"] == tail_seq
        assert out["to_seq"] == tail_seq + 2
        assert out["count"] == 3  # anchor.created + 2 member events


class TestBroadcastModes:
    def test_testnet_success(self, deps, fakedb, tmpdir, anchor_key):
        addr = anchor_key.address(network=anchor_key.network)
        keys_mod.save_utxo(tmpdir, keys_mod.UtxoState(
            txid="bb" * 32, vout=0, satoshis=100_000, address=addr))
        add_events(fakedb, 4)
        t = FakeOkTransport()
        out = run_once(deps, settings(tmpdir, "testnet"), transports=[t])
        assert out["status"] == "broadcast" and out["txid"] and len(t.calls) == 1
        assert out["txid"] == t.txids[0] and len(out["txid"]) == 64
        row = fakedb.execute("SELECT * FROM anchor_anchors").fetchone()
        assert row["status"] == "broadcast" and row["txid"] == out["txid"]
        assert row["broadcast_at"] is not None
        assert [a for a, _ in deps.events] == \
            ["anchor.created", "anchor.broadcast"]

    def test_utxo_rotates_after_broadcast(self, deps, fakedb, tmpdir, anchor_key):
        addr = anchor_key.address(network=anchor_key.network)
        keys_mod.save_utxo(tmpdir, keys_mod.UtxoState(
            txid="bb" * 32, vout=2, satoshis=100_000, address=addr))
        add_events(fakedb, 1)
        out = run_once(deps, settings(tmpdir, "testnet"),
                       transports=[FakeOkTransport()])
        nxt = keys_mod.load_utxo(tmpdir)
        assert nxt.txid == out["txid"] and nxt.vout == 1
        assert nxt.satoshis == 99_975  # 248/249-byte tx at 100 sat/kB -> 25 sats

    def test_broadcast_failure_keeps_row_with_error(
            self, deps, fakedb, tmpdir, anchor_key):
        addr = anchor_key.address(network=anchor_key.network)
        keys_mod.save_utxo(tmpdir, keys_mod.UtxoState(
            txid="bb" * 32, vout=0, satoshis=100_000, address=addr))
        add_events(fakedb, 1)
        out = run_once(deps, settings(tmpdir, "testnet"),
                       transports=[FakeFailTransport("status 503: down")])
        assert out["status"] == "failed" and "503" in out["error"]
        row = fakedb.execute("SELECT * FROM anchor_anchors").fetchone()
        assert row["status"] == "failed" and row["txid"] is None
        assert "503" in row["error"]
        assert [a for a, _ in deps.events] == \
            ["anchor.created", "anchor.broadcast"]

    def test_missing_key_refuses(self, deps, fakedb, tmpdir):
        add_events(fakedb, 1)
        out = run_once(deps, settings(tmpdir, "testnet"),
                       transports=[FakeOkTransport()])
        assert out["created"] == 0 and "anchor key file missing" in out["refused"]
        assert fakedb.execute("SELECT COUNT(*) c FROM anchor_anchors"
                              ).fetchone()["c"] == 0
        assert deps.events == []

    def test_wrong_mode_key_file_refuses(self, deps, fakedb, tmpdir, anchor_key):
        # key written for testnet; mainnet mode must refuse
        add_events(fakedb, 1)
        out = run_once(deps, settings(tmpdir, "mainnet"),
                       transports=[FakeOkTransport()])
        assert out["created"] == 0 and "network" in out["refused"]

    def test_group_readable_key_refuses(self, deps, fakedb, tmpdir, anchor_key):
        keys_mod.save_utxo(tmpdir, keys_mod.UtxoState(
            txid="bb" * 32, vout=0, satoshis=100_000,
            address=anchor_key.address(network=anchor_key.network)))
        import os
        os.chmod(keys_mod.key_path(tmpdir), 0o640)
        add_events(fakedb, 1)
        out = run_once(deps, settings(tmpdir, "testnet"),
                       transports=[FakeOkTransport()])
        assert out["created"] == 0 and "0400" in out["refused"]

    def test_missing_utxo_refuses(self, deps, fakedb, tmpdir, anchor_key):
        add_events(fakedb, 1)
        out = run_once(deps, settings(tmpdir, "testnet"),
                       transports=[FakeOkTransport()])
        assert out["created"] == 0 and "utxo" in out["refused"]

    def test_prepare_mode_needs_no_key(self, deps, fakedb, tmpdir):
        add_events(fakedb, 1)
        out = run_once(deps, settings(tmpdir))  # no key, no utxo anywhere
        assert out["created"] == 1


class TestSettings:
    def test_mode_must_be_known(self):
        with pytest.raises(ValueError):
            AnchorSettings(mode="signet")

    def test_testnet_mode_requires_testnet_network(self):
        with pytest.raises(ValueError):
            AnchorSettings(mode="testnet", network="mainnet")

    def test_from_core_settings_env_endpoints(self, tmpdir, monkeypatch):
        core = type("S", (), {"anchor_mode": "prepare", "data_dir": tmpdir})()
        s = AnchorSettings.from_core(core)
        assert s.mode == "prepare" and str(s.data_dir) == str(tmpdir)
        monkeypatch.setenv("BALM_ANCHOR_ARC_URL", "https://arc2.example.test")
        monkeypatch.setenv("BALM_ANCHOR_WOC_BASE", "https://woc2.example.test")
        s2 = AnchorSettings.from_core(core)
        assert s2.arc_url == "https://arc2.example.test"
        assert s2.woc_base == "https://woc2.example.test"

    def test_from_core_testnet(self, tmpdir):
        core = type("S", (), {"anchor_mode": "testnet", "data_dir": tmpdir})()
        s = AnchorSettings.from_core(core)
        assert s.network == "testnet" and s.mode == "testnet"


class TestHelpers:
    def test_list_anchors_and_status(self, deps, fakedb, tmpdir):
        assert anchor_status(fakedb, settings(tmpdir))["last_anchor"] is None
        add_events(fakedb, 3)
        run_once(deps, settings(tmpdir))
        add_events(fakedb, 2, first_seq=8)
        run_once(deps, settings(tmpdir))
        anchors = list_anchors(fakedb)
        assert [a["from_seq"] for a in anchors] == [8, 1]  # newest first
        st = anchor_status(fakedb, settings(tmpdir))
        assert st["last_to_seq"] == 9 and st["last_anchor"]["id"] == 2

    def test_anchor_covering(self, deps, fakedb, tmpdir):
        add_events(fakedb, 3)
        run_once(deps, settings(tmpdir))
        assert anchor_covering(fakedb, 2)["from_seq"] == 1
        assert anchor_covering(fakedb, 1) is not None
        assert anchor_covering(fakedb, 9) is None
        add_events(fakedb, 2, first_seq=10)
        run_once(deps, settings(tmpdir))
        assert anchor_covering(fakedb, 10)["id"] == 2
        assert anchor_covering(fakedb, 3)["id"] == 1
