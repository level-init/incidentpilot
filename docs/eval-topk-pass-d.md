# Eval top-k Pass D (#316) — RCA quality uplift

Pass D changes: full candidate permutation, `alloc` trend on easy `memory_leak`,
candidate glossary, hard change-feed discriminators, prompt `topk-rca.v2`.
Frozen `rule_baseline.v1` is **not** retuned.

## Gates

| Gate | Target | Result |
| --- | --- | --- |
| Easy Gemini top-3 | ≥95% | **100%** (80/80) — see `eval-topk-repeats.md` |
| Easy `memory-leak` top-3 | ≥8/10 | **10/10** |
| Hard Gemini top-3 | ≥60% (stretch 80%) | **80%** (4/5) — see `eval-topk-hard.md` |

## Before → after (Gemini)

| Tier | Before | After (Pass D) |
| --- | --- | --- |
| Easy top-3 | 88.8% (71/80) | **100%** (80/80) |
| Easy memory-leak top-3 | 20% (2/10) | **100%** (10/10) |
| Hard top-3 | 0% (0/5) | **80%** (4/5) |
| Hard rule v1 top-3 | 0% | **0%** (still frozen / pad-only) |

Hard miss remaining: `innocent-deploy` (Gemini rank 12). Rule v1 stays 0% on hard by design.

## Resume-safe wording

- Easy closed-set RCA: top-3 **100%** / 80 vs rule_baseline.v1 **87.5%** vs random **37.5%** (`gemini-3.1-flash-lite-preview`, `topk-rca.v2`).
- Hard decoy tier: Gemini top-3 **80%** (4/5) vs frozen rule **0%** vs random **23.1%**.

## Regenerate

```bash
FORCE_REFRESH=1 make eval-topk-repeats
make eval-topk-hard
```
