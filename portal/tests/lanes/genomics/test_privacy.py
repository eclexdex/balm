"""CONTRACT §3 rail: decrypted genomic data must NEVER touch disk.

Uploads a synthetic VCF carrying a per-run unique marker string, runs the full
genomics.parse job (upload -> encrypted blob -> job -> variants table), then
binary-scans data_dir AND TMPDIR recursively for the marker: 0 hits required.

The marker is placed only where the parser reads but never persists: an
unknown ##note header line (dropped by VCFReader._meta_line) and an INFO key
that is not in the retained set (NOTE; only DP/AF/AC/AN/GENE/GENEINFO are kept,
and INFO is never written to the variants table anyway). The rsIDs prove the
job really parsed the bytes.

This test also kills the plaintext-spool mutant in tests/lanes/genomics/mutants.py.
"""
import io
import os
import secrets
import tempfile
import time


def _upload(ac, path, data, name):
    return ac.upload(path, files=[("file", (name, io.BytesIO(data), "text/plain"))])


def _wait_job(ac, job_id, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = ac.get(f"/api/genomics/jobs/{job_id}")
        assert r.status_code == 200, r.text
        st = r.json()["data"]["job"]
        if st["status"] in ("done", "failed"):
            return st
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def _scan(root: str, marker: bytes) -> list[str]:
    hits: list[str] = []
    for dirpath, _dirs, names in os.walk(root):
        for n in names:
            p = os.path.join(dirpath, n)
            try:
                with open(p, "rb") as f:
                    if marker in f.read():
                        hits.append(p)
            except OSError:
                pass
    return hits


def test_no_plaintext_on_disk(harness):
    marker = ("ZQXPLAIN" + secrets.token_hex(12)).encode()
    body = (
        "##fileformat=VCFv4.2\n"
        "##reference=GRCh38\n"
        f"##note={marker.decode()}\n"
        "##FORMAT=<ID=GT,Number=1,Type=String,Description=\"genotype\">\n"
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tSYNPT1\n"
        f"1\t12345\trsSYNMARK1\tA\tT\t50\tPASS\tNOTE={marker.decode()}\tGT\t0/1\n"
        f"1\t12346\trsSYNMARK2\tC\tG\t50\tPASS\tNOTE={marker.decode()}\tGT\t1/1\n"
    ).encode()
    ac = harness.login()
    r = _upload(ac, "/api/genomics/upload", body, "synthetic_probe.vcf")
    assert r.status_code == 201, r.text
    job = _wait_job(ac, r.json()["data"]["files"][0]["job_id"])
    assert job["status"] == "done", job

    # the job really parsed the bytes (marker-adjacent rsIDs land in the store)
    d = ac.get("/api/genomics/variants").json()["data"]
    assert d["total"] == 2, d
    assert {v["rsid"] for v in d["variants"]} == {"rsSYNMARK1", "rsSYNMARK2"}

    # binary-safe recursive scan of data_dir and TMPDIR: marker must be nowhere
    roots = [harness.settings.data_dir,
             os.environ.get("TMPDIR") or tempfile.gettempdir()]
    hits = [p for root in roots for p in _scan(root, marker)]
    assert hits == [], f"decrypted plaintext found on disk: {hits}"

    # the old spool directory must not even exist anymore
    assert not os.path.exists(os.path.join(harness.settings.data_dir, "tmp"))
