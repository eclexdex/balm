#!/usr/bin/env python3
"""Independent checks for tests/test_all.sh (does NOT import the service's hash code for records).

  tcheck.py hidden NAME                      < page.html   -> value of <input type=hidden name=NAME>
  tcheck.py record --status S --subject X --allowed a,b --prev zeros|HEX --lane DIR  < record.json
  tcheck.py mint --hdr AUTHFILE --subject X --ttl N     -> signing ticket (tests expiry/subject binding)
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
CONTRACT_KEYS = ["consent_id", "subject_ref", "scope", "allowed", "signed_ts", "method",
                 "status", "hash", "prev", "pdf_path"]
ENUM = ["interview", "genome_analysis", "literature", "results_display"]
# ANKLE-GATE round 4: real-subject registrations are offered the full grammar incl. real_self.
ENUM_REAL = ENUM + ["real_self"]


def die(msg: str) -> None:
    print(f"tcheck: {msg}", file=sys.stderr)
    sys.exit(1)


def cmd_hidden(a) -> None:
    page = sys.stdin.read()
    m = re.search(r'<input type="hidden" name="%s" value="([^"]*)">' % re.escape(a.name), page)
    if not m:
        die(f"hidden input {a.name!r} not found")
    print(html.unescape(m.group(1)))


def cmd_record(a) -> None:
    rec = json.load(sys.stdin)
    enum = ENUM_REAL if getattr(a, "mode", "synthetic") == "real" else ENUM
    if list(rec.keys()) != CONTRACT_KEYS:
        die(f"keys/order {list(rec.keys())} != contract {CONTRACT_KEYS}")
    if not re.fullmatch(r"CN-\d{8}-[0-9a-f]{4}", rec["consent_id"]):
        die("consent_id format")
    if rec["subject_ref"] != a.subject:
        die("subject_ref mismatch")
    if rec["scope"] != enum:
        die(f"scope {rec['scope']} != full enum ({enum})")
    want = [s for s in enum if s in a.allowed.split(",")]
    if rec["allowed"] != want:
        die(f"allowed {rec['allowed']} != {want}")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", rec["signed_ts"]):
        die("signed_ts not ISO-8601 UTC")
    if rec["method"] != "esign" or rec["status"] != a.status:
        die("method/status mismatch")
    prev = "0" * 64 if a.prev == "zeros" else a.prev
    if rec["prev"] != prev:
        die(f"prev {rec['prev']} != {prev}")
    body = {k: v for k, v in rec.items() if k != "hash"}
    h = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
    if h != rec["hash"]:
        die("hash does not recompute from the record (contract: sha256 canonical JSON w/o hash)")
    if rec["pdf_path"] != str(Path(a.lane) / "artifacts" / f"{rec['consent_id']}.pdf"):
        die("pdf_path not the lane artifact path")
    if not Path(rec["pdf_path"]).is_file():
        die("pdf_path file missing")
    print("record-ok", rec["consent_id"], rec["hash"])


def cmd_mint(a) -> None:
    lane = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(lane))
    from app.store import Tickets  # noqa: E402
    line = Path(a.hdr).read_text().strip()
    token = line.split("Bearer ", 1)[1]
    ticket, _tid, _exp = Tickets(token).mint(a.subject, a.ttl)
    print(ticket)


def main() -> None:
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("hidden"); p.add_argument("name"); p.set_defaults(fn=cmd_hidden)
    p = sp.add_parser("record")
    p.add_argument("--status", required=True); p.add_argument("--subject", required=True)
    p.add_argument("--allowed", required=True); p.add_argument("--prev", required=True)
    p.add_argument("--lane", required=True)
    p.add_argument("--mode", default="synthetic", choices=["synthetic", "real"])
    p.set_defaults(fn=cmd_record)
    p = sp.add_parser("mint")
    p.add_argument("--hdr", required=True); p.add_argument("--subject", required=True)
    p.add_argument("--ttl", type=int, required=True); p.set_defaults(fn=cmd_mint)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
