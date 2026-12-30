"""Production transport fail-closed checks. No network or wallet operations."""
from types import SimpleNamespace
import json
import os
import sqlite3

import pytest

from balm.anchor import broadcast
from balm.anchor.service import AnchorSettings
from balm.anchor import bsvtx, keys


def test_missing_endpoints_are_not_silently_defaulted():
    assert AnchorSettings().arc_url == ""
    assert AnchorSettings().woc_base == ""


def test_real_transport_requires_reviewed_authenticated_poster():
    settings = SimpleNamespace(arc_url="https://arc.example.test",
                               woc_base="https://woc.example.test", network="mainnet")
    with pytest.raises(broadcast.TransportError, match="authenticated"):
        broadcast.default_transports(settings)


def test_cli_uses_configured_endpoints_before_any_wallet_read(tmpdir, monkeypatch, capsys):
    from balm.anchor.cli import main
    path = os.path.join(tmpdir, "synthetic.db")
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE audit(seq INTEGER PRIMARY KEY,subject_user_id TEXT,hash TEXT)")
        db.execute("INSERT INTO audit VALUES(1,NULL,?)", ("aa" * 32,))
    os.makedirs(os.path.join(tmpdir, "anchor"))
    with open(keys.key_path(tmpdir), "w") as out:
        out.write("SYNTHETIC-NOT-A-WALLET")
    os.chmod(keys.key_path(tmpdir), 0o400)
    monkeypatch.setenv("BALM_ANCHOR_ARC_URL", "https://arc.example.test")
    monkeypatch.setenv("BALM_ANCHOR_WOC_BASE", "https://woc.example.test")
    monkeypatch.setattr(keys, "load_key", lambda *_args, **_kwargs: pytest.fail("unconfigured poster must gate wallet read"))
    assert main(["run-once", "--mode", "mainnet", "--data-dir", tmpdir, "--db", path]) == 0
    output = capsys.readouterr().out
    assert "authenticated BSV transport" in output
    assert "endpoints are not configured" not in output


@pytest.mark.parametrize("network", ["btc", "regtest", "signet", "", "MAINNET"])
def test_only_explicit_bsv_networks(network):
    with pytest.raises(ValueError):
        AnchorSettings(network=network)


@pytest.mark.parametrize("url", ["http://arc.example.test", "https://user@arc.example.test",
                                 "https://arc.example.test/?token=synthetic", "https://arc.example.test/#x"])
def test_endpoint_format_before_any_call(url):
    with pytest.raises(broadcast.TransportError):
        broadcast.ArcTransport(url, http=lambda *_: pytest.fail("must not submit"))


@pytest.mark.parametrize("satoshis,vout,txid,rate", [
    (10_000_001, 0, "aa" * 32, 100),
    (100_000, -1, "aa" * 32, 100),
    (100_000, 10_001, "aa" * 32, 100),
    (100_000, 0, "not-a-txid", 100),
    (100_000, 0, "aa" * 32, 1001),
    (True, 0, "aa" * 32, 100),
    (100_000, 0, "aa" * 32, True),
])
def test_amount_fee_outpoint_caps_before_any_signing(anchor_key, monkeypatch, satoshis, vout, txid, rate):
    from balm.anchor.payload import build_payload
    monkeypatch.setattr(bsvtx.Transaction, "sign", lambda *_: pytest.fail("unsafe input must never sign"))
    utxo = keys.UtxoState(txid=txid, vout=vout, satoshis=satoshis,
                          address=anchor_key.address(network=anchor_key.network))
    with pytest.raises(bsvtx.TxBroadcastShapeError):
        bsvtx.build_anchor_tx(anchor_key, utxo, build_payload(b"x" * 32, 1), fee_sat_per_kb=rate)


def test_absolute_fee_cap_before_signing(anchor_key, monkeypatch):
    from balm.anchor.payload import build_payload
    monkeypatch.setattr(bsvtx.Transaction, "fee", lambda *_: 1001)
    monkeypatch.setattr(bsvtx.Transaction, "sign", lambda *_: pytest.fail("unsafe fee must never sign"))
    utxo = keys.UtxoState(txid="aa" * 32, vout=0, satoshis=100_000,
                          address=anchor_key.address(network=anchor_key.network))
    with pytest.raises(bsvtx.TxBroadcastShapeError, match="fee"):
        bsvtx.build_anchor_tx(anchor_key, utxo, build_payload(b"x" * 32, 1))


def test_key_symlink_is_not_followed(tmpdir, anchor_key):
    path = keys.key_path(tmpdir)
    moved = path + ".synthetic"
    os.rename(path, moved)
    os.symlink(moved, path)
    with pytest.raises(keys.KeyError_):
        keys.load_key(tmpdir, expected_network="testnet")


@pytest.mark.parametrize("field,value", [("satoshis", 123.9), ("satoshis", "100"), ("vout", 1.5), ("vout", True)])
def test_utxo_values_are_not_silently_coerced(tmpdir, field, value):
    path = keys.utxo_path(tmpdir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = {"txid": "aa" * 32, "vout": 0, "satoshis": 100_000, "address": "synthetic"}
    data[field] = value
    with open(path, "w") as out:
        json.dump(data, out)
    with pytest.raises(keys.KeyError_):
        keys.load_utxo(tmpdir)
