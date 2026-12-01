# Eval top-k repeats (R2b)

Generated: `2026-12-01T20:29:32Z` · git `66e8251`

## Config

- Model: `gemini` / `gemini-3.1-flash-lite-preview`
- Temperature: `0.2`
- Prompt version: `topk-rca.v2`
- Repeats per fault: **10** (planned **80** Gemini calls)
- Rule baseline: `rule_baseline.v1` (frozen; not tuned on LLM output)

## Overall

| Ranker | Top-1 | Top-3 | n (succeeded) |
| --- | --- | --- | --- |
| Gemini | **90.0%** (72/80) | **100.0%** (80/80) | 80 |
| Rule `rule_baseline.v1` | **87.5%** (70/80) | **87.5%** (70/80) | 80 |
| Random (analytic) | 12.5% | 37.5% | — |
| Random (MC 100000) | 12.5% | 37.6% | — |

## Per fault (Gemini, k/10 style)

| Fault | Top-1 | Top-3 | Failures |
| --- | --- | --- | --- |
| `bad-deployment` | 10/10 (100%) | 10/10 (100%) | 0 |
| `dependency-timeout` | 10/10 (100%) | 10/10 (100%) | 0 |
| `db-exhaustion` | 10/10 (100%) | 10/10 (100%) | 0 |
| `memory-leak` | 10/10 (100%) | 10/10 (100%) | 0 |
| `cpu-exhaustion` | 2/10 (20%) | 10/10 (100%) | 0 |
| `queue-backlog` | 10/10 (100%) | 10/10 (100%) | 0 |
| `bad-config` | 10/10 (100%) | 10/10 (100%) | 0 |
| `cascading-failure` | 10/10 (100%) | 10/10 (100%) | 0 |

## Per fault (rule baseline)

| Fault | Top-1 hit | Top-3 hit | Rank |
| --- | --- | --- | --- |
| `bad-deployment` | yes | yes | 1 |
| `dependency-timeout` | yes | yes | 1 |
| `db-exhaustion` | yes | yes | 1 |
| `memory-leak` | no | no | 6 |
| `cpu-exhaustion` | yes | yes | 1 |
| `queue-backlog` | yes | yes | 1 |
| `bad-config` | yes | yes | 1 |
| `cascading-failure` | yes | yes | 1 |

## Determinism check

Fault `memory-leak` × **20** at temperature `0.2`.

- Distinct rankings: **2**
- Top-1 stable rate: **100.0%** (20/20)
- Top-3 stable rate: **100.0%** (20/20)
- Most common top-1: `memory_leak`

## Resume-safe wording (update only after this table exists)

- Closed-set RCA: top-3 hit rate of **100%** across **80** runs versus **88%** for rule_baseline.v1 and **37.5%** random chance (`gemini-3.1-flash-lite-preview`, temp `0.2`, `topk-rca.v2`).

## Limitations

- Faults and answer keys are self-authored; 6-service simulation.
- Closed-set ranking (8 labels), not open-ended diagnosis.
- Rule baseline frozen from signal heuristics; may win on fingerprintable faults.

Failure notes: [eval-topk-failure-notes.md](eval-topk-failure-notes.md).

## Regenerate

```bash
make eval-topk-repeats
```
