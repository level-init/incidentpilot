#!/usr/bin/env bash
# Held-out RCA eval / #318 — frozen topk-rca.v2 vs sealed held_out.v1 suite
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
export PYTHONUNBUFFERED=1
export SKIP_GEMINI="${SKIP_GEMINI:-0}"
export LLM_RETRIES="${LLM_RETRIES:-5}"
export PYTHONPATH="${ROOT}/adapters:${ROOT}/scenario_runner:${ROOT}/simulation:${ROOT}/shared:${ROOT}/scripts:${PYTHONPATH:-}"
exec .venv/bin/python ./scripts/eval_topk_holdout.py
