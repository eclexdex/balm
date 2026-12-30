"""ANCHOR CLI.

  python -m balm.anchor.cli keygen --network testnet [--data-dir DIR]
      writes data_dir/anchor/anchor.key (WIF, mode 0400, refuses overwrite),
      prints the address only. Never funds anything.

  python -m balm.anchor.cli run-once [--data-dir DIR] [--mode M] [--db PATH]
      one anchoring pass (ERRATA E2: OPS's systemd timer calls this).
      --db points at the app sqlite file. When it holds core's audit_log
      table (the real app db), rows are fetched from it with their actions
      (ERRATA E5 applies) and anchor.* events are appended through core's
      hash-chained audit writer. Otherwise a standalone sqlite file with an
      audit(seq, subject_user_id, hash) table is expected (integration use;
      E5 cannot trigger there because anchor.* events are only printed).

  python -m balm.anchor.cli verify <proof.json>
      runs the standalone offline verifier (balm.anchor.verify_proof).
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys


def _cmd_keygen(args) -> int:
    from . import keys as keys_mod

    address, path = keys_mod.keygen(args.network, args.data_dir)
    print(f"anchor key written: {path} (mode 0400)")
    print(f"address: {address}")
    return 0


def _has_table(db, name: str) -> bool:
    row = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _core_adapters(db_path: str, data_dir: str):
    """Deps for a real app db: fetch from core's audit_log (with actions) and
    append anchor.* events through core's hash-chained audit writer."""
    from balm.core import audit as core_audit
    from balm.core import crypto as core_crypto
    from balm.core import db as core_db
    from balm.core.config import Settings

    settings = Settings.from_env()
    # v3 migrations seal legacy at-rest data; a previously loaded key from
    # another app/test must never stand in for this process's configured key.
    core_crypto.configure(settings.master_key_file)
    core_db.open(db_path)
    core_audit.configure(data_dir)
    con = core_db.get_db()

    def fetch_audit(after_seq: int):
        rows = con.execute(
            "SELECT seq, subject_user_id, hash, action FROM audit_log"
            " WHERE seq > ? ORDER BY seq",
            (after_seq,),
        ).fetchall()
        from .service import AuditLeaf
        return [AuditLeaf(r["seq"], r["subject_user_id"], r["hash"],
                          r["action"] or "") for r in rows]

    def audit(action: str, meta: dict) -> None:
        core_audit.record(None, action, meta=meta)
        print(f"audit {action} {meta}")

    return con, fetch_audit, audit


def _standalone_adapters(db):
    """Deps for a bare audit(seq, subject_user_id, hash) sqlite file."""

    def fetch_audit(after_seq: int):
        from .service import AuditLeaf
        try:
            rows = db.execute(
                "SELECT seq, subject_user_id, hash, action FROM audit"
                " WHERE seq > ? ORDER BY seq",
                (after_seq,),
            ).fetchall()
            return [AuditLeaf(r["seq"], r["subject_user_id"], r["hash"],
                              r["action"] or "") for r in rows]
        except sqlite3.OperationalError:  # no action column: none are anchor.*
            rows = db.execute(
                "SELECT seq, subject_user_id, hash FROM audit"
                " WHERE seq > ? ORDER BY seq",
                (after_seq,),
            ).fetchall()
            return [AuditLeaf(r["seq"], r["subject_user_id"], r["hash"])
                    for r in rows]

    def audit(action: str, meta: dict) -> None:
        print(f"audit {action} {meta}")

    return db, fetch_audit, audit


def _cmd_run_once(args) -> int:
    from .service import AnchorSettings, ensure_schema, run_once

    if args.mode not in ("prepare", "testnet", "mainnet"):
        print(f"invalid mode {args.mode!r}", file=sys.stderr)
        return 2
    settings = AnchorSettings(mode=args.mode, data_dir=args.data_dir,
                              arc_url=os.environ.get("BALM_ANCHOR_ARC_URL", ""),
                              woc_base=os.environ.get("BALM_ANCHOR_WOC_BASE", ""),
                              network=args.mode if args.mode != "prepare" else "mainnet")

    db = sqlite3.connect(args.db)
    db.row_factory = sqlite3.Row
    ensure_schema(db)

    try:
        deps_db, fetch_audit, audit = (
            _core_adapters(args.db, args.data_dir) if _has_table(db, "audit_log")
            else _standalone_adapters(db)
        )
    except ImportError:  # core gone (cannot happen in-tree; stay functional)
        deps_db, fetch_audit, audit = _standalone_adapters(db)

    summary = run_once(
        type("Deps", (), {"db": deps_db, "fetch_audit": staticmethod(fetch_audit),
                          "audit": staticmethod(audit)})(),
        settings,
    )
    print(summary)
    return 0


def _cmd_verify(args) -> int:
    from .verify_proof import verify_file
    return verify_file(args.proof)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="balm.anchor.cli")
    sub = p.add_subparsers(dest="cmd", required=True)

    kg = sub.add_parser("keygen", help="generate an anchor key (prints address)")
    kg.add_argument("--network", choices=("testnet", "mainnet"), default="testnet")
    kg.add_argument("--data-dir", default=".")
    kg.set_defaults(func=_cmd_keygen)

    ro = sub.add_parser("run-once", help="one anchoring pass")
    ro.add_argument("--data-dir", default=os.environ.get("BALM_DATA_DIR", "."))
    ro.add_argument("--mode", default=os.environ.get("BALM_ANCHOR_MODE", "prepare"),
                    choices=("prepare", "testnet", "mainnet"))
    ro.add_argument("--db", default=os.path.join(
        os.environ.get("BALM_DATA_DIR", "."), "balm.db"))
    ro.set_defaults(func=_cmd_run_once)

    vf = sub.add_parser("verify", help="verify a proof JSON offline")
    vf.add_argument("proof")
    vf.set_defaults(func=_cmd_verify)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
