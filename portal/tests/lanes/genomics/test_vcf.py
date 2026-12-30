"""VCF parser edge cases (VCF 4.1-4.3, multi-allelic, GT variants, gz)."""
import gzip

import pytest

from balm.lanes.genomics.engine import vcfparse
from balm.lanes.genomics.engine.reader import sniff_kind

HDR = """##fileformat=VCFv4.2
##reference=GRCh38
##FORMAT=<ID=GT,Number=1,Type=String,Description="genotype">
##FORMAT=<ID=AD,Number=R,Type=Integer,Description="depths">
##INFO=<ID=AF,Number=A,Type=Float,Description="freq">
"""


def vcf(body, samples=("SYN0001",), hdr=HDR, version="VCFv4.2"):
    header = hdr.replace("##fileformat=VCFv4.2", f"##fileformat={version}")
    cols = "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT" + \
        "".join(f"\t{s}" for s in samples)
    return header + cols + "\n" + body


def parse(text=None, *, body=None, samples=None, hdr=None, version=None, **reader_kw):
    if body is None and text is not None and "#CHROM" not in text and \
            ("\n" in text or "\t" in text):
        body = text  # bare data-line body: wrap it in a header
    if body is not None or samples is not None or hdr is not None or version is not None:
        text = vcf(body or "", samples=samples or ("SYN0001",), hdr=hdr or HDR,
                   version=version or "VCFv4.2")
    r = vcfparse.VCFReader(text, **reader_kw)
    return r, list(r)


def test_version_4_1_2_3_supported():
    for v in ("VCFv4.1", "VCFv4.2", "VCFv4.3"):
        r, vs = parse("1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\n", version=v)
        assert r.meta["version"] == v.split("v")[1]
        assert len(vs) == 1


def test_unsupported_version_rejected_by_ok_fn():
    assert vcfparse.vcf_version_ok("4.2")
    assert vcfparse.vcf_version_ok("4.1")
    assert vcfparse.vcf_version_ok("4.3")
    assert not vcfparse.vcf_version_ok("4.4")
    assert not vcfparse.vcf_version_ok(None)
    assert not vcfparse.vcf_version_ok("garbage")


def test_sniff_vcf_plain_and_gz(tmp_path):
    text = vcf("1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\n")
    assert sniff_kind(text.encode()) == "vcf"
    p = tmp_path / "x.vcf.gz"
    p.write_bytes(gzip.compress(text.encode()))
    assert sniff_kind(str(p)) == "vcf"


def test_gz_streaming_parse(tmp_path):
    text = vcf("1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\n"
               "2\t200\trs1\tG\tT\t50\tPASS\t.\tGT\t1/1\n")
    p = tmp_path / "s.vcf.gz"
    p.write_bytes(gzip.compress(text.encode()))
    r, vs = parse(str(p))
    assert [v.zygosity for v in vs] == ["het", "hom_alt"]
    assert [v.chrom for v in vs] == ["1", "2"]


def test_multiallelic_split():
    body = "12\t100\t.\tC\tG,A\t99\tPASS\t.\tGT\t1/2\n"
    r, vs = parse(body)
    assert len(vs) == 2
    assert {(v.alt, v.zygosity) for v in vs} == {("G", "het"), ("A", "het")}
    assert r.stats["multiallelic"] == 1


def test_multiallelic_zyg_for_each_alt_index():
    body = "1\t10\t.\tA\tT,G\t99\tPASS\t.\tGT\t2/2\n"
    _, vs = parse(body)
    # allele 2 hom_alt, allele 1 hom_ref
    assert vs[0].zygosity == "hom_ref"
    assert vs[1].zygosity == "hom_alt"


def test_missing_gt():
    _, vs = parse("1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t./.\n")
    assert vs[0].zygosity == "no_call"


def test_missing_gt_partially_defined():
    _, vs = parse("1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/.\n")
    assert vs[0].zygosity == "hom_ref"  # only alt-0 copy present


def test_phased_gt():
    _, vs = parse("1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0|1\n")
    assert vs[0].phased is True
    assert vs[0].zygosity == "het"


def test_haploid_hemizygous():
    _, vs = parse("Y\t100\t.\tA\tC\t50\tPASS\t.\tGT\t1\n")
    assert vs[0].zygosity == "hemizygous"


def test_sample_selection_explicit():
    body = ("1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\t1/1\n")
    _, vs = parse(body, samples=("SYN0001", "SYN0002"), sample="SYN0002")
    assert vs[0].zygosity == "hom_alt"


def test_sample_selection_unknown_errors():
    body = "1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\t1/1\n"
    with pytest.raises(vcfparse.VCFParseError, match="not in VCF samples"):
        parse(body, samples=("A", "B"), sample="NOPE")


def test_multi_sample_default_is_first_with_note():
    body = "1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\t1/1\n"
    r, vs = parse(body, samples=("SYN0001", "SYN0002"))
    assert r.sample == "SYN0001"
    assert vs[0].zygosity == "het"
    assert "multiple samples" in r.meta.get("sample_note", "")


def test_tumor_sample_autopicked():
    hdr = HDR + "##tumor_sample=TUMOR1\n##normal_sample=NORMAL1\n"
    body = "1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\t1/1\n"
    r, vs = parse(body, samples=("NORMAL1", "TUMOR1"), hdr=hdr)
    assert r.sample == "TUMOR1"
    assert vs[0].zygosity == "hom_alt"


def test_filtered_records_skipped_by_default():
    body = ("1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\n"
            "2\t200\t.\tA\tC\t50\tLowQual\t.\tGT\t0/1\n"
            "3\t300\t.\tA\tC\t50\t.\tGT\t0/1\n")
    r, vs = parse(body)
    assert len(vs) == 2
    assert r.stats["filtered_skipped"] == 1


def test_filtered_records_included_on_request():
    body = ("1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\n"
            "2\t200\t.\tA\tC\t50\tLowQual\t.\tGT\t0/1\n")
    _, vs = parse(body, include_filtered=True)
    assert len(vs) == 2
    assert vs[1].filter == "LowQual"


def test_vaf_from_ad_dp():
    body = "1\t100\t.\tA\tC\t50\tPASS\t.\tGT:AD:DP\t0/1:40,10:52\n"
    _, vs = parse(body)
    assert vs[0].vaf == pytest.approx(10 / 50)
    assert vs[0].depth == 52


def test_vaf_from_info_af():
    body = "1\t100\t.\tA\tC\t50\tPASS\tAF=0.25\tGT\t0/1\n"
    _, vs = parse(body)
    assert vs[0].vaf == pytest.approx(0.25)


def test_vaf_none_when_unavailable():
    body = "1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\n"
    _, vs = parse(body)
    assert vs[0].vaf is None


def test_symbolic_allele_flagged():
    _, vs = parse("1\t100\t.\tA\t<DEL>\t.\tPASS\t.\tGT\t0/1\n")
    assert vs[0].symbolic is True


def test_malformed_line_counted_not_fatal():
    body = "this is not a vcf line\n1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\n"
    r, vs = parse(body=body)
    assert len(vs) == 1
    assert r.stats["malformed"] == 1


def test_data_before_header_rejected():
    with pytest.raises(vcfparse.VCFParseError, match="before #CHROM"):
        parse_missing_header()


def parse_missing_header():
    return list(vcfparse.VCFReader("##fileformat=VCFv4.2\n1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\n"))


def test_no_chrom_header_rejected():
    with pytest.raises(vcfparse.VCFParseError):
        list(vcfparse.VCFReader("##fileformat=VCFv4.2\n1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\n"))


def test_csq_annotation_extracted():
    hdr = HDR + '##INFO=<ID=CSQ,Number=.,Type=String,Description="x" Format: GENE|HGVS.c|HGVS.p|IMPACT|Consequence>\n'
    body = ("12\t25245347\trsX\tC\tT\t99\tPASS\t"
            "CSQ=SYNG1|NM_999999.1:c.11G>A|NP_1:p.Arg4Gln|MODERATE|missense_variant\tGT\t0/1\n")
    _, vs = parse(body, hdr=hdr)
    v = vs[0]
    assert v.gene == "SYNG1"
    assert v.hgvs_c == "NM_999999.1:c.11G>A"
    assert v.hgvs_p == "NP_1:p.Arg4Gln"
    assert v.impact == "MODERATE"
    assert v.consequence == "missense_variant"


def test_chr_prefix_stripped():
    _, vs = parse("chr17\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\n")
    assert vs[0].chrom == "17"


def test_build_detection_37_vs_38():
    r, _ = parse("1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\n")
    assert r.meta["build"] == "GRCh38"
    hdr = HDR.replace("GRCh38", "GRCh37")
    r2, _ = parse("1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\n", hdr=hdr)
    assert r2.meta["build"] == "GRCh37"


def test_ingest_vcf_rejects_future_version():
    from balm.lanes.genomics.engine import ingest

    text = vcf("1\t100\t.\tA\tC\t50\tPASS\t.\tGT\t0/1\n", version="VCFv4.4")
    con = _mem_con()
    with pytest.raises(vcfparse.VCFParseError, match="unsupported VCF version"):
        ingest.ingest_vcf(text, con, file_id="f", user_id="u", refdb=None)


def test_ingest_vcf_inserts_rows(no_refdb):
    from balm.lanes.genomics.engine import ingest
    from balm.lanes.genomics.engine import storage
    from balm.core.crypto import UserKey

    text = vcf("1\t100\trs1\tA\tC\t50\tPASS\t.\tGT\t0/1\n")
    con = _mem_con()
    ukey = UserKey(b"\x11" * 32)  # synthetic, ephemeral test UDK
    con.execute("INSERT INTO users(id,disabled) VALUES('u1',0)")
    enc = storage.seal_record(ukey, "files", "u1", "f1", {"name": "synthetic.vcf", "sample": None, "meta": {}})
    con.execute("INSERT INTO genomics_files(id,user_id,kind,name,blob_id,created,updated,payload_enc)"
                " VALUES('f1','u1','vcf','','synthetic','','',?)", (enc,))
    con.commit()
    meta = ingest.ingest_vcf(text, con, file_id="f1", user_id="u1", refdb=no_refdb,
                             ukey=ukey, index_key=b"\x22" * 32)
    rows = con.execute("SELECT * FROM genomics_variants").fetchall()
    assert len(rows) == 1
    assert rows[0]["rsid"] is None
    assert storage.open_variant(ukey, rows[0])["rsid"] == "rs1"
    assert meta["variants"] == 1


def _mem_con():
    import sqlite3

    from balm.lanes.genomics.routes import MIGRATIONS

    con = sqlite3.Connection(":memory:")
    con.row_factory = sqlite3.Row
    for _, sql in MIGRATIONS:
        con.executescript(sql)
    con.execute("CREATE TABLE users(id TEXT PRIMARY KEY, disabled INTEGER)")
    con.execute("CREATE TABLE user_shredded(user_id TEXT PRIMARY KEY)")
    return con
