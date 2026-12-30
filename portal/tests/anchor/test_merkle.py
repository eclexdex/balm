"""RFC 6962 Merkle tree hash + RFC 9162 §2.1.3.2 verifier tests.

Reference vectors: the Certificate Transparency / RFC 6962 test-vector set,
reproduced from
  https://github.com/google/certificate-transparency
  python/ct/crypto/merkle_test.py  (TreeHasherTest.test_vector_leaves /
  .test_vector_hashes)
which itself traces to the CT reference implementation of RFC 6962.
"""
import hashlib
import random

import pytest

from balm.anchor import merkle

# (leaf data list prefix sizes 0..8, expected MTH hex) — source above.
CT_LEAF_DATA = [
    b"",
    b"\x00",
    b"\x10",
    b"\x20\x21",
    b"\x30\x31",
    b"\x40\x41\x42\x43",
    b"\x50\x51\x52\x53\x54\x55\x56\x57",
    bytes(range(0x60, 0x70)),
]
CT_ROOTS = [
    "6e340b9cffb37a989ca544e6bb780a2c78901d3fb33738768511a30617afa01d",
    "fac54203e7cc696cf0dfcb42c92a1d9dbaf70ad9e621f4bd8d98662f00e3c125",
    "aeb6bcfe274b70a14fb067a5e5578264db0fa9b51af5e0ba159158f329e06e77",
    "d37ee418976dd95753c1c73862b9398fa2a2cf9b4ff0fdfe8b30cd95209614b7",
    "4e3bbb1f7b478dcfe71fb631631519a3bca12c9aefca1612bfce4c13a86264d4",
    "76e67dadbcdf1e10e1b74ddc608abd2f98dfb16fbce75277b5232a127f2087ef",
    "ddb89be403809e325750d3d263cd78929c2942b7942a34b77e122c9594a74c8c",
    "5dc9da79a70659a9ad559cb701ded9a2ab9d823aad2f4960cfe370eff4604328",
]


class TestRfc6962Vectors:
    def test_empty_tree_is_sha256_of_empty_string(self):
        # RFC 6962 §2.1: MTH({}) = SHA-256("")
        assert merkle.merkle_root([]) == hashlib.sha256(b"").digest()

    @pytest.mark.parametrize("n", range(1, 9))
    def test_ct_reference_roots(self, n):
        got = merkle.merkle_root(CT_LEAF_DATA[:n]).hex()
        assert got == CT_ROOTS[n - 1]

    def test_leaf_hash_prefix_0x00(self):
        assert merkle.hash_leaf(b"") == hashlib.sha256(b"\x00").digest()
        assert merkle.hash_leaf(b"\x10") == hashlib.sha256(b"\x00\x10").digest()

    def test_node_hash_prefix_0x01(self):
        l, r = bytes(32), bytes([1]) * 32
        assert merkle.hash_node(l, r) == hashlib.sha256(b"\x01" + l + r).digest()

    def test_split_rule_largest_power_of_two_below_n(self):
        # k must be the largest power of two strictly smaller than n
        assert merkle._split_point(2) == 1
        assert merkle._split_point(3) == 2
        assert merkle._split_point(4) == 2
        assert merkle._split_point(5) == 4
        assert merkle._split_point(8) == 4
        assert merkle._split_point(9) == 8


def naive_root(leaves):
    """Independent implementation: CompactMerkleTree-style incremental fold.

    Pushes leaves one at a time, merging equal-sized perfect subtrees (this is
    the CT compact-tree algorithm), then folds the strictly-decreasing stack
    right-associatively. Structurally different from the top-down split
    recursion in balm.anchor.merkle; same roots if both are RFC 6962 correct.
    """
    def h(b: bytes) -> bytes:
        return hashlib.sha256(b).digest()

    if not leaves:
        return h(b"")
    stack: list[tuple[int, bytes]] = []  # (perfect-subtree size, hash)
    for d in leaves:
        cur = h(b"\x00" + d)
        size = 1
        while stack and stack[-1][0] == size:
            psize, phash = stack.pop()
            cur = h(b"\x01" + phash + cur)
            size += psize
        stack.append((size, cur))

    def fold(st: list[tuple[int, bytes]]) -> bytes:
        if len(st) == 1:
            return st[0][1]
        return h(b"\x01" + st[0][1] + fold(st[1:]))

    return fold(stack)


class TestProperty:
    @pytest.mark.parametrize("n", range(1, 65))
    def test_every_leaf_of_every_n_proves(self, n):
        rng = random.Random(n)
        leaves = [rng.randbytes(32) for _ in range(n)]
        root = merkle.merkle_root(leaves)
        for m in range(n):
            path = merkle.inclusion_path(m, leaves)
            assert merkle.verify_inclusion_path(
                merkle.hash_leaf(leaves[m]), m, n, path, root
            ), f"inclusion proof failed n={n} m={m}"

    @pytest.mark.parametrize("n", [1, 2, 3, 5, 8, 13, 33, 64])
    def test_matches_independent_naive_implementation(self, n):
        leaves = [f"independent-{i}".encode() for i in range(n)]
        assert merkle.merkle_root(leaves) == naive_root(leaves)

    @pytest.mark.parametrize("n", [2, 3, 5, 8, 12, 64])
    def test_wrong_leaf_rejected(self, n):
        leaves = [hashlib.sha256(f"L{i}".encode()).digest() for i in range(n)]
        root = merkle.merkle_root(leaves)
        m = n // 2
        path = merkle.inclusion_path(m, leaves)
        other = merkle.hash_leaf(leaves[(m + 1) % n])
        assert not merkle.verify_inclusion_path(other, m, n, path, root)

    @pytest.mark.parametrize("n", [2, 5, 8])
    def test_tampered_path_rejected(self, n):
        leaves = [f"t{i}".encode() for i in range(n)]
        root = merkle.merkle_root(leaves)
        m = 0
        path = list(merkle.inclusion_path(m, leaves))
        path[0] = hashlib.sha256(b"tampered").digest()
        assert not merkle.verify_inclusion_path(
            merkle.hash_leaf(leaves[m]), m, n, path, root
        )

    def test_empty_path_single_leaf_tree(self):
        leaves = [b"solo"]
        root = merkle.merkle_root(leaves)
        assert merkle.inclusion_path(0, leaves) == []
        assert merkle.verify_inclusion_path(
            merkle.hash_leaf(leaves[0]), 0, 1, [], root
        )

    def test_path_length_matches_recursion_depth(self):
        # right-edge leaves next to a perfect subtree have the shortest paths
        for n, m, expected in [
            (1, 0, 0), (2, 0, 1), (2, 1, 1), (3, 0, 2), (3, 2, 1),
            (4, 1, 2), (5, 4, 1), (8, 3, 3), (9, 8, 1), (12, 7, 4),
        ]:
            leaves = [f"p{i}".encode() for i in range(n)]
            assert len(merkle.inclusion_path(m, leaves)) == expected, (n, m)

    def test_index_out_of_range_raises(self):
        with pytest.raises(IndexError):
            merkle.inclusion_path(3, [b"a", b"b"])
        with pytest.raises(IndexError):
            merkle.inclusion_path(-1, [b"a"])

    def test_verify_rejects_index_out_of_range(self):
        leaf = merkle.hash_leaf(b"a")
        root = merkle.merkle_root([b"a"])
        assert not merkle.verify_inclusion_path(leaf, 1, 1, [], root)
        assert not merkle.verify_inclusion_path(leaf, -1, 1, [], root)

    def test_verify_rejects_truncated_and_extended_paths(self):
        leaves = [f"x{i}".encode() for i in range(5)]
        root = merkle.merkle_root(leaves)
        path = merkle.inclusion_path(0, leaves)
        # truncated: sn never reaches 0
        assert not merkle.verify_inclusion_path(
            merkle.hash_leaf(leaves[0]), 0, 5, path[:-1], root
        )
        # extended: extra element changes r (and sn goes negative, i.e. != 0 path)
        assert not merkle.verify_inclusion_path(
            merkle.hash_leaf(leaves[0]), 0, 5, path + [merkle.hash_leaf(b"x")], root
        )

    def test_audit_hash_hexes_root_helper(self):
        leaves = [merkle.hash_leaf(b"one").hex(), merkle.hash_leaf(b"two").hex()]
        assert merkle.root_from_leaves_hex(leaves) == merkle.merkle_root(
            [bytes.fromhex(h) for h in leaves]
        ).hex()
