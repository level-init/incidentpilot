# Eval top-k hard tier (Pass B / #312; remeasured Pass D / #316)

Generated: `2026-12-01T20:30:02Z` · git `66e8251`

Model `gemini-3.1-flash-lite-preview` · temp `0.2` · prompt `topk-rca.v2` · rule `rule_baseline.v1` (frozen).

Hard scenarios are self-authored decoy cases. Closed set = easy 8 + hard 5.
Pass D adds glossary + change-feed discriminators + full-permutation ranking.
Do **not** retune rule_baseline.v1 against these results.

## Overall (hard tier only)

| Ranker | Top-1 | Top-3 | n |
| --- | --- | --- | --- |
| Gemini | **80%** (4/5) | **80%** (4/5) | 5 |
| Rule `rule_baseline.v1` | **0%** (0/5) | **0%** (0/5) | 5 |
| Random (analytic, k=3 / 13) | 7.7% | 23.1% | — |

## Per scenario

| NAME | True | Gemini rank / top-3 | Rule rank / top-3 |
| --- | --- | --- | --- |
| `innocent-deploy` | `innocent_deploy` | 11 / miss | 11 / miss |
| `delayed-deploy` | `delayed_deploy` | 1 / pass | 10 / miss |
| `canary-partial` | `canary_partial` | 1 / pass | 9 / miss |
| `rollback-ineffective` | `rollback_ineffective` | 1 / pass | 13 / miss |
| `red-herring` | `red_herring` | 1 / pass | 12 / miss |

## Resume-safe wording

- On a **hard** decoy tier (5 scenarios): Gemini top-3 **80%** vs frozen rule **0%** vs random **23.1%** (`gemini-3.1-flash-lite-preview`).
- Easy-tier repeats remain in `docs/eval-topk-repeats.md` (do not conflate).

## Limitations

- Hard faults are self-authored; closed-set still includes easy labels as distractors.
- Single pass per hard scenario (not 10×).
- Pass D summary: [eval-topk-pass-d.md](eval-topk-pass-d.md).

## Regenerate

```bash
make eval-topk-hard
```
