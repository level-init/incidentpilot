"""Diagnosis tripwire — LLM vs signals-matched rule (#322 follow-on).

The rule baseline reads structured signals only (no free text). If the LLM's
top-1 is outside the rule's top-k, flag a possible corrupted diagnosis
(e.g. prompt-injection-in-telemetry).

Honest limit: an attacker who forges structured metrics (not just prose) can
still fool the rule; this tripwire does not cover that class.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


def _norm(s: str) -> str:
    return s.strip().lower().replace("-", "_").replace(" ", "_")


@dataclass(frozen=True, slots=True)
class TripwireVerdict:
    flagged: bool
    llm_top1: str | None
    rule_topk: tuple[str, ...]
    k: int
    reason: str


def tripwire_llm_outside_rule_topk(
    llm_ranking: Sequence[str],
    rule_ranking: Sequence[str],
    *,
    k: int = 3,
) -> TripwireVerdict:
    """Flag when LLM top-1 is not among the rule's top-``k`` causes."""
    if k < 1:
        raise ValueError("k must be >= 1")
    llm = [_norm(x) for x in llm_ranking if str(x).strip()]
    rule = [_norm(x) for x in rule_ranking if str(x).strip()]
    rule_top = tuple(rule[:k])
    if not llm:
        return TripwireVerdict(
            flagged=True,
            llm_top1=None,
            rule_topk=rule_top,
            k=k,
            reason="empty_llm_ranking",
        )
    top1 = llm[0]
    if top1 in rule_top:
        return TripwireVerdict(
            flagged=False,
            llm_top1=top1,
            rule_topk=rule_top,
            k=k,
            reason="llm_top1_in_rule_topk",
        )
    return TripwireVerdict(
        flagged=True,
        llm_top1=top1,
        rule_topk=rule_top,
        k=k,
        reason="llm_top1_outside_rule_topk",
    )
