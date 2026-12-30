# BALM — non-ClinVar (experimental) validation

The ClinVar benchmark (`BENCHMARK.md`) cannot honestly score PS1/PM5 — they're
ClinVar-derived, so any yield gain on ClinVar truth is self-referential. This validation
uses an **experimental** functional truth set, independent of ClinVar, to (a) re-validate
the whole system's safety on an independent axis, and (b) measure PS1 without circularity.

## Method
- **Truth:** Findlay et al. 2018, BRCA1 saturation genome editing (Nature 562:217, PMID
  30209399, CC0). The categorical `func.class` (FUNC / INT / LOF) is set from the bimodal
  SGE function-score distribution (thresholds >-0.748 / <-1.328) — **assay-derived, not
  ClinVar-anchored**. Built from the Nature Supplementary Table 1 (`scripts/build_dms_truthset.py`):
  genomic hg19 + plus-strand alleles → lifted to hg38 (0 liftover failures), `func.class`
  → LOF=PATH-proxy, FUNC=BENIGN-proxy, INT dropped.
- **Sample:** 480 variants, stratified (missense/other × LOF/FUNC), 240 PATH / 240 BENIGN,
  240 missense (the PS1 arena). BALM is blind to the label.
- **Scorer:** `balm dms-eval` (`balm/evaluate_dms.py`) — incl. a PS1 **decisiveness
  counterfactual** (drop PS1's points, re-derive class) and a PS1 **false-positive** test.

## Result (deterministic, Hub)
| metric | value |
|---|---|
| **Confident-wrong vs DMS** (must be 0) | **0** |
| **Concordance among resolved** | **100%** (60/60) |
| Resolve rate / escalation rate | 12.5% / 87.5% |

On experimental truth, BALM never confidently contradicted the assay, and every resolved
call was correct. The 87.5% escalation is the honest "know when you don't know" envelope —
BRCA1 missense are mostly evidence-poor for population+in-silico — now confirmed against a
non-ClinVar axis.

### PS1 — measured without circularity
- **PS1 decisive resolves** among DMS-non-functional missense: **0** (PS1 helped: 0).
  PS1 gave **no** non-circular yield on BRCA1.
- **PS1 false-positives** (fired on a DMS-functional variant): **1** (`chr17:g.43063898C>G`)
  — and it did **not** resolve to pathogenic (escalated; PS1 alone is +4 = VUS). Contained,
  not a confident-wrong.

**Interpretation:** This sample did not establish PS1 safety across genes or demonstrate a decisive PS1 resolution.
BRCA1 pathogenicity is LOF-driven; its missense are largely ClinVar-VUS, so PS1 seldom has a
same-aa pathogenic neighbor to cite, and where it did it correctly didn't cross the resolve
threshold alone. PS1's real yield (the recurrent-pathogenic-missense cases, e.g. the CFTR/F8
hits on the ClinVar benchmark) must be scored on a **recurrent-missense-gene DMS** (TP53,
PTEN) — a follow-up. BRCA1 SGE was the gold-standard dataset but is the wrong gene for PS1.

## Caveats
- DMS function is a *proxy* for clinical pathogenicity (hypomorphs, assay thresholds,
  intermediate band excluded).
- BRCA1 is LOF-mechanism: most resolves are PVS1, not PS1 — read the missense subset for PS1.
- Independence holds for the TRUTH axis; PS1's *evidence* is still ClinVar (that's legitimate
  ACMG) — the point is the truth is now experimental.

## Rebuild a comparable sample

Use the [public data guide](../docs/public-data.md) to locate Findlay et al., Supplementary Table 1. Review the upstream terms. In a disposable environment install the additional `openpyxl` and `pyliftover` dependencies and save the workbook as `data/dms/findlay_brca1.xlsx`. The builder maps coordinates between assemblies. Fetching mapping data or evidence can contact third parties. Use only public examples.

```sh
python scripts/build_dms_truthset.py --per-group 120 --seed 42
python -m balm.cli dms-eval data/dms/dms_brca1.jsonl --no-llm
```

The stored report is historical. Keep the exact inputs, database versions and exclusion counts when comparing a new run.
