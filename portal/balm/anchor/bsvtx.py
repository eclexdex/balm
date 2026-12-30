"""BSV anchor transaction: build, fee, sign (SIGHASH_ALL|FORKID), serialize.

Uses the official BSV Python SDK (bsv-sdk==2.4.0, Open BSV License v4,
Copyright (c) 2023 BSV Blockchain Association).

Shape (pinned by the seat brief):
  - exactly one P2PKH input, spending the anchor key's UTXO
  - outputs = [ OP_FALSE OP_RETURN <payload> (0 sats), change P2PKH ]
  - fee by size, SatoshisPerKilobyte (configurable sat/kB, default 100)
  - signature hash SIGHASH_ALL | SIGHASH_FORKID (0x41, BIP143-style preimage)

Signing is deterministic (SDK uses RFC 6979 nonces), so tests assert exact
txids. No network access happens here.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from bsv import SIGHASH
from bsv.fee_models import SatoshisPerKilobyte
from bsv.keys import PrivateKey
from bsv.script import OpReturn, P2PKH
from bsv.transaction import Transaction, TransactionInput, TransactionOutput

from . import payload as payload_mod
from .keys import UtxoState

DEFAULT_FEE_SAT_PER_KB = 100  # brief: default 100 sat/kB, configurable
MAX_FEE_SAT_PER_KB = 1000
MAX_FEE_SATOSHIS = 1000
MAX_INPUT_SATOSHIS = 10_000_000  # dedicated anchor float, at most 0.1 BSV
SIGHASH_FLAG = SIGHASH.ALL_FORKID  # 0x41: SIGHASH_ALL | SIGHASH_FORKID


class TxBroadcastShapeError(ValueError):
    pass


@dataclass(frozen=True)
class AnchorTx:
    txid: str
    raw_hex: str
    fee: int
    change_satoshis: int
    size_bytes: int


def _utxo_source(utxo: UtxoState) -> Transaction:
    """Synthetic source transaction standing in for the UTXO.

    The SDK needs the spent output's satoshis + locking script for the BIP143
    preimage; the outpoint itself comes from utxo.txid/vout (passed separately
    to TransactionInput). Dummy pad outputs put the real output at index vout.
    """
    pad = [TransactionOutput(P2PKH().lock(utxo.address), 0)] * utxo.vout
    real = TransactionOutput(P2PKH().lock(utxo.address), utxo.satoshis)
    return Transaction([], pad + [real])


def build_anchor_tx(
    priv: PrivateKey,
    utxo: UtxoState,
    payload: bytes,
    *,
    fee_sat_per_kb: int = DEFAULT_FEE_SAT_PER_KB,
) -> tuple[Transaction, int]:
    """Build + sign the anchor tx. Returns (tx, fee_satoshis)."""
    if len(payload) != payload_mod.PAYLOAD_LEN:
        raise TxBroadcastShapeError(
            f"payload must be {payload_mod.PAYLOAD_LEN} bytes, got {len(payload)}"
        )
    if type(fee_sat_per_kb) is not int or not 0 < fee_sat_per_kb <= MAX_FEE_SAT_PER_KB:
        raise TxBroadcastShapeError("fee_sat_per_kb must be positive and within safety cap")
    if type(utxo.satoshis) is not int or utxo.satoshis <= 0:
        raise TxBroadcastShapeError("utxo carries no satoshis")
    if utxo.satoshis > MAX_INPUT_SATOSHIS:
        raise TxBroadcastShapeError("utxo exceeds dedicated anchor amount cap")
    if (type(utxo.vout) is not int or not 0 <= utxo.vout <= 10_000
            or not isinstance(utxo.txid, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", utxo.txid)):
        raise TxBroadcastShapeError("invalid anchor outpoint")

    address = priv.address(network=priv.network or None)
    if utxo.address != address:
        raise TxBroadcastShapeError(
            "utxo address does not belong to the anchor key "
            f"(utxo={utxo.address} key={address})"
        )

    src = _utxo_source(utxo)
    tx = Transaction()
    tx.add_input(TransactionInput(
        source_transaction=src,
        source_output_index=utxo.vout,
        source_txid=utxo.txid,
        unlocking_script_template=P2PKH().unlock(priv),
        sighash=SIGHASH_FLAG,
    ))
    tx.add_output(TransactionOutput(OpReturn().lock([payload]), 0))
    tx.add_output(TransactionOutput(P2PKH().lock(address), None, change=True))
    try:
        fee = tx.fee(SatoshisPerKilobyte(fee_sat_per_kb))
    except (ValueError, IndexError) as e:
        # SDK raises InsufficientFunds(ValueError) / IndexError when the UTXO
        # cannot cover the fee; normalize to our typed error.
        raise TxBroadcastShapeError(
            f"utxo ({utxo.satoshis} sats) cannot cover fee: {e}"
        ) from None
    if not 0 < fee <= MAX_FEE_SATOSHIS:
        raise TxBroadcastShapeError("absolute fee exceeds safety cap")
    tx.sign()
    if len(tx.outputs) != 2:
        # the SDK drops the change output when the UTXO cannot fund it
        raise TxBroadcastShapeError(
            f"utxo ({utxo.satoshis} sats) cannot cover fee {fee}"
        )
    change = tx.outputs[1].satoshis
    if change is None or change < 0:
        raise TxBroadcastShapeError(
            f"utxo ({utxo.satoshis} sats) cannot cover fee {fee}"
        )
    return tx, fee


def anchor_tx_info(tx: Transaction, fee: int) -> AnchorTx:
    raw = tx.serialize()
    return AnchorTx(
        txid=tx.txid(),
        raw_hex=raw.hex(),
        fee=fee,
        change_satoshis=tx.outputs[1].satoshis,
        size_bytes=len(raw),
    )


def build_and_sign(
    priv: PrivateKey,
    utxo: UtxoState,
    payload: bytes,
    *,
    fee_sat_per_kb: int = DEFAULT_FEE_SAT_PER_KB,
) -> AnchorTx:
    tx, fee = build_anchor_tx(priv, utxo, payload, fee_sat_per_kb=fee_sat_per_kb)
    return anchor_tx_info(tx, fee)


def next_utxo_after(tx: Transaction, address: str) -> UtxoState:
    """The change output (index 1) becomes the next anchor UTXO."""
    change = tx.outputs[1]
    if change.satoshis <= 0:
        raise TxBroadcastShapeError("change output has no satoshis to chain")
    return UtxoState(
        txid=tx.txid(), vout=1, satoshis=change.satoshis, address=address
    )


def parse_tx(raw_hex: str) -> Transaction:
    """Parse a raw transaction (round-trip checks in tests)."""
    return Transaction.from_hex(raw_hex)
