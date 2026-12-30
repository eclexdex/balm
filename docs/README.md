# BALM guides

[Home](../README.md) / Guides

**New here?** [Tour the portal](screenshots/README.md) in your browser, or [run the offline example](start.md) to compare fictional lab values and explore a separate public MRI.

## Choose a task

| I want to… | Start here |
| --- | --- |
| Compare reports and check a FHIR export | [First run](start.md) |
| Explore image contrast | [Imaging exercise](start.md#explore-the-image) |
| Request records, correct an error or draft a complaint | [Patient advocacy and sample letter](advocacy.md) |
| Inspect or rebuild the download | [Example source](../examples/README.md) |
| See what the person using BALM sees | [Portal walkthrough](screenshots/README.md) |
| Find the frontend, services or research code | [Architecture and source map](architecture.md) |
| Understand the steps before a human review | [Case review](case-review.md) |
| Plan a private installation | [Self-hosting checklist](self-hosting.md) |
| Prepare an agent handoff | [Agent instructions](../AGENTS.md) · [Runbook](RUNBOOK.md) · [Engine guide](engine.md) |
| Inspect calibration and benchmarks | [Public data and limitations](public-data.md) |
| Check original snapshot identifiers | [Source certificate](../CERTIFICATE.md) |
| Report a problem or propose a change | [Contributing](../CONTRIBUTING.md) · [Security](../SECURITY.md) |

## Engineering references

These are design records and operator notes. Some describe a specific installation, historical decisions or planned work. Use the source and its tests to confirm behavior for your revision.

- **Portal:** [Source and tests](../portal/README.md) · [Deployment kit](../portal/deploy/README-DEPLOY.md)
- **Case services:** [Service contract](CONTRACT-SPINE.md) · [Entry interfaces](INTERFACES.md) · [R0–R9 runbook](RUNBOOK.md)
- **Research:** [Variant evidence](../acmg-core/README.md) · [Benchmark notes](../acmg-core/BENCHMARK.md)
