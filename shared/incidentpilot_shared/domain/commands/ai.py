"""Shared domain command layer — ai commands.

Part of ``incidentpilot_shared.domain.commands`` (split by domain).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from incidentpilot_shared.domain.transitions import (
    IncidentState,
)

if TYPE_CHECKING:
    from psycopg import Connection

from incidentpilot_shared.domain.commands._helpers import _ensure_service_id
from incidentpilot_shared.domain.commands.evidence import (
    append_evidence_command,
    link_evidence_relation_command,
    resolve_incident_evidence_refs,
)
from incidentpilot_shared.domain.commands.incidents import (
    transition_incident_command,
)

_DIAGNOSE_ACTORS = frozenset({"system", "incident-workflow"})
_SEVERITY_ACTORS = frozenset({"system", "incident-workflow"})
_CONFIRM_ACTORS = frozenset({"system", "incident-workflow"})
_AI_INVOCATION_STATUSES = frozenset({"succeeded", "failed", "timeout", "cancelled"})


@dataclass(frozen=True, slots=True)
class RecordAiInvocationResult:
    invocation_id: UUID
    incident_id: UUID | None
    status: str
    artifact_uri: str | None = None
    input_evidence_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ProposeHypothesisResult:
    hypothesis_id: UUID
    incident_id: UUID
    status: str
    proposed_by: str
    heuristic_score: float | None
    cited_evidence_ids: tuple[UUID, ...]
    rank: int | None


@dataclass(frozen=True, slots=True)
class RankHypothesesResult:
    incident_id: UUID
    ranked: tuple[ProposeHypothesisResult, ...]


@dataclass(frozen=True, slots=True)
class DiagnoseIncidentResult:
    incident_id: UUID
    hypothesis_id: UUID
    leading_at: datetime
    from_state: str
    to_state: str
    previous_revision: int
    new_revision: int


@dataclass(frozen=True, slots=True)
class CreateRunbookResult:
    runbook_id: UUID
    key: str


@dataclass(frozen=True, slots=True)
class CreateRunbookVersionResult:
    runbook_version_id: UUID
    runbook_id: UUID
    version: int
    status: str
    allowed_action_types: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PinRunbookResult:
    incident_id: UUID
    runbook_version_id: UUID
    evidence_id: UUID
    evidence_key: str
    allowed_action_types: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class UpdateIncidentSeverityResult:
    incident_id: UUID
    previous_severity: str | None
    severity: str
    changed: bool
    explanation: str
    quality_rule_id: str
    inputs: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ConfirmHypothesisResult:
    incident_id: UUID
    hypothesis_id: UUID
    status: str
    hypothesis_class: str | None
    caused_by_written: bool
    reason: str
    quality_rule_id: str
    inputs: dict[str, Any]


class DiagnoseActorDenied(PermissionError):
    """Raised when a non-SYSTEM actor attempts the LEADING + DIAGNOSED gate."""


class SeverityActorDenied(PermissionError):
    """Raised when a non-SYSTEM actor attempts to set incident severity."""


class ConfirmActorDenied(PermissionError):
    """Raised when a non-SYSTEM actor attempts hypothesis CONFIRM (H10)."""


class ConfirmationRulesNotMet(ValueError):
    """Raised when class confirmation rules reject CONFIRM."""


def record_ai_invocation_command(
    conn: Connection,
    *,
    purpose: str,
    provider: str,
    model: str,
    status: str = "succeeded",
    incident_id: UUID | str | None = None,
    prompt_hash: str | None = None,
    response_hash: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    latency_ms: int | None = None,
    error_summary: str | None = None,
    prompt_version: str | None = None,
    input_evidence_ids: list[str] | tuple[str, ...] | None = None,
    request_metadata: dict[str, Any] | None = None,
    response_metadata: dict[str, Any] | None = None,
    artifact_uri: str | None = None,
    invocation_id: UUID | None = None,
    commit: bool = True,
) -> RecordAiInvocationResult:
    """Insert ``domain.ai_invocation`` provenance (H2) + optional S3 artifact (L3).

    Required AC fields: model, prompt_version + input evidence ids (in
    ``request_metadata``), status, timestamps (``created_at`` default), incident link.
    L3 sets ``artifact_uri`` when the prompt/tool package was uploaded.
    Pass ``invocation_id`` when the S3 object key must match the row id.
    """
    if status not in _AI_INVOCATION_STATUSES:
        raise ValueError(f"unsupported ai_invocation status: {status!r}")
    meta = dict(request_metadata or {})
    if prompt_version is not None:
        meta.setdefault("prompt_version", prompt_version)
    evidence_tuple: tuple[str, ...] = ()
    if input_evidence_ids is not None:
        evidence_tuple = tuple(str(x) for x in input_evidence_ids)
        meta.setdefault("input_evidence_ids", list(evidence_tuple))
    inv_id = invocation_id or uuid4()
    iid = str(incident_id) if incident_id is not None else None
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.ai_invocation (
                id, incident_id, purpose, provider, model,
                prompt_hash, response_hash, input_tokens, output_tokens, latency_ms,
                status, error_summary, artifact_uri,
                request_metadata, response_metadata
            ) VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s,
                %s::jsonb, %s::jsonb
            )
            RETURNING id
            """,
            (
                str(inv_id),
                iid,
                purpose,
                provider,
                model,
                prompt_hash,
                response_hash,
                input_tokens,
                output_tokens,
                latency_ms,
                status,
                error_summary,
                artifact_uri,
                json.dumps(meta),
                json.dumps(response_metadata or {}),
            ),
        )
        row = cur.fetchone()
        assert row is not None
    if commit:
        conn.commit()
    return RecordAiInvocationResult(
        invocation_id=UUID(str(row[0])),
        incident_id=UUID(iid) if iid else None,
        status=status,
        artifact_uri=artifact_uri,
        input_evidence_ids=evidence_tuple,
    )


def propose_hypothesis_command(
    conn: Connection,
    *,
    incident_id: UUID,
    statement: str,
    cited_evidence_ids: list[str] | tuple[str, ...],
    rationale: str | None = None,
    hypothesis_class: str | None = None,
    heuristic_score: float | None = None,
    proposed_by: str = "AI",
    ai_invocation_id: UUID | str | None = None,
    rank: int | None = None,
    commit: bool = True,
) -> ProposeHypothesisResult:
    """SYSTEM write of a PROPOSED hypothesis (H4).

    AI may propose via tools/LLM; only this command inserts ``domain.hypothesis``.
    ``heuristic_score`` is stored in the ``confidence`` column but labeled
    ``score_kind=heuristic`` in provenance — not a calibrated probability.
    Multiple PROPOSED rows per incident are allowed (OPEN ≡ PROPOSED).
    Does not CONFIRM or set LEADING / CAUSED_BY.
    """
    text = statement.strip()
    if not text:
        raise ValueError("hypothesis statement is required")
    if heuristic_score is not None and not (0.0 <= float(heuristic_score) <= 1.0):
        raise ValueError("heuristic_score must be in [0, 1]")

    cited_uuids = resolve_incident_evidence_refs(
        conn, incident_id=incident_id, refs=cited_evidence_ids
    )
    hypothesis_id = uuid4()
    provenance: dict[str, Any] = {
        "writer": "system",
        "proposed_by": proposed_by,
        "score_kind": "heuristic",
        "source": "hypothesis_propose",
    }
    if ai_invocation_id is not None:
        provenance["ai_invocation_id"] = str(ai_invocation_id)
    if heuristic_score is not None:
        provenance["heuristic_score"] = float(heuristic_score)

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.hypothesis (
                id, incident_id, status, statement, rationale, hypothesis_class,
                confidence, rank, proposed_by, provenance, cited_evidence_ids
            ) VALUES (
                %s, %s, 'PROPOSED', %s, %s, %s,
                %s, %s, %s, %s::jsonb, %s::uuid[]
            )
            RETURNING id, status, rank, confidence
            """,
            (
                str(hypothesis_id),
                str(incident_id),
                text,
                rationale,
                hypothesis_class,
                float(heuristic_score) if heuristic_score is not None else None,
                rank,
                proposed_by,
                json.dumps(provenance),
                [str(u) for u in cited_uuids],
            ),
        )
        row = cur.fetchone()
        assert row is not None
    if commit:
        conn.commit()
    return ProposeHypothesisResult(
        hypothesis_id=UUID(str(row[0])),
        incident_id=incident_id,
        status=str(row[1]),
        proposed_by=proposed_by,
        heuristic_score=float(row[3]) if row[3] is not None else None,
        cited_evidence_ids=tuple(cited_uuids),
        rank=int(row[2]) if row[2] is not None else None,
    )


def rank_hypotheses_command(
    conn: Connection,
    *,
    incident_id: UUID,
    rankings: list[tuple[UUID, float]] | list[dict[str, Any]],
    commit: bool = True,
) -> RankHypothesesResult:
    """Assign heuristic ranks (1 = best) to PROPOSED hypotheses (H4).

    Does not set LEADING / CONFIRMED. Scores remain labeled heuristic.
    """
    normalized: list[tuple[UUID, float]] = []
    for item in rankings:
        if isinstance(item, dict):
            hid = UUID(str(item["hypothesis_id"]))
            score = float(item["heuristic_score"])
        else:
            hid, score = item
            hid = UUID(str(hid))
            score = float(score)
        if not (0.0 <= score <= 1.0):
            raise ValueError("heuristic_score must be in [0, 1]")
        normalized.append((hid, score))

    # Stable: higher score first → rank 1..N
    ordered = sorted(normalized, key=lambda pair: (-pair[1], str(pair[0])))
    results: list[ProposeHypothesisResult] = []
    with conn.cursor() as cur:
        for rank_i, (hid, score) in enumerate(ordered, start=1):
            cur.execute(
                """
                UPDATE domain.hypothesis
                SET rank = %s,
                    confidence = %s,
                    provenance = provenance || %s::jsonb,
                    updated_at = now()
                WHERE id = %s
                  AND incident_id = %s
                  AND status = 'PROPOSED'
                RETURNING id, status, rank, confidence, proposed_by, cited_evidence_ids
                """,
                (
                    rank_i,
                    score,
                    json.dumps(
                        {
                            "score_kind": "heuristic",
                            "heuristic_score": score,
                            "source": "hypothesis_rank",
                            "writer": "system",
                        }
                    ),
                    str(hid),
                    str(incident_id),
                ),
            )
            row = cur.fetchone()
            if row is None:
                raise ValueError(
                    f"hypothesis {hid} not found as PROPOSED on incident {incident_id}"
                )
            cited_raw = row[5] or []
            cited = tuple(UUID(str(x)) for x in cited_raw)
            results.append(
                ProposeHypothesisResult(
                    hypothesis_id=UUID(str(row[0])),
                    incident_id=incident_id,
                    status=str(row[1]),
                    proposed_by=str(row[4]),
                    heuristic_score=float(row[3]) if row[3] is not None else None,
                    cited_evidence_ids=cited,
                    rank=int(row[2]) if row[2] is not None else None,
                )
            )
    if commit:
        conn.commit()
    return RankHypothesesResult(incident_id=incident_id, ranked=tuple(results))


def diagnose_incident_command(
    conn: Connection,
    *,
    incident_id: UUID,
    hypothesis_id: UUID,
    expected_revision: int,
    actor: str = "system",
    commit: bool = True,
) -> DiagnoseIncidentResult:
    """SYSTEM gate: mark hypothesis LEADING and transition to DIAGNOSED (H5).

    AI sandbox / non-SYSTEM actors are denied. Generic
    ``transition_incident_command(..., DIAGNOSED)`` is also denied unless it
    passes ``via_diagnose_gate=True`` (only this command sets that).
    """
    if actor not in _DIAGNOSE_ACTORS or actor.startswith("ai_"):
        raise DiagnoseActorDenied(
            f"actor {actor!r} cannot apply LEADING + DIAGNOSED (SYSTEM gate only)"
        )

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT status, cardinality(cited_evidence_ids)
            FROM domain.hypothesis
            WHERE id = %s AND incident_id = %s
            """,
            (str(hypothesis_id), str(incident_id)),
        )
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"hypothesis {hypothesis_id} not found on incident {incident_id}")
        status, cite_count = str(row[0]), int(row[1] or 0)
        if status != "PROPOSED":
            raise ValueError(
                f"hypothesis {hypothesis_id} status must be PROPOSED to become LEADING "
                f"(got {status})"
            )
        if cite_count < 1:
            raise ValueError("LEADING hypothesis requires at least one evidence citation")

        # Demote any prior LEADING (rare re-diagnose) for audit clarity.
        cur.execute(
            """
            UPDATE domain.hypothesis
            SET status = 'SUPERSEDED',
                updated_at = now(),
                provenance = provenance || %s::jsonb
            WHERE incident_id = %s
              AND status = 'LEADING'
            """,
            (
                json.dumps({"writer": "system", "source": "hypothesis_leading_supersede"}),
                str(incident_id),
            ),
        )
        cur.execute(
            """
            UPDATE domain.hypothesis
            SET status = 'LEADING',
                leading_at = now(),
                updated_at = now(),
                provenance = provenance || %s::jsonb
            WHERE id = %s
              AND incident_id = %s
            RETURNING leading_at
            """,
            (
                json.dumps(
                    {
                        "writer": "system",
                        "source": "hypothesis_leading",
                        "score_kind": "heuristic",
                    }
                ),
                str(hypothesis_id),
                str(incident_id),
            ),
        )
        leading_row = cur.fetchone()
        assert leading_row is not None
        leading_at = leading_row[0]
        cur.execute(
            """
            INSERT INTO domain.timeline_event (
                incident_id, event_type, summary, actor, payload
            ) VALUES (
                %s, 'HYPOTHESIS_LEADING', %s, %s, %s::jsonb
            )
            """,
            (
                str(incident_id),
                f"hypothesis {hypothesis_id} designated LEADING",
                actor,
                json.dumps({"hypothesis_id": str(hypothesis_id)}),
            ),
        )

    transition = transition_incident_command(
        conn,
        incident_id=incident_id,
        expected_revision=expected_revision,
        to_state=IncidentState.DIAGNOSED,
        actor=actor,
        commit=False,
        via_diagnose_gate=True,
    )
    if commit:
        conn.commit()
    return DiagnoseIncidentResult(
        incident_id=incident_id,
        hypothesis_id=hypothesis_id,
        leading_at=leading_at,
        from_state=transition.from_state.value,
        to_state=transition.to_state.value,
        previous_revision=transition.previous_revision,
        new_revision=transition.new_revision,
    )


def create_runbook_command(
    conn: Connection,
    *,
    key: str,
    title: str,
    hypothesis_class: str | None = None,
    description: str | None = None,
    service_key: str | None = None,
    environment: str = "local",
    commit: bool = True,
) -> CreateRunbookResult:
    """Create a logical runbook (H6)."""
    rb_key = key.strip()
    if not rb_key:
        raise ValueError("runbook key is required")
    title_s = title.strip()
    if not title_s:
        raise ValueError("runbook title is required")
    service_id: UUID | None = None
    if service_key and service_key.strip():
        service_id = _ensure_service_id(
            conn, service_key=service_key.strip(), environment=environment
        )
    runbook_id = uuid4()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO domain.runbook (
                id, key, title, service_id, hypothesis_class, description
            ) VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id, key
            """,
            (
                str(runbook_id),
                rb_key,
                title_s,
                str(service_id) if service_id else None,
                hypothesis_class,
                description,
            ),
        )
        row = cur.fetchone()
        assert row is not None
    if commit:
        conn.commit()
    return CreateRunbookResult(runbook_id=UUID(str(row[0])), key=str(row[1]))


def create_runbook_version_command(
    conn: Connection,
    *,
    runbook_id: UUID,
    body_markdown: str,
    allowed_action_types: list[str] | tuple[str, ...],
    version: int | None = None,
    proposed_by: str = "system",
    commit: bool = True,
) -> CreateRunbookVersionResult:
    """Create a draft RunbookVersion. Authority is ``allowed_action_types`` only."""
    actions = tuple(str(a).strip() for a in allowed_action_types if str(a).strip())
    if not actions:
        raise ValueError("allowed_action_types must be non-empty (prose is not authority)")
    body = body_markdown if body_markdown is not None else ""
    with conn.cursor() as cur:
        if version is None:
            cur.execute(
                """
                SELECT COALESCE(MAX(version), 0) + 1
                FROM domain.runbook_version
                WHERE runbook_id = %s
                """,
                (str(runbook_id),),
            )
            ver_row = cur.fetchone()
            assert ver_row is not None
            next_version = int(ver_row[0])
        else:
            next_version = int(version)
        version_id = uuid4()
        cur.execute(
            """
            INSERT INTO domain.runbook_version (
                id, runbook_id, version, status, body_markdown,
                allowed_action_types, proposed_by
            ) VALUES (
                %s, %s, %s, 'draft', %s, %s::text[], %s
            )
            RETURNING id, version, status, allowed_action_types
            """,
            (
                str(version_id),
                str(runbook_id),
                next_version,
                body,
                list(actions),
                proposed_by,
            ),
        )
        row = cur.fetchone()
        assert row is not None
    if commit:
        conn.commit()
    allowed = tuple(str(x) for x in (row[3] or []))
    return CreateRunbookVersionResult(
        runbook_version_id=UUID(str(row[0])),
        runbook_id=runbook_id,
        version=int(row[1]),
        status=str(row[2]),
        allowed_action_types=allowed,
    )


def publish_runbook_version_command(
    conn: Connection,
    *,
    runbook_version_id: UUID,
    set_active: bool = True,
    commit: bool = True,
) -> CreateRunbookVersionResult:
    """Publish a draft version (immutable thereafter) and optionally set active."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT runbook_id, version, status, allowed_action_types
            FROM domain.runbook_version
            WHERE id = %s
            """,
            (str(runbook_version_id),),
        )
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"runbook_version not found: {runbook_version_id}")
        runbook_id = UUID(str(row[0]))
        version = int(row[1])
        status = str(row[2])
        allowed = tuple(str(x) for x in (row[3] or []))
        if status == "published":
            return CreateRunbookVersionResult(
                runbook_version_id=runbook_version_id,
                runbook_id=runbook_id,
                version=version,
                status=status,
                allowed_action_types=allowed,
            )
        if status != "draft":
            raise ValueError(f"cannot publish runbook_version in status {status}")
        cur.execute(
            """
            UPDATE domain.runbook_version
            SET status = 'published'
            WHERE id = %s
            RETURNING status, allowed_action_types
            """,
            (str(runbook_version_id),),
        )
        published = cur.fetchone()
        assert published is not None
        if set_active:
            cur.execute(
                """
                UPDATE domain.runbook
                SET active_version_id = %s, updated_at = now()
                WHERE id = %s
                """,
                (str(runbook_version_id), str(runbook_id)),
            )
    if commit:
        conn.commit()
    return CreateRunbookVersionResult(
        runbook_version_id=runbook_version_id,
        runbook_id=runbook_id,
        version=version,
        status=str(published[0]),
        allowed_action_types=tuple(str(x) for x in (published[1] or [])),
    )


def pin_runbook_version_command(
    conn: Connection,
    *,
    incident_id: UUID,
    runbook_version_id: UUID,
    actor: str = "system",
    commit: bool = True,
) -> PinRunbookResult:
    """Pin a published RunbookVersion on an incident and emit RUNBOOK_FACT (H6).

    Authority for later ProposeAction is ``allowed_action_types`` in the fact
    payload — never ``body_markdown``.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT rv.status, rv.version, rv.allowed_action_types, r.key, r.hypothesis_class
            FROM domain.runbook_version rv
            JOIN domain.runbook r ON r.id = rv.runbook_id
            WHERE rv.id = %s
            """,
            (str(runbook_version_id),),
        )
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"runbook_version not found: {runbook_version_id}")
        status = str(row[0])
        if status != "published":
            raise ValueError(f"only published versions can be pinned (got {status})")
        version = int(row[1])
        allowed = tuple(str(x) for x in (row[2] or []))
        runbook_key = str(row[3])
        hypothesis_class = str(row[4]) if row[4] is not None else None
        if not allowed:
            raise ValueError("pinned version has empty allowed_action_types")

        cur.execute(
            """
            UPDATE domain.incident
            SET pinned_runbook_version_id = %s
            WHERE id = %s
            RETURNING id
            """,
            (str(runbook_version_id), str(incident_id)),
        )
        if cur.fetchone() is None:
            raise ValueError(f"incident not found: {incident_id}")

        cur.execute(
            """
            INSERT INTO domain.timeline_event (
                incident_id, event_type, summary, actor, payload
            ) VALUES (
                %s, 'RUNBOOK_PINNED', %s, %s, %s::jsonb
            )
            """,
            (
                str(incident_id),
                f"pinned {runbook_key}@v{version}",
                actor,
                json.dumps(
                    {
                        "runbook_version_id": str(runbook_version_id),
                        "runbook_key": runbook_key,
                        "version": version,
                        "allowed_action_types": list(allowed),
                    }
                ),
            ),
        )

    fact = append_evidence_command(
        conn,
        incident_id=incident_id,
        kind="RUNBOOK_FACT",
        fingerprint=f"runbook_store:pin:{incident_id}:{runbook_version_id}",
        summary=f"Pinned runbook {runbook_key} v{version}",
        payload={
            "runbook_version_id": str(runbook_version_id),
            "runbook_key": runbook_key,
            "version": version,
            "allowed_action_types": list(allowed),
            "hypothesis_class": hypothesis_class,
            # Explicit: prose is not authority.
            "authority": "allowed_action_types",
        },
        provenance={"writer": "system", "source": "runbook_pin", "actor": actor},
        producer="runbook_store",
        commit=False,
    )
    if commit:
        conn.commit()
    return PinRunbookResult(
        incident_id=incident_id,
        runbook_version_id=runbook_version_id,
        evidence_id=fact.evidence_id,
        evidence_key=fact.evidence_key,
        allowed_action_types=allowed,
    )


def update_incident_severity_command(
    conn: Connection,
    *,
    incident_id: UUID,
    actor: str = "system",
    commit: bool = True,
) -> UpdateIncidentSeverityResult:
    """SYSTEM rules: set ``incident.severity`` from hint + impact/SLO/criticality (H8).

    AI sandbox / non-SYSTEM actors are denied. There is no AI tool to set severity.
    """
    if actor not in _SEVERITY_ACTORS or actor.startswith("ai_"):
        raise SeverityActorDenied(
            f"actor {actor!r} cannot set incident severity (SYSTEM rules only)"
        )

    from incidentpilot_shared.processors.severity import severity_from_signals

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT severity
            FROM domain.incident
            WHERE id = %s
            """,
            (str(incident_id),),
        )
        row = cur.fetchone()
        if row is None:
            raise LookupError(f"incident {incident_id} not found")
        previous = None if row[0] is None else str(row[0])

        # Hint: latest firing alert label, else current severity (create-time hint).
        cur.execute(
            """
            SELECT labels
            FROM domain.alert
            WHERE incident_id = %s
            ORDER BY received_at DESC
            LIMIT 1
            """,
            (str(incident_id),),
        )
        alert_row = cur.fetchone()
        hint = previous
        if alert_row is not None:
            raw_labels = alert_row[0]
            if isinstance(raw_labels, dict):
                labels = raw_labels
            else:
                labels = json.loads(raw_labels or "{}")
            if isinstance(labels, dict):
                for key in ("severity", "severity_hint", "sev"):
                    if labels.get(key):
                        hint = str(labels[key])
                        break

        cur.execute(
            """
            SELECT severity
            FROM domain.impact_snapshot
            WHERE incident_id = %s
            ORDER BY captured_at DESC
            LIMIT 1
            """,
            (str(incident_id),),
        )
        snap = cur.fetchone()
        impact_severity = None if snap is None or snap[0] is None else str(snap[0])

        cur.execute(
            """
            SELECT burn_rate, error_budget_remaining
            FROM domain.slo_burn
            WHERE incident_id = %s
            ORDER BY observed_at DESC
            LIMIT 1
            """,
            (str(incident_id),),
        )
        burn_row = cur.fetchone()
        burn_rate = (
            None if burn_row is None else (float(burn_row[0]) if burn_row[0] is not None else None)
        )
        budget = (
            None if burn_row is None else (float(burn_row[1]) if burn_row[1] is not None else None)
        )

        # Highest criticality among linked services (default MEDIUM).
        cur.execute(
            """
            SELECT COALESCE(MAX(
                CASE s.criticality
                    WHEN 'CRITICAL' THEN 3
                    WHEN 'HIGH' THEN 2
                    WHEN 'MEDIUM' THEN 1
                    WHEN 'LOW' THEN 0
                    ELSE 1
                END
            ), 1) AS crit_rank
            FROM domain.incident_service isv
            JOIN domain.service s ON s.id = isv.service_id
            WHERE isv.incident_id = %s
            """,
            (str(incident_id),),
        )
        crit_row = cur.fetchone()
        crit_rank = int(crit_row[0]) if crit_row is not None else 1
        criticality = {3: "CRITICAL", 2: "HIGH", 1: "MEDIUM", 0: "LOW"}[crit_rank]

    decision = severity_from_signals(
        severity_hint=hint,
        impact_severity=impact_severity,
        burn_rate=burn_rate,
        error_budget_remaining=budget,
        criticality=criticality,
    )
    changed = previous != decision.severity

    with conn.cursor() as cur:
        if changed:
            cur.execute(
                """
                UPDATE domain.incident
                SET severity = %s,
                    updated_at = now()
                WHERE id = %s
                """,
                (decision.severity, str(incident_id)),
            )
        cur.execute(
            """
            INSERT INTO domain.timeline_event (
                incident_id, event_type, summary, actor, payload
            ) VALUES (
                %s, 'SEVERITY_UPDATE', %s, %s, %s::jsonb
            )
            """,
            (
                str(incident_id),
                (
                    f"severity {previous} → {decision.severity}"
                    if changed
                    else f"severity unchanged ({decision.severity})"
                ),
                actor,
                json.dumps(
                    {
                        "previous": previous,
                        "severity": decision.severity,
                        "changed": changed,
                        "explanation": decision.explanation,
                        "quality_rule_id": decision.quality_rule_id,
                        "inputs": decision.inputs,
                    }
                ),
            ),
        )
        cur.execute(
            """
            INSERT INTO domain.audit_event (
                incident_id, action, actor, resource_type, resource_id, details
            ) VALUES (
                %s, 'incident.severity_update', %s, 'incident', %s, %s::jsonb
            )
            """,
            (
                str(incident_id),
                actor,
                str(incident_id),
                json.dumps(
                    {
                        "previous": previous,
                        "severity": decision.severity,
                        "changed": changed,
                        "quality_rule_id": decision.quality_rule_id,
                    }
                ),
            ),
        )
    if commit:
        conn.commit()
    return UpdateIncidentSeverityResult(
        incident_id=incident_id,
        previous_severity=previous,
        severity=decision.severity,
        changed=changed,
        explanation=decision.explanation,
        quality_rule_id=decision.quality_rule_id,
        inputs=decision.inputs,
    )


def confirm_hypothesis_command(
    conn: Connection,
    *,
    incident_id: UUID,
    hypothesis_id: UUID,
    actor: str = "system",
    commit: bool = True,
) -> ConfirmHypothesisResult:
    """SYSTEM confirmation rules → Hypothesis CONFIRMED (+ optional CAUSED_BY).

    Wired after ValidationResult RECOVERED (J8/H10). RECOVERED alone never
    confirms. AI / humans cannot CONFIRM or write CAUSED_BY directly.
    """
    if actor not in _CONFIRM_ACTORS or actor.startswith("ai_"):
        raise ConfirmActorDenied(f"actor {actor!r} cannot CONFIRM hypothesis (SYSTEM rules only)")

    from incidentpilot_shared.processors.confirmation import (
        ConfirmationSignals,
        evaluate_confirmation_rules,
    )

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT status, hypothesis_class, cited_evidence_ids
            FROM domain.hypothesis
            WHERE id = %s AND incident_id = %s
            """,
            (str(hypothesis_id), str(incident_id)),
        )
        hypo = cur.fetchone()
        if hypo is None:
            raise LookupError(f"hypothesis {hypothesis_id} not found on incident {incident_id}")
        status = str(hypo[0])
        hypo_class = str(hypo[1]) if hypo[1] is not None else None
        cited = list(hypo[2] or [])

        cur.execute(
            """
            SELECT 1
            FROM domain.validation_result
            WHERE incident_id = %s AND outcome = 'RECOVERED'
            ORDER BY decided_at DESC
            LIMIT 1
            """,
            (str(incident_id),),
        )
        recovered = cur.fetchone() is not None

        cur.execute(
            """
            SELECT kind, id
            FROM domain.evidence
            WHERE incident_id = %s AND kind IN ('CHANGE', 'ACTION_RESULT', 'METRIC')
            """,
            (str(incident_id),),
        )
        kind_rows = cur.fetchall()
        has_change = any(str(r[0]) == "CHANGE" for r in kind_rows)
        has_action = any(str(r[0]) == "ACTION_RESULT" for r in kind_rows)
        change_ids = [UUID(str(r[1])) for r in kind_rows if str(r[0]) == "CHANGE"]
        metric_ids = [UUID(str(r[1])) for r in kind_rows if str(r[0]) == "METRIC"]

    decision = evaluate_confirmation_rules(
        ConfirmationSignals(
            hypothesis_status=status,
            hypothesis_class=hypo_class,
            validation_recovered=recovered,
            has_change_evidence=has_change,
            has_action_result_evidence=has_action,
            cited_evidence_count=len(cited),
        )
    )
    if not decision.confirm:
        raise ConfirmationRulesNotMet(decision.reason)

    caused_by_written = False
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE domain.hypothesis
            SET status = 'CONFIRMED',
                updated_at = now(),
                provenance = provenance || %s::jsonb
            WHERE id = %s AND incident_id = %s
            """,
            (
                json.dumps(
                    {
                        "writer": "system",
                        "source": "hypothesis_confirm",
                        "quality_rule_id": decision.quality_rule_id,
                        "reason": decision.reason,
                        "inputs": decision.inputs,
                    }
                ),
                str(hypothesis_id),
                str(incident_id),
            ),
        )
        if decision.write_caused_by and change_ids:
            target = change_ids[0]
            source: UUID | None = next(
                (m for m in metric_ids if m != target),
                None,
            )
            if source is None:
                for raw in cited:
                    candidate = UUID(str(raw))
                    if candidate != target:
                        source = candidate
                        break
            if source is not None:
                # Symptom CAUSED_BY CHANGE (deploy) — SYSTEM confirmation only.
                link_evidence_relation_command(
                    conn,
                    from_evidence_id=source,
                    to_evidence_id=target,
                    relation_type="CAUSED_BY",
                    commit=False,
                    via_confirmation_gate=True,
                )
                caused_by_written = True

        cur.execute(
            """
            INSERT INTO domain.timeline_event (
                incident_id, event_type, summary, actor, payload
            ) VALUES (
                %s, 'HYPOTHESIS_CONFIRMED', %s, %s, %s::jsonb
            )
            """,
            (
                str(incident_id),
                f"hypothesis {hypothesis_id} CONFIRMED ({hypo_class or 'unclassified'})",
                actor,
                json.dumps(
                    {
                        "hypothesis_id": str(hypothesis_id),
                        "hypothesis_class": hypo_class,
                        "caused_by_written": caused_by_written,
                        "reason": decision.reason,
                        "quality_rule_id": decision.quality_rule_id,
                    }
                ),
            ),
        )
        cur.execute(
            """
            INSERT INTO domain.audit_event (
                incident_id, action, actor, resource_type, resource_id, details
            ) VALUES (
                %s, 'hypothesis.confirm', %s, 'hypothesis', %s, %s::jsonb
            )
            """,
            (
                str(incident_id),
                actor,
                str(hypothesis_id),
                json.dumps(
                    {
                        "caused_by_written": caused_by_written,
                        "reason": decision.reason,
                        "quality_rule_id": decision.quality_rule_id,
                    }
                ),
            ),
        )
    if commit:
        conn.commit()
    return ConfirmHypothesisResult(
        incident_id=incident_id,
        hypothesis_id=hypothesis_id,
        status="CONFIRMED",
        hypothesis_class=hypo_class,
        caused_by_written=caused_by_written,
        reason=decision.reason,
        quality_rule_id=decision.quality_rule_id,
        inputs=decision.inputs,
    )
