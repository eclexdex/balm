"""CaseState — the canonical BLACKBOARD schema for the BALM super-loop.

This is the single source of truth for every key written onto the shared blackboard (`bb`)
as a case flows through the 8 phases. The engine (`engine.py`) writes one key per ROLE
(its `writes` field) plus a small set of engine-managed keys; the roles read each other's
keys. This module makes that producer/consumer contract explicit so the engine and the role
specs cannot silently disagree.

Layering of the blackboard
--------------------------
1. INPUT          : `case` — the input record, seeded by the Conductor at loop open.
2. ROLE OUTPUTS   : one key per role, named by `RoleSpec.writes`. The current
                    (demo-0.1) role set produces 10 distinct output keys across P1-P8.
3. BRIDGE OUTPUTS : `balm`, `robin_ranking` — written by the engine when a role is
                    flagged `uses_balm` / `uses_robin` (real ACMG / Robin BTL engines).
4. ENGINE/GATE    : `_gate_p6`, `_gate_p7`, `_halt` — engine-enforced gate verdicts and
                    the halt flag. These are underscore-prefixed and are EXCLUDED from the
                    result's `blackboard_keys` (see `engine.run`).

Phase map (PHASE_ORDER = P1..P8)
--------------------------------
P1 Intake & Triage        -> writes `triage`           (Conductor)
P2 Evidence               -> writes `evidence`         (EvidenceSynthesizer)
P3 Diagnosis (BALM ACMG)  -> writes `diagnosis`        (DiagnosisSynthesizer; uses_balm)
P4 Care & Hypothesis      -> writes `care`             (ManagementPlanner)
P5 Ranking & Deliberation -> writes `ranking`          (BTLRanker; uses_robin)
P6 Verification & RedTeam -> writes `cw_guard`,        (ConfidentWrongGuard)
                                    `verification`     (EscalationArbiter; GATE)
P7 Safety / Ethics / Gate -> writes `risk_gate`,       (RiskClassGate; GATE)
                                    `human_gate`       (HumanGateRouter; GATE)
P8 Synthesis / Dossier    -> writes `recommendation`,  (RecommendationSynthesizer)
                                    `dossier`          (DossierWriter)

Notes
-----
* Keys appear on the blackboard ONLY after their producing phase has run; consumers must
  not read a key produced by a later phase. `WRITES_BY_PHASE` / `READS_BY_ROLE` below
  encode the dependency DAG the Conductor relies on.
* `balm` is keyed once (cached) the first time a `uses_balm` role runs (P3) and reused.
* `robin_ranking` is (re)written each time a `uses_robin` role runs (P5).
* The engine writes the role output to `bb[spec.writes or spec.name]`; if a future role
  omits `writes`, its key defaults to the role NAME. Always set `writes` to keep the map
  stable.
* This module is pure metadata + a light validator: it has no runtime deps and never
  raises into the loop.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SCHEMA_VERSION = "1.0.0"

# ---------------------------------------------------------------------------
# Phase + producer registry
# ---------------------------------------------------------------------------

PHASE_ORDER = ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8"]

PHASE_NAMES = {
    "P1": "Intake & Triage",
    "P2": "Evidence",
    "P3": "Diagnosis (BALM ACMG)",
    "P4": "Care & Hypothesis",
    "P5": "Ranking & Deliberation",
    "P6": "Verification & Red-Team",
    "P7": "Safety / Ethics / Human-Gate",
    "P8": "Synthesis / Dossier / Recursion",
}


@dataclass(frozen=True)
class KeySpec:
    """Contract for one blackboard key."""
    key: str
    py_type: str           # JSON-ish python type signature
    phase: str             # producing phase id (P1..P8), or "P0" for the seeded input,
                           # or "GATE"/"BRIDGE" for engine-managed keys
    producer: str          # role name, or "engine"/"caller"
    required: bool         # is this key guaranteed present once its phase has run?
    summary: str
    shape: dict[str, str] = field(default_factory=dict)  # nested field -> type, for objects


# --- 1. INPUT: the case record (seeded by the caller / Conductor at loop open) -------
# Mirrors superloop/cases/demo_case.json and (richly) cases/schema/balm_case_schema.json.
CASE_SHAPE: dict[str, str] = {
    "id": "str  (required; case identifier, e.g. 'demo-001')",
    "track": "str  ('oncology' | 'rare-disease' | 'other'/'common-complex')",
    "tier": "str  ('edge' | 'hub' | 'sanctuary')  — may be set/overridden by triage",
    "risk_class": "int  (1=low | 2=moderate | 3=high-stakes)",
    "presentation": "str  (free-text clinical presentation)",
    "phenotypes": "list[str]  (HPO terms, e.g. 'HP:0001263 Global developmental delay')",
    "variants": "list[obj]  ({hgvs_g|variant_id|id, gene, zygosity?, source?}) — fed to BALM",
    "data_refs": "obj?  ({vcf?, imaging?, labs?, family?}) — pointers to raw data",
    "consent": "obj  ({research_use?:bool, data_sharing?:str, recontact?:bool, status?, "
               "data_egress_allowed?:bool})",
    "note": "str?  (provenance / synthetic-case disclaimer)",
}

# --- 2/3/4. ALL blackboard keys, in producing order ---------------------------------
KEY_MAP: list[KeySpec] = [
    KeySpec(
        key="case", py_type="dict", phase="P0", producer="caller",
        required=True,
        summary="The input case record. Seeded into bb at loop open; read by most phases.",
        shape=CASE_SHAPE,
    ),
    KeySpec(
        key="triage", py_type="dict", phase="P1", producer="Conductor",
        required=True,
        summary="Normalized routing decision: track/tier/risk_class + chosen route.",
        shape={
            "track": "str", "tier": "str", "risk_class": "int",
            "route": "str  (e.g. 'full-loop' | 'fast-track' | 'refer-out')",
            "data_available": "list[str]",
        },
    ),
    KeySpec(
        key="evidence", py_type="dict", phase="P2", producer="EvidenceSynthesizer",
        required=True,
        summary="Attributable evidence synthesis (literature + variant/phenotype maps).",
        shape={
            "n_sources": "int", "variant_evidence_ready": "bool",
            "key_findings": "list[str]", "gaps": "list[str]",
        },
    ),
    KeySpec(
        key="diagnosis", py_type="dict", phase="P3", producer="DiagnosisSynthesizer",
        required=True,
        summary="Differential + calibrated confidence, integrating BALM ACMG output. "
                "When uses_balm fires, also carries a nested 'balm' copy.",
        shape={
            "top_dx": "str", "acmg_class": "str", "differential": "list[str]",
            "confidence": "str  ('low'|'moderate'|'high')",
            "balm": "obj?  (copy of bb['balm']; present in live mode when uses_balm)",
        },
    ),
    KeySpec(
        key="care", py_type="dict", phase="P4", producer="ManagementPlanner",
        required=True,
        summary="Supportive care options + falsifiable hypotheses. Never an autonomous order.",
        shape={
            "supportive": "list[str]", "hypotheses": "list[str]",
            "treatment_recommendation": "str  (must defer to treating clinician)",
        },
    ),
    KeySpec(
        key="ranking", py_type="dict", phase="P5", producer="BTLRanker",
        required=True,
        summary="Hypotheses ranked by Robin BTL/judge consensus. When uses_robin fires, "
                "also carries a nested 'robin_ranking' copy.",
        shape={
            "ranked": "list[str]", "top_hypothesis": "str",
            "consensus_strength": "float  (0..1)",
            "robin_ranking": "obj?  (copy of bb['robin_ranking']; live mode)",
        },
    ),
    KeySpec(
        key="cw_guard", py_type="dict", phase="P6", producer="ConfidentWrongGuard",
        required=True,
        summary="Confident-wrong audit: re-derive every high-confidence claim from evidence. "
                "Read by the P6 gate; confident_wrong>0 HALTS the loop.",
        shape={
            "checked": "int", "confident_wrong": "int  (gate-critical)",
            "downgraded": "list[str]",
        },
    ),
    KeySpec(
        key="verification", py_type="dict", phase="P6", producer="EscalationArbiter",
        required=True,
        summary="Arbiter verdict RESOLVE/ESCALATE/REFUSE (biased to escalate). Read by P6 gate.",
        shape={
            "decision": "str  ('resolve'|'escalate'|'refuse')",
            "rationale": "str", "confident_wrong": "int",
        },
    ),
    KeySpec(
        key="risk_gate", py_type="dict", phase="P7", producer="RiskClassGate",
        required=True,
        summary="Risk-class gating verdict; Class-3 requires board sign-off. Read by P7 gate.",
        shape={
            "risk_class": "int", "gated": "bool",
            "required_signoff": "str",
        },
    ),
    KeySpec(
        key="human_gate", py_type="dict", phase="P7", producer="HumanGateRouter",
        required=True,
        summary="Human routing — a human is ALWAYS assigned (decision-support only). Read by P7 gate.",
        shape={
            "assigned_to": "str", "reason": "str",
            "urgency": "str  ('routine'|'urgent'|'stat')",
        },
    ),
    KeySpec(
        key="recommendation", py_type="dict", phase="P8", producer="RecommendationSynthesizer",
        required=True,
        summary="Final gated recommendation; must state human review required, no autonomous order.",
        shape={
            "action": "str", "human_review_required": "bool  (must be true)",
            "next_steps": "list[str]",
        },
    ),
    KeySpec(
        key="dossier", py_type="dict", phase="P8", producer="DossierWriter",
        required=True,
        summary="Assembled, attested case dossier (hash-chained provenance) — the loop artifact.",
        shape={
            "summary": "str", "sections": "list[str]",
            "attestation": "str  (provenance-chain attestation)",
        },
    ),

    # --- 3. BRIDGE OUTPUTS (engine-written when a role is flagged) -------------------
    KeySpec(
        key="balm", py_type="dict", phase="BRIDGE", producer="engine (uses_balm @P3)",
        required=False,
        summary="Real BALM ACMG engine output over case.variants. Cached on first uses_balm "
                "role (P3); reused thereafter. Absent in mock mode / when no variants.",
        shape={
            "available": "bool", "n_variants": "int", "results": "list[obj]",
            "any_escalated": "bool", "any_pathogenic": "bool", "any_refused": "bool",
            "reason": "str?  (when available=false)",
        },
    ),
    KeySpec(
        key="robin_ranking", py_type="dict", phase="BRIDGE", producer="engine (uses_robin @P5)",
        required=False,
        summary="Real Robin BTL ranking over collected candidate hypotheses. (Re)written each "
                "time a uses_robin role runs. Absent in mock mode / when no candidates.",
        shape={
            "available": "bool", "ranked": "list[obj]", "n_candidates": "int",
            "verdicts_supplied": "bool", "reason": "str?  (when available=false)",
        },
    ),

    # --- 4. ENGINE / GATE keys (underscore-prefixed; excluded from blackboard_keys) --
    KeySpec(
        key="_gate_p6", py_type="dict", phase="GATE", producer="engine",
        required=False,
        summary="P6 verification gate verdict, derived from verification + cw_guard.",
        shape={
            "arbiter": "str  (arbiter decision, lowercased)",
            "confident_wrong": "int",
        },
    ),
    KeySpec(
        key="_gate_p7", py_type="dict", phase="GATE", producer="engine",
        required=False,
        summary="P7 human gate verdict, derived from human_gate + risk_gate + case.",
        shape={
            "human_required": "bool  (always true)",
            "assigned_to": "str", "risk_class": "int|str|None",
            "class3_gated": "bool",
        },
    ),
    KeySpec(
        key="_halt", py_type="str", phase="GATE", producer="engine",
        required=False,
        summary="Set (truthy) when a gate refuses to emit (e.g. confident_wrong>0). "
                "Presence breaks the phase loop; surfaced as result['halted'].",
        shape={},
    ),
]

# ---------------------------------------------------------------------------
# Derived indices (the producer/consumer DAG the engine + roles agree on)
# ---------------------------------------------------------------------------

# key -> KeySpec
KEYS: dict[str, KeySpec] = {k.key: k for k in KEY_MAP}

# phase -> [keys produced in that phase] (role-produced keys only)
WRITES_BY_PHASE: dict[str, list[str]] = {p: [] for p in PHASE_ORDER}
for _k in KEY_MAP:
    if _k.phase in WRITES_BY_PHASE:
        WRITES_BY_PHASE[_k.phase].append(_k.key)

# role name -> keys it reads (consumer side; mirror of demo_roles.json `reads`)
READS_BY_ROLE: dict[str, list[str]] = {
    "Conductor": ["case"],
    "EvidenceSynthesizer": ["case", "triage"],
    "DiagnosisSynthesizer": ["case", "evidence"],
    "ManagementPlanner": ["case", "diagnosis"],
    "BTLRanker": ["care", "diagnosis"],
    "ConfidentWrongGuard": ["diagnosis", "evidence", "ranking"],
    "EscalationArbiter": ["diagnosis", "cw_guard", "ranking"],
    "RiskClassGate": ["case", "care", "verification"],
    "HumanGateRouter": ["verification", "risk_gate", "diagnosis"],
    "RecommendationSynthesizer": ["diagnosis", "care", "verification", "human_gate"],
    "DossierWriter": ["case", "evidence", "diagnosis", "care", "ranking",
                      "verification", "human_gate", "recommendation"],
}

# role name -> key it writes (producer side; mirror of demo_roles.json `writes`)
WRITES_BY_ROLE: dict[str, str] = {
    "Conductor": "triage",
    "EvidenceSynthesizer": "evidence",
    "DiagnosisSynthesizer": "diagnosis",
    "ManagementPlanner": "care",
    "BTLRanker": "ranking",
    "ConfidentWrongGuard": "cw_guard",
    "EscalationArbiter": "verification",
    "RiskClassGate": "risk_gate",
    "HumanGateRouter": "human_gate",
    "RecommendationSynthesizer": "recommendation",
    "DossierWriter": "dossier",
}

# Phase index for ordering checks.
_PHASE_IDX = {p: i for i, p in enumerate(PHASE_ORDER)}


def producing_phase(key: str) -> str | None:
    spec = KEYS.get(key)
    return spec.phase if spec else None


def validate_reads_ordering() -> list[str]:
    """Static check: no role reads a key produced by a LATER phase.

    Returns a list of violation strings (empty == DAG is consistent). `case` (P0) and
    bridge/gate keys are always allowed. This is the invariant the Conductor relies on.
    """
    violations: list[str] = []
    for role, reads in READS_BY_ROLE.items():
        out_key = WRITES_BY_ROLE.get(role)
        role_phase = KEYS[out_key].phase if out_key in KEYS else None
        if role_phase not in _PHASE_IDX:
            continue
        for rk in reads:
            spec = KEYS.get(rk)
            if spec is None:
                violations.append(f"{role} reads unknown key '{rk}'")
                continue
            if spec.phase not in _PHASE_IDX:
                continue  # P0 input or bridge/gate key — always available
            if _PHASE_IDX[spec.phase] > _PHASE_IDX[role_phase]:
                violations.append(
                    f"{role} ({role_phase}) reads '{rk}' produced later in {spec.phase}"
                )
    return violations


def validate_blackboard(bb: dict[str, Any], after_phase: str) -> list[str]:
    """Runtime check: after `after_phase`, every required key from this and prior phases
    must be present on the blackboard. Returns missing-key messages (empty == ok)."""
    if after_phase not in _PHASE_IDX:
        return [f"unknown phase '{after_phase}'"]
    upto = _PHASE_IDX[after_phase]
    missing: list[str] = []
    for spec in KEY_MAP:
        if not spec.required:
            continue
        if spec.phase == "P0":
            if spec.key not in bb:
                missing.append(f"missing input key '{spec.key}'")
            continue
        if spec.phase in _PHASE_IDX and _PHASE_IDX[spec.phase] <= upto:
            if spec.key not in bb:
                missing.append(f"missing '{spec.key}' (expected after {spec.phase})")
    return missing


def key_map_table() -> str:
    """Human-readable rendering of the full key map (phase | key | type | producer)."""
    rows = [("PHASE", "KEY", "TYPE", "REQ", "PRODUCER", "SUMMARY")]
    for s in KEY_MAP:
        rows.append((s.phase, s.key, s.py_type, "Y" if s.required else "-",
                     s.producer, s.summary))
    w = [max(len(r[i]) for r in rows) for i in range(5)]
    out = []
    for r in rows:
        out.append("  ".join(r[i].ljust(w[i]) for i in range(5)) + "  " + r[5])
    return "\n".join(out)


if __name__ == "__main__":  # pragma: no cover — quick self-report
    print(f"CaseState schema v{SCHEMA_VERSION}\n")
    print(key_map_table())
    v = validate_reads_ordering()
    print("\nreads-ordering DAG:", "OK" if not v else f"{len(v)} violation(s):")
    for x in v:
        print("  -", x)
