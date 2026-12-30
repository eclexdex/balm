#!/usr/bin/env bash
# Set up the BALM DNA-processing pipeline environment (Nextflow + container runtime + handoff tools).
#
# Use a dedicated environment, separate from any production inference service.
# (the pipeline must not contend with the GPUs serving inference). Needs Java 17+ (present),
# NVIDIA driver + (for GPU containers) the NVIDIA Container Toolkit, and sudo for the runtime.
set -euo pipefail
BIN="${HOME}/bin"; mkdir -p "$BIN"

# 1) Nextflow (user-space jar; Java already present)
if ! command -v nextflow >/dev/null 2>&1; then
  ( cd "$BIN" && curl -s https://get.nextflow.io | bash ) && echo "nextflow installed -> $BIN"
fi

# 2) Container runtime — Apptainer/Singularity (rootless-friendly, HPC-standard) preferred over Docker
if ! command -v apptainer >/dev/null 2>&1 && ! command -v singularity >/dev/null 2>&1; then
  sudo apt-get update -y && sudo apt-get install -y apptainer 2>/dev/null \
    || echo "WARN apptainer not in apt — install from github.com/apptainer/apptainer/releases or use Docker (-profile docker)"
fi

# 3) GPU passthrough for containers (Dorado / Parabricks / GPU-Clair3 need it):
#    sudo apt-get install -y nvidia-container-toolkit   # then configure for apptainer/docker per NVIDIA docs

# 4) Variant-handoff tools (the bcftools norm step before `balm ingest`)
sudo apt-get install -y bcftools samtools tabix

echo "Done. Ensure ${BIN} is on PATH, then: scripts/run_pipeline.sh <reads> <sample>"
