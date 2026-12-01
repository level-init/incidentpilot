# Crash-point outbox results (Pass A / #308)

Generated: `2026-12-01T19:33:55Z` · git `ffa97a3`

In-process barriers over the transactional outbox + Temporal signal path (same pattern as D4 tests). Soft lease = `pending` + future `available_at`; there is no `leased` status.

## Summary

**5/5 crash points held all invariants.**

| ID | Crash point | Held |
| --- | --- | --- |
| `cp1_rollback_before_commit` | After domain+outbox write, before COMMIT | pass |
| `cp2_durable_after_commit` | After COMMIT, before dispatcher claim | pass |
| `cp3_claim_before_signal` | After claim/lease, before Temporal signal | pass |
| `cp4_signal_before_publish` | After Temporal signal, before mark published | pass |
| `cp5_duplicate_ingress_and_signal` | Duplicate ingress + duplicate Temporal signal | pass |

## Invariants checked

### `cp1_rollback_before_commit`

- incident row absent after rollback
- outbox row absent after rollback

### `cp2_durable_after_commit`

- incident survived reconnect
- outbox pending with attempts=0

### `cp3_claim_before_signal`

- status stays pending under soft lease
- not re-claimable until lease released
- reclaim bumps attempts (at-least-once)

### `cp4_signal_before_publish`

- row stays pending across crash window
- retry marks published
- workflow records domain_event exactly once

### `cp5_duplicate_ingress_and_signal`

- second try_begin_idempotent is False (no-op)
- duplicate domain_event does not bump revision / event count

## Resume-safe wording

- Verified transactional outbox + idempotency across **5** crash points (commit/rollback, durable pending, soft lease reclaim, signal-before-publish retry, duplicate ingress/signal); **5/5** invariants held.

## Limitations

- Barriers are in-process (claim/signal/publish stages), not docker-kill of Temporal.
- Postgres bounce under lease is covered by soft-lease reclaim (cp3), not a live DB restart.

## Regenerate

```bash
make crash-point-outbox
```

Machine-readable: [crash-point-results.json](crash-point-results.json).
