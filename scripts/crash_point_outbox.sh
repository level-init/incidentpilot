#!/usr/bin/env bash
# Pass A / #308: crash-point outbox harness → docs/crash-point-results.*
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

if [[ ! -x .venv/bin/python ]]; then
  echo "missing .venv — run: make bootstrap" >&2
  exit 127
fi

if [[ "${SKIP_COMPOSE:-0}" != "1" ]]; then
  echo "==> compose-core + migrate"
  make compose-core
  sleep 2
  make migrate
fi

export PYTHONUNBUFFERED=1
export PYTHONPATH="${ROOT}/shared:${ROOT}/worker:${ROOT}/remediation_worker:${ROOT}/api:${ROOT}/adapters:${ROOT}/evaluator:${PYTHONPATH:-}"
exec .venv/bin/python ./scripts/crash_point_outbox.py
