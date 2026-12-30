"""End-to-end (process-level) test of the spine runtime, fully isolated:
- runtime = REAL uvicorn + FastAPI + daemon thread, bound to a Unix socket (no TCP port)
- consent + literature = MOCK services on another Unix socket (tests/mock_services.py)
- state, inbox and replies dir live under tests/.e2e/<ts>/ (never the real HUMAN-GATE files)
- token = a random per-run test token (never the real RUNTIME_TOKEN)
Exit 0 = all checks PASS.  Run from the lane root with the lane venv.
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
from runtime.casestore import CASE_KEYS  # noqa: E402
from runtime.chainlog import LaneChain  # noqa: E402

TS = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
W = LANE / "tests" / ".e2e" / TS
HOME, INBOX, REPLIES = W / "home", W / "inbox.jsonl", W / "replies"
MOCK_SOCK, RT_SOCK = W / "mock.sock", W / "rt.sock"
TOKEN = secrets.token_hex(16)
PY = str(LANE / ".venv" / "bin" / "python")
RESULTS: list = []
PROCS: list = []


def check(name, ok, detail=""):
    RESULTS.append({"check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail and not ok else ""), flush=True)
    return ok


def start(args, env_extra, log_name):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp"),
           "LANG": "C.UTF-8", **env_extra}
    logf = (W / log_name).open("ab")
    p = subprocess.Popen(args, cwd=str(LANE), env=env, stdout=logf, stderr=logf)
    PROCS.append(p)
    return p


def wait_sock(sock: Path, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if sock.exists():
            try:
                with httpx.Client(transport=httpx.HTTPTransport(uds=str(sock)), timeout=2) as c:
                    if c.get("http://x/healthz").status_code in (200, 404):
                        return True
            except httpx.HTTPError:
                pass
        time.sleep(0.2)
    return False


def stop(p, sig=signal.SIGTERM):
    if p.poll() is None:
        p.send_signal(sig)
        try:
            p.wait(timeout=15)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def rt_env(daemon=True):
    return {"RUNTIME_TOKEN": TOKEN, "RUNTIME_HOME": str(HOME), "RUNTIME_INBOX": str(INBOX),
            "RUNTIME_REPLIES_DIR": str(REPLIES), "RUNTIME_CONSENT_URL": "http://consent.mock",
            "RUNTIME_CONSENT_UDS": str(MOCK_SOCK), "RUNTIME_LIT_URL": "http://lit.mock",
            "RUNTIME_LIT_UDS": str(MOCK_SOCK), "RUNTIME_BALM_ENABLED": "0", "RUNTIME_TEST_HOOKS": "1",
            "RUNTIME_POLL_S": "0.3", "RUNTIME_DAEMON": "1" if daemon else "0"}


def start_rt(daemon=True):
    if RT_SOCK.exists():
        RT_SOCK.unlink()
    p = start([PY, "-m", "uvicorn", "runtime.api:app", "--uds", str(RT_SOCK), "--log-level", "warning"],
              rt_env(daemon), "runtime.log")
    assert wait_sock(RT_SOCK), "runtime did not come up"
    return p


def client():
    return httpx.Client(transport=httpx.HTTPTransport(uds=str(RT_SOCK)), base_url="http://rt", timeout=15)


AUTH = {"Authorization": f"Bearer {TOKEN}"}


def bundle(**kw):
    b = {"synthetic": True, "variants": [{"id": "SYN-VAR-0001", "source": "synthetic"},
                                          {"id": "SYN-VAR-0002", "source": "synthetic"}],
         "qc": {"tumor_purity": 0.42, "mean_coverage": 120.0}, "lit_query": "synthetic test query",
         "llm": False}
    b.update(kw)
    return b


def post_case(c, patient, **kw):
    body = {"patient_ref": patient, "status": "ready", "bundle": bundle(**kw.pop("bundle_kw", {}))}
    body.update(kw)
    r = c.post("/cases", json=body, headers=AUTH)
    assert r.status_code == 201, (r.status_code, r.text)
    return r.json()["case_id"]


def wait_status(c, cid, want, timeout=60):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        r = c.get(f"/cases/{cid}")
        if r.status_code == 200:
            last = r.json()
            if last["status"] in want:
                return last
        time.sleep(0.25)
    return last


def ev(cid):
    return LaneChain.events(HOME / "chain" / "chain.jsonl", cid)


def inbox_for(cid):
    return [r for r in humangate.inbox_records(INBOX) if r["case_id"] == cid]


def main() -> int:
    W.mkdir(parents=True, exist_ok=True)
    REPLIES.mkdir(parents=True, exist_ok=True)
    mock = start([PY, "-m", "uvicorn", "tests.mock_services:app", "--uds", str(MOCK_SOCK),
                  "--log-level", "warning"], {}, "mock.log")
    if not check("E0 mock consent+lit up on UDS", wait_sock(MOCK_SOCK)):
        return 1
    rt = start_rt()
    try:
        with client() as c:
            # E1 auth
            r0 = c.post("/cases", json={"patient_ref": "Patient/SYN-E2E-OK-A"})
            r1 = c.post("/cases", json={"patient_ref": "Patient/SYN-E2E-OK-A"},
                        headers={"Authorization": "Bearer wrong"})
            check("E1 POST /cases without/with wrong bearer -> 401", r0.status_code == 401 and r1.status_code == 401,
                  (r0.status_code, r1.status_code))
            st = c.get("/status").json()
            check("E1 GET /status has queue_depth/running/awaiting_human",
                  all(k in st for k in ("queue_depth", "running", "awaiting_human")), st)
            # E2 schema
            bad = [c.post("/cases", json={"patient_ref": "Patient/jane-doe", "bundle": bundle()}, headers=AUTH),
                   c.post("/cases", json={"patient_ref": "Patient/SYN-E2E-OK-B", "status": "running"}, headers=AUTH),
                   c.post("/cases", json={"patient_ref": "Patient/SYN-E2E-OK-B", "phase": "P3"}, headers=AUTH),
                   c.post("/cases", json={"patient_ref": "Patient/SYN-E2E-OK-B", "bundle": {"variants": []}}, headers=AUTH)]
            check("E2 schema rejects non-SYN patient / client status running / server field / bad bundle",
                  all(b.status_code == 400 for b in bad), [b.status_code for b in bad])
            # E3 happy -> awaiting_human
            a = post_case(c, "Patient/SYN-E2E-OK-A", consent_id="CN-20261103-a11a")
            ca = wait_status(c, a, {"awaiting_human", "halted_flagged", "resolved", "revoked"})
            check("E3 synthetic case + mocked consent reaches awaiting_human", ca and ca["status"] == "awaiting_human", ca)
            check("E3 case JSON has exactly the contract keys", ca and set(ca) == set(CASE_KEYS), sorted(ca or {}))
            entered = [e["payload"]["phase"] for e in ev(a) if e["event"] == "phase_enter"]
            check("E3 phases P0..P7 + HUMAN_GATE all entered (incl. recursion P6->P4)",
                  all(p in entered for p in ["P0_intake", "P1_omics", "P2_subtract", "P3_interpret",
                                             "P4_hypothesize", "P5_wetlab", "P6_update", "P7_synthesize",
                                             "HUMAN_GATE"]) and entered.count("P5_wetlab") == 2, entered)
            check("E3 fsm_chain_head == last chain event for the case", ca and ca["fsm_chain_head"] == ev(a)[-1]["hash"])
            ia = inbox_for(a)
            errs = humangate.validate_record(ia[0], REPLIES) if ia else ["no record"]
            check("E3 inbox line appended, contract schema valid, gate=awaiting_human",
                  len(ia) == 1 and not errs and ia[0]["gate"] == "awaiting_human", errs or ia)
            lst = c.get("/cases", params={"state": "awaiting_human"}).json()
            check("E3 GET /cases?state=awaiting_human lists it", any(x["case_id"] == a for x in lst["cases"]))
            # E4 reply -> resolved
            Path(ia[0]["reply_file"]).write_text(json.dumps({"decision": "approve", "notes": "synthetic e2e approve"}))
            ca2 = wait_status(c, a, {"resolved", "halted_flagged"}, timeout=20)
            evs = [e["event"] for e in ev(a)]
            check("E4 reply file injected -> resolved", ca2 and ca2["status"] == "resolved", ca2)
            check("E4 chain has human_reply + case_resolved", "human_reply" in evs and "case_resolved" in evs, evs[-4:])
            # E5 gate fail -> halted_flagged
            f = post_case(c, "Patient/SYN-E2E-NOGENOME-1", consent_id="CN-20261103-b22b")
            cf = wait_status(c, f, {"awaiting_human", "halted_flagged", "resolved", "revoked"})
            evf = ev(f)
            names = [e["event"] for e in evf]
            gf = [e for e in evf if e["event"] == "gate_fail"]
            check("E5 consent gate false -> halted_flagged", cf and cf["status"] == "halted_flagged", cf)
            check("E5 gate_fail on intake_complete, no transition after it, no phase past P0",
                  gf and gf[0]["payload"]["gate"] == "intake_complete" and "transition" not in names[names.index("gate_fail"):]
                  and [e["payload"]["phase"] for e in evf if e["event"] == "phase_enter"] == ["P0_intake"], names)
            fi = inbox_for(f)
            check("E5 halted_flagged inbox record valid", len(fi) == 1 and fi[0]["gate"] == "halted_flagged"
                  and not humangate.validate_record(fi[0], REPLIES), fi)
            # E6 revoked at P0
            v = post_case(c, "Patient/SYN-E2E-REVOKED-1", consent_id="CN-20261103-dead")
            cv = wait_status(c, v, {"awaiting_human", "halted_flagged", "resolved", "revoked"})
            check("E6 revoked consent -> status revoked, no inbox record", cv and cv["status"] == "revoked" and not inbox_for(v), cv)
            # E7 mid-run revocation
            fl = post_case(c, "Patient/SYN-E2E-FLIP-1", consent_id="CN-20261103-f11f")
            cfl = wait_status(c, fl, {"awaiting_human", "halted_flagged", "resolved", "revoked"})
            ph = [e["payload"]["phase"] for e in ev(fl) if e["event"] == "phase_enter"]
            check("E7 consent revoked mid-run -> revoked before P3 (recheck)", cfl and cfl["status"] == "revoked"
                  and "P2_subtract" in ph and "P3_interpret" not in ph, (cfl and cfl["status"], ph))
            # E8 loop_guard escalation
            g = post_case(c, "Patient/SYN-E2E-OK-G", bundle_kw={"max_wetlab_rounds": 1, "test_never_converge": True})
            cg = wait_status(c, g, {"awaiting_human", "halted_flagged", "resolved", "revoked"})
            gi = inbox_for(g)
            check("E8 loop_guard -> awaiting_human with inbox gate=escalation",
                  cg and cg["status"] == "awaiting_human" and gi and gi[0]["gate"] == "escalation"
                  and not humangate.validate_record(gi[0], REPLIES), gi)
        # E9 queue survives restart (API-only instance queues, daemon instance drains)
        stop(rt)
        rt = start_rt(daemon=False)
        with client() as c:
            q1 = post_case(c, "Patient/SYN-E2E-OK-Q1")
            q2 = post_case(c, "Patient/SYN-E2E-OK-Q2")
            time.sleep(1.0)
            st = c.get("/status").json()
            check("E9 API-only instance: 2 cases queued (status ready), daemon inactive",
                  st["queue_depth"] == 2 and not st["daemon"].get("active"), st)
        stop(rt)
        rt = start_rt(daemon=True)
        with client() as c:
            r1 = wait_status(c, q1, {"awaiting_human", "halted_flagged"})
            r2 = wait_status(c, q2, {"awaiting_human", "halted_flagged"})
            check("E9 restarted daemon drains the persisted queue", r1 and r2 and r1["status"] == r2["status"] == "awaiting_human",
                  (r1 and r1["status"], r2 and r2["status"]))
            # E10 crash (SIGKILL) mid-run -> resume from persisted phase
            k = post_case(c, "Patient/SYN-E2E-OK-K", bundle_kw={"test_delay_s": {"P4_hypothesize": 6}})
            t0 = time.time()
            while time.time() - t0 < 30:
                ck = c.get(f"/cases/{k}").json()
                if ck["status"] == "running" and ck["phase"] == "P4_hypothesize":
                    break
                time.sleep(0.2)
        stop(rt, signal.SIGKILL)
        disk = json.loads((HOME / "cases" / f"{k}.json").read_text())
        check("E10 after SIGKILL the case is persisted as running @P4", disk["status"] == "running"
              and disk["phase"] == "P4_hypothesize", (disk["status"], disk["phase"]))
        rt = start_rt(daemon=True)
        with client() as c:
            ck = wait_status(c, k, {"awaiting_human", "halted_flagged"}, timeout=40)
            evk = ev(k)
            p0n = [e["payload"]["phase"] for e in evk if e["event"] == "phase_enter"].count("P0_intake")
            check("E10 restarted daemon resumes the crashed case to awaiting_human (no P0 replay)",
                  ck and ck["status"] == "awaiting_human" and any(e["event"] == "run_resume" for e in evk) and p0n == 1,
                  (ck and ck["status"], p0n))
            st = c.get("/status").json()
            check("E11 /status chain ok, no stray tmp files, counts sane",
                  st["chain"]["ok"] and not st["stray_tmp_files"] and st["running"] == 0 and st["queue_depth"] == 0,
                  st)
        v = LaneChain.verify(HOME / "chain" / "chain.jsonl")
        check("E11 lane chain verifies end-to-end (contract genesis, linkage, hashes)", v["ok"] and v["n"] > 50, v)
        allrecs = humangate.inbox_records(INBOX)
        bad = [humangate.validate_record(r, REPLIES) for r in allrecs]
        check("E11 every inbox line validates against the contract schema", allrecs and not any(bad), bad)
    finally:
        for p in PROCS:
            stop(p)
    summary = {"ts": TS, "workdir": str(W), "passed": sum(r["ok"] for r in RESULTS),
               "failed": sum(not r["ok"] for r in RESULTS), "results": RESULTS}
    (W / "e2e-summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps({k: summary[k] for k in ("ts", "workdir", "passed", "failed")}))
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
