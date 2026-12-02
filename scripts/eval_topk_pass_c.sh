#!/usr/bin/env bash
# Pass C / #314: scenario generator + ablations + rule v1 vs v2
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
export PYTHONUNBUFFERED=1
export SKIP_GEMINI="${SKIP_GEMINI:-1}"
export PYTHONPATH="${ROOT}/adapters:${ROOT}/scenario_runner:${ROOT}/simulation:${ROOT}/shared:${ROOT}/scripts:${PYTHONPATH:-}"
exec .venv/bin/python ./scripts/eval_topk_pass_c.py
