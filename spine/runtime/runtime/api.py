"""spine-runtime API (FastAPI) — 127.0.0.1:18911 in production (UDS in tests).

Routes (from the LEAD-RUNTIME brief):
  POST /cases            bearer $RUNTIME_TOKEN. Create (status intake|consent_pending|ready; default
                         ready) or forward-advance a not-yet-claimed case. Optional "bundle" =
                         runner inputs stored as lane sidecar runs/<id>/bundle.json (NOT in the case).
  GET  /cases/{case_id}  canonical contract Case JSON
  GET  /cases?state=..   list (also accepts ?status=)
  GET  /status           queue depth, running, awaiting_human (+ all counts, daemon, chain)
  GET  /healthz
Mutations need the bearer; reads are open on loopback. RUNTIME_TOKEN missing -> refuse to start.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from .casestore import (RE_MEDPLUM_UUID, STATUSES, CaseError, CaseStore, advance_existing, build_new_case)
from .chainlog import LaneChain
from .daemon import Daemon
from .engine import RUNNER_VERSION, Engine
from .settings import Settings
from .workers import validate_bundle, write_json

S = Settings.from_env()
S.ensure_dirs()
STORE = CaseStore(S.cases_dir, require_syn=S.require_syn)
CHAIN = LaneChain(S.chain_path)
ENGINE = Engine(S, STORE, CHAIN)
DAEMON: Optional[Daemon] = None


def _token() -> str:
    t = os.environ.get("RUNTIME_TOKEN", "")
    if not t:
        raise RuntimeError("RUNTIME_TOKEN not set (source SPINE-CREDS.env via run.sh); refusing to start")
    return t


@asynccontextmanager
async def lifespan(app: FastAPI):
    global DAEMON
    _token()
    if S.daemon:
        DAEMON = Daemon(ENGINE, poll_s=S.poll_s)
        DAEMON.start()
    yield
    if DAEMON:
        DAEMON.stop()
        DAEMON.join(timeout=5)


app = FastAPI(title="BALM spine-runtime", version=RUNNER_VERSION, lifespan=lifespan)


def _auth(authorization: Optional[str]) -> None:
    want = _token()
    got = (authorization or "")
    if not got.startswith("Bearer ") or not hmac.compare_digest(got[7:].encode(), want.encode()):
        raise HTTPException(status_code=401, detail="bearer RUNTIME_TOKEN required")


@app.post("/cases", status_code=201)
async def post_case(request: Request, authorization: Optional[str] = Header(default=None)):
    _auth(authorization)
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="body must be JSON")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="body must be a JSON object")
    bundle = body.get("bundle")
    sm = body.get("subject_mode", "synthetic")
    if sm not in ("synthetic", "real"):
        raise HTTPException(status_code=400, detail="subject_mode must be synthetic|real (absent = synthetic)")
    if bundle is not None:
        berrs = validate_bundle(bundle, sm)
        if berrs:
            raise HTTPException(status_code=400, detail="bundle: " + "; ".join(berrs))
    cid = body.get("case_id")
    try:
        with STORE.lock:
            if cid and STORE.exists(cid):
                existing = STORE.load(cid)
                case = advance_existing(existing, body, S.require_syn)
                if bundle is not None:
                    _save_bundle(cid, bundle)
                rec = CHAIN.append(cid, "case_update", {"status_before": existing["status"],
                                                        "status": case["status"],
                                                        "bundle_sha256": _bundle_sha(cid)})
                case["fsm_chain_head"] = rec["hash"]
                STORE.save(case)
                return JSONResponse(status_code=200, content=case)
            if (S.require_syn and sm != "real"
                    and RE_MEDPLUM_UUID.match(str(body.get("patient_ref") or "").split("/", 1)[-1])):
                # ERRATA-2 §2: a Medplum-UUID subject is admitted only with the provisioner's SYN attestation.
                # ANKLE-GATE: subject_mode=real is the exception - the subject genuinely is not synthetic,
                # so no SYN attestation exists or is wanted; consent (real_self) gates that case instead.
                att = str((bundle or {}).get("subject_synthetic_id") or "") if isinstance(bundle, dict) else ""
                if not att.startswith("SYN-"):
                    raise CaseError("Medplum-UUID patient_ref requires bundle.subject_synthetic_id = the SYN- "
                                    "identifier the provisioner verified in Patient.identifier (ERRATA-2 §2), "
                                    "or subject_mode=real for a real subject (ANKLE-GATE)")
            case = build_new_case(body, cid or STORE.new_id(), S.require_syn)
            if bundle is not None:
                _save_bundle(case["case_id"], bundle)
            rec = CHAIN.append(case["case_id"], "case_open", {
                "status": case["status"], "patient_ref": case["patient_ref"],
                "consent_id": case["consent_id"], "interview_id": case["interview_id"],
                "subject_mode": case["subject_mode"],
                "n_refs": {k: len(case[k]) for k in ("questionnaire_response_refs",
                                                     "observation_refs", "document_refs")},
                "bundle_sha256": _bundle_sha(case["case_id"])})
            case["fsm_chain_head"] = rec["hash"]
            STORE.save(case)
            return case
    except CaseError as e:
        msg = str(e)
        raise HTTPException(status_code=409 if msg.startswith("409") else 400, detail=msg)


def _save_bundle(case_id: str, bundle: dict) -> None:
    write_json(S.runs_dir / case_id / "bundle.json", bundle)


def _bundle_sha(case_id: str) -> Optional[str]:
    p = S.runs_dir / case_id / "bundle.json"
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


@app.get("/cases/{case_id}")
def get_case(case_id: str):
    try:
        c = STORE.load(case_id)
    except CaseError:
        raise HTTPException(status_code=400, detail="bad case_id")
    if c is None:
        raise HTTPException(status_code=404, detail="no such case")
    return c


@app.get("/cases")
def list_cases(state: Optional[str] = Query(default=None), status: Optional[str] = Query(default=None)):
    want = state or status
    if want and want not in STATUSES:
        raise HTTPException(status_code=400, detail=f"state must be one of {STATUSES}")
    cases = STORE.all() if not want else STORE.by_status([want])
    return {"count": len(cases), "cases": cases}


@app.get("/status")
def status():
    counts = STORE.counts()
    v = LaneChain.verify(S.chain_path)
    return {"service": "spine-runtime", "version": RUNNER_VERSION, "pid": os.getpid(),
            "queue_depth": counts["ready"], "running": counts["running"],
            "awaiting_human": counts["awaiting_human"], "counts": counts,
            "daemon": DAEMON.snapshot() if DAEMON else {"active": False, "configured": S.daemon},
            "chain": {"ok": v["ok"], "n": v["n"], "head": v["head"], "error": v["error"]},
            "inbox": {"path": str(S.inbox_path), "contract_paths": S.is_contract_paths},
            "stray_tmp_files": STORE.stray_tmp_files()}


@app.get("/healthz")
def healthz():
    return {"ok": True, "version": RUNNER_VERSION}
