#!/usr/bin/env bash
# Pass B / #312: hard-tier top-k vs frozen rule baseline
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
export PYTHONUNBUFFERED=1
export PYTHONPATH="${ROOT}/adapters:${ROOT}/scenario_runner:${ROOT}/simulation:${ROOT}/shared:${ROOT}/scripts:${PYTHONPATH:-}"
exec .venv/bin/python ./scripts/eval_topk_hard.py
