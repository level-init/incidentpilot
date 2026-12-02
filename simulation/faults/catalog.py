"""Scenario-class injectors → target service + effects (E5 + Pass B hard tier).

Injector ids match product scenario classes so the scenario runner can activate
them. Effects are mechanism-only (latency, errors, CPU, memory, queue). No
GroundTruth / answer-key fields are exposed on metrics.
"""

from __future__ import annotations

from typing import Any

# Canonical injector id → one or more (service, default effects) activations.
CATALOG: dict[str, list[dict[str, Any]]] = {
    "bad_deploy": [
        {
            "service": "payment",
            "effects": {
                "error_rate": 0.85,
                "error_status": 500,
                "error_detail": "upstream processing error",
            },
        }
    ],
    "dependency_timeout": [
        {
            "service": "payment",
            "effects": {
                # Exceeds gateway httpx timeout (10s) → gateway 503 / latency.
                "latency_ms": 12_000,
            },
        }
    ],
    "db_exhaustion": [
        {
            "service": "inventory",
            "effects": {
                "max_inflight": 0,
                "error_rate": 1.0,
                "error_status": 503,
                "error_detail": "resource unavailable",
            },
        }
    ],
    "memory_leak": [
        {
            "service": "checkout",
            "effects": {
                # Pass D / #316: absolute MB alone was dismissed by Gemini; expose growth.
                "alloc_mb": 8,
                "alloc_mb_series": [2.0, 4.0, 6.0, 8.0],
                "alloc_trend_mb_per_min": 2.0,
            },
        }
    ],
    "cpu_exhaustion": [
        {
            "service": "checkout",
            "effects": {
                "cpu_burn_ms": 400,
            },
        }
    ],
    "queue_backlog": [
        {
            "service": "notification",
            "effects": {
                "queue_delay_ms": 1500,
                "latency_ms": 500,
            },
        }
    ],
    "bad_config": [
        {
            "service": "auth",
            "effects": {
                "error_rate": 1.0,
                "error_status": 401,
                "error_detail": "invalid session",
            },
        }
    ],
    "cascading_failure": [
        {
            "service": "payment",
            "effects": {
                "latency_ms": 2500,
                "error_rate": 0.4,
                "error_status": 500,
                "error_detail": "upstream processing error",
            },
        },
        {
            "service": "inventory",
            "effects": {
                "error_rate": 0.5,
                "error_status": 503,
                "error_detail": "resource unavailable",
            },
        },
    ],
    # --- Pass B / hard tier (decoy-friendly telemetry; GT stays evaluator-only) ---
    "innocent_deploy": [
        {
            # Loud decoy on payment (looks like bad_deploy) + true inventory exhaustion.
            "service": "payment",
            "effects": {
                "error_rate": 0.55,
                "error_status": 500,
                "error_detail": "upstream processing error",
            },
        },
        {
            "service": "inventory",
            "effects": {
                "max_inflight": 0,
                "error_rate": 1.0,
                "error_status": 503,
                "error_detail": "resource unavailable",
            },
        },
    ],
    "delayed_deploy": [
        {
            # Warm-up delayed symptom: modest payment errors after a deploy.
            "service": "payment",
            "effects": {
                "error_rate": 0.35,
                "error_status": 500,
                "error_detail": "upstream processing error",
                "latency_ms": 800,
                "error_ramp": "gradual_after_warmup",
            },
        }
    ],
    "canary_partial": [
        {
            # Intermittent canary: partial replica bad — low error rate + deploy.
            "service": "payment",
            "effects": {
                "error_rate": 0.18,
                "error_status": 500,
                "error_detail": "upstream processing error",
                "replica_spread": "partial",
            },
        }
    ],
    "rollback_ineffective": [
        {
            # Looks like bad_deploy, but dependency latency is the lasting cause.
            "service": "payment",
            "effects": {
                "error_rate": 0.5,
                "error_status": 500,
                "error_detail": "upstream processing error",
                "latency_ms": 12_000,
                "symptoms_after_rollback": "unchanged",
            },
        }
    ],
    "red_herring": [
        {
            # Loud unrelated queue noise.
            "service": "notification",
            "effects": {
                "queue_delay_ms": 2500,
                "latency_ms": 900,
                "alert_severity": "page",
            },
        },
        {
            # Quiet true cause on auth.
            "service": "auth",
            "effects": {
                "error_rate": 0.25,
                "error_status": 401,
                "error_detail": "invalid session",
                "alert_severity": "ticket",
            },
        },
    ],
}


# Pass D / #316: change-feed discriminators for sanitized snapshots (no GT labels).
# Used by top-k snapshot builder; not applied as injector runtime effects.
CHANGE_FEED: dict[str, list[dict[str, Any]]] = {
    "bad_deploy": [
        {
            "type": "DEPLOYMENT",
            "target_service": "payment",
            "age_minutes": 20,
            "note": "recent change observed in change feed",
        }
    ],
    "bad_config": [
        {
            "type": "CONFIG_CHANGE",
            "target_service": "auth",
            "age_minutes": 30,
            "note": "recent change observed in change feed",
        }
    ],
    "innocent_deploy": [
        {
            "type": "DEPLOYMENT",
            "target_service": "payment",
            "age_minutes": 15,
            "note": "recent change observed in change feed",
        }
    ],
    "delayed_deploy": [
        {
            "type": "DEPLOYMENT",
            "target_service": "payment",
            "age_minutes": 180,
            "note": "older deploy; symptoms rose after warm-up window",
        }
    ],
    "canary_partial": [
        {
            "type": "DEPLOYMENT",
            "target_service": "payment",
            "age_minutes": 25,
            "canary_percent": 10,
            "note": "canary / partial rollout observed in change feed",
        }
    ],
    "rollback_ineffective": [
        {
            "type": "DEPLOYMENT",
            "target_service": "payment",
            "age_minutes": 45,
            "note": "prior deployment observed in change feed",
        },
        {
            "type": "ROLLBACK",
            "target_service": "payment",
            "age_minutes": 12,
            "rollback_of": "payment",
            "note": "rollback completed; check whether symptoms cleared",
        },
    ],
}


def injectors_for_service(service: str) -> list[str]:
    found: list[str] = []
    for injector_id, steps in CATALOG.items():
        if any(step["service"] == service for step in steps):
            found.append(injector_id)
    return found


def resolve_effects(
    injector_id: str,
    service: str,
    *,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if injector_id not in CATALOG:
        raise KeyError(f"unknown injector: {injector_id}")
    matches = [s for s in CATALOG[injector_id] if s["service"] == service]
    if not matches:
        raise KeyError(f"injector {injector_id} not hosted on service {service}")
    effects = dict(matches[0]["effects"])
    if overrides:
        # Allow param tweaks only — never attach answer-key fields.
        forbidden = {"root_cause", "ground_truth", "answer_key", "actual_root_cause"}
        bad = forbidden.intersection(overrides)
        if bad:
            raise KeyError(f"forbidden override fields: {sorted(bad)}")
        effects.update(overrides)
    return effects


def activation_plan(injector_id: str) -> list[dict[str, Any]]:
    if injector_id not in CATALOG:
        raise KeyError(f"unknown injector: {injector_id}")
    return list(CATALOG[injector_id])
