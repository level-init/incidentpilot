# Eval results matrix (R1 / #306)

Generated: `2026-11-30T21:37:13Z` · git `ffa97a3` · LLM `fake`

Deterministic Level-2 scored harness + GroundTruth dual-stage pins (operational @ RESOLVED, postmortem @ CLOSED). This is NOT an LLM top-k ranking experiment.

## Summary

| Metric | Value |
| --- | --- |
| Scenarios run | **8** |
| Operational pin passed | **8/8** |
| Postmortem pin passed | **8/8** |
| Both stages passed | **8/8** |
| Failed (scored/eval error) | 0 |

## Per scenario

| NAME | Key | Ops | Postmortem | Both | Status |
| --- | --- | --- | --- | --- | --- |
| `bad-deployment` | `bad_deploy` | pass | pass | pass | EVALUATED |
| `dependency-timeout` | `dependency_timeout` | pass | pass | pass | EVALUATED |
| `db-exhaustion` | `db_exhaustion` | pass | pass | pass | EVALUATED |
| `memory-leak` | `memory_leak` | pass | pass | pass | EVALUATED |
| `cpu-exhaustion` | `cpu_exhaustion` | pass | pass | pass | EVALUATED |
| `queue-backlog` | `queue_backlog` | pass | pass | pass | EVALUATED |
| `bad-config` | `bad_config` | pass | pass | pass | EVALUATED |
| `cascading-failure` | `cascading_failure` | pass | pass | pass | EVALUATED |

## Resume-safe wording

- Scored **8/8** injected-fault ScenarioRuns (operational + postmortem GroundTruth pins, Level-2 harness, `LLM_PROVIDER=fake`).
- Do **not** claim LLM top-k ranking from this matrix; that needs a separate ranking experiment.

## Regenerate

```bash
make eval-results-matrix
```

Machine-readable: [eval-results.json](eval-results.json).

