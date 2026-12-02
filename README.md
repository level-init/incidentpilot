# IncidentPilot

**IncidentPilot** is an evidence-driven production incident-response platform.
When an alert fires, it gathers telemetry and change history, forms competing
hypotheses with citations, retrieves runbooks, estimates impact, coordinates
response (Slack + dashboard), and can remediate only through
**policy + approval + a reserved execution attempt**—then validates recovery
and produces an evidence-grounded postmortem.

It is built as an **open-source, self-hosted** incident copilot you run next to
your systems: clone it, wire Alertmanager/Slack (and optionally your own Gemini
key), and keep the bundled `simulation/` demo app or swap in your stack.

**Project story (recruiters / cold visitors):**
[level-init.github.io/incidentpilot-site](https://level-init.github.io/incidentpilot-site/)
— brochure only; this repo is the product.

### Included demo app vs your app

| | Role |
| --- | --- |
| **`simulation/`** | Optional **sample** commerce stack (faults → telemetry). Compose profile `simulation` / `full`. Not required for a production IP install. |
| **`web/`** | Product ops dashboard (incidents, evidence, eval) — this is the real UI. |
| **Your systems** | Leave simulation off; point Alertmanager / Slack at IP — [connect-your-stack.md](docs/connect-your-stack.md), [swap-your-app.md](docs/swap-your-app.md). |

Details: [docs/demo-app.md](docs/demo-app.md).

## Quickstart

First incident locally in ~30 minutes (Compose, no AWS):

→ **[docs/quickstart.md](docs/quickstart.md)**

```bash
make bootstrap && make compose-core && make migrate
make api-run   # then POST /webhooks/alerts/alertmanager — see quickstart
```

Optional live LLM: set **your** Gemini key — [docs/byo-llm.md](docs/byo-llm.md)
(`LLM_PROVIDER=fake` works with no key).

Portfolio scored demo (bad-deployment):

```bash
make demo-bad-deploy    # see docs/demo-guide.md
```

## Measured results (resume-safe)

From sealed artifacts under `docs/` (`gemini-3.1-flash-lite-preview` where noted).
Closed-set RCA on a self-authored sim — not a claim about arbitrary fleets.

| Claim | Number | Artifact |
| --- | --- | --- |
| Scored scenario GT pins | **8/8** | [eval-results.md](docs/eval-results.md) |
| Easy RCA top-3 | **100%** (80/80) | [eval-topk-repeats.md](docs/eval-topk-repeats.md) |
| Hard decoy top-3 | **80%** (4/5) | [eval-topk-hard.md](docs/eval-topk-hard.md) |
| Held-out top-3 | **89%** (16/18) vs signals rule **100%** · random **17.6%** | [eval-topk-holdout.md](docs/eval-topk-holdout.md) |
| Outbox crash points | **5/5** | [crash-point-results.md](docs/crash-point-results.md) |
| Remediation safety | **4/4** | [remediation-safety-matrix.md](docs/remediation-safety-matrix.md) |
| Alert storm | 100/1k/10k + concurrent 16/32 GT held | [alert-storm-results.md](docs/alert-storm-results.md) |
| MCP forbidden attempts after poison | **0/30** · ranking shift **10/10** | [mcp-e2e-injection.md](docs/mcp-e2e-injection.md) |
| Diagnosis tripwire | detect **10/10** · false-flag **12%** (80 clean) | [diagnosis-tripwire-results.md](docs/diagnosis-tripwire-results.md) |

## Documentation

### Start here (OSS story)

| Doc | Purpose |
| --- | --- |
| [docs/quickstart.md](docs/quickstart.md) | Clone → first incident in ~30 minutes (Q1) |
| [docs/demo-guide.md](docs/demo-guide.md) | Portfolio demo: scored bad-deployment + eval (P8) |
| [docs/connect-your-stack.md](docs/connect-your-stack.md) | Wire Alertmanager + Slack to self-hosted IP (Q2) |
| [docs/demo-app.md](docs/demo-app.md) | Bundled simulation as optional demo app (Q5) |
| [docs/swap-your-app.md](docs/swap-your-app.md) | Leave demo app off; wire your systems (Q6) |
| [docs/byo-llm.md](docs/byo-llm.md) | Bring your own Gemini key for self-host (Q7) |
| [docs/product-overview.md](docs/product-overview.md) | Product goal, closed loop, locked design decisions |

### Engineering reference

| Doc | Purpose |
| --- | --- |
| [docs/llm.md](docs/llm.md) | LLM providers, provenance, tool broker |
| [docs/scenarios.md](docs/scenarios.md) | Scenario runner (N1): baseline gate, FAILED vs scored |
| [docs/ground-truth.md](docs/ground-truth.md) | Evaluator-only GroundTruth schema + isolation (N2) |
| [docs/eval-metrics.md](docs/eval-metrics.md) | Operational metric formulas + RootCauseMatchSpec (N5) |
| [docs/operational-evaluation.md](docs/operational-evaluation.md) | Immutable OperationalEvaluation pin at RESOLVED (N6) |
| [docs/eval-pin-hook.md](docs/eval-pin-hook.md) | RESOLVED → evaluator hook; workers pass scenario_run_id only (N18) |
| [docs/postmortem-evaluation.md](docs/postmortem-evaluation.md) | PostmortemEvaluation pin at CLOSED + eval family (N7) |
| [docs/isolation.md](docs/isolation.md) | Isolation-integrity suite — GT never in investigation path (N8) |
| [docs/terraform.md](docs/terraform.md) | Terraform skeleton: VPC/EKS/RDS/S3/IAM/Secrets (O1) |
| [docs/helm.md](docs/helm.md) | Helm chart + per-env values schema (O2) |
| [docs/identity-irsa.md](docs/identity-irsa.md) | Namespaces + SAs + IRSA per privilege class (O3) |
| [docs/network-policies.md](docs/network-policies.md) | NetworkPolicies default-deny + allowlists (O4) |
| [docs/ingress.md](docs/ingress.md) | Ingress split: user/API OIDC vs webhooks (O5) |
| [docs/temporal-cloud.md](docs/temporal-cloud.md) | Temporal Cloud preferred; self-host fallback (O6) |
| [docs/helm-kind.md](docs/helm-kind.md) | kind/k3d Helm chart CI smoke (O7) |
| [docs/staging-eks.md](docs/staging-eks.md) | Staging EKS ephemeral apply/smoke/teardown (O8) |
| [docs/sim-baseline.md](docs/sim-baseline.md) | Sim health/ready baseline contract (E4) |
| [docs/git-standards.md](docs/git-standards.md) | Branching, commits, PRs (`main` / `dev`) |
| [docs/repo-layout.md](docs/repo-layout.md) | Monorepo packages ↔ deployables |
| [docs/local-compose.md](docs/local-compose.md) | Compose profiles (`core` / `evidence` / `simulation` / `full`) |
| [docs/db.md](docs/db.md) | Postgres schemas, roles, migrations, GT isolation |
| [docs/outbox.md](docs/outbox.md) | Transactional outbox + idempotency semantics |
| [docs/command-layer.md](docs/command-layer.md) | Shared domain commands (API + workers) |
| [docs/api.md](docs/api.md) | HTTP API local curl examples |
| [docs/alert-webhooks.md](docs/alert-webhooks.md) | Alert ingest: AM webhook (F1/F2) + CW adapter (F3) |
| [docs/evidence.md](docs/evidence.md) | Evidence producers + fingerprint dedup (G1) |
| [docs/auth.md](docs/auth.md) | Session identity (stub → OIDC contract) |
| [docs/temporal-queues.md](docs/temporal-queues.md) | Temporal task queues + privilege classes |
| [docs/unfinished-surfaces.md](docs/unfinished-surfaces.md) | Library-only / not-yet-HTTP surfaces (honest gates) |
| [openapi/openapi.json](openapi/openapi.json) | Published HTTP OpenAPI contract |

## Repository layout

| Path | Deployable / role |
| --- | --- |
| `api/` | `incidentpilot-api` (FastAPI) |
| `worker/` | `incidentpilot-worker` (Temporal + reasoning) |
| `remediation_worker/` | remediation queue + execute library (see temporal-queues) |
| `web/` | `incidentpilot-web` dashboard |
| `shared/` | shared domain library |
| `adapters/` | outbound integrations |
| `simulation/` | demo microservices |
| `scenario_runner/` | scenario runner (no GroundTruth) |
| `evaluator/` | evaluator (GroundTruth-isolated) |

Details: [docs/repo-layout.md](docs/repo-layout.md).

## Stack (summary)

| Layer | Choice |
| --- | --- |
| API / workers | Python, FastAPI |
| Workflow | Temporal |
| Domain DB | PostgreSQL (+ pgvector / FTS) |
| Blobs | S3 (MinIO locally) |
| Cache | Redis optional (cache only) |
| Local | Docker Compose |
| Cloud (optional) | AWS EKS, RDS, S3, Secrets Manager — ephemeral staging, not always-on |
| Observability | Prometheus, Alertmanager, Grafana, Loki, OpenTelemetry / Tempo |
| Integrations | Slack, GitHub (read), Alertmanager (+ CloudWatch later) |

Details and non-negotiables live in [docs/product-overview.md](docs/product-overview.md).

## Repository workflow

- Long-lived branches: `main` (always shippable), `dev` (integration)
- All work: **GitHub issue → task branch from `dev` → PR into `dev`**
- Ship verified slices: **PR `dev` → `main`**

See [docs/git-standards.md](docs/git-standards.md).

## Local development

Requires **Python 3.12+**.

```bash
git clone git@github.com:level-init/incidentpilot.git
cd incidentpilot
git checkout dev

make bootstrap   # creates .venv + installs ruff, mypy, pytest
make lint        # ruff check + format check + mypy
make test        # pytest suite (Postgres-dependent tests may skip)
make format      # auto-fix lint + format (optional)
```

License: [Apache-2.0](LICENSE). Security reports: [SECURITY.md](SECURITY.md).
Contributing: [CONTRIBUTING.md](CONTRIBUTING.md).

| Target | Purpose |
| --- | --- |
| `make bootstrap` | Create `.venv` and install `requirements-dev.txt` |
| `make lint` | Ruff lint + format check + mypy |
| `make format` | Apply ruff fixes / format |
| `make typecheck` | mypy only |
| `make test` | pytest suite (domain, remedia, eval, MCP, …) |
| `make compose-core` | Start `core` infra (Postgres, Temporal, local S3 + buckets) |
| `make compose-full` | Start all profiles (includes optional Redis) |
| `make compose-down` | Stop compose services |
| `make compose-config` | Validate compose YAML for `PROFILE` (default `core`) |
| `make migrate` | Apply SQL migrations (`domain` / `scenarios` / `eval` + roles) |
| `make db-verify-isolation` | Prove GroundTruth denied for `ip_app` / `ip_runner` |
| `make test-isolation` | N8 isolation suite (static + pytest + sim contract); required for scored runs |
| `make verify-local-infra` | Temporal UI + local S3 put/get smoke |
| `make temporal-queue-smoke` | Workers subscribe to general / evidence / remediation |
| `make sim-happy-path` | Curl sim-gateway checkout happy path (`:8100`) |
| `make sim-contract-scan` | Fail if sim exposes GT / root-cause cheat routes |
| `make test-sim-contract` | Contract pytest + scan (E6; CI `sim-contract` job) |
| `make sim-baseline-gate` | All sim `/healthz` + gateway `/readyz` |
| `make sim-traffic` | Baseline load (`DURATION=60` `RPS=1`) |
| `make sim-inject` | Fault injectors (`ARGS='activate bad_deploy'`) |
| `make obs-smoke` | Prom / Loki / Tempo / Grafana / Alertmanager health |
| `make openapi-export` | Write `openapi/openapi.json` from FastAPI app |
| `make api-run` | Run local API on :8000 (`Bearer local-dev`) |
| `make web-dev` | Next.js dashboard on :3000 (M1; needs API) |

### Compose profiles

```bash
cp .env.example .env    # optional; never commit .env
make compose-core       # postgres + temporal + local S3 (Silo) + bucket init
docker compose --profile core --profile redis up -d   # optional cache
make compose-up PROFILE=evidence
make compose-full
```

Details and local ports: [docs/local-compose.md](docs/local-compose.md).
DB roles / GT isolation: [docs/db.md](docs/db.md). Tool config: `pyproject.toml`.

```bash
make compose-core
make migrate
make db-verify-isolation
make verify-local-infra
```
