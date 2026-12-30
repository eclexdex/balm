"""Case store: one JSON per case at <home>/cases/<case_id>.json, the frozen contract keys PLUS
the ANKLE-GATE round-4 optional key subject_mode (absent = synthetic; materialized on save).

CONTRACT-SPINE Case (canonical):
  {"case_id":"BS-<yyyymmdd>-<4hex>", "created_ts", "status":"intake|consent_pending|ready|running|
   awaiting_human|halted_flagged|resolved|revoked", "patient_ref":"Patient/<id>", "consent_id":str|null,
   "interview_id":str|null, "questionnaire_response_refs":[], "observation_refs":[], "document_refs":[],
   "phase":str|null, "fsm_chain_head":sha256hex|null, "updated_ts"}   [+ optional "subject_mode"]

Every write is transactional: write temp file in the same dir -> fsync -> os.replace -> fsync dir.
Runner inputs that the contract Case has no field for (variants to analyse, synthetic QC metrics,
literature query) live in a lane-local sidecar <home>/runs/<case_id>/bundle.json (see receipt
CORE-REQUEST) so the canonical case JSON never grows non-contract keys.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Iterable, Optional

STATUSES = ("intake", "consent_pending", "ready", "running", "awaiting_human",
            "halted_flagged", "resolved", "revoked")
CASE_KEYS = ("case_id", "created_ts", "status", "patient_ref", "consent_id", "interview_id",
             "questionnaire_response_refs", "observation_refs", "document_refs", "phase",
             "fsm_chain_head", "updated_ts", "subject_mode")
# ANKLE-GATE round 4: optional 13th key. Absent = synthetic (every legacy case and fixture).
# Materialized as "synthetic" on first save; explicit on every case this round creates.
SUBJECT_MODES = ("synthetic", "real")
OPTIONAL_KEYS = ("subject_mode",)
CREATE_STATUSES = ("intake", "consent_pending", "ready")   # what a client may POST
PRE_RUN_ORDER = {"intake": 0, "consent_pending": 1, "ready": 2}

RE_CASE_ID = re.compile(r"^BS-\d{8}-[0-9a-f]{4}$")
RE_CONSENT_ID = re.compile(r"^CN-\d{8}-[0-9a-f]{4}$")
RE_PATIENT = re.compile(r"^Patient/[A-Za-z0-9\-.]{1,64}$")
RE_FHIR_REF = re.compile(r"^[A-Z][A-Za-z]+/[A-Za-z0-9\-.]{1,64}$")
RE_HEX64 = re.compile(r"^[0-9a-f]{64}$")
# ERRATA-2 §2 canonical subject identity: Patient/<Medplum-assigned logical id (lowercase UUID)>.
# The SYN- marker lives in Patient.identifier (door: urn:balm:synthetic-subject) and is attested
# by the provisioner (bundle.subject_synthetic_id). Patient/SYN-* stays valid for legacy fixtures
# that never exist in Medplum (e.g. Patient/SYN-RUNTIME-SMOKE-0001).
RE_MEDPLUM_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def synthetic_patient_id(pid: str) -> bool:
    return pid.startswith("SYN-") or bool(RE_MEDPLUM_UUID.match(pid))


def subject_mode(case: dict) -> str:
    """ANKLE-GATE: absent = synthetic. Never trust a missing key to mean anything else."""
    sm = (case or {}).get("subject_mode") or "synthetic"
    return sm if sm in SUBJECT_MODES else "synthetic"

RE_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z$")
REF_TYPES = {"questionnaire_response_refs": ("QuestionnaireResponse",),
             "observation_refs": ("Observation",),
             "document_refs": ("DocumentReference", "Binary", "Media")}


class CaseError(ValueError):
    pass


def now_iso() -> str:
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".%03dZ" % int((t % 1) * 1000)


def validate_case(c: dict, require_syn: bool = True) -> list[str]:
    errs: list[str] = []
    if not isinstance(c, dict):
        return ["case is not an object"]
    keys = set(c.keys())
    # ANKLE-GATE2 fix (dead-seat bug, proven by execution before this line existed: every case
    # carrying subject_mode failed with "unknown case keys ['subject_mode']"): the optional 13th
    # key is legal; only keys outside CASE_KEYS + OPTIONAL_KEYS are unknown.
    if not keys <= set(CASE_KEYS) | set(OPTIONAL_KEYS):
        extra = sorted(keys - (set(CASE_KEYS) | set(OPTIONAL_KEYS)))
        errs.append(f"unknown case keys {extra}")
    missing = sorted(set(CASE_KEYS) - set(OPTIONAL_KEYS) - keys)
    if missing:
        errs.append(f"missing case keys {missing}")
    sm = c.get("subject_mode", "synthetic")
    if sm not in SUBJECT_MODES:
        errs.append(f"subject_mode must be one of {SUBJECT_MODES} (absent = synthetic)")
    g = c.get
    if not (isinstance(g("case_id"), str) and RE_CASE_ID.match(g("case_id"))):
        errs.append("case_id must match BS-<yyyymmdd>-<4hex>")
    for k in ("created_ts", "updated_ts"):
        if not (isinstance(g(k), str) and RE_TS.match(g(k))):
            errs.append(f"{k} must be iso8601 UTC (…Z)")
    if g("status") not in STATUSES:
        errs.append(f"status must be one of {STATUSES}")
    pr = g("patient_ref")
    if not (isinstance(pr, str) and RE_PATIENT.match(pr)):
        errs.append("patient_ref must be Patient/<id>")
    elif sm == "real":
        # ANKLE-GATE: a real case's identity is the Medplum Patient UUID (ERRATA-2 §2). A SYN-*
        # ref on a real case is a mislabel and must never pass.
        pid = pr.split("/", 1)[1]
        if pid.startswith("SYN-") or not RE_MEDPLUM_UUID.match(pid):
            errs.append("subject_mode=real requires patient_ref = Patient/<Medplum UUID> "
                        "(SYN-* refs are synthetic fixtures)")
    elif require_syn and not synthetic_patient_id(pr.split("/", 1)[1]):
        errs.append("patient_ref id must be SYN-* (fixture) or the Medplum UUID of a SYN-registered "
                    "subject (rail 1, ERRATA-2 §2)")
    cid = g("consent_id")
    if cid is not None and not (isinstance(cid, str) and RE_CONSENT_ID.match(cid)):
        errs.append("consent_id must be null or CN-<yyyymmdd>-<4hex>")
    iid = g("interview_id")
    if iid is not None and not (isinstance(iid, str) and 0 < len(iid) <= 128):
        errs.append("interview_id must be null or a non-empty string")
    for k, types in REF_TYPES.items():
        v = g(k)
        if not isinstance(v, list):
            errs.append(f"{k} must be a list")
            continue
        for r in v:
            if not (isinstance(r, str) and RE_FHIR_REF.match(r)):
                errs.append(f"{k}: bad FHIR ref {r!r}")
            elif r.split("/", 1)[0] not in types:
                errs.append(f"{k}: ref type of {r!r} not in {types}")
    ph = g("phase")
    if ph is not None and not isinstance(ph, str):
        errs.append("phase must be str|null")
    hd = g("fsm_chain_head")
    if hd is not None and not (isinstance(hd, str) and RE_HEX64.match(hd)):
        errs.append("fsm_chain_head must be sha256hex|null")
    return errs


class CaseStore:
    def __init__(self, cases_dir: Path, require_syn: bool = True):
        self.dir = Path(cases_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.require_syn = require_syn
        self.lock = threading.RLock()

    def path(self, case_id: str) -> Path:
        if not RE_CASE_ID.match(case_id or ""):
            raise CaseError("bad case_id")
        return self.dir / f"{case_id}.json"

    def new_id(self) -> str:
        day = time.strftime("%Y%m%d", time.gmtime())
        for _ in range(64):
            cid = f"BS-{day}-{secrets.token_hex(2)}"
            if not self.path(cid).exists():
                return cid
        raise CaseError("case_id space exhausted for today")

    def exists(self, case_id: str) -> bool:
        return self.path(case_id).exists()

    def load(self, case_id: str) -> Optional[dict]:
        p = self.path(case_id)
        if not p.exists():
            return None
        return json.loads(p.read_text(encoding="utf-8"))

    def save(self, case: dict) -> dict:
        errs = validate_case(case, self.require_syn)
        if errs:
            raise CaseError("; ".join(errs))
        p = self.path(case["case_id"])
        tmp = p.with_name(f".{p.name}.tmp-{os.getpid()}-{secrets.token_hex(4)}")
        # ANKLE-GATE2 fix: persist the optional 13th key too, materialized as "synthetic" when
        # absent (absent = synthetic, per BRIEF-ANKLE-GATE). Iterating CASE_KEYS alone silently
        # DROPPED subject_mode on every save, which would flip a real case back to synthetic
        # semantics on the engine's first status write.
        out = {k: (case.get(k, "synthetic") if k == "subject_mode" else case[k])
               for k in CASE_KEYS + OPTIONAL_KEYS}
        data = json.dumps(out, indent=2) + "\n"
        with self.lock:
            with tmp.open("w", encoding="utf-8") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
            dfd = os.open(str(self.dir), os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        return out

    def update(self, case_id: str, **fields) -> dict:
        with self.lock:
            c = self.load(case_id)
            if c is None:
                raise CaseError(f"no such case {case_id}")
            for k, v in fields.items():
                if k not in CASE_KEYS or k in ("case_id", "created_ts"):
                    raise CaseError(f"field {k} is not updatable")
                c[k] = v
            c["updated_ts"] = now_iso()
            return self.save(c)

    def all(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("BS-*.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return out

    def by_status(self, statuses: Iterable[str]) -> list[dict]:
        want = set(statuses)
        return [c for c in self.all() if c.get("status") in want]

    def counts(self) -> dict:
        out = {s: 0 for s in STATUSES}
        for c in self.all():
            if c.get("status") in out:
                out[c["status"]] += 1
        return out

    def stray_tmp_files(self) -> list[str]:
        return [p.name for p in self.dir.glob(".*.tmp-*")]


def build_new_case(body: dict, case_id: str, require_syn: bool = True) -> dict:
    """Client-supplied fields -> canonical case (server owns ts/phase/fsm_chain_head)."""
    allowed = {"case_id", "status", "patient_ref", "consent_id", "interview_id",
               "questionnaire_response_refs", "observation_refs", "document_refs", "subject_mode"}
    unknown = set(body) - allowed - {"bundle"}
    if unknown:
        raise CaseError(f"unknown fields {sorted(unknown)} (server-owned or non-contract)")
    status = body.get("status", "ready")
    if status not in CREATE_STATUSES:
        raise CaseError(f"clients may only create cases in {CREATE_STATUSES}")
    sm = body.get("subject_mode", "synthetic")
    if sm not in SUBJECT_MODES:
        raise CaseError(f"subject_mode must be one of {SUBJECT_MODES} (absent = synthetic)")
    ts = now_iso()
    case = {
        "case_id": case_id, "created_ts": ts, "status": status,
        "patient_ref": body.get("patient_ref"), "consent_id": body.get("consent_id"),
        "interview_id": body.get("interview_id"),
        "questionnaire_response_refs": list(body.get("questionnaire_response_refs") or []),
        "observation_refs": list(body.get("observation_refs") or []),
        "document_refs": list(body.get("document_refs") or []),
        "phase": None, "fsm_chain_head": None, "updated_ts": ts,
        "subject_mode": sm,
    }
    errs = validate_case(case, require_syn)
    if errs:
        raise CaseError("; ".join(errs))
    return case


def advance_existing(existing: dict, body: dict, require_syn: bool = True) -> dict:
    """POST of an existing case_id = forward-only intake progression (intake->consent_pending->ready)
    while the runner has not claimed it. Anything else is a 409."""
    if existing["status"] not in PRE_RUN_ORDER:
        raise CaseError(f"409: case {existing['case_id']} is {existing['status']}; not editable")
    new_status = body.get("status", existing["status"])
    if new_status not in PRE_RUN_ORDER:
        raise CaseError(f"409: status {new_status} not settable by clients")
    if PRE_RUN_ORDER[new_status] < PRE_RUN_ORDER[existing["status"]]:
        raise CaseError(f"409: status may only move forward ({existing['status']} -> {new_status})")
    if body.get("patient_ref") not in (None, existing["patient_ref"]):
        raise CaseError("409: patient_ref is immutable")
    new_sm = body.get("subject_mode", existing.get("subject_mode", "synthetic"))
    if new_sm not in SUBJECT_MODES:
        raise CaseError(f"subject_mode must be one of {SUBJECT_MODES} (absent = synthetic)")
    if new_sm != existing.get("subject_mode", "synthetic"):
        raise CaseError("409: subject_mode is immutable")
    c = dict(existing)
    c["subject_mode"] = new_sm
    for k in ("consent_id", "interview_id", "questionnaire_response_refs", "observation_refs",
              "document_refs"):
        if k in body and body[k] is not None:
            c[k] = list(body[k]) if k.endswith("_refs") else body[k]
    c["status"] = new_status
    c["updated_ts"] = now_iso()
    errs = validate_case(c, require_syn)
    if errs:
        raise CaseError("; ".join(errs))
    return c
