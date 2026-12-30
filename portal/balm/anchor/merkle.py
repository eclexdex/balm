"""RFC 6962 §2.1 Merkle Tree Hash (MTH) and §2.1.1 inclusion proof paths.

Definitions (verbatim semantics of RFC 6962 §2.1, hash = SHA-256):

  MTH(D[n]) =
    n = 0        SHA256("")                       (hash of the empty string)
    n = 1        SHA256(0x00 || D[0])             (leaf hash)
    n > 1        k = the largest power of two smaller than n
                 SHA256(0x01 || MTH(D[0:k]) || MTH(D[k:n]))   (node hash)

Inclusion proof (audit path, RFC 6962 §2.1.1) for leaf m of D[n]:
  PATH(0, [], D) = []
  PATH(m, D[n]) = PATH(m, D[0:k])  + [MTH(D[k:n])]   for m < k
                = PATH(m-k, D[k:n]) + [MTH(D[0:k])]  for m >= k

Verification algorithm: RFC 9162 §2.1.3.2 (see verify_inclusion_path).
"""
from __future__ import annotations

import hashlib
from typing import Sequence

# MTH({}) = SHA-256 of the empty string (RFC 6962 §2.1).
EMPTY_TREE_HASH = hashlib.sha256(b"").digest()

LEAF_PREFIX = b"\x00"
NODE_PREFIX = b"\x01"


def hash_leaf(data: bytes) -> bytes:
    """RFC 6962 §2.1 leaf hash: SHA-256(0x00 || data)."""
    return hashlib.sha256(LEAF_PREFIX + data).digest()


def hash_node(left: bytes, right: bytes) -> bytes:
    """RFC 6962 §2.1 node hash: SHA-256(0x01 || left || right)."""
    return hashlib.sha256(NODE_PREFIX + left + right).digest()


def _split_point(n: int) -> int:
    """k = the largest power of two strictly smaller than n (RFC 6962 §2.1)."""
    if n < 2:
        raise ValueError("split point requires n >= 2")
    k = 1 << ((n - 1).bit_length() - 1)
    return k


def merkle_root(leaves: Sequence[bytes]) -> bytes:
    """MTH over leaf *data* (each leaf is hashed here per RFC 6962 §2.1)."""
    n = len(leaves)
    if n == 0:
        return EMPTY_TREE_HASH
    if n == 1:
        return hash_leaf(leaves[0])
    k = _split_point(n)
    return hash_node(merkle_root(leaves[:k]), merkle_root(leaves[k:]))


def inclusion_path(index: int, leaves: Sequence[bytes]) -> list[bytes]:
    """RFC 6962 §2.1.1 audit path for leaf `index` (0-based) of `leaves`.

    The returned path lists sibling subtree hashes ordered bottom-up, left to
    right, exactly as consumed by the RFC 9162 §2.1.3.2 verifier.
    """
    n = len(leaves)
    if not 0 <= index < n:
        raise IndexError(f"leaf index {index} out of range for {n} leaves")
    return _path(index, 0, n, leaves)


def _path(m: int, lo: int, hi: int, leaves: Sequence[bytes]) -> list[bytes]:
    n = hi - lo
    if n == 1:
        return []
    k = _split_point(n)
    if m - lo < k:
        return _path(m, lo, lo + k, leaves) + [merkle_root(leaves[lo + k:hi])]
    return _path(m, lo + k, hi, leaves) + [merkle_root(leaves[lo:lo + k])]


def verify_inclusion_path(
    leaf_hash: bytes,
    leaf_index: int,
    tree_size: int,
    path: Sequence[bytes],
    root: bytes,
) -> bool:
    """RFC 9162 §2.1.3.2 inclusion-proof verification.

    1. Fail if leaf_index >= tree_size or leaf_index < 0.
    2. fn = leaf_index; sn = tree_size - 1; r = leaf_hash.
    3. For each p in path:
         if LSBit(fn) set, or fn == sn:
             r = SHA256(0x01 || p || r)
             if LSBit(fn) is not set:
                 right-shift fn and sn equally until LSBit(fn) is set or fn == 0
         else:
             r = SHA256(0x01 || r || p)
         right-shift fn and sn one time.
    4. Pass iff sn == 0 and r == root.
    """
    if leaf_index < 0 or leaf_index >= tree_size:
        return False
    fn = leaf_index
    sn = tree_size - 1
    r = leaf_hash
    for p in path:
        if (fn & 1) == 1 or fn == sn:
            r = hash_node(p, r)
            if (fn & 1) == 0:
                while (fn & 1) == 0 and fn != 0:
                    fn >>= 1
                    sn >>= 1
        else:
            r = hash_node(r, p)
        fn >>= 1
        sn >>= 1
    return sn == 0 and r == root


def root_from_leaves_hex(hex_hashes: Sequence[str]) -> str:
    """Convenience: MTH over audit hash hex strings (each hash is leaf data)."""
    return merkle_root([bytes.fromhex(h) for h in hex_hashes]).hex()
