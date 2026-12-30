"""Runtime hook: on interview completion, set the case status -> ready via the :18911 API.

Frozen contract defines the Case schema and LEAD-RUNTIME's brief defines POST /cases,
GET /cases/{id}, GET /cases (state filter), bearer RUNTIME_TOKEN on mutations. Neither defines a
status-mutation route. LEAD-RUNTIME's implementation (read-only inspection, 2026-11-03
runtime/casestore.py advance_existing) makes POST /cases with an EXISTING case_id a forward-only
intake progression (intake -> consent_pending -> ready). This hook therefore:
  - resolves case_id (given, or GET /cases?status=... filtered by exact patient_ref),
  - POSTs {"case_id", "status":"ready", "interview_id", "questionnaire_response_refs", "patient_ref"}
    to RUNTIME_STATUS_PATH (default "/cases", the implemented upsert; a "{case_id}" template
    such as "/cases/{case_id}/status" also works) — filed as CORE-REQUEST to freeze it,
  - records every attempt in an append-only outbox (logs/runtime-hook-outbox.jsonl),
  - never pretends: result.ok is True only on a 2xx from the runtime.
Base URL must be loopback.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .chain import utc_now
from .store import append_jsonl


class RuntimeHook:
    def __init__(self, outbox: Path):
        self.base = os.environ.get("RUNTIME_BASE", "http://127.0.0.1:18911").rstrip("/")
        host = urllib.parse.urlparse(self.base).hostname
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise RuntimeError("RUNTIME_BASE must be loopback")
        self.mode = os.environ.get("INTERVIEW_RUNTIME_HOOK", "live")  # live | off
        self.status_path = os.environ.get("RUNTIME_STATUS_PATH", "/cases")
        self.status_method = os.environ.get("RUNTIME_STATUS_METHOD", "POST")
        self.outbox = outbox

    def _req(self, method: str, path: str, body: Any = None, auth: bool = False,
             timeout: float = 10) -> tuple[int, Any]:
        h = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        if auth:
            tok = os.environ.get("RUNTIME_TOKEN", "")
            if tok:
                h["Authorization"] = "Bearer " + tok
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                try:
                    return r.status, json.loads(raw) if raw else None
                except Exception:
                    return r.status, {"raw": raw[:200].decode("utf-8", "replace")}
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except Exception:
                return e.code, {"raw": raw[:200].decode("utf-8", "replace")}
        except Exception as e:
            return -1, {"error": f"{type(e).__name__}: {e}"}

    @staticmethod
    def _as_list(body: Any) -> list:
        if isinstance(body, list):
            return body
        if isinstance(body, dict):
            for k in ("cases", "items", "data", "results"):
                if isinstance(body.get(k), list):
                    return body[k]
        return []

    def resolve_case(self, subject_ref: str) -> tuple[str | None, dict]:
        """Find exactly one pre-ready case for this patient. Fail closed on 0 or >1."""
        found = []
        probes = []
        for status in ("intake", "consent_pending"):
            st, body = self._req("GET", "/cases?" + urllib.parse.urlencode({"status": status}))
            probes.append({"status_filter": status, "http": st})
            if st == 200:
                for c in self._as_list(body):
                    if isinstance(c, dict) and c.get("patient_ref") == subject_ref and c.get("status") == status:
                        found.append(c.get("case_id"))
        found = sorted(set(x for x in found if x))
        info = {"probes": probes, "matches": len(found)}
        return (found[0] if len(found) == 1 else None), info

    def set_ready(self, *, case_id: str | None, subject_ref: str, interview_id: str,
                  session_id: str, qr_refs: list[str], sections_completed: list[str],
                  sections_remaining: list[str]) -> dict:
        result: dict[str, Any] = {"ts": utc_now(), "mode": self.mode, "case_id": case_id,
                                  "interview_id": interview_id, "session_id": session_id}
        if self.mode == "off":
            result.update({"attempted": False, "ok": False, "reason": "INTERVIEW_RUNTIME_HOOK=off"})
            append_jsonl(self.outbox, result)
            return result
        if not case_id:
            case_id, info = self.resolve_case(subject_ref)
            result["resolve"] = info
            result["case_id"] = case_id
            if not case_id:
                result.update({"attempted": False, "ok": False,
                               "reason": "case_id not given and not uniquely resolvable via GET /cases"})
                append_jsonl(self.outbox, result)
                return result
        path = self.status_path.format(case_id=urllib.parse.quote(case_id))
        body = {"case_id": case_id, "status": "ready", "patient_ref": subject_ref, "interview_id": interview_id,
                "questionnaire_response_refs": qr_refs}
        result["sections_completed"], result["sections_remaining"] = sections_completed, sections_remaining
        st, resp = self._req(self.status_method, path, body, auth=True)
        result.update({"attempted": True, "method": self.status_method, "path": path, "http_status": st,
                       "ok": 200 <= st < 300,
                       "response_status": resp.get("status") if isinstance(resp, dict) else None})
        if not result["ok"]:
            result["error"] = (resp or {}).get("error") if isinstance(resp, dict) else str(resp)[:200]
        append_jsonl(self.outbox, result)
        return result

    def probe(self) -> dict:
        st, body = self._req("GET", "/status", timeout=4)
        return {"base": self.base, "http": st, "up": st == 200}
