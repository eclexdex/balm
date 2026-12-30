# Architecture and source map

[Home](../README.md) / [Guides](README.md) / Architecture

BALM has two browser entry points. **The portal** is the personal workspace shown in the screenshots. **The case shell** is a separate interface for the case services. Starting one does not start the other.

## Personal workspace

```text
Browser → Portal application → Account, consent and audit history
             ├── Records, labs, imaging and timeline
             ├── Local database and stored documents
             └── Configured services for AI, speech and literature
```

Start with the [portal guide](../portal/README.md). For a short trace, follow the [Labs page](../portal/static/lanes/labs/page.js) into [Lens](../portal/static/lanes/labs/lens.js), then [the comparison rules](../portal/static/lanes/labs/lens-model.js) and [their tests](../portal/tests/js/labs/lens.test.mjs).

## Case services

The [case service guide](../spine/README.md) maps the six services to their entry points. The [case store](../casestore/README.md) provides Medplum for FHIR resources, Orthanc for DICOM studies and PostgreSQL. It is not a drop-in replacement for the portal’s account database.

| Concern | Implementation | What to inspect |
| --- | --- | --- |
| Entry and permissions | [Door](../spine/door/) · [Consent](../spine/consent/) | Session handoff, grants and revocations |
| Intake | [Interview](../spine/interview/) · [Records](../spine/records/) | Questions, document routing and observations |
| Review | [Runtime](../spine/runtime/) · [Shell](../spine/shell/) | Stage transitions, event history and the human decision |
| Speech | [Voice adapter](../conversations/speech/) | Separate configuration for speech processing |

## Research tools

- [Variant evidence](../acmg-core/README.md) contains the ACMG/AMP-style classification code and benchmarks. Its Python package and the portal package share the name `balm`; install them in **separate environments**.
- [Review orchestration](../lanes/l4-swarm/) models how reviewers coordinate. [Document processing](../lanes/l6-records/) contains OCR and mapping utilities.
- [Nextflow workflows](../lanes/l2-pipelines/) are separate from the companion omics engine, which is maintained separately and is not distributed in this package. Neither is required for the portal tour.

## What each check establishes

**Lens** compares two eligible values and can match a selected fact to an exported observation. **Case history** records events for review; internal consistency alone does not establish authorship. **The source certificate** covers one archived software snapshot, not personal records or later commits.

[Case review](case-review.md) · [Self-hosting](self-hosting.md) · [Source certificate](../CERTIFICATE.md)
