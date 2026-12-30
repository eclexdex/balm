"""Human gate: contract inbox records + reply polling.

CONTRACT-SPINE (frozen):
  {"ts", "case_id", "gate":"awaiting_human|halted_flagged|escalation", "question":str<=600ch,
   "evidence_refs":[], "reply_file":"~/balm-suite/HUMAN-GATE-REPLIES/<case_id>.json"}
HUMAN-GATE-INBOX.jsonl is append-only, ONE record per line; only LEAD-RUNTIME appends.
Replies: the orchestrator writes <replies_dir>/<case_id>.json = {"decision", "notes"}.
This module NEVER writes into the replies dir (that file is the human's voice).
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Optional

GATES = ("awaiting_human", "halted_flagged", "escalation")
RECORD_KEYS = ("ts", "case_id", "gate", "question", "evidence_refs", "reply_file")
QUESTION_MAX = 600
RE_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")
RE_CASE_ID = re.compile(r"^BS-\d{8}-[0-9a-f]{4}$")
# Reply decision vocabulary (NOT frozen by the contract -> CORE-REQUEST in receipt). Fail-closed.
APPROVE = {"approve", "approved", "accept", "accepted", "resolve", "resolved"}
REJECT = {"reject", "rejected", "decline", "declined"}
RETRY = {"retry", "rerun"}


def clip_question(q: str) -> str:
    q = " ".join(str(q).split())
    return q if len(q) <= QUESTION_MAX else q[: QUESTION_MAX - 1] + "…"


def build_record(ts: str, case_id: str, gate: str, question: str, evidence_refs: list,
                 replies_dir: Path | str) -> dict:
    rec = {"ts": ts, "case_id": case_id, "gate": gate, "question": clip_question(question),
           "evidence_refs": [str(r) for r in evidence_refs],
           "reply_file": str(Path(replies_dir) / f"{case_id}.json")}
    errs = validate_record(rec, replies_dir)
    if errs:
        raise ValueError("human-gate record invalid: " + "; ".join(errs))
    return rec


def validate_record(rec: dict, replies_dir: Path | str | None = None) -> list[str]:
    errs = []
    if not isinstance(rec, dict):
        return ["record is not an object"]
    if set(rec.keys()) != set(RECORD_KEYS):
        errs.append(f"keys {sorted(rec.keys())} != contract {sorted(RECORD_KEYS)}")
    if not (isinstance(rec.get("ts"), str) and RE_TS.match(rec["ts"])):
        errs.append("ts must be iso8601 UTC")
    cid = rec.get("case_id")
    if not (isinstance(cid, str) and RE_CASE_ID.match(cid)):
        errs.append("case_id must match BS-<yyyymmdd>-<4hex>")
    if rec.get("gate") not in GATES:
        errs.append(f"gate must be one of {GATES}")
    q = rec.get("question")
    if not (isinstance(q, str) and 0 < len(q) <= QUESTION_MAX):
        errs.append("question must be a non-empty str <= 600 chars")
    ev = rec.get("evidence_refs")
    if not (isinstance(ev, list) and all(isinstance(x, str) for x in ev)):
        errs.append("evidence_refs must be a list of str")
    rf = rec.get("reply_file")
    if replies_dir is not None and isinstance(cid, str):
        want = str(Path(replies_dir) / f"{cid}.json")
        if rf != want:
            errs.append(f"reply_file must be {want}")
    elif not (isinstance(rf, str) and rf.endswith(".json")):
        errs.append("reply_file must be a .json path")
    return errs


def inbox_records(inbox: Path | str) -> list[dict]:
    p = Path(inbox)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def append_inbox(inbox: Path | str, rec: dict) -> tuple[str, bool]:
    """Append ONE line (O_APPEND + flock + fsync). Idempotent: if the last record already
    on file for this case is identical except ts, nothing is appended (crash-replay safety).
    Returns (sha256 of the line, appended?)."""
    p = Path(inbox)
    p.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(rec, ensure_ascii=False, separators=(", ", ": ")) + "\n"
    digest = hashlib.sha256(line.encode("utf-8")).hexdigest()
    fd = os.open(str(p), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o664)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            prior = [r for r in inbox_records(p) if r.get("case_id") == rec["case_id"]]
            if prior:
                last = dict(prior[-1])
                last.pop("ts", None)
                cur = dict(rec)
                cur.pop("ts", None)
                if last == cur:
                    old = json.dumps(prior[-1], ensure_ascii=False, separators=(", ", ": ")) + "\n"
                    return hashlib.sha256(old.encode("utf-8")).hexdigest(), False
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
    return digest, True


def read_reply(replies_dir: Path | str, case_id: str) -> tuple[Optional[dict], Optional[str], Optional[str]]:
    """-> (reply, sha256, error). (None, None, None) when no reply file yet."""
    p = Path(replies_dir) / f"{case_id}.json"
    if not p.exists():
        return None, None, None
    try:
        raw = p.read_bytes()
    except OSError as e:
        return None, None, f"unreadable: {e}"
    digest = hashlib.sha256(raw).hexdigest()
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as e:
        return None, digest, f"bad json: {e}"
    if not isinstance(data, dict) or not isinstance(data.get("decision"), str):
        return None, digest, "reply must be an object with string 'decision' (+ 'notes')"
    notes = data.get("notes", "")
    return {"decision": data["decision"].strip().lower(), "notes": str(notes)[:2000]}, digest, None


def classify_decision(decision: str) -> str:
    if decision in APPROVE:
        return "approve"
    if decision in REJECT:
        return "reject"
    if decision in RETRY:
        return "retry"
    return "unknown"


def main(argv: list[str]) -> int:
    """python -m runtime.humangate validate <inbox.jsonl> [replies_dir]"""
    import sys
    if len(argv) >= 2 and argv[0] == "validate":
        replies = argv[2] if len(argv) > 2 else None
        recs = inbox_records(argv[1])
        bad = [(i, validate_record(r, replies)) for i, r in enumerate(recs, 1)]
        bad = [(i, e) for i, e in bad if e]
        print(json.dumps({"n": len(recs), "invalid": bad}))
        return 0 if not bad else 1
    print("usage: python -m runtime.humangate validate <inbox.jsonl> [replies_dir]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
