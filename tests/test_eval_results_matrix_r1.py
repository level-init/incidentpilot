"""R1: eval results matrix script contracts."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_matrix_script_lists_all_eight_scenarios() -> None:
    py = (ROOT / "scripts/eval_results_matrix.py").read_text(encoding="utf-8")
    for name in (
        "bad-deployment",
        "dependency-timeout",
        "db-exhaustion",
        "memory-leak",
        "cpu-exhaustion",
        "queue-backlog",
        "bad-config",
        "cascading-failure",
    ):
        assert name in py
    assert "eval-results.json" in py
    assert "NOT an LLM top-k" in py


def test_makefile_target() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "eval-results-matrix" in makefile
