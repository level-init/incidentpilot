#!/usr/bin/env bash
# R2 / #307: Gemini top-k ranking matrix → docs/eval-topk.{json,md}
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
exec .venv/bin/python ./scripts/eval_topk_matrix.py
