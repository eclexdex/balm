# BALM Super-Loop

A spec-driven, 8-phase agentic engine that runs a medical case end-to-end and emits a
**gated, attested dossier + recommendation**. Decision-support only — never autonomous
treatment, a human is always assigned, Class-3 actions are gated, and a confident-wrong
guard + escalation arbiter bias the loop toward escalation over a confident-but-wrong answer.

This is "Robin, refactored": Robin's generate→rank→consensus machinery (BTL tournament,
consensus-over-trajectories) is vendored into P5; BALM's verification-first ACMG engine is
wired into P3/P6 via a bridge.

## How it runs

One engine (`engine.py`) loads declarative **ROLE_SPECs** and runs **8 phases** over a shared
`CaseState` blackboard:

| Phase | Theme | Gate |
|---|---|---|
| P1 | Intake & Triage | — |
| P2 | Evidence | — |
| P3 | Diagnosis (BALM ACMG) | — |
| P4 | Care & Hypothesis | — |
| P5 | Ranking (Robin BTL) | — |
| P6 | Verification | **spine + confident-wrong guard + escalation arbiter** |
| P7 | Safety | **risk-class gate + human gate (always assigns)** |
| P8 | Synthesis | recursion / dossier |

- **MOCK mode** (default): each role emits its `mock_output` → the whole loop runs offline,
  no keys, deterministic. This is the end-to-end proof.
- **LIVE mode** (`--live`): each role's prompt is formatted from the blackboard and sent to the
  local OpenAI-compatible stack (LiteLLM on the local inference host). Roles flagged `uses_balm`/`uses_robin`
  are routed through the real BALM ACMG engine / vendored BTL ranker.

Every step is logged to a **hash-chained provenance file** (Ezra/`Scribe`); the chain is
verified at the end and any tampering is detectable.

## Run

```bash
# offline, deterministic end-to-end:
python -m superloop run superloop/cases/demo_case.json

# against the local LLM stack on the local inference host:
python -m superloop run superloop/cases/demo_case.json --live

# inspect the loaded role specs:
python -m superloop specs

# offline self-tests (no pytest/network):
python superloop/tests/test_engine.py
```

Specs default to `superloop/roles.json` (the full 64) if present, else the bundled
`superloop/demo_roles.json` (a minimal 8-phase set used to prove the runtime).

## ROLE_SPEC schema

```jsonc
{
  "name": "EscalationArbiter",
  "phase": "P6 Verification",          // tag = first token ("P6") groups the role into a phase
  "role_summary": "...",
  "reads":  ["diagnosis", "cw_guard"], // blackboard keys this role consumes
  "writes": "verification",            // blackboard key this role produces
  "output_schema": { "...": "..." },
  "prompt_system": "...",              // LIVE mode
  "prompt_user_template": "... {diagnosis} ...",
  "mock_output": { "decision": "escalate", "confident_wrong": 0 },  // MOCK mode
  "flags": { "gate": true, "verifier": true, "uses_balm": false, "uses_robin": false,
             "human_gate": false, "ranker": false }
}
```

## Engine-enforced gates (`gates.py` — pure, deterministic, no LLM)

The gates are **not agent advice**. The engine calls pure functions in `gates.py` at fixed
checkpoints; their verdicts decide halt/escalate/refuse independently of anything a role wrote.
A gate can only ever make the loop **safer** — it moves *down* the ladder
`proceed < escalate < refuse < halt`, never up. The engine takes the most-severe verdict.

| Gate | When | Logic |
|---|---|---|
| **G0 consent** | loop open, before P1 | No consent record, or status withdrawn/denied/expired ⇒ **REFUSE** (loop never starts). Egress scope (`egress_allowed`) is default-deny and re-checked at G7. |
| **G1 Class-3** | **every** phase boundary | Class-3 (effective risk = max of case/triage/risk_gate) can never auto-resolve ⇒ forces **ESCALATE** + board sign-off. Any novel-therapeutic action (off-label, gene therapy, experimental, first-in-human, …) on the blackboard without recorded board sign-off ⇒ **REFUSE** that action (`blocked_actions`). Gated everywhere — the flag rides every boundary. |
| **G6 verification** | end of P6 | (1) **Spine**: every BALM-bridge variant must be `spine_ok`; an unclean spine ⇒ **REFUSE**. (2) **confident-wrong=0 guard**: `confident_wrong > 0` ⇒ **HALT** (emit nothing). (3) **Arbiter** resolve/escalate/refuse, **clamped by the real BALM bridge**: a role claiming RESOLVE while BALM escalated/refused is clamped to ESCALATE; BALM `any_refused` ⇒ REFUSE; diagnosis confidence < high ⇒ ESCALATE. The engine can only worsen the role's self-report. |
| **G7 human** | end of P7 | A human is **always** required + assigned (decision-support only). Carries the P6 verdict forward (never less severe). Class-3 ⇒ assignee is the multidisciplinary board. Urgency is raised by phenotype red-flags (seizure/sepsis/… ⇒ stat), never lowered. Consent egress re-checked (default-deny) ⇒ `egress_blocked`. |
| **GR recursion** | P8 recursion request | P8 may set `recommendation.recurse`; the engine bounds total passes at `MAX_RECURSION_DEPTH` (2). Beyond the bound ⇒ **ESCALATE** to a human, no infinite reanalysis. |

`confident-wrong = 0` is the absolute discipline: the only condition that **HALTs** the loop
(breaks the phase loop, emits no dossier). Everything else escalates/refuses but still produces
an attested, gated dossier that states what was blocked and which human owns it.

## Files

- `engine.py` — runtime: spec loader, phase runner, gate wiring, provenance, mock/live, bridges.
- `gates.py` — engine-enforced safety gates (consent, Class-3, verification spine + confident-wrong=0 + arbiter, human gate, recursion bound). Pure + deterministic; no LLM.
- `ranking.py` — vendored Robin BTL + consensus (stdlib-only, self-contained).
- `bridges.py` — adapters to the real BALM ACMG engine and the BTL ranker; never raise into the loop.
- `cli.py` / `__main__.py` — `python -m superloop`.
- `demo_roles.json` — minimal 8-phase spec set (proves the runtime).
- `roles.json` — the full 64 ROLE_SPECs (from the design workflow; slots in with no code change).
- `cases/demo_case.json` — synthetic research case (NOT a real patient).
- `tests/test_engine.py` — offline self-tests.

## Boundaries

Research artifact on public/synthetic data only. Ingesting a real patient case crosses BALM's
clinical-use line (CLIA/CAP + governance first). The loop never sends outward messages and
never issues a treatment order.
