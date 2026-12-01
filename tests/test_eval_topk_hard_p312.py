"""Pass B / #312: hard-tier definitions + rule should miss decoys."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

HARD = (
    "innocent-deploy",
    "delayed-deploy",
    "canary-partial",
    "rollback-ineffective",
    "red-herring",
)


def _load(name: str, rel: str):
    for p in (
        ROOT / "scripts",
        ROOT / "simulation",
        ROOT / "scenario_runner",
        ROOT / "adapters",
        ROOT / "shared",
    ):
        s = str(p)
        if s not in sys.path:
            sys.path.insert(0, s)
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def topk():
    return _load("eval_topk_matrix", "scripts/eval_topk_matrix.py")


@pytest.fixture(scope="module")
def rules():
    return _load("rule_baseline_v1", "scripts/rule_baseline_v1.py")


def test_hard_yaml_resolves():
    from incidentpilot_scenario_runner.definitions import resolve_scenario_name

    for name in HARD:
        d = resolve_scenario_name(name)
        assert d.injector_id
        assert d.key in {
            "innocent_deploy",
            "delayed_deploy",
            "canary_partial",
            "rollback_ineffective",
            "red_herring",
        }


def test_frozen_rule_misses_hard_decoys(topk, rules):
    """rule_baseline.v1 must not be retuned — expect mostly top-3 misses on hard."""
    from faults.catalog import CATALOG
    from incidentpilot_scenario_runner.definitions import (
        load_all_definitions,
        resolve_scenario_name,
    )

    candidates = sorted({d.key for d in load_all_definitions()})
    assert len(candidates) >= 13
    hits = 0
    for name in HARD:
        d = resolve_scenario_name(name)
        snap = topk.build_sanitized_snapshot(d, CATALOG)
        ranked = rules.rank_rule_baseline(snap, candidates)
        true = d.key.replace("-", "_")
        top3 = [x.replace("-", "_") for x in ranked[:3]]
        if true in top3:
            hits += 1
    # Loudest-signal rules should fail on most decoy cases (allow ≤2 accidental hits).
    assert hits <= 2


def test_makefile_and_script():
    mk = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "eval-topk-hard" in mk
    assert (ROOT / "scripts" / "eval_topk_hard.py").is_file()
    assert (ROOT / "deploy" / "db" / "migrations" / "0035_hard_tier_scenarios_p312.sql").is_file()
