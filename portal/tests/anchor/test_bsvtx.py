"""BSV anchor transaction tests.

Two independent cross-checks, implemented here WITHOUT the bsv SDK:

1. A from-scratch BIP143-style sighash (double-SHA256 over the nVersion/
   hashPrevouts/hashSequence/outpoint/scriptCode/amount/nSequence/hashOutputs/
   nLockTime/nHashType preimage), validated against the published BIP143
   "Native P2WPKH" test vector (source: BIP143,
   https://github.com/bitcoin/bips/blob/master/bip-0143.mediawiki), then used
   to recompute the sighash of our SDK-built anchor tx.

2. A from-scratch secp256k1 ECDSA verification of the DER signature found in
   the signed input's unlocking script, over that independently computed
   sighash digest.
"""
import hashlib

import pytest

from balm.anchor import bsvtx, payload as payload_mod
from balm.anchor.keys import UtxoState
from bsv import Network
from bsv.keys import PrivateKey

from anchor_conftest import FUNDING_SATOSHIS, FUNDING_TXID, TEST_KEY_HEX


def dsha256(b: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


# --------------------------------------------------------------------------
# Independent BIP143-style sighash (no SDK)
# --------------------------------------------------------------------------

def bip143_sighash(version, prevouts, sequences, outpoint, script_code, amount,
                   sequence, outputs, locktime, hash_type):
    """Return double-SHA256 of the BIP143 preimage. All hex strings."""
    prevouts_b = bytes.fromhex(prevouts)
    sequences_b = bytes.fromhex(sequences)
    outpoint_b = bytes.fromhex(outpoint)
    sc_b = bytes.fromhex(script_code)
    outputs_b = bytes.fromhex(outputs)
    pre = b"".join([
        version.to_bytes(4, "little"),
        dsha256(prevouts_b),
        dsha256(sequences_b),
        outpoint_b,
        len(sc_b).to_bytes(1, "little") + sc_b,   # scriptCode varlen (<=252)
        amount.to_bytes(8, "little"),
        sequence.to_bytes(4, "little"),
        dsha256(outputs_b),
        locktime.to_bytes(4, "little"),
        hash_type.to_bytes(4, "little"),
    ])
    return dsha256(pre)


# secp256k1 domain parameters (SEC 2, public constants)
P = 2**256 - 2**32 - 977
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
GX = 0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798
GY = 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8


def _inv(a: int) -> int:
    return pow(a, P - 2, P)


def _inv_n(a: int) -> int:
    return pow(a, N - 2, N)


def point_add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % P == 0:
        return None
    if p1 == p2:
        lam = (3 * x1 * x1) * _inv(2 * y1) % P
    else:
        lam = (y2 - y1) * _inv((x2 - x1) % P) % P
    x3 = (lam * lam - x1 - x2) % P
    y3 = (lam * (x1 - x3) - y1) % P
    return (x3, y3)


def point_mul(k: int, point):
    result = None
    addend = point
    while k:
        if k & 1:
            result = point_add(result, addend)
        addend = point_add(addend, addend)
        k >>= 1
    return result


def parse_der_signature(der: bytes) -> tuple[int, int]:
    assert der[0] == 0x30, "not a DER sequence"
    i = 2
    assert der[i] == 0x02
    rlen = der[i + 1]
    r = int.from_bytes(der[i + 2:i + 2 + rlen], "big")
    i += 2 + rlen
    assert der[i] == 0x02
    slen = der[i + 1]
    s = int.from_bytes(der[i + 2:i + 2 + slen], "big")
    return r, s


def ecdsa_verify(pubkey_compact: bytes, digest: bytes, r: int, s: int) -> bool:
    if not (1 <= r < N and 1 <= s < N):
        return False
    # decompress
    prefix = pubkey_compact[0]
    x = int.from_bytes(pubkey_compact[1:33], "big")
    y2 = (pow(x, 3, P) + 7) % P
    y = pow(y2, (P + 1) // 4, P)
    if (y % 2) != (prefix - 2):
        y = P - y
    Q = (x, y)
    z = int.from_bytes(digest, "big")
    w = _inv_n(s)
    u1 = point_mul((z * w) % N, (GX, GY))
    u2 = point_mul((r * w) % N, Q)
    point = point_add(u1, u2)
    if point is None:
        return False
    return point[0] % N == r


def parse_unlock_script(raw: bytes):
    """<push sig><sig><push pk><pk> -> (sig_bytes_without_hashtype, hashtype, pk)."""
    i = 0
    def read_push():
        nonlocal i
        ln = raw[i]
        i += 1
        data = raw[i:i + ln]
        i += ln
        return data
    sig = read_push()
    pk = read_push()
    return sig[:-1], sig[-1], pk


# --------------------------------------------------------------------------
# BIP143 published vector (Native P2WPKH example)
# --------------------------------------------------------------------------

class TestBip143Vector:
    def test_published_sighash(self):
        # Values verbatim from BIP143 "Native P2WPKH" example (link in module
        # docstring). We rebuild hashPrevouts/hashSequence/hashOutputs/preimage
        # and the sighash from the raw components.
        prevouts = (
            "fff7f7881a8099afa6940d42d1e7f6362bec38171ea3edf433541db4e4ad969f"
            "00000000"
            "ef51e1b804cc89d182d279655c3aa89e815b1b309fe287d9b2b55d57b90ec68a"
            "01000000"
        )
        sequences = "eeffffff" + "ffffffff"
        outputs = (
            "202cb20600000000"
            "1976a9148280b37df378db99f66f85c95a783a76ac7a6d5988ac"
            "9093510d00000000"
            "1976a9143bde42dbee7e4dbe6a21b2d50ce2f0167faa815988ac"
        )
        assert dsha256(bytes.fromhex(prevouts)).hex() == \
            "96b827c8483d4e9b96712b6713a7b68d6e8003a781feba36c31143470b4efd37"
        assert dsha256(bytes.fromhex(sequences)).hex() == \
            "52b0a642eea2fb7ae638c36f6252b6750293dbe574a806984b8e4d8548339a3b"
        assert dsha256(bytes.fromhex(outputs)).hex() == \
            "863ef3e1a92afbfdb97f31ad0fc7683ee943e9abcf2501590ff8f6551f47e5e5"
        sighash = bip143_sighash(
            version=1,
            prevouts=prevouts,
            sequences=sequences,
            outpoint=(
                "ef51e1b804cc89d182d279655c3aa89e815b1b309fe287d9b2b55d57b90ec68a"
                "01000000"
            ),
            script_code="76a9141d0f172a0ecb48aee1be1f2687d2963ae33f71a188ac",
            amount=600000000,
            sequence=0xFFFFFFFF,
            outputs=outputs,
            locktime=17,
            hash_type=1,
        )
        assert sighash.hex() == \
            "c37af31116d1b27caf68aae9e3ac82f1477929014d5b917657d0eb49478cb670"


# --------------------------------------------------------------------------
# Anchor tx construction
# --------------------------------------------------------------------------

PRIV = PrivateKey(bytes.fromhex(TEST_KEY_HEX), network=Network.TESTNET)
ADDR = PRIV.address(network=Network.TESTNET)


def make_utxo(vout=0, satoshis=FUNDING_SATOSHIS, address=ADDR):
    return UtxoState(txid=FUNDING_TXID, vout=vout, satoshis=satoshis,
                     address=address)


def make_payload(to_seq=424242):
    root = hashlib.sha256(b"test-root").digest()
    return payload_mod.build_payload(root, to_seq)


class TestAnchorTx:
    def test_deterministic_txid(self):
        a = bsvtx.build_and_sign(PRIV, make_utxo(), make_payload())
        b = bsvtx.build_and_sign(PRIV, make_utxo(), make_payload())
        assert a.txid == b.txid and a.raw_hex == b.raw_hex

    def test_shape_one_input_two_outputs(self):
        tx, _fee = bsvtx.build_anchor_tx(PRIV, make_utxo(), make_payload())
        assert len(tx.inputs) == 1
        assert len(tx.outputs) == 2

    def test_output_script_is_op_false_op_return_push45(self):
        tx, _ = bsvtx.build_anchor_tx(PRIV, make_utxo(), make_payload())
        script = tx.outputs[0].locking_script.hex()
        assert script.startswith("006a2d")
        p = make_payload()
        assert script == payload_mod.output_script(p).hex()

    def test_payload_roundtrip_from_script(self):
        tx, _ = bsvtx.build_anchor_tx(PRIV, make_utxo(), make_payload())
        script = bytes.fromhex(tx.outputs[0].locking_script.hex())
        embedded = script[3:]
        root, to_seq = payload_mod.parse_payload(embedded)
        assert root == hashlib.sha256(b"test-root").digest()
        assert to_seq == 424242

    def test_op_return_output_has_zero_satoshis(self):
        tx, _ = bsvtx.build_anchor_tx(PRIV, make_utxo(), make_payload())
        assert tx.outputs[0].satoshis == 0

    def test_sighash_flag_is_all_forkid(self):
        tx, _ = bsvtx.build_anchor_tx(PRIV, make_utxo(), make_payload())
        raw = bytes.fromhex(tx.inputs[0].unlocking_script.hex())
        _sig, hashtype, _pk = parse_unlock_script(raw)
        assert hashtype == 0x41  # SIGHASH_ALL (0x01) | SIGHASH_FORKID (0x40)

    def test_fee_math_100_sat_per_kb(self):
        # fixed inputs -> 248-byte tx (71-byte DER sig) at 100 sat/kB
        # -> ceil(248 * 100 / 1000) = 25 sats
        info = bsvtx.build_and_sign(PRIV, make_utxo(), make_payload())
        assert info.size_bytes == 248
        assert info.fee == 25
        assert info.change_satoshis == FUNDING_SATOSHIS - info.fee

    def test_fee_configurable(self):
        info = bsvtx.build_and_sign(PRIV, make_utxo(), make_payload(),
                                    fee_sat_per_kb=1000)
        assert info.fee >= 249 and info.change_satoshis == FUNDING_SATOSHIS - info.fee

    def test_parse_roundtrip(self):
        info = bsvtx.build_and_sign(PRIV, make_utxo(), make_payload())
        rt = bsvtx.parse_tx(info.raw_hex)
        assert rt.txid() == info.txid

    def test_txid_is_double_sha256_reversed(self):
        info = bsvtx.build_and_sign(PRIV, make_utxo(), make_payload())
        raw = bytes.fromhex(info.raw_hex)
        assert info.txid == dsha256(raw)[::-1].hex()

    def test_next_utxo_after_points_at_change(self):
        tx, _ = bsvtx.build_anchor_tx(PRIV, make_utxo(), make_payload())
        nxt = bsvtx.next_utxo_after(tx, ADDR)
        assert nxt.txid == tx.txid()
        assert nxt.vout == 1
        assert nxt.satoshis == tx.outputs[1].satoshis
        assert nxt.address == ADDR

    def test_rejects_utxo_of_other_address(self):
        other = make_utxo(address=PrivateKey(bytes([9] * 32)).address())
        with pytest.raises(bsvtx.TxBroadcastShapeError, match="anchor key"):
            bsvtx.build_anchor_tx(PRIV, other, make_payload())

    def test_rejects_bad_payload_length(self):
        with pytest.raises(bsvtx.TxBroadcastShapeError, match="payload"):
            bsvtx.build_anchor_tx(PRIV, make_utxo(), b"short")

    def test_rejects_bad_fee(self):
        with pytest.raises(bsvtx.TxBroadcastShapeError, match="fee"):
            bsvtx.build_anchor_tx(PRIV, make_utxo(), make_payload(),
                                  fee_sat_per_kb=0)

    def test_rejects_unfunded_utxo(self):
        with pytest.raises(bsvtx.TxBroadcastShapeError, match="satoshis"):
            bsvtx.build_anchor_tx(PRIV, make_utxo(satoshis=0), make_payload())

    def test_rejects_utxo_too_small_for_fee(self):
        info = bsvtx.build_and_sign(PRIV, make_utxo(), make_payload())
        broke = make_utxo(satoshis=info.fee - 1)
        with pytest.raises(bsvtx.TxBroadcastShapeError, match="cannot cover"):
            bsvtx.build_anchor_tx(PRIV, broke, make_payload())


class TestIndependentVerification:
    """Recompute the sighash and verify the ECDSA signature from scratch."""

    def _build(self, vout=0):
        tx, fee = bsvtx.build_anchor_tx(PRIV, make_utxo(vout=vout), make_payload())
        return tx, fee

    def _independent_sighash(self, tx) -> bytes:
        inp = tx.inputs[0]
        prevouts = bytes.fromhex(inp.source_txid)[::-1].hex() + \
            inp.source_output_index.to_bytes(4, "little").hex()
        sequences = inp.sequence.to_bytes(4, "little").hex()
        outpoint = prevouts
        script_code = inp.locking_script.hex()  # P2PKH of the anchor key
        outs = b"".join(
            o.satoshis.to_bytes(8, "little") +
            bytes([len(o.locking_script.serialize())]) +
            o.locking_script.serialize()
            for o in tx.outputs
        ).hex()
        return bip143_sighash(
            version=tx.version, prevouts=prevouts, sequences=sequences,
            outpoint=outpoint, script_code=script_code,
            amount=inp.satoshis, sequence=inp.sequence, outputs=outs,
            locktime=tx.locktime, hash_type=0x41,
        )

    def test_sdk_sighash_equals_independent(self):
        tx, _ = self._build()
        sdk = tx.calc_input_signature_hash(0, bsvtx.SIGHASH_FLAG,
                                           tx.inputs[0].satoshis)
        assert sdk == self._independent_sighash(tx)

    def test_signature_verifies_over_independent_sighash(self):
        tx, _ = self._build()
        digest = self._independent_sighash(tx)
        raw = bytes.fromhex(tx.inputs[0].unlocking_script.hex())
        sig_der, hashtype, pk = parse_unlock_script(raw)
        r, s = parse_der_signature(sig_der)
        assert pk == PRIV.public_key().serialize()
        assert hashtype == 0x41
        assert ecdsa_verify(pk, digest, r, s), "signature invalid over sighash"

    def test_signature_fails_over_tampered_sighash(self):
        tx, _ = self._build()
        raw = bytes.fromhex(tx.inputs[0].unlocking_script.hex())
        sig_der, _, pk = parse_unlock_script(raw)
        r, s = parse_der_signature(sig_der)
        bad = bytes(a ^ 0xFF for a in self._independent_sighash(tx))
        assert not ecdsa_verify(pk, bad, r, s)

    def test_signature_covers_both_outputs(self):
        # hashOutputs covers outputs; flipping an output satoshi must change
        # the sighash, so the original signature no longer verifies
        tx, _ = self._build()
        raw = bytes.fromhex(tx.inputs[0].unlocking_script.hex())
        sig_der, _, pk = parse_unlock_script(raw)
        r, s = parse_der_signature(sig_der)
        tx.outputs[1].satoshis += 1
        tampered_digest = self._independent_sighash(tx)
        assert not ecdsa_verify(pk, tampered_digest, r, s)

    def test_outpoint_uses_utxo_vout(self):
        # vout=3: independent preimage must reference output 3
        tx, _ = self._build(vout=3)
        assert tx.inputs[0].source_output_index == 3
        sdk = tx.calc_input_signature_hash(0, bsvtx.SIGHASH_FLAG,
                                           tx.inputs[0].satoshis)
        assert sdk == self._independent_sighash(tx)
