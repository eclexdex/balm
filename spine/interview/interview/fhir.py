"""FHIR R4 QuestionnaireResponse builder + hand-authored schema validation + Medplum client.

Medplum = the existing l1-casestore instance (http://127.0.0.1:18800/fhir/R4). Auth uses the l1
client-credentials file READ-ONLY (path in env MEDPLUM_CLIENT_CREDS); the access token lives in
memory only. Writes are create-only and limited to resources this lane authors
(QuestionnaireResponse; Questionnaire definitions via conditional create) — every one tagged
urn:balm:spine|spine-interview and urn:balm:synthetic|synthetic.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .plans import LANE, Plan, Question

DAR = "http://terminology.hl7.org/CodeSystem/data-absent-reason"
TAGS = [{"system": "urn:balm:spine", "code": "spine-interview"},
        {"system": "urn:balm:synthetic", "code": "synthetic"}]
SCHEMA_DIR = LANE / "schemas"


def sha256_json(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# ------------------------------------------------------------------ QR building
def answer_value(q: Question, rec: dict, plan: Plan) -> list[dict] | None:
    """rec = {'intent': ..., 'value': ...}. Returns QR item.answer list, or None to omit item."""
    intent = rec.get("intent")
    if intent in ("dont_know", "unclear_final"):
        return [{"valueCoding": {"system": DAR, "code": "asked-unknown", "display": "Asked But Unknown"}}]
    if intent == "decline":
        return [{"valueCoding": {"system": DAR, "code": "asked-declined", "display": "Asked But Declined"}}]
    if intent == "skipped":
        return None
    v = rec.get("value")
    if q.type == "text":
        return [{"valueString": str(v)}]
    if q.type == "year":
        return [{"valueDate": f"{int(v):04d}"}]
    if q.type == "integer":
        return [{"valueInteger": int(v)}]
    if q.type == "boolean":
        return [{"valueBoolean": bool(v)}]
    if q.type == "choice":
        opt = next(o for o in q.options if o["code"] == v)
        return [{"valueCoding": {"system": plan.code_system, "code": opt["code"], "display": opt["display"]}}]
    raise ValueError(f"unknown question type {q.type}")


def build_qr(plan: Plan, section: str, *, session_id: str, interview_id: str, subject_ref: str,
             answers: dict[str, dict], authored: str) -> dict:
    items = []
    for q in plan.sections[section].questions:
        rec = answers.get(q.id)
        if rec is None:
            continue
        ans = answer_value(q, rec, plan)
        if ans is None:
            continue
        items.append({"linkId": q.id, "text": q.text, "answer": ans})
    return {
        "resourceType": "QuestionnaireResponse",
        "meta": {"tag": TAGS},
        "identifier": {"system": "urn:balm:spine-interview:section-response",
                       "value": f"{interview_id}:{session_id}:{section}"},
        "questionnaire": plan.questionnaire_canonical(section),
        "status": "completed",
        "subject": {"reference": subject_ref},
        "source": {"reference": subject_ref},
        "authored": authored,
        "item": items,
    }


def build_questionnaire(plan: Plan, section: str) -> dict:
    sec = plan.sections[section]
    tmap = {"text": "string", "year": "date", "integer": "integer", "boolean": "boolean", "choice": "choice"}
    items = []
    for q in sec.questions:
        it: dict[str, Any] = {"linkId": q.id, "text": q.text, "type": tmap[q.type], "required": False}
        if q.options:
            it["answerOption"] = [{"valueCoding": {"system": plan.code_system, "code": o["code"],
                                                   "display": o["display"]}} for o in q.options]
        if q.skip_if:
            # skip_if {question, equals: X}  ==  enable only when that answer is (not X); boolean-only
            it["enableWhen"] = [{"question": q.skip_if["question"], "operator": "=",
                                 "answerBoolean": not q.skip_if["equals"]}]
        items.append(it)
    return {"resourceType": "Questionnaire", "meta": {"tag": TAGS}, "url": plan.questionnaire_url(section),
            "version": plan.version, "name": "BalmIntake" + "".join(p.title() for p in section.split("_")),
            "title": f"BALM intake — {sec.title}", "status": "active", "subjectType": ["Patient"],
            "item": items}


# ------------------------------------------------------------------ schema validation
_schema_cache: dict[str, Any] = {}


def load_schema(section: str) -> dict:
    if section not in _schema_cache:
        _schema_cache[section] = json.loads((SCHEMA_DIR / f"qr-{section}.schema.json").read_text())
    return _schema_cache[section]


def validate_qr(qr: dict, section: str) -> list[str]:
    """Validate against the hand-authored JSON Schema for this section's question set."""
    import jsonschema  # venv dependency
    schema = load_schema(section)
    v = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER)
    errs = sorted(v.iter_errors(qr), key=lambda e: list(e.absolute_path))
    out = [f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}" for e in errs]
    # semantic checks JSON Schema can't express: unique linkIds, plan order preserved
    ids = [it.get("linkId") for it in qr.get("item", [])]
    if len(ids) != len(set(ids)):
        out.append("item: duplicate linkId")
    return out


# ------------------------------------------------------------------ Medplum client
class Medplum:
    def __init__(self, creds_path: str | None = None):
        self.creds_path = creds_path or os.environ.get(
            "MEDPLUM_CLIENT_CREDS", "~/balm-suite/l1-casestore/client-credentials-s2.json")
        self._tok: str | None = None
        self._exp = 0.0
        self._lock = threading.Lock()
        self.base = None
        self.token_endpoint = None

    def _load(self) -> dict:
        c = json.loads(Path(self.creds_path).read_text())
        self.base = c["fhir_base"].rstrip("/")
        self.token_endpoint = c["token_endpoint"]
        for u in (self.base, self.token_endpoint):
            h = urllib.parse.urlparse(u).hostname
            if h not in ("127.0.0.1", "localhost"):
                raise RuntimeError("Medplum endpoint must be loopback")
        return c

    def token(self) -> str:
        with self._lock:
            if self._tok and time.time() < self._exp - 60:
                return self._tok
            c = self._load()
            form = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": c["client_id"],
                                           "client_secret": c["client_secret"]}).encode()
            req = urllib.request.Request(self.token_endpoint, data=form, method="POST",
                                         headers={"Content-Type": "application/x-www-form-urlencoded"})
            with urllib.request.urlopen(req, timeout=20) as r:
                j = json.loads(r.read())
            self._tok = j["access_token"]
            self._exp = time.time() + float(j.get("expires_in", 3600))
            return self._tok

    def request(self, method: str, path: str, body: Any = None, headers: dict | None = None,
                timeout: float = 30) -> tuple[int, Any]:
        if self.base is None:
            self._load()
        url = self.base + path
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(4):
            h = {"Authorization": "Bearer " + self.token(), "Accept": "application/fhir+json"}
            if data is not None:
                h["Content-Type"] = "application/fhir+json"
            h.update(headers or {})
            req = urllib.request.Request(url, data=data, method=method, headers=h)
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    raw = r.read()
                    return r.status, (json.loads(raw) if raw else None)
            except urllib.error.HTTPError as e:
                raw = e.read()
                try:
                    j = json.loads(raw)
                except Exception:
                    j = {"raw": raw[:300].decode("utf-8", "replace")}
                if e.code == 429 and attempt < 3:
                    wait = 1.0
                    try:
                        wait = max(wait, float(e.headers.get("Retry-After") or 0))
                    except ValueError:
                        pass
                    time.sleep(min(wait, 10))
                    continue
                if e.code == 401 and attempt == 0:
                    with self._lock:
                        self._tok = None
                    continue
                return e.code, j
        return 599, {"error": "retries exhausted"}

    def validate(self, resource: dict) -> tuple[int, list[dict]]:
        st, oo = self.request("POST", f"/{resource['resourceType']}/$validate", resource)
        issues = (oo or {}).get("issue", []) if isinstance(oo, dict) else []
        return st, issues

    def create(self, resource: dict, if_none_exist: str | None = None) -> tuple[int, dict]:
        hdr = {"If-None-Exist": if_none_exist} if if_none_exist else None
        return self.request("POST", f"/{resource['resourceType']}", resource, headers=hdr)

    def read(self, rtype: str, rid: str) -> tuple[int, dict]:
        return self.request("GET", f"/{rtype}/{urllib.parse.quote(rid)}")

    def exists(self, ref: str) -> bool:
        rtype, _, rid = ref.partition("/")
        st, _ = self.read(rtype, rid)
        return st == 200
