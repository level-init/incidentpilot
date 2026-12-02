# Unfinished / library-only surfaces

Honest gate list for adopters. These exist as libraries, tests, or reserved
routes — they are **not** production HTTP/runtime features yet. Prefer
documenting over deleting tested APIs.

| Surface | Status | Where | Notes |
| --- | --- | --- | --- |
| OIDC auth (`AUTH_MODE=oidc`) | **Not implemented** | [auth.md](auth.md), `api/.../auth.py` | Returns **501** by design. Charts stay on `stub` until wired. Do not fake OIDC. |
| CloudWatch HTTP ingress | **Library only** | `shared/.../alerts/cloudwatch.py`, [alert-webhooks.md](alert-webhooks.md) | `CloudWatchAdapter.normalize` + fixtures/tests. No `POST /webhooks/alerts/cloudwatch` yet. Use Alertmanager for live ingest. |
| GitHub webhooks | **Reserved** | product overview / integrations | Read-side GitHub usage may exist; inbound GitHub webhook ingress is not shipped. |
| `propose_hypothesis_command` / `rank_hypotheses_command` | **Library + tests** | [command-layer.md](command-layer.md), [llm.md](llm.md) | Used by AI broker / eval harnesses. **Not** exposed as dedicated public API routes (YAGNI). |
| Deterministic processors runner | **Library + tests** | [evidence.md](evidence.md) (`baseline_compare.v1`, `top_errors.v1`) | Callable from evidence path / tests; not a standalone scheduled worker product surface. |
| Remediation Temporal queue execute | **Partial** | [temporal-queues.md](temporal-queues.md) | Execute library is real; approval-path activity historically ran on the **general** queue. Target: remediation-queue worker owns execute. |

## Policy for contributors

1. **Document-first** — mark status here before adding thin API routes.
2. Keep sealed eval / unit coverage for library commands even when HTTP is absent.
3. Do not silently delete tested command APIs without an explicit ship decision.
4. Auth and ingress docs must stay fail-closed and non-lying (no “OIDC on” when 501).
