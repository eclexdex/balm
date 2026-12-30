# BALM clinical constants — provenance & verification

Every number in `balm/clinical_constants.py` is recorded here with its primary
source and the result of an independent adversarial re-derivation (the
`balm-acmg-constants` workflow: 5 grounding agents + 3 adversarial verifiers,
2026-06-19). **This file is the attestation of where the numbers came from.**

## ClinGen Bayesian points (Tavtigian et al. 2020, *Hum Mutat* 41(10):1734, Tables 2–3)
DOI 10.1002/humu.24088 · https://pmc.ncbi.nlm.nih.gov/articles/PMC8011844/

| Strength | Points |
|---|---|
| Pathogenic Very Strong (PVS) | +8 |
| Pathogenic Strong (PS) | +4 |
| Pathogenic Moderate (PM) | +2 |
| Pathogenic Supporting (PP) | +1 |
| Benign Strong (BS) | −4 |
| Benign Supporting (BP) | −1 |
| Benign Stand-alone (BA1) | −8 **and absolute override → Benign** |

| Total points | Classification |
|---|---|
| ≥ +10 | Pathogenic |
| +6 … +9 | Likely Pathogenic |
| 0 … +5 | Uncertain (VUS) |
| −1 … −6 | Likely Benign |
| ≤ −7 | Benign |

Combination: algebraic sum (pathogenic +, benign −). A net of 0…+5 = VUS, which
captures both *insufficient* and *contradictory* evidence.

**Verifier notes (on record):**
- BA1's −8 is an *implementation convention* (ClinGen calculator / ACGS 2020 /
  Illumina-Emedgene), not a value printed under the "BA1" label in Tavtigian Table 2
  (which lists a generic "benign very strong = −8"). BA1 also functions as an
  absolute stand-alone override regardless of points.
- Tavtigian 2020's **abstract** states the benign thresholds asymmetrically
  (LB −1..−5, B ≤−6), conflicting with its own **Table 3** (LB −1..−6, B ≤−7).
  We use **Table 3** (the canonical, community-adopted values).
- Citation fix from the adversarial pass: BA1 frequency def. is Ghosh et al. 2018,
  **Hum Mutat** 39(11):1525 (DOI 10.1002/humu.23642; PMID 30311383) — *not* Genet Med.

## ACMG/AMP 2015 criteria catalog (Richards et al. 2015, *Genet Med* 17(5):405, Tables 3–4)
DOI 10.1038/gim.2015.30 · https://pmc.ncbi.nlm.nih.gov/articles/PMC4544753/
→ encoded in [the packaged criteria](balm/reference/acmg_criteria.json) (28 criteria, original 2015 default strengths).

## PP3/BP4 in-silico calibration (Pejaver et al. 2022, *AJHG* 109(12):2163, Table 2)
DOI 10.1016/j.ajhg.2022.10.013 · PMID 36413997 · https://pmc.ncbi.nlm.nih.gov/articles/PMC9748256/
Apply computational evidence **once per variant** with a **single** calibrated tool.

**REVEL** (CONFIRMED ×2):
- PP3 (pathogenic, score ≥): Supporting ≥0.644, Moderate ≥0.773, Strong ≥0.932 (no very-strong)
- BP4 (benign, score ≤): Supporting ≤0.290, Moderate ≤0.183, Strong ≤0.016, Very Strong ≤0.003
- (0.290 < REVEL < 0.644 = uninformative gap)

**CADD phred** (fallback, CONFIRMED):
- PP3: Supporting ≥25.3, Moderate ≥28.1 (no strong)
- BP4: Supporting ≤22.7, Moderate ≤17.3, Strong ≤0.15

**AlphaMissense — NOT used for scoring** (retrieved as display-only). The 2025
calibration (Genet Med 27(6):101402) has PP3 Supporting [0.170,0.791], Moderate
[0.792,0.905], Strong ≥0.990; BP4 ≤Moderate. The grounding agent mislabeled the
Strong threshold (claimed 0.792) — corrected by the verifier — and the source
citation it gave (101353/issue 3/PMID 39345488) was the preprint, not the
published article (101402/issue 6/PMID 40084623). Given the wobble, we exclude it
from the deterministic total.

## Allele-frequency criteria (ClinGen SVI; CONFIRMED)
- **BA1** stand-alone benign: filtering-AF (popmax/grpmax) **> 0.05**, ≥2000 alleles.
  Ghosh 2018 (Hum Mutat 39:1525). *MVP uses gnomAD popmax point-AF as a proxy for
  FAF — flagged.*
- **BS1**: **gene/disease-specific** (max credible AF; Whiffin 2017). No universal
  default. *MVP applies a conservative default (popmax > 0.01) tagged APPROXIMATE;
  the Arbiter flags it for review.*
- **PM2 → PM2_Supporting**: downgraded Moderate→Supporting (SVI v1.0, 2020-09-04).
  Absence/rarity uses an **upper-bound** AF (NOT FAF). *MVP: global AF absent or
  < 1e-4 → PM2_Supporting.*
- **BS2** (healthy-adult observation): gene-specific count; **not grounded in MVP**.

## PVS1 (simplified — MVP approximation, flagged)
Full PVS1 is the Abou Tayoun 2018 decision tree. The MVP grounds a **simplified**
PVS1: null consequence (stop_gained / frameshift / canonical ±1,2 splice /
start_lost / transcript_ablation) **AND** LOF-constrained gene
(gnomAD pLI ≥ 0.9 or LOEUF < 0.35, fetched from the gnomAD GraphQL API). Applied at
Very Strong but the Arbiter attaches a "simplified-PVS1, confirm against full
decision tree" caveat to any case that uses it. NMD-escape, 3′-truncation, and
exon-skipping rescue are **not** modeled — a documented limitation.
