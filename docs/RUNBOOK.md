# BALM agent runbook

[Home](../README.md) / [Agent instructions](../AGENTS.md) / Runbook

**Purpose:** prepare a reproducible review without speaking for the person whose records are involved. The public workflow uses synthetic cases. The separately documented [public MRI](../examples/mri/README.md) is a display fixture, not part of the lab case or a clinical evaluation.

## Start with the task

- **First look:** open [the offline demo](../examples/BALM.html). No service or model setup is necessary.
- **Code change:** identify the owning component in the [engine guide](engine.md), isolate its environment and reproduce the failure with an invented fixture.
- **Benchmark:** identify the [reference source](public-data.md), tier, exclusion rules and eligible denominator before running anything.
- **Case preparation:** use the checklist below. A real case requires a separate authorized environment, not this repository or a public issue.

## Ten checkpoints

R0–R9 describe review responsibilities, not CLI commands. Record what passed and what is still missing. Do not infer authorization from the presence of a file.

| Stage | What the agent checks | Stop if… |
| --- | --- | --- |
| **R0 · Inventory** | Establish the authorized scope. Inventory inputs in an isolated working area outside Git. Keep filenames and digests there. | Ownership, scope or a file count is uncertain. |
| **R1 · Seal** | Freeze the answer key and reference questions independently, before extraction. Keep labels separate from model inputs. | The test document itself supplied the answer key or the key was changed after scoring. |
| **R2 · Mode** | Check subject mode, current consent and permitted destinations at each boundary. Recheck on resume and before outbound work. | A mode, permission or destination is absent, stale or ambiguous. |
| **R3 · Route** | Exercise the [intake adapter](../spine/records/intake_gateway.py) with supported and unsupported examples. Confirm file type, parser and error behavior. | A stub is mistaken for storage or an unsupported format silently succeeds. |
| **R4 · Extract** | Compare raw extraction and confirmed observations separately against the sealed reference. Count missing, extra and conflicting fields. | A conflict would silently become a confirmed observation. |
| **R5 · Check sources** | Compare retrieved references with the independent question set. Record coverage, rank and empty results. | A claim cannot be traced to a source. Do not fill a gap from memory. |
| **R6 · Rehearse** | Run a fictional case of the same shape. Check rejection, revocation, interruption and escalation as well as success. | The rehearsal needs a real identity, private file or live credential. |
| **R7 · Stage** | Prepare a short operator handoff: prerequisites, revision, checks run, expected next state, rollback and unresolved limits. | A required dependency or changed configuration has not been checked. |
| **R8 · Inspect** | Walk the UI at desktop and phone widths. Test keyboard access, long labels, missing evidence, an export mismatch and the wrong account. | A display hides uncertainty, leaks across accounts or reports success after a failed check. |
| **R9 · Hand off** | Present evidence and unresolved questions. The person answers the interview, signs consent and makes the final decision. | An agent is asked to supply any of those three acts. |

R1 precedes R4 and R5. R2 and R3 are reusable capabilities, **not checks to skip**. R6 must succeed before staging. A simulated rehearsal is not proof of a real person’s consent.

## Engine preflight

Read [the engine guide](engine.md) before running code. `BALM_MYVARIANT_URL` defaults to an external annotation service; `BALM_LLM_BASE_URL` selects the model service. `--no-llm` is not an offline switch. Run the documented network-blocked tests first. An optional external tool, a missing reference genome or an incomplete cache is a reason to report a gap, not to substitute a result.

## When a run stops

Read the [state guide](engine.md#case-state-and-resumption) and the last committed event. A retry can repeat a side effect. Never forge a gate reply, lower a threshold or change subject mode to turn a failure into a pass. If consent is revoked, stop. If the evidence is incomplete, label it incomplete.

## Minimal handoff

```text
Revision and component:
Fixture class: synthetic / documented public reference
Command and environment:
Passed / failed / skipped / not run:
Evidence and known limitations:
Next human action or stop reason:
```

Keep reports outside the working tree. Share aggregate counts only; omit names, exact case values, host details, raw prompts, tokens and record identifiers. For a disclosure concern, follow the [security policy](../SECURITY.md).
