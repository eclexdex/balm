"""Zip handling for imaging uploads — zip-bomb and path-traversal safe.

Rules (CONTRACT §8 imaging):
  * hard caps on entry count, per-entry size and total uncompressed size;
  * a cap on how far the archive AS A WHOLE may expand: what it unpacks to may
    not exceed a small free allowance plus MAX_RATIO times its own size (the
    classic zip-bomb defence, see "The ratio rule" below);
  * every cap is checked against the sizes the archive states BEFORE anything
    is unpacked, and no entry is ever unpacked past the size it states (one
    that holds more, or less, is refused);
  * entries are NEVER extracted to disk paths taken from the archive; we read
    them into memory and only ever use a sanitised basename for display;
  * a zip inside the zip is NEVER opened: it comes back as one ordinary entry
    (and is then refused as "not a medical image"), so nesting cannot multiply
    anything past the caps above.
Any violation raises ZipRejected (the whole upload of that zip is refused with
a clear reason that says what to do) — we never partially trust an archive.

The entry cap is sized for real studies: a CT or MRI is routinely 500 to 3,000
pictures, one file each, plus the viewer programs and index files a disc
carries. What bounds the memory and disk an archive can cost is the total
uncompressed size, which is unchanged; the entry cap bounds the number of
stored files and ingest steps one upload can cause.

The ratio rule. A zip bomb is a small upload that unpacks to the most the
caps allow. The rule used to be per entry (no file may unpack to more than
200 times its packed size), and that refused ordinary studies whole: a blank
slice of a CT or MRI is one value repeated and packs about 1,000 to 1, and
studies often have such slices (the ends of a volume, a padded reformat).
The test is now made on the whole archive:

    unpacked total <= RATIO_FREE_BYTES + MAX_RATIO x the zip's own size

  * The archive's own size is the bytes that were actually sent. It cannot be
    understated, and entries that share packed data (the overlapping-file
    bomb) gain nothing: the sum of what they unpack to is what is counted.
  * Every archive the per-entry rule accepted is still accepted. A blank
    slice is paid for by the real pictures beside it: a zip of 2.4 MB or more
    that fits the total cap (512 MB) always passes.
  * A bomb is still refused: one small entry that unpacks to the per-entry
    cap (64 MB from about 64 KB), or hundreds of small blank files, is far
    over the line. The most an upload can make the server unpack is the free
    allowance plus 200 times the zip bytes it sent (the per-entry rule allowed
    200 times, without the allowance).
  * RATIO_FREE_BYTES is what an upload may unpack to whatever its ratio, so a
    zip holding only a blank picture or two is not refused either. 32 MB is
    one blank picture of the largest size in ordinary use (4,096 x 4,096 at
    16 bits) and is small against what an upload may already hold in memory.
    The upload route shares ONE allowance between all the zips of a request
    (ratio_free_left), so sending many small zips together multiplies nothing.
"""
from __future__ import annotations

import io
import lzma
import posixpath
import struct
import zipfile
import zlib

MAX_ENTRIES = 5000                   # files in one zip (was 256: a 358-picture MRI did not fit)
MAX_TOTAL_BYTES = 512 * 1024 * 1024  # 512 MB uncompressed across the archive
MAX_ENTRY_BYTES = 64 * 1024 * 1024   # 64 MB per uncompressed entry
MAX_RATIO = 200                      # :1, what the whole archive unpacks to against its own size
RATIO_FREE_BYTES = 32 * 1024 * 1024  # unpacked bytes an upload may hold before the ratio counts

ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


class ZipRejected(Exception):
    """The archive violates a safety cap — refuse the whole thing."""

    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)


def is_zip(data: bytes) -> bool:
    return len(data) >= 4 and data[:4] in ZIP_MAGIC


def sanitize_name(name: str) -> str:
    """Basename only, normalised; '../' and absolute paths are never kept."""
    name = (name or "").replace("\\", "/")
    base = posixpath.basename(name.strip("/"))
    return base


def unsafe_name(name: str) -> bool:
    """True when an entry name tries to escape its directory."""
    n = (name or "").replace("\\", "/")
    if not n or n.startswith("/") or n.startswith("~"):
        return True
    parts = [p for p in n.split("/") if p not in ("", ".")]
    return any(p == ".." for p in parts) or not parts


def is_clutter(name: str) -> bool:
    """Entries a Mac adds to every zip it makes and that are never a scan: the
    `__MACOSX/` shadow folder, AppleDouble `._name` twins (one per real file,
    which would halve the room in the entry cap) and `.DS_Store`."""
    n = (name or "").replace("\\", "/")
    parts = [p for p in n.split("/") if p]
    if not parts:
        return False
    return parts[0] == "__MACOSX" or parts[-1].startswith("._") or parts[-1] == ".DS_Store"


def _mb(size: int) -> int:
    return max(1, size // (1024 * 1024))


def ratio_free_left(free: int, unpacked: int, packed: int, *, max_ratio: int = MAX_RATIO) -> int:
    """What is left of an upload's free allowance (RATIO_FREE_BYTES) after one
    of its zips, `packed` bytes long, unpacked to `unpacked` bytes. A zip that
    stayed within `max_ratio` times its own size used none of it."""
    return max(0, free - max(0, unpacked - max_ratio * packed))


# ERRATA E41: what a damaged archive raises while it is opened or unpacked (a
# bad deflate or LZMA stream, a header offset or version that is wrong, data
# that ends early). Each is the plain "zip_invalid" refusal, never a 500.
_DAMAGED = (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, ValueError, OSError,
            RuntimeError, NotImplementedError, struct.error, IndexError, KeyError, UnicodeDecodeError)


def read_zip(
    data: bytes,
    *,
    max_entries: int = MAX_ENTRIES,
    max_total: int = MAX_TOTAL_BYTES,
    max_entry: int = MAX_ENTRY_BYTES,
    max_ratio: int = MAX_RATIO,
    ratio_free: int = RATIO_FREE_BYTES,
) -> list[tuple[str, bytes]]:
    """Safely read every entry of an in-memory zip.

    Returns [(sanitised_basename, bytes), ...] in archive order (directories
    and Mac housekeeping entries skipped; a nested zip is returned unopened).
    Raises ZipRejected on any cap violation or unsafe entry name; nothing is
    unpacked until every cap has passed.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except _DAMAGED as e:
        raise ZipRejected("zip_invalid", f"the zip could not be opened (damaged or password-protected): {e}") from e
    with zf:
        everything = [i for i in zf.infolist() if not i.is_dir()]
        for info in everything:           # every name is checked, kept or not
            if unsafe_name(info.filename):
                raise ZipRejected(
                    "zip_unsafe_name",
                    f"a file path inside this zip points outside it ({info.filename!r}), "
                    "which is refused for safety; zip the scan folder again and retry",
                )
        infos = [i for i in everything if not is_clutter(i.filename)]
        if len(infos) > max_entries:
            raise ZipRejected(
                "zip_too_many_entries",
                f"{len(infos)} files in this zip is more than the {max_entries} one zip can "
                "hold; split it into smaller zips (for example one study, or one series "
                "folder, per zip) and upload them one after another: pictures of the same "
                "study are joined automatically",
            )
        # The sizes the archive states, checked before anything is unpacked.
        # The read below never unpacks an entry past the size it states.
        total = 0
        for info in infos:
            size = info.file_size
            if size > max_entry:
                raise ZipRejected(
                    "zip_entry_too_large",
                    f"the file {sanitize_name(info.filename)!r} inside this zip is "
                    f"{-(-size // (1024 * 1024))} MB, more "
                    f"than the {_mb(max_entry)} MB one zipped file may be; take it out of the "
                    "zip and upload it on its own, then upload the rest",
                )
            total += size
        # The ratio rule (module docstring): the whole archive against its own
        # size. Checked before the total cap so that a bomb is called a bomb.
        packed = max(len(data), 1)
        if total > ratio_free + max_ratio * packed:
            # Name the entry that weighs most (stated sizes; for the message only).
            worst = max(infos, key=lambda i: i.file_size - max_ratio * max(i.compress_size, 1))
            raise ZipRejected(
                "zip_ratio",
                f"this zip unpacks to {-(-total // packed)} times its own size (limit {max_ratio}), "
                f"which is refused for safety; the file {sanitize_name(worst.filename)!r} inside "
                "this zip is the most tightly packed: take it out of the zip and upload it on "
                "its own, or upload the folder's files without zipping them",
            )
        if total > max_total:
            raise ZipRejected(
                "zip_too_large",
                f"this zip unpacks to more than {_mb(max_total)} MB, the most one upload "
                "can hold; upload the study in parts, for example one series folder "
                "at a time",
            )
        out: list[tuple[str, bytes]] = []
        for info in infos:
            name = info.filename
            try:
                # Not zf.read(): that unpacks whatever the entry really holds
                # (hundreds of MB from an entry that states 100 bytes) and only
                # then cuts it to the stated size. A read of one byte more than
                # the entry states stops there.
                with zf.open(info) as member:
                    blob = member.read(info.file_size + 1)
            except _DAMAGED as e:
                raise ZipRejected(
                    "zip_invalid", f"entry {sanitize_name(name)!r} failed: {e}"
                ) from e
            if len(blob) != info.file_size:  # header lied about the size
                raise ZipRejected(
                    "zip_invalid",
                    f"entry {sanitize_name(name)!r} size mismatch",
                )
            out.append((sanitize_name(name), blob))
        return out
