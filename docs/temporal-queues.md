# Temporal task queues

Queue topology isolates **privilege classes**. Agents remain capability roles
inside workers — not twelve microservices.

## Queues

| Queue name | Constant | Consumer process | Privilege class |
| --- | --- | --- | --- |
| `incidentpilot-general` | `TaskQueue.GENERAL` | `incidentpilot-worker` | orchestration + approval-path execute today (no GT) |
| `incidentpilot-evidence` | `TaskQueue.EVIDENCE` | `evidence-worker` | collector / deterministic processors |
| `incidentpilot-remediation` | `TaskQueue.REMEDIATION` | `remediation-worker` | intended privileged execute / reconcile + ACTION_RESULT Evidence |

Source of truth: `shared/incidentpilot_shared/temporal_queues.py`.

### Remediation execute (current vs intended)

- **Library:** `incidentpilot_remediation.execute.verify_reconcile_and_execute`
  (J1–J6 verify → reconcile → adapter → ACTION_RESULT).
- **Today:** Level-2 / harness approval execute runs as general-queue activity
  `handle_approval_approved` (`worker/.../approved_remediation.py`), which
  imports that library. The remediation-worker process currently smoke-subscribes
  with `queue_subscribe_ping` only.
- **Intended:** schedule execute activities on `incidentpilot-remediation` so
  privileged credentials stay off the general worker.

## Local entrypoints

| Process | Command | Queues |
| --- | --- | --- |
| `incidentpilot-worker` | `python -m incidentpilot_worker` | `incidentpilot-general` |
| `evidence-worker` | `python -m incidentpilot_worker evidence` | `incidentpilot-evidence` |
| `remediation-worker` | `python -m incidentpilot_remediation` | `incidentpilot-remediation` |

Temporal address defaults to `TEMPORAL_ADDRESS` (`localhost:7233` in Compose).
Staging / production-demo prefer **Temporal Cloud** (TLS + API key) —
[temporal-cloud.md](temporal-cloud.md) (O6). Self-host remains the local
fallback.

## Smoke

With `make compose-core` (Temporal healthy):

```bash
make temporal-queue-smoke
# or:
python -m incidentpilot_worker smoke
python -m incidentpilot_worker evidence smoke
python -m incidentpilot_remediation smoke
```

Workers subscribe briefly with a placeholder `queue_subscribe_ping` activity
(Temporal requires ≥1 handler) and exit 0 on success.

## Evidence collectors (G3)

`incidentpilot-evidence` registers `collect_prometheus_metrics`,
`collect_loki_logs`, and `collect_tempo_traces`. Those activities use
`PROMETHEUS_URL` / `LOKI_URL` / `TEMPO_URL` and write Evidence via
`append_raw_evidence_with_blob`. Keep those env vars **off** the general worker.

## Collect jobs (G6)

`CollectCycleWorkflow` also runs on `incidentpilot-evidence` (issue name:
tq-evidence-collect — same queue; do not add a fourth queue).

1. Client starts `CollectCycleWorkflow` with a `CollectJob`
   (`incident_id`, `environment`, `cycle_id`, optional window/collectors).
2. Activity `validate_collect_job_scope` re-reads Postgres and enforces
   `ToolScope` — **queue ≠ authz**.
3. Activity `run_collect_cycle` collects METRIC/LOG/TRACE.
4. Workflow signals `IncidentWorkflow.evidence_updated` (`EvidenceUpdated`,
   deduped by `cycle_id`). This is **not** an outbox domain event.

`IncidentWorkflowInput.wait_for_evidence_updated` (default `false`) parks the
parent until the first collect cycle completes.

## COLLECTOR_TRIGGER (G7)

| Process | May start collect? | Holds Prom/Loki/Tempo? |
| --- | --- | --- |
| `incidentpilot-worker` (general) | Yes — `trigger_collect_cycle` | **No** (`GENERAL_FORBIDDEN_ENV`) |
| `evidence-worker` | Runs `CollectCycleWorkflow` | Yes |

General worker imports collector code only via lazy evidence-branch in
`worker_factory` — never at module load for the orchestration process.

CollectJob collectors: `metrics` | `logs` | `traces` | `changes` (G9).

## LLM keys (H1)

`LLM_PROVIDER` / `LLM_MODEL` / `OPENAI_API_KEY` belong on **general**
`incidentpilot-worker` (reasoning). Do not inject them into evidence-worker or
remediation-worker. See [llm.md](llm.md).

## Investigation collect kickoff (G10)

After `INVESTIGATING`, `IncidentWorkflow` calls general activity
`kickoff_collect_cycle` (by name — no evidence imports on general), then waits for
`EvidenceUpdated`. Production start enables this by default via
`ensure_incident_workflow_started`.

## IncidentWorkflow (D2)

`incidentpilot-general` runs `IncidentWorkflow`:

`DETECTED → TRIAGING → INVESTIGATING`

Activities take `expected_revision` from a fresh Postgres snapshot, then call
`transition_incident_command`. `StaleRevision` is a **non-retryable** Temporal
error; the workflow re-queries and retries with the new revision (D3). The
workflow never inserts Incident rows (no duplicates on crash-resume). Optional
signal `proceed_after_triaging` pauses after TRIAGING for kill/restart tests.

## Durable timers (D5)

After `INVESTIGATING`, `IncidentWorkflow` can arm three Temporal durable timers
(`WorkflowTimerConfig`):

| Timer name | Default | Purpose |
| --- | --- | --- |
| `investigation_deadline` | 4h | Bound investigation window (handler stub) |
| `approval_timeout` | 30m | I5: race vs `approval_decision`; timeout never executes |
| `validation_window` | 15m | Post-remediation validation wait → `handle_validation_window` (J7) |

Timers use `workflow.sleep` and survive worker kill/restart; each name fires
**once** per arming. Queries: `timers_armed`, `timer_fire_count(name)`.

## Approval wait (I5)

`IncidentWorkflowInput.wait_for_approval=True` arms `approval_timeout` and waits
for signal `approval_decision` (`ApprovalDecisionSignal`).

- **APPROVED** — wait ends; with `execute_on_approval=True` (J10) runs
  general activity `handle_approval_approved`: reserve attempt → `MITIGATING` →
  `verify_reconcile_and_execute` (sim rollback). `BLOCK` never calls the adapter.
  (Target: same activity on the remediation queue — see section above.)
- **REJECTED** — wait ends; replan only (never execute).
- **TIMEOUT** — `handle_approval_timeout` expires PENDING approvals, cancels awaiting
  actions, transitions `AWAITING_APPROVAL → DIAGNOSED` (replan).
  Query `remediation_executed` stays `false`; no `execution_attempt` is written.
- Decide enqueues outbox `approval.decided` → dispatcher signals the workflow.
- **I6 harness:** `POST /eval/approvals/{id}/decide` (eval entitlement) calls the same
  domain decide + signals immediately; **reject** runs `handle_approval_rejected`
  → `DIAGNOSED` (replan), never execute.
- **K3 Slack:** `POST /webhooks/slack/interactions` maps Block Kit approve/reject to
  the same decide + immediate signal; stale `action_version` returns visible
  `STALE_ACTION_VERSION` (no decide).

## Validation wait (J7)

`IncidentWorkflowInput.wait_for_validation=True` + `execution_attempt_id` arms
`validation_window`, then `handle_validation_window` writes one `ValidationResult`
(`checkout_recovery.v1`) and applies J8 routing (`RESOLVED` /
`PLANNING_REMEDIATION`→`DIAGNOSED` / stay `DEGRADED`).
See [docs/validation.md](validation.md).

## Temporal regression suite (D6)

Mandatory CI gate that Temporal is a viable workflow runtime. Five scenarios
(marker `temporal_d6`), harnessed with Temporal
`WorkflowEnvironment` / sim adapters / `FakeSlackNotifier`:

| # | Scenario | Test |
| --- | --- | --- |
| 1 | Approval wait survives worker kill; timeout never executes | `test_approval_wait_survives_worker_kill` |
| 2 | Validation timer yields a single `ValidationResult` | `test_validation_window_recovers` |
| 3 | Reconcile after lost ACK does not double-apply | `test_retry_after_lost_ack_does_not_double_apply` |
| 4 | Stale revision is non-retryable in Temporal | `test_stale_revision_is_non_retryable_in_temporal` |
| 5 | BEST_EFFORT Slack failure leaves domain state intact | `test_slack_failure_leaves_mitigating_intact` |

Local (Postgres migrated via `make compose-core && make migrate`):

```bash
make test-temporal-d6
```

Main CI job: `temporal-d6` in `.github/workflows/ci.yml` (Postgres service +
`MIGRATE_DSN` + the same make target).
