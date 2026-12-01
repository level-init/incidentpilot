#!/usr/bin/env bash
# R2b: Gemini top-k repeats + random/rule baselines + determinism check
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
exec env PYTHONUNBUFFERED=1 .venv/bin/python ./scripts/eval_topk_repeats.py
