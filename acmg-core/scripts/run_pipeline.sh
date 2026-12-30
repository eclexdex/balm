#!/usr/bin/env bash
# DNA-processing engine: raw reads -> variants (wf-human-variation) -> normalize -> BALM.
# Benchmark throughput on your own isolated test host.
# wf-human-variation flags below are the standard germline set — confirm against the pinned
# pipeline release's docs before clinical use.
set -euo pipefail
READS="${1:?usage: run_pipeline.sh <reads.bam | pod5_dir> [sample]}"   # aligned/unaligned BAM or POD5 dir
SAMPLE="${2:-sample}"
REF="${REF:-~/autopvs1/data/hg38.fa}"        # hg38, chr-prefixed; needs ${REF}.fai
OUT="${OUT:-~/BALM/data/dna_runs/${SAMPLE}}"; mkdir -p "$OUT"

[ -f "${REF}.fai" ] || samtools faidx "$REF"

# 1) Secondary analysis: (basecall if POD5) -> align -> Clair3 SNV/indel + SV + CNV + STR + methylation + phasing
nextflow run epi2me-labs/wf-human-variation -r v2.2.0 -profile singularity \
  --bam "$READS" --ref "$REF" --sample_name "$SAMPLE" \
  --snp --sv --cnv --str --mod --phased \
  --basecaller_cfg 'dna_r10.4.1_e8.2_400bps_sup@v5.0.0' \
  --out_dir "$OUT" -resume

# 2) Normalize the small-variant VCF on hg38 (left-align + split multiallelics; SAME fasta as alignment)
VCF="$(ls "$OUT"/*wf_snp*.vcf.gz 2>/dev/null | head -1)"
bcftools norm -f "$REF" -m- "$VCF" -Oz -o "$OUT/${SAMPLE}.norm.vcf.gz"
bcftools view "$OUT/${SAMPLE}.norm.vcf.gz" -Ov -o "$OUT/${SAMPLE}.norm.vcf"

# 3) Hand off to BALM (the typo-judge): per-variant ACMG triage
cd ~/BALM && . .venv/bin/activate
python -m balm.cli ingest "$OUT/${SAMPLE}.norm.vcf"

# Accuracy gate (run once vs GIAB HG002 truth before any clinical use):
#   hap.py giab_HG002_v4.2.1.vcf.gz "$OUT/${SAMPLE}.norm.vcf.gz" -f HG002_confident.bed -r "$REF" -o "$OUT/happy"
