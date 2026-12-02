"""R2b: repeats harness — baselines + rules freeze (no live Gemini)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    path = ROOT / rel
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT / "scripts"))
    sys.path.insert(0, str(ROOT / "simulation"))
    sys.path.insert(0, str(ROOT / "scenario_runner"))
    sys.path.insert(0, str(ROOT / "adapters"))
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def repeats():
    return _load("eval_topk_repeats", "scripts/eval_topk_repeats.py")


@pytest.fixture(scope="module")
def rules():
    return _load("rule_baseline_v1", "scripts/rule_baseline_v1.py")


@pytest.fixture(scope="module")
def topk():
    return _load("eval_topk_matrix", "scripts/eval_topk_matrix.py")


def test_random_baseline_matches_analytic(repeats):
    out = repeats.random_topk_rate(n_candidates=8, k=3, trials=50_000, seed=7)
    assert abs(out["topk_analytic"] - 3 / 8) < 1e-9
    assert abs(out["top1_analytic"] - 1 / 8) < 1e-9
    # Monte Carlo should be within ~1.5pp of analytic at 50k trials.
    assert abs(out["topk_rate"] - out["topk_analytic"]) < 0.015
    assert abs(out["top1_rate"] - out["top1_analytic"]) < 0.015


def test_rules_frozen_spec_present(rules):
    assert rules.RULES_VERSION == "rule_baseline.v1"
    assert "frozen before gemini" in rules.RULES_SPEC.lower()
    assert "checkout" in rules.RULES_SPEC
    assert "cpu_exhaustion" in rules.RULES_SPEC
    # Deliberate: checkout maps to cpu, not memory — do not retune on LLM misses.
    assert "deliberately" in rules.RULES_SPEC.lower()


def test_rule_baseline_deterministic(rules, topk):
    sys.path.insert(0, str(ROOT / "simulation"))
    sys.path.insert(0, str(ROOT / "scenario_runner"))
    from faults.catalog import CATALOG
    from incidentpilot_scenario_runner.definitions import (
        load_all_definitions,
        resolve_scenario_name,
    )

    candidates = sorted({d.key for d in load_all_definitions()})
    # Pass B added hard-tier keys; closed set is easy 8 + hard (≥13 total).
    assert len(candidates) >= 8
    definition = resolve_scenario_name("bad-deployment")
    snap = topk.build_sanitized_snapshot(definition, CATALOG)
    a = rules.rank_rule_baseline(snap, candidates)
    b = rules.rank_rule_baseline(snap, candidates)
    assert a == b
    assert set(a) == set(candidates)
    assert len(a) == len(candidates)


def test_rule_baseline_covers_all_faults(rules, topk):
    sys.path.insert(0, str(ROOT / "simulation"))
    sys.path.insert(0, str(ROOT / "scenario_runner"))
    from faults.catalog import CATALOG
    from incidentpilot_scenario_runner.definitions import (
        load_all_definitions,
        resolve_scenario_name,
    )

    candidates = sorted({d.key for d in load_all_definitions()})
    for name in repeats_module_order():
        definition = resolve_scenario_name(name)
        snap = topk.build_sanitized_snapshot(definition, CATALOG)
        ranked = rules.rank_rule_baseline(snap, candidates)
        assert definition.key in ranked


def repeats_module_order():
    return (
        "bad-deployment",
        "dependency-timeout",
        "db-exhaustion",
        "memory-leak",
        "cpu-exhaustion",
        "queue-backlog",
        "bad-config",
        "cascading-failure",
    )


def test_makefile_target():
    mk = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "eval-topk-repeats" in mk
