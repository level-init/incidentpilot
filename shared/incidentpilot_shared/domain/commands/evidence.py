"""Shared domain command layer — evidence commands.

Part of ``incidentpilot_shared.domain.commands`` (split by domain).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from incidentpilot_shared.evidence_producers import assert_registered_evidence_producer
from incidentpilot_shared.evidence_projections import persist_evidence_projection

if TYPE_CHECKING:
    from psycopg import Connection

from incidentpilot_shared.domain.commands._helpers import _ensure_service_id


@dataclass(frozen=True, slots=True)
class AppendEvidenceResult:
    evidence_id: UUID
    evidence_key: str
    inserted: bool = True


@dataclass(frozen=True, slots=True)
class UpsertChangeResult:
    change_id: UUID
    change_key: str
    fingerprint: str
    inserted: bool


@dataclass(frozen=True, slots=True)
class RecordImpactSnapshotResult:
    snapshot_id: UUID
    incident_id: UUID
    severity: str | None
    estimated_affected_users: int | None
    cited_evidence_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class RecordSloBurnResult:
    slo_burn_id: UUID
    incident_id: UUID
    slo_key: str
    window_label: str
    burn_rate: float | None
    error_budget_remaining: float | None
    cited_evidence_ids: tuple[UUID, ...]


def append_evidence_command(
    conn: Connection,
    *,
    incident_id: UUID,
    kind: str,
    fingerprint: str,
    summary: str,
    producer: str,
    observed_at: datetime | None = None,
    payload: dict[str, Any] | None = None,
    provenance: dict[str, Any] | None = None,
    service_id: UUID | None = None,
    blob_uri: str | None = None,
    evidence_key: str | None = None,
    commit: bool = True,
) -> AppendEvidenceResult:
    """Append factual Evidence (G1) + redacted LLM projection (G2).

    - Only registered producers (never AI sandbox)
    - Server-generated immutable ``evidence_id``
    - Idempotent on ``(incident_id, fingerprint)`` — duplicate scrape returns
      the existing row (``inserted=False``); no UPDATE of factual columns
    - On insert, persist ``domain.evidence_projection`` (READY or BLOCKED);
      canonical ``payload`` is never rewritten
    """
    producer_name = assert_registered_evidence_producer(producer)
    evidence_id = uuid4()
    key = evidence_key or f"EV-{evidence_id.hex[:12]}"
    body = payload or {}
    # G5: never persist fake HIGH RAW without a successful blob upload.
    from incidentpilot_shared.evidence_raw import assert_raw_high_requires_blob

    assert_raw_high_requires_blob(blob_uri=blob_uri, provenance=provenance)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.evidence (
                id, evidence_key, incident_id, kind, fingerprint,
                summary, payload, provenance, blob_uri, service_id,
                observed_at, producer
            ) VALUES (
                %s, %s, %s, %s, %s,
                %s, %s::jsonb, %s::jsonb, %s, %s,
                COALESCE(%s, now()), %s
            )
            ON CONFLICT (incident_id, fingerprint) DO NOTHING
            RETURNING id, evidence_key
            """,
            (
                str(evidence_id),
                key,
                str(incident_id),
                kind,
                fingerprint,
                summary,
                json.dumps(body),
                json.dumps(provenance or {}),
                blob_uri,
                str(service_id) if service_id else None,
                observed_at,
                producer_name,
            ),
        )
        row = cur.fetchone()
        if row is None:
            cur.execute(
                """
                SELECT id, evidence_key FROM domain.evidence
                WHERE incident_id = %s AND fingerprint = %s
                """,
                (str(incident_id), fingerprint),
            )
            row = cur.fetchone()
            assert row is not None
            if commit:
                conn.commit()
            return AppendEvidenceResult(
                evidence_id=UUID(str(row[0])),
                evidence_key=str(row[1]),
                inserted=False,
            )

    stored_id = UUID(str(row[0]))
    stored_key = str(row[1])
    persist_evidence_projection(
        conn,
        evidence_id=stored_id,
        summary=summary,
        payload=body,
    )
    if commit:
        conn.commit()
    return AppendEvidenceResult(
        evidence_id=stored_id,
        evidence_key=stored_key,
        inserted=True,
    )


class CausedByActorDenied(PermissionError):
    """Raised when a non-SYSTEM path attempts to write CAUSED_BY (H10)."""


def link_evidence_relation_command(
    conn: Connection,
    *,
    from_evidence_id: UUID,
    to_evidence_id: UUID,
    relation_type: str,
    commit: bool = True,
    via_confirmation_gate: bool = False,
) -> None:
    """Insert an evidence graph edge (idempotent on unique triple).

    ``CAUSED_BY`` is SYSTEM-only under confirmation rules (H10) — humans/AI
    cannot write it directly; only ``confirm_hypothesis_command`` sets
    ``via_confirmation_gate=True``.
    """
    allowed = {
        "SUPPORTS",
        "CONTRADICTS",
        "DERIVED_FROM",
        "SAME_SIGNAL",
        "TEMPORAL_NEAR",
        "CAUSED_BY",
    }
    if relation_type not in allowed:
        raise ValueError(f"invalid evidence relation_type: {relation_type!r}")
    if relation_type == "CAUSED_BY" and not via_confirmation_gate:
        raise CausedByActorDenied(
            "CAUSED_BY may only be written by SYSTEM confirmation rules (H10)"
        )
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.evidence_relation (
                from_evidence_id, to_evidence_id, relation_type
            ) VALUES (%s, %s, %s)
            ON CONFLICT (from_evidence_id, to_evidence_id, relation_type) DO NOTHING
            """,
            (str(from_evidence_id), str(to_evidence_id), relation_type),
        )
    if commit:
        conn.commit()


def append_derived_evidence_command(
    conn: Connection,
    *,
    incident_id: UUID,
    kind: str,
    fingerprint: str,
    summary: str,
    quality_rule_id: str,
    parent_evidence_ids: list[UUID],
    payload: dict[str, Any] | None = None,
    observed_at: datetime | None = None,
    commit: bool = True,
) -> AppendEvidenceResult:
    """Write DETERMINISTIC_DERIVED Evidence citing RAW parents via DERIVED_FROM.

    Never marks derived rows as RAW. Producer is ``deterministic_processor``.
    """
    if not parent_evidence_ids:
        raise ValueError("derived evidence requires at least one parent")
    if not quality_rule_id.strip():
        raise ValueError("quality_rule_id is required")

    parent_ids = [UUID(str(p)) for p in parent_evidence_ids]
    provenance = {
        "layer": "DETERMINISTIC_DERIVED",
        "quality_rule_id": quality_rule_id.strip(),
        "parent_evidence_ids": [str(p) for p in parent_ids],
    }
    result = append_evidence_command(
        conn,
        incident_id=incident_id,
        kind=kind,
        fingerprint=fingerprint,
        summary=summary,
        producer="deterministic_processor",
        payload=payload,
        provenance=provenance,
        observed_at=observed_at,
        commit=False,
    )
    if result.inserted:
        for parent_id in parent_ids:
            # from=derived, to=parent (derived DERIVED_FROM parent)
            link_evidence_relation_command(
                conn,
                from_evidence_id=result.evidence_id,
                to_evidence_id=parent_id,
                relation_type="DERIVED_FROM",
                commit=False,
            )
    if commit:
        conn.commit()
    return result


def append_action_result_evidence_command(
    conn: Connection,
    *,
    incident_id: UUID,
    attempt_id: UUID,
    action_id: UUID,
    action_version: int,
    action_type: str,
    summary: str,
    ok: bool = True,
    adapter_result: dict[str, Any] | None = None,
    error_summary: str | None = None,
    reconciliation_state: str | None = None,
    skipped_execute: bool = False,
    parameters: dict[str, Any] | None = None,
    commit: bool = True,
) -> AppendEvidenceResult:
    """SYSTEM path: RemediationResult → ACTION_RESULT Evidence (J6).

    Called only from remediation-worker after verify/execute. Adapters never
    write Evidence. Fingerprint is attempt-scoped so lost-ACK retries are
    idempotent. Provenance layer is ``ACTION_OBSERVATION``.
    """
    result = append_evidence_command(
        conn,
        incident_id=incident_id,
        kind="ACTION_RESULT",
        fingerprint=f"remediation_worker:attempt:{attempt_id}",
        summary=summary,
        producer="remediation_worker",
        payload={
            "attempt_id": str(attempt_id),
            "action_id": str(action_id),
            "action_version": int(action_version),
            "action_type": action_type,
            "ok": bool(ok),
            "adapter_result": dict(adapter_result or {}),
            "error_summary": error_summary,
            "reconciliation_state": reconciliation_state,
            "skipped_execute": bool(skipped_execute),
            "parameters": dict(parameters or {}),
        },
        provenance={
            "layer": "ACTION_OBSERVATION",
            "writer": "system",
            "source": "remediation_execute",
            "attempt_id": str(attempt_id),
            "action_id": str(action_id),
            "action_version": int(action_version),
            "action_type": action_type,
        },
        commit=False,
    )
    if result.inserted:
        from incidentpilot_shared.audit import append_audit_event
        from incidentpilot_shared.timeline import append_timeline_event

        append_timeline_event(
            conn,
            incident_id=incident_id,
            event_type="REMEDIATION_RESULT",
            summary=summary,
            actor="system",
            payload={
                "attempt_id": str(attempt_id),
                "action_id": str(action_id),
                "action_version": int(action_version),
                "action_type": action_type,
                "ok": bool(ok),
                "evidence_id": str(result.evidence_id),
                "reconciliation_state": reconciliation_state,
            },
        )
        append_audit_event(
            conn,
            incident_id=incident_id,
            action="remediation.execute",
            actor="system",
            resource_type="execution_attempt",
            resource_id=str(attempt_id),
            outcome="success" if ok else "error",
            details={
                "attempt_id": str(attempt_id),
                "action_id": str(action_id),
                "action_version": int(action_version),
                "action_type": action_type,
                "ok": bool(ok),
                "evidence_id": str(result.evidence_id),
                "reconciliation_state": reconciliation_state,
                "skipped_execute": bool(skipped_execute),
                "error_summary": error_summary,
            },
        )
    if commit:
        conn.commit()
    return result


def upsert_change_command(
    conn: Connection,
    *,
    change_type: str,
    service_key: str,
    observed_at: datetime,
    source_ref: str,
    source: str,
    fingerprint: str,
    summary: str,
    payload: dict[str, Any] | None = None,
    provenance: dict[str, Any] | None = None,
    environment: str = "local",
    commit: bool = True,
) -> UpsertChangeResult:
    """Insert ``domain.change`` idempotently by ``(source, fingerprint)`` (G8).

    AC mapping: type→``change_type``, service→``service_id``, time→``observed_at``,
    source_ref→``external_ref``. On conflict do nothing — no factual UPDATE.
    """
    from incidentpilot_shared.changes.types import ALLOWED_CHANGE_TYPES

    if change_type not in ALLOWED_CHANGE_TYPES:
        raise ValueError(f"unsupported change_type: {change_type!r}")
    service_id = _ensure_service_id(conn, service_key=service_key, environment=environment)
    change_id = uuid4()
    change_key = f"CHG-{change_id.hex[:12]}"
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.change (
                id, change_key, change_type, service_id, summary,
                payload, provenance, source, external_ref, fingerprint, observed_at
            ) VALUES (
                %s, %s, %s, %s, %s,
                %s::jsonb, %s::jsonb, %s, %s, %s, %s
            )
            ON CONFLICT (source, fingerprint) DO NOTHING
            RETURNING id, change_key
            """,
            (
                str(change_id),
                change_key,
                change_type,
                str(service_id),
                summary,
                json.dumps(payload or {}),
                json.dumps(provenance or {}),
                source,
                source_ref,
                fingerprint,
                observed_at,
            ),
        )
        row = cur.fetchone()
        if row is None:
            cur.execute(
                """
                SELECT id, change_key FROM domain.change
                WHERE source = %s AND fingerprint = %s
                """,
                (source, fingerprint),
            )
            row = cur.fetchone()
            assert row is not None
            if commit:
                conn.commit()
            return UpsertChangeResult(
                change_id=UUID(str(row[0])),
                change_key=str(row[1]),
                fingerprint=fingerprint,
                inserted=False,
            )
    if commit:
        conn.commit()
    return UpsertChangeResult(
        change_id=UUID(str(row[0])),
        change_key=str(row[1]),
        fingerprint=fingerprint,
        inserted=True,
    )


class MissingEvidenceCitationError(ValueError):
    """Raised when a hypothesis cites an unknown or cross-incident Evidence id."""


def resolve_incident_evidence_refs(
    conn: Connection,
    *,
    incident_id: UUID,
    refs: list[str] | tuple[str, ...],
) -> list[UUID]:
    """Resolve ``EV-…`` keys (or uuid strings) to evidence UUIDs on this incident.

    Missing / wrong-incident citations raise ``MissingEvidenceCitationError``.
    Historical assist ids (``HIST-…``, H9) are never Evidence and are rejected.
    """
    from incidentpilot_shared.history import is_historical_suggestion_ref

    if not refs:
        raise MissingEvidenceCitationError("hypothesis requires at least one evidence citation")
    resolved: list[UUID] = []
    seen: set[str] = set()
    with conn.cursor() as cur:
        for raw in refs:
            ref = str(raw).strip()
            if not ref:
                raise MissingEvidenceCitationError("empty evidence citation")
            if is_historical_suggestion_ref(ref):
                raise MissingEvidenceCitationError(
                    f"historical suggestion {ref!r} is not Evidence — "
                    "collect current-incident EV-… citations"
                )
            if ref in seen:
                continue
            seen.add(ref)
            cur.execute(
                """
                SELECT id FROM domain.evidence
                WHERE incident_id = %s
                  AND (evidence_key = %s OR id::text = %s)
                LIMIT 1
                """,
                (str(incident_id), ref, ref),
            )
            row = cur.fetchone()
            if row is None:
                raise MissingEvidenceCitationError(
                    f"missing/unknown evidence citation {ref!r} for incident {incident_id}"
                )
            resolved.append(UUID(str(row[0])))
    return resolved


def record_impact_snapshot_command(
    conn: Connection,
    *,
    incident_id: UUID,
    cited_evidence_ids: list[str] | tuple[str, ...],
    severity: str | None = None,
    customer_impact_summary: str | None = None,
    estimated_affected_users: int | None = None,
    metrics: dict[str, Any] | None = None,
    quality_rule_id: str = "impact_from_metrics.v1",
    commit: bool = True,
) -> RecordImpactSnapshotResult:
    """SYSTEM insert of an impact snapshot citing Evidence (H7)."""
    cited = resolve_incident_evidence_refs(conn, incident_id=incident_id, refs=cited_evidence_ids)
    snapshot_id = uuid4()
    provenance = {
        "writer": "system",
        "source": "impact_calculator",
        "quality_rule_id": quality_rule_id,
        "cited_evidence_ids": [str(u) for u in cited],
        "cited_evidence_keys": list(cited_evidence_ids),
    }
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.impact_snapshot (
                id, incident_id, severity, customer_impact_summary,
                estimated_affected_users, metrics, provenance
            ) VALUES (
                %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb
            )
            RETURNING id
            """,
            (
                str(snapshot_id),
                str(incident_id),
                severity,
                customer_impact_summary,
                estimated_affected_users,
                json.dumps(metrics or {}),
                json.dumps(provenance),
            ),
        )
        row = cur.fetchone()
        assert row is not None
    if commit:
        conn.commit()
    return RecordImpactSnapshotResult(
        snapshot_id=UUID(str(row[0])),
        incident_id=incident_id,
        severity=severity,
        estimated_affected_users=estimated_affected_users,
        cited_evidence_ids=tuple(cited),
    )


def record_slo_burn_command(
    conn: Connection,
    *,
    incident_id: UUID,
    cited_evidence_ids: list[str] | tuple[str, ...],
    slo_key: str,
    window_label: str,
    burn_rate: float | None = None,
    error_budget_remaining: float | None = None,
    payload: dict[str, Any] | None = None,
    service_id: UUID | None = None,
    quality_rule_id: str = "slo_burn_from_metrics.v1",
    commit: bool = True,
) -> RecordSloBurnResult:
    """SYSTEM insert of an SLO burn observation citing Evidence (H7)."""
    cited = resolve_incident_evidence_refs(conn, incident_id=incident_id, refs=cited_evidence_ids)
    burn_id = uuid4()
    provenance = {
        "writer": "system",
        "source": "slo_burn_calculator",
        "quality_rule_id": quality_rule_id,
        "cited_evidence_ids": [str(u) for u in cited],
        "cited_evidence_keys": list(cited_evidence_ids),
    }
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.slo_burn (
                id, incident_id, service_id, slo_key, window_label,
                burn_rate, error_budget_remaining, payload, provenance
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb
            )
            RETURNING id
            """,
            (
                str(burn_id),
                str(incident_id),
                str(service_id) if service_id else None,
                slo_key,
                window_label,
                burn_rate,
                error_budget_remaining,
                json.dumps(payload or {}),
                json.dumps(provenance),
            ),
        )
        row = cur.fetchone()
        assert row is not None
    if commit:
        conn.commit()
    return RecordSloBurnResult(
        slo_burn_id=UUID(str(row[0])),
        incident_id=incident_id,
        slo_key=slo_key,
        window_label=window_label,
        burn_rate=burn_rate,
        error_budget_remaining=error_budget_remaining,
        cited_evidence_ids=tuple(cited),
    )


def compute_impact_snapshot_command(
    conn: Connection,
    *,
    incident_id: UUID,
    commit: bool = True,
) -> RecordImpactSnapshotResult:
    """Load METRIC evidence for the incident, compute heuristic impact, persist."""
    from incidentpilot_shared.processors.impact import impact_from_metrics

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT evidence_key, payload
            FROM domain.evidence
            WHERE incident_id = %s AND kind = 'METRIC'
            ORDER BY observed_at DESC
            LIMIT 20
            """,
            (str(incident_id),),
        )
        rows = cur.fetchall()
    if not rows:
        raise ValueError("no METRIC evidence on incident for impact snapshot")
    keys: list[str] = []
    payloads: list[dict[str, Any]] = []
    for key, payload in rows:
        keys.append(str(key))
        if isinstance(payload, dict):
            payloads.append(payload)
        else:
            payloads.append(json.loads(payload) if payload else {})
    estimate = impact_from_metrics(payloads)
    if estimate is None:
        raise ValueError("impact calculator produced no estimate from METRIC evidence")
    return record_impact_snapshot_command(
        conn,
        incident_id=incident_id,
        cited_evidence_ids=keys,
        severity=estimate.severity,
        customer_impact_summary=estimate.customer_impact_summary,
        estimated_affected_users=estimate.estimated_affected_users,
        metrics=estimate.metrics,
        quality_rule_id=estimate.quality_rule_id,
        commit=commit,
    )


def compute_slo_burn_command(
    conn: Connection,
    *,
    incident_id: UUID,
    slo_key: str = "checkout_availability",
    window_label: str = "1h",
    slo_target: float = 0.999,
    commit: bool = True,
) -> RecordSloBurnResult:
    """Load latest METRIC evidence, compute SLO burn, persist."""
    from incidentpilot_shared.processors.impact import slo_burn_from_metrics

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT evidence_key, payload
            FROM domain.evidence
            WHERE incident_id = %s AND kind = 'METRIC'
            ORDER BY observed_at DESC
            LIMIT 1
            """,
            (str(incident_id),),
        )
        row = cur.fetchone()
    if row is None:
        raise ValueError("no METRIC evidence on incident for SLO burn")
    key = str(row[0])
    payload = row[1] if isinstance(row[1], dict) else json.loads(row[1] or "{}")
    estimate = slo_burn_from_metrics(
        payload, slo_key=slo_key, window_label=window_label, slo_target=slo_target
    )
    if estimate is None:
        raise ValueError("SLO burn calculator produced no estimate")
    return record_slo_burn_command(
        conn,
        incident_id=incident_id,
        cited_evidence_ids=[key],
        slo_key=estimate.slo_key,
        window_label=estimate.window_label,
        burn_rate=estimate.burn_rate,
        error_budget_remaining=estimate.error_budget_remaining,
        payload=estimate.payload,
        quality_rule_id=estimate.quality_rule_id,
        commit=commit,
    )
