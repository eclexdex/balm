# ---------------------------------------------------------------------------
# VENDORED COPY of lanes/l4-swarm/attending/fsm.py for the standalone case runtime.
# Source sha256: be4deafff68e13b7ef0a9383779a3da3c1be47fa2c76eb3aaa4012f91e550d66
# ---------------------------------------------------------------------------
"""Phase enum + declarative transition table + gate predicates (spec section 4).

Transitions from the operator's spec (PROJECT-BALM v0.1 section 4):
  P1->P2 gate qc_purity_coverage_pass
  P2->P3 gate variant_read_evidence_pass
  P4->P5 gate ranked_falsifiable_list_nonempty
  P6->P4 if not converged (the bounded recursion)
  P6->P7 if converged
  P7->HUMAN_GATE gate adversary_survived AND attested
Implied linear transitions filled in with documented sensible gates:
  P0->P1 gate intake_complete        (synthetic bundle loaded AND consent recorded)
  P3->P4 gate interpretation_recorded (>=1 evidence-linked interpretation produced)
  P5->P6 gate wetlab_results_recorded (>=1 hypothesis has a wetlab result this round)
Gate doctrine: a failed gate STOPS the loop and FLAGS — it never proceeds with
confident output.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable, Dict, List, Optional, Tuple


class Phase(str, Enum):
    P0_INTAKE = "P0_intake"
    P1_OMICS = "P1_omics"
    P2_SUBTRACT = "P2_subtract"
    P3_INTERPRET = "P3_interpret"
    P4_HYPOTHESIZE = "P4_hypothesize"
    P5_WETLAB = "P5_wetlab"
    P6_UPDATE = "P6_update"
    P7_SYNTHESIZE = "P7_synthesize"
    HUMAN_GATE = "HUMAN_GATE"


@dataclass(frozen=True)
class Transition:
    source: Phase
    target: Phase
    gate: Optional[str] = None       # gate predicate that must pass to enter target
    when: Optional[str] = None       # branch predicate (converged / not_converged)
    kind: str = "linear"             # linear | recursion
    note: str = ""


TRANSITIONS: List[Transition] = [
    Transition(Phase.P0_INTAKE, Phase.P1_OMICS, gate="intake_complete",
               note="assumed gate (documented): synthetic case bundle loaded + consent recorded"),
    Transition(Phase.P1_OMICS, Phase.P2_SUBTRACT, gate="qc_purity_coverage_pass"),
    Transition(Phase.P2_SUBTRACT, Phase.P3_INTERPRET, gate="variant_read_evidence_pass"),
    Transition(Phase.P3_INTERPRET, Phase.P4_HYPOTHESIZE, gate="interpretation_recorded",
               note="assumed gate (documented): >=1 evidence-linked interpretation"),
    Transition(Phase.P4_HYPOTHESIZE, Phase.P5_WETLAB, gate="ranked_falsifiable_list_nonempty"),
    Transition(Phase.P5_WETLAB, Phase.P6_UPDATE, gate="wetlab_results_recorded",
               note="assumed gate (documented): >=1 wetlab result recorded"),
    Transition(Phase.P6_UPDATE, Phase.P4_HYPOTHESIZE, when="not_converged", kind="recursion"),
    Transition(Phase.P6_UPDATE, Phase.P7_SYNTHESIZE, when="converged"),
    Transition(Phase.P7_SYNTHESIZE, Phase.HUMAN_GATE, gate="adversary_survived_and_attested",
               note="spec: adversary_survived AND attested"),
]


def _table() -> Dict[Phase, List[Transition]]:
    t: Dict[Phase, List[Transition]] = {}
    for tr in TRANSITIONS:
        t.setdefault(tr.source, []).append(tr)
    return t


TABLE: Dict[Phase, List[Transition]] = _table()

# Gates take CaseState and return (ok, detail).
GateFn = Callable[["object"], Tuple[bool, str]]


def _gate_intake_complete(s) -> Tuple[bool, str]:
    ing = s.art("intake", {})
    ok = bool(ing.get("bundle_loaded")) and bool(ing.get("consent_recorded"))
    return ok, f"bundle_loaded={ing.get('bundle_loaded')} consent_recorded={ing.get('consent_recorded')}"


def _gate_qc(s) -> Tuple[bool, str]:
    qc = s.art("qc", {})
    ok = bool(qc.get("purity_ok")) and bool(qc.get("coverage_ok"))
    return ok, f"purity_ok={qc.get('purity_ok')} coverage_ok={qc.get('coverage_ok')}"


def _gate_variant_read_evidence(s) -> Tuple[bool, str]:
    ev = s.art("variant_evidence", [])
    ok = len(ev) > 0 and all(bool(e.get("read_support")) for e in ev)
    return ok, f"n_variants={len(ev)} all_read_supported={ok}"


def _gate_interpretation_recorded(s) -> Tuple[bool, str]:
    it = s.art("interpretations", [])
    ok = len(it) > 0
    return ok, f"n_interpretations={len(it)}"


def _gate_ranked_falsifiable(s) -> Tuple[bool, str]:
    hyp = s.art("hypotheses", [])
    ok = len(hyp) > 0 and all(bool(h.get("falsifiable")) for h in hyp)
    return ok, f"n_hypotheses={len(hyp)} all_falsifiable={ok if hyp else False}"


def _gate_wetlab_results(s) -> Tuple[bool, str]:
    res = s.art("wetlab_results", [])
    ok = len(res) > 0
    return ok, f"n_wetlab_results={len(res)}"


def _gate_adversary_and_attested(s) -> Tuple[bool, str]:
    a, t = s.art("adversary_survived"), s.art("attested")
    return a is True and t is True, f"adversary_survived={a} attested={t}"


GATES: Dict[str, GateFn] = {
    "intake_complete": _gate_intake_complete,
    "qc_purity_coverage_pass": _gate_qc,
    "variant_read_evidence_pass": _gate_variant_read_evidence,
    "interpretation_recorded": _gate_interpretation_recorded,
    "ranked_falsifiable_list_nonempty": _gate_ranked_falsifiable,
    "wetlab_results_recorded": _gate_wetlab_results,
    "adversary_survived_and_attested": _gate_adversary_and_attested,
}

WHEN: Dict[str, Callable[[object], bool]] = {
    "converged": lambda s: s.art("converged") is True,
    "not_converged": lambda s: s.art("converged") is not True,
}


class CaseState:
    """Mutable artifact store + flag list for one case run."""

    def __init__(self, case_id: str):
        self.case_id = case_id
        self.data: dict = {}
        self.flags: List[str] = []

    def art(self, key: str, default=None):
        return self.data.get(key, default)

    def merge(self, artifacts: dict) -> None:
        self.data.update(artifacts)
        for f in artifacts.get("flags", []):
            if f not in self.flags:
                self.flags.append(f)
