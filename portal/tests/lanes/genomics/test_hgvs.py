"""HGVS sanity checks via the RX7-ported validator against the fixture reference."""
from balm.lanes.genomics.engine import hgvs


def check(gene, c, p, refdb, transcript=None):
    return hgvs.check_variant(gene, c, p, transcript, refdb)


def test_kras_g12d_validates(refdb):
    res = check("KRAS", "NM_033360.4:c.35G>A", "p.G12D", refdb)
    assert res["errors"] == []
    assert res["checks"]["c_ref"] == "match"
    assert res["checks"]["c_p_consistent"] is True
    assert res["normalized"]["p3"] == "p.Gly12Asp"


def test_kras_wrong_reference_base_is_error(refdb):
    res = check("KRAS", "NM_033360.4:c.34A>T", "p.V12L", refdb)
    assert res["checks"]["c_ref"] == "mismatch"
    assert any("reference base" in e for e in res["errors"])


def test_kras_c_p_inconsistent_is_error(refdb):
    res = check("KRAS", "NM_033360.4:c.35G>A", "p.G13D", refdb)
    assert res["checks"]["c_p_consistent"] is False
    assert any("predicts" in e for e in res["errors"])


def test_kras_synonymous_pair(refdb):
    # codon 12 GGT: c.36T>C -> GGC still Gly
    res = check("KRAS", "NM_033360.4:c.36T>C", "p.G12=", refdb)
    assert res["errors"] == []
    assert res["checks"]["c_p_consistent"] is True


def test_transcript_of_other_gene(refdb):
    res = check("KRAS", "NM_033360.4:c.35G>A", "p.G12D", refdb, transcript="NM_004333.6")
    assert res["checks"]["transcript"] == "transcript_of_other_gene"
    assert any("belongs to" in e for e in res["errors"])


def test_non_mane_transcript_warns(refdb):
    res = check("KRAS", "NM_033360.4:c.35G>A", "p.G12D", refdb, transcript="NM_777777.9")
    assert res["checks"]["transcript"] == "non_mane_transcript"
    assert any("not the MANE Select" in w for w in res["warnings"])


def test_position_beyond_cds(refdb):
    res = check("KRAS", "NM_033360.4:c.5000G>A", "p.?1667L", refdb)
    assert any("beyond the CDS" in e for e in res["errors"])


def test_malformed_c_zero(refdb):
    res = check("KRAS", "NM_033360.4:c.0A>T", None, refdb)
    assert any("c.0 does not exist" in e for e in res["errors"])


def test_malformed_p_strings():
    for bad in ("p.12D", "p.Gly12", "p.XYZ9K", "p.G12Dextra"):
        pc, errs = hgvs.parse_p(bad)
        assert errs or (pc and pc.kind == "unknown"), bad


def test_malformed_dna_strings():
    for bad in ("c.35G>", "c.-5_4ins", "g.100A", "chr1:g.35G>A"):
        d, errs = hgvs.parse_dna(bad)
        assert errs, bad


def test_g_level_parse():
    d, errs = hgvs.parse_dna("NC_000012.12:g.25245347C>T")
    assert errs == []
    assert d.level == "g" and d.kind == "sub"
    assert d.norm() == "NC_000012.12:g.25245347C>T"


def test_no_reference_no_checks(no_refdb):
    res = check("KRAS", "NM_033360.4:c.35G>A", "p.G12D", no_refdb)
    assert res["errors"] == []  # syntax-only when the ref DB is absent
    assert "reference" not in res["checks"] or \
        res["checks"].get("reference") == "not_checked:no_reference_or_gene"


def test_syng1_hand_built_transcript(refdb):
    # SYNG1 codon 4 = CGA (R4); c.11G>A -> CAA -> Q4
    res = check("SYNG1", "NM_999999.1:c.11G>A", "p.R4Q", refdb)
    assert res["errors"] == []
    assert res["checks"]["c_ref"] == "match"
    assert res["checks"]["c_p_consistent"] is True


def test_frameshift_consistency_flag(refdb):
    # KRAS synthetic transcript: c.34_36del (3 nt) is in-frame -> fs p. is an error
    res = check("KRAS", "NM_033360.4:c.34_36del", "p.G12Vfs*13", refdb)
    assert res["checks"].get("c_p_consistent") is False


def test_revcomp_helper():
    # RX7's minimal table maps only ACGTN; other letters pass through untouched
    assert hgvs.revcomp("ATGC") == "GCAT"
    assert hgvs.revcomp("AARYK") == "KYRTT"
