#!/bin/bash
# S2-L2: nf-core/oncoanalyser 3.0.0 test profile, docker containers, all paths inside lane dir
L=~/balm-suite/l2-pipelines
echo "START $(date -u +%FT%TZ)" > $L/logs/oncoanalyser-walltime.txt
sudo env NXF_HOME=$L/.nxf_home HOME=~ TMPDIR=$L/logs \
  $L/bin/nextflow run nf-core/oncoanalyser -r 3.0.0 \
  -profile test,docker \
  -w $L/work \
  --outdir $L/outputs \
  >> $L/logs/oncoanalyser-run.log 2>&1
RC=$?
echo "END $(date -u +%FT%TZ) rc=$RC" >> $L/logs/oncoanalyser-walltime.txt
exit $RC
