"""Streaming byte/line sources for genomic files (bounded memory, CONTRACT §8 genomics).

Files up to 2 GB must parse without loading the whole file into memory: sources
are read as binary streams and lines are yielded lazily. Gzip is handled with
a streaming GzipFile (never gzip.decompress of the whole blob).

Decrypted user bytes stay in memory: the ingest job passes the bytes
BlobStore.get() returns straight through; each call below wraps them in a
fresh io.BytesIO (bytes input) or streams a GzipFile over that BytesIO for
.gz. Nothing is ever spooled to disk (CONTRACT §3; proven by
tests/lanes/genomics/test_privacy.py).
"""
from __future__ import annotations

import gzip
import io
import os
import time
from typing import BinaryIO, Iterable, Iterator

GZ_MAGIC = b"\x1f\x8b"
# Deliberately above the 200 MB / ~5.4M-variant synthetic gate. These are
# independent absolute budgets, NOT a compression-ratio heuristic.
MAX_DECOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024
MAX_INPUT_LINES = 12_000_000
MAX_RECORDS = 10_000_000
MAX_LINE_BYTES = 4 * 1024 * 1024
MAX_ELAPSED_SECONDS = 480.0


class IngestLimit(ValueError):
    """A stable machine error; never contains filenames, samples or input."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class WorkBudget:
    """One cumulative budget across sniffing, decompression, parsing and writes."""

    def __init__(self, *, max_bytes=None, max_lines=None, max_records=None,
                 max_seconds=None, max_line_bytes=None):
        self.max_bytes = MAX_DECOMPRESSED_BYTES if max_bytes is None else max_bytes
        self.max_lines = MAX_INPUT_LINES if max_lines is None else max_lines
        self.max_records = MAX_RECORDS if max_records is None else max_records
        self.max_seconds = MAX_ELAPSED_SECONDS if max_seconds is None else max_seconds
        self.max_line_bytes = MAX_LINE_BYTES if max_line_bytes is None else max_line_bytes
        self.started = time.monotonic()
        self.bytes = self.lines = self.records = 0

    def check(self):
        if time.monotonic() - self.started >= self.max_seconds:
            raise IngestLimit("genomics_time_budget")

    def consume(self, size: int):
        self.check()
        self.bytes += size
        if self.bytes > self.max_bytes:
            raise IngestLimit("genomics_byte_budget")

    def line(self, size: int):
        self.consume(size)
        if size > self.max_line_bytes:
            raise IngestLimit("genomics_line_budget")
        self.lines += 1
        if self.lines > self.max_lines:
            raise IngestLimit("genomics_row_budget")

    def record(self):
        self.check()
        self.records += 1
        if self.records > self.max_records:
            raise IngestLimit("genomics_row_budget")


class _OwnedGzip(gzip.GzipFile):
    def __init__(self, source):
        self._source = source
        super().__init__(fileobj=source, mode="rb")

    def close(self):
        try:
            super().close()
        finally:
            self._source.close()


def open_binary(source: bytes | bytearray | str | os.PathLike | BinaryIO) -> BinaryIO | gzip.GzipFile:
    """Return a binary file object; gzip is unwrapped lazily.

    str input: a path unless it looks like inline text (contains a newline).
    """
    if isinstance(source, str) and "\n" not in source:
        source = source  # a path; fall through to open()
    if isinstance(source, (bytes, bytearray)):
        fh: BinaryIO = io.BytesIO(bytes(source))
    elif isinstance(source, str):
        if "\n" in source:
            fh = io.BytesIO(source.encode("utf-8", errors="replace"))
        else:
            fh = open(source, "rb")
    elif isinstance(source, os.PathLike):
        fh = open(source, "rb")
    else:
        fh = source
    if hasattr(fh, "peek"):
        magic = fh.peek(2)[:2]
    else:
        magic = fh.read(2)
        try:
            fh.seek(0)
        except OSError:
            pass
    if magic == GZ_MAGIC:
        return _OwnedGzip(fh)
    return fh


def _close(fh):
    fh.close()


def iter_lines(source: bytes | str | os.PathLike | BinaryIO, *,
               budget: WorkBudget | None = None, encoding_errors="replace") -> Iterator[str]:
    """Yield decoded lines (\\n separated, \\r stripped) from plain or gz data."""
    budget = budget or WorkBudget()
    budget.check()
    fh = open_binary(source)
    try:
        while True:
            budget.check()
            # A newline-free gzip member must not allocate its whole expansion.
            size = min(budget.max_line_bytes + 1, budget.max_bytes - budget.bytes + 1)
            raw = fh.readline(max(1, size))
            if not raw:
                break
            budget.line(len(raw))
            yield raw.decode("utf-8", errors=encoding_errors).rstrip("\r\n")
        budget.check()
    finally:
        _close(fh)


def head(source: bytes | str | os.PathLike | BinaryIO, n: int = 40, limit: int = 65536,
         *, budget: WorkBudget | None = None) -> list[str]:
    """First n text lines without reading the whole file (format sniffing)."""
    out: list[str] = []
    budget = budget or WorkBudget()
    budget.check()
    fh = open_binary(source)
    try:
        buf = b""
        consumed = 0
        while len(out) < n and consumed < limit:
            budget.check()
            chunk = fh.read(min(8192, limit - consumed,
                                max(1, budget.max_bytes - budget.bytes + 1)))
            if not chunk:
                break
            budget.consume(len(chunk))
            consumed += len(chunk)
            buf += chunk
            *done, buf = buf.split(b"\n")
            out.extend(x.decode("utf-8", errors="replace").rstrip("\r") for x in done)
        if buf and len(out) < n:
            out.append(buf.decode("utf-8", errors="replace").rstrip("\r"))
    finally:
        _close(fh)
    return out[:n]


# ---------------------------------------------------------------- sniffing
def sniff_kind(source: bytes | str | os.PathLike | BinaryIO, *, budget=None) -> str:
    """Classify a genomic file from its first lines.

    Returns one of: vcf, maf, t23, ancestry, fasta, fastq, unknown.
    """
    lines = head(source, n=30, budget=budget)
    text = "\n".join(lines)
    low = text.lower()
    if "##fileformat=vcf" in low or low.startswith("#chrom") or any(
        l.startswith("#CHROM\t") for l in lines
    ):
        return "vcf"
    if "23andme" in low and lines and lines[0].startswith("#"):
        return "t23"
    if "ancestrydna" in low:
        return "ancestry"
    if any(l.startswith("Hugo_Symbol\t") or l.startswith("Hugo_Symbol,") for l in lines):
        return "maf"
    if lines and lines[0].startswith("@") and len(lines) >= 4:
        return "fastq"
    if any(l.startswith(">") for l in lines if l.strip()):
        return "fasta"
    # bare genotype table: rsid chromosome position genotype
    gt2 = {a + b for a in "ACGT" for b in "ACGT"} | {"--", "DD", "DI", "II"}
    for l in lines:
        if not l.strip() or l.startswith("#"):
            continue
        f = l.split("\t")
        if len(f) == 4 and f[0].lower().startswith("rs") and f[3].upper() in gt2:
            return "t23"
        if len(f) == 5 and f[0].lower().startswith("rs"):
            return "ancestry"
        break
    return "unknown"
