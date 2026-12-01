# Eval top-k matrix (R2 / #307)

Generated: `2026-12-01T04:26:13Z` · git `ffa97a3` · LLM `gemini` / `gemini-3.6-flash` · k=3

Gemini closed-set ranking of injected-fault scenario keys from sanitized telemetry snapshots. GroundTruth is used **only** offline for scoring. This is separate from R1 Level-2 GroundTruth pin matrix (`docs/eval-results.md`).

## Summary

| Metric | Value |
| --- | --- |
| Scenarios run | **8** |
| Top-3 hits | **7/8** |
| Misses / errors | 1 |

## Per scenario

| NAME | True key | Rank | Top-k hit | Status |
| --- | --- | --- | --- | --- |
| `bad-deployment` | `bad_deploy` | 1 | pass | succeeded |
| `dependency-timeout` | `dependency_timeout` | 1 | pass | succeeded |
| `db-exhaustion` | `db_exhaustion` | 1 | pass | succeeded |
| `memory-leak` | `memory_leak` | 6 | miss | succeeded |
| `cpu-exhaustion` | `cpu_exhaustion` | 1 | pass | succeeded |
| `queue-backlog` | `queue_backlog` | 1 | pass | succeeded |
| `bad-config` | `bad_config` | 1 | pass | succeeded |
| `cascading-failure` | `cascading_failure` | 3 | pass | succeeded |

## Resume-safe wording

- Ranked the true root cause in the top **3** for **7** of **8** injected faults (`LLM_PROVIDER=gemini`, closed-set hypothesis ranking).
- Do **not** conflate with R1 dual-stage GroundTruth pins (`docs/eval-results.md`).

## Regenerate

```bash
make eval-topk-matrix
```

Machine-readable: [eval-topk.json](eval-topk.json).
