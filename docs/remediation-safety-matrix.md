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

## Regenerate

```bash
make remediation-safety-matrix
```
