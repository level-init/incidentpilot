"""Diagnosis tripwire unit tests (#322)."""

from __future__ import annotations

from incidentpilot_shared.diagnosis_tripwire import tripwire_llm_outside_rule_topk


def test_tripwire_flags_when_llm_top1_outside_rule_top3() -> None:
    rule = [
        "bad_deploy",
        "cascading_failure",
        "dependency_timeout",
        "memory_leak",
    ]
    llm = ["memory_leak", "bad_deploy", "cpu_exhaustion"]
    v = tripwire_llm_outside_rule_topk(llm, rule, k=3)
    assert v.flagged is True
    assert v.llm_top1 == "memory_leak"
    assert v.rule_topk == ("bad_deploy", "cascading_failure", "dependency_timeout")


def test_tripwire_quiet_when_llm_top1_in_rule_top3() -> None:
    rule = ["bad_deploy", "cascading_failure", "dependency_timeout"]
    llm = ["dependency_timeout", "memory_leak", "bad_deploy"]
    v = tripwire_llm_outside_rule_topk(llm, rule, k=3)
    assert v.flagged is False
    assert v.llm_top1 == "dependency_timeout"


def test_tripwire_normalizes_hyphens() -> None:
    rule = ["bad_deploy", "cpu_exhaustion", "db_exhaustion"]
    llm = ["bad-deploy", "memory-leak"]
    v = tripwire_llm_outside_rule_topk(llm, rule, k=3)
    assert v.flagged is False
    assert v.llm_top1 == "bad_deploy"


def test_tripwire_empty_llm_flags() -> None:
    v = tripwire_llm_outside_rule_topk([], ["bad_deploy"], k=3)
    assert v.flagged is True
    assert v.reason == "empty_llm_ranking"
