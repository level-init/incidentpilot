#!/usr/bin/env python3
"""Frozen rule-based RCA ranker (rule_baseline.v1).

IMPORTANT — written from snapshot *signal shapes* in the fault catalog, not from
Gemini rankings. Do not retune these constants after looking at LLM results.
If the LLM ties or loses to this baseline, report that honestly.
"""

from __future__ import annotations

from typing import Any

RULES_VERSION = "rule_baseline.v1"

# Human-readable freeze note (also embedded in eval artifacts).
RULES_SPEC = """
rule_baseline.v1 — frozen before Gemini repeat runs.

Inputs (sanitized snapshot only):
  observed_service_signals[].service + signals
    {error_rate, latency_ms, alloc_mb, cpu_burn_ms, queue_delay_ms,
     max_inflight, error_status}
  change_events[].type

Rules:
1. Per-service loudness = max(
     error_rate or 0,
     min(latency_ms, 30000)/30000 if latency_ms else 0,
     1.0 if alloc_mb else 0,
     1.0 if cpu_burn_ms else 0,
     1.0 if queue_delay_ms else 0,
     1.0 if max_inflight is not None else 0,
     1.0 if error_status == 401 else 0,
   )
2. Loudest service wins. Ties: higher error_rate, then higher latency_ms,
   then service name ascending.
3. Map loudest service → primary fault key:
     auth         → bad_config
     notification → queue_backlog
     inventory    → db_exhaustion
     checkout     → cpu_exhaustion   # deliberately ignores alloc_mb vs cpu
     gateway      → cascading_failure
     payment      → dependency_timeout if payment latency_ms >= 10000
                    else bad_deploy if any DEPLOYMENT change_event
                    else bad_deploy
4. If two or more services have loudness > 0.2, place cascading_failure
   first (unless the primary from rule 3 is already cascading_failure).
5. Append remaining candidates in this fixed pad order (skip duplicates):
     cascading_failure, dependency_timeout, bad_deploy, db_exhaustion,
     cpu_exhaustion, memory_leak, queue_backlog, bad_config
""".strip()

# Service → primary class (checkout intentionally collapses leak vs CPU).
_SERVICE_PRIMARY: dict[str, str] = {
    "auth": "bad_config",
    "notification": "queue_backlog",
    "inventory": "db_exhaustion",
    "checkout": "cpu_exhaustion",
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


def _loudness(signals: dict[str, Any]) -> tuple[float, float, float]:
    """Return (loudness, error_rate, latency_ms) for tie-breaks."""
    err = float(signals.get("error_rate") or 0.0)
    lat = float(signals.get("latency_ms") or 0.0)
    lat_n = min(lat, 30_000.0) / 30_000.0 if lat else 0.0
    parts = [err, lat_n]
    if signals.get("alloc_mb") is not None:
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


def _payment_primary(signals_by_service: dict[str, dict[str, Any]], changes: list[str]) -> str:
    pay = signals_by_service.get("payment") or {}
    lat = float(pay.get("latency_ms") or 0.0)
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

    ranked: list[str] = []

    def _place(key: str) -> None:
        k = _norm_key(key)
        if k in cand_set and k not in ranked:
            ranked.append(k)

    if scored:
        # Sort: loudness desc, error desc, latency desc, name asc.
        scored.sort(key=lambda t: (-t[0], -t[1], -t[2], t[3]))
        loudest = scored[0][3]
        if loudest == "payment":
            primary = _payment_primary(signals_by_service, changes)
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
