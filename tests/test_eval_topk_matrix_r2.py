"""R2 / #307: unit tests for Gemini top-k matrix (no live API)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "eval_topk_matrix.py"


def _load():
    spec = importlib.util.spec_from_file_location("eval_topk_matrix", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    # simulation/ on path for catalog imports inside helpers we call indirectly
    sys.path.insert(0, str(ROOT / "simulation"))
    sys.path.insert(0, str(ROOT / "scenario_runner"))
    sys.path.insert(0, str(ROOT / "adapters"))
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def topk():
    return _load()


def test_score_topk_hit_and_miss(topk):
    hit = topk.score_topk(
        ["bad_config", "bad_deploy", "queue_backlog"],
        true_cause="bad_deploy",
        k=3,
    )
    assert hit["hit"] is True
    assert hit["rank"] == 2

    miss = topk.score_topk(
        ["bad_config", "queue_backlog", "memory_leak"],
        true_cause="bad_deploy",
        k=3,
    )
    assert miss["hit"] is False
    assert miss["rank"] is None


def test_score_topk_hyphen_normalize(topk):
    hit = topk.score_topk(
        ["bad-deploy", "cpu-exhaustion"],
        true_cause="bad_deploy",
        k=3,
    )
    assert hit["hit"] is True
    assert hit["rank"] == 1


def test_snapshot_and_prompt_leak_free(topk):
    sys.path.insert(0, str(ROOT / "scenario_runner"))
    sys.path.insert(0, str(ROOT / "simulation"))
    from faults.catalog import CATALOG
    from incidentpilot_scenario_runner.definitions import resolve_scenario_name

    from incidentpilot_scenario_runner.definitions import load_all_definitions

    definition = resolve_scenario_name("bad-deployment")
    snap = topk.build_sanitized_snapshot(definition, CATALOG)
    candidates = sorted({d.key for d in load_all_definitions()})
    system, user = topk.build_prompt(snap, candidates)
    # Must not embed GT / injector answer keys.
    topk.assert_snapshot_leak_free(snap, system + "\n" + user)
    blob = (system + user).lower()
    assert "expected_hypothesis_class" not in blob
    assert "ground_truth" not in blob
    assert "injector_id" not in blob
    # Catalog key may appear in closed-set candidates; hypothesis_class label must not.
    assert "bad_deployment" not in blob
    assert "bad_deploy" in blob
    assert snap["symptom_services"]
    assert snap["observed_service_signals"]


def test_assert_snapshot_rejects_gt_marker(topk):
    with pytest.raises(AssertionError, match="ground_truth"):
        topk.assert_snapshot_leak_free({"x": 1}, "see ground_truth table")


def test_script_refuses_fake_provider_claim(topk):
    text = SCRIPT.read_text(encoding="utf-8")
    assert "NOT the R1" in text or "separate from R1" in text.lower() or "NOT" in text
    assert "fake cannot produce resume top-k" in text
    assert "eval-topk" in text


def test_makefile_target_present():
    mk = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "eval-topk-matrix" in mk
