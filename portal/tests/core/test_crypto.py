"""Crypto envelope + keyring (§3)."""
from __future__ import annotations

import pytest

from balm.core import crypto
from core_conftest import mkuser


def test_seal_open_roundtrip(core):
    mkuser("u_crypto1")
    k = crypto.keyring.for_user("u_crypto1")
    blob = k.seal(b"synthetic-plaintext", "test:aad:1")
    assert blob[0:1] == b"\x01"  # version byte
    assert len(blob[1:13]) == 12  # nonce
    assert k.open(blob, "test:aad:1") == b"synthetic-plaintext"


def test_open_rejects_wrong_aad(core):
    mkuser("u_crypto2")
    k = crypto.keyring.for_user("u_crypto2")
    blob = k.seal(b"x", "right:aad")
    with pytest.raises(crypto.CryptoError):
        k.open(blob, "wrong:aad")


def test_open_rejects_tampered_ciphertext(core):
    mkuser("u_crypto3")
    k = crypto.keyring.for_user("u_crypto3")
    blob = bytearray(k.seal(b"some payload for tampering", "t:aad"))
    blob[-1] ^= 0xFF
    with pytest.raises(crypto.CryptoError):
        k.open(bytes(blob), "t:aad")


def test_open_rejects_bad_version(core):
    mkuser("u_crypto4")
    k = crypto.keyring.for_user("u_crypto4")
    blob = bytearray(k.seal(b"x", "v:aad"))
    blob[0] = 0x02
    with pytest.raises(crypto.CryptoError):
        k.open(bytes(blob), "v:aad")


def test_seal_json_open_json(core):
    mkuser("u_crypto5")
    k = crypto.keyring.for_user("u_crypto5")
    obj = {"b": [1, 2], "a": "unicode-key-ok", "n": None}
    assert k.open_json(k.seal_json(obj, "j:aad"), "j:aad") == obj


def test_udk_persists_for_same_user(core):
    mkuser("u_persist")
    k1 = crypto.keyring.for_user("u_persist")
    blob = k1.seal(b"persist-me", "p:aad")
    k2 = crypto.keyring.for_user("u_persist")  # fresh instance, same wrapped UDK
    assert k2.open(blob, "p:aad") == b"persist-me"


def test_udk_unique_per_user(core):
    mkuser("u_one")
    mkuser("u_two")
    k1 = crypto.keyring.for_user("u_one")
    k2 = crypto.keyring.for_user("u_two")
    blob = k1.seal(b"mine", "x:aad")
    with pytest.raises(crypto.CryptoError):
        k2.open(blob, "x:aad")


def test_shred(core):
    mkuser("u_shred")
    crypto.keyring.for_user("u_shred")
    blob = crypto.keyring.for_user("u_shred").seal(b"gone-later", "s:aad")
    assert crypto.keyring.has_key("u_shred")
    crypto.keyring.shred("u_shred")
    assert not crypto.keyring.has_key("u_shred")
    with pytest.raises(crypto.KeyShredded):
        crypto.keyring.for_user("u_shred")  # crypto-shred: data is gone
    _ = blob


def test_purpose_secrets_differ_and_are_stable(core):
    a1 = crypto.secret("audit-ip")
    a2 = crypto.secret("audit-ip")
    b = crypto.secret("recovery")
    assert a1 == a2 and a1 != b and len(a1) == 32


def test_master_key_size_enforced(tmp_path):
    bad = tmp_path / "short.key"
    bad.write_bytes(b"tooshort")
    with pytest.raises(crypto.CryptoError):
        crypto.load_master(str(bad))
