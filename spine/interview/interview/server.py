"""spine-interview HTTP API (stdlib ThreadingHTTPServer), 127.0.0.1:18914 only.

Auth: every route except GET /health needs `Authorization: Bearer $INTERVIEW_TOKEN` (service
token, compared in constant time). Session-scoped routes (GET /sessions/{id}, POST .../turn,
POST .../resume) also accept that session's own capability token in `X-Session-Token`
(returned once by POST /sessions; only its sha256 is stored) so a patient-facing page never
needs the shared secret.
Test-only surfaces exist ONLY when INTERVIEW_TEST_MODE=1: X-Test-Fault, X-Test-Inject-LLM, and a
mock of the :18911 status route under /_mock/runtime (used because the real runtime route is a
CORE-REQUEST and a test must never flip a real case to ready).
"""
from __future__ import annotations

import hmac
import json
import os
import re
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse
import urllib.request

_CONSENT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def consent_allows_interview(subject_ref: str) -> tuple[int, str]:
    """ERRATA-2 §3 (LEAD-INTEGRATION): withdrawal must stop data collection at the owning service,
    not only at one proxy. Needs an ACTIVE consent allowing 'interview'. -> (0 ok | 403 | 503, why)."""
    base = os.environ.get("CONSENT_BASE", "http://127.0.0.1:18910").rstrip("/")
    if urlparse(base).hostname not in ("127.0.0.1", "localhost", "::1"):
        return 503, "consent base must be loopback"
    try:
        with _CONSENT_OPENER.open(base + "/consent?" + urlencode({"subject_ref": subject_ref or ""}), timeout=5) as r:
            recs = json.loads(r.read())
    except Exception as e:  # noqa: BLE001 - fail closed on any custody read failure
        return 503, f"consent custody unavailable ({type(e).__name__}); nothing recorded"
    ok = isinstance(recs, list) and any(isinstance(x, dict) and x.get("status") == "active"
                                         and "interview" in (x.get("allowed") or []) for x in recs)
    return (0, "ok") if ok else (403, "consent_required: no active consent allowing 'interview' "
                                       "(withdrawn or never given); nothing recorded")

from .chain import EzraChain, utc_now
from .engine import ApiError, Engine
from .plans import LANE
from .store import Transcript, append_jsonl

VERSION = "1.0.0"
HOST = "127.0.0.1"
PORT = 18914
MAX_BODY = 64 * 1024
PAGE = (Path(__file__).resolve().parent / "static" / "interview.html").read_bytes()


def _env_path(name: str, default: Path) -> Path:
    return Path(os.environ.get(name) or default)


class MockRuntime:
    """Test-mode stand-in for the :18911 case API surface this lane needs."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()

    def _load(self) -> dict:
        return json.loads(self.path.read_text()) if self.path.exists() else {"cases": {}, "calls": []}

    def _save(self, d: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(d, indent=2, sort_keys=True))

    def handle(self, method: str, path: str, query: dict, body: dict | None, auth_ok: bool) -> tuple[int, dict]:
        with self.lock:
            d = self._load()
            d["calls"].append({"ts": utc_now(), "method": method, "path": path, "auth_ok": auth_ok})
            try:
                if method == "POST" and path == "/cases":
                    # mirrors LEAD-RUNTIME's implemented upsert: existing case_id = forward-only
                    # intake progression (intake -> consent_pending -> ready); bearer required
                    if not auth_ok:
                        return 401, {"error": "unauthorized"}
                    b = body or {}
                    order = {"intake": 0, "consent_pending": 1, "ready": 2}
                    c = d["cases"].get(b.get("case_id"))
                    if c is None:
                        d["cases"][b["case_id"]] = b
                        return 201, b
                    new = b.get("status", c["status"])
                    if c["status"] not in order or new not in order or order[new] < order[c["status"]]:
                        return 409, {"error": f"status {c['status']} -> {new} not allowed"}
                    if b.get("patient_ref") not in (None, c["patient_ref"]):
                        return 409, {"error": "patient_ref is immutable"}
                    for k in ("consent_id", "interview_id", "questionnaire_response_refs"):
                        if b.get(k) is not None:
                            c[k] = b[k]
                    c["status"], c["updated_ts"] = new, utc_now()
                    return 200, c
                if method == "GET" and path == "/cases":
                    st = (query.get("status") or [None])[0]
                    return 200, {"cases": [c for c in d["cases"].values() if st is None or c.get("status") == st]}
                m = re.fullmatch(r"/cases/([^/]+)(/status)?", path)
                if m and method == "GET" and not m.group(2):
                    c = d["cases"].get(m.group(1))
                    return (200, c) if c else (404, {"error": "case_not_found"})
                if m and method == "POST" and m.group(2):
                    if not auth_ok:
                        return 401, {"error": "unauthorized"}
                    c = d["cases"].get(m.group(1))
                    if not c:
                        return 404, {"error": "case_not_found"}
                    b = body or {}
                    c.update({"status": b.get("status"), "interview_id": b.get("interview_id"),
                              "questionnaire_response_refs": b.get("questionnaire_response_refs", []),
                              "updated_ts": utc_now()})
                    return 200, c
                return 404, {"error": "mock_route_not_found"}
            finally:
                self._save(d)


class App:
    def __init__(self):
        self.test_mode = os.environ.get("INTERVIEW_TEST_MODE") == "1"
        self.state_dir = _env_path("INTERVIEW_STATE_DIR", LANE / "state")
        self.chain_path = _env_path("INTERVIEW_CHAIN", LANE / "chain" / "chain.jsonl")
        self.logs_dir = _env_path("INTERVIEW_LOGS_DIR", LANE / "logs")
        self.engine = Engine(self.state_dir, self.chain_path, self.logs_dir, test_mode=self.test_mode)
        self.mock = MockRuntime(self.state_dir / "mock-runtime.json") if self.test_mode else None
        self.started = utc_now()

    def service_token_ok(self, header: str | None) -> bool:
        tok = os.environ.get("INTERVIEW_TOKEN", "")
        if not tok or not header or not header.startswith("Bearer "):
            return False
        return hmac.compare_digest(header[7:].encode(), tok.encode())


APP: App | None = None


class Handler(BaseHTTPRequestHandler):
    server_version = "spine-interview/" + VERSION
    sys_version = ""

    def log_message(self, fmt, *args):  # route + status only, never bodies (PHI stays out of logs)
        pass

    def _send(self, status: int, obj, ctype: str = "application/json", headers: dict | None = None) -> None:
        body = obj if isinstance(obj, (bytes, bytearray)) else json.dumps(obj, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)
        append_jsonl(APP.logs_dir / "access.jsonl", {"ts": utc_now(), "m": self.command,
                                                     "path": urlparse(self.path).path, "status": status,
                                                     "ms": round((time.time() - self._t0) * 1000, 1)})

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ApiError(413, "body too large")
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        try:
            v = json.loads(raw)
        except Exception:
            raise ApiError(400, "invalid JSON body")
        if not isinstance(v, dict):
            raise ApiError(400, "JSON body must be an object")
        return v

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _authorize(self, sid: str | None) -> None:
        if APP.service_token_ok(self.headers.get("Authorization")):
            return
        st = self.headers.get("X-Session-Token")
        if sid and st and APP.engine.check_session_token(sid, st):
            return
        raise ApiError(401, "unauthorized")

    def _consent_gate(self, subject_ref: str | None) -> None:
        if os.environ.get("INTERVIEW_CONSENT_CHECK", "0" if APP.test_mode else "1") != "1":
            return
        code, why = consent_allows_interview(subject_ref or "")
        if code:
            raise ApiError(code, why)

    def _dispatch(self, method: str) -> None:
        self._t0 = time.time()
        u = urlparse(self.path)
        path = u.path.rstrip("/") or "/"
        q = parse_qs(u.query)
        try:
            if path == "/health" and method == "GET":
                e = APP.engine
                return self._send(200, {"ok": True, "service": "spine-interview", "version": VERSION,
                                        "plan_version": e.plan.version, "prompt_version": e.prompts.version,
                                        "model": e.gate.model, "test_mode": APP.test_mode,
                                        "sessions": len(e.sessions), "started": APP.started})
            if re.fullmatch(r"/i/IVS-\d{8}-[0-9a-f]{6}", path) and method == "GET":
                # patient-facing page: static, no data inside; it talks to the API with the session
                # capability token taken from the URL fragment (never sent to the server in the URL)
                return self._send(200, PAGE, "text/html; charset=utf-8", {
                    "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; "
                                               "style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; "
                                               "form-action 'none'; frame-ancestors 'none'",
                    "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"})
            if path.startswith("/_mock/runtime"):
                if not APP.test_mode:
                    raise ApiError(404, "not_found")
                rt = os.environ.get("RUNTIME_TOKEN", "")
                h = self.headers.get("Authorization") or ""
                auth_ok = bool(rt) and h.startswith("Bearer ") and hmac.compare_digest(h[7:].encode(), rt.encode())
                body = self._body() if method == "POST" else None
                st, obj = APP.mock.handle(method, path[len("/_mock/runtime"):] or "/", q, body, auth_ok)
                return self._send(st, obj)
            m = re.fullmatch(r"/sessions/([A-Za-z0-9\-]+)(?:/(turn|resume|complete|transcript|extract))?", path)
            sid = m.group(1) if m else None
            action = m.group(2) if m else None
            if path == "/sessions" and method == "POST":
                self._authorize(None)
                b = self._body()
                self._consent_gate(b.get("subject_ref"))
                st, r = APP.engine.create_session(b.get("subject_ref"), b.get("section"), b.get("case_id"))
                return self._send(st, r)
            if m and action is None and method == "GET":
                self._authorize(sid)
                return self._send(200, APP.engine.summary(sid))
            if m and action == "turn" and method == "POST":
                self._authorize(sid)
                self._consent_gate(APP.engine.summary(sid).get("subject_ref"))
                b = self._body()
                inject = fault = None
                if APP.test_mode:
                    fault = self.headers.get("X-Test-Fault")
                    raw_inj = self.headers.get("X-Test-Inject-LLM")
                    if raw_inj:
                        inject = json.loads(raw_inj)
                return self._send(200, APP.engine.turn(sid, b.get("answer"), inject=inject, fault=fault))
            if m and action == "resume" and method == "POST":
                self._authorize(sid)
                self._consent_gate(APP.engine.summary(sid).get("subject_ref"))
                return self._send(200, APP.engine.resume(sid))
            if m and action == "complete" and method == "POST":
                self._authorize(None)   # service token only: completion fires the runtime hook
                b = self._body()
                return self._send(200, APP.engine.complete(sid, b.get("case_id")))
            if m and action == "transcript" and method == "GET":
                self._authorize(None)
                s = APP.engine.get(sid)
                return self._send(200, s.transcript.path.read_bytes(), "application/x-ndjson")
            if m and action == "extract" and method == "GET":
                self._authorize(None)
                APP.engine.get(sid)
                p = APP.engine._sdir(sid) / "extract.json"
                return self._send(200, json.loads(p.read_text()) if p.exists() else {})
            if path == "/flags" and method == "GET":
                self._authorize(None)
                return self._send(200, {"flags": APP.engine.flags()})
            if path == "/chain/verify" and method == "GET":
                self._authorize(None)
                ok, n, reason = EzraChain.verify_chain(APP.chain_path)
                tr = {sid_: Transcript.verify(s.transcript.path)[0] for sid_, s in APP.engine.sessions.items()}
                return self._send(200, {"ok": ok, "n": n, "reason": reason,
                                        "head": EzraChain.chain_head(APP.chain_path),
                                        "transcripts_ok": all(tr.values()), "n_transcripts": len(tr)})
            if path == "/usage" and method == "GET":
                self._authorize(None)
                return self._send(200, usage_summary(APP.logs_dir / "gate-usage.jsonl",
                                                     (q.get("session_id") or [None])[0]))
            raise ApiError(404 if method in ("GET", "POST") else 405, "not_found")
        except ApiError as e:
            return self._send(e.status, dict({"error": e.error}, **e.extra))
        except Exception as e:
            append_jsonl(APP.logs_dir / "errors.jsonl", {"ts": utc_now(), "path": path, "error": type(e).__name__,
                                                         "trace": traceback.format_exc()[-1500:]})
            return self._send(500, {"error": "internal", "type": type(e).__name__})


def usage_summary(path: Path, session_id: str | None = None) -> dict:
    calls = ok = pt = ct = tt = 0
    models, served_private, fallbacks = set(), set(), set()
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                u = json.loads(line)
            except Exception:
                continue
            if session_id and u.get("session_id") != session_id:
                continue
            calls += 1
            if u.get("ok"):
                ok += 1
                pt += u.get("prompt_tokens") or 0
                ct += u.get("completion_tokens") or 0
                tt += u.get("total_tokens") or 0
                models.add(f"{u.get('litellm_model_group')}->{u.get('litellm_model_id')}")
                served_private.add(u.get("served_by_private_host"))
                fallbacks.add(u.get("attempted_fallbacks"))
    return {"calls": calls, "ok": ok, "prompt_tokens": pt, "completion_tokens": ct, "total_tokens": tt,
            "models": sorted(models), "served_by_private_host": sorted(str(x) for x in served_private),
            "attempted_fallbacks": sorted(str(x) for x in fallbacks)}


def main() -> int:
    global APP
    if not os.environ.get("INTERVIEW_TOKEN"):
        print("INTERVIEW_TOKEN not set (source SPINE-CREDS.env)", file=sys.stderr)
        return 2
    port = int(os.environ.get("INTERVIEW_PORT", PORT))
    if port != PORT:
        print(f"refusing port {port}: frozen contract port is {PORT}", file=sys.stderr)
        return 2
    APP = App()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    print(json.dumps({"ts": utc_now(), "event": "listening", "host": HOST, "port": PORT,
                      "test_mode": APP.test_mode, "state_dir": str(APP.state_dir),
                      "sessions_replayed": len(APP.engine.sessions)}), flush=True)
    try:
        srv.serve_forever(poll_interval=0.5)
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
