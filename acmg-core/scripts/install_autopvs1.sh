#!/usr/bin/env bash
# Install AutoPVS1 as BALM's full-PVS1 oracle (the Hub LOF lever).
#
# AutoPVS1 is GPLv3. BALM imports it IN-PROCESS for speed (research / the-runtime-host use);
# for DISTRIBUTION, run it as an arm's-length subprocess so BALM's tree stays non-GPL.
#
# Genome FASTA / VEP are NOT required for nonsense/frameshift (the LOF bulk) — we call
# the PVS1() class directly with MyVariant's snpEff transcript+cHGVS+pHGVS, and lazy-load
# the genomes so import succeeds without the ~3 GB FASTA. splice/init-loss fall back to
# the simplified PVS1 until a genome FASTA is added.
set -euo pipefail
ROOT="${BALM_AUTOPVS1_ROOT:-~}"
cd "$ROOT"
[ -d autopvs1 ] || git clone --depth 1 https://github.com/JiguangPeng/autopvs1 autopvs1

# Lazy-load genomes: read_data.py opens BOTH hg19.fa and hg38.fa at import; patch so a
# missing FASTA yields None instead of crashing the import (nonsense/frameshift don't read it).
python3 - <<'PY'
import os
p = os.path.join(os.environ.get('BALM_AUTOPVS1_ROOT', '~'), 'autopvs1', 'read_data.py')
s = open(p).read()
for tag, num in (('HG19', '19'), ('HG38', '38')):
    old = "genome_hg%s = Fasta(config['%s']['genome'])" % (num, tag)
    new = ("genome_hg%s = (Fasta(config['%s']['genome']) "
           "if os.path.exists(config['%s']['genome']) else None)" % (num, tag, tag))
    s = s.replace(old, new)
open(p, 'w').write(s)
print('patched read_data.py (lazy genome)')
PY

# BALM venv needs ONLY pyfaidx (maxentpy + pyhgvs are vendored in the AutoPVS1 repo).
pip install pyfaidx

echo "AutoPVS1 ready at $ROOT/autopvs1  (export BALM_AUTOPVS1_ROOT if elsewhere)."
echo "Optional (splice/init-loss): download data/hg38.fa (NCBI GRCh38_no_alt_analysis_set) + samtools faidx."
