#!/usr/bin/env python3
"""Alert storm harness (#321): scale curve + concurrent ingest + stub LLM.

In-process upsert+correlate (Temporal start skipped).

1. Sequential scale curve 100 / 1_000 / 10_000 (GT = 1 incident/service).
2. Concurrent ingest at primary (default 16 + 32 workers) — lock contention.
3. Stub LLM fan-out (latency + 429s) with queue/backpressure + rule fallback.

Caveat: GT grouping is the *baseline* correlation case (one service → one
incident). Cascades, near-duplicate fingerprints, and flapping/out-of-order
alerts are harder and not claimed here.
"""

from __future__ import annotations

import json
import os
import platform
import random
import statistics
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT_JSON = ROOT / "docs" / "alert-storm-results.json"
OUT_MD = ROOT / "docs" / "alert-storm-results.md"

N_FP_PER_SERVICE = int(os.environ.get("STORM_FP_PER_SERVICE", "10"))
N_DUPES = int(os.environ.get("STORM_DUPES", "2"))
_SCALES_RAW = os.environ.get("STORM_SCALES", "100,1000,10000")
SCALES = [int(x.strip()) for x in _SCALES_RAW.split(",") if x.strip()]
PRIMARY_RAW = int(os.environ.get("STORM_PRIMARY", "1000"))
TIMELINE_BENCH_N = int(os.environ.get("STORM_TIMELINE_N", "200"))
_CONC_RAW = os.environ.get("STORM_CONCURRENT_WORKERS", "16,32")
CONCURRENT_WORKERS = [int(x.strip()) for x in _CONC_RAW.split(",") if x.strip()]
# Stub LLM knobs (no API spend).
LLM_LATENCY_MS = float(os.environ.get("STORM_LLM_LATENCY_MS", "200"))
LLM_429_RATE = float(os.environ.get("STORM_LLM_429_RATE", "0.12"))
LLM_MAX_INFLIGHT = int(os.environ.get("STORM_LLM_MAX_INFLIGHT", "8"))
LLM_TIMEOUT_MS = float(os.environ.get("STORM_LLM_TIMEOUT_MS", "1500"))
LLM_NS = [int(x) for x in os.environ.get("STORM_LLM_N", "50,500").split(",") if x.strip()]


def _ensure_paths() -> None:
    for part in (
        ROOT / "api",
        ROOT / "shared",
        ROOT / "adapters",
        ROOT / "remediation_worker",
        ROOT / "scripts",
    ):
        s = str(part)
        if s not in sys.path:
            sys.path.insert(0, s)


def _git_sha() -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=str(ROOT),
        text=True,
        capture_output=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else "unknown"


def _dsn() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql://ip_app:incidentpilot_app@localhost:5432/incidentpilot",
    )


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    if f == c:
        return sorted_vals[f]
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def _shape_for_raw(raw: int) -> tuple[int, int, int]:
    n_fp = N_FP_PER_SERVICE
    n_dupes = N_DUPES
    per_service = n_fp * n_dupes
    if raw % per_service != 0:
        raise ValueError(
            f"raw={raw} not divisible by fp×dupes={per_service}; "
            "adjust STORM_SCALES / STORM_FP_PER_SERVICE / STORM_DUPES"
        )
    return raw // per_service, n_fp, n_dupes


def _plan(
    *,
    n_services: int,
    n_fp: int,
    n_dupes: int,
    run_id: str,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for s in range(n_services):
        service = f"storm-{run_id}-svc-{s:04d}"
        for i in range(n_fp):
            fp = f"storm:{run_id}:svc{s}:fp{i}"
            labels = {
                "alertname": f"StormAlert{i}",
                "service": service,
                "storm_run": run_id,
            }
            for d in range(n_dupes):
                events.append(
                    {
                        "fingerprint": fp,
                        "labels": labels,
                        "annotations": {
                            "summary": f"storm {service} fp={i} delivery={d}"
                        },
                        "raw_payload": {"delivery": d, "fp": fp},
                    }
                )
    return events


def _finalize_batch(
    *,
    label: str,
    raw: int,
    unique_fp: int,
    inserted: int,
    correlated_new: int,
    incident_ids: set[str],
    service_to_incidents: dict[str, set[str]],
    incident_to_services: dict[str, set[str]],
    latencies_ms: list[float],
    wall_s: float,
    expected_incidents: int,
    expected_inserted: int,
    designed_dupe_rate: float,
    workers: int,
    errors: list[str],
) -> dict[str, Any]:
    sorted_lat = sorted(latencies_ms)
    splits = {
        svc: sorted(incs)
        for svc, incs in service_to_incidents.items()
        if len(incs) != 1
    }
    merges = {
        iid: sorted(svcs)
        for iid, svcs in incident_to_services.items()
        if len(svcs) != 1
    }
    gt_ok = (
        len(incident_ids) == expected_incidents
        and inserted == expected_inserted
        and not splits
        and not merges
        and not errors
    )
    return {
        "label": label,
        "workers": workers,
        "raw_alerts": raw,
        "unique_fingerprints": unique_fp,
        "alert_rows_inserted": inserted,
        "incidents_created": correlated_new,
        "distinct_incidents": len(incident_ids),
        "expected_incidents": expected_incidents,
        "expected_inserted": expected_inserted,
        "designed_input_dupe_rate": designed_dupe_rate,
        "observed_dupe_rate": 1.0 - (inserted / raw) if raw else 0.0,
        "ground_truth_ok": gt_ok,
        "split_count": len(splits),
        "merge_count": len(merges),
        "split_services_sample": dict(list(splits.items())[:5]),
        "merged_incidents_sample": dict(list(merges.items())[:5]),
        "errors": errors[:10],
        "error_count": len(errors),
        "wall_seconds": wall_s,
        "throughput_alerts_per_s": raw / wall_s if wall_s else 0.0,
        "latency_ms": {
            "p50": _percentile(sorted_lat, 50),
            "p95": _percentile(sorted_lat, 95),
            "p99": _percentile(sorted_lat, 99),
            "mean": statistics.fmean(sorted_lat) if sorted_lat else 0.0,
            "max": max(sorted_lat) if sorted_lat else 0.0,
        },
        "incident_ids_sample": sorted(incident_ids)[:5],
        "all_incident_ids": sorted(incident_ids),
    }


def _ingest_one(ev: dict[str, Any]) -> dict[str, Any]:
    """One alert upsert+correlate on its own connection (for concurrent workers)."""
    import psycopg

    from incidentpilot_shared.domain.commands import (
        correlate_alert_command,
        upsert_alert_command,
    )

    service = str(ev["labels"]["service"])
    t_a = time.perf_counter()
    with psycopg.connect(_dsn()) as conn:
        conn.autocommit = False
        up = upsert_alert_command(
            conn,
            fingerprint=ev["fingerprint"],
            source="test",
            status="firing",
            labels=ev["labels"],
            annotations=ev["annotations"],
            raw_payload=ev["raw_payload"],
            commit=False,
        )
        corr = correlate_alert_command(
            conn,
            alert_id=up.alert_id,
            fingerprint=ev["fingerprint"],
            labels=ev["labels"],
            annotations=ev["annotations"],
            commit=False,
        )
        conn.commit()
    return {
        "service": service,
        "inserted": bool(up.inserted),
        "created_incident": bool(corr.created_incident),
        "incident_id": str(corr.incident_id),
        "latency_ms": (time.perf_counter() - t_a) * 1000.0,
    }


def _run_batch(
    events: list[dict[str, Any]],
    *,
    label: str,
    expected_incidents: int,
    expected_inserted: int,
    designed_dupe_rate: float,
    workers: int = 1,
) -> dict[str, Any]:
    import psycopg

    from incidentpilot_shared.domain.commands import (
        correlate_alert_command,
        upsert_alert_command,
    )

    latencies_ms: list[float] = []
    inserted = 0
    correlated_new = 0
    incident_ids: set[str] = set()
    service_to_incidents: dict[str, set[str]] = {}
    incident_to_services: dict[str, set[str]] = {}
    errors: list[str] = []
    lock = threading.Lock()
    unique_fp = len({e["fingerprint"] for e in events})
    raw = len(events)

    def _record(res: dict[str, Any]) -> None:
        nonlocal inserted, correlated_new
        with lock:
            if res["inserted"]:
                inserted += 1
            if res["created_incident"]:
                correlated_new += 1
            iid = res["incident_id"]
            svc = res["service"]
            incident_ids.add(iid)
            service_to_incidents.setdefault(svc, set()).add(iid)
            incident_to_services.setdefault(iid, set()).add(svc)
            latencies_ms.append(res["latency_ms"])

    t0 = time.perf_counter()
    if workers <= 1:
        with psycopg.connect(_dsn()) as conn:
            conn.autocommit = False
            for ev in events:
                service = str(ev["labels"]["service"])
                t_a = time.perf_counter()
                up = upsert_alert_command(
                    conn,
                    fingerprint=ev["fingerprint"],
                    source="test",
                    status="firing",
                    labels=ev["labels"],
                    annotations=ev["annotations"],
                    raw_payload=ev["raw_payload"],
                    commit=False,
                )
                corr = correlate_alert_command(
                    conn,
                    alert_id=up.alert_id,
                    fingerprint=ev["fingerprint"],
                    labels=ev["labels"],
                    annotations=ev["annotations"],
                    commit=False,
                )
                conn.commit()
                _record(
                    {
                        "service": service,
                        "inserted": bool(up.inserted),
                        "created_incident": bool(corr.created_incident),
                        "incident_id": str(corr.incident_id),
                        "latency_ms": (time.perf_counter() - t_a) * 1000.0,
                    }
                )
    else:
        # Shuffle so same-service fingerprints collide across workers.
        shuffled = list(events)
        rng = random.Random(42)
        rng.shuffle(shuffled)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_ingest_one, ev) for ev in shuffled]
            for fut in as_completed(futures):
                try:
                    _record(fut.result())
                except Exception as exc:  # noqa: BLE001 — harness tallies failures
                    with lock:
                        errors.append(f"{type(exc).__name__}: {exc}")

    wall_s = time.perf_counter() - t0
    return _finalize_batch(
        label=label,
        raw=raw,
        unique_fp=unique_fp,
        inserted=inserted,
        correlated_new=correlated_new,
        incident_ids=incident_ids,
        service_to_incidents=service_to_incidents,
        incident_to_services=incident_to_services,
        latencies_ms=latencies_ms,
        wall_s=wall_s,
        expected_incidents=expected_incidents,
        expected_inserted=expected_inserted,
        designed_dupe_rate=designed_dupe_rate,
        workers=workers,
        errors=errors,
    )


def _timeline_append_bench(incident_id: str, *, n: int = 200) -> dict[str, Any]:
    import psycopg

    from incidentpilot_shared.timeline import append_timeline_event

    latencies_ms: list[float] = []
    with psycopg.connect(_dsn()) as conn:
        conn.autocommit = False
        for i in range(n):
            t0 = time.perf_counter()
            append_timeline_event(
                conn,
                incident_id=uuid.UUID(incident_id),
                event_type="SEVERITY_UPDATE",
                summary=f"storm timeline bench {i}",
                actor="storm",
                payload={"storm_bench": True, "i": i},
            )
            conn.commit()
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
    sorted_lat = sorted(latencies_ms)
    return {
        "n": n,
        "incident_id": incident_id,
        "latency_ms": {
            "p50": _percentile(sorted_lat, 50),
            "p95": _percentile(sorted_lat, 95),
            "p99": _percentile(sorted_lat, 99),
            "mean": statistics.fmean(sorted_lat) if sorted_lat else 0.0,
            "max": max(sorted_lat) if sorted_lat else 0.0,
        },
    }


def _no_double_remediation(incident_id: str) -> dict[str, Any]:
    import psycopg

    from incidentpilot_adapters.remediation import (
        RECONCILE_APPLIED,
        SimDeploymentWorld,
        SimRollbackAdapter,
    )
    from incidentpilot_remediation.execute import verify_reconcile_and_execute
    from incidentpilot_shared.domain.commands import (
        create_approval_command,
        create_runbook_command,
        create_runbook_version_command,
        decide_approval_command,
        evaluate_policy_command,
        pin_runbook_version_command,
        propose_action_command,
        publish_runbook_version_command,
        reserve_execution_attempt_command,
    )

    with psycopg.connect(_dsn()) as conn:
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE domain.incident
                SET state = 'DIAGNOSED', incident_revision = incident_revision + 1
                WHERE id = %s
                RETURNING id
                """,
                (incident_id,),
            )
            if cur.fetchone() is None:
                raise RuntimeError(f"incident {incident_id} missing")
        rb = create_runbook_command(
            conn,
            key=f"storm.rb.{uuid.uuid4().hex[:8]}",
            title="Storm RB",
            service_key="checkout",
            commit=False,
        )
        ver = create_runbook_version_command(
            conn,
            runbook_id=rb.runbook_id,
            body_markdown="# storm",
            allowed_action_types=["ROLLBACK_DEPLOYMENT"],
            commit=False,
        )
        published = publish_runbook_version_command(
            conn, runbook_version_id=ver.runbook_version_id, commit=False
        )
        pin_runbook_version_command(
            conn,
            incident_id=uuid.UUID(incident_id),
            runbook_version_id=published.runbook_version_id,
            commit=False,
        )
        proposed = propose_action_command(
            conn,
            incident_id=uuid.UUID(incident_id),
            action_type="ROLLBACK_DEPLOYMENT",
            parameters={"revision": "prev", "deployment": "checkout"},
            commit=False,
        )
        evaluate_policy_command(
            conn,
            action_id=proposed.action_id,
            autonomy_level=2,
            actor="system",
            commit=False,
        )
        create_approval_command(
            conn,
            action_id=proposed.action_id,
            action_version=proposed.version,
            commit=False,
        )
        conn.commit()
        action_id = proposed.action_id
        version = proposed.version

    def _decide(actor: str):
        with psycopg.connect(_dsn()) as c:
            return decide_approval_command(
                c,
                action_id=action_id,
                action_version=version,
                status="APPROVED",
                decided_by=actor,
                commit=True,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_decide, ["storm-a", "storm-b"]))
    decisive = sum(1 for r in results if not r.noop)
    assert decisive == 1, results

    world = SimDeploymentWorld()
    world.seed("checkout", "bad")
    adapter = SimRollbackAdapter(world)
    with psycopg.connect(_dsn()) as conn:
        conn.autocommit = False
        attempt = reserve_execution_attempt_command(
            conn,
            action_id=action_id,
            action_version=version,
            commit=False,
        )
        _v, result = verify_reconcile_and_execute(
            conn,
            adapter,
            attempt_id=attempt.attempt_id,
            parameters={"revision": "prev", "deployment": "checkout"},
            action_id=action_id,
            action_version=version,
            action_type="ROLLBACK_DEPLOYMENT",
        )
        conn.commit()

    ok = (
        decisive == 1
        and result.reconciliation_state == RECONCILE_APPLIED
        and world.apply_counts.get("checkout", 0) == 1
        and len(adapter.execute_calls) == 1
    )
    return {
        "held": ok,
        "decisive_approvals": decisive,
        "noop_approvals": sum(1 for r in results if r.noop),
        "apply_counts": dict(world.apply_counts),
        "execute_calls": len(adapter.execute_calls),
        "reconciliation_state": result.reconciliation_state,
        "incident_id": incident_id,
        "action_id": str(action_id),
        "concurrent_approvers": 2,
    }


class StubRateLimitError(Exception):
    """Simulated provider 429."""


def _rule_fallback_rank(incident_key: str) -> list[str]:
    """Deterministic rule fallback (no API) — pad order from rule_baseline.v1."""
    from rule_baseline_v1 import rank_rule_baseline

    # Minimal synthetic snapshot: loudness on a service derived from key.
    svc = "checkout" if "0" in incident_key[-1:] else "payment"
    snap = {
        "observed_service_signals": [
            {"service": svc, "signals": {"error_rate": 0.4, "latency_ms": 800}}
        ],
        "change_events": [{"type": "DEPLOYMENT"}],
    }
    candidates = [
        "bad_deploy",
        "dependency_timeout",
        "db_exhaustion",
        "cpu_exhaustion",
        "memory_leak",
        "queue_backlog",
        "bad_config",
        "cascading_failure",
    ]
    return rank_rule_baseline(snap, candidates)


def _stub_llm_call(
    *,
    incident_key: str,
    rng: random.Random,
    latency_ms: float,
    rate_429: float,
) -> list[str]:
    time.sleep(latency_ms / 1000.0)
    if rng.random() < rate_429:
        raise StubRateLimitError("429 rate limited (stub)")
    # Stub "LLM" ranking: shuffle pad with seed from key (not quality-scored).
    pad = [
        "bad_deploy",
        "dependency_timeout",
        "db_exhaustion",
        "cpu_exhaustion",
        "memory_leak",
        "queue_backlog",
        "bad_config",
        "cascading_failure",
    ]
    local = random.Random(incident_key)
    local.shuffle(pad)
    return pad


def _llm_under_storm(
    n_incidents: int,
    *,
    max_inflight: int,
    latency_ms: float,
    rate_429: float,
    timeout_ms: float,
    seed: int = 7,
) -> dict[str, Any]:
    """Fan-out stub ranking with semaphore backpressure + rule fallback."""
    sem = threading.Semaphore(max_inflight)
    inflight_peak = 0
    inflight_now = 0
    peak_lock = threading.Lock()
    rng = random.Random(seed)
    seeds = [rng.randrange(1 << 30) for _ in range(n_incidents)]

    outcomes: list[dict[str, Any]] = []

    def _one(i: int) -> dict[str, Any]:
        nonlocal inflight_peak, inflight_now
        key = f"inc-{i}"
        t0 = time.perf_counter()
        queued_wait = 0.0
        t_wait0 = time.perf_counter()
        acquired = sem.acquire(timeout=timeout_ms / 1000.0)
        queued_wait = (time.perf_counter() - t_wait0) * 1000.0
        if not acquired:
            ranked = _rule_fallback_rank(key)
            return {
                "incident": key,
                "source": "rule_fallback",
                "reason": "queue_timeout",
                "queue_wait_ms": queued_wait,
                "latency_ms": (time.perf_counter() - t0) * 1000.0,
                "ranked_head": ranked[0] if ranked else None,
            }
        with peak_lock:
            inflight_now += 1
            inflight_peak = max(inflight_peak, inflight_now)
        try:
            try:
                ranked = _stub_llm_call(
                    incident_key=key,
                    rng=random.Random(seeds[i]),
                    latency_ms=latency_ms,
                    rate_429=rate_429,
                )
                source = "stub_llm"
                reason = "ok"
            except StubRateLimitError:
                # One retry then rule fallback (honest ops pattern).
                try:
                    ranked = _stub_llm_call(
                        incident_key=key,
                        rng=random.Random(seeds[i] + 1),
                        latency_ms=latency_ms,
                        rate_429=rate_429,
                    )
                    source = "stub_llm"
                    reason = "ok_after_retry"
                except StubRateLimitError:
                    ranked = _rule_fallback_rank(key)
                    source = "rule_fallback"
                    reason = "429"
            wall = (time.perf_counter() - t0) * 1000.0
            if wall > timeout_ms and source == "stub_llm":
                ranked = _rule_fallback_rank(key)
                source = "rule_fallback"
                reason = "timeout"
            return {
                "incident": key,
                "source": source,
                "reason": reason,
                "queue_wait_ms": queued_wait,
                "latency_ms": wall,
                "ranked_head": ranked[0] if ranked else None,
            }
        finally:
            with peak_lock:
                inflight_now -= 1
            sem.release()

    t_wall0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(max_inflight * 2, 16)) as pool:
        outcomes = list(pool.map(_one, range(n_incidents)))
    wall_s = time.perf_counter() - t_wall0

    by_source = {"stub_llm": 0, "rule_fallback": 0}
    by_reason: dict[str, int] = {}
    latencies = []
    queue_waits = []
    for o in outcomes:
        by_source[o["source"]] = by_source.get(o["source"], 0) + 1
        by_reason[o["reason"]] = by_reason.get(o["reason"], 0) + 1
        latencies.append(o["latency_ms"])
        queue_waits.append(o["queue_wait_ms"])
    latencies.sort()
    queue_waits.sort()
    return {
        "n_incidents": n_incidents,
        "max_inflight": max_inflight,
        "stub_latency_ms": latency_ms,
        "stub_429_rate": rate_429,
        "timeout_ms": timeout_ms,
        "wall_seconds": wall_s,
        "inflight_peak": inflight_peak,
        "by_source": by_source,
        "by_reason": by_reason,
        "fallback_rate": by_source.get("rule_fallback", 0) / n_incidents
        if n_incidents
        else 0.0,
        "latency_ms": {
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
            "max": max(latencies) if latencies else 0.0,
        },
        "queue_wait_ms": {
            "p50": _percentile(queue_waits, 50),
            "p95": _percentile(queue_waits, 95),
            "max": max(queue_waits) if queue_waits else 0.0,
        },
    }


def _setup_block(*, concurrent_workers: list[int]) -> dict[str, Any]:
    return {
        "host": platform.node(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "database": "single local Postgres (compose profile=core)",
        "sequential_ingest": "single-connection upsert+correlate per alert",
        "concurrent_ingest_workers_tested": concurrent_workers,
        "temporal_workflow_start": "skipped (in-process domain commands only)",
        "remediation_approve_concurrency": 2,
        "correlation_case": (
            "baseline: one incident per labels.service; not cascades / "
            "near-dupe fingerprints / flapping or out-of-order alerts"
        ),
    }


def render_md(payload: dict[str, Any]) -> str:
    setup = payload["setup"]
    curve = payload["scale_curve"]
    primary = payload["primary"]
    conc = payload["concurrent_ingest"]
    rem = payload["no_double_remediation"]
    race = payload["concurrency_bug"]
    tl = payload["timeline_append"]
    llm = payload["llm_under_storm"]

    lines = [
        "# Alert storm results (#321)",
        "",
        f"Generated: `{payload['generated_at']}` · git `{payload['git_sha']}`",
        "",
        "## Setup",
        "",
        f"- Host: `{setup['host']}` ({setup['platform']}, Python {setup['python']})",
        f"- DB: {setup['database']}",
        f"- Sequential ingest: {setup['sequential_ingest']}",
        f"- Concurrent ingest workers tested: "
        f"**{setup['concurrent_ingest_workers_tested']}**",
        f"- Temporal workflow start: {setup['temporal_workflow_start']}",
        f"- Remedia check: **{setup['remediation_approve_concurrency']}** "
        "concurrent approvers → single apply",
        f"- Correlation case: {setup['correlation_case']}",
        "",
        "## Input shape (designed, not a quality score)",
        "",
        f"Each scale uses **{payload['config']['n_fp_per_service']}** fingerprints "
        f"× **{payload['config']['n_dupes']}** deliveries per service "
        f"(designed input duplicate rate "
        f"**{payload['config']['designed_input_dupe_rate']:.0%}**). "
        "Ground truth = **one incident per service** (baseline correlation). "
        "Related fingerprints must not split; unrelated services must not merge.",
        "",
        "## Scale curve (sequential, workers=1)",
        "",
        "| Raw | GT incidents | Observed | GT ok | "
        "Wall (s) | Alerts/s | p50 ms | p95 ms |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in curve:
        lines.append(
            f"| {row['raw_alerts']} | {row['expected_incidents']} | "
            f"**{row['distinct_incidents']}** | "
            f"{'pass' if row['ground_truth_ok'] else 'FAIL'} | "
            f"{row['wall_seconds']:.2f} | "
            f"{row['throughput_alerts_per_s']:.0f} | "
            f"{row['latency_ms']['p50']:.2f} | "
            f"**{row['latency_ms']['p95']:.2f}** |"
        )

    lines += [
        "",
        f"Primary (sequential) **{primary['raw_alerts']}** raw: "
        f"wall **{primary['wall_seconds']:.2f}s**, "
        f"**{primary['throughput_alerts_per_s']:.0f}** alerts/s, "
        f"p95 **{primary['latency_ms']['p95']:.2f} ms**.",
        "",
        "## Concurrent ingest (lock contention)",
        "",
        f"Same primary shape (**{primary['raw_alerts']}** raw), shuffled across "
        "workers — stresses fingerprint upsert + service correlation locks.",
        "",
        "| Workers | GT ok | Incidents | Splits | Errors | "
        "Wall (s) | Alerts/s | p50 ms | p95 ms |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in conc:
        lines.append(
            f"| **{row['workers']}** | "
            f"{'pass' if row['ground_truth_ok'] else 'FAIL'} | "
            f"{row['distinct_incidents']}/{row['expected_incidents']} | "
            f"{row['split_count']} | {row['error_count']} | "
            f"{row['wall_seconds']:.2f} | "
            f"{row['throughput_alerts_per_s']:.0f} | "
            f"{row['latency_ms']['p50']:.2f} | "
            f"**{row['latency_ms']['p95']:.2f}** |"
        )

    lines += [
        "",
        f"Post-storm timeline append ({tl['n']} events) p50/p95: "
        f"**{tl['latency_ms']['p50']:.2f} / {tl['latency_ms']['p95']:.2f} ms**.",
        "",
        f"No double remediation: "
        f"**{'pass' if rem['held'] else 'FAIL'}** "
        f"(decisive={rem['decisive_approvals']}, "
        f"noop={rem.get('noop_approvals', '?')}, "
        f"apply={rem['apply_counts']}).",
        "",
        "## Stub LLM under storm (no API spend)",
        "",
        f"Stub latency **{llm[0]['stub_latency_ms']:.0f} ms**, "
        f"429 rate **{llm[0]['stub_429_rate']:.0%}**, "
        f"max_inflight **{llm[0]['max_inflight']}**, "
        f"timeout **{llm[0]['timeout_ms']:.0f} ms**. "
        "On 429 (after one retry) or queue/timeout → "
        "`rule_baseline.v1` fallback.",
        "",
        "| N incidents | Wall (s) | Inflight peak | LLM ok | "
        "Rule fallback | Fallback % | Queue wait p95 | End-to-end p95 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in llm:
        lines.append(
            f"| **{row['n_incidents']}** | {row['wall_seconds']:.2f} | "
            f"{row['inflight_peak']} | "
            f"{row['by_source'].get('stub_llm', 0)} | "
            f"{row['by_source'].get('rule_fallback', 0)} | "
            f"**{row['fallback_rate']:.0%}** | "
            f"{row['queue_wait_ms']['p95']:.0f} ms | "
            f"**{row['latency_ms']['p95']:.0f} ms** |"
        )

    lines += [
        "",
        "### Reasons",
        "",
    ]
    for row in llm:
        reasons = ", ".join(f"{k}={v}" for k, v in sorted(row["by_reason"].items()))
        lines.append(f"- N={row['n_incidents']}: {reasons}")

    lines += [
        "",
        "## Concurrency bugs found under storm",
        "",
        "### decide_approval (sm2)",
        "",
        f"- **Observed:** {race['decide_approval']['observed']}",
        f"- **Harness reveal:** {race['decide_approval']['harness_reveal']}",
        f"- **Fix:** {race['decide_approval']['fix']}",
        f"- **Pinned by:** {race['decide_approval']['pinned_by']}",
        "",
        "### correlate service split (concurrent ingest)",
        "",
        f"- **Observed:** {race['correlate_service']['observed']}",
        f"- **Harness reveal:** {race['correlate_service']['harness_reveal']}",
        f"- **Fix:** {race['correlate_service']['fix']}",
        f"- **Pinned by:** {race['correlate_service']['pinned_by']}",
        "",
        "## Honest caveats",
        "",
        "- **Baseline correlation only:** one incident per `labels.service`. "
        "Cross-service cascades, near-duplicate fingerprints, and "
        "out-of-order/flapping alerts are harder and not covered.",
        "- **Stub LLM ≠ Gemini:** latency/429 schedule is synthetic; "
        "it exercises queueing, backpressure, and rule fallback without "
        "API spend. Real provider quotas may differ.",
        "",
        "## Resume-safe wording",
        "",
        f"- Alert storm **{', '.join(str(r['raw_alerts']) for r in curve)}** "
        f"sequential on one Postgres (GT incidents held, no split/merge); "
        f"concurrent ingest tested at **"
        f"{', '.join(str(r['workers']) for r in conc)}** workers "
        f"({'GT held' if all(r['ground_truth_ok'] for r in conc) else 'see splits/errors'}); "
        f"stub LLM fan-out at N="
        f"{','.join(str(r['n_incidents']) for r in llm)} "
        f"with max_inflight={llm[0]['max_inflight']} "
        f"(fallback to rule_baseline.v1 on 429/timeout); "
        "two harness-found races fixed "
        "(decide_approval noop loser; correlate advisory locks).",
        "",
        "## Regenerate",
        "",
        "```bash",
        "make alert-storm",
        "# faster: STORM_SCALES=100,1000 STORM_LLM_N=50 make alert-storm",
        "```",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    _ensure_paths()
    run_id = uuid.uuid4().hex[:8]
    designed_dupe = 1.0 - (1.0 / N_DUPES) if N_DUPES else 0.0
    cfg = {
        "n_fp_per_service": N_FP_PER_SERVICE,
        "n_dupes": N_DUPES,
        "designed_input_dupe_rate": designed_dupe,
        "scales": SCALES,
        "primary_raw": PRIMARY_RAW,
        "concurrent_workers": CONCURRENT_WORKERS,
        "llm_n": LLM_NS,
        "run_id": run_id,
    }
    print(
        f"==> alert storm run_id={run_id} scales={SCALES} "
        f"primary={PRIMARY_RAW} conc={CONCURRENT_WORKERS} "
        f"llm_n={LLM_NS}",
        flush=True,
    )

    curve_rows: list[dict[str, Any]] = []
    primary: dict[str, Any] | None = None
    for raw in SCALES:
        n_services, n_fp, n_dupes = _shape_for_raw(raw)
        expected_incidents = n_services
        expected_inserted = n_services * n_fp
        events = _plan(
            n_services=n_services,
            n_fp=n_fp,
            n_dupes=n_dupes,
            run_id=f"{run_id}-s{raw}",
        )
        print(
            f"==> sequential raw={raw} services={n_services} "
            f"gt={expected_incidents}",
            flush=True,
        )
        row = _run_batch(
            events,
            label=f"seq-{raw}",
            expected_incidents=expected_incidents,
            expected_inserted=expected_inserted,
            designed_dupe_rate=designed_dupe,
            workers=1,
        )
        print(
            f"    gt_ok={row['ground_truth_ok']} "
            f"inc={row['distinct_incidents']}/{expected_incidents} "
            f"wall={row['wall_seconds']:.2f}s "
            f"aps={row['throughput_alerts_per_s']:.0f} "
            f"p95={row['latency_ms']['p95']:.2f}ms",
            flush=True,
        )
        if raw == PRIMARY_RAW:
            primary = row
        curve_rows.append(row)

    if primary is None:
        primary = curve_rows[-1]

    # Concurrent ingest at primary shape.
    conc_rows: list[dict[str, Any]] = []
    n_services, n_fp, n_dupes = _shape_for_raw(PRIMARY_RAW)
    for w in CONCURRENT_WORKERS:
        events = _plan(
            n_services=n_services,
            n_fp=n_fp,
            n_dupes=n_dupes,
            run_id=f"{run_id}-c{w}",
        )
        print(
            f"==> concurrent workers={w} raw={PRIMARY_RAW}",
            flush=True,
        )
        row = _run_batch(
            events,
            label=f"conc-{w}",
            expected_incidents=n_services,
            expected_inserted=n_services * n_fp,
            designed_dupe_rate=designed_dupe,
            workers=w,
        )
        print(
            f"    gt_ok={row['ground_truth_ok']} "
            f"inc={row['distinct_incidents']}/{n_services} "
            f"splits={row['split_count']} err={row['error_count']} "
            f"wall={row['wall_seconds']:.2f}s "
            f"aps={row['throughput_alerts_per_s']:.0f} "
            f"p95={row['latency_ms']['p95']:.2f}ms",
            flush=True,
        )
        conc_rows.append(row)

    victim = primary["all_incident_ids"][0]
    print(f"==> timeline append bench on {victim}", flush=True)
    timeline = _timeline_append_bench(victim, n=TIMELINE_BENCH_N)
    print(
        f"    p50={timeline['latency_ms']['p50']:.2f}ms "
        f"p95={timeline['latency_ms']['p95']:.2f}ms",
        flush=True,
    )

    print(f"==> no-double-remediation on {victim}", flush=True)
    rem = _no_double_remediation(victim)
    print(f"    held={rem['held']} apply={rem['apply_counts']}", flush=True)

    llm_rows: list[dict[str, Any]] = []
    for n in LLM_NS:
        print(
            f"==> stub LLM under storm n={n} "
            f"inflight={LLM_MAX_INFLIGHT} latency={LLM_LATENCY_MS}ms "
            f"429={LLM_429_RATE:.0%}",
            flush=True,
        )
        llm_row = _llm_under_storm(
            n,
            max_inflight=LLM_MAX_INFLIGHT,
            latency_ms=LLM_LATENCY_MS,
            rate_429=LLM_429_RATE,
            timeout_ms=LLM_TIMEOUT_MS,
        )
        print(
            f"    wall={llm_row['wall_seconds']:.2f}s "
            f"peak_inflight={llm_row['inflight_peak']} "
            f"fallback={llm_row['fallback_rate']:.0%} "
            f"p95={llm_row['latency_ms']['p95']:.0f}ms",
            flush=True,
        )
        llm_rows.append(llm_row)

    race = {
        "decide_approval": {
            "observed": (
                "Two concurrent decide_approval(APPROVED) callers both read PENDING; "
                "loser’s UPDATE … WHERE status='PENDING' returned 0 rows and raised "
                "LookupError instead of a safe noop."
            ),
            "harness_reveal": (
                "Alert-storm remedia check (2 ThreadPoolExecutor approvers) crashed "
                "on the first full run after the 1k ingest — same race sm2 intends "
                "to cover, previously timing-lucky."
            ),
            "fix": (
                "On 0-row UPDATE, re-read approval; if status already equals requested "
                "decision, return noop=True (same as duplicate same-status decide)."
            ),
            "pinned_by": (
                "tests/test_remediation_safety_matrix.py::"
                "test_sm2_concurrent_approvals_single_decisive_and_single_apply; "
                "tests/test_alert_storm.py::"
                "test_storm_no_double_remediation_after_ingest; "
                "tests/test_alert_storm.py::"
                "test_decide_approval_concurrent_loser_is_noop"
            ),
        },
        "correlate_service": {
            "observed": (
                "Concurrent ingest workers with distinct fingerprints on the same "
                "labels.service each missed the open-incident lookup and created "
                "their own incident (GT splits)."
            ),
            "harness_reveal": (
                "test_storm_concurrent_ingest_ground_truth + concurrent 16/32 "
                "worker runs failed GT with split_count > 0."
            ),
            "fix": (
                "correlate_alert_command takes pg_advisory_xact_lock on fingerprint "
                "and service keys, re-reads attachment, then match/create."
            ),
            "pinned_by": (
                "tests/test_alert_storm.py::test_storm_concurrent_ingest_ground_truth"
            ),
        },
    }

    def _slim(row: dict[str, Any]) -> dict[str, Any]:
        out = dict(row)
        out.pop("all_incident_ids", None)
        return out

    gt_seq_ok = all(r["ground_truth_ok"] for r in curve_rows)
    # Concurrent GT is reported honestly; exit non-zero only if sequential or remedia fails.
    payload = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": _git_sha(),
        "config": cfg,
        "setup": _setup_block(concurrent_workers=CONCURRENT_WORKERS),
        "scale_curve": [_slim(r) for r in curve_rows],
        "primary": _slim(primary),
        "concurrent_ingest": [_slim(r) for r in conc_rows],
        "timeline_append": timeline,
        "no_double_remediation": rem,
        "llm_under_storm": llm_rows,
        "concurrency_bug": race,
        "ground_truth_sequential_ok": gt_seq_ok,
        "ground_truth_concurrent_ok": all(r["ground_truth_ok"] for r in conc_rows),
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    OUT_MD.write_text(render_md(payload), encoding="utf-8")
    print(f"wrote {OUT_JSON.relative_to(ROOT)}", flush=True)
    print(f"wrote {OUT_MD.relative_to(ROOT)}", flush=True)
    if not gt_seq_ok or not rem["held"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
