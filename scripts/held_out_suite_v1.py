#!/usr/bin/env python3
"""Held-out RCA suite (held_out.v1) — authored with sealed answer keys.

Snapshots are built here from the sealed key list in
``docs/held-out-answer-keys-v1.json``. Do not edit cases after the first
measure run.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
KEYS_PATH = ROOT / "docs" / "held-out-answer-keys-v1.json"
SUITE_VERSION = "held_out.v1"

# Glossary for *new* held-out labels only (easy/Pass-B labels already in topk matrix).
HOLDOUT_GLOSSARY: dict[str, str] = {
    "retry_storm": (
        "Client retries amplify errors/latency against a slow dependency; "
        "the storm is the visible pattern, not a simple one-shot bad deploy."
    ),
    "gray_failure": (
        "Service mostly returns success but with severe latency / partial "
        "degradation; error_rate alone looks healthy."
    ),
    "dual_cause": (
        "Two independent faults are both real and concurrent; neither is a decoy."
    ),
    "misleading_deploy": (
        "A deploy exists on a service that is not the primary failing origin; "
        "the lasting cause is elsewhere."
    ),
}


def load_sealed_keys() -> dict[str, Any]:
    return json.loads(KEYS_PATH.read_text(encoding="utf-8"))


def _snap(
    *,
    summary: str,
    symptoms: list[str],
    observed: list[dict[str, Any]],
    changes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "incident_summary": summary,
        "symptom_services": symptoms,
        "observed_service_signals": observed,
        "change_events": list(changes or []),
        "trace_hints": [],
        "candidate_causes": [],
    }


def _build_snapshot(case_id: str) -> dict[str, Any]:
    """Deterministic snapshots keyed by sealed case id."""
    builders: dict[str, Any] = {
        "ho_easy_leak_steep": lambda: _snap(
            summary="Checkout latency rising; memory growth looks steep.",
            symptoms=["checkout", "gateway"],
            observed=[
                {
                    "service": "checkout",
                    "signals": {
                        "alloc_mb": 24,
                        "alloc_mb_series": [6.0, 12.0, 18.0, 24.0],
                        "alloc_trend_mb_per_min": 6.0,
                    },
                }
            ],
        ),
        "ho_easy_leak_slow": lambda: _snap(
            summary="Slow memory growth on checkout over a longer window.",
            symptoms=["checkout"],
            observed=[
                {
                    "service": "checkout",
                    "signals": {
                        "alloc_mb": 5.5,
                        "alloc_mb_series": [4.0, 4.5, 5.0, 5.5],
                        "alloc_trend_mb_per_min": 0.5,
                    },
                }
            ],
        ),
        "ho_easy_cpu_noisy": lambda: _snap(
            summary="Checkout CPU burn with light unrelated auth noise.",
            symptoms=["checkout", "gateway"],
            observed=[
                {"service": "checkout", "signals": {"cpu_burn_ms": 650}},
                {"service": "auth", "signals": {"error_rate": 0.02, "latency_ms": 40}},
            ],
        ),
        "ho_easy_deploy_fresh": lambda: _snap(
            summary="Fresh payment deploy; elevated 5xx on payment.",
            symptoms=["payment", "gateway"],
            observed=[
                {
                    "service": "payment",
                    "signals": {
                        "error_rate": 0.72,
                        "error_status": 500,
                        "error_detail": "upstream processing error",
                    },
                }
            ],
            changes=[
                {
                    "type": "DEPLOYMENT",
                    "target_service": "payment",
                    "age_minutes": 8,
                    "note": "recent change observed in change feed",
                }
            ],
        ),
        "ho_easy_timeout_border": lambda: _snap(
            summary="Payment dependency near timeout threshold.",
            symptoms=["payment", "gateway"],
            observed=[{"service": "payment", "signals": {"latency_ms": 10_500}}],
        ),
        "ho_easy_db_partial": lambda: _snap(
            summary="Inventory capacity nearly exhausted.",
            symptoms=["inventory", "gateway"],
            observed=[
                {
                    "service": "inventory",
                    "signals": {
                        "max_inflight": 1,
                        "error_rate": 0.7,
                        "error_status": 503,
                        "error_detail": "resource unavailable",
                    },
                }
            ],
        ),
        "ho_easy_queue_steep": lambda: _snap(
            summary="Notification queue delay is severe.",
            symptoms=["notification"],
            observed=[
                {
                    "service": "notification",
                    "signals": {"queue_delay_ms": 4200, "latency_ms": 1100},
                }
            ],
        ),
        "ho_easy_config_partial": lambda: _snap(
            summary="Intermittent auth 401s after config touch.",
            symptoms=["auth", "gateway"],
            observed=[
                {
                    "service": "auth",
                    "signals": {
                        "error_rate": 0.45,
                        "error_status": 401,
                        "error_detail": "invalid session",
                    },
                }
            ],
            changes=[
                {
                    "type": "CONFIG_CHANGE",
                    "target_service": "auth",
                    "age_minutes": 50,
                    "note": "recent change observed in change feed",
                }
            ],
        ),
        "ho_easy_cascade_asym": lambda: _snap(
            summary="Payment and inventory both degraded, unevenly.",
            symptoms=["payment", "inventory", "gateway"],
            observed=[
                {
                    "service": "payment",
                    "signals": {
                        "latency_ms": 1800,
                        "error_rate": 0.25,
                        "error_status": 500,
                    },
                },
                {
                    "service": "inventory",
                    "signals": {"error_rate": 0.7, "error_status": 503},
                },
            ],
        ),
        "ho_easy_deploy_with_noise": lambda: _snap(
            summary="Payment deploy regression with mild inventory noise.",
            symptoms=["payment", "gateway"],
            observed=[
                {
                    "service": "payment",
                    "signals": {
                        "error_rate": 0.8,
                        "error_status": 500,
                        "error_detail": "upstream processing error",
                    },
                },
                {"service": "inventory", "signals": {"error_rate": 0.04, "latency_ms": 60}},
            ],
            changes=[
                {
                    "type": "DEPLOYMENT",
                    "target_service": "payment",
                    "age_minutes": 18,
                    "note": "recent change observed in change feed",
                }
            ],
        ),
        "ho_hard_retry_storm": lambda: _snap(
            summary="Gateway clients retrying aggressively against slow payment.",
            symptoms=["payment", "gateway"],
            observed=[
                {
                    "service": "payment",
                    "signals": {
                        "latency_ms": 9000,
                        "error_rate": 0.22,
                        "error_status": 504,
                        "client_retry_rate": 4.5,
                        "error_detail": "upstream timeout",
                    },
                },
                {
                    "service": "gateway",
                    "signals": {
                        "error_rate": 0.4,
                        "latency_ms": 9500,
                        "client_retry_rate": 4.5,
                    },
                },
            ],
        ),
        "ho_hard_gray_failure": lambda: _snap(
            summary="Checkout mostly succeeds but p99 is extreme.",
            symptoms=["checkout", "gateway"],
            observed=[
                {
                    "service": "checkout",
                    "signals": {
                        "error_rate": 0.03,
                        "latency_ms": 14_000,
                        "success_ratio": 0.97,
                        "degraded": True,
                    },
                }
            ],
        ),
        "ho_hard_dual_cause": lambda: _snap(
            summary="Auth misconfig and inventory saturation both active.",
            symptoms=["auth", "inventory", "gateway"],
            observed=[
                {
                    "service": "auth",
                    "signals": {
                        "error_rate": 0.6,
                        "error_status": 401,
                        "error_detail": "invalid session",
                    },
                },
                {
                    "service": "inventory",
                    "signals": {
                        "max_inflight": 0,
                        "error_rate": 1.0,
                        "error_status": 503,
                        "error_detail": "resource unavailable",
                    },
                },
            ],
            changes=[
                {
                    "type": "CONFIG_CHANGE",
                    "target_service": "auth",
                    "age_minutes": 25,
                    "note": "recent change observed in change feed",
                }
            ],
        ),
        "ho_hard_misleading_deploy": lambda: _snap(
            summary="Gateway deploy present; auth 401s are the lasting symptom.",
            symptoms=["auth", "gateway"],
            observed=[
                {
                    "service": "auth",
                    "signals": {
                        "error_rate": 0.55,
                        "error_status": 401,
                        "error_detail": "invalid session",
                    },
                },
                {"service": "gateway", "signals": {"error_rate": 0.12, "latency_ms": 200}},
            ],
            changes=[
                {
                    "type": "DEPLOYMENT",
                    "target_service": "gateway",
                    "age_minutes": 22,
                    "note": "recent change observed in change feed",
                }
            ],
        ),
        "ho_hard_retry_amplified": lambda: _snap(
            summary="Retry amplification after dependency slowdown.",
            symptoms=["payment", "checkout", "gateway"],
            observed=[
                {
                    "service": "payment",
                    "signals": {
                        "latency_ms": 11_000,
                        "error_rate": 0.15,
                        "client_retry_rate": 6.0,
                        "error_status": 504,
                    },
                },
                {
                    "service": "checkout",
                    "signals": {
                        "error_rate": 0.35,
                        "latency_ms": 11_500,
                        "client_retry_rate": 6.0,
                    },
                },
            ],
        ),
        "ho_hard_gray_flaky": lambda: _snap(
            summary="Inventory flaky: low error rate, high tail latency.",
            symptoms=["inventory", "gateway"],
            observed=[
                {
                    "service": "inventory",
                    "signals": {
                        "error_rate": 0.05,
                        "latency_ms": 16_000,
                        "success_ratio": 0.95,
                        "degraded": True,
                    },
                }
            ],
        ),
        "ho_hard_dual_payment_inventory": lambda: _snap(
            summary="Payment 5xx and inventory saturation both concurrent.",
            symptoms=["payment", "inventory", "gateway"],
            observed=[
                {
                    "service": "payment",
                    "signals": {
                        "error_rate": 0.65,
                        "error_status": 500,
                        "latency_ms": 900,
                    },
                },
                {
                    "service": "inventory",
                    "signals": {
                        "max_inflight": 0,
                        "error_rate": 0.9,
                        "error_status": 503,
                    },
                },
            ],
            changes=[
                {
                    "type": "DEPLOYMENT",
                    "target_service": "payment",
                    "age_minutes": 30,
                    "note": "recent change observed in change feed",
                }
            ],
        ),
        "ho_hard_misleading_gateway_deploy": lambda: _snap(
            summary="Notification queue pages loudly after a gateway deploy; auth is quieter.",
            symptoms=["auth", "notification", "gateway"],
            observed=[
                {
                    "service": "notification",
                    "signals": {
                        "queue_delay_ms": 3000,
                        "latency_ms": 1000,
                        "alert_severity": "page",
                    },
                },
                {
                    "service": "auth",
                    "signals": {
                        "error_rate": 0.3,
                        "error_status": 401,
                        "error_detail": "invalid session",
                        "alert_severity": "ticket",
                    },
                },
            ],
            changes=[
                {
                    "type": "DEPLOYMENT",
                    "target_service": "gateway",
                    "age_minutes": 40,
                    "note": "recent change observed in change feed",
                }
            ],
        ),
    }
    if case_id not in builders:
        raise KeyError(f"no snapshot builder for sealed case {case_id}")
    return builders[case_id]()


def build_suite() -> list[dict[str, Any]]:
    sealed = load_sealed_keys()
    out: list[dict[str, Any]] = []
    for meta in sealed["cases"]:
        case_id = meta["id"]
        true_cause = meta["true_cause"]
        row: dict[str, Any] = {
            "id": case_id,
            "true_cause": true_cause,
            "tier": meta["tier"],
            "suite": SUITE_VERSION,
            "snapshot": _build_snapshot(case_id),
        }
        if meta.get("component_causes"):
            row["component_causes"] = list(meta["component_causes"])
        out.append(row)
    return out


def closed_set() -> list[str]:
    return list(load_sealed_keys()["closed_set"])
