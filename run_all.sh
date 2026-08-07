#!/usr/bin/env bash
# One-shot pipeline: generate -> compile -> test -> evaluate
set -euo pipefail
cd "$(dirname "$0")"

echo "=== [1/4] generate ==="
python3 src/generate.py "$@"
echo "=== [2/4] compile ==="
python3 src/compile_c.py
echo "=== [3/4] run tests ==="
python3 src/run_tests.py
echo "=== [4/4] evaluate ==="
python3 src/evaluate.py
