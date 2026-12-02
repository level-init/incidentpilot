# Held-out RCA eval (#318)

Generated: `2026-12-02T19:20:55Z` · git `11457e7` · suite `held_out.v1` · frozen prompt `topk-rca.v2` · tag `pass-d`

Answer keys were sealed in `docs/held-out-answer-keys-v1.json` **before** scoring. Prompt/code were not tuned against these cases.

## Held-out results (primary)

Closed set size **17** → random top-1 `5.9%` · top-3 `17.6%` (k=3/17).

| Ranker | Top-1 | Top-3 | n |
| --- | --- | --- | --- |
| Gemini (`gemini-3.1-flash-lite-preview`) | **78%** (14/18) | **89%** (16/18) | 18 (timeouts=0) |
| Rule `rule_baseline.signals_v1` (signal-matched) | **100%** (18/18) | **100%** (18/18) | 18 |
| Rule `rule_baseline.v1` (frozen easy loudness) | **44%** (8/18) | **44%** (8/18) | 18 |
| Random (analytic) | 5.9% | 17.6% | — |

### By tier

| Tier | Gemini top-3 | Signals rule top-3 | n |
| --- | --- | --- | --- |
| `easy_variant` | **100%** (10/10) | **100%** (10/10) | 10 |
| `hard_novel` | **75%** (6/8) | **100%** (8/8) | 8 |

### Per case

| ID | True | Tier | Gemini rank / top-3 | Signals rule | v1 rule |
| --- | --- | --- | --- | --- | --- |
| `ho_easy_leak_steep` | `memory_leak` | `easy_variant` | 1 / pass | 1 / pass | 6 / miss |
| `ho_easy_leak_slow` | `memory_leak` | `easy_variant` | 1 / pass | 1 / pass | 6 / miss |
| `ho_easy_cpu_noisy` | `cpu_exhaustion` | `easy_variant` | 1 / pass | 1 / pass | 1 / pass |
| `ho_easy_deploy_fresh` | `bad_deploy` | `easy_variant` | 1 / pass | 1 / pass | 1 / pass |
| `ho_easy_timeout_border` | `dependency_timeout` | `easy_variant` | 1 / pass | 1 / pass | 1 / pass |
| `ho_easy_db_partial` | `db_exhaustion` | `easy_variant` | 1 / pass | 1 / pass | 1 / pass |
| `ho_easy_queue_steep` | `queue_backlog` | `easy_variant` | 1 / pass | 1 / pass | 1 / pass |
| `ho_easy_config_partial` | `bad_config` | `easy_variant` | 1 / pass | 1 / pass | 1 / pass |
| `ho_easy_cascade_asym` | `cascading_failure` | `easy_variant` | 1 / pass | 1 / pass | 1 / pass |
| `ho_easy_deploy_with_noise` | `bad_deploy` | `easy_variant` | 1 / pass | 1 / pass | 1 / pass |
| `ho_hard_retry_storm` | `retry_storm` | `hard_novel` | 2 / pass | 1 / pass | 16 / miss |
| `ho_hard_gray_failure` | `gray_failure` | `hard_novel` | 1 / pass | 1 / pass | 12 / miss |
| `ho_hard_dual_cause` | `dual_cause` | `hard_novel` | 1 / pass | 1 / pass | 11 / miss |
| `ho_hard_misleading_deploy` | `misleading_deploy` | `hard_novel` | 5 / miss | 1 / pass | 14 / miss |
| `ho_hard_retry_amplified` | `retry_storm` | `hard_novel` | 1 / pass | 1 / pass | 16 / miss |
| `ho_hard_gray_flaky` | `gray_failure` | `hard_novel` | 1 / pass | 1 / pass | 12 / miss |
| `ho_hard_dual_payment_inventory` | `dual_cause` | `hard_novel` | 3 / pass | 1 / pass | 11 / miss |
| `ho_hard_misleading_gateway_deploy` | `misleading_deploy` | `hard_novel` | 4 / miss | 1 / pass | 14 / miss |

## Development results (Pass D) — secondary

Tuned against the development set (prompt v2, leak trend, hard change feed). Not a generalization claim. Full write-up: [eval-topk-pass-d.md](eval-topk-pass-d.md).

```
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
```

## Method notes

- Held-out closed set includes easy + Pass B hard + novel hard labels (17 keys); report random chance for **this** set, not easy's 37.5%.
- `rule_baseline.v1` stays frozen (easy loudness); low hard/held-out scores are expected and are historical context only.
- `rule_baseline.signals_v1` is the fair baseline: same signals as the LLM.
- Do not retune `topk-rca.v2` from held-out misses without a new freeze tag.

## Regenerate (once)

```bash
make eval-topk-holdout
```
