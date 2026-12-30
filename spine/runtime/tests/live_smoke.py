"""LIVE smoke: one PUBLIC-variant case P0..P7 with the REAL BALM core (~/BALM .venv subprocess,
strace-audited, deterministic tier + LIVE deliberation through the fleet gate chat-model)
and the REAL :8090 literature service. Consent is the only mocked hop (UDS mock: LEAD-CONSENT's
:18910 is a sibling lane; we never create consent records in another lane's service).
Isolated like e2e: runtime on a Unix socket, state/inbox/replies under tests/.live/<ts>/ (banked).
Needs GATE_API_KEY in env for the deliberation leg (test_all.sh exports it by name from
SPINE-CREDS.env; never printed). Exit 0 = all checks PASS.
"""
import json
import os
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx

LANE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(LANE))
from runtime import humangate  # noqa: E402
from runtime.chainlog import LaneChain  # noqa: E402

TS = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
W = LANE / "tests" / ".live" / TS
HOME, INBOX, REPLIES = W / "home", W / "inbox.jsonl", W / "replies"
MOCK_SOCK, RT_SOCK = W / "mock.sock", W / "rt.sock"
TOKEN = secrets.token_hex(16)
PY = str(LANE / ".venv" / "bin" / "python")
VARIANT = os.environ.get("LIVE_VARIANT", "rs113993960")       # PUBLIC ClinVar CFTR F508del
LIT_QUERY = os.environ.get("LIVE_LIT_QUERY", "CFTR F508del cystic fibrosis")
RESULTS, PROCS = [], []


def check(name, ok, detail=""):
    RESULTS.append({"check": name, "ok": bool(ok), "detail": str(detail)[:400]})
    print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail and not ok else ""), flush=True)
    return ok


def start(args, env_extra, log_name):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp"),
           "LANG": "C.UTF-8", **env_extra}
    p = subprocess.Popen(args, cwd=str(LANE), env=env, stdout=(W / log_name).open("ab"),
                         stderr=subprocess.STDOUT)
    PROCS.append(p)
    return p


def wait_sock(sock, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if sock.exists():
            try:
                with httpx.Client(transport=httpx.HTTPTransport(uds=str(sock)), timeout=2) as c:
                    c.get("http://x/healthz")
                    return True
            except httpx.HTTPError:
                pass
        time.sleep(0.2)
    return False


def main() -> int:
    W.mkdir(parents=True, exist_ok=True)
    REPLIES.mkdir(parents=True, exist_ok=True)
    gate_key = bool(os.environ.get("GATE_API_KEY"))
    start([PY, "-m", "uvicorn", "tests.mock_services:app", "--uds", str(MOCK_SOCK), "--log-level", "warning"],
          {}, "mock.log")
    check("L0 mock consent up (UDS)", wait_sock(MOCK_SOCK))
    env = {"RUNTIME_TOKEN": TOKEN, "RUNTIME_HOME": str(HOME), "RUNTIME_INBOX": str(INBOX),
           "RUNTIME_REPLIES_DIR": str(REPLIES), "RUNTIME_CONSENT_URL": "http://consent.mock",
           "RUNTIME_CONSENT_UDS": str(MOCK_SOCK), "RUNTIME_LIT_URL": "http://127.0.0.1:8090",
           "RUNTIME_BALM_ENABLED": "1", "RUNTIME_BALM_LLM": "1", "RUNTIME_STRACE_AUDIT": "1",
           "RUNTIME_POLL_S": "0.5"}
    if gate_key:
        env["GATE_API_KEY"] = os.environ["GATE_API_KEY"]
    start([PY, "-m", "uvicorn", "runtime.api:app", "--uds", str(RT_SOCK), "--log-level", "warning"],
          env, "runtime.log")
    if not check("L0 runtime up (UDS, real workers)", wait_sock(RT_SOCK)):
        return 1
    t0 = time.time()
    try:
        with httpx.Client(transport=httpx.HTTPTransport(uds=str(RT_SOCK)), base_url="http://rt", timeout=30) as c:
            body = {"patient_ref": "Patient/SYN-LIVE-OK-0001", "status": "ready",
                    "consent_id": "CN-20261103-1ead",
                    "bundle": {"synthetic": True, "variants": [{"id": VARIANT, "source": "public"}],
                               "qc": {"tumor_purity": 0.42, "mean_coverage": 120.0},
                               "lit_query": LIT_QUERY, "llm": True}}
            r = c.post("/cases", json=body, headers={"Authorization": f"Bearer {TOKEN}"})
            check("L1 POST public-variant case", r.status_code == 201, r.text)
            cid = r.json()["case_id"]
            case = None
            while time.time() - t0 < 1500:
                case = c.get(f"/cases/{cid}").json()
                if case["status"] in ("awaiting_human", "halted_flagged", "resolved", "revoked"):
                    break
                time.sleep(2)
            check("L1 live case reaches awaiting_human", case and case["status"] == "awaiting_human",
                  case and (case["status"], case["phase"]))
            evs = LaneChain.events(HOME / "chain" / "chain.jsonl", cid)
            entered = [e["payload"]["phase"] for e in evs if e["event"] == "phase_enter"]
            check("L2 P0..P7 + HUMAN_GATE all entered", all(p in entered for p in [
                "P0_intake", "P1_omics", "P2_subtract", "P3_interpret", "P4_hypothesize", "P5_wetlab",
                "P6_update", "P7_synthesize", "HUMAN_GATE"]), entered)
            st = json.loads((HOME / "runs" / cid / "state.json").read_text())["data"]
            ve = (st.get("variant_evidence") or [{}])[0]
            check("L3 P2 real BALM ingest+evidence (read_support, core chain ok)",
                  ve.get("read_support") and (ve.get("n_evidence") or 0) > 0 and ve.get("core_chain_ok"), ve)
            it = (st.get("interpretations") or [{}])[0]
            art = Path(it.get("artifact") or "/nonexistent")
            dump = Path(it.get("core_result_dump") or "/nonexistent")
            check("L4 P3 real BALM classification artifact banked (arbiter+class+dump+core fingerprint)",
                  art.exists() and dump.exists() and it.get("arbiter") in ("resolve", "escalate", "refuse")
                  and it.get("acmg_class") and len(it.get("core_fingerprint") or "") == 64,
                  {k: it.get(k) for k in ("arbiter", "acmg_class", "n_evidence", "core_fingerprint")})
            llm = it.get("llm") or {}
            gp = st.get("gate_probe") or {}
            if gate_key:
                check("L5 gate reachable + LIVE deliberation used chat-model with tokens > 0",
                      gp.get("reachable") and it.get("llm_used") and llm.get("calls", 0) >= 1
                      and llm.get("total_tokens", 0) > 0, {"gate": gp, "llm": llm})
            else:
                check("L5 (no GATE_API_KEY in env) deterministic tier only — recorded honestly",
                      not it.get("llm_used"), it.get("llm_used"))
            lit = st.get("lit_service") or {}
            check("L6 real :8090 literature hits", lit.get("ok") and lit.get("n_hits", 0) > 0 and not lit.get("uds"),
                  lit)
            audits = [ve.get("audit") or {}, it.get("audit") or {}]
            check("L7 strace audit: BALM subprocess wrote ONLY inside the lane",
                  all(a.get("strace") and a.get("clean") and not a.get("outside_lane") for a in audits),
                  [{k: a.get(k) for k in ("strace", "clean", "outside_lane", "n_write_paths")} for a in audits])
            recs = [x for x in humangate.inbox_records(INBOX) if x["case_id"] == cid]
            errs = humangate.validate_record(recs[0], REPLIES) if recs else ["missing"]
            check("L8 human-gate inbox record validates against contract schema", recs and not errs, errs)
            Path(recs[0]["reply_file"]).write_text(json.dumps({"decision": "approve",
                                                               "notes": "live smoke (isolated) approve"}))
            t1 = time.time()
            while time.time() - t1 < 30:
                case = c.get(f"/cases/{cid}").json()
                if case["status"] != "awaiting_human":
                    break
                time.sleep(0.5)
            check("L9 isolated reply -> resolved", case["status"] == "resolved", case["status"])
            v = LaneChain.verify(HOME / "chain" / "chain.jsonl")
            check("L10 lane chain verifies", v["ok"], v)
            report = {"case_id": cid, "elapsed_s": round(time.time() - t0, 1),
                      "balm": {k: it.get(k) for k in ("id", "gene", "arbiter", "acmg_class", "criteria",
                                                      "n_evidence", "core_emitted", "llm_used",
                                                      "core_fingerprint")},
                      "llm_tokens": llm, "llm_headers": it.get("llm_headers"), "gate_probe": gp,
                      "lit": {k: lit.get(k) for k in ("ok", "n_hits", "latency_s", "query", "ref_ids")},
                      "audit": audits, "inbox_record": recs[0] if recs else None,
                      "artifact": str(art), "core_result_dump": str(dump), "chain": v}
            (W / "live-report.json").write_text(json.dumps(report, indent=1, default=str))
            print("LIVE_REPORT " + json.dumps(report, default=str)[:4000])
    finally:
        for p in PROCS:
            if p.poll() is None:
                p.send_signal(signal.SIGTERM)
                try:
                    p.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    p.kill()
    failed = sum(not r["ok"] for r in RESULTS)
    (W / "live-summary.json").write_text(json.dumps({"ts": TS, "failed": failed, "results": RESULTS}, indent=1))
    print(json.dumps({"ts": TS, "workdir": str(W), "passed": len(RESULTS) - failed, "failed": failed}))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
