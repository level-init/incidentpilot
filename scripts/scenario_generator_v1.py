#!/usr/bin/env python3
"""Pass C / #314: seeded sanitized-snapshot generator (scenario_generator.v1).

Produces *new* closed-set variants by varying intensity, noise, change timing,
and optional resource-trend / trace hints. Does **not** invent GroundTruth labels
beyond the true_cause used by the offline evaluator.
"""

from __future__ import annotations

import copy
import hashlib
import random
from typing import Any, Literal

GENERATOR_VERSION = "scenario_generator.v1"

AblationMode = Literal["metrics_only", "metrics_plus_changes", "full"]

EASY_KEYS: tuple[str, ...] = (
    "bad_deploy",
    "dependency_timeout",
    "db_exhaustion",
    "memory_leak",
    "cpu_exhaustion",
    "queue_backlog",
    "bad_config",
    "cascading_failure",
)

# Mechanism templates (signal shapes) — independent of YAML catalog so Pass C
# can enrich memory_leak with trend without mutating frozen easy-tier snapshots.
_TEMPLATES: dict[str, dict[str, Any]] = {
    "bad_deploy": {
        "services": [("payment", {"error_rate": 0.85, "error_status": 500})],
        "symptoms": ["payment", "gateway"],
        "default_change": "DEPLOYMENT",
    },
    "dependency_timeout": {
        "services": [("payment", {"latency_ms": 12_000})],
        "symptoms": ["payment", "gateway"],
        "default_change": None,
    },
    "db_exhaustion": {
        "services": [
            (
                "inventory",
                {
                    "max_inflight": 0,
                    "error_rate": 1.0,
                    "error_status": 503,
                },
            )
        ],
        "symptoms": ["inventory", "gateway"],
        "default_change": None,
    },
    "memory_leak": {
        "services": [("checkout", {"alloc_mb": 8})],
        "symptoms": ["checkout", "gateway"],
        "default_change": None,
        "trend": True,
    },
    "cpu_exhaustion": {
        "services": [("checkout", {"cpu_burn_ms": 400})],
        "symptoms": ["checkout", "gateway"],
        "default_change": None,
    },
    "queue_backlog": {
        "services": [
            ("notification", {"queue_delay_ms": 1500, "latency_ms": 500})
        ],
        "symptoms": ["notification"],
        "default_change": None,
    },
    "bad_config": {
        "services": [
            ("auth", {"error_rate": 1.0, "error_status": 401})
        ],
        "symptoms": ["auth", "gateway"],
        "default_change": "CONFIG_CHANGE",
    },
    "cascading_failure": {
        "services": [
            ("payment", {"latency_ms": 2500, "error_rate": 0.4, "error_status": 500}),
            ("inventory", {"error_rate": 0.5, "error_status": 503}),
        ],
        "symptoms": ["payment", "inventory", "gateway"],
        "default_change": None,
    },
}

# Soft decoys only — avoid binary presence fields (alloc/cpu/queue/inflight/401)
# that rule loudness treats as 1.0 regardless of magnitude.
_NOISE_POOL: tuple[tuple[str, dict[str, Any]], ...] = (
    ("notification", {"latency_ms": 40, "error_rate": 0.01}),
    ("auth", {"error_rate": 0.02, "latency_ms": 30}),
    ("inventory", {"error_rate": 0.03, "latency_ms": 50}),
    ("payment", {"latency_ms": 120, "error_rate": 0.01}),
    ("checkout", {"latency_ms": 60, "error_rate": 0.02}),
    ("gateway", {"latency_ms": 80, "error_rate": 0.01}),
)


def _rng(seed: int, salt: str) -> random.Random:
    digest = hashlib.sha256(f"{seed}:{salt}".encode()).hexdigest()
    return random.Random(int(digest[:16], 16))


def _scale_signals(signals: dict[str, Any], intensity: float) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in signals.items():
        if isinstance(v, bool) or v is None:
            out[k] = v
            continue
        if isinstance(v, (int, float)) and k not in {"error_status", "max_inflight"}:
            scaled = float(v) * intensity
            out[k] = int(round(scaled)) if isinstance(v, int) else round(scaled, 4)
        else:
            out[k] = v
    return out


def _rising_alloc_series(base_mb: float, rng: random.Random) -> list[float]:
    step = max(0.5, base_mb / 4.0)
    start = max(1.0, base_mb - 3 * step)
    series = [round(start + i * step + rng.uniform(-0.1, 0.1), 2) for i in range(4)]
    # Enforce strictly increasing for trend detectors.
    for i in range(1, len(series)):
        if series[i] <= series[i - 1]:
            series[i] = round(series[i - 1] + 0.5, 2)
    return series


def generate_variant(
    true_cause: str,
    *,
    seed: int,
    variant_index: int = 0,
    intensity: float | None = None,
    noise_n: int | None = None,
    with_change: bool | None = None,
    with_traces: bool | None = None,
    with_alloc_trend: bool = True,
) -> dict[str, Any]:
    """One sanitized snapshot + metadata. Evaluator-only ``true_cause``."""
    key = true_cause.strip().lower().replace("-", "_")
    if key not in _TEMPLATES:
        raise KeyError(f"unsupported true_cause for generator: {true_cause}")
    tmpl = _TEMPLATES[key]
    rng = _rng(seed, f"{key}:{variant_index}")

    if intensity is None:
        intensity = rng.choice([0.6, 0.85, 1.0, 1.25, 1.5])
    if noise_n is None:
        noise_n = rng.choice([0, 1, 2])
    if with_change is None:
        with_change = bool(tmpl.get("default_change")) or rng.random() < 0.35
    if with_traces is None:
        with_traces = rng.random() < 0.5

    observed: list[dict[str, Any]] = []
    primary_services = {svc for svc, _ in tmpl["services"]}
    for svc, base_signals in tmpl["services"]:
        signals = _scale_signals(dict(base_signals), intensity)
        if key == "memory_leak" and with_alloc_trend:
            series = _rising_alloc_series(float(signals.get("alloc_mb") or 8), rng)
            signals["alloc_mb"] = series[-1]
            signals["alloc_mb_series"] = series
            signals["alloc_trend_mb_per_min"] = round(
                (series[-1] - series[0]) / max(1, len(series) - 1), 3
            )
        observed.append({"service": svc, "signals": signals})

    # Noise decoys on other services (low loudness).
    noise_added: list[str] = []
    candidates = [pair for pair in _NOISE_POOL if pair[0] not in primary_services]
    rng.shuffle(candidates)
    for svc, sigs in candidates[:noise_n]:
        observed.append({"service": svc, "signals": dict(sigs)})
        noise_added.append(svc)

    change_events: list[dict[str, Any]] = []
    if with_change:
        ctype = tmpl.get("default_change") or "DEPLOYMENT"
        # Timing: minutes since change (metadata only; no GT).
        age_min = rng.choice([5, 20, 45, 120, 360])
        change_events.append(
            {
                "type": str(ctype),
                "note": "recent change observed in change feed",
                "age_minutes": age_min,
            }
        )

    trace_hints: list[dict[str, Any]] = []
    if with_traces:
        for row in observed:
            sigs = row["signals"]
            lat = float(sigs.get("latency_ms") or 0)
            err = float(sigs.get("error_rate") or 0)
            if lat >= 500 or err >= 0.2:
                trace_hints.append(
                    {
                        "service": row["service"],
                        "p99_ms": int(lat) if lat else int(200 + 800 * err),
                        "error_spans": err >= 0.2,
                    }
                )

    snapshot = {
        "incident_summary": (
            "Users report elevated errors / latency in the commerce stack. "
            f"Synthetic variant seed={seed} idx={variant_index}."
        ),
        "symptom_services": list(tmpl["symptoms"]),
        "observed_service_signals": observed,
        "change_events": change_events,
        "trace_hints": trace_hints,
        "candidate_causes": [],
    }
    return {
        "id": f"{key}/s{seed}/v{variant_index}",
        "true_cause": key,
        "generator_version": GENERATOR_VERSION,
        "meta": {
            "seed": seed,
            "variant_index": variant_index,
            "intensity": intensity,
            "noise_services": noise_added,
            "with_change": with_change,
            "with_traces": with_traces,
            "with_alloc_trend": with_alloc_trend and key == "memory_leak",
        },
        "snapshot": snapshot,
    }


def apply_ablation(snapshot: dict[str, Any], mode: AblationMode) -> dict[str, Any]:
    """Return a copy with fields stripped per ablation mode."""
    snap = copy.deepcopy(snapshot)
    if mode == "metrics_only":
        snap["change_events"] = []
        snap["trace_hints"] = []
    elif mode == "metrics_plus_changes":
        snap["trace_hints"] = []
    elif mode == "full":
        pass
    else:
        raise ValueError(f"unknown ablation mode: {mode}")
    return snap


def generate_suite(
    *,
    seed: int = 314,
    n_per_class: int = 5,
    keys: tuple[str, ...] | None = None,
    with_alloc_trend: bool = True,
) -> list[dict[str, Any]]:
    """Deterministic suite: ``n_per_class`` variants for each easy key."""
    out: list[dict[str, Any]] = []
    for key in keys or EASY_KEYS:
        for i in range(n_per_class):
            out.append(
                generate_variant(
                    key,
                    seed=seed,
                    variant_index=i,
                    with_alloc_trend=with_alloc_trend,
                )
            )
    return out
