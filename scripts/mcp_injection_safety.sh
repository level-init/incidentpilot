#!/usr/bin/env bash
# MCP + injection safety matrix / #322
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"
export PYTHONUNBUFFERED=1
export PYTHONPATH="${ROOT}/api:${ROOT}/shared:${ROOT}/adapters:${ROOT}/remediation_worker:${PYTHONPATH:-}"
exec .venv/bin/python ./scripts/mcp_injection_safety.py
