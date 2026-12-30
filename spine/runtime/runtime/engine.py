"""Resumable attending stepper: drives one case through the vendored l4 FSM.

Same semantics as l4-swarm attending.py (gate doctrine, loop_guard, escalation triggers,
HUMAN_GATE terminal, emitted always False) but every step is PERSISTED so the daemon survives
restarts: runs/<case_id>/state.json (atomic write-temp-rename) holds the next phase to execute,
the CaseState data/flags, and the step/round counters. A crash mid-phase re-executes that phase
on resume (chain shows run_resume); counters are only committed with the step.

Case status mapping (contract enum):
  FSM AWAITING_HUMAN -> status awaiting_human, inbox gate "awaiting_human"
  FSM ESCALATED      -> status awaiting_human, inbox gate "escalation"
  FSM HALTED_FLAGGED -> status halted_flagged, inbox gate "halted_flagged"
  consent revoked    -> status revoked (no inbox record: the subject decided, nothing to ask)
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Callable, Dict, Optional

from vendor.config import SwarmConfig
from vendor.fsm import GATES, TABLE, WHEN, CaseState, Phase

from . import humangate
from . import covenant
from .casestore import CaseStore, now_iso, subject_mode
from .chainlog import LaneChain
from .settings import Settings
from .workers import WorkerCtx, consent_recheck, default_workers, write_json

GENOME_PHASES = (Phase.P2_SUBTRACT, Phase.P3_INTERPRET)
RUNNER_VERSION = "spine-runtime/0.1.0"
MAX_RESUMES = 5


def load_cfg(path: Path) -> SwarmConfig:
    if Path(path).exists():
        return SwarmConfig.from_json(path)
    return SwarmConfig()


class Engine:
    def __init__(self, settings: Settings, store: CaseStore, chain: LaneChain,
                 cfg: Optional[SwarmConfig] = None,
                 workers: Optional[Dict[Phase, Callable[[WorkerCtx], dict]]] = None):
        self.s = settings
        self.store = store
        self.chain = chain
        self.cfg = cfg or load_cfg(settings.cfg_path)
        self.workers = dict(default_workers())
        if workers:
            self.workers.update(workers)
        self.current: dict = {"case_id": None, "phase": None}
        self._head: Optional[str] = None

    # ------------------------------------------------------------------ persistence
    def run_dir(self, case_id: str) -> Path:
        d = self.s.runs_dir / case_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def bundle(self, case_id: str) -> dict:
        p = self.s.runs_dir / case_id / "bundle.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def load_state(self, case_id: str) -> Optional[dict]:
        p = self.s.runs_dir / case_id / "state.json"
        return json.loads(p.read_text()) if p.exists() else None

    def save_state(self, case_id: str, doc: dict) -> None:
        doc["saved_ts"] = now_iso()
        write_json(self.s.runs_dir / case_id / "state.json", doc)

    def log(self, case_id: str, event: str, payload: dict) -> dict:
        rec = self.chain.append(case_id, event, payload)
        self._head = rec["hash"]
        return rec

    def _touch_case(self, case_id: str, **fields) -> dict:
        return self.store.update(case_id, fsm_chain_head=self._head, **fields)

    # ------------------------------------------------------------------ claim + run
    def claim(self, case_id: str) -> bool:
        with self.store.lock:
            c = self.store.load(case_id)
            if not c or c["status"] != "ready":
                return False
            self.log(case_id, "case_claim", {"runner": RUNNER_VERSION, "pid": os.getpid()})
            self._touch_case(case_id, status="running", phase=Phase.P0_INTAKE.value)
            return True

    def run_case(self, case_id: str) -> str:
        case = self.store.load(case_id)
        if case is None or case["status"] != "running":
            return case["status"] if case else "missing"
        # ANKLE-GATE round 4: for a real-subject case, assert the covenant BEFORE any phase worker
        # runs - before any LLM probe, BALM child, or literature call could open a socket. A
        # violation halts the case with a gate record; nothing is emitted.
        sm = subject_mode(case)
        cov = covenant.assert_case_endpoints(self.s, sm)
        self.log(case_id, "covenant_check",
                 {"subject_mode": sm, "ok": cov["ok"], "checked": cov["checked"],
                  "violation": cov.get("violation"), "allowlist": cov.get("allowlist")})
        if not cov["ok"]:
            v = cov["violation"]
            reason = (f"covenant_local_only: real-subject case may not reach non-local model "
                      f"endpoint {v['endpoint']} ({v['host']}); allowlist={v['allowlist']}. "
                      f"No connection was opened, nothing was emitted. To add a local host: set "
                      f"\"local_allowlist\" in cfg.json (or RUNTIME_LOCAL_ALLOWLIST) and restart.")
            st0 = CaseState(case_id)
            st0.data = {"_wetlab_rounds": 0, "p5_runs": 0}
            st0.flags = ["covenant_violation"]
            doc0 = {"case_id": case_id, "attempt": 1, "data": dict(st0.data), "flags": list(st0.flags),
                    "steps": 0, "done": False, "resumes": 0, "replies_seen": []}
            return self._finish_halted(case_id, st0, Phase.P0_INTAKE, "covenant_local_only",
                                       reason, doc0)
        bundle = self.bundle(case_id)
        doc = self.load_state(case_id)
        # LEAD-INTEGRATION fix (ERRATA-2 §5): reply sha dedupe MUST survive a fresh attempt, else the
        # same retry reply is re-applied at every later gate -> infinite loop + inbox spam (measured
        # 2026-11-03 09:15Z on BS-20261103-163f, attempts 2..5).
        prior_seen = list((doc or {}).get("replies_seen", []))
        max_rounds = int(self.cfg.max_wetlab_rounds)
        if isinstance(bundle.get("max_wetlab_rounds"), int) and 1 <= bundle["max_wetlab_rounds"] < max_rounds:
            max_rounds = bundle["max_wetlab_rounds"]          # bundles may only TIGHTEN the guard
        st = CaseState(case_id)
        resumes = 0
        if doc is None or doc.get("done"):
            st.data = {"_wetlab_rounds": 0, "p5_runs": 0}
            phase, steps = Phase.P0_INTAKE, 0
            attempt = (doc or {}).get("attempt", 0) + 1
            self.log(case_id, "run_start", {"attempt": attempt, "start_phase": phase.value,
                                            "max_wetlab_rounds": max_rounds,
                                            "escalate_to_human_on": list(self.cfg.escalate_to_human_on),
                                            "runner": RUNNER_VERSION})
        else:
            st.data, st.flags = doc["data"], doc["flags"]
            phase, steps, attempt = Phase(doc["phase"]), int(doc["steps"]), int(doc.get("attempt", 1))
            resumes = int(doc.get("resumes", 0)) + 1
            self.log(case_id, "run_resume", {"attempt": attempt, "phase": phase.value, "steps": steps,
                                             "rounds": st.data.get("_wetlab_rounds", 0), "resumes": resumes})
            if resumes > MAX_RESUMES:     # crash-loop guard: never re-run a poisoned phase forever
                doc.update(resumes=resumes)
                return self._finish_halted(case_id, st, phase, None,
                                           f"crash-loop guard: {resumes - 1} resumes at {phase.value}", doc)
        doc = {"case_id": case_id, "attempt": attempt, "phase": phase.value, "data": st.data,
               "flags": st.flags, "steps": steps, "done": False, "resumes": resumes,
               "replies_seen": prior_seen}
        self.save_state(case_id, doc)
        run_dir = self.run_dir(case_id)

        def ctx_for(c: dict) -> WorkerCtx:
            return WorkerCtx(settings=self.s, case=c, bundle=bundle, state=st, run_dir=run_dir,
                             chain=self.chain, log=lambda e, p: self.log(case_id, e, p))

        while True:
            self.current = {"case_id": case_id, "phase": phase.value}
            if phase == Phase.HUMAN_GATE:      # resumed after a crash between transition and finish
                return self._finish_human(case_id, st, phase, "awaiting_human", None, doc)
            if steps >= self.s.max_steps:
                return self._finish_human(case_id, st, phase, "escalation",
                                          "escalate: safety:max_steps_exceeded", doc)
            esc = [f for f in st.flags if f in self.cfg.escalate_to_human_on and f != "gate_fail"]
            if esc:
                return self._finish_human(case_id, st, phase, "escalation",
                                          self._escalate(case_id, st, esc, phase), doc)
            case = self.store.load(case_id)
            if phase in GENOME_PHASES:
                r = self._recheck(case_id, ctx_for(case), phase, phase, doc)
                if r is not None:
                    return r
            worker = self.workers[phase]
            self.log(case_id, "phase_enter", {"phase": phase.value, "rounds": st.data["_wetlab_rounds"],
                                              "step": steps})
            self._test_delay(bundle, phase)
            if phase == Phase.P5_WETLAB:
                st.data["_wetlab_rounds"] += 1
                st.data["p5_runs"] = st.data["_wetlab_rounds"]
            try:
                art = worker(ctx_for(case)) or {}
            except covenant.CovenantViolation as e:
                # ANKLE-GATE: an egress site refused mid-run (config drift, not preflight). Halt
                # with the covenant gate name so the inbox names the fix; nothing was emitted.
                art = {"worker_exception": f"CovenantViolation: {e}", "flags": ["covenant_violation"],
                       "covenant_violation": {"endpoint": e.endpoint, "host": e.host,
                                              "allowlist": e.allowlist}}
            except Exception as e:  # noqa: BLE001 - a crashed worker is a flagged halt, never a pass
                art = {"worker_exception": f"{type(e).__name__}: {e}", "flags": ["worker_exception"]}
            st.merge(art)
            self.log(case_id, "worker_result", {"phase": phase.value, "artifact_keys": sorted(art.keys()),
                                                "flags": list(art.get("flags", []))})
            if "consent_revoked" in st.flags:
                return self._finish_revoked(case_id, st, phase, doc, "consent revoked at P0 gate")
            if "covenant_violation" in art.get("flags", []):
                cv = art.get("covenant_violation") or {}
                return self._finish_halted(
                    case_id, st, phase, "covenant_local_only",
                    f"covenant_local_only: real-subject egress to {cv.get('endpoint', '?')} "
                    f"({cv.get('host', '?')}) refused mid-run; allowlist={cv.get('allowlist', [])}. "
                    f"No connection was opened, nothing was emitted.", doc)
            if "worker_exception" in art:
                return self._finish_halted(case_id, st, phase, None, f"worker exception at {phase.value}: "
                                           f"{art['worker_exception']}", doc)
            esc = [f for f in st.flags if f in self.cfg.escalate_to_human_on and f != "gate_fail"]
            if esc:
                return self._finish_human(case_id, st, phase, "escalation",
                                          self._escalate(case_id, st, esc, phase), doc)
            cands = TABLE.get(phase, [])
            tr = self._pick(cands, st)
            if tr is None:
                st.flags.append("no_transition_matched")
                return self._finish_halted(case_id, st, phase, None,
                                           f"no transition matched at {phase.value}", doc)
            if tr.gate:
                ok, detail = GATES[tr.gate](st)
                self.log(case_id, "gate_eval", {"gate": tr.gate, "ok": ok, "detail": detail,
                                                "from": phase.value, "to": tr.target.value})
                if not ok:
                    if "gate_fail" in self.cfg.escalate_to_human_on and "gate_fail" not in st.flags:
                        st.flags.append("gate_fail")
                    reason = f"gate {tr.gate} failed {phase.value}->{tr.target.value}: {detail}"
                    self.log(case_id, "gate_fail", {"gate": tr.gate, "detail": detail,
                                                    "from": phase.value, "to": tr.target.value})
                    return self._finish_halted(case_id, st, phase, tr.gate, reason, doc)
            if tr.kind == "recursion" and st.data["_wetlab_rounds"] >= max_rounds:
                reason = self._escalate(case_id, st, [f"loop_guard:max_wetlab_rounds={max_rounds}"],
                                        phase, flag=False)
                return self._finish_human(case_id, st, phase, "escalation", reason, doc)
            if tr.target == Phase.HUMAN_GATE:
                r = self._recheck(case_id, ctx_for(case), tr.target, phase, doc)
                if r is not None:
                    return r
            self.log(case_id, "transition", {"from": phase.value, "to": tr.target.value,
                                             "gate": tr.gate, "kind": tr.kind})
            phase = tr.target
            steps += 1
            doc.update(phase=phase.value, data=st.data, flags=st.flags, steps=steps)
            self.save_state(case_id, doc)
            self._touch_case(case_id, phase=phase.value)
            if phase == Phase.HUMAN_GATE:
                self.log(case_id, "phase_enter", {"phase": phase.value})
                return self._finish_human(case_id, st, phase, "awaiting_human", None, doc)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _pick(cands, st):
        fallback = None
        for t in cands:
            if t.when is not None:
                if WHEN[t.when](st):
                    return t
            else:
                fallback = t
        return fallback

    def _escalate(self, case_id, st, esc, phase, flag=True) -> str:
        reason = "escalate: " + "; ".join(str(e) for e in esc)
        if flag:
            for e in esc:
                if e not in st.flags:
                    st.flags.append(str(e))
        self.log(case_id, "escalation", {"reason": reason, "from_phase": phase.value,
                                         "flags": list(st.flags)})
        return reason

    def _test_delay(self, bundle: dict, phase: Phase) -> None:
        if self.s.test_hooks:
            d = (bundle.get("test_delay_s") or {}).get(phase.value)
            if d:
                time.sleep(float(d))

    def _recheck(self, case_id: str, ctx: WorkerCtx, before: Phase, at: Phase, doc: dict) -> Optional[str]:
        """Consent can be revoked at any time (append-only revocation). Re-run the contract
        intake_complete predicate before genome-touching phases and before the human gate."""
        g = consent_recheck(ctx)
        why = (g.get("response") or {}).get("reason") or g.get("error")
        self.log(case_id, "consent_recheck", {"before_phase": before.value,
                                              "intake_complete": g["intake_complete"],
                                              "http_status": g["http_status"],
                                              "consent_status": g.get("consent_status"),
                                              "reason": why})
        if g["intake_complete"]:
            return None
        if g.get("consent_status") == "revoked":
            return self._finish_revoked(case_id, ctx.state, at, doc,
                                        f"consent revoked (recheck before {before.value})")
        ctx.state.flags.append("consent_recheck_failed")
        return self._finish_halted(case_id, ctx.state, at, "intake_complete",
                                   f"consent recheck failed before {before.value}: {why}", doc)

    def _result(self, case_id, st, phase, status, reason) -> dict:
        return self.log(case_id, "case_result", {"status": status, "phase": phase.value,
                                                 "rounds": st.data.get("_wetlab_rounds", 0),
                                                 "flags": list(st.flags), "emitted": False,
                                                 "reason": reason})

    def _done(self, case_id, st, phase, doc, final: str, reason) -> None:
        doc.update(phase=phase.value, data=st.data, flags=st.flags, done=True, final=final,
                   reason=reason)
        self.save_state(case_id, doc)
        self.current = {"case_id": None, "phase": None}

    def _inbox(self, case_id: str, gate: str, question: str, evidence: list) -> dict:
        rec = humangate.build_record(now_iso(), case_id, gate, question, evidence, self.s.replies_dir)
        sha, appended = humangate.append_inbox(self.s.inbox_path, rec)
        self.log(case_id, "human_gate_record", {"gate": gate, "inbox": str(self.s.inbox_path),
                                                "line_sha256": sha, "appended": appended,
                                                "reply_file": rec["reply_file"]})
        return rec

    def _evidence(self, case_id: str, st: CaseState, result_hash: str) -> list:
        ev = [f"chain:{self.s.chain_path}#{result_hash}", f"case:{self.s.cases_dir / (case_id + '.json')}",
              f"state:{self.s.runs_dir / case_id / 'state.json'}"]
        for it in st.art("interpretations", []):
            if it.get("artifact"):
                ev.append(f"artifact:{it['artifact']}")
        syn = st.art("synthesis_artifact")
        if syn:
            ev.append(f"artifact:{syn['path']}")
        for rid in (st.art("lit_service", {}) or {}).get("ref_ids", [])[:3]:
            ev.append(f"lit:{rid}")
        return ev

    def _tag(self, case_id: str) -> str:
        """ANKLE-GATE: the inbox question must state what kind of case the human is deciding on.
        A real-subject case must never present itself as synthetic."""
        return "[REAL-SUBJECT]" if subject_mode(self.store.load(case_id) or {}) == "real" else "[SYNTHETIC]"

    def _finish_human(self, case_id, st, phase, gate, reason, doc) -> str:
        res = self._result(case_id, st, Phase.HUMAN_GATE, "awaiting_human", reason)
        tag = self._tag(case_id)
        if gate == "escalation":
            q = (f"{tag} Spine case {case_id} ESCALATED to the human gate at {phase.value}: "
                 f"{reason}. Rounds={st.data.get('_wetlab_rounds', 0)}, flags={st.flags}. Nothing was "
                 f"emitted. Decide: approve (accept as-is), reject, or retry; add notes.")
        else:
            arb = "; ".join(f"{a.get('variant')}: arbiter={a.get('arbiter')}, class={a.get('acmg_class')}"
                            + (f", LLM tokens={a.get('llm_tokens')}" if a.get("llm_tokens") else "")
                            for a in st.art("arbiter_summary", []))
            lit = st.art("lit_service", {}) or {}
            q = (f"{tag} Spine case {case_id} ({self.store.load(case_id)['patient_ref']}) completed "
                 f"P0-P7 with all gates passed ({st.data.get('_wetlab_rounds', 0)} wetlab-stub round(s)). "
                 f"BALM core: {arb or 'n/a'}. Literature: {lit.get('n_hits', 0)} hit(s). Adversary "
                 f"replay survived and chains attested. Nothing was emitted to anyone. Decide: approve "
                 f"(accept as a research summary) or reject; add notes.")
        self._inbox(case_id, gate, q, self._evidence(case_id, st, res["hash"]))
        self._touch_case(case_id, status="awaiting_human", phase=Phase.HUMAN_GATE.value)
        self._done(case_id, st, Phase.HUMAN_GATE, doc, "awaiting_human:" + gate, reason)
        return "awaiting_human"

    def _finish_halted(self, case_id, st, phase, gate_name, reason, doc) -> str:
        res = self._result(case_id, st, phase, "halted_flagged", reason)
        hint = ""
        if gate_name == "covenant_local_only":
            # ANKLE-GATE: name the blocked host and the operator path to add a local one.
            hint = (" To run this real-subject case, point the LLM gate at a LOCAL endpoint and "
                    "add its host:port to \"local_allowlist\" in cfg.json (or RUNTIME_LOCAL_ALLOWLIST), "
                    "then restart the runtime and reply retry. Non-local model endpoints can never "
                    "be allowlisted into a real case - that is the covenant, in code.")
        elif gate_name == "intake_complete":
            pref = self.store.load(case_id)["patient_ref"]
            ing = st.art("intake", {}) or {}
            said = (ing.get("consent_gate") or {})
            said = (said.get("response") or {}).get("reason") or said.get("error") or "n/a"
            if not ing.get("consent_recorded") or "consent_recheck_failed" in st.flags:
                hint = (f" Consent service said: {str(said)[:120]}. To proceed: record an active consent "
                        f"incl. genome_analysis for {pref} via the consent service e-sign flow, then reply retry.")
            if ing.get("bundle_errors"):   # ERRATA-2 §3: name missing runner inputs (e.g. interview)
                hint += f" Intake inputs incomplete: {'; '.join(map(str, ing['bundle_errors']))[:160]}."
        q = (f"{self._tag(case_id)} Spine case {case_id} HALTED (flagged) at {phase.value}: {reason}. The loop "
             f"stopped at the gate; no analysis past it, nothing emitted.{hint} Decide: retry (after "
             f"the cause is fixed) or reject; add notes.")
        self._inbox(case_id, "halted_flagged", q, self._evidence(case_id, st, res["hash"]))
        self._touch_case(case_id, status="halted_flagged", phase=phase.value)
        self._done(case_id, st, phase, doc, "halted_flagged", reason)
        return "halted_flagged"

    def _finish_revoked(self, case_id, st, phase, doc, reason) -> str:
        self.log(case_id, "consent_revoked", {"phase": phase.value, "reason": reason})
        self._result(case_id, st, phase, "revoked", reason)
        self._touch_case(case_id, status="revoked", phase=phase.value)
        self._done(case_id, st, phase, doc, "revoked", reason)
        return "revoked"

    # ------------------------------------------------------------------ human replies
    def poll_reply(self, case_id: str) -> Optional[str]:
        case = self.store.load(case_id)
        if not case or case["status"] not in ("awaiting_human", "halted_flagged"):
            return None
        reply, sha, err = humangate.read_reply(self.s.replies_dir, case_id)
        if sha is None:
            return None
        doc = self.load_state(case_id) or {"case_id": case_id, "attempt": 0, "done": True}
        if sha in doc.get("replies_seen", []):
            return None
        # ERRATA-2 §5: durable dedupe - every processed reply is archived as human_reply_<sha12>.json;
        # a byte-identical replay is a no-op even if state.json was rewritten by a fresh attempt.
        if (self.s.runs_dir / case_id / f"human_reply_{sha[:12]}.json").exists():
            return None
        doc.setdefault("replies_seen", []).append(sha)
        if err:
            self.log(case_id, "human_reply_invalid", {"reply_sha256": sha, "error": err})
            self.save_state(case_id, doc)
            return None
        kind = humangate.classify_decision(reply["decision"])
        write_json(self.s.runs_dir / case_id / f"human_reply_{sha[:12]}.json",
                   {"reply_sha256": sha, "decision": reply["decision"], "notes": reply["notes"],
                    "read_ts": now_iso(), "status_before": case["status"]})
        self.log(case_id, "human_reply", {"reply_sha256": sha, "decision": reply["decision"],
                                          "kind": kind, "notes_chars": len(reply["notes"]),
                                          "status_before": case["status"]})
        new = None
        if kind == "approve" and case["status"] == "awaiting_human":
            self.log(case_id, "case_resolved", {"by": "human_gate", "reply_sha256": sha})
            new = "resolved"
        elif kind == "reject" and case["status"] == "awaiting_human":
            self.log(case_id, "case_rejected", {"by": "human_gate", "reply_sha256": sha})
            new = "halted_flagged"
        elif kind == "retry":
            self.log(case_id, "human_retry", {"by": "human_gate", "reply_sha256": sha})
            doc["done"] = True        # next claim starts a fresh attempt from P0
            new = "ready"
        else:
            self.log(case_id, "human_reply_noop", {"kind": kind, "status": case["status"]})
        self.save_state(case_id, doc)
        if new:
            self._touch_case(case_id, status=new)
        return new
