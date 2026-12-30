"""API tests through the real harness: auth, isolation, consent, audit, timeline,
jobs, filters, PGx, RNA, seq tools, AI explain, export, card summary."""
import io
import time

import pytest

from balm.core import ai as ai_mod
from balm.core import audit as audit_mod
from balm.core import consent as consent_mod
from balm.core import timeline as timeline_mod

VCF_BODY = """##fileformat=VCFv4.2
##reference=GRCh38
##FORMAT=<ID=GT,Number=1,Type=String,Description="genotype">
##FORMAT=<ID=AD,Number=R,Type=Integer,Description="depths">
#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tSYNPT1
10\t94781859\trs4244285\tG\tA\t50\tPASS\t.\tGT:AD\t0/1:40,10
10\t94942290\trs1799853\tC\tT\t50\tPASS\t.\tGT:AD\t1/1:2,98
12\t25245347\trs121913529\tC\tT\t99\tPASS\t.\tGT\t0/1
12\t25245350\t.\tC\tG,A\t99\tPASS\t.\tGT\t1/2
7\t140453136\trsSYNLOWQ\tA\tT\t10\tLowQual\t.\tGT\t0/1
"""

T23 = """# 23andMe synthetic file
# rsid\tchromosome\tposition\tgenotype
rs4244285\t10\t94781859\tGA
rs4149056\t12\t21178615\tTC
rs9923231\t16\t31096368\tTT
rs12927455\t15\t63384903\tCC
"""

MATRIX = "gene\tctrl1\tctrl2\ttx1\ttx2\nG1\t10\t12\t2\t3\nG2\t5\t4\t40\t44\nG3\t8\t8\t8\t8\n"


def upload(ac, path, data, name="synthetic.vcf", mime="text/plain", qs=""):
    return ac.upload(f"{path}{qs}",
                     files=[("file", (name, io.BytesIO(data), mime))])


def wait_job(ac, job_id, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = ac.get(f"/api/genomics/jobs/{job_id}")
        assert r.status_code == 200, r.text
        st = r.json()["data"]["job"]
        if st["status"] in ("done", "failed"):
            return st
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def ingest_vcf(ac, body=VCF_BODY, name="synthetic.vcf"):
    r = upload(ac, "/api/genomics/upload", body.encode(), name=name)
    assert r.status_code == 201, r.text
    files = r.json()["data"]["files"]
    job = wait_job(ac, files[0]["job_id"])
    assert job["status"] == "done", job
    return files[0]["file_id"]


# ------------------------------------------------------------------ happy path
def test_upload_parse_and_list(harness):
    ac = harness.login()
    fid = ingest_vcf(ac)
    r = ac.get("/api/genomics/files")
    assert r.status_code == 200
    files = r.json()["data"]["files"]
    assert len(files) == 1
    f = files[0]
    assert f["status"] == "ready" and f["kind"] == "vcf"
    assert f["sample"] == "SYNPT1"
    r = ac.get(f"/api/genomics/files/{fid}")
    d = r.json()["data"]["file"]
    assert d["variant_count"] == 5  # LowQual skipped; multi-allelic splits in 2
    assert d["meta"]["build"] == "GRCh38"


def test_variants_list_and_filters(harness):
    ac = harness.login()
    ingest_vcf(ac)
    r = ac.get("/api/genomics/variants")
    d = r.json()["data"]
    assert d["total"] == 5
    # zygosity filter
    r = ac.get("/api/genomics/variants?zygosity=hom_alt")
    assert r.json()["data"]["total"] == 1  # rs1799853 1/1
    v = r.json()["data"]["variants"][0]
    assert v["rsid"] == "rs1799853" and v["vaf"] == pytest.approx(98 / 100)
    # gene filter via PGx marker annotation
    r = ac.get("/api/genomics/variants?gene=CYP2C19")
    assert r.json()["data"]["total"] == 1
    # significance filter (ClinVar subset: KRAS C>T is Pathogenic)
    r = ac.get("/api/genomics/variants?significance=Pathogenic")
    assert r.json()["data"]["total"] == 1
    assert r.json()["data"]["variants"][0]["chrom"] == "12"
    # min_vaf
    r = ac.get("/api/genomics/variants?min_vaf=0.9")
    assert r.json()["data"]["total"] == 1
    # pagination cap
    r = ac.get("/api/genomics/variants?limit=99999")
    assert r.json()["data"]["limit"] == 500
    # bad zygosity
    r = ac.get("/api/genomics/variants?zygosity=garbage")
    assert r.status_code == 400


def test_variant_detail_annotation(harness):
    ac = harness.login()
    ingest_vcf(ac)
    r = ac.get("/api/genomics/variants?chrom=12")  # any
    r = ac.get("/api/genomics/variants?significance=Pathogenic")
    vid = r.json()["data"]["variants"][0]["id"]
    r = ac.get(f"/api/genomics/variants/{vid}")
    v = r.json()["data"]["variant"]
    assert v["annotation_detail"]["significance"] == "Pathogenic"
    assert v["annotation_detail"]["gene"] == "KRAS"
    checks = v["annotation_detail"]["hgvs_checks"]
    assert checks["checks"]["c_ref"] == "match"
    assert checks["checks"]["c_p_consistent"] is True


def test_variant_detail_not_found(harness):
    ac = harness.login()
    r = ac.get("/api/genomics/variants/999999")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


# ------------------------------------------------------------------ isolation
def test_wrong_user_isolation(harness):
    a = harness.login("member")
    b = harness.login("member")
    fid = ingest_vcf(a)
    # direct object access -> 404, never 403 (no existence leak)
    assert b.get(f"/api/genomics/files/{fid}").status_code == 404
    # filtered list -> 200 with zero rows (no existence leak)
    d = b.get("/api/genomics/variants?file_id=" + fid).json()["data"]
    assert d["total"] == 0
    d = b.get("/api/genomics/variants").json()["data"]
    assert d["total"] == 0  # B sees none of A's variants
    # B cannot inspect A's job
    ra = upload(a, "/api/genomics/upload",
                b"##fileformat=VCFv4.2\n"
                b"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n")
    jid = ra.json()["data"]["files"][0]["job_id"]
    wait_job(a, jid)
    assert b.get(f"/api/genomics/jobs/{jid}").status_code == 404


# ------------------------------------------------------------------ auth+csrf
def test_auth_required(harness):
    r = harness.client.get("/api/genomics/variants")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth_required"


def test_csrf_required(harness):
    ac = harness.login()
    r = ac.raw_post("/api/genomics/seq",
                    headers={"Cookie": f"__Host-balm_s={ac.sid}",
                             "Origin": harness.settings.public_origin},
                    json={"tool": "revcomp", "sequence": "AA"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf"


# ------------------------------------------------------------------ consent
def test_store_consent_required_for_upload(harness):
    ac = harness.login()
    consent_mod.set_consent(ac.user["id"], "store", False, actor_id=ac.user["id"])
    r = upload(ac, "/api/genomics/upload", b"x")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    consent_mod.set_consent(ac.user["id"], "store", True, actor_id=ac.user["id"])


def test_rna_upload_needs_store(harness):
    ac = harness.login()
    consent_mod.set_consent(ac.user["id"], "store", False, actor_id=ac.user["id"])
    r = upload(ac, "/api/genomics/rna/upload", MATRIX.encode(), name="m.tsv")
    assert r.status_code == 409
    consent_mod.set_consent(ac.user["id"], "store", True, actor_id=ac.user["id"])


def test_explain_needs_ai_and_literature_consent(harness):
    ac = harness.login()
    consent_mod.set_consent(ac.user["id"], "ai_processing", False,
                            actor_id=ac.user["id"])
    r = ac.post("/api/genomics/explain", json={"gene": "KRAS"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    consent_mod.set_consent(ac.user["id"], "ai_processing", True,
                            actor_id=ac.user["id"])
    consent_mod.set_consent(ac.user["id"], "literature", False,
                            actor_id=ac.user["id"])
    r = ac.post("/api/genomics/explain", json={"gene": "KRAS"})
    assert r.status_code == 409
    consent_mod.set_consent(ac.user["id"], "literature", True,
                            actor_id=ac.user["id"])


# ------------------------------------------------------------------ audit+timeline
def test_audit_rows_written(harness):
    ac = harness.login()
    fid = ingest_vcf(ac)
    ac.get("/api/genomics/variants")
    ac.post("/api/genomics/pgx/run")
    rows = audit_mod.for_subject(ac.user["id"], limit=100)
    actions = {r["action"] for r in rows}
    assert "genomics.upload" in actions
    assert "genomics.ingest" in actions
    assert "genomics.view" in actions
    assert "genomics.pgx_run" in actions
    for r in rows:
        if r["action"].startswith("genomics."):
            assert r["meta"] is None or all(
                isinstance(v, (int, float, bool, str)) for v in (r["meta"] or {}).values())


def test_timeline_events_emitted(harness):
    ac = harness.login()
    ingest_vcf(ac)
    upload(ac, "/api/genomics/rna/upload", MATRIX.encode(), name="m.tsv")
    ac.post("/api/genomics/pgx/run")
    events = timeline_mod.list(ac.user["id"], cards=["genomics"])
    kinds = {e["kind"] for e in events}
    assert "file_ingested" in kinds
    assert "rna_dataset" in kinds
    assert "pgx_report" in kinds
    titles = [e["title"] for e in events]
    assert any("Genomic file ingested" in t for t in titles)


# ------------------------------------------------------------------ pgx e2e
def test_pgx_run_from_consumer_file(harness):
    ac = harness.login()
    r = upload(ac, "/api/genomics/upload", T23.encode(), name="genome_SYN.txt")
    fid = r.json()["data"]["files"][0]["job_id"]
    st = wait_job(ac, fid)
    assert st["status"] == "done"
    rep = ac.post("/api/genomics/pgx/run").json()["data"]["report"]
    genes = {g["gene"]: g for g in rep["genes"]}
    assert genes["CYP2C19"]["diplotype"] == "*1/*2"
    assert genes["CYP2C19"]["phenotype"] == "Intermediate metabolizer"
    assert genes["SLCO1B1"]["diplotype"] == "*1/*5"
    assert genes["VKORC1"]["diplotype"] == "T/T"
    assert "CYP2C19" in rep["actionable"]
    assert rep["table_version"].startswith("BALM-PGx")
    # latest endpoint serves the stored report
    r = ac.get("/api/genomics/pgx")
    assert r.status_code == 200
    assert r.json()["data"]["report"]["table_version"] == rep["table_version"]


def test_pgx_latest_404_before_any_run(harness):
    ac = harness.login()
    r = ac.get("/api/genomics/pgx")
    assert r.status_code == 404


def test_pgx_cyp2d6_limitation_stated(harness):
    ac = harness.login()
    rep = ac.post("/api/genomics/pgx/run").json()["data"]["report"]
    cyp2d6 = next(g for g in rep["genes"] if g["gene"] == "CYP2D6")
    assert any("CNV" in n or "*5" in n for n in cyp2d6["notes"])


# ------------------------------------------------------------------ rna e2e
def test_rna_upload_detail_compare(harness):
    ac = harness.login()
    r = upload(ac, "/api/genomics/rna/upload", MATRIX.encode(), name="expr.tsv")
    assert r.status_code == 201
    set_id = r.json()["data"]["set_id"]
    assert r.json()["data"]["genes"] == 3
    d = ac.get(f"/api/genomics/rna/datasets/{set_id}").json()["data"]
    assert d["set"]["n_samples"] == 4
    assert [t["gene"] for t in d["top"]][:2] == ["G2", "G3"]
    r = ac.post("/api/genomics/rna/compare",
                json={"dataset_id": set_id, "group_a": ["ctrl1", "ctrl2"],
                      "group_b": ["tx1", "tx2"]})
    assert r.status_code == 201, r.text
    comp = r.json()["data"]
    assert comp["n_genes"] == 3
    g2 = next(x for x in comp["rows"] if x["gene"] == "G2")
    assert g2["log2fc"] < -1 and g2["padj"] < 0.1
    # stored comparison retrievable
    r = ac.get(f"/api/genomics/rna/comparisons/{comp['comparison_id']}")
    assert r.status_code == 200
    assert r.json()["data"]["n_genes"] == 3


def test_rna_compare_validation(harness):
    ac = harness.login()
    r = upload(ac, "/api/genomics/rna/upload", MATRIX.encode(), name="expr.tsv")
    set_id = r.json()["data"]["set_id"]
    r = ac.post("/api/genomics/rna/compare",
                json={"dataset_id": set_id, "group_a": ["ctrl1", "nope"],
                      "group_b": ["tx1", "tx2"]})
    assert r.status_code == 400
    r = ac.post("/api/genomics/rna/compare",
                json={"dataset_id": set_id, "group_a": ["ctrl1"],
                      "group_b": ["tx1", "tx2"]})
    assert r.status_code == 400  # need >= 2 per group
    r = ac.post("/api/genomics/rna/compare",
                json={"dataset_id": "gr_missing", "group_a": ["a", "b"],
                      "group_b": ["c", "d"]})
    assert r.status_code == 404


def test_rna_bad_matrix_rejected(harness):
    ac = harness.login()
    r = upload(ac, "/api/genomics/rna/upload", b"\n\n\n", name="x.tsv")
    assert r.status_code == 400
    r = upload(ac, "/api/genomics/rna/upload", "g\ts1\nG1\t1\n".encode(), name="y.tsv")
    assert r.status_code == 201  # tiny but valid matrix parses


# ------------------------------------------------------------------ seq tools
def test_seq_tools_endpoints(harness):
    ac = harness.login()
    r = ac.post("/api/genomics/seq", json={"tool": "revcomp", "sequence": "ATGCN"})
    assert r.json()["data"]["result"] == "NGCAT"
    r = ac.post("/api/genomics/seq", json={"tool": "gc", "sequence": "GGCCATATNN"})
    assert r.json()["data"]["gc"] == pytest.approx(0.5)
    r = ac.post("/api/genomics/seq", json={"tool": "translate", "sequence": "ATGGCTTAA"})
    assert r.json()["data"]["result"] == "MA*"
    r = ac.post("/api/genomics/seq", json={"tool": "six_frames", "sequence": "ATGAAATAA"})
    assert set(r.json()["data"]["frames"]) == {"1", "2", "3", "-1", "-2", "-3"}
    r = ac.post("/api/genomics/seq", json={"tool": "orfs", "sequence": "ATGAAATAA",
                                           "min_aa": 1})
    orfs = r.json()["data"]["orfs"]
    assert any(o["aa"] == "MK" for o in orfs)
    r = ac.post("/api/genomics/seq", json={"tool": "codon_usage", "sequence": "ATGGCTTAA"})
    assert r.json()["data"]["total"] == 3
    # no storage: a seq call never shows up in files or variants
    assert ac.get("/api/genomics/files").json()["data"]["files"] == []


def test_seq_tools_errors(harness):
    ac = harness.login()
    r = ac.post("/api/genomics/seq", json={"tool": "nope", "sequence": "A"})
    assert r.status_code == 400
    r = ac.post("/api/genomics/seq", json={"tool": "revcomp", "sequence": ""})
    assert r.status_code == 400
    r = ac.post("/api/genomics/seq", json={"tool": "translate", "sequence": "A",
                                           "frame": 9})
    assert r.status_code == 400


# ------------------------------------------------------------------ AI explain
def test_explain_variant_with_citations(harness):
    ac = harness.login()
    ingest_vcf(ac)
    vid = ac.get("/api/genomics/variants?significance=Pathogenic"
                 ).json()["data"]["variants"][0]["id"]
    r = ac.post("/api/genomics/explain", json={"variant_id": vid})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["ai_draft"] is True
    assert d["explanation"]
    assert len(d["citations"]) == 2  # FakeLit fixed hits
    assert all("pmid" in c for c in d["citations"])
    # the fake AI saw our purpose and the thinking-model role
    call = harness.fake_ai.calls[-1]
    assert call["purpose"] == "genomics.explain"
    assert call["role"] == "reason"
    # ERRATA E17: no output limit of its own (was 4,000, the reasoning model's floor)
    assert call["max_tokens"] == ai_mod.MAX_OUTPUT_TOKENS


def test_explain_degraded_when_gate_down(harness):
    ac = harness.login()
    ingest_vcf(ac)
    harness.fake_ai.fail_next = True
    r = ac.post("/api/genomics/explain", json={"gene": "KRAS"})
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["degraded"] is True
    assert d["ai_draft"] is False
    assert "unavailable" in d["message"]
    # visible degradation, never a silent success


def test_explain_validation(harness):
    ac = harness.login()
    r = ac.post("/api/genomics/explain", json={})
    assert r.status_code == 400
    r = ac.post("/api/genomics/explain", json={"variant_id": "12345"})
    assert r.status_code == 404


# ------------------------------------------------------------------ failures
def test_unknown_format_upload_fails_job(harness):
    ac = harness.login()
    r = upload(ac, "/api/genomics/upload", b"random text\nnothing genomic\n",
               name="mystery.txt")
    fid = r.json()["data"]["files"][0]["file_id"]
    st = wait_job(ac, r.json()["data"]["files"][0]["job_id"])
    assert st["status"] == "failed"
    f = ac.get(f"/api/genomics/files/{fid}").json()["data"]["file"]
    assert f["status"] == "failed"
    assert "unrecognized" in f["meta"]["error"]


def test_file_delete_removes_variants(harness):
    ac = harness.login()
    fid = ingest_vcf(ac)
    assert ac.get("/api/genomics/variants").json()["data"]["total"] == 5
    r = ac.delete(f"/api/genomics/files/{fid}")
    assert r.status_code == 200
    assert ac.get("/api/genomics/variants").json()["data"]["total"] == 0
    assert ac.get(f"/api/genomics/files/{fid}").status_code == 404


# ------------------------------------------------------------------ export+card
def test_export_route(harness):
    ac = harness.login()
    ingest_vcf(ac)
    r = ac.get("/api/genomics/export")
    assert r.status_code == 200
    body = r.content.decode()
    assert "chrom" in body and "rs4244285" in body


def test_export_hook_shape(harness):
    from balm.lanes.genomics.routes import LANE

    assert LANE.export is not None
    ac = harness.login()
    ingest_vcf(ac)
    rc_like = _rc_for(ac, harness)
    files = LANE.export(rc_like)
    assert isinstance(files, dict)
    assert b"rs4244285" in files["variants.csv"]


def _rc_for(ac, harness):
    """Build a minimal duck-typed rc for the export hook (no HTTP round trip)."""
    from balm.core import db as db_mod
    from balm.core.crypto import keyring
    from balm.core.blobs import BlobStore

    class RC:
        user = type("U", (), {"id": ac.user["id"], "email": "", "display_name": "",
                              "role": "member"})()
        db = db_mod.get_db()
        ukey = keyring.for_user(ac.user["id"])
        blobs = BlobStore(harness.settings.data_dir)

        def audit(self, *a, **k):
            pass

    return RC()


def test_card_summary(harness):
    ac = harness.login()
    ingest_vcf(ac)
    r = ac.get("/api/home/cards")
    assert r.status_code == 200
    cards = r.json()["data"]["cards"]
    tile = next(c for c in cards if c["kind"] == "genomics")
    labels = {row["label"]: row["value"] for row in tile["rows"]}
    assert labels["Genomic files"] == "1"
    assert labels["Variants"] == "5"
    assert labels["Pathogenic / likely pathogenic"] == "1"
    assert tile["source"] == "genomics lane"
    assert tile["as_of"]


def test_file_delete_takes_the_file_off_the_timeline_and_keeps_the_audit(harness):
    """A deleted file's entry is no longer offered (e.g. by the swarm's record picker)."""
    ac = harness.login()
    uid = ac.user["id"]
    gone = ingest_vcf(ac)
    kept = ingest_vcf(ac, name="second.vcf")
    refs = sorted(e["ref_id"] for e in timeline_mod.list(uid, cards=["genomics"]) if e["kind"] == "file_ingested")
    assert refs == sorted([gone, kept])
    assert ac.delete(f"/api/genomics/files/{gone}").status_code == 200
    left = [e for e in timeline_mod.list(uid, cards=["genomics"]) if e["kind"] == "file_ingested"]
    assert [e["ref_id"] for e in left] == [kept]
    actions = [r["action"] for r in audit_mod.for_subject(uid, limit=100)]
    assert "genomics.delete_file" in actions and "genomics.upload" in actions


# ------------- SECFIX-B2: security review (prompt, literature query, CSV, audit)
from balm.lanes.genomics import routes as genomics_routes  # noqa: E402


def test_explain_prompt_carries_the_finding_and_nothing_that_identifies_the_account(harness):
    ac = harness.login()
    file_id = ingest_vcf(ac)
    v = ac.get("/api/genomics/variants?significance=Pathogenic").json()["data"]["variants"][0]
    r = ac.post("/api/genomics/explain", json={"variant_id": v["id"]})
    assert r.status_code == 200, r.text
    prompt = harness.fake_ai.calls[-1]["messages"][0]["content"]
    assert v["gene"] in prompt and str(v["pos"]) in prompt, "the finding itself is explained"
    for secret in (ac.user["id"], file_id, "user_id", "file_id", '"id"'):
        assert secret not in prompt, secret
    assert "synthetic" not in prompt.lower() and "alpha" not in prompt.lower(), (
        "a real person's data is not described as synthetic")


def test_only_a_gene_symbol_can_reach_the_literature_service(harness):
    ac = harness.login()
    harness.fake_lit.calls.clear()
    r = ac.post("/api/genomics/explain", json={"gene": "KRAS"})
    assert r.status_code == 200, r.text
    assert harness.fake_lit.calls[-1]["query"] == "KRAS pharmacogenomics"
    ai_calls, lit_calls = len(harness.fake_ai.calls), len(harness.fake_lit.calls)
    for not_a_gene in ("KRAS and my record number 0012345", "Jane Doe", "2026-01-02", "KRAS 13.5 mg",
                       "MRN0012345", "A" * 40, "BRCA1;x", 5, ["KRAS"]):
        r = ac.post("/api/genomics/explain", json={"gene": not_a_gene})
        assert r.status_code == 400, not_a_gene
    assert (len(harness.fake_ai.calls), len(harness.fake_lit.calls)) == (ai_calls, lit_calls), (
        "a refused gene reaches neither the model nor the literature service")


def test_the_literature_query_is_a_gene_symbol_and_fixed_words_or_fixed_words_alone():
    assert genomics_routes.literature_query(genomics_routes.gene_symbol("CYP2D6")) == "CYP2D6 pharmacogenomics"
    for symbol in ("KRAS", "BRCA1", "C9orf72", "HLA-B", "MT-ND1", "MIR4435-2HG", "LINC01234"):
        assert genomics_routes.gene_symbol(symbol) == symbol
    # the gene text of a stored variant is the file's own: when it is not a
    # gene symbol the search uses the fixed words only
    for stored in ("Jane Doe", "KRAS (see note 2026-01-02)", "12ABC", "X--Y", "-X", "", None, "A" * 21,
                   "MRN0012345", "chr12:25245350"):
        assert genomics_routes.gene_symbol(stored) is None, stored
        assert genomics_routes.literature_query(genomics_routes.gene_symbol(stored)) == "variant pharmacogenomics"


@pytest.mark.parametrize("cell,written", [
    ("=HYPERLINK(\"http://x.example.test\")", "'=HYPERLINK(\"http://x.example.test\")"),
    ("+cmd|' /C calc'!A0", "'+cmd|' /C calc'!A0"), ("-2+3", "'-2+3"), ("@SUM(1)", "'@SUM(1)"),
    ("\tx", "'\tx"), ("\rx", "'\rx"), ("-AT", "'-AT"),
    ("-", "-"), ("+", "+"), ("-2.5", "-2.5"), ("+1", "+1"), ("1e-5", "1e-5"), ("KRAS", "KRAS"),
    (None, ""), (12, 12), (-0.5, -0.5), ("p.Gly12Asp", "p.Gly12Asp"),
])
def test_csv_cells_a_spreadsheet_would_run_are_defused(cell, written):
    assert genomics_routes.csv_cell(cell) == written


def test_exported_variants_csv_defuses_formulas(harness, monkeypatch):
    ac = harness.login()
    ingest_vcf(ac)
    real = genomics_routes._variant_out

    def hostile(row, ukey):
        out = real(row, ukey)
        out["gene"], out["hgvs_p"], out["alt"] = "=1+1", "@SUM(A1)", "-"
        return out

    monkeypatch.setattr(genomics_routes, "_variant_out", hostile)
    r = ac.get("/api/genomics/export")
    assert r.status_code == 200
    import csv as _csv
    rows = list(_csv.DictReader(io.StringIO(r.content.decode())))
    assert rows and all(row["gene"] == "'=1+1" and row["hgvs_p"] == "'@SUM(A1)" for row in rows)
    assert all(row["alt"] == "-" for row in rows), "a deleted base keeps its notation"
    assert not any(cell.startswith(("=", "@")) for row in rows for cell in row.values())


def test_upload_audit_row_holds_a_size_and_an_id_minted_here(harness):
    ac = harness.login()
    fid = ingest_vcf(ac, name="zebra-family-genome.vcf")
    rows = [e for e in audit_mod.for_subject(ac.user["id"], limit=20) if e["action"] == "genomics.upload"]
    assert [(e["target_type"], e["target_id"]) for e in rows] == [("genomics_file", fid)]
    assert set(rows[0]["meta"]) == {"size"}
    assert "zebra" not in str(audit_mod.for_subject(ac.user["id"], limit=20))


# ------------------------------ SECFIX-B2 (addendum): deleting RNA data and PGx reports
def _withdraw_every_consent(ac):
    for scope in consent_mod.SCOPES:
        consent_mod.set_consent(ac.user["id"], scope, False, actor_id=ac.user["id"])


def _rna_with_comparison(ac):
    set_id = upload(ac, "/api/genomics/rna/upload", MATRIX.encode(), name="expr.tsv").json()["data"]["set_id"]
    r = ac.post("/api/genomics/rna/compare", json={"dataset_id": set_id, "group_a": ["ctrl1", "ctrl2"],
                                                   "group_b": ["tx1", "tx2"]})
    assert r.status_code == 201, r.text
    return set_id, r.json()["data"]["comparison_id"]


def _blobs(ac, kind):
    from balm.core import db as db_mod
    return db_mod.get_db().execute("SELECT COUNT(*) c FROM blobs WHERE user_id=? AND kind=?",
                                   (ac.user["id"], kind)).fetchone()["c"]


def test_an_rna_dataset_and_its_comparisons_can_be_deleted_with_every_consent_withdrawn(harness):
    """A person could not remove an RNA dataset or a comparison short of
    deleting the account. Deleting needs no consent (review M4)."""
    ac, other = harness.login(), harness.login()
    set_id, comp_a = _rna_with_comparison(ac)
    comp_b = ac.post("/api/genomics/rna/compare", json={
        "dataset_id": set_id, "group_a": ["ctrl1", "ctrl2"], "group_b": ["tx1", "tx2"]}).json()["data"]["comparison_id"]
    assert (_blobs(ac, "genomics_rna"), _blobs(ac, "genomics_rna_cmp")) == (1, 2)
    for path in (f"/api/genomics/rna/datasets/{set_id}", f"/api/genomics/rna/comparisons/{comp_a}"):
        assert other.delete(path).status_code == 404, "another member's data is not found, never deleted"
    _withdraw_every_consent(ac)
    r = ac.delete(f"/api/genomics/rna/comparisons/{comp_a}")
    assert r.status_code == 200 and r.json()["data"] == {"deleted": comp_a}
    assert ac.get(f"/api/genomics/rna/comparisons/{comp_a}").status_code == 404
    assert ac.delete(f"/api/genomics/rna/comparisons/{comp_a}").status_code == 404
    r = ac.delete(f"/api/genomics/rna/datasets/{set_id}")
    assert r.status_code == 200 and r.json()["data"] == {"deleted": set_id, "comparisons_deleted": 1}
    assert ac.get(f"/api/genomics/rna/datasets/{set_id}").status_code == 404
    assert ac.get(f"/api/genomics/rna/comparisons/{comp_b}").status_code == 404
    assert ac.get("/api/genomics/rna/datasets").json()["data"]["datasets"] == []
    assert (_blobs(ac, "genomics_rna"), _blobs(ac, "genomics_rna_cmp")) == (0, 0), "the stored files go too"
    kinds = [e["kind"] for e in timeline_mod.list(ac.user["id"], cards=["genomics"])]
    assert "rna_dataset" not in kinds and "rna_comparison" not in kinds
    rows = {e["action"]: e for e in audit_mod.for_subject(ac.user["id"], limit=50)}
    assert rows["genomics.rna_delete"]["meta"] == {"comparisons": 1}
    assert rows["genomics.rna_delete"]["target_id"] == set_id
    assert rows["genomics.rna_compare_delete"]["target_id"] == comp_a


def test_pgx_reports_can_be_deleted_with_every_consent_withdrawn(harness):
    ac, other = harness.login(), harness.login()
    ingest_vcf(ac)
    first = ac.post("/api/genomics/pgx/run").json()["data"]["report_id"]
    second = ac.post("/api/genomics/pgx/run").json()["data"]["report_id"]
    assert other.delete(f"/api/genomics/pgx/{first}").status_code == 404
    _withdraw_every_consent(ac)
    assert ac.delete(f"/api/genomics/pgx/{second}").status_code == 200
    assert ac.get("/api/genomics/pgx").json()["data"]["report_id"] == first, "one report, by its id"
    r = ac.delete("/api/genomics/pgx")
    assert r.status_code == 200 and r.json()["data"] == {"deleted": 1}
    assert ac.get("/api/genomics/pgx").status_code == 404
    assert _blobs(ac, "genomics_pgx") == 0
    assert "pgx_report" not in [e["kind"] for e in timeline_mod.list(ac.user["id"], cards=["genomics"])]
    assert ac.delete("/api/genomics/pgx").json()["data"] == {"deleted": 0}
    assert other.delete("/api/genomics/pgx").json()["data"] == {"deleted": 0}
