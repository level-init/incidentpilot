"""Pass D / #316: full ranking contract, leak trend, glossary, hard snapshots."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_full_permutation_required():
    topk = _load("eval_topk_matrix", "scripts/eval_topk_matrix.py")
    cands = ["bad_deploy", "memory_leak", "cpu_exhaustion"]
    ok, err = topk.normalize_closed_ranking(
        ["memory_leak", "cpu_exhaustion", "bad_deploy"], cands
    )
    assert err is None
    assert ok == ["memory_leak", "cpu_exhaustion", "bad_deploy"]
    bad, err2 = topk.normalize_closed_ranking(["bad_deploy", "memory_leak"], cands)
    assert bad is None
    assert err2 and "incomplete_permutation" in err2


def test_prompt_v2_and_glossary_leak_free():
    topk = _load("eval_topk_matrix", "scripts/eval_topk_matrix.py")
    assert topk.PROMPT_VERSION == "topk-rca.v2"
    from faults.catalog import CATALOG
    from incidentpilot_scenario_runner.definitions import (
        load_all_definitions,
        resolve_scenario_name,
    )

    definition = resolve_scenario_name("innocent-deploy")
    snap = topk.build_sanitized_snapshot(definition, CATALOG)
    candidates = sorted({d.key for d in load_all_definitions()})
    system, user = topk.build_prompt(snap, candidates)
    blob = system + "\n" + user
    topk.assert_snapshot_leak_free(snap, blob)
    assert "CANDIDATE_GLOSSARY" in user
    assert "innocent_deploy" in user
    assert "FULL permutation" in user or "full permutation" in user.lower()
    assert "topk-rca.v2" in system


def test_memory_leak_snapshot_has_trend():
    topk = _load("eval_topk_matrix", "scripts/eval_topk_matrix.py")
    from faults.catalog import CATALOG
    from incidentpilot_scenario_runner.definitions import resolve_scenario_name

    definition = resolve_scenario_name("memory-leak")
    snap = topk.build_sanitized_snapshot(definition, CATALOG)
    sigs = snap["observed_service_signals"][0]["signals"]
    assert "alloc_mb_series" in sigs
    assert float(sigs["alloc_trend_mb_per_min"]) > 0


def test_hard_change_feed_discriminators():
    topk = _load("eval_topk_matrix", "scripts/eval_topk_matrix.py")
    from faults.catalog import CATALOG, CHANGE_FEED
    from incidentpilot_scenario_runner.definitions import resolve_scenario_name

    assert "innocent_deploy" in CHANGE_FEED
    d = resolve_scenario_name("innocent-deploy")
    snap = topk.build_sanitized_snapshot(d, CATALOG)
    assert snap["change_events"]
    assert snap["change_events"][0].get("target_service") == "payment"

    rb = topk.build_sanitized_snapshot(
        resolve_scenario_name("rollback-ineffective"), CATALOG
    )
    types = [ev.get("type") for ev in rb["change_events"]]
    assert "ROLLBACK" in types

    canary = topk.build_sanitized_snapshot(
        resolve_scenario_name("canary-partial"), CATALOG
    )
    assert canary["change_events"][0].get("canary_percent") == 10
