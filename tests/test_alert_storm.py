"""Alert storm harness (#321) — compact CI checks for dedupe + correlation + remedia.

Full ~1k run is ``make alert-storm``. This suite uses a small in-process batch
so CI stays fast while locking the same invariants.
"""

from __future__ import annotations

import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (
    ROOT / "api",
    ROOT / "shared",
    ROOT / "remediation_worker",
    ROOT / "adapters",
):
    s = str(_p)
    if s not in sys.path:
        sys.path.insert(0, s)

from incidentpilot_adapters.remediation import (  # noqa: E402
    RECONCILE_APPLIED,
    SimDeploymentWorld,
    SimRollbackAdapter,
)
from incidentpilot_remediation.execute import verify_reconcile_and_execute  # noqa: E402
from incidentpilot_shared.domain.commands import (  # noqa: E402
    correlate_alert_command,
    create_approval_command,
    create_runbook_command,
    create_runbook_version_command,
    decide_approval_command,
    evaluate_policy_command,
    pin_runbook_version_command,
    propose_action_command,
    publish_runbook_version_command,
    reserve_execution_attempt_command,
    upsert_alert_command,
)

psycopg = pytest.importorskip("psycopg")


def _dsn() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql://ip_app:incidentpilot_app@localhost:5432/incidentpilot",
    )


def _db_available() -> bool:
    try:
        with psycopg.connect(_dsn(), connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM domain.alert LIMIT 1")
            return True
    except Exception:
        return False


@pytest.mark.skipif(not _db_available(), reason="Postgres not reachable")
def test_storm_ground_truth_no_split_no_merge() -> None:
    """Designed 50% input dupes; GT = 1 incident/service; no split/merge."""
    run_id = uuid.uuid4().hex[:8]
    n_services, n_fp, n_dupes = 5, 4, 2
    raw = 0
    inserted = 0
    service_to_incidents: dict[str, set[str]] = {}
    incident_to_services: dict[str, set[str]] = {}
    with psycopg.connect(_dsn()) as conn:
        conn.autocommit = False
        for s in range(n_services):
            service = f"ci-storm-{run_id}-svc-{s}"
            for i in range(n_fp):
                fp = f"ci-storm:{run_id}:svc{s}:fp{i}"
                labels = {
                    "alertname": f"CiStorm{i}",
                    "service": service,
                }
                for d in range(n_dupes):
                    raw += 1
                    up = upsert_alert_command(
                        conn,
                        fingerprint=fp,
                        source="test",
                        labels=labels,
                        status="firing",
                        annotations={"summary": f"{service} {i} d={d}"},
                        raw_payload={"d": d},
                        commit=False,
                    )
                    if up.inserted:
                        inserted += 1
                    corr = correlate_alert_command(
                        conn,
                        alert_id=up.alert_id,
                        fingerprint=fp,
                        labels=labels,
                        annotations={"summary": f"{service} {i}"},
                        commit=False,
                    )
                    iid = str(corr.incident_id)
                    service_to_incidents.setdefault(service, set()).add(iid)
                    incident_to_services.setdefault(iid, set()).add(service)
                    conn.commit()

    assert raw == 40
    assert inserted == 20  # designed unique fingerprints (not a quality score)
    assert len(service_to_incidents) == 5
    assert all(len(v) == 1 for v in service_to_incidents.values())  # no split
    assert all(len(v) == 1 for v in incident_to_services.values())  # no merge
    assert len(incident_to_services) == 5  # GT incident count


@pytest.mark.skipif(not _db_available(), reason="Postgres not reachable")
def test_storm_no_double_remediation_after_ingest() -> None:
    """Correlate one alert → DIAGNOSED → concurrent approve → single apply."""
    run_id = uuid.uuid4().hex[:8]
    fp = f"ci-storm-rem:{run_id}"
    service = f"ci-storm-rem-{run_id}"
    with psycopg.connect(_dsn()) as conn:
        conn.autocommit = False
        up = upsert_alert_command(
            conn,
            fingerprint=fp,
            source="test",
            status="firing",
            labels={"alertname": "CiStormRem", "service": service},
            annotations={"summary": "remedia after storm"},
            commit=False,
        )
        corr = correlate_alert_command(
            conn,
            alert_id=up.alert_id,
            fingerprint=fp,
            labels={"alertname": "CiStormRem", "service": service},
            annotations={"summary": "remedia after storm"},
            commit=False,
        )
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE domain.incident
                SET state = 'DIAGNOSED', incident_revision = incident_revision + 1
                WHERE id = %s
                """,
                (str(corr.incident_id),),
            )
        rb = create_runbook_command(
            conn,
            key=f"ci.storm.rb.{run_id}",
            title="CI storm RB",
            service_key="checkout",
            commit=False,
        )
        ver = create_runbook_version_command(
            conn,
            runbook_id=rb.runbook_id,
            body_markdown="# ci storm",
            allowed_action_types=["ROLLBACK_DEPLOYMENT"],
            commit=False,
        )
        published = publish_runbook_version_command(
            conn, runbook_version_id=ver.runbook_version_id, commit=False
        )
        pin_runbook_version_command(
            conn,
            incident_id=corr.incident_id,
            runbook_version_id=published.runbook_version_id,
            commit=False,
        )
        proposed = propose_action_command(
            conn,
            incident_id=corr.incident_id,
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
        results = list(pool.map(_decide, ["ci-a", "ci-b"]))
    assert sum(1 for r in results if not r.noop) == 1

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
    assert result.reconciliation_state == RECONCILE_APPLIED
    assert world.apply_counts["checkout"] == 1
    assert len(adapter.execute_calls) == 1


@pytest.mark.skipif(not _db_available(), reason="Postgres not reachable")
def test_storm_concurrent_ingest_ground_truth() -> None:
    """16-way concurrent ingest of a tiny storm still hits GT (no split/merge)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "alert_storm", ROOT / "scripts" / "alert_storm.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    run_id = uuid.uuid4().hex[:8]
    n_services, n_fp, n_dupes = 4, 3, 2
    events = mod._plan(
        n_services=n_services,
        n_fp=n_fp,
        n_dupes=n_dupes,
        run_id=run_id,
    )
    row = mod._run_batch(
        events,
        label="ci-conc",
        expected_incidents=n_services,
        expected_inserted=n_services * n_fp,
        designed_dupe_rate=0.5,
        workers=8,
    )
    assert row["error_count"] == 0, row["errors"]
    assert row["ground_truth_ok"], (
        f"inc={row['distinct_incidents']} splits={row['split_count']} "
        f"sample={row['split_services_sample']}"
    )


def test_stub_llm_under_storm_fallback_and_backpressure() -> None:
    """Stub LLM: 429/timeout path falls back to rule; inflight capped."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "alert_storm", ROOT / "scripts" / "alert_storm.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    # Ensure scripts/ on path for rule_baseline_v1 import inside module.
    sys.path.insert(0, str(ROOT / "scripts"))
    spec.loader.exec_module(mod)

    row = mod._llm_under_storm(
        40,
        max_inflight=4,
        latency_ms=50,
        rate_429=0.35,
        timeout_ms=800,
        seed=99,
    )
    assert row["inflight_peak"] <= 4
    assert row["by_source"]["stub_llm"] + row["by_source"]["rule_fallback"] == 40
    assert row["by_source"]["rule_fallback"] >= 1  # 429s should force some
    assert row["fallback_rate"] > 0


@pytest.mark.skipif(not _db_available(), reason="Postgres not reachable")
def test_decide_approval_concurrent_loser_is_noop() -> None:
    """Race pinned by storm: concurrent APPROVED → one decisive, rest noop.

    Previously the loser raised LookupError after UPDATE … WHERE PENDING
    returned 0 rows. Fix: re-read and return noop when status already matches.
    """
    from incidentpilot_shared.domain.commands import (
        create_approval_command,
        create_runbook_command,
        create_runbook_version_command,
        evaluate_policy_command,
        pin_runbook_version_command,
        propose_action_command,
        publish_runbook_version_command,
    )

    incident_id = uuid.uuid4()
    with psycopg.connect(_dsn()) as conn:
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO domain.incident
                    (id, public_id, state, title, incident_revision)
                VALUES (%s, %s, 'DIAGNOSED', %s, 2)
                """,
                (
                    str(incident_id),
                    f"INC-RACE-{uuid.uuid4().hex[:8]}",
                    "decide race",
                ),
            )
        rb = create_runbook_command(
            conn,
            key=f"race.rb.{uuid.uuid4().hex[:8]}",
            title="Race RB",
            service_key="checkout",
            commit=False,
        )
        ver = create_runbook_version_command(
            conn,
            runbook_id=rb.runbook_id,
            body_markdown="# race",
            allowed_action_types=["ROLLBACK_DEPLOYMENT"],
            commit=False,
        )
        published = publish_runbook_version_command(
            conn, runbook_version_id=ver.runbook_version_id, commit=False
        )
        pin_runbook_version_command(
            conn,
            incident_id=incident_id,
            runbook_version_id=published.runbook_version_id,
            commit=False,
        )
        proposed = propose_action_command(
            conn,
            incident_id=incident_id,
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

    # Eight concurrent approvers stress the UPDATE race more than sm2's two.
    n = 8
    with ThreadPoolExecutor(max_workers=n) as pool:
        results = list(pool.map(_decide, [f"racer-{i}" for i in range(n)]))
    decisive = [r for r in results if not r.noop]
    noops = [r for r in results if r.noop]
    assert len(decisive) == 1, results
    assert len(noops) == n - 1, results
    assert all(r.status == "APPROVED" for r in results)
