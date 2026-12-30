"""Attending: hub-and-spoke FSM runner (spec section 4).

Owns the case and the phase state machine. NEVER performs raw analysis: it
decomposes, spawns pluggable phase workers, evaluates declarative gates and
consolidates. Every event -> Ezra-format hash chain (lane-local).

Hard rules encoded here:
- A failed gate STOPS the loop and FLAGS (status HALTED_FLAGGED). It never
  proceeds with confident output.
- The P6->P4 recursion is bounded by cfg.max_wetlab_rounds; on exhaustion the
  case is ESCALATED to HUMAN_GATE, not silently looped and never resolved.
- escalate_to_human_on triggers (gate_fail / ambiguity / novel_resistance) route
  to HUMAN_GATE with status ESCALATED.
- HUMAN_GATE is terminal for the FSM: the Attending never emits a confident
  clinical output on its own (RunResult.emitted is always False; a human decides).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Optional

from .chain import EzraChain
from .config import SwarmConfig
from .fsm import GATES, TABLE, WHEN, CaseState, Phase

Worker = Callable[[CaseState], dict]

# statuses
AWAITING_HUMAN = "AWAITING_HUMAN"    # reached HUMAN_GATE through the gates
ESCALATED = "ESCALATED"              # routed to HUMAN_GATE by loop_guard / trigger flags
HALTED_FLAGGED = "HALTED_FLAGGED"    # a gate failed: stopped + flagged, no confident output


class AttendingError(Exception):
    pass


@dataclass
class RunResult:
    case_id: str
    status: str
    phase: str
    rounds: int                       # wetlab rounds executed
    flags: list
    emitted: bool                     # always False: the FSM never self-emits
    awaiting_human: bool
    escalation_reason: Optional[str]
    artifacts: dict = field(default_factory=dict)
    chain_path: str = ""
    chain_head: str = ""


class Attending:
    def __init__(self, case_id: str, workers: Optional[Dict[Phase, Worker]] = None,
                 cfg: Optional[SwarmConfig] = None, log_path: Path | str = "logs/fsm.jsonl",
                 max_steps: int = 64):
        from .workers import default_stub_workers
        self.case_id = case_id
        self.workers: Dict[Phase, Worker] = dict(default_stub_workers())
        if workers:
            self.workers.update(workers)
        self.cfg = cfg or SwarmConfig()
        self.chain = EzraChain(log_path, case_id)
        self.max_steps = max_steps

    def run(self, initial_state: Optional[CaseState] = None) -> RunResult:
        st = initial_state or CaseState(self.case_id)
        st.data.setdefault("_wetlab_rounds", 0)
        st.data.setdefault("p5_runs", 0)
        phase = Phase.P0_INTAKE
        status: Optional[str] = None
        reason: Optional[str] = None
        self.chain.log("case_open", {"start_phase": phase.value,
                                     "max_wetlab_rounds": self.cfg.max_wetlab_rounds,
                                     "escalate_to_human_on": self.cfg.escalate_to_human_on})
        for _ in range(self.max_steps):
            # Escalation triggers set by earlier workers are checked before each step.
            esc = [f for f in st.flags
                   if f in self.cfg.escalate_to_human_on and f != "gate_fail"]
            if esc:
                status, reason, phase = self._escalate(st, esc, phase)
                break
            worker = self.workers.get(phase)
            if worker is None:
                raise AttendingError(f"no phase worker for {phase.value}")
            self.chain.log("phase_enter", {"phase": phase.value,
                                           "rounds": st.data["_wetlab_rounds"]})
            if phase == Phase.P5_WETLAB:
                # A wetlab round is consumed the moment P5 runs -> the bound
                # counts actual P5 executions (loop_guard semantics).
                st.data["_wetlab_rounds"] += 1
                st.data["p5_runs"] = st.data["_wetlab_rounds"]
            art = worker(st) or {}
            st.merge(art)
            self.chain.log("worker_result", {"phase": phase.value,
                                             "artifact_keys": sorted(art.keys()),
                                             "flags": list(art.get("flags", []))})
            # Worker just raised escalation flags (ambiguity / novel_resistance)?
            esc = [f for f in st.flags
                   if f in self.cfg.escalate_to_human_on and f != "gate_fail"]
            if esc:
                status, reason, phase = self._escalate(st, esc, phase)
                break
            if phase == Phase.HUMAN_GATE:
                status = AWAITING_HUMAN
                break
            cands = TABLE.get(phase, [])
            if not cands:
                raise AttendingError(f"dead end at {phase.value}: no transitions")
            tr = self._pick(cands, st, phase)
            if tr is None:
                st.flags.append("no_transition_matched")
                status = HALTED_FLAGGED
                reason = f"no transition matched at {phase.value}"
                self.chain.log("halt", {"reason": reason})
                break
            if tr.gate:
                ok, detail = GATES[tr.gate](st)
                self.chain.log("gate_eval", {"gate": tr.gate, "ok": ok, "detail": detail,
                                             "from": phase.value, "to": tr.target.value})
                if not ok:
                    # Gate doctrine: stop and flag. No confident output, no proceed.
                    if "gate_fail" in self.cfg.escalate_to_human_on and "gate_fail" not in st.flags:
                        st.flags.append("gate_fail")
                    status = HALTED_FLAGGED
                    reason = f"gate {tr.gate} failed {phase.value}->{tr.target.value}: {detail}"
                    self.chain.log("gate_fail", {"gate": tr.gate, "detail": detail,
                                                 "from": phase.value, "to": tr.target.value})
                    break
            if tr.kind == "recursion":
                if st.data["_wetlab_rounds"] >= self.cfg.max_wetlab_rounds:
                    status, reason, phase = self._escalate(
                        st, [f"loop_guard:max_wetlab_rounds={self.cfg.max_wetlab_rounds}"], phase,
                        flag=False)
                    break
            self.chain.log("transition", {"from": phase.value, "to": tr.target.value,
                                          "gate": tr.gate, "kind": tr.kind})
            phase = tr.target
            if phase == Phase.HUMAN_GATE:
                # Terminal for the FSM: gates passed, the human now owns the
                # decision. The Attending stops; it never self-emits.
                self.chain.log("phase_enter", {"phase": phase.value})
                status = AWAITING_HUMAN
                break
        else:
            status, reason, phase = self._escalate(st, ["safety:max_steps_exceeded"], phase,
                                                   flag=False)
        head = self.chain.chain_head(self.chain.path)
        self.chain.log("case_result", {"status": status, "phase": phase.value,
                                       "rounds": st.data["_wetlab_rounds"],
                                       "flags": list(st.flags), "emitted": False,
                                       "chain_head_before_result": head})
        return RunResult(
            case_id=self.case_id, status=status or "UNKNOWN", phase=phase.value,
            rounds=st.data["_wetlab_rounds"], flags=list(st.flags), emitted=False,
            awaiting_human=status in (AWAITING_HUMAN, ESCALATED),
            escalation_reason=reason, artifacts=st.data,
            chain_path=str(self.chain.path),
            chain_head=self.chain.chain_head(self.chain.path))

    def _pick(self, cands, st, phase):
        """Declarative branch pick: first `when` that matches; unconditional fallback."""
        fallback = None
        for t in cands:
            if t.when is not None:
                if WHEN[t.when](st):
                    return t
            else:
                fallback = t
        return fallback

    def _escalate(self, st, esc, phase, flag=True):
        reason = "escalate: " + "; ".join(str(e) for e in esc)
        if flag:
            for e in esc:
                if e not in st.flags:
                    st.flags.append(str(e))
        self.chain.log("escalation", {"reason": reason, "from_phase": phase.value,
                                      "flags": list(st.flags)})
        return ESCALATED, reason, Phase.HUMAN_GATE
