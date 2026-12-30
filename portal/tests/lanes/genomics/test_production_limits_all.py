"""Every supported ingestion path, gzip/member bombs and partial cleanup."""
from __future__ import annotations

import gzip
import io

import pytest

from balm.core import consent, db, jobs
from balm.lanes.genomics import routes
from balm.lanes.genomics.engine import consumer, fasta, ingest, mafparse, reader, rna, vcfparse

FORMATS = {
    "vcf": (b"##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n",
            b"1\t123\trs1\tA\tG\t50\tPASS\t.\n"),
    "maf": (b"Hugo_Symbol\tChromosome\tStart_Position\tReference_Allele\tTumor_Seq_Allele2\n",
            b"SYN_GENE\t1\t123\tA\tG\n"),
    "t23": (b"# 23andMe synthetic\n", b"rs1\t1\t123\tAG\n"),
    "ancestry": (b"# AncestryDNA synthetic\n", b"rs1\t1\t123\tA\tG\n"),
    "fasta": (b"", b">synthetic\nACGT\n"),
    "fastq": (b"", b"@synthetic\nACGT\n+\n!!!!\n"),
    "rna": (b"gene\tsynthetic_a\tsynthetic_b\n", b"SYN_GENE\t1\t2\n"),
}


def parse(kind, source, budget):
    if kind == "vcf":
        return list(vcfparse.VCFReader(source, budget=budget))
    if kind == "maf":
        return list(mafparse.parse_maf(source, budget=budget))
    if kind == "t23":
        return list(consumer.parse_23andme(source, budget=budget))
    if kind == "ancestry":
        return list(consumer.parse_ancestry(source, budget=budget))
    if kind in ("fasta", "fastq"):
        return ingest.ingest_fasta(source, kind=kind, budget=budget)
    return rna.parse_matrix(source, budget=budget)


@pytest.mark.parametrize("kind", FORMATS)
@pytest.mark.parametrize("compression", ["plain", "gzip", "gzip_members"])
@pytest.mark.parametrize("limit", ["bytes", "lines", "records", "elapsed"])
def test_all_paths_enforce_budgets(kind, compression, limit):
    header, row = FORMATS[kind]
    body = header + row * 12
    if compression == "gzip":
        body = gzip.compress(body)
    elif compression == "gzip_members":
        body = gzip.compress(header + row * 6) + gzip.compress(row * 6)
    if limit == "bytes":
        budget = reader.WorkBudget(max_bytes=len(header) + len(row) * 2)
        expected = "genomics_byte_budget"
    elif limit == "lines":
        budget = reader.WorkBudget(max_lines=3)
        expected = "genomics_row_budget"
    elif limit == "records":
        budget = reader.WorkBudget(max_records=2)
        expected = "genomics_row_budget"
    else:
        budget = reader.WorkBudget(max_seconds=1)
        budget.started -= 2  # deterministic elapsed-clock witness, no sleeps
        expected = "genomics_time_budget"
    with pytest.raises(reader.IngestLimit, match="^" + expected + "$"):
        parse(kind, body, budget)


@pytest.mark.parametrize("compression", [False, True])
def test_newline_free_expansion_is_bounded(compression):
    source = b"A" * (128 * 1024)
    if compression:
        source = gzip.compress(source)
    budget = reader.WorkBudget(max_line_bytes=1024)
    with pytest.raises(reader.IngestLimit, match="^genomics_line_budget$"):
        list(reader.iter_lines(source, budget=budget))
    assert budget.bytes <= 1025


def test_sniffer_stops_at_total_bytes_not_remaining_fragment():
    class Meter(io.BytesIO):
        def __init__(self, body):
            super().__init__(body)
            self.returned = 0
        def read(self, n: int | None = -1):
            result = super().read(n)
            self.returned += len(result)
            return result
    source = Meter((b"x" * 8000 + b"\n") * 200)
    reader.head(source, n=200, limit=65536)
    assert source.returned <= 65538  # includes the two-byte magic probe


def test_default_limits_preserve_documented_large_vcf_support():
    assert reader.MAX_DECOMPRESSED_BYTES >= 200_000_000
    assert reader.MAX_RECORDS >= 5_500_000
    assert reader.MAX_INPUT_LINES >= 5_500_000
    assert 0 < reader.MAX_ELAPSED_SECONDS < 600


@pytest.mark.parametrize("kind", ["vcf", "maf", "t23", "ancestry"])
def test_over_budget_jobs_clean_committed_partial_rows(harness, monkeypatch, kind):
    from test_production_data import upload, wait
    ac = harness.login()
    monkeypatch.setattr(ingest, "BATCH", 1)
    monkeypatch.setattr(reader, "MAX_RECORDS", 2)
    committed_counts = []
    original_insert = ingest._insert_variants
    def witness_insert(con, rows, **kwargs):
        original_insert(con, rows, **kwargs)
        committed_counts.append(con.execute("SELECT COUNT(*) FROM genomics_variants WHERE file_id=?",
                                            (rows[0][0],)).fetchone()[0])
    monkeypatch.setattr(ingest, "_insert_variants", witness_insert)
    header, row = FORMATS[kind]
    # Consumer calls must be distinct so two rows really commit before failure.
    body = header + b"".join(row.replace(b"rs1", f"rs{i}".encode()) for i in range(1, 6))
    response = upload(ac, "/api/genomics/upload", gzip.compress(body), "synthetic.gz")
    assert response.status_code == 201, response.text
    item = response.json()["data"]["files"][0]
    job = wait(ac, item["job_id"])
    assert job["status"] == "failed"
    file = ac.get("/api/genomics/files/" + item["file_id"]).json()["data"]["file"]
    assert file["status"] == "failed"
    assert file["meta"]["error_code"] == "genomics_row_budget"
    assert committed_counts == [1, 2]
    assert db.get_db().execute("SELECT COUNT(*) FROM genomics_variants WHERE file_id=?",
                              (item["file_id"],)).fetchone()[0] == 0


@pytest.mark.parametrize("kind", ["fasta", "fastq", "rna"])
def test_nonvariant_api_limits_leave_no_partial_clinical_rows(harness, monkeypatch, kind):
    from test_production_data import upload, wait
    ac = harness.login()
    header, row = FORMATS[kind]
    body = gzip.compress(header + row * 10)
    if kind == "rna":
        monkeypatch.setattr(rna, "MAX_MATRIX_ROWS", 2)
        response = upload(ac, "/api/genomics/rna/upload", body, "synthetic.tsv.gz")
        assert response.status_code == 413, response.text
        assert response.json()["error"]["code"] == "genomics_row_budget"
        assert ac.get("/api/genomics/rna/datasets").json()["data"]["datasets"] == []
        assert db.get_db().execute("SELECT COUNT(*) FROM blobs WHERE user_id=?",
                                  (ac.user["id"],)).fetchone()[0] == 0
    else:
        monkeypatch.setattr(reader, "MAX_RECORDS", 2)
        response = upload(ac, "/api/genomics/upload", body, "synthetic.gz")
        item = response.json()["data"]["files"][0]
        assert wait(ac, item["job_id"])["status"] == "failed"
        file = ac.get("/api/genomics/files/" + item["file_id"]).json()["data"]["file"]
        assert file["meta"]["error_code"] == "genomics_row_budget"
        assert file["variant_count"] == 0


def test_revoked_store_consent_precedes_job_blob_decryption(harness, monkeypatch):
    from test_production_data import upload, wait
    ac = harness.login()
    jobs.stop()
    header, row = FORMATS["vcf"]
    response = upload(ac, "/api/genomics/upload", header + row, "synthetic.vcf")
    item = response.json()["data"]["files"][0]
    consent.set_consent(ac.user["id"], "store", False, actor_id=ac.user["id"])
    calls = []
    original = harness.app.state.blobs.get
    def witness(*args, **kwargs):
        calls.append(True)
        return original(*args, **kwargs)
    monkeypatch.setattr(harness.app.state.blobs, "get", witness)
    try:
        jobs.start(harness.app)
        assert wait(ac, item["job_id"])["status"] == "failed"
        assert calls == []
    finally:
        jobs.stop()
        jobs.start(harness.app)


def test_post_parse_failure_cleans_completed_batches(harness, monkeypatch):
    from balm.core import audit
    from test_production_data import upload, wait
    ac = harness.login()
    original_record = audit.record
    def fail_ingest_audit(*args, **kwargs):
        action = args[1] if len(args) > 1 else kwargs.get("action")
        if action == "genomics.ingest":
            raise RuntimeError("synthetic_audit_failure")
        return original_record(*args, **kwargs)
    monkeypatch.setattr(audit, "record", fail_ingest_audit)
    header, row = FORMATS["vcf"]
    response = upload(ac, "/api/genomics/upload", header + row, "synthetic.vcf")
    item = response.json()["data"]["files"][0]
    assert wait(ac, item["job_id"])["status"] == "failed"
    file = ac.get("/api/genomics/files/" + item["file_id"]).json()["data"]["file"]
    assert file["status"] == "failed" and file["variant_count"] == 0


def test_deleted_file_cannot_be_repopulated_by_running_parse(harness, monkeypatch):
    import threading
    from test_production_data import upload, wait
    ac = harness.login()
    monkeypatch.setattr(ingest, "BATCH", 1)
    ready = threading.Event()
    release = threading.Event()
    original_insert = ingest._insert_variants
    def held_insert(con, rows, **kwargs):
        original_insert(con, rows, **kwargs)
        if not ready.is_set():
            ready.set()
            if not release.wait(10):
                raise RuntimeError("synthetic_wait_timeout")
    monkeypatch.setattr(ingest, "_insert_variants", held_insert)
    header, row = FORMATS["vcf"]
    response = upload(ac, "/api/genomics/upload", header + row * 3, "synthetic.vcf")
    item = response.json()["data"]["files"][0]
    try:
        assert ready.wait(3)
        assert ac.delete("/api/genomics/files/" + item["file_id"]).status_code == 200
        release.set()
        assert wait(ac, item["job_id"])["status"] == "failed"
        assert ac.get("/api/genomics/files/" + item["file_id"]).status_code == 404
        assert db.get_db().execute("SELECT COUNT(*) FROM genomics_variants WHERE file_id=?",
                                  (item["file_id"],)).fetchone()[0] == 0
    finally:
        release.set()
