# BALM Hub tier — implemented slice + verified roadmap

Source: the `balm-yield-and-hub` workflow (8 agents, primary-literature + adversarial
verification, 2026-06-19). This distills the verified specs and the EMPIRICAL findings
from implementing the first slice against the 200-variant expert-reviewed benchmark.

## Implemented this cycle (safe, tested, benchmarked)
- **Hub tier scaffold** — `--hub` flag; tier-aware `GROUNDED_CODES` (Edge ∪ Hub); the
  engine emits Hub criteria only in Hub mode; spine still re-verifies every counted call.
- **PP2** via gnomAD gene **missense constraint** (`mis_z ≥ 3.09`) — ClinVar-independent,
  so it doesn't taint a ClinVar benchmark. Correct + safe.
- **AN ≥ 2000 power guard** on BA1/BS1 (ClinGen BA1 v2 / Whiffin).
- **Broadened gene resolution** (dbNSFP → snpEff → dbSNP) — dbNSFP is missense-only, so
  LOF variants were getting `gene=None` and missing gene constraint.
- **Result:** benchmark 15 → 16 resolved, concordance 100%, **confident-wrong 0**, 13/13 tests.

## The empirical finding (why the cheap levers don't lift yield)
Implementing PP2 + gene-resolution lifted only +1, and that pinpointed the real ceilings:

1. **LOF pathogenics are blocked by PVS1's gate.** The benchmark's LOF pathogenics are
   dominated by tumor-suppressor / recessive genes (BRCA2 `mis_z=−0.03`, `pLI≈0`; MLH1
   low) where **LOF is the mechanism but heterozygous LoF is tolerated in gnomAD** — so
   the simplified `pLI≥0.9 / LOEUF<0.35` gate never fires. gnomAD constraint is the WRONG
   gate for these gene classes.
2. **Missense pathogenics top out at +5/+6** (PP3_strong +4, PM2 +1, PP2 +1) and +6 is
   correctly fragility-escalated. They need a **Moderate+ variant-specific** criterion.
3. **Rare benigns** (classified by functional/segregation evidence) can't be resolved by
   frequency at all.

**Conclusion: the yield ceiling is set by evidence TYPE, not by adding more gnomAD-derived
criteria. Real lift needs curated/external evidence layers.**

## Verified next levers (ordered by value, with the blocker each must clear)

### A. Full PVS1 via AutoPVS1 — ✅ DONE (2026-06-19)
Integrated as `balm/pvs1_full.py` (PORT-VIA-ORACLE, in-process). Calls AutoPVS1's `PVS1`
class directly with MyVariant's snpEff transcript+cHGVS+pHGVS+consequence — **no VEP, no
genome FASTA** for nonsense/frameshift. The curated `PVS1.level` gate (BRCA2/BRCA1/MLH1 = L0)
fires PVS1 where the pLI gate stayed silent. Every AutoPVS1 fact → a content-addressed
Evidence atom (source pins git-rev + PVS1.level hash → upgrade invalidates stale cache);
`spine.verify_grounded("PVS1")` re-derives the strength (closed the **R1** hole where any
PVS1 strength passed). Falls back to simplified PVS1 for splice/init-loss/unknown-gene.
Install: `scripts/install_autopvs1.sh`. GPLv3 → in-process for research; subprocess for distribution.
**nonsense/frameshift** need no FASTA; **splice/init-loss** added with the hg38 FASTA (SNV ref/alt
parsed from the MyVariant `_id`; pHGVS-absent guard relaxed since splice has none).
**Result:** benchmark 16→39 resolved (+23 LOF pathogenics incl. canonical splice), concordance 100%, confident-wrong 0.

### B. PM1 via gnomAD regional missense constraint — ✅ DONE (2026-06-19)
`balm/regional_constraint.py`: fires Moderate when the residue (parsed from snpEff `hgvs_p`)
falls in an RMC region with `obs_exp ≤ 0.6` and `p ≤ 0.001`. **Blocker cleared**: gnomAD RMC
regions carry **amino-acid coordinates** (`aa_start`/`aa_stop`), so we map by aapos with NO
GRCh37 liftover. ClinVar-independent; suppresses PP2 when it fires (no double-count); spine
re-verifies aapos∈region + thresholds. Fires on the benchmark but rarely crosses the resolve
threshold alone (a Moderate lever — needs PP3_strong + PM2 to reach LP).

### C. PS1 via ClinVar same-aa-change — ✅ DONE (safety-validated) (2026-06-19)
`balm/clinvar_residue.py`: queries MyVariant `dbnsfp.genename + dbnsfp.aa.pos + aa.ref + aa.alt`
for a DIFFERENT variant with the same protein change that is P/LP at ≥2★ (self-excluded) → PS1
Strong; spine re-verifies the cited neighbor atom (≥2★, pathogenic). **Result: +2 resolves
(CFTR, F8 missense), confident-wrong 0 on all 80 benign variants.**
- **The yield is CIRCULAR** (ClinVar evidence vs ClinVar truth) — NOT counted as a clean gain;
  the clean Hub number stays 47. What IS validated: SAFETY (0 confident-wrong) + the lever exists.
- **PM5 deferred**: a different change at a residue that also carries benign variants is a
  confident-wrong risk; needs a conflicting-benign-residue guard + the non-ClinVar validation.
- **Non-ClinVar validation DONE** (`BENCHMARK_DMS.md`): scored vs Findlay 2018 BRCA1 SGE
  (experimental func.class, 480 variants). Whole-system SAFETY confirmed on an independent axis
  — **confident-wrong 0, concordance-among-resolved 100%**. PS1 measured without circularity:
  **0 decisive yield on BRCA1** (gene-dependent — BRCA1 missense are ClinVar-VUS), 1 PS1-vs-assay
  discordance correctly escalated. TODO: score PS1/PM5 on a recurrent-MISSENSE-gene DMS
  (TP53/PTEN) to measure PS1's real yield; BRCA1 is LOF-dominated and under-tests it.

### D. Gene-calibrated BS1 (benign lever) — ✅ DONE (seed) (2026-06-19)
`balm/filtering_af.py` fetches gnomAD v4 **faf95** (`joint.faf95.popmax` — MyVariant has none).
`balm/maxaf.py` + [the seed table](balm/reference/gene_maxaf.json) hold per-gene maxAF; a **calibrated** BS1 (gene in table,
faf95 ≥ maxAF) RESOLVES, the crude default still escalates (Arbiter splits on the BS1-CALIBRATED
vs BS1-DEFAULT flag). Filter uses `≥` (Whiffin; verifier correction). **Result:** +8 benign
resolves (39→47), concordance 100%, confident-wrong 0.
- **Still a SEED**: maxAF is an inheritance-class conservative default, not per-gene Whiffin, and
  there is **no safe blanket shortcut** — a common recessive *pathogenic* carrier allele
  (CFTR-F508del ~1-2%) would be confident-wrong-benign under a naive threshold. PRODUCTION needs
  per-gene Whiffin (Orphanet prevalence + ClinGen MOI) + a comprehensive common-pathogenic
  exception list. The benign side has no ready curated artifact (unlike AutoPVS1's PVS1.level).

## Build order (per the workflow, reordered by safety)
gene resolution ✓ · AN guard ✓ · PP2 ✓ · **PVS1-full incl. splice (A) ✓** · **PM1 (B) ✓** ·
**calibrated BS1 seed (D) ✓** · **PS1 (C) ✓ (safety-only; yield circular)** → non-ClinVar
validation set (to score PS1/PM5) → production maxAF table (Whiffin+Orphanet+ClinGen+exception
list) → PM5 → AutoPVS1 CNV. Each behind its own `spine.verify_grounded` branch and benchmark
gate; **confident-wrong stayed 0** throughout (clean Edge 16 → Hub 47 resolved, 100% concordance).
