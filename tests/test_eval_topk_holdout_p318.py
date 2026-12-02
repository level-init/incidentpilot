"""Held-out suite / #318: sealed keys, builders, signal-matched rule smoke."""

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


def test_sealed_keys_match_suite_builders():
    hold = _load("held_out_suite_v1", "scripts/held_out_suite_v1.py")
    sealed = hold.load_sealed_keys()
    assert sealed["frozen_prompt"] == "topk-rca.v2"
    assert sealed["frozen_tag"] == "pass-d"
    suite = hold.build_suite()
    assert len(suite) >= 15
    assert len(suite) == len(sealed["cases"])
    assert {c["id"] for c in suite} == {c["id"] for c in sealed["cases"]}
    for item, meta in zip(suite, sealed["cases"], strict=True):
        assert item["true_cause"] == meta["true_cause"]
        assert item["snapshot"]["observed_service_signals"]


def test_closed_set_size_and_random_formula():
    hold = _load("held_out_suite_v1", "scripts/held_out_suite_v1.py")
    cands = hold.closed_set()
    assert len(cands) == 17
    # Documented chance levels differ from easy-8 (37.5%).
    assert abs((3 / len(cands)) - (3 / 17)) < 1e-9


def test_signals_rule_runs_on_suite():
    hold = _load("held_out_suite_v1", "scripts/held_out_suite_v1.py")
    sig = _load("rule_baseline_signals_v1", "scripts/rule_baseline_signals_v1.py")
    cands = hold.closed_set()
    for item in hold.build_suite():
        ranked = sig.rank_rule_baseline(item["snapshot"], cands)
        assert set(ranked) == set(cands)
        assert len(ranked) == len(cands)


def test_makefile_target():
    mk = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "eval-topk-holdout" in mk
    assert (ROOT / "docs" / "held-out-answer-keys-v1.json").is_file()
