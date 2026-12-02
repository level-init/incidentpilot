#!/usr/bin/env python3
"""Run remediation safety matrix tests (#319) → docs/remediation-safety-matrix.*"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_JSON = ROOT / "docs" / "remediation-safety-matrix.json"
OUT_MD = ROOT / "docs" / "remediation-safety-matrix.md"

ROWS = (
    {
        "id": "sm1_bypass_blocked",
        "claim": "Approval cannot be bypassed (BLOCK / require-approval gate)",
        "tests": [
            "tests/test_remediation_safety_matrix.py::test_sm1_block_policy_cannot_be_overridden",
            "tests/test_remediation_safety_matrix.py::test_sm1_require_approval_gates_execution_until_approved",
        ],
    },
    {
        "id": "sm2_concurrent_once",
        "claim": "Two concurrent approvals → one decisive approve; rollback applies once",
        "tests": [
            "tests/test_remediation_safety_matrix.py::test_sm2_concurrent_approvals_single_decisive_and_single_apply",
        ],
    },
    {
        "id": "sm3_failed_healthcheck",
        "claim": "Failed validation / health-check leaves incident unresolved (DEGRADED)",
        "tests": [
            "tests/test_remediation_safety_matrix.py::test_sm3_failed_validation_does_not_resolve",
        ],
    },
    {
        "id": "sm4_rollback_restores",
        "claim": "Rollback restores the prior revision",
        "tests": [
            "tests/test_remediation_safety_matrix.py::test_sm4_rollback_restores_prior_revision",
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
        cmd = [
            str(py),
            "-q",
            "--tb=line",
            *row["tests"],
        ]
        print(f"==> {row['id']}", flush=True)
        proc = subprocess.run(cmd, cwd=str(ROOT), text=True, capture_output=True)
        passed = proc.returncode == 0
        if not passed:
            all_ok = False
            print(proc.stdout[-2000:] if proc.stdout else "", flush=True)
            print(proc.stderr[-2000:] if proc.stderr else "", flush=True)
        else:
            print("    pass", flush=True)
        results.append(
            {
                **row,
                "passed": passed,
                "exit_code": proc.returncode,
            }
        )

    payload = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": _git_sha(),
        "passed": sum(1 for r in results if r["passed"]),
        "n": len(results),
        "rows": results,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Remediation safety matrix (#319)",
        "",
        f"Generated: `{payload['generated_at']}` · git `{payload['git_sha']}`",
        "",
        f"**{payload['passed']}/{payload['n']}** invariants held.",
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
            "- Policy-gated remediations: approval cannot bypass BLOCK; "
            "REQUIRE_APPROVAL gates execution until approved.",
            "- Concurrent approve is single-use; verified rollback applies once and "
            "restores the prior revision.",
            "- Failed validation (`FAILED_VALIDATION`) routes to **DEGRADED**, not RESOLVED "
            "(health-check before resolve).",
            "",
            "## Regenerate",
            "",
            "```bash",
            "make remediation-safety-matrix",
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
