# Case services

[Home](../README.md) / [Architecture](../docs/architecture.md) / Case services

Start with the [case walkthrough](../docs/case-review.md). The services below coordinate a review. The [personal portal](../portal/README.md) has its own entry point.

| Service | Responsibility | Inspect before running |
| --- | --- | --- |
| [Door](door/) | Session discovery and handoff | [Runner](door/run.sh) · [Interfaces](../docs/INTERFACES.md) |
| [Consent](consent/) | Permission history and revocation | [Runner](consent/run.sh) |
| [Interview](interview/) | Questions and structured responses | [Runner](interview/run.sh) |
| [Records](records/) | Intake, extraction and mapping | [Runner](records/run.sh) |
| [Runtime](runtime/) | Stage transitions and the human decision | [Engine](runtime/runtime/engine.py) · [Decision handling](runtime/runtime/humangate.py) |
| [Shell](shell/) | Browser controls for a case | [Server](shell/server.py) · [Browser source](shell/src/) |

## Offline checks and runtime dependencies

Use `runtime/requirements.txt` for the API dependencies. The runtime includes pinned copies of its three state-machine modules under `runtime/vendor/`; compare the source digests in [their attribution file](runtime/vendor/ATTRIBUTION.md). The service does not provision external adapters or a sequencing engine. Supply approved integration paths separately. No host-sync script is needed for unit tests.

The Door, Interview and Runtime `tests/test_all.sh` entry points run local checks only. Set `BALM_TEST_PYTHON` to an absolute interpreter path with that component’s dependencies. Install `pytest` and `pytest-socket` for Door and Runtime, and `interview/requirements.txt` for Interview. Live service checks require separate authorization.

## Before starting a service

These are operator scripts, not portable installers. For example, Door expects a private environment file under the operator’s home directory, while the [runtime runner](runtime/run.sh) takes a lifecycle action. Review each runner’s paths, credentials, interpreter and endpoint assumptions against the [service contract](../docs/CONTRACT-SPINE.md). Use synthetic data and a separate test store. Never copy live environment files into the checkout.

[Storage](../casestore/README.md) · [R0–R9 runbook](../docs/RUNBOOK.md) · [Developer checks](../docs/start.md#test-the-portal)
