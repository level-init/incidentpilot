# Eval top-k Pass C (#314)

Generated: `2026-12-01T20:14:34Z` · git `66e8251`

Generator `scenario_generator.v1` · seed `314` · 5 variants × 8 classes = **40** snapshots.

Compares frozen `rule_baseline.v1` vs trend-aware `rule_baseline.v2`. Do **not** retune v1. Gemini optional (`SKIP_GEMINI=0`).

## Ablation (all variants)

| Ablation | Rule v1 top-3 | Rule v2 top-3 | n |
| --- | --- | --- | --- |
| `metrics_only` | **88%** (35/40) | **100%** (40/40) | 40 |
| `metrics_plus_changes` | **88%** (35/40) | **100%** (40/40) | 40 |
| `full` | **88%** (35/40) | **100%** (40/40) | 40 |

## Memory-leak cohort (full ablation)

New generated variants with `alloc_mb_series` / `alloc_trend_mb_per_min` (not the frozen easy 10× catalog snapshot).

| Ranker | Top-1 | Top-3 | n |
| --- | --- | --- | --- |
| Rule v1 | **0%** (0/5) | **0%** (0/5) | 5 |
| Rule v2 | **100%** (5/5) | **100%** (5/5) | 5 |

## Random baseline

Analytic top-1 `12.5%` · top-3 `37.5%` (k=3 / 8).

## Gemini sample

Skipped (`SKIP_GEMINI=1`). Re-run with `SKIP_GEMINI=0` for a subset ranking.

## Resume-safe wording

- Pass C generator (`scenario_generator.v1`): on **40** seeded variants, rule v2 top-3 **100%** vs frozen v1 **88%** (full ablation).
- Memory-leak cohort: v2 top-3 **100%** vs v1 **0%** after adding alloc trend signals.
- Easy-tier Gemini repeats remain in `docs/eval-topk-repeats.md`; hard tier in `docs/eval-topk-hard.md`.

## Limitations

- Variants are synthetic sanitized snapshots (not live ScenarioRun pins).
- Closed-set 8 labels; ablations strip change/trace fields only.
- v2 is a deliberate Pass C fix; do not back-port into frozen v1.

## Regenerate

```bash
make eval-topk-pass-c
# optional Gemini subset:
SKIP_GEMINI=0 make eval-topk-pass-c
```
