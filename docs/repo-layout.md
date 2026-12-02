# Repository layout

Top-level packages map 1:1 to the deployables in
[product-overview.md](product-overview.md). Domain logic lives under `shared/`,
`api/`, `worker/`, and `adapters/`; eval isolation is enforced by package
boundaries (control plane must not import `evaluator/`).

```text
incidentpilot/
├── api/                    # incidentpilot-api (FastAPI HTTP + webhooks)
├── worker/                 # incidentpilot-worker (Temporal + reasoning)
├── remediation_worker/     # remediation-worker (queue + execute library; see temporal-queues)
├── web/                    # incidentpilot-web (ops dashboard)
├── shared/                 # shared domain library (API + workers import this)
├── adapters/               # outbound integrations (Slack, GitHub, K8s, …)
├── simulation/             # demo microservices + local world
├── scenario_runner/        # scenario runner (isolated from investigation)
├── evaluator/              # evaluator (GroundTruth-only; isolated)
├── deploy/                 # compose, db init, k8s RBAC (J11), terraform (O1), helm (O2+)
├── docs/                   # product + git standards + this file
└── .github/                # GitHub Actions / project metadata
```

## Terraform (O1)

`deploy/terraform/` — modules (`vpc`, `eks`, `rds`, `s3`, `iam`, `secrets`) and
`environments/staging`. Validate: `make terraform-validate`. See
[terraform.md](terraform.md).

## Helm (O2)

`deploy/helm/incidentpilot/` — umbrella chart + `values-{local,staging,production-demo}.yaml`
and `values.schema.json`. Validate: `make helm-validate`. See [helm.md](helm.md).

## Identity / IRSA (O3)

`deploy/k8s/identity/` — namespaces + ServiceAccounts per privilege class.
`deploy/terraform/modules/irsa` — IAM roles + OIDC trust. See
[identity-irsa.md](identity-irsa.md).

## NetworkPolicies (O4)

`deploy/k8s/networkpolicies/` — default-deny + allowlists; control plane cannot
reach eval plane. See [network-policies.md](network-policies.md).

## Ingress split (O5)

Helm `ingress-user` / `ingress-webhooks` templates — OIDC for humans, webhook
secrets for providers. See [ingress.md](ingress.md).

## Temporal Cloud (O6)

Helm `config.temporal` + Secrets Manager placeholder; Cloud preferred for
staging/demo, self-host documented fallback. See [temporal-cloud.md](temporal-cloud.md).

## kind chart CI (O7)

CI job `helm-kind` installs the chart into kind. See [helm-kind.md](helm-kind.md).

## Staging EKS ephemeral (O8)

Apply / smoke / teardown runbook for IRSA/RDS/S3/Secrets — [staging-eks.md](staging-eks.md).

## OSS quickstart (Q1)

Clone → Compose → first incident: [quickstart.md](quickstart.md).

## Connect your stack (Q2)

Alertmanager + Slack recipes for self-host: [connect-your-stack.md](connect-your-stack.md).

## Demo app (Q5)

Bundled `simulation/` as optional sample system: [demo-app.md](demo-app.md).

## Swap your app (Q6)

Leave simulation off; wire your stack: [swap-your-app.md](swap-your-app.md).

## BYO LLM (Q7)

Self-host Gemini with your key: [byo-llm.md](byo-llm.md).

## Demo guide (P8)

Scored bad-deployment portfolio path: [demo-guide.md](demo-guide.md).

## Python packages

| Directory | Import package | Role |
| --- | --- | --- |
| `api/` | `incidentpilot_api` | Short-lived HTTP / webhooks (incl. AM `/webhooks/alerts`) |
| `worker/` | `incidentpilot_worker` | Temporal activities + reasoning (no rollback keys, no GT) |
| `remediation_worker/` | `incidentpilot_remediation` | Privileged execute library + remediation-queue worker (see [temporal-queues.md](temporal-queues.md)) |
| `shared/` | `incidentpilot_shared` | Domain types, commands, shared utilities |
| `adapters/` | `incidentpilot_adapters` | External system clients behind stable interfaces |
| `scenario_runner/` | `incidentpilot_scenario_runner` | Injects faults / traffic; never reads GroundTruth answers |
| `evaluator/` | `incidentpilot_evaluator` | Scores ScenarioRuns; only process that may read GroundTruth |

Import convention: packages use the `incidentpilot_*` prefix so names stay
unambiguous when installed editable.

## Web

`web/` is **incidentpilot-web** (Next.js App Router, M1). Local: `make web-dev`
→ http://localhost:3000. See [web.md](web.md).

## Simulation

`simulation/` holds the demo services (gateway, auth, checkout, payment,
inventory, notification) from issue #26 (E1). Compose profile `simulation`
exposes them on ports `8100`–`8105`. Baseline traffic generator lives under
`simulation/traffic/` (E4); contract: [sim-baseline.md](sim-baseline.md).
Fault injectors: `simulation/faults/` + `common/faults.py` (E5);
[sim-faults.md](sim-faults.md). GT isolation contract: [sim-contract.md](sim-contract.md).

## Observability (local)

`deploy/compose/observability/` holds Prometheus / Loki / Tempo / Grafana /
Alertmanager / Promtail configs for compose profile `evidence` (E3 / #28).

## Isolation rules (layout reminder)

- `evaluator/` must not be imported by `api/`, `worker/`, or `remediation_worker/`.
- `scenario_runner/` must not embed GroundTruth answer keys.
- `remediation_worker/` is the only package expected to hold privileged execute credentials.
