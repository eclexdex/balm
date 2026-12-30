"""Zip safety: entry caps, the ratio rule, total size, path traversal."""
from __future__ import annotations

import zipfile
from io import BytesIO

import pytest

import imaging_synthetic as synth
from balm.lanes.imaging.engine import zipsafe


def test_plain_zip_roundtrips_sanitized_names():
    z = synth.make_zip([("dicoms/a.dcm", b"one"), ("dicoms/sub/b.dcm", b"two")])
    entries = zipsafe.read_zip(z)
    assert [n for n, _ in entries] == ["a.dcm", "b.dcm"]
    assert [d for _, d in entries] == [b"one", b"two"]


def test_not_a_zip_is_rejected():
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(b"PK\x03\x04 nope")
    assert e.value.code == "zip_invalid"


def test_entry_count_cap():
    z = synth.make_zip([(f"f{i}.dcm", bytes([i])) for i in range(10)])
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(z, max_entries=5)
    assert e.value.code == "zip_too_many_entries"


def test_ratio_cap_kills_the_classic_bomb():
    # zeros pack about 1,000 to 1. The ratio is tested on the whole archive
    # after a free allowance (see "the ratio rule" below), so the bomb is one
    # that matters: one entry that unpacks to the most an entry may be.
    z = synth.make_zip_bomb(entries=1, size=zipsafe.MAX_ENTRY_BYTES)
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(z, max_ratio=200)
    assert e.value.code == "zip_ratio"
    assert zipsafe.is_zip(z)
    # the same small bomb the per-entry rule was tested with, held to the ratio alone
    small = synth.make_zip_bomb(entries=1, size=4 * 1024 * 1024)
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(small, max_ratio=200, ratio_free=0)
    assert e.value.code == "zip_ratio"


def test_total_uncompressed_cap():
    z = synth.make_zip([(f"f{i}.dcm", b"x" * 2000) for i in range(10)])
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(z, max_total=5000)
    assert e.value.code == "zip_too_large"


def test_per_entry_size_cap():
    z = synth.make_zip([("big.dcm", b"y" * 100000)])
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(z, max_entry=50000)
    assert e.value.code == "zip_entry_too_large"


@pytest.mark.parametrize("name", [
    "../escape.dcm", "..\\win-escape.dcm", "/abs/path.dcm", "a/../../b.dcm",
    "~/home.dcm", "",
])
def test_unsafe_names_rejected_before_any_read(name):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, b"data")  # central directory keeps the literal name
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(buf.getvalue())
    assert e.value.code == "zip_unsafe_name"


def test_directory_entries_are_skipped_not_counted():
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("dir/", b"")
        zf.writestr("dir/x.dcm", b"payload")
    entries = zipsafe.read_zip(buf.getvalue())
    assert entries == [("x.dcm", b"payload")]


def test_is_zip_detects_magic_only():
    assert zipsafe.is_zip(synth.make_zip([("a", b"b")]))
    assert not zipsafe.is_zip(b"\x89PNG\r\n\x1a\n rest")
    assert not zipsafe.is_zip(b"PK")


def test_sanitize_name_never_returns_a_path():
    for raw in ["../../etc/passwd", "C:\\x\\y.dcm", "/tmp/z.dcm", "ok.dcm"]:
        s = zipsafe.sanitize_name(raw)
        assert "/" not in s and "\\" not in s and not s.startswith(".")


def test_too_many_entries_message_says_what_to_do():
    z = synth.make_zip([(f"f{i}.dcm", bytes([i])) for i in range(7)])
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(z, max_entries=5)
    msg = e.value.message
    assert msg.startswith("7 files in this zip is more than the 5 ")
    assert "smaller zips" in msg


# ---------------------------------------------------------------- real study sizes
def _stored_zip(names) -> bytes:
    """A zip of tiny stored (uncompressed) entries: quick to build by the thousand."""
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for n in names:
            zf.writestr(n, b"x")
    return buf.getvalue()


def test_the_limits_one_zip_is_held_to():
    """The entry limit fits real studies (a CT or MRI is routinely 500 to 3,000
    pictures); the limits that bound what an archive can cost are unchanged."""
    assert zipsafe.MAX_ENTRIES == 5000
    assert zipsafe.MAX_TOTAL_BYTES == 512 * 1024 * 1024
    assert zipsafe.MAX_ENTRY_BYTES == 64 * 1024 * 1024
    assert zipsafe.MAX_RATIO == 200
    assert zipsafe.RATIO_FREE_BYTES == 32 * 1024 * 1024


@pytest.mark.parametrize("count", [358, 3000, 5000])
def test_a_zip_the_size_of_a_real_study_is_read(count):
    """358 pictures is the MRI that had to be split in two under the old limit of 256."""
    entries = zipsafe.read_zip(_stored_zip(f"series/IM{i:05d}" for i in range(count)))
    assert len(entries) == count
    assert entries[0] == ("IM00000", b"x") and entries[-1][0] == f"IM{count - 1:05d}"


def test_a_zip_over_the_entry_limit_is_refused_and_says_what_to_do():
    z = _stored_zip(f"IM{i:05d}" for i in range(5001))
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(z)
    assert e.value.code == "zip_too_many_entries"
    msg = e.value.message
    assert msg.startswith("5001 files in this zip is more than the 5000 one zip can hold")
    assert "smaller zips" in msg and "one after another" in msg
    assert "joined automatically" in msg


def test_mac_housekeeping_entries_are_skipped_and_do_not_use_up_the_limit():
    """A zip made on a Mac carries a `__MACOSX/._name` twin for every file and
    `.DS_Store` files. They are never scans; counted, they would halve the room."""
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for i in range(4):
            zf.writestr(f"study/IM{i}", bytes([65 + i]))
            zf.writestr(f"__MACOSX/study/._IM{i}", b"resource fork")
        zf.writestr("study/.DS_Store", b"finder")
        zf.writestr("study/._IM9", b"twin outside the shadow folder")
    entries = zipsafe.read_zip(buf.getvalue(), max_entries=4)
    assert entries == [("IM0", b"A"), ("IM1", b"B"), ("IM2", b"C"), ("IM3", b"D")]
    assert zipsafe.is_clutter("__MACOSX/a/._b") and zipsafe.is_clutter("a/.DS_Store")
    assert not zipsafe.is_clutter("study/IM0") and not zipsafe.is_clutter("study/MACOSX/IM0")


def test_an_unsafe_name_is_refused_even_on_an_entry_that_would_be_skipped():
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("study/IM0", b"A")
        zf.writestr("__MACOSX/../../._evil", b"x")
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(buf.getvalue())
    assert e.value.code == "zip_unsafe_name"
    assert "points outside it" in e.value.message and "zip the scan folder again" in e.value.message


def test_a_zip_inside_the_zip_is_never_opened():
    """Nesting: the inner archive comes back as one ordinary entry, unopened.
    A bomb packed inside it is never inflated, and the inner zip itself still
    has to pass the caps as the plain file it is."""
    inner_bomb = synth.make_zip_bomb(entries=3, size=2 * 1024 * 1024)     # 6 MB of zeros, a few KB packed
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("study/IM0", b"picture")
        zf.writestr("study/more.zip", inner_bomb)
    entries = zipsafe.read_zip(buf.getvalue(), max_total=64 * 1024)
    assert entries == [("IM0", b"picture"), ("more.zip", inner_bomb)]
    assert sum(len(d) for _, d in entries) < 64 * 1024, "nothing was inflated"
    # the inner zip is held to the caps as one entry
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(buf.getvalue(), max_entry=len(inner_bomb) - 1)
    assert e.value.code == "zip_entry_too_large"


def test_every_refusal_says_what_to_do():
    ratio = synth.make_zip_bomb(entries=1, size=zipsafe.MAX_ENTRY_BYTES)
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(ratio)
    assert e.value.code == "zip_ratio"
    assert "'bomb-0.dcm'" in e.value.message and "(limit 200)" in e.value.message
    assert "upload it on its own" in e.value.message
    # the message names the most tightly packed file, in the phrase used for every named file
    assert "the file 'bomb-0.dcm' inside this zip" in e.value.message
    assert "without zipping them" in e.value.message

    big = synth.make_zip([("huge.dcm", bytes(range(256)) * 12000)])        # 3 MB
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(big, max_entry=2 * 1024 * 1024)
    assert e.value.code == "zip_entry_too_large"
    assert "'huge.dcm' inside this zip is 3 MB, more than the 2 MB" in e.value.message
    assert "upload it on its own" in e.value.message

    import random
    block = random.Random(7).randbytes(16384)      # packs well, but far under 200:1
    total = synth.make_zip([(f"f{i}.dcm", block * 92) for i in range(3)])   # 3 x 1.5 MB
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(total, max_total=3 * 1024 * 1024)
    assert e.value.code == "zip_too_large"
    assert "more than 3 MB" in e.value.message and "in parts" in e.value.message


def test_a_header_that_understates_an_entry_is_refused_not_inflated():
    """The size caps are checked against the sizes the zip states; an entry
    that states less than it holds must not get past them."""
    z = bytearray(synth.make_zip([("a.dcm", b"A" * 5000 + bytes(range(256)) * 20)]))
    # central directory: uncompressed size field of the only entry
    cd = z.rfind(b"PK\x01\x02")
    z[cd + 24:cd + 28] = (100).to_bytes(4, "little")
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(bytes(z))
    assert e.value.code == "zip_invalid"


# ---------------------------------------------------------------- the ratio rule
# The ratio used to be tested per entry, and a blank slice (one value repeated:
# about 1,000 to 1) had the whole study refused. It is now tested on the whole
# archive against its own size, after a small free allowance.
MIB = 1024 * 1024
BLANK_SLICE = bytes(512 * 512 * 2)            # a blank 512 x 512 16-bit CT or MRI slice


def _forbid_unpacking(monkeypatch):
    """Any attempt to unpack an entry fails the test: a refusal has to come
    from the sizes the archive states, before anything is inflated."""
    def forbidden(*args, **kwargs):
        raise AssertionError("an entry was unpacked")
    monkeypatch.setattr(zipfile.ZipFile, "open", forbidden)
    monkeypatch.setattr(zipfile.ZipFile, "read", forbidden)


def _slices(count: int, size: int, blank) -> list[tuple[str, bytes]]:
    """`count` slices of `size` bytes: noise (packs about 1 to 1) except where
    `blank(i)` is true (zeros: packs about 1,000 to 1)."""
    import random

    rng = random.Random(11)
    return [(f"series/IM{i:05d}", bytes(size) if blank(i) else rng.randbytes(size))
            for i in range(count)]


def _quick_zip(files) -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
        for name, data in files:
            zf.writestr(name, data)
    return buf.getvalue()


def _packed_ratio(z: bytes, name: str) -> float:
    with zipfile.ZipFile(BytesIO(z)) as zf:
        info = zf.getinfo(name)
        return info.file_size / max(info.compress_size, 1)


def test_one_blank_slice_no_longer_refuses_the_study():
    files = _slices(12, len(BLANK_SLICE), blank=lambda i: i == 0)
    z = synth.make_zip(files)
    assert _packed_ratio(z, "series/IM00000") > 4 * zipsafe.MAX_RATIO, \
        "the blank slice alone is far over the old per-entry limit"
    entries = zipsafe.read_zip(z)
    assert [d for _, d in entries] == [d for _, d in files]


def test_a_zip_that_holds_only_blank_pictures_is_read_while_it_is_small():
    z = synth.make_zip([("series/IM00000", BLANK_SLICE), ("series/IM00001", BLANK_SLICE)])
    assert len(z) < 2048 and 2 * len(BLANK_SLICE) / len(z) > zipsafe.MAX_RATIO
    assert zipsafe.read_zip(z) == [("IM00000", BLANK_SLICE), ("IM00001", BLANK_SLICE)]


def test_a_3000_slice_study_with_blank_slices_is_read():
    """A long series with blank slices at both ends and scattered through it.
    Under the per-entry rule the first blank slice refused all 3,000."""
    size = 128 * 128 * 2
    files = _slices(3000, size, blank=lambda i: i < 40 or i >= 2960 or i % 10 == 0)
    blanks = sum(1 for _, d in files if d == bytes(size))
    z = _quick_zip(files)
    assert blanks == 372
    assert 3000 * size > 2 * zipsafe.RATIO_FREE_BYTES, "far more than the free allowance covers"
    assert _packed_ratio(z, "series/IM00000") > zipsafe.MAX_RATIO
    entries = zipsafe.read_zip(z)
    assert len(entries) == 3000
    assert entries[0] == ("IM00000", bytes(size)) and entries[1][1] == files[1][1]
    assert sum(1 for _, d in entries if d == bytes(size)) == blanks


def test_a_small_entry_that_unpacks_to_the_per_entry_cap_is_refused(monkeypatch):
    """The classic bomb at its largest: 64 MB from about 64 KB."""
    z = synth.make_zip_bomb(entries=1, size=zipsafe.MAX_ENTRY_BYTES)
    assert len(z) < 100 * 1024
    _forbid_unpacking(monkeypatch)
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(z)
    assert e.value.code == "zip_ratio"


def test_many_entries_at_the_per_entry_cap_are_refused(monkeypatch):
    """Eight of them are exactly the total cap, so only the ratio stops them."""
    z = synth.make_zip_bomb(entries=8, size=zipsafe.MAX_ENTRY_BYTES)
    assert 8 * zipsafe.MAX_ENTRY_BYTES == zipsafe.MAX_TOTAL_BYTES and len(z) < MIB
    _forbid_unpacking(monkeypatch)
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(z)
    assert e.value.code == "zip_ratio"


def test_many_small_blank_entries_are_refused_together(monkeypatch):
    """No entry is large, so a rule that looked only at large entries would let
    this through: 600 blank slices, 300 MB from under half a megabyte."""
    z = synth.make_zip([(f"series/IM{i:05d}", BLANK_SLICE) for i in range(600)])
    assert len(z) < MIB // 2 and 600 * len(BLANK_SLICE) < zipsafe.MAX_TOTAL_BYTES
    _forbid_unpacking(monkeypatch)
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(z)
    assert e.value.code == "zip_ratio"
    assert "times its own size (limit 200)" in e.value.message
    assert "without zipping them" in e.value.message


def test_the_ratio_line_is_exact():
    """unpacked <= free allowance + ratio x the zip's own size: on the line is
    read, one byte over is refused (no rounding either way)."""
    payload = b"A" * 5000
    z = synth.make_zip([("a.dcm", payload)])
    free = len(payload) - 3 * len(z)
    assert free > 0
    assert zipsafe.read_zip(z, max_ratio=3, ratio_free=free) == [("a.dcm", payload)]
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(z, max_ratio=3, ratio_free=free - 1)
    assert e.value.code == "zip_ratio"
    # with no free allowance the archive must stay within the ratio by itself
    enough = -(-len(payload) // len(z))                       # rounded up
    assert zipsafe.read_zip(z, max_ratio=enough, ratio_free=0) == [("a.dcm", payload)]
    with pytest.raises(zipsafe.ZipRejected):
        zipsafe.read_zip(z, max_ratio=(len(payload) - 1) // len(z), ratio_free=0)


def test_the_ratio_counts_the_bytes_that_were_sent_not_what_the_headers_state(monkeypatch):
    """A bomb whose header claims it is hardly packed at all. The per-entry
    rule believed the header; the archive's own size cannot be understated."""
    z = bytearray(synth.make_zip_bomb(entries=1, size=zipsafe.MAX_ENTRY_BYTES))
    cd = z.rfind(b"PK\x01\x02")
    z[cd + 20:cd + 24] = (60 * MIB).to_bytes(4, "little")     # central directory: packed size
    with zipfile.ZipFile(BytesIO(bytes(z))) as zf:
        info = zf.infolist()[0]
        assert info.file_size < 2 * info.compress_size, "the header states about 1 to 1"
    _forbid_unpacking(monkeypatch)
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(bytes(z))
    assert e.value.code == "zip_ratio"


def test_a_bomb_is_called_a_bomb_even_when_it_is_also_over_the_total_cap(monkeypatch):
    z = synth.make_zip_bomb(entries=9, size=zipsafe.MAX_ENTRY_BYTES)      # 576 MB stated
    _forbid_unpacking(monkeypatch)
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(z)
    assert e.value.code == "zip_ratio"


def test_an_entry_that_understates_its_size_is_never_unpacked_past_it():
    """The caps are checked against the sizes the archive states, so an entry
    must not be able to unpack to more than it states. This one states 100
    bytes and holds 64 MB: it is refused, and the 64 MB are never made."""
    import tracemalloc

    z = bytearray(synth.make_zip_bomb(entries=1, size=zipsafe.MAX_ENTRY_BYTES))
    cd = z.rfind(b"PK\x01\x02")
    z[cd + 24:cd + 28] = (100).to_bytes(4, "little")          # central directory: unpacked size
    z = bytes(z)
    tracemalloc.start()
    try:
        with pytest.raises(zipsafe.ZipRejected) as e:
            zipsafe.read_zip(z)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert e.value.code == "zip_invalid"
    assert peak < 4 * MIB, f"{peak // MIB} MB were allocated for an entry that states 100 bytes"


def test_one_free_allowance_is_shared_by_the_zips_of_an_upload():
    free = zipsafe.RATIO_FREE_BYTES
    # a zip within the ratio by itself uses none of it
    assert zipsafe.ratio_free_left(free, unpacked=100 * MIB, packed=MIB) == free
    # one that needed the allowance leaves what it did not use
    assert zipsafe.ratio_free_left(free, unpacked=24 * MIB, packed=20_000) \
        == free - (24 * MIB - 200 * 20_000)
    assert zipsafe.ratio_free_left(1000, unpacked=24 * MIB, packed=10) == 0
    # and the next zip of the same upload is held to what is left
    z = synth.make_zip([("blank.dcm", bytes(24 * MIB))])
    assert len(zipsafe.read_zip(z)) == 1
    left = zipsafe.ratio_free_left(free, unpacked=24 * MIB, packed=len(z))
    with pytest.raises(zipsafe.ZipRejected) as e:
        zipsafe.read_zip(z, ratio_free=left)
    assert e.value.code == "zip_ratio"
