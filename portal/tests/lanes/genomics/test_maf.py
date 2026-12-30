"""MAF parser tests."""
from balm.lanes.genomics.engine import mafparse

MAF = """#version 2.4 synthetic
Hugo_Symbol\tChromosome\tStart_Position\tEnd_Position\tVariant_Classification\tVariant_Type\tReference_Allele\tTumor_Seq_Allele1\tTumor_Seq_Allele2\tdbSNP_RS\tt_ref_count\tt_alt_count\tHGVSc\tHGVSp_Short\tNCBI_Build
SYNG1\t7\t1000\t1000\tMissense_Mutation\tSNP\tA\tA\tG\trsSYN1\t30\t10\tNM_999999.1:c.10G>A\tp.R4Q\tGRCh38
SYNG2\t8\t2000\t2001\tNonsense_Mutation\tSNP\tAA\tAA\tAT\t.\t8\t2\t.\tp.Q10*
SYNG3\t9\t3000\t3000\tSilent\tSNP\tC\tC\tT\t.\t.\t.\t.\t.
"""


def test_basic_row_and_vaf():
    vs = list(mafparse.parse_maf(MAF))
    assert len(vs) == 3
    v = vs[0]
    assert v.gene == "SYNG1" and v.chrom == "7" and v.pos == 1000
    assert v.ref == "A" and v.alt == "G"
    assert v.vaf == 10 / 40
    assert v.rsid == "rsSYN1"
    assert v.impact == "MODERATE"


def test_nonsense_impact_high():
    vs = list(mafparse.parse_maf(MAF))
    assert vs[1].impact == "HIGH"
    assert vs[1].rsid == ""
    assert vs[1].vaf == 2 / 10


def test_missing_counts_give_none_vaf():
    vs = list(mafparse.parse_maf(MAF))
    assert vs[2].vaf is None
    assert vs[2].impact == "LOW"


def test_hgvs_passthrough():
    vs = list(mafparse.parse_maf(MAF))
    assert vs[0].hgvs_c == "NM_999999.1:c.10G>A"
    assert vs[0].hgvs_p == "p.R4Q"


def test_end_position_recorded():
    vs = list(mafparse.parse_maf(MAF))
    assert vs[1].end == 2001


def test_header_only_and_malformed():
    rows = list(mafparse.parse_maf("#c\nHugo_Symbol\tChromosome\n"))
    assert rows == []
    rows2 = list(mafparse.parse_maf("Hugo_Symbol\tChromosome\nSYN\tX\n"))  # pos not int
    assert rows2 == []
