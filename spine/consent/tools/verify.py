#!/usr/bin/env python3
"""LEAD-CONSENT custody verifier (adapted from l4-swarm attending/chain.py verify_chain).

  verify.py --chain-only [--chain PATH] [--genesis zeros|GENESIS]
      prints exactly True/False for the EzraChain alone (l4-swarm semantics, contract genesis).
  verify.py [--ledger PATH] [--chain PATH] [--no-artifacts]
      full custody audit: chain + every ledger line (schema, hash, per-consent prev linkage,
      legal transitions, immutable fields) + 1:1 ordered anchoring of ledger lines in the chain
      + every signed artifact present with the sha256 pinned in the chain + PDF xref sanity.
      Prints one JSON summary line, then True/False. Exit 0 iff True.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
LANE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(LANE))

from app.ezra import GENESIS, REF_GENESIS, verify_detail  # noqa: E402
from app.pdfmini import check_xref  # noqa: E402
from app.store import ALLOW_EVENT, audit  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chain", default=str(LANE / "chain" / "chain.jsonl"))
    ap.add_argument("--ledger", default=str(LANE / "ledger" / "consents.jsonl"))
    ap.add_argument("--chain-only", action="store_true")
    ap.add_argument("--genesis", choices=["zeros", "GENESIS"], default="zeros")
    ap.add_argument("--no-artifacts", action="store_true")
    a = ap.parse_args()

    if a.chain_only:
        ok, n, head, err = verify_detail(a.chain, GENESIS if a.genesis == "zeros" else REF_GENESIS)
        print(json.dumps({"events": n, "head": head, "error": err}), file=sys.stderr)
        print(ok)
        return 0 if ok else 1

    # Shared custody lock when auditing the live lane: never read a half-written append.
    lock = Path(a.ledger).parent / ".custody.lock"
    lock_fd = os.open(lock, os.O_RDONLY) if lock.exists() else None
    if lock_fd is not None:
        fcntl.flock(lock_fd, fcntl.LOCK_SH)
    try:
        st = audit(a.ledger, a.chain)
    finally:
        if lock_fd is not None:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)
    art_err, checked = [], 0
    if not a.no_artifacts:
        for ev in st.events:
            if ev.get("event") != ALLOW_EVENT:
                continue
            p = ev.get("payload") or {}
            cid = p.get("consent_id")
            for kind in ("html", "pdf"):
                meta = (p.get("artifacts") or {}).get(kind)
                if not meta:
                    art_err.append(f"{cid}: {kind} artifact not declared in chain")
                    continue
                f = Path(meta["path"])
                if not f.is_file():
                    art_err.append(f"{cid}: {kind} artifact missing at {f}")
                    continue
                data = f.read_bytes()
                checked += 1
                if hashlib.sha256(data).hexdigest() != meta.get("sha256"):
                    art_err.append(f"{cid}: {kind} artifact sha256 != chain pin (modified)")
                if kind == "pdf" and not check_xref(data):
                    art_err.append(f"{cid}: pdf structure invalid")
        for cid, rec in st.latest.items():
            if rec.get("pdf_path") and not Path(rec["pdf_path"]).is_file():
                art_err.append(f"{cid}: record pdf_path does not exist")
    ok = st.ok and not art_err
    print(json.dumps({"chain_events": len(st.events), "chain_head": st.chain_head,
                      "ledger_lines": len(st.records), "consents": len(st.latest),
                      "active": sum(1 for r in st.latest.values() if r["status"] == "active"),
                      "artifacts_checked": checked, "errors": st.errors[:10], "artifact_errors": art_err[:10]}))
    print(ok)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
