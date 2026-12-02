#!/usr/bin/env python3
"""Signal-matched rule baseline (rule_baseline.signals_v1) — held-out fair comparator.

Uses the **same sanitized snapshot fields** the LLM sees (service signals,
alloc trends, change_events including target_service / age / canary / rollback,
alert_severity, client_retry_rate, degraded/success_ratio).

This is intentionally stronger than frozen rule_baseline.v1 (easy loudness only)
and broader than Pass C rule_baseline.v2 (trend-only). Written from field
semantics before held-out scoring — not tuned on Gemini held-out misses.
"""

from __future__ import annotations

from typing import Any

RULES_VERSION = "rule_baseline.signals_v1"

RULES_SPEC = """
rule_baseline.signals_v1 — fair signal-matched baseline for held-out eval.

1. Loudness per service (same core as v1) plus soft boosts for
   client_retry_rate, degraded, and alert_severity=page.
2. Rising alloc trend on checkout → memory_leak (not cpu).
3. Change-feed logic:
   - ROLLBACK present + payment latency >= 10s → rollback_ineffective
   - canary_percent set + modest payment errors → canary_partial
   - DEPLOYMENT target != loudest primary fault service → prefer
     misleading_deploy / innocent_deploy over bad_deploy when auth/inventory
     explain symptoms better
   - deploy age_minutes >= 120 + gradual payment errors → delayed_deploy
4. Novel held-out patterns:
   - client_retry_rate >= 3 with high latency → retry_storm
   - error_rate < 0.1 and latency_ms >= 10000 (or degraded) → gray_failure
   - two distinct hard mechanisms both loud (auth+inventory, payment+inventory)
     → dual_cause
5. Pad remaining closed-set candidates in fixed order.
""".strip()

_PAD_ORDER: tuple[str, ...] = (
    "dual_cause",
    "retry_storm",
    "gray_failure",
    "misleading_deploy",
    "innocent_deploy",
    "cascading_failure",
    "dependency_timeout",
    "bad_deploy",
    "rollback_ineffective",
    "delayed_deploy",
    "canary_partial",
    "db_exhaustion",
    "cpu_exhaustion",
    "memory_leak",
    "queue_backlog",
    "bad_config",
    "red_herring",
)


def _norm(s: str) -> str:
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


def _loudness(signals: dict[str, Any]) -> float:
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
    retry = float(signals.get("client_retry_rate") or 0.0)
    if retry >= 3:
        parts.append(min(1.0, retry / 6.0))
    if signals.get("degraded") or (
        float(signals.get("success_ratio") or 1.0) >= 0.9 and lat >= 10_000
    ):
        parts.append(0.85)
    if str(signals.get("alert_severity") or "").lower() == "page":
        parts.append(0.9)
    return max(parts) if parts else 0.0


def _mechanism_for_service(svc: str, signals: dict[str, Any]) -> str | None:
    if svc == "checkout":
        if _rising_alloc(signals) or (
            signals.get("alloc_mb") is not None and signals.get("cpu_burn_ms") is None
        ):
            return "memory_leak"
        if signals.get("cpu_burn_ms") is not None:
            return "cpu_exhaustion"
        if signals.get("degraded") or (
            float(signals.get("error_rate") or 0) < 0.1
            and float(signals.get("latency_ms") or 0) >= 10_000
        ):
            return "gray_failure"
    if svc == "payment":
        lat = float(signals.get("latency_ms") or 0)
        retry = float(signals.get("client_retry_rate") or 0)
        if retry >= 3 and lat >= 5000:
            return "retry_storm"
        if lat >= 10_000:
            return "dependency_timeout"
        if float(signals.get("error_rate") or 0) >= 0.3:
            return "bad_deploy"
    if svc == "inventory":
        if signals.get("max_inflight") is not None:
            return "db_exhaustion"
        if signals.get("degraded") or (
            float(signals.get("error_rate") or 0) < 0.1
            and float(signals.get("latency_ms") or 0) >= 10_000
        ):
            return "gray_failure"
    if svc == "notification" and signals.get("queue_delay_ms") is not None:
        return "queue_backlog"
    if svc == "auth" and int(signals.get("error_status") or 0) == 401:
        return "bad_config"
    if svc == "gateway" and float(signals.get("client_retry_rate") or 0) >= 3:
        return "retry_storm"
    return None


def rank_rule_baseline(
    snapshot: dict[str, Any],
    candidates: list[str],
) -> list[str]:
    cand = [_norm(c) for c in candidates]
    cand_set = set(cand)

    observed = snapshot.get("observed_service_signals") or []
    by_svc: dict[str, dict[str, Any]] = {}
    scored: list[tuple[float, str]] = []
    for row in observed:
        if not isinstance(row, dict):
            continue
        svc = str(row.get("service") or "").strip().lower()
        sigs = dict(row.get("signals") or {})
        if not svc:
            continue
        by_svc[svc] = sigs
        scored.append((_loudness(sigs), svc))
    scored.sort(key=lambda t: (-t[0], t[1]))

    changes = [ev for ev in (snapshot.get("change_events") or []) if isinstance(ev, dict)]
    change_types = {str(ev.get("type") or "").upper() for ev in changes}
    deploy_targets = {
        str(ev.get("target_service") or "").lower()
        for ev in changes
        if str(ev.get("type") or "").upper() == "DEPLOYMENT"
    }
    canary = any(ev.get("canary_percent") is not None for ev in changes)
    deploy_age = max(
        (
            int(ev.get("age_minutes") or 0)
            for ev in changes
            if str(ev.get("type") or "").upper() == "DEPLOYMENT"
        ),
        default=0,
    )

    ranked: list[str] = []

    def place(key: str) -> None:
        k = _norm(key)
        if k in cand_set and k not in ranked:
            ranked.append(k)

    # --- Pattern detectors (order matters) ---
    mechs = {svc: _mechanism_for_service(svc, sigs) for svc, sigs in by_svc.items()}
    # Dual cause: two distinct mechanism families both present and loud.
    loud_mechs = [mechs[svc] for loud, svc in scored if loud > 0.25 and mechs.get(svc)]
    uniq = []
    for m in loud_mechs:
        if m and m not in uniq:
            uniq.append(m)
    if len(uniq) >= 2 and {"bad_config", "db_exhaustion"} <= set(uniq):
        place("dual_cause")
    if len(uniq) >= 2 and {"bad_deploy", "db_exhaustion"} <= set(uniq):
        place("dual_cause")

    # Retry storm
    if any(mechs.get(s) == "retry_storm" for s in by_svc):
        place("retry_storm")

    # Gray failure
    if any(mechs.get(s) == "gray_failure" for s in by_svc):
        place("gray_failure")

    # Rollback ineffective
    if "ROLLBACK" in change_types:
        pay = by_svc.get("payment") or {}
        if float(pay.get("latency_ms") or 0) >= 10_000:
            place("rollback_ineffective")

    # Canary / delayed
    if canary and (by_svc.get("payment") or {}).get("error_rate"):
        place("canary_partial")
    if deploy_age >= 120 and float((by_svc.get("payment") or {}).get("error_rate") or 0) > 0:
        place("delayed_deploy")

    # Misleading / innocent deploy: deploy target mismatches primary mechanism service
    primary_svc = scored[0][1] if scored else ""
    primary_mech = mechs.get(primary_svc)
    if deploy_targets and primary_svc and primary_svc not in deploy_targets:
        if primary_mech in {"bad_config", "db_exhaustion", "queue_backlog"}:
            # Prefer misleading_deploy; innocent_deploy for inventory+payment deploy.
            if primary_mech == "db_exhaustion" and "payment" in deploy_targets:
                place("innocent_deploy")
            else:
                place("misleading_deploy")
        # Red herring: page queue + quieter auth
        notif = by_svc.get("notification") or {}
        auth = by_svc.get("auth") or {}
        if (
            str(notif.get("alert_severity") or "").lower() == "page"
            and int(auth.get("error_status") or 0) == 401
        ):
            place("red_herring")
            place("misleading_deploy")

    # Red herring without deploy mismatch
    notif = by_svc.get("notification") or {}
    auth = by_svc.get("auth") or {}
    if (
        str(notif.get("alert_severity") or "").lower() == "page"
        and int(auth.get("error_status") or 0) == 401
        and _loudness(notif) >= _loudness(auth)
    ):
        place("red_herring")

    # Primary mechanism
    if primary_mech:
        # If deploy matches payment and mech is bad_deploy, keep bad_deploy
        if primary_mech == "bad_deploy" and "payment" in deploy_targets:
            place("bad_deploy")
        else:
            place(primary_mech)

    # Multi-service cascade
    if sum(1 for loud, _ in scored if loud > 0.2) >= 2:
        place("cascading_failure")

    for key in _PAD_ORDER:
        place(key)
    for key in sorted(cand_set):
        place(key)
    return ranked


# Fields that are outside the known catalog signatures → rule should abstain.
_OOD_SIGNAL_KEYS: frozenset[str] = frozenset(
    {
        "dns_error",
        "dns_lookup_ms",
        "tls_cert_days_remaining",
        "disk_used_pct",
        "clock_offset_ms",
        "cpu_steal_pct",
        "noisy_neighbor_hint",
    }
)


def _has_ood_markers(snapshot: dict[str, Any]) -> bool:
    for row in snapshot.get("observed_service_signals") or []:
        if not isinstance(row, dict):
            continue
        sigs = row.get("signals") or {}
        if isinstance(sigs, dict) and _OOD_SIGNAL_KEYS.intersection(sigs):
            return True
    return False


def _signature_confidence(
    snapshot: dict[str, Any],
    ranked: list[str],
) -> tuple[str, float]:
    """Return (confidence, score) in {high, medium, low} for abstention."""
    if _has_ood_markers(snapshot):
        return "low", 0.05
    if not ranked:
        return "low", 0.0
    observed = snapshot.get("observed_service_signals") or []
    max_loud = 0.0
    known_mech = False
    for row in observed:
        if not isinstance(row, dict):
            continue
        svc = str(row.get("service") or "").strip().lower()
        sigs = dict(row.get("signals") or {})
        max_loud = max(max_loud, _loudness(sigs))
        if _mechanism_for_service(svc, sigs):
            known_mech = True
    top = ranked[0] if ranked else ""
    # Strong known signatures.
    if (
        known_mech
        and max_loud >= 0.5
        and top
        in {
            "memory_leak",
            "cpu_exhaustion",
            "bad_deploy",
            "dependency_timeout",
            "db_exhaustion",
            "queue_backlog",
            "bad_config",
            "cascading_failure",
            "retry_storm",
            "gray_failure",
            "dual_cause",
            "canary_partial",
            "delayed_deploy",
            "rollback_ineffective",
            "innocent_deploy",
            "misleading_deploy",
            "red_herring",
        }
    ):
        return "high", min(1.0, 0.55 + 0.45 * max_loud)
    if known_mech and max_loud >= 0.25:
        return "medium", 0.4
    return "low", 0.15


def rank_with_abstention(
    snapshot: dict[str, Any],
    candidates: list[str],
    *,
    min_confidence: str = "high",
) -> dict[str, Any]:
    """Signal-matched ranker that may abstain when no catalog signature matches.

    ``min_confidence``: require at least this level to emit a forced label
    (``high`` means medium/low → abstain).
    """
    ranked = rank_rule_baseline(snapshot, candidates)
    conf, score = _signature_confidence(snapshot, ranked)
    order = {"low": 0, "medium": 1, "high": 2}
    abstain = order.get(conf, 0) < order.get(min_confidence, 2)
    return {
        "ranked_causes": ranked,
        "confidence": conf,
        "confidence_score": score,
        "abstain": abstain,
        "top": None if abstain else (ranked[0] if ranked else None),
        "rules_version": RULES_VERSION,
    }
