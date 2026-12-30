#!/usr/bin/env python3
"""Independent, schema-pinned audit_log and optional JSONL mirror verifier.

No balm imports. Hashes the event representation, NOT the storage columns:
meta_json -> parsed meta; ip_hmac -> ip. Missing/gapped/duplicate mirror rows
fail closed. Usage: verify_audit_chain.py DB_PATH [--audit-dir DIR].
"""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import sys


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


class AuditError(ValueError):
    pass


def verify(db, audit_dir=None):
    mirror = {}
    if audit_dir is not None:
        directory = Path(audit_dir)
        if not directory.is_dir() or directory.is_symlink():
            raise AuditError("audit mirror missing or unsafe")
        for path in sorted(directory.glob("audit-*.jsonl")):
            if path.is_symlink() or not path.is_file():
                raise AuditError("unsafe audit mirror file")
            for line in path.read_text(encoding="utf-8").splitlines():
                obj = json.loads(line)
                seq = obj.get("seq") if isinstance(obj, dict) else None
                if type(seq) is not int or seq < 1 or seq in mirror:
                    raise AuditError("duplicate or invalid mirror sequence")
                mirror[seq] = line
    con = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        if con.execute("PRAGMA quick_check").fetchall()[0][0] != "ok":
            raise AuditError("SQLite quick_check failed")
        prev, checked = "0" * 64, 0
        for row in con.execute("SELECT * FROM audit_log ORDER BY seq"):
            event = {name: row[name] for name in (
                "seq", "ts", "actor_id", "action", "subject_user_id",
                "target_type", "target_id", "prev_hash")}
            event["meta"] = json.loads(row["meta_json"]) if row["meta_json"] else None
            event["ip"] = row["ip_hmac"]
            digest = hashlib.sha256(canonical(event).encode("ascii")).hexdigest()
            if row["seq"] != checked + 1 or row["prev_hash"] != prev or digest != row["hash"]:
                raise AuditError(f"CHAIN-BROKEN first_bad_seq={row['seq']}")
            if audit_dir is not None:
                full = {**event, "hash": digest}
                if mirror.pop(row["seq"], None) != canonical(full):
                    raise AuditError(f"MIRROR-BROKEN first_bad_seq={row['seq']}")
            prev, checked = digest, checked + 1
        if mirror:
            raise AuditError("audit mirror contains rows absent from database")
        return checked
    finally:
        con.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db")
    parser.add_argument("--audit-dir")
    args = parser.parse_args()
    try:
        checked = verify(args.db, args.audit_dir)
    except (AuditError, sqlite3.Error, OSError, ValueError, KeyError, TypeError):
        # Do not echo database/mirror content in an error log.
        print("CHAIN-BROKEN or invalid audit_log/mirror", file=sys.stderr)
        return 1
    print(f"ok checked={checked} first_bad_seq=-")
    return 0


if __name__ == "__main__":
    sys.exit(main())
