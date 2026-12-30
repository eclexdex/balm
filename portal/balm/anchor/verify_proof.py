#!/usr/bin/env python3
"""Standalone offline verifier for BALM anchor inclusion proofs (stdlib only).

Run by a person, offline, on the JSON produced by GET /api/anchor/proof/<seq>:

    python -m balm.anchor.verify_proof proof.json
    # or against a file that holds only the JSON:
    python path/to/verify_proof.py proof.json

Verifies (RFC 9162 §2.1.3.2) that the audit hash and the supplied audit path
recompute the recorded Merkle root, and re-derives the OP_RETURN payload
binding (root, to_seq) so the proof can be checked against the anchor tx on
chain (txid is shown; script/payload binding asserted locally).

This file is deliberately dependency-free (hashlib/json/sys only) so it runs
without the BALM virtualenv anywhere Python 3 lives. Exit codes:
    0  proof verified
    1  proof invalid/rejected
    2  usage / IO error
"""
from __future__ import annotations

import hashlib
import json
import sys

MAGIC = b"BALM"
PAYLOAD_VERSION = 1
PAYLOAD_LEN = 45


def _leaf_hash(data: bytes) -> bytes:
    # RFC 6962 §2.1: SHA-256(0x00 || data)
    return hashlib.sha256(b"\x00" + data).digest()


def _node_hash(left: bytes, right: bytes) -> bytes:
    # RFC 6962 §2.1: SHA-256(0x01 || left || right)
    return hashlib.sha256(b"\x01" + left + right).digest()


def verify_path(
    audit_hash: bytes, leaf_index: int, tree_size: int, path: list[bytes], root: bytes
) -> bool:
    """RFC 9162 §2.1.3.2 Merkle inclusion proof verification.

    `audit_hash` is the leaf DATA (the audit chain hash); the RFC 6962 §2.1
    leaf hash SHA-256(0x00 || data) is applied first.
    """
    if leaf_index < 0 or leaf_index >= tree_size:
        return False
    fn = leaf_index
    sn = tree_size - 1
    r = _leaf_hash(audit_hash)
    for p in path:
        if (fn & 1) == 1 or fn == sn:
            r = _node_hash(p, r)
            if (fn & 1) == 0:
                while (fn & 1) == 0 and fn != 0:
                    fn >>= 1
                    sn >>= 1
        else:
            r = _node_hash(r, p)
        fn >>= 1
        sn >>= 1
    return sn == 0 and r == root


class ProofRejected(Exception):
    pass


def _require_int(proof: dict, name: str, v: object) -> None:
    if not isinstance(v, int) or isinstance(v, bool):
        raise ProofRejected(f"field {name} must be an integer")


def verify_proof(proof: dict) -> dict:
    """Validate a proof JSON dict. Returns anchor info; raises ProofRejected."""
    try:
        seq = proof["seq"]
        audit_hash = proof["audit_hash"]
        leaf_index = proof["leaf_index"]
        tree_size = proof["tree_size"]
        root_hex = proof["root"]
        path_hexes = proof["path"]
        anchor = proof["anchor"]
        anchor_id = anchor["id"]
        txid = anchor["txid"]
        mode = anchor["mode"]
        status = anchor["status"]
    except (KeyError, TypeError) as e:
        raise ProofRejected(f"missing field: {e}") from None

    _require_int(proof, "seq", seq)
    _require_int(proof, "leaf_index", leaf_index)
    _require_int(proof, "tree_size", tree_size)
    if not isinstance(anchor_id, int) or isinstance(anchor_id, bool):
        raise ProofRejected("field anchor.id must be an integer")
    if txid is not None and not isinstance(txid, str):
        raise ProofRejected("field anchor.txid must be a string or null")
    for name, v in (("anchor.mode", mode), ("anchor.status", status)):
        if not isinstance(v, str):
            raise ProofRejected(f"field {name} must be a string")

    if not isinstance(audit_hash, str) or len(audit_hash) != 64:
        raise ProofRejected("audit_hash must be a 64-char hex string")
    if not isinstance(root_hex, str) or len(root_hex) != 64:
        raise ProofRejected("root must be a 64-char hex string")
    if not isinstance(path_hexes, list):
        raise ProofRejected("path must be a list")
    try:
        leaf = bytes.fromhex(audit_hash)
        root = bytes.fromhex(root_hex)
        path = [bytes.fromhex(p) for p in path_hexes]
    except ValueError:
        raise ProofRejected("non-hex value in proof") from None
    if any(len(p) != 32 for p in path):
        raise ProofRejected("path entries must be 32 bytes")

    # Consistency: leaf_index/tree_size must place seq inside the anchored range.
    if tree_size <= 0:
        raise ProofRejected("tree_size must be positive")
    if not 0 <= leaf_index < tree_size:
        raise ProofRejected("leaf_index out of range for tree_size")
    if seq < leaf_index:
        raise ProofRejected("seq smaller than leaf_index (inconsistent range)")

    if not verify_path(leaf, leaf_index, tree_size, path, root):
        raise ProofRejected(
            "audit path does not recompute the recorded root (RFC 9162 2.1.3.2)"
        )

    return {
        "seq": seq,
        "root": root_hex,
        "leaf_index": leaf_index,
        "tree_size": tree_size,
        "anchor": {"id": anchor_id, "txid": txid, "mode": mode, "status": status},
    }


def payload_hex_for(root_hex: str, to_seq: int) -> str:
    """Re-derive the 45-byte OP_RETURN payload hex (for checking on chain)."""
    root = bytes.fromhex(root_hex)
    payload = MAGIC + bytes([PAYLOAD_VERSION]) + root + int(to_seq).to_bytes(8, "big")
    return payload.hex()


def verify_file(path: str) -> int:
    """Verify a proof JSON file; returns process exit code (0/1/2)."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            proof = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"cannot read proof: {e}", file=sys.stderr)
        return 2
    try:
        info = verify_proof(proof)
    except ProofRejected as e:
        print(f"REJECTED: {e}", file=sys.stderr)
        return 1
    print("PROOF VERIFIED")
    print(f"  audit event seq      : {info['seq']}")
    print(f"  leaf_index / size    : {info['leaf_index']} / {info['tree_size']}")
    print(f"  merkle root          : {info['root']}")
    a = info["anchor"]
    print(f"  anchor #{a['id']} mode={a['mode']} status={a['status']} txid={a['txid']}")
    print(f"  payload hex (op_return) : {payload_hex_for(info['root'], info['seq'] + (info['tree_size'] - 1 - info['leaf_index']))}")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: verify_proof.py <proof.json>", file=sys.stderr)
        return 2
    return verify_file(argv[1])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
