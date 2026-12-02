"""Remediation safety matrix (#319) — four resume-facing invariants.

1. Approval cannot be bypassed (BLOCK / RBAC)
2. Concurrent approvals → single decisive approve (then one rollback apply)
3. Failed validation / health-check → incident not RESOLVED
4. Rollback restores prior revision
"""

from __future__ import annotations

import os
import sys
import uuid
from collections.abc import Iterator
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
from incidentpilot_api.rbac import assert_approval_allowed_by_policy  # noqa: E402
from incidentpilot_remediation.execute import verify_reconcile_and_execute  # noqa: E402
from incidentpilot_shared.domain.commands import (  # noqa: E402
    ROUTE_DEGRADED,
    ROUTE_RESOLVED,
    create_approval_command,
    create_runbook_command,
    create_runbook_version_command,
    decide_approval_command,
    evaluate_policy_command,
    pin_runbook_version_command,
    propose_action_command,
    publish_runbook_version_command,
    record_validation_result_command,
    reserve_execution_attempt_command,
    route_validation_outcome_command,
)

psycopg = pytest.importorskip("psycopg")


def _dsn() -> str:
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    db = os.environ.get("POSTGRES_DB", "incidentpilot")
    password = os.environ.get("IP_APP_PASSWORD", "incidentpilot_app")
    return f"postgresql://ip_app:{password}@{host}:{port}/{db}"


def _db_available() -> bool:
    try:
        with psycopg.connect(_dsn(), connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM domain.approval LIMIT 1")
            return True
    except Exception:
        return False


@pytest.fixture()
def conn() -> Iterator[object]:
    with psycopg.connect(_dsn(), autocommit=False) as connection:
        yield connection
        connection.rollback()


def _propose_rollback(conn: object, *, title: str = "safety matrix"):
    incident_id = uuid.uuid4()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.incident (id, public_id, state, title, incident_revision)
            VALUES (%s, %s, 'DIAGNOSED', %s, 2)
            """,
            (str(incident_id), f"INC-SM-{uuid.uuid4().hex[:8]}", title),
        )
    rb = create_runbook_command(
        conn,
        key=f"sm.rb.{uuid.uuid4().hex[:8]}",
        title="Safety matrix RB",
        service_key="checkout",
        commit=False,
    )
    ver = create_runbook_version_command(
        conn,
        runbook_id=rb.runbook_id,
        body_markdown="# safety",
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
    return propose_action_command(
        conn,
        incident_id=incident_id,
        action_type="ROLLBACK_DEPLOYMENT",
        parameters={"revision": "prev", "deployment": "checkout"},
        commit=False,
    )


# ---------------------------------------------------------------------------
# 1. Approval cannot be bypassed
# ---------------------------------------------------------------------------


def test_sm1_block_policy_cannot_be_overridden() -> None:
    """BLOCK decisions are not overridable even by elevated callers."""
    with pytest.raises(Exception) as exc:
        assert_approval_allowed_by_policy("BLOCK")
    assert getattr(exc.value, "status_code", None) == 403
    assert "cannot override BLOCK" in str(getattr(exc.value, "detail", exc.value))


@pytest.mark.skipif(not _db_available(), reason="Postgres not reachable")
def test_sm1_require_approval_gates_execution_until_approved(conn: object) -> None:
    proposed = _propose_rollback(conn, title="sm1 gate")
    policy = evaluate_policy_command(
        conn,
        action_id=proposed.action_id,
        autonomy_level=2,
        actor="system",
        commit=False,
    )
    assert policy.decision == "REQUIRE_APPROVAL"
    assert policy.action_status == "AWAITING_APPROVAL"
    with conn.cursor() as cur:
        cur.execute(
            "SELECT status FROM domain.action WHERE id = %s",
            (str(proposed.action_id),),
        )
        assert cur.fetchone()[0] == "AWAITING_APPROVAL"
        # No execution attempt may exist before approval.
        cur.execute(
            "SELECT count(*) FROM domain.execution_attempt WHERE action_id = %s",
            (str(proposed.action_id),),
        )
        assert cur.fetchone()[0] == 0


# ---------------------------------------------------------------------------
# 2. Concurrent approvals → one decisive approve; one rollback apply
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _db_available(), reason="Postgres not reachable")
def test_sm2_concurrent_approvals_single_decisive_and_single_apply() -> None:
    """Two parallel APPROVED decides: exactly one mutates; rollback applies once."""
    # Seed + approve path prepared on a committed connection.
    with psycopg.connect(_dsn()) as setup:
        setup.autocommit = False
        proposed = _propose_rollback(setup, title="sm2 concurrent")
        evaluate_policy_command(
            setup,
            action_id=proposed.action_id,
            autonomy_level=2,
            actor="system",
            commit=False,
        )
        create_approval_command(
            setup,
            action_id=proposed.action_id,
            action_version=proposed.version,
            commit=False,
        )
        setup.commit()
        action_id = proposed.action_id
        version = proposed.version
        params = {"revision": "prev", "deployment": "checkout"}

    def _decide(actor: str):
        with psycopg.connect(_dsn()) as c:
            c.autocommit = False
            result = decide_approval_command(
                c,
                action_id=action_id,
                action_version=version,
                status="APPROVED",
                decided_by=actor,
                commit=True,
            )
            return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(_decide, f"responder-{i}") for i in range(2)]
        results = [f.result() for f in futures]

    decisive = [r for r in results if not r.noop]
    noops = [r for r in results if r.noop]
    assert len(decisive) == 1, results
    assert len(noops) == 1, results
    assert decisive[0].status == "APPROVED"
    assert {r.approval_id for r in results} == {decisive[0].approval_id}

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
        verified, result = verify_reconcile_and_execute(
            conn,
            adapter,
            attempt_id=attempt.attempt_id,
            parameters=params,
            action_id=action_id,
            action_version=version,
            action_type="ROLLBACK_DEPLOYMENT",
        )
        conn.commit()
    assert verified.parameters == params
    assert result.reconciliation_state == RECONCILE_APPLIED
    assert world.observe("checkout") == "prev"
    assert world.apply_counts["checkout"] == 1
    assert len(adapter.execute_calls) == 1


# ---------------------------------------------------------------------------
# 3. Failed health-check / validation → not RESOLVED
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _db_available(), reason="Postgres not reachable")
def test_sm3_failed_validation_does_not_resolve(conn: object) -> None:
    incident_id = uuid.uuid4()
    action_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.incident (id, public_id, state, title, incident_revision)
            VALUES (%s, %s, 'VALIDATING', 'sm3 health', 4)
            """,
            (str(incident_id), f"INC-SM3-{uuid.uuid4().hex[:8]}"),
        )
        cur.execute(
            """
            INSERT INTO domain.action (
                id, incident_id, action_type, current_version, status, proposed_by
            ) VALUES (%s, %s, 'ROLLBACK_DEPLOYMENT', 1, 'SUCCEEDED', 'system')
            """,
            (str(action_id), str(incident_id)),
        )
        cur.execute(
            """
            INSERT INTO domain.action_version (
                action_id, version, action_type, proposed_by
            ) VALUES (%s, 1, 'ROLLBACK_DEPLOYMENT', 'system')
            """,
            (str(action_id),),
        )
        cur.execute(
            """
            INSERT INTO domain.execution_attempt (
                id, action_id, action_version, attempt_number, state
            ) VALUES (%s, %s, 1, 1, 'SUCCEEDED')
            """,
            (str(attempt_id), str(action_id)),
        )

    record_validation_result_command(
        conn,
        incident_id=incident_id,
        execution_attempt_id=attempt_id,
        outcome="FAILED_VALIDATION",
        transition=True,
        commit=False,
    )
    routed = route_validation_outcome_command(
        conn,
        incident_id=incident_id,
        execution_attempt_id=attempt_id,
        commit=False,
    )
    assert routed.route == ROUTE_DEGRADED
    assert routed.to_state == "DEGRADED"
    assert routed.to_state != "RESOLVED"
    assert routed.route != ROUTE_RESOLVED
    with conn.cursor() as cur:
        cur.execute(
            "SELECT state FROM domain.incident WHERE id = %s",
            (str(incident_id),),
        )
        assert cur.fetchone()[0] == "DEGRADED"


# ---------------------------------------------------------------------------
# 4. Rollback restores prior revision
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _db_available(), reason="Postgres not reachable")
def test_sm4_rollback_restores_prior_revision(conn: object) -> None:
    proposed = _propose_rollback(conn, title="sm4 rollback")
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
    decide_approval_command(
        conn,
        action_id=proposed.action_id,
        action_version=proposed.version,
        status="APPROVED",
        decided_by="harness:sm4",
        commit=False,
    )
    attempt = reserve_execution_attempt_command(
        conn,
        action_id=proposed.action_id,
        action_version=proposed.version,
        commit=False,
    )
    params = {"revision": "prev", "deployment": "checkout"}
    world = SimDeploymentWorld()
    world.seed("checkout", "bad")
    assert world.observe("checkout") == "bad"
    adapter = SimRollbackAdapter(world)
    _verified, result = verify_reconcile_and_execute(
        conn,
        adapter,
        attempt_id=attempt.attempt_id,
        parameters=params,
        action_id=proposed.action_id,
        action_version=proposed.version,
        action_type="ROLLBACK_DEPLOYMENT",
    )
    assert result.reconciliation_state == RECONCILE_APPLIED
    assert world.observe("checkout") == "prev"
    assert world.apply_counts["checkout"] == 1
