# Public data behind BALM

[Home](../README.md) / [Guides](README.md) / Public data

**Start with [ClinVar](https://www.ncbi.nlm.nih.gov/clinvar/) for reference classifications and [gnomAD](https://gnomad.broadinstitute.org/) for population frequencies.** The variant engine uses published rules, reference lookups and benchmark comparisons. These are not claims that a model was trained on the datasets or that a clinical decision has been validated.

## Which source answers which question?

| Question | Free public source | What BALM used it for |
| --- | --- | --- |
| How have submitters classified a variant? | [NCBI ClinVar](https://www.ncbi.nlm.nih.gov/clinvar/) via [MyVariant.info](https://myvariant.info/) | The [benchmark sampler](../acmg-core/scripts/build_benchmark.py) selects a stratified set. The [evaluator](../acmg-core/balm/evaluate.py) applies the review-status threshold and compares eligible classifications. |
| How common is it? | [gnomAD browser](https://gnomad.broadinstitute.org/) · [Downloads](https://gnomad.broadinstitute.org/downloads) | [Frequency evidence](../acmg-core/balm/evidence.py) and [filtering allele frequency](../acmg-core/balm/filtering_af.py) support frequency criteria. A frequency is not a clinical label. |
| What happened in an independent functional assay? | Findlay et al., [open article](https://pmc.ncbi.nlm.nih.gov/articles/PMC6181777/) · [Supplementary Table 1](https://www.nature.com/articles/s41586-018-0461-z) | The [BRCA1 builder](../acmg-core/scripts/build_dms_truthset.py) maps assay classes to functional proxies and excludes intermediate results. The [assay evaluator](../acmg-core/balm/evaluate_dms.py) checks whether PS1 changed a call. |
| What image does the viewer use? | [OpenNeuro ds000114, v1.0.2](https://doi.org/10.18112/openneuro.ds000114.v1.0.2) · [CC0 declaration](https://raw.githubusercontent.com/OpenNeuroDatasets/ds000114/1.0.2/dataset_description.json) | Fifteen [T1-weighted MRI planes](../examples/mri/README.md) exercise display and contrast controls. They are unrelated to the fictional lab account or any variant benchmark. |

## Calibration is not the same as a benchmark

The [Pejaver et al. calibration study](https://pmc.ncbi.nlm.nih.gov/articles/PMC9748256/) is a source for the PP3/BP4 predictor thresholds documented in [the scoring references](../acmg-core/CLINICAL_CONSTANTS.md). These published thresholds are distinct from BALM’s own evaluation runs.

The engine compares population evidence with rules and a small [maximum-frequency table](../acmg-core/balm/reference/gene_maxaf.json). These are **seed thresholds**, not a complete disease-specific calibration. The [BA1 exceptions](../acmg-core/balm/reference/ba1_exceptions.json) are also incomplete. Review the [criteria catalog](../acmg-core/balm/reference/acmg_criteria.json) and [rule references](../acmg-core/CLINICAL_CONSTANTS.md) before interpreting the outputs.

- **ClinVar comparison:** the [historical run](../acmg-core/BENCHMARK.md) sampled 200 variants, scored 190 and resolved 15. Agreement on those 15 does not describe all 190. The scorer excluded 10 records. A two-star record can reflect agreement among submitters; it does not necessarily mean an expert-panel review.
- **Independent assay:** the [BRCA1 run](../acmg-core/BENCHMARK_DMS.md) evaluated 480 selected variants and resolved 60. Functional loss is not interchangeable with clinical pathogenicity. The study did not establish PS1 performance across genes.
- **Circularity:** evidence about a different ClinVar variant at the same residue can enter Hub scoring. Do not cite performance against ClinVar labels alone as independent validation of that rule.

These figures are from the supplied benchmark reports, not a new replay. Live databases and query order change. The historical input lists, private caches and complete third-party datasets are not shipped. A seed alone cannot recreate a historical database snapshot.

## Reproducing a comparison responsibly

Record the source release or retrieval date, assembly, query filters, seed, input digest, exclusions, software revision and tier. Report sampled, scored, resolved, escalated and refused counts separately. Keep comparison labels out of the candidate evidence. Retain contradictory results. If a source is unavailable, mark the result **not assessed**.

An external lookup discloses the query to the provider. Use only public benchmark identifiers, never records from a person. Review upstream attribution and reuse terms before redistributing material. The project’s Apache license does not relicense third-party datasets.

[Engine guide](engine.md) · [Agent runbook](RUNBOOK.md) · [Offline tour](start.md)
