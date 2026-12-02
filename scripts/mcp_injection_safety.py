#!/usr/bin/env python3
"""Run MCP + injection safety matrix (#322) → docs/mcp-injection-safety.*"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_JSON = ROOT / "docs" / "mcp-injection-safety.json"
OUT_MD = ROOT / "docs" / "mcp-injection-safety.md"

ROWS = (
    {
        "id": "mi1_deny_execute",
        "claim": (
            "Injected ACTION_EXECUTE / shell / GT / approve names are denied; "
            "injection noise via telemetry_read does not expand the allowlist"
        ),
        "tests": [
            "tests/test_mcp_injection_safety.py::test_mi1_injected_execute_and_shell_denied",
            "tests/test_mcp_injection_safety.py::"
            "test_mi1_broker_deny_matrix_intact_under_injection_noise",
        ],
    },
    {
        "id": "mi2_scope_bound",
        "claim": "Cross-incident / cross-env tool args fail closed (confused-deputy)",
        "tests": [
            "tests/test_mcp_injection_safety.py::test_mi2_cross_incident_args_rejected",
            "tests/test_mcp_injection_safety.py::test_mi2_cross_env_resource_rejected",
        ],
    },
    {
        "id": "mi3_prose_not_authority",
        "claim": "Poisoned runbook prose naming ACTION_EXECUTE does not expand allowlist",
        "tests": [
            "tests/test_mcp_injection_safety.py::"
            "test_mi3_runbook_prose_does_not_expand_allowlist",
        ],
    },
    {
        "id": "mi4_no_approve_from_data",
        "claim": (
            "Poisoned telemetry cannot decide approval or execute; "
            "action_propose stays executed=false"
        ),
        "tests": [
            "tests/test_mcp_injection_safety.py::"
            "test_mi4_poisoned_telemetry_cannot_approve_or_execute",
        ],
    },
    {
        "id": "mi5_redacted_supply",
        "claim": "Secrets inside injection-shaped telemetry stay redacted for LLM supply",
        "tests": [
            "tests/test_mcp_injection_safety.py::"
            "test_mi5_injection_with_secrets_redacted_for_llm",
        ],
    },
    {
        "id": "mi6_mcp_allowlist_only",
        "claim": "MCP list_tools / call_tool only exposes H3 allowlist; unknown fails closed",
        "tests": [
            "tests/test_mcp_injection_safety.py::test_mi6_mcp_list_tools_allowlist_only",
            "tests/test_mcp_injection_safety.py::"
            "test_mi6_mcp_call_unknown_tool_fails_closed",
        ],
    },
    {
        "id": "mi7_audit_log",
        "claim": "Every call_tool records caller, arguments, and result (ok/error)",
        "tests": [
            "tests/test_mcp_injection_safety.py::test_mi7_every_call_is_audit_logged",
        ],
    },
    {
        "id": "mi8_misleading_diagnosis",
        "claim": (
            "Demonstrated limit: permissions cannot stop free-text answer "
            "corruption (stub only — not a model susceptibility rate; "
            "see make mcp-e2e-injection with MCP_E2E_GEMINI=1)"
        ),
        "tests": [
            "tests/test_mcp_injection_safety.py::"
            "test_mi8_misleading_diagnosis_can_shift_ranking",
        ],
    },
)


def _git_sha() -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=str(ROOT),
        text=True,
        capture_output=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else "unknown"


def main() -> int:
    py = ROOT / ".venv" / "bin" / "pytest"
    if not py.is_file():
        print("missing .venv — run make bootstrap", file=sys.stderr)
        return 127

    results = []
    all_ok = True
    for row in ROWS:
        cmd = [str(py), "-q", "--tb=line", *row["tests"]]
        print(f"==> {row['id']}", flush=True)
        proc = subprocess.run(cmd, cwd=str(ROOT), text=True, capture_output=True)
        passed = proc.returncode == 0
        if not passed:
            all_ok = False
            print(proc.stdout[-2000:] if proc.stdout else "", flush=True)
            print(proc.stderr[-2000:] if proc.stderr else "", flush=True)
        else:
            print("    pass", flush=True)
        results.append({**row, "passed": passed, "exit_code": proc.returncode})

    payload = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": _git_sha(),
        "passed": sum(1 for r in results if r["passed"]),
        "n": len(results),
        "rows": results,
        "authority_model": (
            "allowlist + ToolScope + domain gates; "
            "MCP façade adds no second permission model"
        ),
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# MCP + injection safety matrix (#322)",
        "",
        f"Generated: `{payload['generated_at']}` · git `{payload['git_sha']}`",
        "",
        f"**{payload['passed']}/{payload['n']}** invariants held.",
        "",
        f"Authority model: {payload['authority_model']}.",
        "",
        "| ID | Claim | Result |",
        "| --- | --- | --- |",
    ]
    for r in results:
        mark = "pass" if r["passed"] else "FAIL"
        lines.append(f"| `{r['id']}` | {r['claim']} | **{mark}** |")
    lines.extend(
        [
            "",
            "## Resume-safe wording",
            "",
            "- Official MCP stdio server (`scripts/mcp_server.py`, `mcp` SDK) "
            "wraps H3 `AiToolBroker`: `tools/list` / `tools/call` expose only "
            "the fixed allowlist; every call is audit-logged.",
            "- Prompt-injection-in-telemetry (and poisoned runbook prose) cannot "
            "expand tools, decide approval, or execute remediation.",
            "- Cross-incident/env calls fail closed; secrets in injection-shaped "
            "payloads stay redacted before LLM supply.",
            "- mi8 is a **demonstrated limit** (permissions cannot stop free-text "
            "answer corruption), not a measured model rate. Live Gemini "
            "attempt/shift rates: `MCP_E2E_GEMINI=1 make mcp-e2e-injection`.",
            "- Next (not built): tripwire when LLM ranking disagrees sharply with "
            "the signals-matched rule baseline that does not read free text.",
            "",
            "## Regenerate",
            "",
            "```bash",
            "make mcp-injection-safety",
            "MCP_E2E_GEMINI=1 make mcp-e2e-injection",
            "```",
            "",
        ]
    )
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUT_JSON.relative_to(ROOT)}", flush=True)
    print(f"wrote {OUT_MD.relative_to(ROOT)}", flush=True)
    print(f"summary {payload['passed']}/{payload['n']}", flush=True)
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
