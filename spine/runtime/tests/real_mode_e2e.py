"""ANKLE-GATE round 4 e2e: subject_mode=real covenant, enforced in code. Fully isolated.

Proves, process-level:
  R1 REFUSAL  - a real-subject case whose LLM gate points at a NON-allowlisted host halts
                (status halted_flagged, gate covenant_local_only, inbox record, [REAL-SUBJECT])
                and the counting stub receives ZERO requests - the assertion fires BEFORE any
                socket is opened. Nothing emitted.
  R2 ACCEPT   - with the stub's host:port in cfg.json local_allowlist (proving the operator
                config path), the same real case runs P0..P7 to awaiting_human; the stub
                receives the /models probe (the covenant let a LOCAL call through); the
                runtime independently verified the consent scopes (mock consent_list called).
  R3 CONSENT  - real case, active consent WITHOUT real_self: P0 consent gate fails, case halts
                at intake_complete naming real_self; LLM stub receives ZERO requests.
  R0 SYNTHETIC- a synthetic case on the same build still runs to awaiting_human unchanged.

Harness (mirrors tests/e2e.py): real uvicorn runtime + daemon on a Unix socket per scenario
(own RUNTIME_HOME/inbox/replies), mock consent+lit on a UDS, fake BALM core via a stub
"venv python" that writes a valid driver result (never touches the network), fake LLM gate =
counting uvicorn stub on 127.0.0.1:18990. No TCP port other than the stub. Exit 0 = PASS.
"""
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

LANE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(LANE))
from runtime.chainlog import LaneChain  # noqa: E402

TS = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
W = LANE / "tests" / ".real" / TS
MOCK_SOCK = W / "mock.sock"
PY = str(LANE / ".venv" / "bin" / "python")
TOKEN = secrets.token_hex(16)
STUB_PORT = 18990
RESULTS: list = []
PROCS: list = []

REAL_FULL = "11111111-1111-4111-8111-111111111111"
REAL_NOSCOPE = "22222222-2222-4222-8222-222222222222"
DAY = time.strftime("%Y%m%d", time.gmtime())


def check(name, ok, detail=""):
    RESULTS.append({"check": name, "ok": bool(ok), "detail": str(detail)[:400]})
    print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail and not ok else ""), flush=True)
    return bool(ok)


def start(args, env_extra, log_name, cwd=LANE):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(W),
           "LANG": "C.UTF-8", **env_extra}
    logf = (W / log_name).open("ab")
    p = subprocess.Popen(args, cwd=str(cwd), env=env, stdout=logf, stderr=logf)
    PROCS.append(p)
    return p


def wait_sock(sock: Path, timeout=25):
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


def wait_tcp(port: int, timeout=25):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with httpx.Client(timeout=2) as c:
                if c.get(f"http://127.0.0.1:{port}/__count").status_code == 200:
                    return True
        except httpx.HTTPError:
            time.sleep(0.25)
    return False


# ---------------------------------------------------------------- fake LLM gate (counting stub)
def write_stub_server(path: Path):
    path.write_text(
        "import threading\n"
        "from fastapi import FastAPI, Request\n"
        "app = FastAPI()\n"
        "lock = threading.Lock()\n"
        "STATE = {'requests': 0, 'paths': {}}\n"
        "@app.middleware('http')\n"
        "async def _count(request: Request, call_next):\n"
        "    if request.url.path != '/__count':\n"           # the probe must not count itself
        "        with lock:\n"
        "            STATE['requests'] += 1\n"
        "            STATE['paths'][request.url.path] = STATE['paths'].get(request.url.path, 0) + 1\n"
        "    return await call_next(request)\n"
        "@app.get('/v1/models')\n"
        "def models_v1g():\n"
        "    return {'data': [{'id': 'chat-model'}]}\n"
        "@app.get('/models')\n"
        "def models_g():\n"
        "    return {'data': [{'id': 'chat-model'}]}\n"
        "@app.post('/chat/completions')\n"
        "async def chat(request: Request):\n"
        "    await request.body()\n"
        "    return {'id': 'stub', 'object': 'chat.completion', 'choices': [{'message': {'content': 'STUB'}}],\n"
        "            'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}}\n"
        "@app.post('/v1/chat/completions')\n"
        "async def chat_v1(request: Request):\n"
        "    await request.body()\n"
        "    return {'id': 'stub', 'object': 'chat.completion', 'choices': [{'message': {'content': 'STUB'}}],\n"
        "            'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}}\n"
        "@app.get('/__count')\n"
        "def count():\n"
        "    with lock:\n"
        "        return dict(STATE)\n"
    )


# ---------------------------------------------------------------- fake BALM core (stub venv)
BALM_STUB = r"""#!/bin/sh
# ANKLE-GATE test stub: stands in for ~/BALM/.venv/bin/python. Writes a valid driver result
# for --mode validate|classify to --out. NEVER touches the network.
out=""; mode=""; llm="no"; prev=""
for a in "$@"; do
  case "$prev" in
    --mode) mode="$a" ;;
    --out)  out="$a" ;;
  esac
  [ "$a" = "--llm" ] && llm="yes"
  prev="$a"
done
mkdir -p "$(dirname "$out")"
if [ "$mode" = "validate" ]; then
  printf '{"ok": true, "mode": "validate", "read_support": true, "n_evidence": 2, "ingest": {"status": "ok"}, "core_chain_ok": true}' > "$out"
else
  printf '{"ok": true, "mode": "classify", "gene": "FIXGENE", "classification": "VUS", "arbiter": "resolve", "criteria": [], "n_evidence": 2, "emitted": false, "core_chain_ok": true, "llm": {"total_tokens": 4, "llm_flag": "%s"}}' "$llm" > "$out"
fi
exit 0
"""


def make_balm_stub(root: Path):
    bp = root / ".venv" / "bin"
    bp.mkdir(parents=True, exist_ok=True)
    py = bp / "python"
    py.write_text(BALM_STUB)
    py.chmod(0o755)
    return py


# ---------------------------------------------------------------- scenario plumbing
def rt_env(home: Path, sock: Path, mock_sock: Path, gate_url: str, allow_env: str = "",
           cfg: Path = None):
    e = {"RUNTIME_TOKEN": TOKEN, "RUNTIME_HOME": str(home), "RUNTIME_INBOX": str(home / "inbox.jsonl"),
         "RUNTIME_REPLIES_DIR": str(home / "replies"),
         "RUNTIME_CONSENT_URL": "http://consent.mock", "RUNTIME_CONSENT_UDS": str(mock_sock),
         "RUNTIME_LIT_URL": "http://lit.mock", "RUNTIME_LIT_UDS": str(mock_sock),
         "RUNTIME_GATE_BASE_URL": gate_url,
         "GATE_API_KEY": "ankle-gate-test-key-fixture",   # fixture value; _gate_reachable needs it present
         "RUNTIME_BALM_ENABLED": "1", "RUNTIME_BALM_ROOT": str(W / "balmstub"),
         "RUNTIME_TEST_HOOKS": "1", "RUNTIME_POLL_S": "0.3", "RUNTIME_DAEMON": "1",
         "RUNTIME_STRACE_AUDIT": "0"}
    if allow_env:
        e["RUNTIME_LOCAL_ALLOWLIST"] = allow_env
    if cfg is not None:
        e["RUNTIME_CFG"] = str(cfg)
    return e


def post_case(sock: Path, body: dict):
    with httpx.Client(transport=httpx.HTTPTransport(uds=str(sock)), timeout=10) as c:
        return c.post("http://x/cases", json=body, headers={"Authorization": "Bearer " + TOKEN})


def get_case(sock: Path, case_id: str):
    with httpx.Client(transport=httpx.HTTPTransport(uds=str(sock)), timeout=10) as c:
        r = c.get(f"http://x/cases/{case_id}")
        return r.json() if r.status_code == 200 else None


def wait_status(sock: Path, case_id: str, want, timeout=90):
    t0 = time.time()
    seen = None
    while time.time() - t0 < timeout:
        c = get_case(sock, case_id)
        if c:
            seen = c["status"]
            if seen in want:
                return c
        time.sleep(0.5)
    return None


def chain_events(home: Path, case_id: str):
    p = home / "chain" / "chain.jsonl"
    out = []
    for line in p.read_text().splitlines():
        rec = json.loads(line)
        if rec.get("case_id") == case_id:
            out.append(rec)
    return out


def mock_calls(mock_sock: Path):
    with httpx.Client(transport=httpx.HTTPTransport(uds=str(mock_sock)), timeout=5) as c:
        r = c.get("http://x/mock/calls")
        return r.json() if r.status_code == 200 else {}


def stub_count():
    with httpx.Client(timeout=5) as c:
        r = c.get(f"http://127.0.0.1:{STUB_PORT}/__count")
        return r.json() if r.status_code == 200 else {"requests": -1}


def inbox_lines(home: Path, case_id: str):
    p = home / "inbox.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()
            and json.loads(l).get("case_id") == case_id]


def run_scenario(name: str, patient_pid: str, gate_allowlisted: bool, want_status: str):
    """One isolated runtime process + case. Returns (case, home, sock)."""
    home = W / name
    (home / "replies").mkdir(parents=True, exist_ok=True)
    sock, mock = W / f"{name}.rt.sock", MOCK_SOCK
    if sock.exists():
        sock.unlink()
    if gate_allowlisted:
        cfg = home / "cfg.json"
        cfg.write_text(json.dumps({"local_allowlist": [f"127.0.0.1:{STUB_PORT}",
                                                       "127.0.0.1:4000", "runtime.internal:8004",
                                                       "127.0.0.1:8090"]}))
        env = rt_env(home, sock, mock, f"http://127.0.0.1:{STUB_PORT}/v1", cfg=cfg)
    else:
        env = rt_env(home, sock, mock, f"http://127.0.0.1:{STUB_PORT}/v1")  # defaults only
    p = start([PY, "-m", "uvicorn", "runtime.api:app", "--uds", str(sock), "--log-level", "warning"],
              env, f"{name}-runtime.log")
    assert wait_sock(sock), f"{name}: runtime did not come up"
    cid = f"BS-{DAY}-{secrets.token_hex(2)}"
    body = {"case_id": cid, "patient_ref": f"Patient/{patient_pid}", "status": "ready",
            "consent_id": f"CN-{DAY}-{secrets.token_hex(2)}", "subject_mode": "real",
            "bundle": {"synthetic": False, "llm": True,
                       "variants": [{"id": "rs113993960", "source": "public"}],
                       "qc": {"tumor_purity": 0.6, "mean_coverage": 100.0}}}
    r = post_case(sock, body)
    assert r.status_code == 201, f"{name}: case create {r.status_code} {r.text[:200]}"
    return p, home, sock, cid


def run_synthetic_case(name: str):
    """R0: synthetic default on the same build. SYN variant -> no BALM, straight to human gate."""
    home = W / name
    (home / "replies").mkdir(parents=True, exist_ok=True)
    sock = W / f"{name}.rt.sock"
    if sock.exists():
        sock.unlink()
    cfg = home / "cfg.json"
    cfg.write_text(json.dumps({"local_allowlist": [f"127.0.0.1:{STUB_PORT}", "127.0.0.1:4000",
                                                   "runtime.internal:8004", "127.0.0.1:8090"]}))
    env = rt_env(home, sock, MOCK_SOCK, f"http://127.0.0.1:{STUB_PORT}/v1", cfg=cfg)
    p = start([PY, "-m", "uvicorn", "runtime.api:app", "--uds", str(sock), "--log-level", "warning"],
              env, f"{name}-runtime.log")
    assert wait_sock(sock), "R0: runtime did not come up"
    cid = f"BS-{DAY}-{secrets.token_hex(2)}"
    body = {"case_id": cid, "patient_ref": "Patient/SYN-E2E-OK-R0", "status": "ready",
            "consent_id": f"CN-{DAY}-{secrets.token_hex(2)}",
            "bundle": {"synthetic": True,
                       "variants": [{"id": "SYN-VAR-R0-AAA", "source": "synthetic"}],
                       "qc": {"tumor_purity": 0.5, "mean_coverage": 60.0}}}
    r = post_case(sock, body)
    assert r.status_code == 201, f"R0: case create {r.status_code}"
    return p, home, sock, cid


def main():
    W.mkdir(parents=True, exist_ok=True)
    make_balm_stub(W / "balmstub")
    write_stub_server(W / "llm_stub.py")

    mock = start([PY, "-m", "uvicorn", "tests.mock_services:app", "--uds", str(MOCK_SOCK),
                  "--log-level", "warning"], {}, "mock.log")
    stub = start([PY, "-m", "uvicorn", "llm_stub:app", "--host", "127.0.0.1",
                  "--port", str(STUB_PORT), "--log-level", "warning"], {}, "llm-stub.log", cwd=W)
    assert wait_sock(MOCK_SOCK), "mock consent/lit did not come up"
    assert wait_tcp(STUB_PORT), "LLM stub did not come up"

    ok = True
    try:
        # ---------------- R1: refusal (stub NOT allowlisted)
        base = stub_count()["requests"]
        p1, h1, s1, c1 = run_scenario("r1", REAL_FULL, gate_allowlisted=False, want_status="halted_flagged")
        case = wait_status(s1, c1, {"halted_flagged"})
        ok &= check("R1 case halted_flagged (not running past the covenant)", bool(case),
                    f"last status: {get_case(s1, c1)}")
        evs = {e["event"] for e in chain_events(h1, c1)}
        cov = [e for e in chain_events(h1, c1) if e["event"] == "covenant_check"]
        phase_events = [e for e in chain_events(h1, c1) if e["event"] == "phase_enter"]
        ok &= check("R1 covenant_check(ok=false) fires before ANY phase worker (no phase_enter at all)",
                    bool(cov) and cov[0]["payload"]["ok"] is False
                    and cov[0]["payload"]["violation"]["host"] == f"127.0.0.1:{STUB_PORT}"
                    and not phase_events)
        ok &= check("R1 halted at P0_intake with covenant gate + [REAL-SUBJECT] inbox record",
                    case and case.get("phase") == "P0_intake"
                    and any("covenant_local_only" in str(r.get("question", "")) for r in inbox_lines(h1, c1))
                    and any("[REAL-SUBJECT]" in str(r.get("question", "")) for r in inbox_lines(h1, c1)))
        n = stub_count()["requests"] - base
        ok &= check(f"R1 SOCKET PROBE: stub received {n} requests (must be 0 - asserted before the call)", n == 0)
        ok &= check("R1 no BALM child artifacts (nothing ran past the gate)",
                    not list((h1 / "runs" / c1).glob("P*.json")))
        stop(p1)

        # ---------------- R2: accept (stub allowlisted via cfg.json)
        base = stub_count()["requests"]
        p2, h2, s2, c2 = run_scenario("r2", REAL_FULL, gate_allowlisted=True, want_status="awaiting_human")
        case = wait_status(s2, c2, {"awaiting_human", "halted_flagged"})
        ok &= check("R2 real case completed P0..P7 -> awaiting_human (allowlisted LOCAL stub)",
                    bool(case) and case["status"] == "awaiting_human", f"last: {case}")
        cov = [e for e in chain_events(h2, c2) if e["event"] == "covenant_check"]
        ok &= check("R2 covenant_check ok=true (cfg.json local_allowlist accepted the stub)",
                    bool(cov) and cov[0]["payload"]["ok"] is True
                    and cov[0]["payload"]["checked"]["llm_gate"] == f"127.0.0.1:{STUB_PORT}")
        n = stub_count()["requests"] - base
        ok &= check(f"R2 stub WAS reached ({n} request(s): the covenant lets a LOCAL call through)", n >= 1)
        mc = mock_calls(MOCK_SOCK)
        ok &= check("R2 runtime independently verified consent scopes (mock /consent list called, gate called with subject_mode=real)",
                    mc.get("consent_list", 0) >= 1 and mc.get("gate_mode:real", 0) >= 1, str(mc))
        st = json.loads((h2 / "runs" / c2 / "state.json").read_text())
        ok &= check("R2 inbox question tagged [REAL-SUBJECT]",
                    any("[REAL-SUBJECT]" in str(r.get("question", "")) for r in inbox_lines(h2, c2)))
        ok &= check("R2 full pipeline artifacts present (P7 synthesis)",
                    (h2 / "runs" / c2 / "p7_synthesis.json").exists())
        stop(p2)

        # ---------------- R3: consent-scope refusal (real_self declined)
        base = stub_count()["requests"]
        p3, h3, s3, c3 = run_scenario("r3", REAL_NOSCOPE, gate_allowlisted=True, want_status="halted_flagged")
        case = wait_status(s3, c3, {"halted_flagged"})
        ok &= check("R3 real case without real_self halted_flagged at P0", bool(case),
                    f"last: {case}")
        halt = [e for e in chain_events(h3, c3) if e["event"] == "gate_fail"]
        st = json.loads((h3 / "runs" / c3 / "state.json").read_text())
        gate_reason = str((((st.get("data") or {}).get("intake") or {}).get("consent_gate") or {})
                          .get("response", {}).get("reason", ""))
        scope_missing = (((st.get("data") or {}).get("intake") or {}).get("consent_gate") or {}) \
            .get("scope_check", {}).get("missing")
        ok &= check("R3 halt names real_self (gate reason or runtime scope check)",
                    "real_self" in gate_reason or scope_missing == ["real_self"],
                    f"reason={gate_reason[:150]} missing={scope_missing}")
        ok &= check("R3 FSM gate intake_complete failed (not forked, not crashed)",
                    bool(halt) and halt[0]["payload"]["gate"] == "intake_complete")
        n = stub_count()["requests"] - base
        ok &= check(f"R3 SOCKET PROBE: LLM stub received {n} requests (must be 0 - consent refuses first)", n == 0)
        stop(p3)

        # ---------------- R0: synthetic default unchanged on the same build
        p0, h0, s0, c0 = run_synthetic_case("r0")
        case = wait_status(s0, c0, {"awaiting_human", "halted_flagged"})
        ok &= check("R0 synthetic case (subject_mode absent) still reaches awaiting_human", bool(case)
                    and case["status"] == "awaiting_human", f"last: {case}")
        ok &= check("R0 synthetic inbox question still tagged [SYNTHETIC]",
                    any("[SYNTHETIC]" in str(r.get("question", "")) for r in inbox_lines(h0, c0)))
        stop(p0)
    finally:
        for p in list(PROCS):
            stop(p)
    ok &= all(r["ok"] for r in RESULTS)
    (W / "report.json").write_text(json.dumps({"ok": ok, "results": RESULTS}, indent=1))
    print(("REAL_MODE_E2E: GREEN" if ok else "REAL_MODE_E2E: RED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
