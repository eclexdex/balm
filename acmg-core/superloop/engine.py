"""The BALM super-loop runtime: a spec-driven Conductor that runs a medical case through
8 phases over a shared CaseState blackboard. Each agent is a declarative ROLE_SPEC; the
engine executes it in MOCK mode (emits mock_output -> runs fully offline, no keys) or LIVE
mode (formats the prompt from the blackboard -> local LiteLLM -> parses output). Phase 6
and 7 are engine-enforced GATES (verification spine / escalation arbiter / human gate);
the loop is decision-support only and a human is always assigned. Reuses balm.* (BALM
interpretation engine) and Robin's BTL/consensus where a role is flagged.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from balm.config import CONFIG, Config
from balm.scribe import Scribe

from . import bridges
from . import gates

PHASE_ORDER = ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8"]

# Roles the engine enforces as gates (looked up by name, not by writes key).
ARBITER_ROLE = "EscalationArbiter"
CW_GUARD_ROLE = "ConfidentWrongGuard"
HUMAN_GATE_ROLE = "HumanGateRouter"
RISK_GATE_ROLE = "RiskClassGate"
DOSSIER_ROLE = "DossierWriter"
RECO_ROLE = "RecommendationSynthesizer"


@dataclass
class RoleSpec:
    name: str
    phase: str
    role_summary: str = ""
    reads: list = field(default_factory=list)
    writes: str = ""
    output_schema: dict = field(default_factory=dict)
    prompt_system: str = ""
    prompt_user_template: str = ""
    mock_output: dict = field(default_factory=dict)
    flags: dict = field(default_factory=dict)
    escalation: str = ""

    @property
    def tag(self) -> str:
        return self.phase.split()[0] if self.phase else ""

    @classmethod
    def from_dict(cls, d: dict) -> "RoleSpec":
        return cls(**{k: d.get(k) for k in cls.__dataclass_fields__ if k in d})


def load_specs(path: str) -> list[RoleSpec]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    items = raw["roles"] if isinstance(raw, dict) and "roles" in raw else raw
    return [RoleSpec.from_dict(d) for d in items]


_DOTTED = re.compile(r"\{([a-zA-Z_][\w]*(?:\.[\w]+)+)\}")


def _resolve(bb: dict, path: str):
    """Walk a dotted path (dict children only) through the blackboard; None if absent."""
    cur = bb
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _fill(template: str, bb: dict) -> str:
    """{key} / {a.b.c} substitution from the blackboard (live mode). Whole top-level keys
    first, then dotted paths; an unresolved leaf renders '(not collected)' so a missing
    sub-field is honest rather than a raw token in the prompt."""
    out = template or ""
    for k, v in bb.items():
        out = out.replace("{" + k + "}", json.dumps(v, default=str)[:1500])

    def _sub(m: "re.Match") -> str:
        val = _resolve(bb, m.group(1))
        return "(not collected)" if val is None else json.dumps(val, default=str)[:1500]

    return _DOTTED.sub(_sub, out)


def _g(bb: dict, key: str, field: str):
    """Safe nested get: bb[key][field] when bb[key] is a dict, else None."""
    v = bb.get(key)
    return v.get(field) if isinstance(v, dict) else None


def order_within_phase(specs: list["RoleSpec"]) -> list["RoleSpec"]:
    """Stable topological sort of one phase's roles so a role runs AFTER any sibling whose
    output it reads (intra-phase producer→consumer edges). Matters in live mode: e.g. P8's
    DossierWriter reads `recommendation`, so it must run after RecommendationSynthesizer even
    if it is listed first. Ties keep the original order; an intra-phase cycle degrades to the
    original order (no crash). Cross-phase reads are already satisfied by phase ordering."""
    name_to_spec = {s.name: s for s in specs}
    writers = {s.writes: s.name for s in specs if s.writes}
    order_idx = {s.name: i for i, s in enumerate(specs)}
    indeg = {s.name: 0 for s in specs}
    adj: dict[str, list[str]] = {s.name: [] for s in specs}
    for s in specs:
        for r in (s.reads or []):
            prod = writers.get(r)
            if prod and prod != s.name:
                adj[prod].append(s.name)
                indeg[s.name] += 1
    ready = sorted([n for n, d in indeg.items() if d == 0], key=lambda n: order_idx[n])
    out: list[RoleSpec] = []
    while ready:
        n = ready.pop(0)
        out.append(name_to_spec[n])
        for m in adj[n]:
            indeg[m] -= 1
            if indeg[m] == 0:
                ready.append(m)
        ready.sort(key=lambda n: order_idx[n])
    if len(out) != len(specs):  # cycle — keep the rest in original order
        done = {s.name for s in out}
        out += [s for s in specs if s.name not in done]
    return out


class SuperLoop:
    def __init__(self, specs: list[RoleSpec], mode: str = "mock", cfg: Config = CONFIG):
        self.specs = specs
        self.mode = mode
        self.cfg = cfg
        self.by_phase: dict[str, list[RoleSpec]] = {p: [] for p in PHASE_ORDER}
        for s in specs:
            self.by_phase.setdefault(s.tag, []).append(s)
        # Within each phase, run producers before the siblings that read them (live mode).
        for tag in list(self.by_phase):
            self.by_phase[tag] = order_within_phase(self.by_phase[tag])
        self._by_name = {s.name: s for s in specs}
        self._llm = None

    def _llm_client(self, scribe):
        if self._llm is None:
            from balm.llm import LLMClient
            self._llm = LLMClient(scribe, self.cfg)
        return self._llm

    def _run_role(self, spec: RoleSpec, bb: dict, scribe: Scribe) -> dict:
        if self.mode != "live":
            return dict(spec.mock_output or {})
        try:
            sys = spec.prompt_system
            usr = _fill(spec.prompt_user_template, bb) or json.dumps({k: bb.get(k) for k in spec.reads}, default=str)
            model = self.cfg.advocate_model
            out = self._llm_client(scribe).chat_json(model, sys, usr, role=spec.name)
            out = out if isinstance(out, dict) else {"result": out}
        except Exception as e:  # noqa: BLE001 — never crash the case; degrade, never fabricate
            # Do NOT fall back to mock_output in live mode: a canned clinical payload would
            # silently masquerade as a real result and subvert the gates. Emit a sentinel.
            scribe.log("role_live_error", {"name": spec.name, "error": str(e)})
            out = {"_role_failed": True, "name": spec.name, "reason": str(e)}
        self._apply_bridges(spec, out, bb, scribe)
        return out

    def _collect_candidates(self, spec: RoleSpec, bb: dict) -> list:
        """Find a candidate-hypothesis list among this role's reads (for Robin ranking)."""
        def norm(lst):
            out = []
            for k, it in enumerate(lst):
                if isinstance(it, dict):
                    it.setdefault("id", str(it.get("name", k)))
                    out.append(it)
                else:
                    out.append({"id": str(it), "name": str(it)})
            return out
        for key in (spec.reads or []):
            val = bb.get(key)
            if isinstance(val, dict):
                for vk in ("candidates", "hypotheses", "ranked", "differential"):
                    lst = val.get(vk)
                    if isinstance(lst, list) and lst:
                        return norm(lst)
            if isinstance(val, list) and val:
                return norm(val)
        return []

    def _apply_bridges(self, spec: RoleSpec, out: dict, bb: dict, scribe: Scribe) -> None:
        """LIVE-mode only: route flagged roles through the real BALM/Robin engines."""
        flags = spec.flags or {}
        if flags.get("uses_balm"):
            if "balm" not in bb:
                bb["balm"] = bridges.balm_classify_case(bb.get("case", {}), hub=True, use_llm=True)
                scribe.log("bridge_balm", {"available": bb["balm"].get("available"),
                                           "n": bb["balm"].get("n_variants")})
            out["balm"] = bb["balm"]
        if flags.get("uses_robin"):
            cands = self._collect_candidates(spec, bb)
            rk = bridges.robin_rank(cands)
            bb["robin_ranking"] = rk
            out["robin_ranking"] = rk
            scribe.log("bridge_robin", {"available": rk.get("available"), "n": rk.get("n_candidates")})

    def _out(self, bb: dict, role_name: str) -> Optional[dict]:
        s = self._by_name.get(role_name)
        return bb.get(s.writes) if s else None

    def _record(self, bb: dict, scribe: Scribe, key: str, gv: gates.GateVerdict, event: str) -> None:
        """Persist a gate verdict to the blackboard + provenance, and propagate halt."""
        bb[key] = gv.to_dict()
        scribe.log(event, bb[key])
        if gv.human_required:
            bb["_human_required"] = True
        if gv.halt or gv.verdict == gates.HALT:
            bb["_halt"] = "; ".join(gv.reasons) or f"{gv.gate} halted the loop"

    def _gate(self, tag: str, bb: dict, scribe: Scribe) -> None:
        """Engine-enforced gates at a phase boundary. Pure verdicts from gates.py decide
        halt / escalate / refuse — never an LLM role. The most-severe verdict wins."""
        # G1 — CLASS-3 GATE fires at EVERY phase boundary (gated everywhere).
        c3 = gates.class3_gate(bb, after_phase=tag)
        if c3.verdict != gates.PROCEED or c3.detail.get("class3_gated"):
            self._record(bb, scribe, f"_gate_class3_{tag}", c3, "gate_class3")

        # G6 — VERIFICATION GATE (spine + confident-wrong=0 + arbiter) at end of P6.
        if tag == "P6":
            gv = gates.verification_gate(bb)
            bb["_gate_p6"] = {  # back-compat summary shape (tests + result block read these)
                "arbiter": gv.detail.get("final_decision", gv.verdict),
                "confident_wrong": gv.detail.get("confident_wrong", 0),
                "verdict": gv.verdict, "reasons": gv.reasons, "detail": gv.detail,
            }
            scribe.log("gate_verification", bb["_gate_p6"])
            if gv.human_required:
                bb["_human_required"] = True
            if gv.halt:
                bb["_halt"] = "; ".join(gv.reasons) or "verification gate halted the loop"
            bb["_p6_verdict"] = gv  # stashed for the human gate to carry forward

        # G7 — HUMAN GATE (always-on human + consent egress) at end of P7.
        if tag == "P7":
            gv = gates.human_gate(bb, bb.get("_p6_verdict"))
            bb["_gate_p7"] = {
                "human_required": True,  # always — decision-support, never autonomous
                "assigned_to": gv.detail.get("assigned_to"),
                "urgency": gv.detail.get("urgency"),
                "risk_class": gv.detail.get("risk_class"),
                "class3_gated": gv.detail.get("class3_board_required", False),
                "egress_blocked": gv.detail.get("egress_blocked"),
                "verdict": gv.verdict, "reasons": gv.reasons, "detail": gv.detail,
            }
            scribe.log("gate_human", bb["_gate_p7"])
            bb["_human_required"] = True

            # G7b — P7 SAFETY-SCREEN GATE: make the hard clinical-safety blocks enforced.
            sg = gates.p7_safety_gate(bb)
            if sg.verdict != gates.PROCEED:
                self._record(bb, scribe, "_gate_p7_safety", sg, "gate_p7_safety")

        # G8 — RELEASE GATE at end of P8: honor QA/seal disposition + last confident-wrong check.
        if tag == "P8":
            rg2 = gates.release_gate(bb)
            if rg2.verdict != gates.PROCEED:
                self._record(bb, scribe, "_gate_p8_release", rg2, "gate_release")

    def _reconcile(self, tag: str, bb: dict, scribe: Scribe) -> None:
        """Synthesize the CANONICAL blackboard keys the engine/gates/report read
        (triage, evidence, balm, care) from the granular 64-role outputs, after each phase
        and before the gates, in BOTH modes. Bridges the key-naming drift between the
        model-facing role specs and the runtime without editing the specs."""
        if tag == "P1":
            bb["triage"] = {
                "track": _g(bb, "track_classification", "track") or _g(bb, "case", "track"),
                "tier": _g(bb, "tier_routing", "tier") or _g(bb, "case", "tier"),
                "risk_class": _g(bb, "risk_class", "risk_class") or _g(bb, "case", "risk_class"),
                "route": _g(bb, "conductor", "route"),
                "egress_policy": _g(bb, "tier_routing", "egress_policy"),
                "data_available": _g(bb, "data_inventory", "modalities") or [],
            }
            scribe.log("reconcile", {"phase": "P1", "key": "triage", "triage": bb["triage"]})

        elif tag == "P2":
            # Fold the orphaned granular evidence atoms into the canonical evidence channel
            # (without clobbering EvidenceSynthesizer's own fields).
            ev = dict(bb.get("evidence") or {})
            for k in ("lit_broad", "lit_deep", "variant_evidence", "phenotype_match_evidence",
                      "phenotype_match", "pgx_evidence", "prior_cases", "trials"):
                if k in bb:
                    ev.setdefault(k, bb[k])
            bb["evidence"] = ev

        elif tag == "P3":
            # Seed the canonical BALM block from ACMG_Moderator in BOTH modes so the P6 spine
            # cross-check is not inert offline. (The live bridge guards on 'balm' not in bb.)
            if "balm" not in bb:
                acmg = dict(bb.get("acmg") or {})
                if acmg:
                    if "results" not in acmg and "variants" in acmg:
                        acmg["results"] = acmg["variants"]
                    acmg.setdefault("available", True)
                    bb["balm"] = acmg

        elif tag == "P4":
            pool = (_g(bb, "care.candidate_pool", "candidates")
                    or _g(bb, "candidate_pool", "candidates") or [])
            mech = _g(bb, "mechanisms", "candidates") or []
            rep = _g(bb, "repurposing", "candidates") or []
            aggregate = {
                "candidates": list(pool) + list(mech) + list(rep),
                "care_plan": bb.get("care_plan"),
                "candidate_pool": bb.get("care.candidate_pool") or bb.get("candidate_pool"),
                "repurposing": bb.get("repurposing"),
                "mechanisms": bb.get("mechanisms"),
                "assays": bb.get("assays"),
                "resistance": bb.get("resistance"),
                "falsifiability": bb.get("falsifiability"),
                "pgx": bb.get("pgx"),
                "hypotheses": mech,
            }
            # Merge, but never clobber a `care` a role wrote directly (demo/test specs do).
            existing = bb.get("care") if isinstance(bb.get("care"), dict) else {}
            bb["care"] = {**aggregate, **existing}
            scribe.log("reconcile", {"phase": "P4", "key": "care",
                                     "n_candidates": len(aggregate["candidates"])})

        elif tag == "P7":
            # De-collide the two consent_gate writers: at P7, bb['consent_gate'] holds the
            # P7 ConsentRuntimeGate output (it overwrote the P1 role's). Expose it under a
            # distinct key the P7 safety gate reads.
            if "consent_runtime" not in bb and isinstance(bb.get("consent_gate"), dict):
                bb["consent_runtime"] = bb["consent_gate"]

    def _run_phases(self, bb: dict, scribe: Scribe) -> list[str]:
        """Run P1..P8 over the blackboard, applying gates at each boundary. Returns the
        list of phases actually executed (stops early on _halt)."""
        ran: list[str] = []
        for tag in PHASE_ORDER:
            for spec in self.by_phase.get(tag, []):
                out = self._run_role(spec, bb, scribe)
                key = spec.writes or spec.name
                if key == "case":   # B1: never let a role clobber the operator-seeded case
                    key = "case_normalized"
                bb[key] = out
                if isinstance(out, dict) and out.get("_role_failed"):
                    bb.setdefault("_role_failures", []).append(spec.name)
                    bb["_human_required"] = True
                scribe.log("agent", {"phase": tag, "name": spec.name, "writes": key,
                                     "flags": spec.flags})
            ran.append(tag)
            self._reconcile(tag, bb, scribe)   # synthesize canonical keys from granular outputs
            self._gate(tag, bb, scribe)
            if bb.get("_halt"):
                scribe.log("halt", {"reason": bb["_halt"], "after_phase": tag})
                break
        return ran

    def run(self, case: dict) -> dict:
        case_id = str(case.get("id", "case"))
        scribe = Scribe(self.cfg.log_dir / f"superloop_{case_id}.jsonl", case_id)
        scribe.log("superloop_open", {"case_id": case_id, "mode": self.mode, "n_roles": len(self.specs)})
        bb: dict = {"case": case}

        # G0 — CONSENT GATE, before any phase runs. No/withdrawn consent ⇒ refuse to process.
        consent = gates.consent_gate(bb)
        bb["_gate_consent"] = consent.to_dict()
        scribe.log("gate_consent", bb["_gate_consent"])
        phases_run: list[str] = []
        recursions = 0
        if consent.verdict == gates.REFUSE:
            bb["_halt"] = "; ".join(consent.reasons) or "consent gate refused"
            scribe.log("halt", {"reason": bb["_halt"], "after_phase": "G0_consent"})
        else:
            phases_run = self._run_phases(bb, scribe)
            # GR — RECURSION BOUND. P8 may request a re-run; the engine bounds total passes.
            while not bb.get("_halt"):
                rg = gates.recursion_gate(bb, recursions)
                bb["_gate_recursion"] = rg.to_dict()
                scribe.log("gate_recursion", bb["_gate_recursion"])
                if not rg.detail.get("recurse"):
                    break
                recursions += 1
                scribe.log("recursion", {"depth": recursions})
                # Clear per-pass outputs AND stale gate verdicts so the re-pass recomputes them.
                stale = [k for k in bb if k.startswith("_gate_p") or k.startswith("_gate_class3")]
                for k in ("recommendation", "dossier", "_p6_verdict", "_role_failures", *stale):
                    bb.pop(k, None)
                phases_run = self._run_phases(bb, scribe)

        log_path = self.cfg.log_dir / f"superloop_{case_id}.jsonl"
        # Emission policy by worst gate verdict:
        #   HALT   (confident-wrong / dosing overdose): the analysis is untrustworthy or
        #          dangerous -> emit NOTHING (dossier + recommendation withheld).
        #   REFUSE (no consent / absolute contraindication / ungroundable variant / Class-3
        #          novel-therapeutic without sign-off / data-egress): withhold the actionable
        #          RECOMMENDATION + patient explanation, but EMIT the DOSSIER — it documents
        #          the refusal, marks blocked actions held, and routes to the human/board.
        #   ESCALATE/RESOLVE: emit both (escalate routes to the assigned human).
        halted = bool(bb.get("_halt"))
        refused = halted or any(
            isinstance(v, dict) and v.get("verdict") in (gates.REFUSE, gates.HALT)
            for k, v in bb.items() if k.startswith("_gate")
        )
        result = {
            "case_id": case_id, "mode": self.mode,
            "phases_run": phases_run,
            "consent_gate": bb.get("_gate_consent"),
            "dossier": None if halted else self._out(bb, DOSSIER_ROLE),
            "recommendation": None if refused else self._out(bb, RECO_ROLE),
            "refused": refused,
            "halted_emission": halted,
            "verification": bb.get("_gate_p6"),
            "human_gate": bb.get("_gate_p7"),
            "safety_gate": bb.get("_gate_p7_safety"),
            "release_gate": bb.get("_gate_p8_release"),
            "human_required": bool(bb.get("_human_required")),
            "role_failures": bb.get("_role_failures") or [],
            "patient_explanation": None if refused else self._out(bb, "PatientExplainer"),
            "qa_review": self._out(bb, "QAReviewer"),
            "recursions": recursions,
            "recursion_gate": bb.get("_gate_recursion"),
            "halted": bb.get("_halt"),
            "blackboard_keys": [k for k in bb if not k.startswith("_")],
            "provenance_log": str(log_path),
        }
        # Close the chain with the result record FIRST, then read the provenance hash over
        # the complete log so the head attests the entire case (including this result).
        scribe.log("superloop_result", {k: v for k, v in result.items() if k != "dossier"})
        result["provenance_ok"] = Scribe.verify_chain(log_path)
        result["provenance_hash"] = Scribe.chain_head(log_path)
        return result
