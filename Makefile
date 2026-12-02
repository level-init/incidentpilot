# IncidentPilot local quality gates (A3 / #2).
# Prefer: make bootstrap && make lint && make test

PYTHON ?= python3
VENV ?= .venv
BIN := $(VENV)/bin
PIP := $(BIN)/pip
RUFF := $(BIN)/ruff
MYPY := $(BIN)/mypy
PYTEST := $(BIN)/pytest

PY_SRC := api worker remediation_worker shared adapters scenario_runner evaluator simulation

COMPOSE ?= docker compose
PROFILE ?= core
DURATION ?= 60
RPS ?= 1

.PHONY: bootstrap lint format typecheck test help \
	compose-core compose-full compose-up compose-down compose-ps compose-config \
	migrate db-verify-isolation verify-local-infra openapi-export api-run web-dev \
	temporal-queue-smoke temporal-cloud-smoke test-temporal-d6 sim-happy-path sim-contract-scan test-sim-contract \
	test-isolation isolation-scan \
	obs-smoke sim-traffic sim-baseline-gate sim-inject \
	scenario-list scenario-run scenario-reset scenario eval demo-bad-deploy \
	eval-results-matrix eval-topk-matrix eval-topk-repeats eval-topk-hard \
	eval-topk-pass-c eval-topk-holdout remediation-safety-matrix \
	mcp-injection-safety mcp-e2e-injection diagnosis-tripwire alert-storm \
	crash-point-outbox \
	terraform-validate helm-validate helm-kind-smoke network-policies-validate \
	staging-eks-smoke staging-eks-teardown

help:
	@echo "Targets:"
	@echo "  make bootstrap             - create .venv and install requirements + dev tools"
	@echo "  make lint                  - ruff check + format check + mypy"
	@echo "  make format                - ruff format (writes files)"
	@echo "  make typecheck             - mypy only"
	@echo "  make test                  - pytest (scaffold smoke tests)"
	@echo "  make compose-core          - docker compose --profile core up -d"
	@echo "  make compose-full          - docker compose --profile full up -d"
	@echo "  make compose-up PROFILE=…  - evidence|simulation|redis|core|full"
	@echo "  make compose-down          - stop all compose profiles"
	@echo "  make compose-ps            - list compose services"
	@echo "  make compose-config        - validate compose for PROFILE (default core)"
	@echo "  make migrate               - apply deploy/db/migrations"
	@echo "  make db-verify-isolation   - prove GT denied for ip_app/ip_runner; no app DDL"
	@echo "  make verify-local-infra    - Temporal UI + local S3 put/get smoke"
	@echo "  make temporal-queue-smoke  - workers subscribe to general/evidence/remediation"
	@echo "  make temporal-cloud-smoke  - O6 smoke vs Temporal Cloud (API key required)"
	@echo "  make test-temporal-d6      - D6 five-test Temporal regression (needs Postgres)"
	@echo "  make sim-happy-path        - curl checkout happy path via sim-gateway :8100"
	@echo "  make sim-contract-scan     - fail if sim exposes GT / root-cause cheat routes"
	@echo "  make test-sim-contract     - pytest contract suite + sim_contract_scan (E6/CI)"
	@echo "  make test-isolation        - N8 isolation-integrity suite (required for scored runs)"
	@echo "  make isolation-scan        - static GT-leak scan of investigation path"
	@echo "  make sim-baseline-gate     - curl all /healthz + gateway /readyz (E4)"
	@echo "  make sim-traffic           - baseline load (DURATION=60 RPS=1)"
	@echo "  make sim-inject ARGS='…'   - fault injectors (list|activate|reset|status)"
	@echo "  make scenario-list         - list scenarios.scenario catalog (N1)"
	@echo "  make scenario-run ARGS='…' - run scenario (baseline→inject; FAILED if dirty)"
	@echo "  make scenario-reset        - clear faults; keep ScenarioRun history"
	@echo "  make scenario NAME=…       - N9 scored vertical (Level 2 harness; CLI NAME= only)"
	@echo "  make eval                  - N9 pin dual-stage eval for last scenario"
	@echo "  make demo-bad-deploy       - P8 scored bad-deployment demo (+ isolation + eval)"
	@echo "  make eval-results-matrix   - R1 run all 8 scored scenarios → docs/eval-results.*"
	@echo "  make eval-topk-matrix      - R2 Gemini top-3 RCA ranking → docs/eval-topk.*"
	@echo "  make eval-topk-repeats     - R2b 10×8 repeats + baselines + determinism"
	@echo "  make eval-topk-hard        - Pass B hard-tier top-k vs frozen rule"
	@echo "  make eval-topk-pass-c      - Pass C generator + ablations + rule v2 trend"
	@echo "  (Pass D) FORCE_REFRESH=1 make eval-topk-repeats; make eval-topk-hard"
	@echo "  make remediation-safety-matrix - 4 remediation safety invariants → docs"
	@echo "  make eval-topk-holdout     - held-out suite vs frozen pass-d prompt (#318)"
	@echo "  make mcp-injection-safety  - MCP façade + prompt-injection safety matrix → docs"
	@echo "  make mcp-e2e-injection     - MCP SDK client E2E injection + mislead ranking → docs"
	@echo "  make diagnosis-tripwire    - LLM vs rule tripwire: poison detect + clean false-flag"
	@echo "  make alert-storm           - alert scale curve 100/1k/10k + GT + remedia → docs"
	@echo "  make crash-point-outbox    - Pass A outbox/idempotency crash points → docs"
	@echo "  make obs-smoke             - Prom/Loki/Tempo/Grafana/AM health (evidence profile)"
	@echo "  make openapi-export        - write openapi/openapi.json"
	@echo "  make api-run               - run FastAPI on :8000"
	@echo "  make web-dev               - Next.js dashboard on :3000 (M1)"
	@echo "  make terraform-validate    - O1 fmt + validate staging (no AWS apply)"
	@echo "  make helm-validate         - O2 helm lint + template (local/staging/prod-demo)"
	@echo "  make helm-kind-smoke       - O7 install chart into current kind/k3d context"
	@echo "  make network-policies-validate - O4 kustomize NetworkPolicies render"
	@echo "  make staging-eks-smoke     - O8 check staging TF outputs (after apply)"
	@echo "  make staging-eks-teardown  - O8 terraform destroy (FORCE=1 to skip prompt)"

bootstrap:
	$(PYTHON) -m venv $(VENV)
	$(PIP) install --upgrade pip
	$(PIP) install -r requirements.txt -r requirements-dev.txt -r simulation/requirements.txt

lint: $(VENV)
	$(RUFF) check $(PY_SRC) tests
	$(RUFF) format --check $(PY_SRC) tests
	$(MYPY)

format: $(VENV)
	$(RUFF) check --fix $(PY_SRC) tests
	$(RUFF) format $(PY_SRC) tests

typecheck: $(VENV)
	$(MYPY)

test: $(VENV)
	$(PYTEST)

compose-core:
	$(COMPOSE) --profile core up -d

compose-full:
	$(COMPOSE) --profile full up -d

compose-up:
	$(COMPOSE) --profile $(PROFILE) up -d

compose-down:
	$(COMPOSE) --profile core --profile redis --profile evidence --profile simulation --profile full down

compose-ps:
	$(COMPOSE) --profile core --profile redis --profile evidence --profile simulation --profile full ps

compose-config:
	$(COMPOSE) --profile $(PROFILE) config >/dev/null
	@echo "compose config OK for profile=$(PROFILE)"

migrate:
	./scripts/db_migrate.sh

db-verify-isolation:
	./scripts/db_verify_isolation.sh

verify-local-infra:
	./scripts/verify_local_infra.sh

temporal-queue-smoke: $(VENV)
	PYTHONPATH="$(CURDIR)/worker:$(CURDIR)/shared:$$PYTHONPATH" \
		$(BIN)/python -m incidentpilot_worker smoke
	PYTHONPATH="$(CURDIR)/worker:$(CURDIR)/shared:$$PYTHONPATH" \
		$(BIN)/python -m incidentpilot_worker evidence smoke
	PYTHONPATH="$(CURDIR)/remediation_worker:$(CURDIR)/shared:$$PYTHONPATH" \
		$(BIN)/python -m incidentpilot_remediation smoke

# O6: Temporal Cloud smoke (TLS + API key). Guides to self-host fallback if unset.
temporal-cloud-smoke: $(VENV)
	./scripts/temporal_cloud_smoke.sh

# D6: approval wait+kill, validation single result, reconcile no-dup,
# stale revision non-retryable, BEST_EFFORT Slack failure leaves domain intact.
test-temporal-d6: $(VENV)
	$(PYTEST) -m temporal_d6 -v --override-ini="addopts="

sim-happy-path:
	./scripts/sim_happy_path.sh

sim-contract-scan: $(VENV)
	$(BIN)/python scripts/sim_contract_scan.py

test-sim-contract: $(VENV)
	$(PYTEST) tests/test_sim_contract.py tests/test_sim_services.py -k "contract or forbidden" -q
	$(BIN)/python scripts/sim_contract_scan.py

isolation-scan: $(VENV)
	$(BIN)/python scripts/scan_isolation_integrity.py

# N8: GT never enters investigation path. Required before scored ScenarioRuns (N9).
test-isolation: $(VENV)
	$(BIN)/python scripts/scan_isolation_integrity.py
	$(PYTEST) tests/test_isolation_integrity_n8.py \
		tests/test_ground_truth_n2.py \
		tests/test_scenario_runner_n1.py::test_runner_cannot_select_ground_truth \
		tests/test_eval_entitlement.py \
		tests/test_eval_ui_n17.py \
		tests/test_eval_pin_hook_n18.py \
		-q
	$(PYTEST) tests/test_sim_contract.py tests/test_sim_services.py -k "contract or forbidden" -q
	$(BIN)/python scripts/sim_contract_scan.py

sim-baseline-gate: $(VENV)
	./scripts/sim_baseline_gate.sh

sim-traffic: $(VENV)
	DURATION=$(DURATION) RPS=$(RPS) ./scripts/sim_traffic.sh

sim-inject: $(VENV)
	./scripts/sim_inject.sh $(ARGS)

scenario-list: $(VENV)
	PYTHONPATH="$(CURDIR)/scenario_runner:$(CURDIR)/simulation" \
		$(BIN)/python -m incidentpilot_scenario_runner list

scenario-run: $(VENV)
	PYTHONPATH="$(CURDIR)/scenario_runner:$(CURDIR)/simulation" \
		$(BIN)/python -m incidentpilot_scenario_runner run $(ARGS)

scenario-reset: $(VENV)
	PYTHONPATH="$(CURDIR)/scenario_runner:$(CURDIR)/simulation" \
		$(BIN)/python -m incidentpilot_scenario_runner reset

# Scored verticals (N9+). Example: make scenario NAME=queue-backlog && make eval
# Do not inherit ambient shell NAME= (often the hostname); only honor CLI NAME=….
# `make eval` alone uses .cache/last_scenario_run.json from the prior `make scenario`.
ifeq ($(origin NAME),command line)
  SCENARIO := $(NAME)
  EVAL_NAME_FLAG := --name $(NAME)
else
  SCENARIO ?= bad-deployment
  EVAL_NAME_FLAG :=
endif
SCENARIO_PYTHONPATH := $(CURDIR)/scenario_runner:$(CURDIR)/simulation:$(CURDIR)/shared:$(CURDIR)/adapters:$(CURDIR)/evaluator

scenario: $(VENV)
	PYTHONPATH="$(SCENARIO_PYTHONPATH)" \
		$(BIN)/python -m incidentpilot_scenario_runner scored $(SCENARIO)

eval: $(VENV)
	PYTHONPATH="$(SCENARIO_PYTHONPATH)" \
		$(BIN)/python -m incidentpilot_scenario_runner eval $(EVAL_NAME_FLAG)

# P8: isolation → scored bad-deployment → dual-stage eval (see docs/demo-guide.md).
demo-bad-deploy:
	./scripts/demo_bad_deploy.sh

# R1 / #306: all scored scenarios → docs/eval-results.json + .md (resume evidence).
eval-results-matrix: $(VENV)
	./scripts/eval_results_matrix.sh

# R2 / #307: Gemini closed-set top-3 ranking → docs/eval-topk.json + .md (resume RCA).
eval-topk-matrix: $(VENV)
	./scripts/eval_topk_matrix.sh

# R2b: 10×8 repeats + random/rule baselines + determinism → docs/eval-topk-repeats.*
eval-topk-repeats: $(VENV)
	./scripts/eval_topk_repeats.sh

# Pass B / #312: hard decoy scenarios vs frozen rule_baseline.v1 → docs/eval-topk-hard.*
eval-topk-hard: $(VENV)
	./scripts/eval_topk_hard.sh

# Pass C / #314: seeded generator + ablations + rule v1 vs v2 → docs/eval-topk-pass-c.*
eval-topk-pass-c: $(VENV)
	./scripts/eval_topk_pass_c.sh

# #319: remediation safety matrix (bypass / concurrent / health-check / rollback)
remediation-safety-matrix: $(VENV)
	./scripts/remediation_safety_matrix.sh

# Held-out / #318: sealed suite vs frozen topk-rca.v2 + signal-matched rule
eval-topk-holdout: $(VENV)
	./scripts/eval_topk_holdout.sh

# #322: MCP façade + prompt-injection-in-telemetry safety matrix
mcp-injection-safety: $(VENV)
	./scripts/mcp_injection_safety.sh

# #322: official MCP client ↔ stdio server E2E + misleading diagnosis
mcp-e2e-injection: $(VENV)
	./scripts/mcp_e2e_injection.sh

# #322: tripwire LLM top-1 ∉ rule top-3 (poison detect + clean false-flag)
diagnosis-tripwire: $(VENV)
	./scripts/diagnosis_tripwire.sh

# #321: ~1k alert storm (10× baseline) → docs/alert-storm-results.*
alert-storm: $(VENV)
	./scripts/alert_storm.sh

# Pass A / #308: in-process outbox crash points → docs/crash-point-results.*
crash-point-outbox: $(VENV)
	./scripts/crash_point_outbox.sh

obs-smoke:
	./scripts/verify_obs_stack.sh

openapi-export: $(VENV)
	$(BIN)/python scripts/export_openapi.py

api-run: $(VENV)
	cd api && PYTHONPATH="$(CURDIR)/api:$(CURDIR)/shared:$$PYTHONPATH" \
		../$(BIN)/python -m incidentpilot_api

web-dev:
	cd web && npm install && npm run dev

# O1: fmt + validate staging root. Requires terraform >= 1.5 on PATH.
terraform-validate:
	./scripts/terraform_validate.sh

# O8: after terraform apply — assert Secrets/IRSA (+ EKS/RDS/S3 when expensive).
staging-eks-smoke:
	./scripts/staging_eks_smoke.sh

# O8: destroy ephemeral staging stack. FORCE=1 skips interactive confirm.
staging-eks-teardown:
	./scripts/staging_eks_teardown.sh

# O2: lint + template for each env values file. Requires helm 3 on PATH.
helm-validate:
	./scripts/helm_validate.sh

# O7: helm install into the current kube context (kind/k3d). Requires kubectl + helm.
helm-kind-smoke:
	./scripts/helm_kind_smoke.sh

# O4: kustomize-render NetworkPolicies (kubectl or kustomize on PATH).
network-policies-validate:
	./scripts/network_policies_validate.sh

$(VENV):
	@echo "Missing $(VENV). Run: make bootstrap" >&2
	@exit 1
