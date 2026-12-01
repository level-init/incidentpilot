# Eval top-k hard tier (Pass B / #312)

Generated: `2026-12-01T19:54:19Z` · git `1541339`

Model `gemini-3.1-flash-lite-preview` · temp `0.2` · prompt `topk-rca.v1` · rule `rule_baseline.v1` (frozen).

Hard scenarios are self-authored decoy cases. Closed set = easy 8 + hard 5.
Do **not** retune rule_baseline.v1 against these results.

## Overall (hard tier only)

| Ranker | Top-1 | Top-3 | n |
| --- | --- | --- | --- |
| Gemini | **0%** (0/5) | **0%** (0/5) | 5 |
| Rule `rule_baseline.v1` | **0%** (0/5) | **0%** (0/5) | 5 |
| Random (analytic, k=3 / 13) | 7.7% | 23.1% | — |

## Per scenario

| NAME | True | Gemini rank / top-3 | Rule rank / top-3 |
| --- | --- | --- | --- |
| `innocent-deploy` | `innocent_deploy` | — / miss | 11 / miss |
| `delayed-deploy` | `delayed_deploy` | — / miss | 10 / miss |
| `canary-partial` | `canary_partial` | — / miss | 9 / miss |
| `rollback-ineffective` | `rollback_ineffective` | — / miss | 13 / miss |
| `red-herring` | `red_herring` | — / miss | 12 / miss |

## Resume-safe wording

- On a **hard** decoy tier (5 scenarios): Gemini top-3 **0%** vs frozen rule **0%** vs random **23.1%** (`gemini-3.1-flash-lite-preview`).
- Easy-tier repeats remain in `docs/eval-topk-repeats.md` (do not conflate).

## Limitations

- Hard faults are self-authored; closed-set still includes easy labels as distractors.
- Single pass per hard scenario (not 10×); expand with seeds in Pass C.

## Regenerate

```bash
make eval-topk-hard
```
