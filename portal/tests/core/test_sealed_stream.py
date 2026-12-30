"""balm.core.sealed_stream: one sealed file written and read in pieces.

It is what keeps the account export off the heap (bug scan 2026-11-22, S5),
so it has to refuse everything a single sealed value refuses, and also what
only a file in pieces can suffer: a piece changed, dropped, moved, repeated,
taken from another file, the end cut off, something added after the end.
Synthetic data only.
"""
from __future__ import annotations

import io
import os
import struct

import pytest

from balm.core import crypto, sealed_stream
from balm.core.sealed_stream import MAGIC, SealedWriter, read_pieces

PIECE = 64          # small pieces: every case below crosses several of them
LABEL = "export:u_synthetic:j_synthetic"
HEAD = struct.Struct(">BI")


@pytest.fixture()
def key():
    return crypto.UserKey(os.urandom(32))


def seal(key, data: bytes, *, label: str = LABEL, piece: int = PIECE, step: int | None = None) -> bytes:
    out = io.BytesIO()
    writer = SealedWriter(out, key, label, piece=piece)
    step = step or len(data) or 1
    for at in range(0, len(data), step):
        writer.write(data[at:at + step])
    writer.close()
    assert writer.plain_bytes == len(data)
    return out.getvalue()


def opened(key, sealed: bytes, *, label: str = LABEL) -> bytes:
    return b"".join(read_pieces(io.BytesIO(sealed), key, label))


def frames(sealed: bytes) -> list[bytes]:
    """The file's frames, each with its 5-byte head."""
    assert sealed.startswith(MAGIC)
    at, out = len(MAGIC), []
    while at < len(sealed):
        _kind, length = HEAD.unpack_from(sealed, at)
        out.append(sealed[at:at + HEAD.size + length])
        at += HEAD.size + length
    return out


def refused(key, sealed: bytes, **kw) -> None:
    """Nothing of a bad file is accepted as a whole file. Pieces before the bad
    one were authenticated and may have been handed out; the error is what
    tells the reader the file is not whole."""
    with pytest.raises(crypto.CryptoError):
        opened(key, sealed, **kw)


@pytest.mark.parametrize("size", [0, 1, PIECE - 1, PIECE, PIECE + 1, 3 * PIECE, 3 * PIECE + 7, 1000])
@pytest.mark.parametrize("step", [None, 1, 5, PIECE, PIECE + 3])
def test_what_is_written_is_what_is_read_whatever_the_sizes(key, size, step):
    data = os.urandom(size)
    sealed = seal(key, data, step=step)
    assert opened(key, sealed) == data
    kinds = [f[0] for f in frames(sealed)]
    assert kinds[-1] == 1 and set(kinds[:-1]) <= {0}, "exactly one last piece, at the end"
    assert all(len(p) <= PIECE for p in read_pieces(io.BytesIO(sealed), key, LABEL))


def test_the_plaintext_is_not_in_the_file_and_two_seals_of_one_text_differ(key):
    data = b"SYNTHETIC-CLINICAL-MARKER " * 40
    one, two = seal(key, data), seal(key, data)
    assert b"SYNTHETIC-CLINICAL-MARKER" not in one
    assert one != two and opened(key, one) == opened(key, two) == data


def test_the_writer_never_holds_more_than_one_piece(key):
    out = io.BytesIO()
    writer = SealedWriter(out, key, LABEL, piece=PIECE)
    for chunk in (b"a" * 10, b"b" * (PIECE * 5 + 3), b"c" * PIECE, b"d"):
        writer.write(chunk)
        assert len(writer._buf) < PIECE
    writer.close()
    assert opened(key, out.getvalue()) == b"a" * 10 + b"b" * (PIECE * 5 + 3) + b"c" * PIECE + b"d"
    with pytest.raises(ValueError):
        writer.write(b"after the end")


def test_every_single_changed_byte_is_refused(key):
    data = os.urandom(3 * PIECE + 11)
    sealed = seal(key, data)
    for at in range(len(sealed)):
        bad = bytearray(sealed)
        bad[at] ^= 0x01
        refused(key, bytes(bad))


def test_a_file_cut_short_is_refused_at_every_length(key):
    sealed = seal(key, os.urandom(3 * PIECE + 11))
    for length in range(len(sealed)):
        refused(key, sealed[:length])
    # cut exactly between two pieces: every piece left is genuine, the end is missing
    parts = frames(sealed)
    assert len(parts) == 4
    for keep in range(len(parts)):
        refused(key, MAGIC + b"".join(parts[:keep]))


def test_pieces_moved_repeated_or_left_out_are_refused(key):
    sealed = seal(key, os.urandom(4 * PIECE + 5))
    a, b, c, d, last = frames(sealed)
    for order in ([b, a, c, d, last], [a, c, b, d, last], [a, b, d, last],      # swapped, one left out
                  [a, a, b, c, d, last], [a, b, c, d, d, last],               # one repeated
                  [last, a, b, c, d], [a, b, c, last, d], [a, b, c, d]):      # the end moved or gone
        refused(key, MAGIC + b"".join(order))
    assert opened(key, MAGIC + b"".join([a, b, c, d, last]))  # the control: the true order opens


def test_nothing_may_follow_the_end(key):
    sealed = seal(key, os.urandom(2 * PIECE))
    refused(key, sealed + b"\x00")
    refused(key, sealed + frames(sealed)[-1])
    refused(key, sealed + sealed[len(MAGIC):])


def test_a_last_piece_cannot_be_passed_off_as_a_middle_one_or_the_reverse(key):
    """The kind byte in the frame is a hint; what counts is sealed with the piece."""
    sealed = seal(key, os.urandom(2 * PIECE + 9))
    parts = frames(sealed)
    flipped_last = bytes([0]) + parts[-1][1:]
    flipped_first = bytes([1]) + parts[0][1:]
    refused(key, MAGIC + b"".join(parts[:-1]) + flipped_last)
    refused(key, MAGIC + flipped_first)                       # "the file ends after its first piece"
    refused(key, MAGIC + flipped_first + b"".join(parts[1:]))


def test_a_piece_of_another_file_or_another_key_is_refused(key):
    data = os.urandom(2 * PIECE + 9)
    mine = seal(key, data)
    other_job = seal(key, data, label="export:u_synthetic:j_other")
    refused(key, mine, label="export:u_synthetic:j_other")
    refused(key, MAGIC + frames(other_job)[0] + b"".join(frames(mine)[1:]))   # same place, same text, other file
    refused(crypto.UserKey(os.urandom(32)), mine)


def test_not_a_sealed_file_and_absurd_lengths_are_refused_without_reading_them(key):
    refused(key, b"")
    refused(key, b"PK\x03\x04 a plain zip is not a sealed file")
    huge = MAGIC + HEAD.pack(0, 2**31) + b"x" * 64
    refused(key, huge)                                         # never tries to allocate 2 GB
    refused(key, MAGIC + HEAD.pack(7, 40) + b"x" * 40)        # unknown kind
    refused(key, MAGIC + HEAD.pack(1, 3) + b"xyz")            # shorter than any sealed value


def test_piece_size_is_bounded():
    key = crypto.UserKey(os.urandom(32))
    for bad in (0, -1, sealed_stream.MAX_PIECE + 1):
        with pytest.raises(ValueError):
            SealedWriter(io.BytesIO(), key, LABEL, piece=bad)
    assert sealed_stream.PIECE <= sealed_stream.MAX_PIECE
