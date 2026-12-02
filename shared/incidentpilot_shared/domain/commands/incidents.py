"""Shared domain command layer — incidents commands.

Part of ``incidentpilot_shared.domain.commands`` (split by domain).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from incidentpilot_shared.domain.outbox import UnitOfWork
from incidentpilot_shared.domain.transitions import (
    IncidentState,
    TransitionResult,
    apply_transition,
)

if TYPE_CHECKING:
    from psycopg import Connection

from incidentpilot_shared.domain.commands._helpers import _ensure_service_id

CORRELATION_WINDOW_MINUTES = 30
_TERMINAL_INCIDENT_STATES = frozenset({"RESOLVED", "CLOSED", "POSTMORTEM"})


@dataclass(frozen=True, slots=True)
class UpsertAlertResult:
    alert_id: UUID
    fingerprint: str
    inserted: bool


@dataclass(frozen=True, slots=True)
class CreatePostmortemDraftResult:
    postmortem_id: UUID
    incident_id: UUID
    status: str
    title: str
    claim_count: int
    cited_evidence_ids: tuple[UUID, ...]
    inserted: bool


class PostmortemNotReadyError(ValueError):
    """Raised when draft is requested before the incident is RESOLVED (L4)."""


class PostmortemFinalImmutableError(ValueError):
    """Raised when attempting to rewrite a FINAL postmortem."""


class PostmortemFinalRequiredError(ValueError):
    """Raised when CLOSED is requested without a FINAL postmortem (L5)."""


class PostmortemCorrectiveActionsError(ValueError):
    """Raised when FINAL lacks a valid corrective_actions[] (L5)."""


@dataclass(frozen=True, slots=True)
class FinalizePostmortemResult:
    postmortem_id: UUID
    incident_id: UUID
    status: str
    corrective_actions: tuple[dict[str, Any], ...]
    incident_state: str
    incident_revision: int


@dataclass(frozen=True, slots=True)
class ExportPostmortemResult:
    incident_id: UUID
    postmortem_id: UUID
    public_id: str
    export_uri: str | None
    blob_status: str
    package: dict[str, Any]


@dataclass(frozen=True, slots=True)
class CreateIncidentResult:
    incident_id: UUID
    public_id: str


@dataclass(frozen=True, slots=True)
class CorrelateAlertResult:
    alert_id: UUID
    incident_id: UUID
    created_incident: bool
    matched_by: str  # existing | fingerprint | service | new


# Alert↔incident correlation window (time/service). Topology is optional (F4).

# H5: DIAGNOSED is a SYSTEM gate — not free-form TransitionIncident.
# H8: incident.severity is SYSTEM-rules only (AI explains, never sets).
# H10: CONFIRM / CAUSED_BY are SYSTEM confirmation rules only.
# I2: EvaluatePolicy is SYSTEM-only (AI never binds POLICY_EVAL).


class DiagnosedGateError(PermissionError):
    """Raised when DIAGNOSED is requested outside ``diagnose_incident_command``."""


class ManualResolveNotAllowed(ValueError):
    """Raised when contextual manual resolve is not allowed (M7)."""


def transition_incident_command(
    conn: Connection,
    *,
    incident_id: UUID,
    expected_revision: int,
    to_state: IncidentState | str,
    actor: str = "system",
    commit: bool = True,
    via_diagnose_gate: bool = False,
) -> TransitionResult:
    """Transition incident with revision guard + outbox + timeline event.

    ``INVESTIGATING → DIAGNOSED`` is blocked unless ``via_diagnose_gate=True``
    (H5 — only ``diagnose_incident_command`` may set that flag).
    Replan paths (e.g. ``AWAITING_APPROVAL → DIAGNOSED`` on I5 timeout) are
    allowed without the diagnose gate.

    ``POSTMORTEM → CLOSED`` requires a FINAL postmortem (L5) — no skip.
    """
    target = IncidentState(to_state) if not isinstance(to_state, IncidentState) else to_state
    if target is IncidentState.DIAGNOSED and not via_diagnose_gate:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT state FROM domain.incident WHERE id = %s",
                (str(incident_id),),
            )
            row = cur.fetchone()
            current = IncidentState(row[0]) if row is not None else None
        if current is IncidentState.INVESTIGATING:
            raise DiagnosedGateError(
                "DIAGNOSED is only allowed via diagnose_incident_command (SYSTEM gate)"
            )
    if target is IncidentState.CLOSED:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT state FROM domain.incident WHERE id = %s",
                (str(incident_id),),
            )
            inc_row = cur.fetchone()
            current_for_close = IncidentState(inc_row[0]) if inc_row is not None else None
            if current_for_close is IncidentState.POSTMORTEM:
                cur.execute(
                    """
                    SELECT status FROM domain.postmortem
                    WHERE incident_id = %s
                    """,
                    (str(incident_id),),
                )
                pm = cur.fetchone()
                if pm is None or str(pm[0]) != "FINAL":
                    raise PostmortemFinalRequiredError(
                        "CLOSED requires a FINAL postmortem (RESOLVED→POSTMORTEM→FINAL→CLOSED)"
                    )
    uow = UnitOfWork(conn, requires_outbox=True)
    result = apply_transition(
        conn,
        incident_id=incident_id,
        expected_revision=expected_revision,
        to_state=target,
    )
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.timeline_event (
                incident_id, event_type, summary, actor, payload
            ) VALUES (
                %s, 'STATE_TRANSITION', %s, %s, %s::jsonb
            )
            """,
            (
                str(incident_id),
                f"{result.from_state} → {result.to_state}",
                actor,
                json.dumps(
                    {
                        "from": result.from_state.value,
                        "to": result.to_state.value,
                        "previous_revision": result.previous_revision,
                        "new_revision": result.new_revision,
                    }
                ),
            ),
        )
    uow.enqueue_outbox(
        aggregate_type="incident",
        aggregate_id=str(incident_id),
        event_type="incident.transitioned",
        payload={
            "from": result.from_state.value,
            "to": result.to_state.value,
            "revision": result.new_revision,
            "actor": actor,
        },
    )
    if commit:
        uow.commit()
    return result


def _latest_validation_health(conn: Connection, *, incident_id: UUID) -> dict[str, Any] | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT outcome, criteria, observations, decided_at
            FROM domain.validation_result
            WHERE incident_id = %s
            ORDER BY decided_at DESC
            LIMIT 1
            """,
            (str(incident_id),),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return {
        "outcome": str(row[0]),
        "criteria": dict(row[1] or {}),
        "observations": dict(row[2] or {}),
        "decided_at": row[3].isoformat() if row[3] is not None else None,
    }


def manual_resolve_incident_command(
    conn: Connection,
    *,
    incident_id: UUID,
    expected_revision: int,
    reason: str,
    actor: str,
    commit: bool = True,
) -> TransitionResult:
    """Contextual human resolve: RECOVERED → RESOLVED with reason + audit (M7).

    Not a generic bypass — refused unless current state is RECOVERED and reason
    is non-empty. Automated validation path remains the default to RESOLVED.
    """
    from incidentpilot_shared.audit import append_audit_event

    note = reason.strip()
    if not note:
        raise ManualResolveNotAllowed("manual resolve requires a non-empty reason")

    with conn.cursor() as cur:
        cur.execute(
            "SELECT state FROM domain.incident WHERE id = %s",
            (str(incident_id),),
        )
        row = cur.fetchone()
    if row is None:
        raise LookupError(f"incident not found: {incident_id}")
    state = str(row[0])
    if state != IncidentState.RECOVERED.value:
        raise ManualResolveNotAllowed(f"manual resolve requires RECOVERED (current {state})")

    health = _latest_validation_health(conn, incident_id=incident_id)
    result = transition_incident_command(
        conn,
        incident_id=incident_id,
        expected_revision=expected_revision,
        to_state=IncidentState.RESOLVED,
        actor=actor,
        commit=False,
    )
    append_audit_event(
        conn,
        action="incident.manual_resolve",
        actor=actor,
        resource_type="incident",
        resource_id=str(incident_id),
        incident_id=incident_id,
        outcome="success",
        details={
            "reason": note,
            "from_state": result.from_state.value,
            "to_state": result.to_state.value,
            "previous_revision": result.previous_revision,
            "new_revision": result.new_revision,
            "health": health,
            "path": "contextual_manual",
        },
    )
    # N18: same RESOLVED → evaluator hook as J8 automated path.
    from incidentpilot_shared.eval_pin_hook import request_operational_evaluation_hook

    request_operational_evaluation_hook(conn, incident_id=incident_id, commit=False)
    if commit:
        conn.commit()
    return result


def upsert_alert_command(
    conn: Connection,
    *,
    fingerprint: str,
    source: str,
    status: str,
    labels: dict[str, Any] | None = None,
    annotations: dict[str, Any] | None = None,
    raw_payload: dict[str, Any] | None = None,
    starts_at: datetime | None = None,
    ends_at: datetime | None = None,
    commit: bool = True,
) -> UpsertAlertResult:
    """Insert or update ``domain.alert`` by IncidentPilot fingerprint (F2).

    On conflict, update status / labels / annotations / timestamps /
    raw_payload; keep first ``received_at``, ``id``, and ``incident_id``.
    Call ``correlate_alert_command`` to attach an incident (F4).
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.alert (
                fingerprint, source, status, labels, annotations,
                raw_payload, starts_at, ends_at
            ) VALUES (
                %s, %s, %s, %s::jsonb, %s::jsonb,
                %s::jsonb, %s, %s
            )
            ON CONFLICT (fingerprint) DO UPDATE SET
                status = EXCLUDED.status,
                labels = EXCLUDED.labels,
                annotations = EXCLUDED.annotations,
                raw_payload = EXCLUDED.raw_payload,
                starts_at = COALESCE(EXCLUDED.starts_at, domain.alert.starts_at),
                ends_at = EXCLUDED.ends_at
            RETURNING id, (xmax = 0) AS inserted
            """,
            (
                fingerprint,
                source,
                status,
                json.dumps(labels or {}),
                json.dumps(annotations or {}),
                json.dumps(raw_payload or {}),
                starts_at,
                ends_at,
            ),
        )
        row = cur.fetchone()
        assert row is not None
        alert_id = UUID(str(row[0]))
        inserted = bool(row[1])
    if commit:
        conn.commit()
    return UpsertAlertResult(
        alert_id=alert_id,
        fingerprint=fingerprint,
        inserted=inserted,
    )


def create_incident_command(
    conn: Connection,
    *,
    title: str,
    severity: str | None = None,
    summary: str | None = None,
    service_key: str | None = None,
    environment: str = "local",
    actor: str = "system",
    commit: bool = True,
) -> CreateIncidentResult:
    """Create a DETECTED incident (shared by HTTP create + alert correlation)."""
    incident_id = uuid4()
    public_id = f"INC-{incident_id.hex[:8].upper()}"
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.incident (
                id, public_id, state, title, severity, summary, incident_revision
            ) VALUES (%s, %s, 'DETECTED', %s, %s, %s, 1)
            """,
            (str(incident_id), public_id, title, severity, summary),
        )
        cur.execute(
            """
            INSERT INTO domain.audit_event (
                incident_id, action, actor, resource_type, resource_id, details
            ) VALUES (
                %s, 'incident.create', %s, 'incident', %s, %s::jsonb
            )
            """,
            (
                str(incident_id),
                actor,
                str(incident_id),
                json.dumps({"title": title, "source": "command"}),
            ),
        )
    if service_key and service_key.strip():
        service_id = _ensure_service_id(conn, service_key=service_key, environment=environment)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO domain.incident_service (
                    incident_id, service_id, involvement
                ) VALUES (%s, %s, 'affected')
                ON CONFLICT DO NOTHING
                """,
                (str(incident_id), str(service_id)),
            )
    from incidentpilot_shared.timeline import append_timeline_event

    append_timeline_event(
        conn,
        incident_id=incident_id,
        event_type="INCIDENT_CREATED",
        summary=f"incident {public_id} created (DETECTED)",
        actor=actor,
        payload={"public_id": public_id, "title": title, "state": "DETECTED"},
    )
    if commit:
        conn.commit()
    return CreateIncidentResult(incident_id=incident_id, public_id=public_id)


def create_postmortem_draft_command(
    conn: Connection,
    *,
    incident_id: UUID,
    claims: list[dict[str, Any]] | None = None,
    title: str | None = None,
    body_markdown: str | None = None,
    author: str = "system",
    commit: bool = True,
) -> CreatePostmortemDraftResult:
    """Create or refresh a DRAFT postmortem after RESOLVED (L4).

    Claims must cite Evidence / Timeline / Action / ValidationResult on this
    incident. Uncited or unknown citations raise ``UnsupportedClaimError``.
    When ``claims`` is omitted, a deterministic draft is generated from SoR.
    """
    from incidentpilot_shared.postmortem import (
        UnsupportedClaimError,
        build_draft_claims_from_incident,
        claims_to_json,
        parse_claim_dict,
        render_draft_markdown,
        validate_postmortem_claims,
    )

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT public_id, title, state
            FROM domain.incident
            WHERE id = %s
            """,
            (str(incident_id),),
        )
        row = cur.fetchone()
        if row is None:
            raise LookupError(f"incident {incident_id} not found")
        public_id, incident_title, state = str(row[0]), str(row[1]), str(row[2])
        if state != IncidentState.RESOLVED.value:
            raise PostmortemNotReadyError(f"postmortem draft requires RESOLVED (got {state})")
        cur.execute(
            """
            SELECT id, status FROM domain.postmortem
            WHERE incident_id = %s
            """,
            (str(incident_id),),
        )
        existing = cur.fetchone()
        if existing is not None and str(existing[1]) == "FINAL":
            raise PostmortemFinalImmutableError(
                f"postmortem for {incident_id} is FINAL and immutable"
            )

    if claims is None:
        parsed = build_draft_claims_from_incident(conn, incident_id=incident_id)
        if not parsed:
            raise UnsupportedClaimError(
                "cannot generate draft: no Evidence/Timeline/Action/ValidationResult "
                f"on incident {incident_id}"
            )
    else:
        parsed = [parse_claim_dict(c) for c in claims]

    cited_evidence = validate_postmortem_claims(conn, incident_id=incident_id, claims=parsed)
    draft_title = (title or f"Postmortem draft — {public_id}").strip()
    body = body_markdown or render_draft_markdown(
        public_id=public_id,
        title=incident_title,
        claims=parsed,
    )
    provenance = {
        "writer": author,
        "source": "postmortem_draft",
        "layer": "DETERMINISTIC_DERIVED",
        "claims": claims_to_json(parsed),
        "quality_rule_id": "postmortem_citations.v1",
    }
    postmortem_id = uuid4()
    inserted = True
    with conn.cursor() as cur:
        if existing is not None:
            postmortem_id = UUID(str(existing[0]))
            inserted = False
            cur.execute(
                """
                UPDATE domain.postmortem
                SET title = %s,
                    body_markdown = %s,
                    cited_evidence_ids = %s::uuid[],
                    author = %s,
                    provenance = %s::jsonb,
                    status = 'DRAFT',
                    updated_at = now()
                WHERE id = %s AND status = 'DRAFT'
                """,
                (
                    draft_title,
                    body,
                    [str(u) for u in cited_evidence],
                    author,
                    json.dumps(provenance),
                    str(postmortem_id),
                ),
            )
        else:
            cur.execute(
                """
                INSERT INTO domain.postmortem (
                    id, incident_id, status, title, body_markdown,
                    corrective_actions, cited_evidence_ids, author, provenance
                ) VALUES (
                    %s, %s, 'DRAFT', %s, %s,
                    '[]'::jsonb, %s::uuid[], %s, %s::jsonb
                )
                """,
                (
                    str(postmortem_id),
                    str(incident_id),
                    draft_title,
                    body,
                    [str(u) for u in cited_evidence],
                    author,
                    json.dumps(provenance),
                ),
            )
    if commit:
        conn.commit()
    return CreatePostmortemDraftResult(
        postmortem_id=postmortem_id,
        incident_id=incident_id,
        status="DRAFT",
        title=draft_title,
        claim_count=len(parsed),
        cited_evidence_ids=cited_evidence,
        inserted=inserted,
    )


def _normalize_corrective_actions(
    corrective_actions: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None,
) -> list[dict[str, Any]]:
    if not corrective_actions:
        raise PostmortemCorrectiveActionsError(
            "FINAL postmortem requires non-empty corrective_actions[]"
        )
    normalized: list[dict[str, Any]] = []
    for i, raw in enumerate(corrective_actions):
        if not isinstance(raw, dict):
            raise PostmortemCorrectiveActionsError(f"corrective_actions[{i}] must be an object")
        title = str(raw.get("title") or "").strip()
        if not title:
            raise PostmortemCorrectiveActionsError(f"corrective_actions[{i}].title is required")
        item: dict[str, Any] = {"title": title}
        owner = raw.get("owner")
        if owner is not None and str(owner).strip():
            item["owner"] = str(owner).strip()
        for key, value in raw.items():
            if key in {"title", "owner"}:
                continue
            item[key] = value
        normalized.append(item)
    return normalized


def finalize_postmortem_command(
    conn: Connection,
    *,
    incident_id: UUID,
    corrective_actions: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None,
    actor: str = "system",
    commit: bool = True,
) -> FinalizePostmortemResult:
    """DRAFT → FINAL with corrective_actions[]; enter POSTMORTEM if RESOLVED (L5).

    CLOSED remains a separate transition and is gated on FINAL status.
    """
    actions = _normalize_corrective_actions(corrective_actions)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT state, incident_revision FROM domain.incident
            WHERE id = %s
            """,
            (str(incident_id),),
        )
        inc = cur.fetchone()
        if inc is None:
            raise LookupError(f"incident {incident_id} not found")
        state = str(inc[0])
        revision = int(inc[1])
        if state not in {
            IncidentState.RESOLVED.value,
            IncidentState.POSTMORTEM.value,
        }:
            raise PostmortemNotReadyError(f"finalize requires RESOLVED or POSTMORTEM (got {state})")
        cur.execute(
            """
            SELECT id, status FROM domain.postmortem
            WHERE incident_id = %s
            """,
            (str(incident_id),),
        )
        pm = cur.fetchone()
        if pm is None:
            raise LookupError(f"postmortem draft not found for incident {incident_id}")
        postmortem_id = UUID(str(pm[0]))
        if str(pm[1]) == "FINAL":
            raise PostmortemFinalImmutableError(f"postmortem for {incident_id} is already FINAL")
        if str(pm[1]) != "DRAFT":
            raise PostmortemNotReadyError(f"postmortem status is {pm[1]}, expected DRAFT")
        cur.execute(
            """
            UPDATE domain.postmortem
            SET status = 'FINAL',
                corrective_actions = %s::jsonb,
                author = COALESCE(author, %s),
                provenance = provenance || %s::jsonb
            WHERE id = %s AND status = 'DRAFT'
            """,
            (
                json.dumps(actions),
                actor,
                json.dumps(
                    {
                        "finalized_by": actor,
                        "source": "postmortem_finalize",
                    }
                ),
                str(postmortem_id),
            ),
        )
        if cur.rowcount != 1:
            raise PostmortemFinalImmutableError(f"failed to finalize postmortem for {incident_id}")

    incident_state = state
    incident_revision = revision
    if state == IncidentState.RESOLVED.value:
        transitioned = transition_incident_command(
            conn,
            incident_id=incident_id,
            expected_revision=revision,
            to_state=IncidentState.POSTMORTEM,
            actor=actor,
            commit=False,
        )
        incident_state = (
            transitioned.to_state.value
            if hasattr(transitioned.to_state, "value")
            else str(transitioned.to_state)
        )
        incident_revision = transitioned.new_revision

    if commit:
        conn.commit()
    return FinalizePostmortemResult(
        postmortem_id=postmortem_id,
        incident_id=incident_id,
        status="FINAL",
        corrective_actions=tuple(actions),
        incident_state=incident_state,
        incident_revision=incident_revision,
    )


def export_postmortem_package_command(
    conn: Connection,
    *,
    incident_id: UUID,
    blob_store: object | None = None,
    actor: str = "system",
    commit: bool = True,
) -> ExportPostmortemResult:
    """Build FINAL postmortem export package and best-effort S3 archive (L6).

    Package always includes timeline, Evidence refs, and postmortem body.
    ``blob_store`` may be injected for tests; otherwise resolves the L6 bucket.
    """
    from incidentpilot_shared.postmortem_export import (
        build_postmortem_export_package,
        upload_postmortem_export,
    )

    package = build_postmortem_export_package(conn, incident_id=incident_id)
    public_id = str(package["incident"]["public_id"])
    postmortem_id = UUID(str(package["postmortem"]["id"]))

    store = blob_store
    if store is None:
        try:
            from incidentpilot_adapters.blob import resolve_postmortem_export_blob_store

            store = resolve_postmortem_export_blob_store()
        except Exception:  # noqa: BLE001
            store = None

    upload = upload_postmortem_export(
        store,  # type: ignore[arg-type]
        incident_id=incident_id,
        public_id=public_id,
        package=package,
    )
    # FINAL rows are immutable — do not UPDATE postmortem; S3 + response carry uri.
    package = {
        **package,
        "export_uri": upload.export_uri,
        "blob_status": upload.blob_status,
        "exported_by": actor,
    }
    if commit:
        conn.commit()
    return ExportPostmortemResult(
        incident_id=incident_id,
        postmortem_id=postmortem_id,
        public_id=public_id,
        export_uri=upload.export_uri,
        blob_status=upload.blob_status,
        package=package,
    )


def attach_alert_command(
    conn: Connection,
    *,
    alert_id: UUID,
    incident_id: UUID,
    commit: bool = True,
) -> None:
    """Link an alert to an incident (idempotent if already attached)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE domain.alert
            SET incident_id = %s
            WHERE id = %s
              AND (incident_id IS NULL OR incident_id = %s)
            """,
            (str(incident_id), str(alert_id), str(incident_id)),
        )
    if commit:
        conn.commit()


def _find_open_incident_for_fingerprint(conn: Connection, fingerprint: str) -> UUID | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT a.incident_id
            FROM domain.alert a
            JOIN domain.incident i ON i.id = a.incident_id
            WHERE a.fingerprint = %s
              AND a.incident_id IS NOT NULL
              AND i.state <> ALL(%s)
            LIMIT 1
            """,
            (fingerprint, list(_TERMINAL_INCIDENT_STATES)),
        )
        row = cur.fetchone()
    return UUID(str(row[0])) if row and row[0] else None


def _find_open_incident_for_service(
    conn: Connection,
    *,
    service_key: str,
    window_minutes: int,
) -> UUID | None:
    """Match open incident via recent alert with same labels.service (no topology)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT a.incident_id
            FROM domain.alert a
            JOIN domain.incident i ON i.id = a.incident_id
            WHERE a.incident_id IS NOT NULL
              AND i.state <> ALL(%s)
              AND a.labels->>'service' = %s
              AND a.received_at >= now() - (%s * interval '1 minute')
            ORDER BY a.received_at DESC
            LIMIT 1
            """,
            (list(_TERMINAL_INCIDENT_STATES), service_key, window_minutes),
        )
        row = cur.fetchone()
    return UUID(str(row[0])) if row and row[0] else None


def correlate_alert_command(
    conn: Connection,
    *,
    alert_id: UUID,
    fingerprint: str,
    labels: dict[str, Any] | None = None,
    annotations: dict[str, Any] | None = None,
    window_minutes: int = CORRELATION_WINDOW_MINUTES,
    actor: str = "system",
    commit: bool = True,
) -> CorrelateAlertResult:
    """Attach alert to an open incident by fingerprint/time/service, or create one.

    Topology/change data is intentionally unused — correlation must work without it.

    Concurrent ingest (same fingerprint or same ``labels.service``) is serialized
    with transaction-scoped advisory locks so two workers cannot each create an
    incident for the same storm/service (alert-storm #321 found this race).
    """
    labels = labels or {}
    annotations = annotations or {}
    service_key = str(labels.get("service") or "").strip() or None

    with conn.cursor() as cur:
        cur.execute(
            "SELECT incident_id FROM domain.alert WHERE id = %s",
            (str(alert_id),),
        )
        row = cur.fetchone()
        if row is None:
            raise LookupError(f"alert {alert_id} not found")
        if row[0] is not None:
            return CorrelateAlertResult(
                alert_id=alert_id,
                incident_id=UUID(str(row[0])),
                created_incident=False,
                matched_by="existing",
            )
        # Serialize correlators for this fingerprint (and service, if present).
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))",
            (f"alert-corr-fp:{fingerprint}",),
        )
        if service_key:
            cur.execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s))",
                (f"alert-corr-svc:{service_key}",),
            )
        # Re-read after lock — another worker may have attached already.
        cur.execute(
            "SELECT incident_id FROM domain.alert WHERE id = %s",
            (str(alert_id),),
        )
        row = cur.fetchone()
        if row is not None and row[0] is not None:
            return CorrelateAlertResult(
                alert_id=alert_id,
                incident_id=UUID(str(row[0])),
                created_incident=False,
                matched_by="existing",
            )

    matched = _find_open_incident_for_fingerprint(conn, fingerprint)
    matched_by = "fingerprint"
    if matched is None and service_key:
        matched = _find_open_incident_for_service(
            conn, service_key=service_key, window_minutes=window_minutes
        )
        matched_by = "service"

    if matched is not None:
        attach_alert_command(conn, alert_id=alert_id, incident_id=matched, commit=False)
        if commit:
            conn.commit()
        return CorrelateAlertResult(
            alert_id=alert_id,
            incident_id=matched,
            created_incident=False,
            matched_by=matched_by,
        )

    alertname = str(labels.get("alertname") or "alert").strip()
    summary = str(annotations.get("summary") or "").strip() or None
    if service_key:
        title = summary or f"{alertname} on {service_key}"
    else:
        title = summary or alertname

    created = create_incident_command(
        conn,
        title=title,
        summary=summary,
        service_key=service_key,
        actor=actor,
        commit=False,
    )
    attach_alert_command(conn, alert_id=alert_id, incident_id=created.incident_id, commit=False)
    if commit:
        conn.commit()
    return CorrelateAlertResult(
        alert_id=alert_id,
        incident_id=created.incident_id,
        created_incident=True,
        matched_by="new",
    )
