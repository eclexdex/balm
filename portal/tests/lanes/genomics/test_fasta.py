"""FASTA/FASTQ header parsing and stats."""
import pytest

from balm.lanes.genomics.engine import fasta
from balm.lanes.genomics.engine.reader import sniff_kind

# SYNG1: ACGTACGT (8) + GGCC (4) = 12 ACGT + 4 Ns; GC = G(2+1+1)+C(2+2) = 8
FA = """>SYNG1 synthetic gene one
ACGTACGTGGCC
NNNN
>SYNG2 synthetic gene two description text
ATATATAT
"""

FQ = """@SYNR1 first read
ACGTACGTAC
+
!!!!!!!!!!
@SYNR2 second read
GGGGCCCCGG
+
!!!!!!!!!!
"""


def test_fasta_records_and_headers():
    recs = list(fasta.parse_fasta(FA))
    assert [r.ident for r in recs] == ["SYNG1", "SYNG2"]
    assert recs[0].description == "synthetic gene one"
    assert recs[1].description == "synthetic gene two description text"
    assert recs[0].length == 16
    assert recs[0].n_count == 4


def test_fasta_gc_excludes_n():
    recs = list(fasta.parse_fasta(FA))
    # SYNG1 ACGT chars: ACGTACGTGGCC -> G=4, C=4 -> 8/12
    assert recs[0].gc == pytest.approx(8 / 12, abs=1e-5)
    assert recs[1].gc == 0.0


def test_fasta_summary():
    s = fasta.summarize_fasta(FA)
    assert s.records == 2
    assert s.total_bases == 16 + 8
    assert s.n_count == 4
    assert s.first_ids == ["SYNG1", "SYNG2"]


def test_fastq_parse():
    recs = list(fasta.parse_fastq(FQ))
    assert [r.ident for r in recs] == ["SYNR1", "SYNR2"]
    assert recs[0].description == "first read"
    assert recs[0].length == 10
    assert recs[1].gc == 1.0


def test_sniff_fasta_fastq():
    assert sniff_kind(FA) == "fasta"
    assert sniff_kind(FQ) == "fastq"


def test_fastq_stray_blank_lines_tolerated():
    # keep exactly SYNR1's 4 lines, then a stray blank, then SYNR3
    fq = "\n".join(FQ.split("\n")[:4]) + "\n\n@SYNR3 x\nTTTTAAAA\n+\n!!!!!!!!\n"
    recs = list(fasta.parse_fastq(fq))
    assert [r.ident for r in recs] == ["SYNR1", "SYNR3"]


def test_ingest_fasta_summary():
    from balm.lanes.genomics.engine.ingest import ingest_fasta

    m = ingest_fasta(FA, kind="fasta")
    assert m["records"] == 2
    assert m["kind"] == "fasta"
    assert 0 < m["gc_content"] < 1
    assert m["total_bases"] == 24
    m2 = ingest_fasta(FQ, kind="fastq")
    assert m2["records"] == 2
