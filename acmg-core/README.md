# BALM variant evidence core

[Home](../README.md) / [Engine guide](../docs/engine.md) / Variant evidence

BALM assembles variant evidence for human review. It produces a **classification** and a separate **decision about whether the evidence is sufficient**. A classification from the scoring rules is not, on its own, a recommendation or a diagnosis.

## Start with the offline tests

Use a separate Python 3.12 environment. Both this project and the portal use the package name `balm`. From `acmg-core/`:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]' pytest-socket
BALM_OFFLINE=1 .venv/bin/python -B -m pytest --disable-socket -p no:cacheprovider -q -rs tests
```

Installation may contact the package index. The tests use fixtures; tests that need an external reference genome skip if it is unavailable. The [ingest validator](balm/ingest_validator.py) uses an indexed GRCh38 FASTA when supplied. A skipped check is not a match.

## Read the decision path

[Retrieval](balm/evidence.py) → [Grounded criteria](balm/grounded.py) → [Evidence checks](balm/spine.py) → [Scoring](balm/moderator.py) → [Disposition](balm/arbiter.py)

[Attending](balm/attending.py) coordinates this path. The arbiter may **resolve**, **escalate** or **refuse**. Preserve the reasons and cited evidence. A missing lookup is not a benign result. The additional [Hub work](HUB_ROADMAP.md) includes optional dependencies and proposals; not every feature is available in every environment.

The [CLI](balm/cli.py) exposes `classify`, `eval`, `dms-eval` and `ingest`. `--no-llm` does **not** block evidence lookups. The [configuration](balm/config.py) reads environment variables at import time. Use public identifiers only; queries, cache keys and logs can contain the input. Never load a private case into these examples.

## Read the benchmarks before citing them

- [Public sources and calibration limits](../docs/public-data.md) — what each source can establish.
- [ClinVar comparison](BENCHMARK.md) — report exclusions and resolution rate alongside agreement.
- [BRCA1 assay comparison](BENCHMARK_DMS.md) — experimental proxies, not clinical outcomes.
- [Scoring references](CLINICAL_CONSTANTS.md) and [packaged reference tables](balm/reference/) — the exception list and frequency table are incomplete seeds.

These are historical research results. The offline unit tests do not reproduce either benchmark or establish clinical performance.
