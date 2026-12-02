#!/usr/bin/env bash
# Diagnosis tripwire eval / #322
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
export PYTHONUNBUFFERED=1
export PYTHONPATH="${ROOT}/api:${ROOT}/shared:${ROOT}/adapters:${ROOT}/remediation_worker:${PYTHONPATH:-}"
exec .venv/bin/python ./scripts/diagnosis_tripwire_eval.py
