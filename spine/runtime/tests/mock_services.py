"""MOCK consent custody + MOCK literature service for the e2e tests — served on a Unix domain
socket (uvicorn --uds), so tests bind NO TCP port (rail 4) and never touch LEAD-CONSENT's :18910.

Consent shape follows the LEAD-CONSENT brief (contract predicate intake_complete):
  GET /gate/intake_complete?subject_ref=Patient/<id> -> {"intake_complete": bool, "reason": str}
  GET /consent/{consent_id}                         -> contract consent record (subset)
Synthetic subjects (prefix match on the patient id):
  SYN-E2E-OK*        active consent incl. genome_analysis      -> true
  SYN-E2E-NOGENOME*  active consent WITHOUT genome_analysis    -> false
  SYN-E2E-REVOKED*   consent revoked (append-only revocation)  -> false, /consent says revoked
  SYN-E2E-FLIP*      true for the first 2 gate calls, then revoked (mid-run revocation)
  SYN-LIVE-OK*       true (live smoke; consent is the only mocked hop)
  anything else      no consent                                -> false
"""
from collections import Counter

from fastapi import FastAPI, HTTPException

app = FastAPI(title="spine-runtime test mocks (consent + lit)")
CALLS: Counter = Counter()
SCOPE = ["interview", "genome_analysis", "literature", "results_display"]
# ANKLE-GATE round 4: real-mode fixtures (UUID patient ids, the grammar a real door registration
# produces per ERRATA-2 §2). Synthetic fixture data only - no real person.
REAL_SCOPES = SCOPE + ["real_self"]
REAL_FULL = "11111111-1111-4111-8111-111111111111"      # real-mode consent incl. real_self -> true
REAL_NOSCOPE = "22222222-2222-4222-8222-222222222222"   # active, genome allowed, real_self DECLINED


def _pid(subject_ref: str) -> str:
    return subject_ref.split("/", 1)[-1]


@app.get("/gate/intake_complete")
def gate(subject_ref: str, subject_mode: str = "synthetic"):
    CALLS["gate"] += 1
    CALLS[f"gate:{subject_ref}"] += 1
    CALLS[f"gate_mode:{subject_mode}"] += 1
    pid = _pid(subject_ref)
    if pid == REAL_FULL:
        if subject_mode == "real":
            return {"intake_complete": True, "reason": "active real-mode consent allows the real-subject scopes (MOCK)"}
        return {"intake_complete": True, "reason": "active consent incl. genome_analysis (MOCK)"}
    if pid == REAL_NOSCOPE:
        if subject_mode == "real":
            return {"intake_complete": False,
                    "reason": "active consent does not allow the real-subject scopes a real case "
                              "requires (missing: real_self; allowed: genome_analysis, literature, "
                              "results_display) (MOCK)"}
        return {"intake_complete": True, "reason": "active consent incl. genome_analysis (MOCK)"}
    if pid.startswith("SYN-E2E-OK") or pid.startswith("SYN-LIVE-OK"):
        return {"intake_complete": True, "reason": "active consent incl. genome_analysis (MOCK)"}
    if pid.startswith("SYN-E2E-NOGENOME"):
        return {"intake_complete": False, "reason": "active consent lacks genome_analysis (MOCK)"}
    if pid.startswith("SYN-E2E-REVOKED"):
        return {"intake_complete": False, "reason": "consent revoked (MOCK)"}
    if pid.startswith("SYN-E2E-FLIP"):
        if CALLS[f"gate:{subject_ref}"] <= 2:
            return {"intake_complete": True, "reason": "active (MOCK, flips to revoked)"}
        return {"intake_complete": False, "reason": "consent revoked mid-run (MOCK)"}
    return {"intake_complete": False, "reason": "no consent on file (MOCK)"}


@app.get("/consent")
def consent_list(subject_ref: str = ""):
    """ANKLE-GATE: the runtime's independent scope verification GETs the subject's records.
    Real-mode fixtures only; synthetic e2e subjects have no list (unchanged path)."""
    CALLS["consent_list"] += 1
    pid = _pid(subject_ref)
    if pid == REAL_FULL:
        return [{"consent_id": "CN-MOCK-REALFULL", "subject_ref": subject_ref, "status": "active",
                 "scope": REAL_SCOPES, "allowed": REAL_SCOPES,
                 "signed_ts": "2026-11-03T00:00:00Z", "method": "esign"}]
    if pid == REAL_NOSCOPE:
        return [{"consent_id": "CN-MOCK-REALNOSELF", "subject_ref": subject_ref, "status": "active",
                 "scope": REAL_SCOPES, "allowed": ["genome_analysis", "literature", "results_display"],
                 "signed_ts": "2026-11-03T00:00:00Z", "method": "esign"}]
    return []


@app.get("/consent/{consent_id}")
def consent(consent_id: str):
    CALLS["consent"] += 1
    if consent_id.endswith("dead") or consent_id.endswith("f11f"):
        return {"consent_id": consent_id, "status": "revoked", "scope": SCOPE, "allowed": SCOPE,
                "method": "esign"}
    if consent_id.endswith("0000"):
        raise HTTPException(status_code=404, detail="no such consent (MOCK)")
    return {"consent_id": consent_id, "status": "active", "scope": SCOPE, "allowed": SCOPE,
            "method": "esign"}


@app.post("/search")
def search(body: dict):
    CALLS["search"] += 1
    k = int(body.get("k", 3))
    hits = [{"chunk_id": f"pubmed:SYN-000{i}#1", "doc_id": f"pubmed:SYN-000{i}",
             "text": f"MOCK synthetic literature hit {i} for: {str(body.get('query'))[:60]}"}
            for i in range(1, min(k, 3) + 1)]
    return {"query": body.get("query"), "k": k, "count": len(hits), "hits": hits}


@app.get("/mock/calls")
def calls():
    return dict(CALLS)
