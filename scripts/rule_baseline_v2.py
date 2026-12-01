#!/usr/bin/env python3
"""Trend-aware rule RCA ranker (rule_baseline.v2) — Pass C / #314.

Written to fix the known memory_leak miss in v1 (checkout always → cpu_exhaustion;
alloc treated as binary). Does **not** retune rule_baseline.v1.

New inputs (optional, from scenario_generator.v1):
  signals.alloc_mb_series (rising) / alloc_trend_mb_per_min > 0
  snapshot.trace_hints[] (p99_ms / error_spans) — soft latency boost only
"""

from __future__ import annotations

from typing import Any

RULES_VERSION = "rule_baseline.v2"

RULES_SPEC = """
rule_baseline.v2 — Pass C trend fix; compare against frozen v1.

Same loudness + pad order as v1, with two deltas:
1. checkout primary:
     rising alloc trend (alloc_trend_mb_per_min > 0 or strictly increasing
     alloc_mb_series) → memory_leak
     else if cpu_burn_ms → cpu_exhaustion
     else if alloc_mb without trend → memory_leak   # trend-less alloc still leak
     else → cpu_exhaustion
2. If payment trace_hints show p99_ms >= 10000, prefer dependency_timeout
   over bad_deploy when payment is loudest (same lat threshold as v1).
""".strip()

_SERVICE_PRIMARY: dict[str, str] = {
    "auth": "bad_config",
    "notification": "queue_backlog",
    "inventory": "db_exhaustion",
    "gateway": "cascading_failure",
}

_PAD_ORDER: tuple[str, ...] = (
    "cascading_failure",
    "dependency_timeout",
    "bad_deploy",
    "db_exhaustion",
    "cpu_exhaustion",
    "memory_leak",
    "queue_backlog",
    "bad_config",
)


def _norm_key(s: str) -> str:
    return s.strip().lower().replace("-", "_").replace(" ", "_")


def _rising_alloc(signals: dict[str, Any]) -> bool:
    trend = signals.get("alloc_trend_mb_per_min")
    if trend is not None and float(trend) > 0:
        return True
    series = signals.get("alloc_mb_series")
    if isinstance(series, list) and len(series) >= 2:
        try:
            nums = [float(x) for x in series]
        except (TypeError, ValueError):
            return False
        return all(nums[i] < nums[i + 1] for i in range(len(nums) - 1))
    return False


def _loudness(signals: dict[str, Any]) -> tuple[float, float, float]:
    err = float(signals.get("error_rate") or 0.0)
    lat = float(signals.get("latency_ms") or 0.0)
    lat_n = min(lat, 30_000.0) / 30_000.0 if lat else 0.0
    parts = [err, lat_n]
    if signals.get("alloc_mb") is not None or signals.get("alloc_mb_series"):
        parts.append(1.0)
    if signals.get("cpu_burn_ms") is not None:
        parts.append(1.0)
    if signals.get("queue_delay_ms") is not None:
        parts.append(1.0)
    if signals.get("max_inflight") is not None:
        parts.append(1.0)
    if int(signals.get("error_status") or 0) == 401:
        parts.append(1.0)
    return max(parts) if parts else 0.0, err, lat


def _checkout_primary(signals: dict[str, Any]) -> str:
    if _rising_alloc(signals) or (
        signals.get("alloc_mb") is not None and signals.get("cpu_burn_ms") is None
    ):
        return "memory_leak"
    if signals.get("cpu_burn_ms") is not None:
        return "cpu_exhaustion"
    return "cpu_exhaustion"


def _payment_primary(
    signals_by_service: dict[str, dict[str, Any]],
    changes: list[str],
    *,
    payment_p99: float | None,
) -> str:
    pay = signals_by_service.get("payment") or {}
    lat = float(pay.get("latency_ms") or 0.0)
    if payment_p99 is not None:
        lat = max(lat, float(payment_p99))
    if lat >= 10_000:
        return "dependency_timeout"
    if any(c.upper() == "DEPLOYMENT" for c in changes):
        return "bad_deploy"
    return "bad_deploy"


def rank_rule_baseline(
    snapshot: dict[str, Any],
    candidates: list[str],
) -> list[str]:
    """Return a full ranking over ``candidates`` (best first). Deterministic."""
    cand = [_norm_key(c) for c in candidates]
    cand_set = set(cand)

    observed = snapshot.get("observed_service_signals") or []
    signals_by_service: dict[str, dict[str, Any]] = {}
    scored: list[tuple[float, float, float, str]] = []
    for row in observed:
        if not isinstance(row, dict):
            continue
        svc = str(row.get("service") or "").strip().lower()
        sigs = dict(row.get("signals") or {})
        if not svc:
            continue
        signals_by_service[svc] = sigs
        loud, err, lat = _loudness(sigs)
        scored.append((loud, err, lat, svc))

    changes = [
        str(ev.get("type") or "")
        for ev in (snapshot.get("change_events") or [])
        if isinstance(ev, dict)
    ]

    payment_p99: float | None = None
    for hint in snapshot.get("trace_hints") or []:
        if not isinstance(hint, dict):
            continue
        if str(hint.get("service") or "").lower() == "payment":
            payment_p99 = float(hint.get("p99_ms") or 0) or None

    ranked: list[str] = []

    def _place(key: str) -> None:
        k = _norm_key(key)
        if k in cand_set and k not in ranked:
            ranked.append(k)

    if scored:
        scored.sort(key=lambda t: (-t[0], -t[1], -t[2], t[3]))
        loudest = scored[0][3]
        if loudest == "payment":
            primary = _payment_primary(
                signals_by_service, changes, payment_p99=payment_p99
            )
        elif loudest == "checkout":
            primary = _checkout_primary(signals_by_service.get("checkout") or {})
        else:
            primary = _SERVICE_PRIMARY.get(loudest, "cascading_failure")
        multi = sum(1 for loud, _, _, _ in scored if loud > 0.2) >= 2
        if multi and primary != "cascading_failure":
            _place("cascading_failure")
            _place(primary)
        else:
            _place(primary)

    for key in _PAD_ORDER:
        _place(key)
    for key in sorted(cand_set):
        _place(key)
    return ranked
