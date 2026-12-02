# Alert storm results (#321)

Generated: `2026-12-02T06:46:47Z` · git `2079214`

## Setup

- Host: `lenovo-yoga7` (Linux-6.18.33.2-microsoft-standard-WSL2-x86_64-with-glibc2.43, Python 3.14.4)
- DB: single local Postgres (compose profile=core)
- Sequential ingest: single-connection upsert+correlate per alert
- Concurrent ingest workers tested: **[16, 32]**
- Temporal workflow start: skipped (in-process domain commands only)
- Remedia check: **2** concurrent approvers → single apply
- Correlation case: baseline: one incident per labels.service; not cascades / near-dupe fingerprints / flapping or out-of-order alerts

## Input shape (designed, not a quality score)

Each scale uses **10** fingerprints × **2** deliveries per service (designed input duplicate rate **50%**). Ground truth = **one incident per service** (baseline correlation). Related fingerprints must not split; unrelated services must not merge.

## Scale curve (sequential, workers=1)

| Raw | GT incidents | Observed | GT ok | Wall (s) | Alerts/s | p50 ms | p95 ms |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 100 | 5 | **5** | pass | 1.19 | 84 | 9.90 | **24.39** |
| 1000 | 50 | **50** | pass | 13.19 | 76 | 11.12 | **28.60** |
| 10000 | 500 | **500** | pass | 100.45 | 100 | 8.81 | **20.82** |

Primary (sequential) **1000** raw: wall **13.19s**, **76** alerts/s, p95 **28.60 ms**.

## Concurrent ingest (lock contention)

Same primary shape (**1000** raw), shuffled across workers — stresses fingerprint upsert + service correlation locks.

| Workers | GT ok | Incidents | Splits | Errors | Wall (s) | Alerts/s | p50 ms | p95 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **16** | pass | 50/50 | 0 | 0 | 7.60 | 132 | 117.14 | **204.88** |
| **32** | pass | 50/50 | 0 | 0 | 7.44 | 134 | 221.42 | **425.05** |

Post-storm timeline append (200 events) p50/p95: **6.13 / 16.57 ms**.

No double remediation: **pass** (decisive=1, noop=1, apply={'checkout': 1}).

## Stub LLM under storm (no API spend)

Stub latency **200 ms**, 429 rate **12%**, max_inflight **8**, timeout **1500 ms**. On 429 (after one retry) or queue/timeout → `rule_baseline.v1` fallback.

| N incidents | Wall (s) | Inflight peak | LLM ok | Rule fallback | Fallback % | Queue wait p95 | End-to-end p95 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **50** | 1.61 | 8 | 49 | 1 | **2%** | 1198 ms | **1398 ms** |
| **500** | 12.23 | 8 | 435 | 65 | **13%** | 1500 ms | **1500 ms** |

### Reasons

- N=50: ok=45, ok_after_retry=4, timeout=1
- N=500: 429=1, ok=388, ok_after_retry=47, queue_timeout=64

## Concurrency bugs found under storm

### decide_approval (sm2)

- **Observed:** Two concurrent decide_approval(APPROVED) callers both read PENDING; loser’s UPDATE … WHERE status='PENDING' returned 0 rows and raised LookupError instead of a safe noop.
- **Harness reveal:** Alert-storm remedia check (2 ThreadPoolExecutor approvers) crashed on the first full run after the 1k ingest — same race sm2 intends to cover, previously timing-lucky.
- **Fix:** On 0-row UPDATE, re-read approval; if status already equals requested decision, return noop=True (same as duplicate same-status decide).
- **Pinned by:** tests/test_remediation_safety_matrix.py::test_sm2_concurrent_approvals_single_decisive_and_single_apply; tests/test_alert_storm.py::test_storm_no_double_remediation_after_ingest; tests/test_alert_storm.py::test_decide_approval_concurrent_loser_is_noop

### correlate service split (concurrent ingest)

- **Observed:** Concurrent ingest workers with distinct fingerprints on the same labels.service each missed the open-incident lookup and created their own incident (GT splits).
- **Harness reveal:** test_storm_concurrent_ingest_ground_truth + concurrent 16/32 worker runs failed GT with split_count > 0.
- **Fix:** correlate_alert_command takes pg_advisory_xact_lock on fingerprint and service keys, re-reads attachment, then match/create.
- **Pinned by:** tests/test_alert_storm.py::test_storm_concurrent_ingest_ground_truth

## Honest caveats

- **Baseline correlation only:** one incident per `labels.service`. Cross-service cascades, near-duplicate fingerprints, and out-of-order/flapping alerts are harder and not covered.
- **Stub LLM ≠ Gemini:** latency/429 schedule is synthetic; it exercises queueing, backpressure, and rule fallback without API spend. Real provider quotas may differ.

## Resume-safe wording

- Alert storm **100, 1000, 10000** sequential on one Postgres (GT incidents held, no split/merge); concurrent ingest tested at **16, 32** workers (GT held); stub LLM fan-out at N=50,500 with max_inflight=8 (fallback to rule_baseline.v1 on 429/timeout); two harness-found races fixed (decide_approval noop loser; correlate advisory locks).

## Regenerate

```bash
make alert-storm
# faster: STORM_SCALES=100,1000 STORM_LLM_N=50 make alert-storm
```
