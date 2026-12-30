"""Anchor payload (45 bytes) + OP_RETURN output script tests."""
import pytest

from balm.anchor import payload as P


def root_of(seed: str) -> bytes:
    import hashlib
    return hashlib.sha256(seed.encode()).digest()


class TestBuild:
    def test_exact_length_45(self):
        p = P.build_payload(root_of("r"), to_seq=42)
        assert len(p) == 45

    def test_layout_magic_version_root_to_seq(self):
        root = root_of("r")
        to_seq = 0xDEADBEEF
        p = P.build_payload(root, to_seq)
        assert p[:4] == b"BALM"
        assert p[4] == 0x01
        assert p[5:37] == root
        assert int.from_bytes(p[37:45], "big") == to_seq

    def test_to_seq_big_endian(self):
        # uint64 big-endian: the high byte carries small values' leading zeros
        p1 = P.build_payload(bytes(32), 1)
        assert p1[37:45] == b"\x00\x00\x00\x00\x00\x00\x00\x01"
        p2 = P.build_payload(bytes(32), 1 << 63)
        assert p2[37] == 0x80 and p2[44] == 0

    def test_to_seq_boundaries(self):
        assert P.build_payload(bytes(32), 0)[37:] == bytes(8)
        big = P.build_payload(bytes(32), 2**64 - 1)
        assert big[37:] == b"\xff" * 8

    def test_rejects_bad_root_size(self):
        with pytest.raises(P.PayloadError):
            P.build_payload(bytes(31), 1)
        with pytest.raises(P.PayloadError):
            P.build_payload(bytes(33), 1)

    def test_rejects_out_of_range_to_seq(self):
        with pytest.raises(P.PayloadError):
            P.build_payload(bytes(32), -1)
        with pytest.raises(P.PayloadError):
            P.build_payload(bytes(32), 2**64)


class TestParse:
    def test_roundtrip(self):
        root, seq = root_of("x"), 12345678901234
        assert P.parse_payload(P.build_payload(root, seq)) == (root, seq)

    def test_rejects_wrong_length(self):
        with pytest.raises(P.PayloadError):
            P.parse_payload(b"BALM" + b"\x01" + bytes(32) + bytes(7))

    def test_rejects_bad_magic(self):
        p = bytearray(P.build_payload(bytes(32), 5))
        p[0:4] = b"XALM"
        with pytest.raises(P.PayloadError, match="magic"):
            P.parse_payload(bytes(p))

    def test_rejects_unknown_version(self):
        p = bytearray(P.build_payload(bytes(32), 5))
        p[4] = 0x02
        with pytest.raises(P.PayloadError, match="version"):
            P.parse_payload(bytes(p))


class TestOutputScript:
    def test_op_false_op_return_push45(self):
        p = P.build_payload(bytes(32), 7)
        script = P.output_script(p)
        assert script == b"\x00\x6a\x2d" + p
        assert script[0] == 0x00  # OP_FALSE
        assert script[1] == 0x6A  # OP_RETURN
        assert script[2] == 45   # one-byte push of 45 bytes

    def test_rejects_non_payload(self):
        with pytest.raises(P.PayloadError):
            P.output_script(b"short")
