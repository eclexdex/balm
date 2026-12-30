"""Memory gate: a 200 MB synthetic VCF parses under 500 MB RSS.

Runs the exact ingest path the job runs (decrypted in-memory bytes -> fresh
io.BytesIO per parser call -> streaming parse -> batched SQLite insert with
annotation) in a subprocess and reports the subprocess's peak RSS. Skipped
when BALM_SKIP_SLOW=1.
"""
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
PY = os.path.join(ROOT, ".venv", "bin", "python")

RUNNER = r"""
import json
import os
import resource
import sqlite3
import sys
import time

sys.path.insert(0, sys.argv[1])

from balm.lanes.genomics.engine import ingest
from balm.lanes.genomics.engine import storage
from balm.core.crypto import UserKey
from balm.lanes.genomics.engine.reference import RefDB
from balm.lanes.genomics.routes import MIGRATIONS

workdir = sys.argv[2]
vcf_path = os.path.join(workdir, "big.vcf")
if not os.path.exists(vcf_path):
    raise SystemExit("missing synthetic vcf")

con = sqlite3.Connection(os.path.join(workdir, "vars.sqlite"))
con.row_factory = sqlite3.Row
for _ver, sql in MIGRATIONS:
    con.executescript(sql)
con.execute("CREATE TABLE users(id TEXT PRIMARY KEY, disabled INTEGER)")
con.execute("CREATE TABLE user_shredded(user_id TEXT PRIMARY KEY)")
con.execute("INSERT INTO users VALUES('u',0)")
ukey = UserKey(b"\x11" * 32)  # synthetic, ephemeral benchmark UDK
enc = storage.seal_record(ukey, "files", "u", "f", {"name": "synthetic.vcf", "sample": None, "meta": {}})
con.execute("INSERT INTO genomics_files(id,user_id,kind,name,blob_id,created,updated,payload_enc)"
            " VALUES('f','u','vcf','','synthetic','','',?)", (enc,))
con.commit()

# exact job path: the blob store hands back one decrypted bytes object and the
# parsers stream over io.BytesIO wrappers of it — nothing is written to disk
data = open(vcf_path, "rb").read()
refdb = RefDB(os.path.join(workdir, "nope.sqlite"))  # unavailable: cheapest honest path
started = time.monotonic()
meta = ingest.ingest_vcf(data, con, file_id="f", user_id="u", refdb=refdb,
                         ukey=ukey, index_key=b"\x22" * 32)
elapsed = time.monotonic() - started
n = con.execute("SELECT COUNT(*) c FROM genomics_variants").fetchone()["c"]
raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
# macOS reports bytes, Linux reports KiB
peak_bytes = raw if sys.platform == "darwin" else raw * 1024
print(json.dumps({"variants": n, "peak_rss_mb": round(peak_bytes / 1e6, 1),
                  "meta_variants": meta["variants"], "elapsed_s": round(elapsed, 3),
                  "encrypted_variants": con.execute("SELECT COUNT(*) FROM genomics_variants WHERE payload_enc IS NOT NULL AND rsid IS NULL").fetchone()[0]}))
"""


def build_big_vcf(path: str, target_bytes: int = 200_000_000) -> int:
    """Deterministic synthetic VCF ~200 MB; returns the expected variant count."""
    header = (
        "##fileformat=VCFv4.2\n"
        "##reference=GRCh38\n"
        "##FORMAT=<ID=GT,Number=1,Type=String,Description=\"genotype\">\n"
        "##FORMAT=<ID=AD,Number=R,Type=Integer,Description=\"depths\">\n"
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tSYNBIG\n"
    )
    expected = 0
    with open(path, "w") as f:
        f.write(header)
        line_no = 0
        written = len(header)
        # ~214 bytes/line -> ~1M lines -> 2 alleles/record keeps 1M variants
        while written < target_bytes:
            pos = 1000 + line_no
            line = (f"1\t{pos}\trsSYN{line_no}\tA\tC,G\t50\tPASS\t"
                    f"DP=40;AF=0.10,0.20\tGT:AD\t1/2:20,10,10\n")
            f.write(line)
            written += len(line)
            line_no += 1
            expected += 2
    return expected


@pytest.mark.skipif(os.environ.get("BALM_SKIP_SLOW") == "1",
                    reason="BALM_SKIP_SLOW=1")
def test_200mb_vcf_under_500mb_rss(tmp_path):
    vcf_path = tmp_path / "big.vcf"
    expected = build_big_vcf(str(vcf_path))
    size_mb = vcf_path.stat().st_size / 1e6
    assert 195 <= size_mb <= 205, f"synthetic file is {size_mb:.1f} MB"
    runner = tmp_path / "runner.py"
    runner.write_text(RUNNER)
    out = subprocess.run([PY, str(runner), ROOT, str(tmp_path)],
                         capture_output=True, text=True, timeout=600)
    assert out.returncode == 0, out.stderr[-2000:]
    import json

    stats = json.loads(out.stdout.strip().splitlines()[-1])
    assert stats["variants"] == expected
    assert stats["meta_variants"] == expected
    assert stats["encrypted_variants"] == expected
    assert stats["peak_rss_mb"] < 500, f"peak RSS {stats['peak_rss_mb']} MB >= 500 MB"
    print(f"MEMORY GATE: {size_mb:.1f} MB VCF, {stats['variants']} variants, "
          f"{stats['encrypted_variants']} encrypted rows, elapsed {stats['elapsed_s']} s, "
          f"peak RSS {stats['peak_rss_mb']} MB (< 500 MB)")
