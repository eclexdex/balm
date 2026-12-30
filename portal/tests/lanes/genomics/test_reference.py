"""Local reference DB: build (fixture mode), lookups, graceful absence."""
import os

from balm.lanes.genomics import build_reference
from balm.lanes.genomics.engine import annotate
from balm.lanes.genomics.engine.reference import RefDB, default_ref_path, get_ref


def test_build_fixture_mode(tmp_path):
    out = str(tmp_path / "ref.sqlite")
    stats = build_reference.build_from_source_dir(
        os.path.join(os.path.dirname(__file__), "refdata"), out)
    assert stats["clinvar"] == 4
    assert stats["genes"] >= 11
    assert stats["seqs"] == 2
    assert os.path.exists(out)


def test_build_meta_recorded(tmp_path):
    out = str(tmp_path / "ref.sqlite")
    build_reference.build_from_source_dir(
        os.path.join(os.path.dirname(__file__), "refdata"), out)
    db = RefDB(out)
    assert db.available
    assert db.built_at  # ISO timestamp recorded at build time
    assert db.status()["clinvar_count"] == 4


def test_clinvar_by_variant(refdb):
    row = refdb.clinvar_by_variant("12", 25245347, "C", "T")
    assert row is not None
    assert row["significance"] == "Pathogenic"
    assert row["gene"] == "KRAS"
    assert row["hgvs_c"] == "NM_033360.4:c.35G>A"
    assert refdb.clinvar_by_variant("12", 1, "A", "T") is None


def test_clinvar_by_rsid(refdb):
    hits = refdb.clinvar_by_rsid("rs121913529")
    assert len(hits) == 1
    assert hits[0]["gene"] == "KRAS"


def test_gene_alias_lookup(refdb):
    g = refdb.gene("KRAS2")  # HGNC previous symbol -> KRAS
    assert g is not None and g["symbol"] == "KRAS"
    assert refdb.gene("BRAF1")["symbol"] == "BRAF"
    assert refdb.gene("NOPE") is None


def test_transcript_checks(refdb):
    tx = refdb.check_transcript("KRAS", "NM_033360.4")
    assert tx["status"] == "mane_select"
    assert tx["mane_select"] == "NM_033360.4"
    other = refdb.check_transcript("KRAS", "NM_004333.6")
    assert other["status"] == "transcript_of_other_gene"
    non = refdb.check_transcript("KRAS", "NM_777777.7")
    assert non["status"] == "non_mane_transcript"
    none_rep = refdb.check_transcript("KRAS", None)
    assert none_rep["status"] == "not_reported"


def test_seq_for_codon12(refdb):
    s = refdb.seq_for("KRAS")
    assert s["transcript"] == "NM_033360.4"
    codon12 = s["mrna"][s["cds_start"] + 33: s["cds_start"] + 36]
    assert codon12 == "GGT"


def test_missing_reference_is_unavailable(tmp_path):
    db = RefDB(str(tmp_path / "missing.sqlite"))
    assert db.available is False
    assert db.status() == {"available": False, "path": str(tmp_path / "missing.sqlite")}
    assert db.clinvar_by_variant("12", 25245347, "C", "T") is None
    assert db.gene("KRAS") is None


def test_annotate_with_missing_reference(no_refdb):
    ann = annotate.annotate(no_refdb, chrom="12", pos=25245347, ref="C", alt="T",
                            rsid="rs121913529", gene="KRAS")
    assert ann["reference_available"] is False
    assert ann["significance"] is None


def test_annotate_clinvar_hit(refdb):
    ann = annotate.annotate(refdb, chrom="12", pos=25245347, ref="C", alt="T",
                            rsid="rs121913529")
    assert ann["significance"] == "Pathogenic"
    assert ann["gene"] == "KRAS"
    assert ann["source"] == "local ClinVar subset"
    # HGVS sanity runs against the local sequence
    assert ann["hgvs_checks"]["checks"]["c_ref"] == "match"


def test_annotate_pgx_marker_lookup(refdb):
    ann = annotate.annotate(refdb, chrom="10", pos=94781859, ref="G", alt="A",
                            rsid="rs4244285")
    assert ann["pgx_marker"]["gene"] == "CYP2C19"
    assert ann["gene"] == "CYP2C19"


def test_default_ref_path_env(tmp_path, monkeypatch):
    monkeypatch.setenv("BALM_GENOMICS_REF", str(tmp_path / "custom.sqlite"))
    assert default_ref_path("/data") == str(tmp_path / "custom.sqlite")
    monkeypatch.delenv("BALM_GENOMICS_REF")
    assert default_ref_path("/data") == os.path.join("/data", "genomics_reference.sqlite")


def test_get_ref_cached_per_path(ref_db_path):
    assert get_ref(ref_db_path) is get_ref(ref_db_path)
