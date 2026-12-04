# ADR: Optional Kafka alert ingress & fan-out (Epic R / R1)

**Status:** Accepted for Epic R implementation order (R2–R6)  
**Date:** 2026-03-04  
**Decides:** Where Kafka may sit; topic contracts; failure modes  
**Does not decide:** Broker HA, schema registry product, CloudWatch HTTP

## Context

IncidentPilot already has:

- **Alertmanager HTTP webhook** → normalize → `correlate_alert_command` → Temporal start ([alert-webhooks.md](alert-webhooks.md))
- **Transactional outbox** for durable domain intents (Temporal signals, Slack notify) — explicitly **instead of Kafka** for that job ([outbox.md](outbox.md))
- **Temporal task queues** for workflow work ([temporal-queues.md](temporal-queues.md))

Product overview keeps Kafka off the day-one critical path ([product-overview.md](product-overview.md)). Epic R adds Kafka only where webhooks + Postgres struggle: burst buffering, multi-source fan-in, replay, and optional read-side subscribers.

## Decision

1. **Kafka is optional ingress / fan-out**, never the domain system of record.
2. **Default self-host stays webhook-only.** Compose Kafka is a profile (R2); `KAFKA_ENABLED` defaults false.
3. **All Kafka-sourced alerts enter the same command layer** as webhooks: `NormalizedAlert` → idempotent upsert → `correlate_alert_command` → existing Temporal start (F5). No second correlation model.
4. **Outbox + Temporal remain mandatory** for approvals, remediation intents, Slack notify, and other domain async. Those events **must not** be published to Kafka as a substitute for `domain.outbox_message`.

### Chosen ingress mode (R4)

**Sync correlate + optional async fan-out** (not Kafka-first):

- Alertmanager webhook keeps today’s accept → correlate → 202 behavior when Kafka is off **or** on.
- When Kafka is enabled, the webhook **also** publishes the raw accepted payload to `alerts.raw` for buffering/replay/secondary consumers.
- Kafka consumer (R3) is for producers that speak Kafka natively (or replay). It must use a **distinct idempotency scope** so dual-publish does not double-create incidents when both paths see the same alert.

Rationale: preserves measured webhook semantics and storm baselines; Kafka adds capability without making the HTTP path depend on broker availability for incident creation.

## Topic contract

| Topic | Purpose | Key | Value |
| --- | --- | --- | --- |
| `alerts.raw` | Ingress + replay buffer | Prefer `labels.service` when present, else fingerprint string | JSON envelope (below) |
| `alerts.normalized` (optional fan-out) | Read-side only after successful correlate | Incident id or fingerprint | JSON snapshot for audit/metrics bots — **no** remediation commands |

### Envelope (`schema_version: 1`)

```json
{
  "schema_version": 1,
  "produced_at": "RFC3339",
  "source": "alertmanager" | "cloudwatch" | "replay" | "other",
  "ingress_id": "uuid-or-null",
  "fingerprint": "am:… or cw:…",
  "payload": { }
}
```

- `payload` is the vendor/raw body the existing adapters can normalize (Alertmanager `alerts[]` shape, CW fixture shape, etc.).
- Unknown `schema_version` → poison / metric + skip commit (do not block the partition forever without an operator path — see Failure modes).

### Idempotency scopes

| Path | Scope pattern |
| --- | --- |
| Alertmanager webhook (existing) | `webhook:alertmanager` + fingerprint key (unchanged) |
| Kafka consumer | `kafka:alert:<fingerprint>` |
| Dual-publish same alert | Both scopes may record success; correlate must remain idempotent on fingerprint / open incident rules |

## Non-goals (explicit)

- Kafka as replacement for [outbox.md](outbox.md) or Temporal signals  
- Publishing `approval.decided`, remediation execute, or Slack notify **only** via Kafka  
- Requiring Kafka for quickstart / `compose-core`  
- Multi-region HA Kafka or Schema Registry as a product dependency in R2–R5  
- A second permission model for MCP/remediation via topics  

## Failure modes

| Failure | Expected behavior |
| --- | --- |
| `KAFKA_ENABLED=false` | No producer/consumer threads; webhook-only (today) |
| `KAFKA_ENABLED=true`, broker down | **Webhook correlate still succeeds.** Dual-publish: log + metric `kafka_publish_failed`; do not fail the HTTP 202 after domain commit (fan-out is best-effort). Document in R4. |
| Consumer lag / burst | Backpressure via consumer max poll / pause; API accept path stays fast for dual-publish producers; lag exported for admin status (R3) |
| Poison message (bad JSON / unknown schema) | Increment poison counter; skip or park per R3 implementation; do not apply domain transitions |
| Duplicate Kafka delivery | At-least-once: commit offset **after** successful command TX; rely on `kafka:alert:<fingerprint>` + correlate rules |
| Replay | Re-publish historical `alerts.raw` window; duplicates no-op via idempotency |

## Consequences

- R2 adds opt-in Compose KRaft + config; default profiles unchanged.  
- R3 implements consumer → normalize → correlate only.  
- R4 implements dual-publish on AM webhook; Kafka-first deferred unless ADR is revised.  
- R5 seals burst/replay numbers before any resume claim.  
- R6 updates docs; product overview keeps “Kafka not required” for day-one / domain delivery.

## References

- Epic R: issue #330; this ADR closes R1 (#331)  
- [outbox.md](outbox.md), [alert-webhooks.md](alert-webhooks.md), [temporal-queues.md](temporal-queues.md), [product-overview.md](product-overview.md), [unfinished-surfaces.md](unfinished-surfaces.md)
