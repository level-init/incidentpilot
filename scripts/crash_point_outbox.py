#!/usr/bin/env python3
"""Pass A / #308: crash-point outbox + idempotency harness.

In-process barriers (not docker Temporal kill) — same style as
``tests/test_outbox_dispatcher.py``. Proves invariants at each crash window
and writes ``docs/crash-point-results.{json,md}``.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
OUT_JSON = ROOT / "docs" / "crash-point-results.json"
OUT_MD = ROOT / "docs" / "crash-point-results.md"

_ACTIVITY_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="cp-outbox")


def _ensure_paths() -> None:
    for part in (
        ROOT / "shared",
        ROOT / "worker",
        ROOT / "api",
        ROOT / "adapters",
        ROOT / "remediation_worker",
        ROOT / "evaluator",
    ):
        s = str(part)
        if s not in sys.path:
            sys.path.insert(0, s)


def _dsn() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql://ip_app:incidentpilot_app@localhost:5432/incidentpilot",
    )


def _git_sha() -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=str(ROOT),
        text=True,
        capture_output=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else "unknown"


def _db_available() -> bool:
    import psycopg

    try:
        with psycopg.connect(_dsn(), connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM domain.outbox_message LIMIT 1")
            return True
    except Exception:
        return False


def _seed_incident(title: str) -> uuid.UUID:
    import psycopg

    iid = uuid.uuid4()
    with psycopg.connect(_dsn()) as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.incident (id, public_id, state, title, incident_revision)
            VALUES (%s, %s, 'DETECTED', %s, 1)
            """,
            (str(iid), f"INC-CP-{iid.hex[:8]}", title),
        )
        conn.commit()
    return iid


def _outbox_row(message_id: uuid.UUID) -> dict[str, Any]:
    import psycopg

    with psycopg.connect(_dsn()) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT status, attempts, available_at IS NOT NULL, published_at IS NOT NULL
            FROM domain.outbox_message WHERE id = %s
            """,
            (str(message_id),),
        )
        row = cur.fetchone()
        if row is None:
            return {"exists": False}
        return {
            "exists": True,
            "status": str(row[0]),
            "attempts": int(row[1]),
            "has_available_at": bool(row[2]),
            "published": bool(row[3]),
        }


def _incident_exists(incident_id: uuid.UUID) -> bool:
    import psycopg

    with psycopg.connect(_dsn()) as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM domain.incident WHERE id = %s", (str(incident_id),))
        return cur.fetchone() is not None


def _pg_state(incident_id: uuid.UUID) -> tuple[str, int]:
    import psycopg

    with psycopg.connect(_dsn()) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT state, incident_revision FROM domain.incident WHERE id = %s",
            (str(incident_id),),
        )
        row = cur.fetchone()
        assert row is not None
        return str(row[0]), int(row[1])


# ---------------------------------------------------------------------------
# Crash points
# ---------------------------------------------------------------------------


def cp1_rollback_before_commit() -> dict[str, Any]:
    """After domain+outbox INSERT, before COMMIT — crash/rollback loses both."""
    import psycopg
    from incidentpilot_shared import UnitOfWork

    iid = uuid.uuid4()
    mid: uuid.UUID | None = None
    with psycopg.connect(_dsn(), autocommit=False) as conn:
        uow = UnitOfWork(conn, requires_outbox=True)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO domain.incident (id, public_id, state, title, incident_revision)
                VALUES (%s, %s, 'DETECTED', 'cp1 rollback', 1)
                """,
                (str(iid), f"INC-CP1-{iid.hex[:8]}"),
            )
        mid = uow.enqueue_outbox(
            aggregate_type="incident",
            aggregate_id=str(iid),
            event_type="incident.created",
            payload={"crash_point": "cp1"},
        )
        # Simulate crash: process dies before commit.
        uow.rollback()

    assert mid is not None
    held = (not _incident_exists(iid)) and (not _outbox_row(mid)["exists"])
    return {
        "id": "cp1_rollback_before_commit",
        "title": "After domain+outbox write, before COMMIT",
        "held": held,
        "invariants": [
            "incident row absent after rollback",
            "outbox row absent after rollback",
        ],
        "detail": {"incident_exists": _incident_exists(iid), "outbox": _outbox_row(mid)},
    }


def cp2_durable_after_commit() -> dict[str, Any]:
    """After COMMIT, before dispatcher claim — intent must be durable pending."""
    import psycopg
    from incidentpilot_shared.domain.outbox import enqueue_outbox

    iid = _seed_incident("cp2 durable")
    with psycopg.connect(_dsn()) as conn:
        mid = enqueue_outbox(
            conn,
            aggregate_type="incident",
            aggregate_id=str(iid),
            event_type="incident.transitioned",
            payload={"from": "DETECTED", "to": "TRIAGING", "crash_point": "cp2"},
        )
        conn.commit()

    # New connection = "process restart" after commit.
    row = _outbox_row(mid)
    held = (
        _incident_exists(iid)
        and row.get("exists")
        and row.get("status") == "pending"
        and int(row.get("attempts") or 0) == 0
    )
    return {
        "id": "cp2_durable_after_commit",
        "title": "After COMMIT, before dispatcher claim",
        "held": held,
        "invariants": [
            "incident survived reconnect",
            "outbox pending with attempts=0",
        ],
        "detail": {"incident_exists": _incident_exists(iid), "outbox": row},
    }


def cp3_claim_before_signal() -> dict[str, Any]:
    """After claim/lease, before Temporal signal — not double-claimed until lease released."""
    import psycopg
    from incidentpilot_shared.domain.outbox import (
        enqueue_outbox,
        fetch_pending_outbox,
        release_outbox_lease,
    )

    iid = _seed_incident("cp3 lease")
    with psycopg.connect(_dsn()) as conn:
        mid = enqueue_outbox(
            conn,
            aggregate_type="incident",
            aggregate_id=str(iid),
            event_type="incident.transitioned",
            payload={"crash_point": "cp3"},
        )
        conn.commit()

    with psycopg.connect(_dsn()) as conn:
        claimed = fetch_pending_outbox(
            conn, limit=10, lease_seconds=60.0, aggregate_id=str(iid)
        )
        conn.commit()
    assert any(m.id == mid for m in claimed)
    leased = _outbox_row(mid)

    # Soft lease: still pending, attempts bumped; second claim should not see it yet.
    with psycopg.connect(_dsn()) as conn:
        again = fetch_pending_outbox(
            conn, limit=10, lease_seconds=60.0, aggregate_id=str(iid)
        )
        conn.commit()
    invisible = mid not in {m.id for m in again}

    with psycopg.connect(_dsn()) as conn:
        release_outbox_lease(conn, mid)
        conn.commit()
    with psycopg.connect(_dsn()) as conn:
        reclaimed = fetch_pending_outbox(
            conn, limit=10, lease_seconds=5.0, aggregate_id=str(iid)
        )
        conn.commit()
    reclaim_ok = mid in {m.id for m in reclaimed}
    reclaimed_row = _outbox_row(mid)

    held = (
        leased.get("status") == "pending"
        and int(leased.get("attempts") or 0) >= 1
        and invisible
        and reclaim_ok
        and int(reclaimed_row.get("attempts") or 0) >= 2
    )
    return {
        "id": "cp3_claim_before_signal",
        "title": "After claim/lease, before Temporal signal",
        "held": held,
        "invariants": [
            "status stays pending under soft lease",
            "not re-claimable until lease released",
            "reclaim bumps attempts (at-least-once)",
        ],
        "detail": {
            "after_claim": leased,
            "invisible_during_lease": invisible,
            "after_reclaim": reclaimed_row,
        },
    }


async def _cp4_signal_before_publish_async() -> dict[str, Any]:
    """After Temporal signal, before mark published — retry publishes once; no double event."""
    import psycopg
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Worker

    from incidentpilot_shared.domain.outbox import (
        enqueue_outbox,
        fetch_pending_outbox,
        release_outbox_lease,
    )
    from incidentpilot_worker.activities.incident_transitions import (
        advance_incident_state,
        load_incident_snapshot,
    )
    from incidentpilot_worker.outbox_dispatcher import deliver_outbox_signal, dispatch_once
    from incidentpilot_worker.workflows.incident_workflow import (
        IncidentWorkflow,
        IncidentWorkflowInput,
    )

    iid = _seed_incident("cp4 midflight")
    with psycopg.connect(_dsn()) as conn:
        mid = enqueue_outbox(
            conn,
            aggregate_type="incident",
            aggregate_id=str(iid),
            event_type="incident.transitioned",
            payload={"from": "DETECTED", "to": "TRIAGING", "revision": 1, "crash_point": "cp4"},
        )
        conn.commit()

    task_queue = f"cp4-{uuid.uuid4().hex[:8]}"
    async with await WorkflowEnvironment.start_local() as env:
        worker = Worker(
            env.client,
            task_queue=task_queue,
            workflows=[IncidentWorkflow],
            activities=[load_incident_snapshot, advance_incident_state],
            activity_executor=_ACTIVITY_EXECUTOR,
        )
        async with worker:
            handle = await env.client.start_workflow(
                IncidentWorkflow.run,
                IncidentWorkflowInput(
                    incident_id=str(iid),
                    wait_for_domain_event=True,
                ),
                id=f"incident-{iid}",
                task_queue=task_queue,
            )
            with psycopg.connect(_dsn()) as conn:
                claimed = fetch_pending_outbox(
                    conn, limit=5, lease_seconds=60.0, aggregate_id=str(iid)
                )
                conn.commit()
            target = next(m for m in claimed if m.id == mid)
            await deliver_outbox_signal(env.client, target)
            # Crash window: signal delivered, row still pending (not published).
            mid_status = _outbox_row(mid)
            with psycopg.connect(_dsn()) as conn:
                release_outbox_lease(conn, mid)
                conn.commit()
            published = await dispatch_once(
                env.client, lease_seconds=5.0, aggregate_id=str(iid)
            )
            result = await handle.result()
            event_count = await handle.query(IncidentWorkflow.domain_event_count)

    final = _outbox_row(mid)
    state, rev = _pg_state(iid)
    held = (
        mid_status.get("status") == "pending"
        and published >= 1
        and final.get("status") == "published"
        and event_count == 1
        and state == "INVESTIGATING"
    )
    return {
        "id": "cp4_signal_before_publish",
        "title": "After Temporal signal, before mark published",
        "held": held,
        "invariants": [
            "row stays pending across crash window",
            "retry marks published",
            "workflow records domain_event exactly once",
        ],
        "detail": {
            "status_after_signal": mid_status,
            "published_batch": published,
            "final_outbox": final,
            "domain_event_count": event_count,
            "incident_state": state,
            "incident_revision": rev,
            "workflow_result": result,
        },
    }


def cp4_signal_before_publish() -> dict[str, Any]:
    return asyncio.run(_cp4_signal_before_publish_async())


def cp5_duplicate_ingress_and_signal() -> dict[str, Any]:
    """Duplicate ingress fingerprint is no-op; duplicate Temporal signal does not double-apply."""
    import psycopg
    from incidentpilot_shared import try_begin_idempotent

    # --- ingress idempotency ---
    scope = "webhook:alertmanager"
    key = f"cp5-{uuid.uuid4().hex}"
    with psycopg.connect(_dsn()) as conn:
        first = try_begin_idempotent(conn, scope=scope, key=key, request_hash="h1")
        conn.commit()
    with psycopg.connect(_dsn()) as conn:
        second = try_begin_idempotent(conn, scope=scope, key=key, request_hash="h1")
        conn.commit()
    ingress_ok = first is True and second is False

    # --- duplicate Temporal signal (sync wrapper over async) ---
    dup = asyncio.run(_cp5_duplicate_signal_async())
    held = ingress_ok and bool(dup.get("held"))
    return {
        "id": "cp5_duplicate_ingress_and_signal",
        "title": "Duplicate ingress + duplicate Temporal signal",
        "held": held,
        "invariants": [
            "second try_begin_idempotent is False (no-op)",
            "duplicate domain_event does not bump revision / event count",
        ],
        "detail": {
            "ingress_first": first,
            "ingress_second": second,
            "signal": dup,
        },
    }


async def _cp5_duplicate_signal_async() -> dict[str, Any]:
    import psycopg
    from temporalio.testing import WorkflowEnvironment
    from temporalio.worker import Worker

    from incidentpilot_shared.domain.outbox import (
        fetch_pending_outbox,
        mark_outbox_published,
        release_outbox_lease,
    )
    from incidentpilot_shared.domain.transitions import IncidentState
    from incidentpilot_worker.activities.incident_transitions import (
        advance_incident_state,
        load_incident_snapshot,
    )
    from incidentpilot_worker.commands import transition_incident_command
    from incidentpilot_worker.outbox_dispatcher import deliver_outbox_signal
    from incidentpilot_worker.workflows.incident_workflow import (
        IncidentWorkflow,
        IncidentWorkflowInput,
    )

    iid = _seed_incident("cp5 dup signal")
    with psycopg.connect(_dsn()) as conn:
        transition_incident_command(
            conn,
            incident_id=iid,
            expected_revision=1,
            to_state=IncidentState.TRIAGING,
            actor="api",
            commit=True,
        )
        transition_incident_command(
            conn,
            incident_id=iid,
            expected_revision=2,
            to_state=IncidentState.INVESTIGATING,
            actor="api",
            commit=True,
        )
    state_before, rev_before = _pg_state(iid)
    with psycopg.connect(_dsn()) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id FROM domain.outbox_message
            WHERE aggregate_id = %s
            ORDER BY created_at DESC LIMIT 1
            """,
            (str(iid),),
        )
        mid = uuid.UUID(str(cur.fetchone()[0]))

    task_queue = f"cp5-{uuid.uuid4().hex[:8]}"
    async with await WorkflowEnvironment.start_time_skipping() as env:
        worker = Worker(
            env.client,
            task_queue=task_queue,
            workflows=[IncidentWorkflow],
            activities=[load_incident_snapshot, advance_incident_state],
            activity_executor=_ACTIVITY_EXECUTOR,
        )
        async with worker:
            handle = await env.client.start_workflow(
                IncidentWorkflow.run,
                IncidentWorkflowInput(
                    incident_id=str(iid),
                    wait_for_domain_event=True,
                ),
                id=f"incident-{iid}",
                task_queue=task_queue,
            )
            with psycopg.connect(_dsn()) as conn:
                release_outbox_lease(conn, mid)
                msgs = fetch_pending_outbox(
                    conn, limit=20, lease_seconds=0, aggregate_id=str(iid)
                )
                conn.commit()
            target = next(m for m in msgs if m.id == mid)
            await deliver_outbox_signal(env.client, target)
            await deliver_outbox_signal(env.client, target)
            with psycopg.connect(_dsn()) as conn:
                mark_outbox_published(conn, mid)
                conn.commit()
            result = await handle.result()
            event_count = await handle.query(IncidentWorkflow.domain_event_count)

    state_after, rev_after = _pg_state(iid)
    held = (
        event_count == 1
        and state_after == state_before
        and rev_after == rev_before
        and _outbox_row(mid).get("status") == "published"
    )
    return {
        "held": held,
        "domain_event_count": event_count,
        "state_before": state_before,
        "state_after": state_after,
        "rev_before": rev_before,
        "rev_after": rev_after,
        "workflow_result": result,
    }


CRASH_POINTS: list[tuple[str, Callable[[], dict[str, Any]]]] = [
    ("cp1", cp1_rollback_before_commit),
    ("cp2", cp2_durable_after_commit),
    ("cp3", cp3_claim_before_signal),
    ("cp4", cp4_signal_before_publish),
    ("cp5", cp5_duplicate_ingress_and_signal),
]


def render_md(payload: dict[str, Any]) -> str:
    totals = payload["totals"]
    lines = [
        "# Crash-point outbox results (Pass A / #308)",
        "",
        f"Generated: `{payload['generated_at']}` · git `{payload['git_sha']}`",
        "",
        "In-process barriers over the transactional outbox + Temporal signal path "
        "(same pattern as D4 tests). Soft lease = `pending` + future `available_at`; "
        "there is no `leased` status.",
        "",
        "## Summary",
        "",
        f"**{totals['held']}/{totals['points']} crash points held all invariants.**",
        "",
        "| ID | Crash point | Held |",
        "| --- | --- | --- |",
    ]
    for row in payload["points"]:
        lines.append(
            f"| `{row['id']}` | {row['title']} | {'pass' if row['held'] else 'FAIL'} |"
        )
    lines.extend(
        [
            "",
            "## Invariants checked",
            "",
        ]
    )
    for row in payload["points"]:
        lines.append(f"### `{row['id']}`")
        lines.append("")
        for inv in row.get("invariants") or []:
            lines.append(f"- {inv}")
        lines.append("")
    lines.extend(
        [
            "## Resume-safe wording",
            "",
            f"- Verified transactional outbox + idempotency across "
            f"**{totals['held']}** crash points "
            f"(commit/rollback, durable pending, soft lease reclaim, "
            f"signal-before-publish retry, duplicate ingress/signal); "
            f"**{totals['held']}/{totals['points']}** invariants held.",
            "",
            "## Limitations",
            "",
            "- Barriers are in-process (claim/signal/publish stages), not docker-kill of Temporal.",
            "- Postgres bounce under lease is covered by soft-lease reclaim (cp3), not a live DB restart.",
            "",
            "## Regenerate",
            "",
            "```bash",
            "make crash-point-outbox",
            "```",
            "",
            "Machine-readable: [crash-point-results.json](crash-point-results.json).",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    _ensure_paths()
    if not _db_available():
        print(
            "Postgres/outbox not reachable — run: make compose-core && make migrate",
            file=sys.stderr,
        )
        return 2

    print("==> crash-point outbox harness (Pass A / #308)", flush=True)
    rows: list[dict[str, Any]] = []
    for key, fn in CRASH_POINTS:
        print(f"==> {key}: {fn.__name__}", flush=True)
        try:
            row = fn()
        except Exception as exc:  # noqa: BLE001
            row = {
                "id": key,
                "title": fn.__name__,
                "held": False,
                "invariants": [],
                "error": f"{type(exc).__name__}: {exc}"[:500],
            }
        print(f"    held={row.get('held')}", flush=True)
        rows.append(row)

    held = sum(1 for r in rows if r.get("held"))
    payload = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": _git_sha(),
        "harness": "in_process_outbox_crash_points",
        "note": (
            "In-process barriers on outbox claim/signal/publish + idempotency. "
            "Not docker Temporal kill."
        ),
        "totals": {"points": len(rows), "held": held, "failed": len(rows) - held},
        "points": rows,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
    OUT_MD.write_text(render_md(payload), encoding="utf-8")
    print(f"wrote {OUT_JSON.relative_to(ROOT)}", flush=True)
    print(f"wrote {OUT_MD.relative_to(ROOT)}", flush=True)
    print(f"summary held={held}/{len(rows)}", flush=True)
    return 0 if held == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
