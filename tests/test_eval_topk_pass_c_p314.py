"""Pass C / #314: generator, ablations, rule v2 memory-leak trend."""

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


def test_generator_suite_deterministic():
    gen = _load("scenario_generator_v1", "scripts/scenario_generator_v1.py")
    a = gen.generate_suite(seed=314, n_per_class=3)
    b = gen.generate_suite(seed=314, n_per_class=3)
    assert len(a) == 24
    assert [x["id"] for x in a] == [x["id"] for x in b]
    assert a[0]["snapshot"] == b[0]["snapshot"]
    leak = next(x for x in a if x["true_cause"] == "memory_leak")
    sigs = leak["snapshot"]["observed_service_signals"][0]["signals"]
    assert "alloc_mb_series" in sigs
    assert float(sigs["alloc_trend_mb_per_min"]) > 0


def test_ablation_strips_fields():
    gen = _load("scenario_generator_v1", "scripts/scenario_generator_v1.py")
    item = gen.generate_variant(
        "bad_deploy",
        seed=1,
        variant_index=0,
        with_change=True,
        with_traces=True,
    )
    full = gen.apply_ablation(item["snapshot"], "full")
    assert full["change_events"]
    metrics = gen.apply_ablation(item["snapshot"], "metrics_only")
    assert metrics["change_events"] == []
    assert metrics["trace_hints"] == []
    plus = gen.apply_ablation(item["snapshot"], "metrics_plus_changes")
    assert plus["change_events"]
    assert plus["trace_hints"] == []


def test_v2_beats_v1_on_memory_leak_trend():
    gen = _load("scenario_generator_v1", "scripts/scenario_generator_v1.py")
    v1 = _load("rule_baseline_v1", "scripts/rule_baseline_v1.py")
    v2 = _load("rule_baseline_v2", "scripts/rule_baseline_v2.py")
    candidates = list(gen.EASY_KEYS)
    suite = [
        gen.generate_variant("memory_leak", seed=314, variant_index=i)
        for i in range(5)
    ]
    v1_hits = 0
    v2_hits = 0
    for item in suite:
        snap = gen.apply_ablation(item["snapshot"], "full")
        r1 = v1.rank_rule_baseline(snap, candidates)
        r2 = v2.rank_rule_baseline(snap, candidates)
        if "memory_leak" in [x.replace("-", "_") for x in r1[:3]]:
            v1_hits += 1
        if "memory_leak" in [x.replace("-", "_") for x in r2[:3]]:
            v2_hits += 1
    assert v2_hits == 5
    assert v2_hits > v1_hits


def test_v2_keeps_cpu_when_no_alloc():
    gen = _load("scenario_generator_v1", "scripts/scenario_generator_v1.py")
    v2 = _load("rule_baseline_v2", "scripts/rule_baseline_v2.py")
    item = gen.generate_variant(
        "cpu_exhaustion",
        seed=7,
        variant_index=0,
        noise_n=0,
        with_change=False,
        with_traces=False,
    )
    ranked = v2.rank_rule_baseline(item["snapshot"], list(gen.EASY_KEYS))
    assert ranked[0].replace("-", "_") == "cpu_exhaustion"


def test_makefile_and_script():
    mk = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "eval-topk-pass-c" in mk
    assert (ROOT / "scripts" / "eval_topk_pass_c.py").is_file()
    assert (ROOT / "scripts" / "scenario_generator_v1.py").is_file()
    assert (ROOT / "scripts" / "rule_baseline_v2.py").is_file()
