"""Anchor payload (45 bytes) and its OP_RETURN output script.

Payload layout (fixed, 45 bytes):
    offset 0  : magic     ASCII "BALM"           (4 bytes)
    offset 4  : version   0x01                   (1 byte)
    offset 5  : root      RFC 6962 Merkle root   (32 bytes, raw)
    offset 37 : to_seq    last audit seq covered (8 bytes, uint64 big-endian)

Output script = OP_FALSE OP_RETURN <push 45 bytes>:
    0x00 0x6a 0x2d <45 payload bytes>
(45 < 76 so the push is a single OP_PUSHDATA-less byte 0x2d.)
"""
from __future__ import annotations

MAGIC = b"BALM"
VERSION = 1
PAYLOAD_LEN = 45
OP_FALSE = b"\x00"
OP_RETURN = b"\x6a"
PUSH_45 = bytes([PAYLOAD_LEN])


class PayloadError(ValueError):
    pass


def build_payload(root: bytes, to_seq: int) -> bytes:
    if len(root) != 32:
        raise PayloadError(f"root must be 32 bytes, got {len(root)}")
    if not 0 <= to_seq < 1 << 64:
        raise PayloadError(f"to_seq out of uint64 range: {to_seq}")
    return MAGIC + bytes([VERSION]) + root + to_seq.to_bytes(8, "big")


def parse_payload(payload: bytes) -> tuple[bytes, int]:
    if len(payload) != PAYLOAD_LEN:
        raise PayloadError(f"payload must be {PAYLOAD_LEN} bytes, got {len(payload)}")
    if payload[:4] != MAGIC:
        raise PayloadError("bad magic (expected ASCII 'BALM')")
    if payload[4] != VERSION:
        raise PayloadError(f"unsupported payload version {payload[4]}")
    root = payload[5:37]
    to_seq = int.from_bytes(payload[37:45], "big")
    return root, to_seq


def output_script(payload: bytes) -> bytes:
    """OP_FALSE OP_RETURN <push payload> as raw script bytes (stdlib only)."""
    if len(payload) != PAYLOAD_LEN:
        raise PayloadError(f"payload must be {PAYLOAD_LEN} bytes, got {len(payload)}")
    return OP_FALSE + OP_RETURN + PUSH_45 + payload
