#!/usr/bin/env python3
"""R1 / #306: run all scored scenarios + eval; write docs/eval-results.{json,md}."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = (
    "bad-deployment",
    "dependency-timeout",
    "db-exhaustion",
    "memory-leak",
    "cpu-exhaustion",
    "queue-backlog",
    "bad-config",
    "cascading-failure",
)
OUT_JSON = ROOT / "docs" / "eval-results.json"
OUT_MD = ROOT / "docs" / "eval-results.md"


def _run(cmd: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(ROOT),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def _python() -> str:
    venv = ROOT / ".venv" / "bin" / "python"
    return str(venv) if venv.is_file() else sys.executable


def _scenario_env() -> dict[str, str]:
    env = os.environ.copy()
    parts = [
        str(ROOT / "scenario_runner"),
        str(ROOT / "simulation"),
        str(ROOT / "shared"),
        str(ROOT / "adapters"),
        str(ROOT / "evaluator"),
        env.get("PYTHONPATH", ""),
    ]
    env["PYTHONPATH"] = os.pathsep.join(p for p in parts if p)
    return env


def _git_sha() -> str:
    proc = _run(["git", "rev-parse", "--short", "HEAD"])
    return proc.stdout.strip() if proc.returncode == 0 else "unknown"


def _parse_json_stdout(stdout: str) -> dict:
    text = stdout.strip()
    if not text:
        raise ValueError("empty stdout")
    # CLI prints a single JSON object
    return json.loads(text)


def main() -> int:
    py = _python()
    if not (ROOT / ".venv" / "bin" / "python").is_file():
        print("missing .venv — run: make bootstrap", file=sys.stderr)
        return 127

    print(f"==> eval results matrix ({len(SCENARIOS)} scenarios)")

    if os.environ.get("SKIP_COMPOSE", "0") != "1":
        print("==> compose-core + migrate")
        c = _run(["make", "compose-core"])
        if c.returncode != 0:
            print(c.stdout + c.stderr, file=sys.stderr)
            return c.returncode
        m = _run(["make", "migrate"])
        if m.returncode != 0:
            print(m.stdout + m.stderr, file=sys.stderr)
            return m.returncode

    if os.environ.get("SKIP_ISOLATION", "0") != "1":
        print("==> test-isolation (once)")
        iso = _run(["make", "test-isolation"])
        if iso.returncode != 0:
            print(iso.stdout + iso.stderr, file=sys.stderr)
            return iso.returncode
    else:
        print("==> SKIP_ISOLATION=1")

    env = _scenario_env()
    rows: list[dict] = []
    ok_ops = ok_pm = ok_both = failed = 0

    for name in SCENARIOS:
        print(f"\n==> scenario NAME={name}")
        scored = _run(
            [py, "-m", "incidentpilot_scenario_runner", "scored", name],
            env=env,
        )
        if scored.returncode != 0:
            print(scored.stdout + scored.stderr, file=sys.stderr)
            rows.append(
                {
                    "name": name,
                    "scenario_key": None,
                    "status": "SCORED_FAILED",
                    "passed_operational": None,
                    "passed_postmortem": None,
                    "both_passed": None,
                    "error": f"scored_exit_{scored.returncode}",
                }
            )
            failed += 1
            continue

        try:
            scored_payload = _parse_json_stdout(scored.stdout)
        except (json.JSONDecodeError, ValueError) as exc:
            rows.append(
                {
                    "name": name,
                    "scenario_key": None,
                    "status": "SCORED_PARSE_FAILED",
                    "passed_operational": None,
                    "passed_postmortem": None,
                    "both_passed": None,
                    "error": str(exc),
                }
            )
            failed += 1
            continue

        print(f"==> eval ({name})")
        evaluated = _run(
            [py, "-m", "incidentpilot_scenario_runner", "eval"],
            env=env,
        )
        if evaluated.returncode != 0:
            print(evaluated.stdout + evaluated.stderr, file=sys.stderr)
            rows.append(
                {
                    "name": name,
                    "scenario_key": scored_payload.get("scenario_key"),
                    "run_id": scored_payload.get("run_id"),
                    "status": "EVAL_FAILED",
                    "passed_operational": None,
                    "passed_postmortem": None,
                    "both_passed": None,
                    "error": f"eval_exit_{evaluated.returncode}",
                }
            )
            failed += 1
            continue

        try:
            ev = _parse_json_stdout(evaluated.stdout)
        except (json.JSONDecodeError, ValueError) as exc:
            rows.append(
                {
                    "name": name,
                    "scenario_key": scored_payload.get("scenario_key"),
                    "status": "EVAL_PARSE_FAILED",
                    "passed_operational": None,
                    "passed_postmortem": None,
                    "both_passed": None,
                    "error": str(exc),
                }
            )
            failed += 1
            continue

        ops = bool(ev.get("passed_operational"))
        pm = bool(ev.get("passed_postmortem"))
        both = ops and pm
        if ops:
            ok_ops += 1
        if pm:
            ok_pm += 1
        if both:
            ok_both += 1

        rows.append(
            {
                "name": name,
                "scenario_key": ev.get("scenario_key"),
                "run_id": ev.get("run_id"),
                "incident_id": ev.get("incident_id"),
                "status": ev.get("status"),
                "passed_operational": ops,
                "passed_postmortem": pm,
                "both_passed": both,
                "family_count": ev.get("family_count"),
                "error": None,
            }
        )
        print(f"    ops_pass={ops} pm_pass={pm}")

    total = len(SCENARIOS)
    payload = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": _git_sha(),
        "llm_provider": os.environ.get("LLM_PROVIDER", "fake"),
        "harness": "level2_scored_vertical",
        "note": (
            "Deterministic Level-2 scored harness + GroundTruth dual-stage pins "
            "(operational @ RESOLVED, postmortem @ CLOSED). "
            "This is NOT an LLM top-k ranking experiment."
        ),
        "totals": {
            "scenarios": total,
            "ops_passed": ok_ops,
            "postmortem_passed": ok_pm,
            "both_passed": ok_both,
            "failed": failed,
        },
        "scenarios": rows,
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def mark(v: bool | None) -> str:
        if v is True:
            return "pass"
        if v is False:
            return "fail"
        return "—"

    totals = payload["totals"]
    lines = [
        "# Eval results matrix (R1 / #306)",
        "",
        f"Generated: `{payload['generated_at']}` · git `{payload['git_sha']}` · "
        f"LLM `{payload['llm_provider']}`",
        "",
        payload["note"],
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Scenarios run | **{totals['scenarios']}** |",
        f"| Operational pin passed | **{totals['ops_passed']}/{totals['scenarios']}** |",
        f"| Postmortem pin passed | **{totals['postmortem_passed']}/{totals['scenarios']}** |",
        f"| Both stages passed | **{totals['both_passed']}/{totals['scenarios']}** |",
        f"| Failed (scored/eval error) | {totals['failed']} |",
        "",
        "## Per scenario",
        "",
        "| NAME | Key | Ops | Postmortem | Both | Status |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        lines.append(
            f"| `{r.get('name')}` | `{r.get('scenario_key') or '—'}` | "
            f"{mark(r.get('passed_operational'))} | {mark(r.get('passed_postmortem'))} | "
            f"{mark(r.get('both_passed'))} | {r.get('status')} |"
        )
    lines += [
        "",
        "## Resume-safe wording",
        "",
        f"- Scored **{totals['both_passed']}/{totals['scenarios']}** injected-fault "
        "ScenarioRuns (operational + postmortem GroundTruth pins, Level-2 harness, "
        f"`LLM_PROVIDER={payload['llm_provider']}`).",
        "- Do **not** claim LLM top-k ranking from this matrix; that needs a separate "
        "ranking experiment.",
        "",
        "## Regenerate",
        "",
        "```bash",
        "make eval-results-matrix",
        "```",
        "",
        "Machine-readable: [eval-results.json](eval-results.json).",
        "",
    ]
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"wrote {OUT_JSON.relative_to(ROOT)}")
    print(f"wrote {OUT_MD.relative_to(ROOT)}")
    print(
        f"summary both_passed={ok_both}/{total} failed={failed}",
    )
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
