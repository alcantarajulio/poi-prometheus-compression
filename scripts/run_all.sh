#!/bin/zsh
# Runs the pipeline after the collection: evaluation, cAdvisor simulation, analysis and PDF.
# Without the raw sample (public repository), it runs only the tests, the analysis and the PDF.
# The Elf port (go/codec/elf.go) is not in the public repository; when the file
# is present, the Go steps build with -tags elf.
# Usage: ./run_all.sh [timing repetitions, default 7]
set -e
REP=${1:-7}
ROOT=${0:A:h:h}
cd $ROOT/go
tags=()
[[ -f codec/elf.go ]] && tags=(-tags elf)
go test $tags ./codec
if [[ -d ../data/sample/groups ]]; then
  go run $tags ./cmd/evaluate -sample ../data/sample -out ../data/results -timing $REP -head316
  python3 -I ../scripts/simulate_cadvisor.py
  go run $tags ./cmd/evaluate -sample ../data/sample-cadvisor-original -out ../data/results -suffix -cad-orig
  go run $tags ./cmd/evaluate -sample ../data/sample-cadvisor-aligned -out ../data/results -suffix -cad-aligned
  go run $tags ./cmd/evaluate -sample ../data/sample -out ../data/results -suffix -c240 -samples-per-chunk 240
else
  echo "No data/sample: skipping the evaluation and using the CSVs already in data/results."
fi
cd $ROOT/scripts
../.venv/bin/python analyze.py
cd $ROOT/paper
tectonic -X compile paper.tex
echo "PDF in $ROOT/paper/paper.pdf"
