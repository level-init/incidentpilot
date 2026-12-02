# Remediation safety matrix (#319)

Generated: `2026-12-02T06:23:50Z` · git `b8c4675`

**4/4** invariants held.

| ID | Claim | Result |
| --- | --- | --- |
| `sm1_bypass_blocked` | Approval cannot be bypassed (BLOCK / require-approval gate) | **pass** |
| `sm2_concurrent_once` | Two concurrent approvals → one decisive approve; rollback applies once | **pass** |
| `sm3_failed_healthcheck` | Failed validation / health-check leaves incident unresolved (DEGRADED) | **pass** |
| `sm4_rollback_restores` | Rollback restores the prior revision | **pass** |

## Resume-safe wording

- Policy-gated remediations: approval cannot bypass BLOCK; REQUIRE_APPROVAL gates execution until approved.
- Concurrent approve is single-use; verified rollback applies once and restores the prior revision.
- Failed validation (`FAILED_VALIDATION`) routes to **DEGRADED**, not RESOLVED (health-check before resolve).

## Concurrency bugs found under alert storm (#321)

### sm2 — decide_approval loser

**Observed failure (not just defensive):** the first full alert-storm remedia
check crashed when two `ThreadPoolExecutor` approvers raced
`decide_approval_command`. Both read `PENDING`; the loser’s
`UPDATE … WHERE status='PENDING'` returned 0 rows and raised `LookupError`
instead of a safe noop. `sm2` intends this property but had been timing-lucky.

**Fix:** on a 0-row UPDATE, re-read the approval row; if status already equals
the requested decision, return `noop=True` (same contract as a duplicate
same-status decide).

**Pinned by:**
- `test_sm2_concurrent_approvals_single_decisive_and_single_apply`
- `test_storm_no_double_remediation_after_ingest`
- `test_decide_approval_concurrent_loser_is_noop` (8 concurrent approvers)

### correlate — concurrent service split

**Observed:** concurrent ingest workers with distinct fingerprints on the same
`labels.service` each created their own incident (GT splits).

**Fix:** `correlate_alert_command` takes `pg_advisory_xact_lock` on fingerprint
and service keys, re-reads, then match/create.

**Pinned by:** `test_storm_concurrent_ingest_ground_truth`

## Regenerate

```bash
make remediation-safety-matrix
```
