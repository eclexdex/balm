# Case service contract

[Guides](README.md) / [Runbook](RUNBOOK.md) / Service boundaries

A session identifies a person. A consent record authorizes specific uses. A case tracks work. **None substitutes for the others.** This service set is separate from the [personal records portal](../portal/README.md).

## Ownership

| Boundary | Responsible component | Acceptance check |
| --- | --- | --- |
| Browser session | [Door](../spine/door/app.py) | Session scope resolves to the expected fictional subject; a second session cannot claim the first subject’s state. |
| Permission | [Consent store](../spine/consent/app/store.py) | The current grant covers the requested action. A link or past approval alone is insufficient. |
| Interview | [Interview service](../spine/interview/interview/server.py) | Preserve the person’s answers. Never manufacture missing answers. |
| Records | [Intake gateway](../spine/records/intake_gateway.py) | Check media support and validation; retain source references when mapping observations. |
| Execution | [Case store](../spine/runtime/runtime/casestore.py) and [engine](../spine/runtime/runtime/engine.py) | Validate the case and allowed transition. Reject a mismatched subject or invalid state. |
| Review | [Human gate](../spine/runtime/runtime/humangate.py) and [shell](../spine/shell/) | Distinguish a pending decision, an escalation, a flagged halt and a revocation. |

## Safety invariants

Use synthetic fixtures for development. Check mode and destination before starting work and again after a restart. Service credentials stay in the operator’s secret store, never in a browser session, API example, log, issue or commit. A service on a private network still needs access controls. Inspect the actual deployment before trusting a route.

Do not treat an API success as completion of downstream processing. Verify the next state, evidence and outstanding human action. A case in `ready` is not `resolved`. Retries must reconcile existing artifacts before repeating work.

[Entry interfaces](INTERFACES.md) · [Runtime states](engine.md#case-state-and-resumption) · [Component setup](self-hosting.md)
