"""Fleet-local LLM gate client (the ONLY model path for patient-facing runtime).

Rails enforced in code, not just config:
  - base URL host must be loopback (127.0.0.1 / localhost / ::1) -> the LiteLLM gate on the-runtime-host.
    Anything else (a cloud API, a LAN host) raises GateRefused before a socket is opened.
  - model must be in ALLOWED_MODELS (fleet-local aliases from the frozen contract).
  - bearer comes from env GATE_API_KEY (value never logged).
  - one call at a time process-wide (board: gate concurrency cap, leads serialize).
Every call appends a usage line to logs/gate-usage.jsonl: tokens, latency, the LiteLLM
model-id / model-group / served-by host / fallback count headers. Prompt and reply text are NOT
written to the usage log (PHI minimisation); the transcript holds the person's words.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .chain import utc_now
from .store import append_jsonl

ALLOWED_MODELS = {"chat-model", "reasoning-model"}
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_GATE_LOCK = threading.Lock()


class GateRefused(RuntimeError):
    pass


class GateError(RuntimeError):
    pass


def assert_local_base(base: str) -> None:
    host = (urlparse(base).hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        raise GateRefused(f"gate base host {host!r} is not loopback; PHI must stay on the fleet-local gate")


def _private_host(url: str) -> bool | None:
    host = urlparse(url).hostname if url else None
    if not host:
        return None
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return host in LOOPBACK_HOSTS


class Gate:
    def __init__(self, base: str | None = None, model: str | None = None,
                 usage_log: Path | None = None, timeout_s: float = 90.0):
        self.base = (base or os.environ.get("GATE_BASE", "http://127.0.0.1:4000/v1")).rstrip("/")
        assert_local_base(self.base)
        self.model = model or os.environ.get("INTERVIEW_MODEL", "chat-model")
        if self.model not in ALLOWED_MODELS:
            raise GateRefused(f"model {self.model!r} not in fleet-local allowlist")
        self.usage_log = usage_log
        self.timeout_s = timeout_s

    def _key(self) -> str:
        k = os.environ.get("GATE_API_KEY", "")
        if not k:
            raise GateError("GATE_API_KEY not set in environment")
        return k

    def chat(self, messages: list[dict], *, purpose: str, session_id: str | None = None,
             max_tokens: int = 600, temperature: float = 0.0, json_mode: bool = True) -> tuple[str, dict]:
        body: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": temperature,
                                "max_tokens": max_tokens, "reasoning_effort": "low"}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = json.dumps(body).encode()
        url = self.base + "/chat/completions"
        assert_local_base(url)
        last_err = None
        for attempt in (1, 2):
            req = urllib.request.Request(url, data=data, method="POST", headers={
                "Content-Type": "application/json", "Authorization": "Bearer " + self._key()})
            t0 = time.time()
            status, hdrs, raw = -1, {}, b""
            with _GATE_LOCK:
                try:
                    with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                        status, hdrs, raw = resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
                except urllib.error.HTTPError as e:
                    status, hdrs, raw = e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()
                except Exception as e:  # timeout / connection refused
                    last_err = f"{type(e).__name__}: {e}"
            latency_ms = round((time.time() - t0) * 1000, 1)
            meta: dict[str, Any] = {
                "ts": utc_now(), "purpose": purpose, "session_id": session_id, "attempt": attempt,
                "model_requested": self.model, "http_status": status, "latency_ms": latency_ms,
                "litellm_call_id": hdrs.get("x-litellm-call-id"),
                "litellm_model_id": hdrs.get("x-litellm-model-id"),
                "litellm_model_group": hdrs.get("x-litellm-model-group"),
                "served_by_private_host": _private_host(hdrs.get("x-litellm-model-api-base", "")),
                "attempted_fallbacks": hdrs.get("x-litellm-attempted-fallbacks"),
                "cache_hit": hdrs.get("x-litellm-cache-hit"),
            }
            content = ""
            if status == 200:
                try:
                    j = json.loads(raw)
                    msg = j["choices"][0]["message"]
                    content = (msg.get("content") or "").strip()
                    if not content:  # thinking models: read content-or-reasoning_content (contract)
                        content = (msg.get("reasoning_content") or "").strip()
                    u = j.get("usage") or {}
                    meta.update({
                        "response_model": j.get("model"),
                        "prompt_tokens": u.get("prompt_tokens"),
                        "completion_tokens": u.get("completion_tokens"),
                        "reasoning_tokens": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                        "total_tokens": u.get("total_tokens"),
                        "finish_reason": j["choices"][0].get("finish_reason"),
                        "ok": True,
                    })
                except Exception as e:
                    meta.update({"ok": False, "error": f"bad response: {type(e).__name__}"})
            else:
                meta.update({"ok": False, "error": last_err or f"http {status}: {raw[:160].decode('utf-8', 'replace')}"})
            if self.usage_log:
                append_jsonl(self.usage_log, meta)
            if meta.get("ok"):
                return content, meta
            last_err = meta.get("error")
            if status in (400, 401, 403, 404, 422):
                break
            time.sleep(1.0)
        raise GateError(last_err or "gate call failed")


_JSON_OBJ = re.compile(r"\{.*\}", re.S)


def parse_json_object(text: str) -> dict | None:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?", "", t).rstrip("`").strip()
    try:
        v = json.loads(t)
        return v if isinstance(v, dict) else None
    except Exception:
        pass
    m = _JSON_OBJ.search(t)
    if m:
        try:
            v = json.loads(m.group(0))
            return v if isinstance(v, dict) else None
        except Exception:
            return None
    return None
