#!/usr/bin/env python3
"""Generated synthetic REAL core database + BlobStore. No verifier/CLI shims."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys


def make_synthetic_root(root):
    from balm.core import audit, crypto, db
    from balm.core.blobs import BlobStore
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    for name in ("master.key", "backup.key"):
        path = root / name
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        with os.fdopen(fd, "wb") as stream:
            stream.write(os.urandom(32))
    data = root / "data"
    data.mkdir(mode=0o700)
    crypto.configure(str(root / "master.key"))
    db.open(data / "balm.db")
    audit.configure(str(data))
    con = db.get_db()
    con.execute("INSERT INTO users(id,email,display_name,role,password_hash,created) VALUES(?,?,?,?,?,?)",
                ("u-synthetic-001", "synthetic@example.test", "Synthetic Fixture", "member", "not-a-login-hash", db.now_iso()))
    expected = {}
    for index in range(2):
        plaintext = b"SYNTHETIC OFFLINE BALM FIXTURE ONLY\n" + os.urandom(2048 + index)
        ref = BlobStore(str(data)).put("u-synthetic-001", "labs", plaintext, mime="application/octet-stream", name_hint="synthetic-fixture")
        expected[ref.id] = {"sha256": hashlib.sha256(plaintext).hexdigest(), "size": len(plaintext)}
    for index in range(25):
        audit.record(None, "fixture.created", subject_user_id="u-synthetic-001", meta={"n": index}, ip="192.0.2.5")
    (root / "expected.json").write_text(json.dumps(expected))
    db.close_all()


if __name__ == "__main__":
    # Direct script execution from a release root, with no PYTHONPATH override.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    make_synthetic_root(parser.parse_args().root)
    print("synthetic real-core fixture generated: audit_rows=25 blobs=2")