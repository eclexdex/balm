"""Production privacy regressions. Every record/identity is freshly synthetic."""
from __future__ import annotations

import io
import os
import secrets
import time
from pathlib import Path

import pytest

from balm.core import auth, db, totp
from balm.lanes.genomics import LANE
from balm.lanes.labs import LANE as LABS
from production_fixture import make_production, seed_genome, seed_rna, seed_comparison, seed_pgx


@pytest.fixture
def harness():
    # Core services are process-global. Do not reuse a module harness across
    # the separate real multi-lane account-delete applications below.
    h = make_production(lanes=[LANE])
    try:
        yield h
    finally:
        h.close()


def upload(ac, path, body, name):
    return ac.upload(path, files=[("file", (name, io.BytesIO(body), "text/plain"))])


def wait(ac, jid):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        response = ac.get("/api/genomics/jobs/" + jid)
        assert response.status_code == 200
        job = response.json()["data"]["job"]
        if job["status"] in ("done", "failed"):
            return job
        time.sleep(0.02)
    pytest.fail("synthetic ingest did not finish")


def vcf(marker):
    return ("##fileformat=VCFv4.2\n"
            f"##source={marker}_metadata\n"
            "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t"
            f"{marker}_sample\n"
            f"1\t123\t{marker}_variant\tA\tG\t50\tPASS\t.\tGT\t0/1\n").encode()


def ingest(ac, marker):
    # Existing encrypted custody is separate from unavailable production POSTs.
    # Populate ONLY synthetic fixtures through the actual direct engine.
    refused = ac.post("/api/genomics/upload", content=vcf(marker))
    assert refused.status_code == 503 and refused.json()["error"]["code"] == "feature_unavailable"
    return seed_genome(ac, vcf(marker), marker + ".vcf")


def hits(root, marker):
    # Incremental binary scan also covers WAL/SHM/encrypted blob/temp files.
    found = []
    for path in Path(root).rglob("*"):
        if not path.is_file():
            continue
        with path.open("rb") as fh:
            carry = b""
            while chunk := fh.read(1024 * 1024):
                block = carry + chunk
                if marker in block:
                    found.append(str(path))
                    break
                carry = block[-len(marker):]
    return found


def test_clinical_fields_absent_from_db_wal_and_temp(harness):
    ac = harness.login()
    marker = "SYNPROD" + secrets.token_hex(12)
    item = ingest(ac, marker)
    files = ac.get("/api/genomics/files").json()["data"]["files"]
    assert files[0]["name"] == marker + ".vcf"
    assert files[0]["sample"] == marker + "_sample"
    assert files[0]["meta"]["source"] == marker + "_metadata"
    variants = ac.get("/api/genomics/variants").json()["data"]["variants"]
    assert variants[0]["rsid"] == marker + "_variant"
    samples = [marker + suffix for suffix in ("a1", "a2", "b1", "b2")]
    matrix = ("gene\t" + "\t".join(samples) + "\nSYN_GENE\t1\t2\t5\t6\n").encode()
    sid = seed_rna(ac, matrix, marker + ".tsv")
    seed_comparison(ac, sid, samples[:2], samples[2:])
    assert ac.get("/api/genomics/files/" + item["file_id"]).status_code == 200
    assert hits(harness.settings.data_dir, marker.encode()) == []
    assert hits(os.environ["TMPDIR"], marker.encode()) == []


def test_lane_hooks_registered():
    assert callable(LANE.on_user_delete)
    assert callable(LABS.on_user_delete)


def test_account_delete_removes_all_lane_rows():
    h = make_production(lanes=[LANE, LABS])
    try:
        owner = h.login()
        other = h.login()
        ingest(owner, "SYNDELETE" + secrets.token_hex(8))
        ingest(other, "SYNKEEP" + secrets.token_hex(8))
        for ac in (owner, other):
            matrix = b"gene\ta1\ta2\tb1\tb2\nSYN_GENE\t1\t2\t5\t6\n"
            sid = seed_rna(ac, matrix, "synthetic.tsv")
            seed_comparison(ac, sid, ["a1", "a2"], ["b1", "b2"])
            seed_pgx(ac)
            r = ac.post("/api/labs/manual", json={"panel": "Synthetic private panel",
                "rows": [{"name": "Glucose", "value": "95", "unit": "mg/dL"}]})
            assert r.status_code == 201
            assert ac.put("/api/labs/prefs", json={"sex": "F"}).status_code == 200
        secret = totp.generate_secret()  # synthetic test-only; never printed
        auth.set_totp_secret(owner.user["id"], secret)
        code = totp.totp_at(secret, int(time.time()))
        response = owner.post("/api/account/delete", json={
            "password": "correct-horse-battery-9", "code": code})
        assert response.status_code == 200, response.text
        con = db.get_db()
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
                  if r[0].startswith(("genomics_", "labs_"))]
        for table in tables:
            columns = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            if "user_id" in columns:
                assert con.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id=?",
                                   (owner.user["id"],)).fetchone()[0] == 0, table
        assert other.get("/api/labs/results").json()["data"]
        assert other.get("/api/genomics/variants").json()["data"]["total"] == 1
        assert other.get("/api/genomics/rna/datasets").json()["data"]["datasets"]
        assert other.get("/api/genomics/pgx").status_code == 200
        assert owner.get("/api/genomics/files").status_code == 401
    finally:
        h.close()


def test_foreign_member_and_admin_rows_are_indistinguishable_404():
    h = make_production(lanes=[LANE, LABS])
    try:
        owner = h.login()
        item = ingest(owner, "SYNISOLATE" + secrets.token_hex(8))
        vid = owner.get("/api/genomics/variants").json()["data"]["variants"][0]["id"]
        sid = seed_rna(owner, b"gene\ta1\ta2\tb1\tb2\nSYN_GENE\t1\t2\t5\t6\n", "synthetic.tsv")
        cid = seed_comparison(owner, sid, ["a1", "a2"], ["b1", "b2"])
        rid = owner.post("/api/labs/manual", json={"rows": [{"name": "Glucose", "value": "95", "unit": "mg/dL"}]}).json()["data"]["report_id"]
        fid = owner.get("/api/labs/reports/" + rid).json()["data"]["facts"][0]["fact_id"]
        for role in ("member", "admin"):
            foreign = h.login(role)
            for template, real, fake in (
                ("/api/genomics/files/{}", item["file_id"], "gf_missing"),
                ("/api/genomics/variants/{}", vid, 9223372036854775807),
                ("/api/genomics/jobs/{}", item["job_id"], "j_missing"),
                ("/api/genomics/rna/datasets/{}", sid, "gr_missing"),
                ("/api/genomics/rna/comparisons/{}", cid, "gc_missing"),
                ("/api/labs/reports/{}", rid, "r_missing"),
                ("/api/labs/reports/{}/fhir", rid, "r_missing"),
            ):
                real_response = foreign.get(template.format(real))
                fake_response = foreign.get(template.format(fake))
                assert real_response.status_code == fake_response.status_code == 404
                assert real_response.json() == fake_response.json()
            cases: list[tuple[str, dict, dict]] = [
                ("/api/genomics/explain", {"variant_id": vid}, {"variant_id": 9223372036854775807}),
                ("/api/genomics/rna/compare", {"dataset_id": sid}, {"dataset_id": "gr_missing"}),
                ("/api/labs/explain", {"fact_id": fid}, {"fact_id": "f_missing"}),
                ("/api/labs/retry", {"report_id": rid}, {"report_id": "r_missing"}),
            ]
            for path, real_body, fake_body in cases:
                if path.endswith("compare"):
                    for body in (real_body, fake_body):
                        body.update(group_a=["a1", "a2"], group_b=["b1", "b2"])
                responses = [foreign.post(path, json=body) for body in (real_body, fake_body)]
                expected = 503 if path.startswith("/api/genomics/") else 404
                assert [r.status_code for r in responses] == [expected, expected]
                if expected == 503:
                    assert all(r.json()["error"]["code"] == "feature_unavailable" for r in responses)
                assert responses[0].json() == responses[1].json()
            assert foreign.delete("/api/genomics/files/" + item["file_id"]).status_code == 404
            assert foreign.post("/api/labs/facts/" + fid + "/confirm", json={"action": "confirm"}).status_code == 404
            assert foreign.get("/api/genomics/variants").json()["data"]["total"] == 0
            assert foreign.get("/api/labs/results").json()["data"] == []
    finally:
        h.close()


def test_udk_aad_binds_genomic_rows_user_file_and_kind(harness):
    from balm.core import crypto
    from balm.lanes.genomics.engine import storage
    ac = harness.login()
    item = ingest(ac, "SYNAAD" + secrets.token_hex(8))
    con = db.get_db()
    row = dict(con.execute("SELECT * FROM genomics_variants WHERE file_id=?",
                           (item["file_id"],)).fetchone())
    ukey = crypto.keyring.for_user(ac.user["id"])
    assert storage.open_variant(ukey, row)["genotype"] == "0/1"
    for changes in ({"id": row["id"] + 1}, {"user_id": "u_synthetic_foreign"},
                    {"file_id": "gf_synthetic_foreign"},
                    {"payload_enc": bytes(row["payload_enc"][:-1]) + bytes([row["payload_enc"][-1] ^ 1])}):
        with pytest.raises(crypto.CryptoError):
            storage.open_variant(ukey, row | changes)
    other = harness.login()
    with pytest.raises(crypto.CryptoError):
        storage.open_variant(crypto.keyring.for_user(other.user["id"]), row)
    with pytest.raises(crypto.CryptoError):
        storage.open_record(ukey, "files", row)


def test_db_boundary_rejects_plaintext_regressions(harness):
    import sqlite3
    ac = harness.login()
    item = ingest(ac, "SYNDBGUARD" + secrets.token_hex(8))
    con = db.get_db()
    for sql, args in (
        ("UPDATE genomics_files SET name=? WHERE id=?", ("synthetic plaintext", item["file_id"])),
        ("UPDATE genomics_variants SET rsid=? WHERE file_id=?", ("synthetic plaintext", item["file_id"])),
    ):
        with pytest.raises(sqlite3.IntegrityError, match="genomics_sealed_required"):
            con.execute(sql, args)
