#!/usr/bin/env bash
# Thin wrapper — R1 / #306
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec "${ROOT}/.venv/bin/python" "${ROOT}/scripts/eval_results_matrix.py"
