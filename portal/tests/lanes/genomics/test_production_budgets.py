"""Budget regression witnesses, with deliberately tiny synthetic test limits."""
import gzip

import pytest

from balm.lanes.genomics.engine import ingest, reader


def test_gzip_decompressed_byte_budget(monkeypatch):
    monkeypatch.setattr(reader, "MAX_DECOMPRESSED_BYTES", 1024, raising=False)
    source = gzip.compress(b">synthetic\n" + b"ACGT\n" * 1000)
    with pytest.raises(ValueError, match="genomics_byte_budget"):
        ingest.ingest_fasta(source, kind="fasta")


def test_sequence_row_budget(monkeypatch):
    monkeypatch.setattr(reader, "MAX_INPUT_LINES", 4, raising=False)
    with pytest.raises(ValueError, match="genomics_row_budget"):
        ingest.ingest_fasta(b">synthetic\n" + b"ACGT\n" * 10, kind="fasta")


def test_sequence_elapsed_budget(monkeypatch):
    monkeypatch.setattr(reader, "MAX_ELAPSED_SECONDS", 0.0, raising=False)
    with pytest.raises(ValueError, match="genomics_time_budget"):
        ingest.ingest_fasta(b">synthetic\nACGT\n", kind="fasta")
