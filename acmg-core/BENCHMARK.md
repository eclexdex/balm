# BALM Stage-1 benchmark — ClinVar with at least two review stars

**Date:** 2026-06-19 · **Mode:** deterministic (`--no-llm`) · **Truth:** ClinVar ≥2★

## Method
`scripts/build_benchmark.py` samples a **stratified, review-filtered** set from
MyVariant.info: 40 variants per significance class (Pathogenic, Likely pathogenic,
Benign, Likely benign, Uncertain), each restricted to review status ≥2★ ("multiple
submitters no conflicts", "reviewed by expert panel", "practice guideline"), sampled
across random query offsets (seed 42) to avoid single-gene clustering. 200 variants
total. The classifier never sees ClinVar; truth is re-derived at eval time from the
highest-reviewed RCV. P/LP→PATH, B/LB→BENIGN, VUS→VUS (clinically meaningful 3-bin).

## Headline results (n=190 scored; 10 dropped for conflicting/other truth)

| metric | value |
|---|---|
| **Confident-wrong** (resolved PATH↔BENIGN inverted) | **0 / 190** |
| **Concordance among resolved** | **15 / 15 = 100%** |
| True VUS correctly escalated | **38 / 38 = 100%** |
| Resolved | 15 (7.9%) |
| Escalated | 166 (87.4%) |
| Refused (no data) | 9 (4.7%) |

Resolved set: **3 Pathogenic** (all via simplified PVS1: LOF in a constrained gene,
points +8/+9) and **12 Benign** (all via BA1: common, points −8). Every one concordant.

## Interpretation — this is the thesis, not a shortfall

The cardinal safety metric is **zero confident-wrong across 190 expert-reviewed
variants**, with 100% concordance whenever the system chose to resolve, and 100% of
true VUS correctly escalated. The system never confidently mislabels.

The **low resolve yield (~8%)** is the honest capability envelope of *population +
in-silico evidence alone*. It can decide only two things confidently:
- **common → Benign** (BA1), and
- **LOF-in-constrained-gene → Likely Pathogenic** (PVS1).

Everything else correctly **escalates**:
- 45/74 pathogenic variants carry **no gradable Edge evidence** (absent from gnomAD,
  no REVEL — need functional/segregation/PS-PM data the node doesn't have);
- pathogenic missense reach only +1…+5 (PP3/PM2 sub-threshold) → VUS → escalate;
- 22/78 benign are **rare** (classified benign by evidence we lack) → escalate;
- 9 BS1-strong benign escalate because the BS1 threshold is a non-gene-calibrated
  default (the conservative, safe choice).

**The lever for higher yield is more evidence (the Hub/Sanctuary tiers, functional
and segregation data), not looser thresholds** — loosening would manufacture exactly
the confident-wrongs this design exists to prevent. The 87% escalation rate is the
"know when you don't know" capability working as specified, and it is precisely what
the federated escalation lattice is built to receive.

## Rebuild a comparable sample

See [sources and limits](../docs/public-data.md). This accesses public services and does not reproduce an immutable historical snapshot. Use an isolated checkout with no private data. The sampling command needs a writable output directory.

```bash
mkdir -p data
python scripts/build_benchmark.py --per-class 40 --seed 42
python -m balm.cli eval data/benchmark.jsonl --no-llm --min-stars 2
```
