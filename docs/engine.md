# Engine guide for contributors and agents

[Home](../README.md) / [Runbook](RUNBOOK.md) / Engine guide

## Choose the right component

| Task | Entry point | Boundary |
| --- | --- | --- |
| Compare readings or display an MRI | [Offline example](../examples/README.md) | Browser-only. No account, upload or scoring model. |
| Work on the personal record | [Portal](../portal/README.md) | Independent Python application. Not the case runtime. |
| Assess a public variant | [Variant core](../acmg-core/README.md) | Research classification and disposition are separate outputs. |
| Coordinate case stages | [Runtime](../spine/runtime/runtime/engine.py) · [Transition table](../lanes/l4-swarm/attending/fsm.py) | Persistent case state. A completed stage is not permission to proceed. |
| Trace a sequencing handoff | [Research tools](architecture.md#research-tools) | The separate omics repository is not installed by this checkout. Do not assume every handoff file is a CLI input. |

## Variant evidence path

1. [Attending](../acmg-core/balm/attending.py) starts a case and gathers evidence. The [retriever](../acmg-core/balm/evidence.py) extracts individual evidence items. Population frequency, a prediction and a reference classification are different kinds of information.
2. [Grounded rules](../acmg-core/balm/grounded.py) produce candidate criteria. The [verification layer](../acmg-core/balm/spine.py) checks support before a criterion can count. A model proposal does not become evidence by repetition.
3. The [moderator](../acmg-core/balm/moderator.py) applies [signed points](../acmg-core/balm/clinical_constants.py). The implemented bands are benign at −7 or below, likely benign from −6 through −1, uncertain from 0 through 5, likely pathogenic from 6 through 9, and pathogenic at 10 or above. The score is not a probability.
4. The [arbiter](../acmg-core/balm/arbiter.py) decides whether the evidence supports surfacing the classification. **Resolve** means present for review. **Escalate** means the current evidence or tier cannot settle it. **Refuse** means the engine cannot responsibly answer, for example because it retrieved no evidence. Preserve both the disposition and its reasons.

**Edge and Hub:** the default classification path is Edge. Hub can add further evidence, including gene or regional constraint, same-residue evidence and filtering frequencies. Optional sources may be unavailable. Incomplete evidence is never proof of absence. See [public data and limitations](public-data.md).

## What can leave the machine?

The variant core reads `BALM_LLM_BASE_URL` for its model service, `BALM_MYVARIANT_URL` for annotation requests and `BALM_REFERENCE_FASTA` for the optional indexed genome. Set them before importing the package. The annotation endpoint defaults to the public MyVariant.info service. Neither that setting nor an approved model endpoint controls all auxiliary Hub lookups. AutoPVS1 is an optional external GPLv3 dependency, not included in this distribution. Review its licensing and isolation requirements separately.

`--no-llm` disables deliberation, not database lookups. `BALM_OFFLINE=1` controls supported cache reads; it is not a firewall. A cache or log may contain query identifiers. Use a disposable environment with outbound traffic blocked for tests. Never send personal identifiers, private variants, reports or imaging to an external endpoint.

## Case state and resumption

Do not confuse the runbook’s R0–R9 checklist, the case runtime’s `Phase` enum and a separate omics pipeline’s stages. They are not interchangeable. The runtime uses the [bundled state machine](../spine/runtime/vendor/ATTRIBUTION.md), [workers](../spine/runtime/runtime/workers.py) and [event chain](../spine/runtime/runtime/chainlog.py). Some workers are scaffolds. A simulated transition is not a completed external procedure.

| Recorded state | Next action |
| --- | --- |
| `ready` | Confirm subject mode, consent, approved destinations and required inputs before a separately authorized start. |
| `running` | Observe the last committed transition. A crash can cause a phase to run again; reconcile side effects before any retry. |
| `awaiting_human` | Distinguish an ordinary review from an escalation using the gate record. Stop. Never write the human reply. |
| `halted_flagged` | Preserve the failed predicate and evidence references. Investigate before retrying. |
| `revoked` | Stop processing. Do not issue a replacement grant or treat a prior approval as current. |

## Test from the repository root

Use Python 3.12 in a dedicated environment. The installation step may contact your package index. The following checks use local fixtures and block ordinary network sockets. They do not run a clinical case.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install pytest pytest-socket httpx 'pydantic>=2.6'
(cd acmg-core && BALM_OFFLINE=1 ../.venv/bin/python -B -m pytest -p no:cacheprovider --disable-socket -q -rs tests)
(cd spine/runtime && ../../.venv/bin/python -B -m pytest -p no:cacheprovider --disable-socket --allow-unix-socket -q tests/test_units.py)
```

The variant tests that require an external GRCh38 reference skip when it is absent. Report skips separately. Never install the portal and the variant core together: both import as `balm`. The portal uses its own [environment and configuration](self-hosting.md).
