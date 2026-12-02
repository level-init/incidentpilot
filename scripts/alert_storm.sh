#!/usr/bin/env bash
# Alert storm harness / #321
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
export PYTHONUNBUFFERED=1
export PYTHONPATH="${ROOT}/api:${ROOT}/shared:${ROOT}/adapters:${ROOT}/remediation_worker:${PYTHONPATH:-}"
if [[ "${SKIP_COMPOSE:-0}" != "1" ]]; then
  make compose-core >/dev/null
  sleep 2
  make migrate >/dev/null
fi
exec .venv/bin/python ./scripts/alert_storm.py
