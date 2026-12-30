"""balm.core.sealed_stream — one sealed file, written and read in pieces.

`crypto.UserKey.seal` seals a value in one go: the whole plaintext and the
whole ciphertext are in memory together. That is right for a row and wrong
for a file as large as an account. Here the same primitive seals the file
piece by piece (no new cipher, the same envelope, the same key), so writing
and reading need the memory of one piece.

    file  := MAGIC, then frames, the last of them marked "last"
    frame := 1 byte kind (0 = more follow, 1 = last)
             4 bytes length, big-endian
             that many bytes = UserKey.seal(piece, aad)
    aad   := "<label>:<index>:<more|last>"

What the AAD buys, piece by piece:
  - a changed byte fails authentication (AES-GCM);
  - a piece moved, repeated or taken out of the middle fails: its place in
    the file is part of what was sealed;
  - a file cut short fails: only the final piece is sealed as "last", the
    reader insists on reaching it and on nothing following it;
  - a piece lifted from another sealed file fails: the label names this file.
The kind byte in the frame is only a hint for the reader; it is the AAD that
is authenticated, so flipping the byte fails too.

A piece is handed out only after it has been authenticated. Every failure
is a `crypto.CryptoError`.
"""
from __future__ import annotations

import struct
from typing import BinaryIO, Iterator

from . import crypto

MAGIC = b"BALM-SEALED-1\n"
PIECE = 1024 * 1024
# The largest piece a writer may be asked for, and so the largest frame a
# reader will allocate for (a damaged length must not ask for gigabytes).
MAX_PIECE = 16 * 1024 * 1024
_OVERHEAD = 1 + 12 + 16  # crypto envelope: version, nonce, tag
_HEAD = struct.Struct(">BI")
_MORE, _LAST = 0, 1


def _aad(label: str, index: int, kind: int) -> str:
    return f"{label}:{index}:{'last' if kind == _LAST else 'more'}"


class SealedWriter:
    """Seal what is written to `fileobj`, a piece at a time. `close()` seals
    the tail as the last piece and must be called for the file to be whole;
    it does not close `fileobj`."""

    def __init__(self, fileobj: BinaryIO, ukey: crypto.UserKey, label: str, *,
                 piece: int = PIECE):
        if not 1 <= int(piece) <= MAX_PIECE:
            raise ValueError("piece size out of range")
        self._out = fileobj
        self._ukey = ukey
        self._label = label
        self._piece = int(piece)
        self._buf = bytearray()
        self._closed = False
        self.pieces = 0
        self.plain_bytes = 0
        self._out.write(MAGIC)

    def _frame(self, piece: bytes, kind: int) -> None:
        sealed = self._ukey.seal(piece, _aad(self._label, self.pieces, kind))
        self._out.write(_HEAD.pack(kind, len(sealed)))
        self._out.write(sealed)
        self.pieces += 1

    def write(self, data) -> int:
        if self._closed:
            raise ValueError("write to a closed sealed file")
        view = memoryview(data).cast("B")
        size = len(view)
        self.plain_bytes += size
        at = 0
        if self._buf:  # top up the piece that was begun
            at = min(self._piece - len(self._buf), size)
            self._buf += view[:at]
            if len(self._buf) == self._piece:
                self._frame(bytes(self._buf), _MORE)
                self._buf.clear()
        while size - at >= self._piece:  # whole pieces straight from the caller's bytes
            self._frame(bytes(view[at:at + self._piece]), _MORE)
            at += self._piece
        if at < size:
            self._buf += view[at:]
        return size

    def flush(self) -> None:
        """Nothing to do: a piece is written when it is full (or at close)."""

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._frame(bytes(self._buf), _LAST)
        self._buf.clear()


def _exactly(fileobj: BinaryIO, n: int) -> bytes:
    data = fileobj.read(n)
    if data is None or len(data) != n:
        raise crypto.CryptoError("sealed file is cut short")
    return data


def read_pieces(fileobj: BinaryIO, ukey: crypto.UserKey, label: str) -> Iterator[bytes]:
    """The pieces of a sealed file, in order, each authenticated before it is
    yielded. Raises crypto.CryptoError when the file was changed, cut short,
    reordered, extended or is not this label's file."""
    if fileobj.read(len(MAGIC)) != MAGIC:
        raise crypto.CryptoError("not a sealed file")
    index = 0
    while True:
        kind, length = _HEAD.unpack(_exactly(fileobj, _HEAD.size))
        if kind not in (_MORE, _LAST) or not _OVERHEAD <= length <= MAX_PIECE + _OVERHEAD:
            raise crypto.CryptoError("sealed file has a bad frame")
        piece = ukey.open(_exactly(fileobj, length), _aad(label, index, kind))
        index += 1
        if kind == _LAST:
            if fileobj.read(1):
                raise crypto.CryptoError("sealed file has data after its end")
            if piece:
                yield piece
            return
        yield piece
