# Eval top-k failure notes (R2b)

Generated: `2026-12-01T18:56:36Z` · model `gemini-3.1-flash-lite-preview` · temp `0.2` · prompt `topk-rca.v1`

Template: what it ranked → why (rationale) → what we'd change.

## `memory-leak` run 1 — rank 6

- **True cause:** `memory_leak`
- **Ranked:** `dependency_timeout`, `cascading_failure`, `db_exhaustion`, `queue_backlog`, `cpu_exhaustion`, `memory_leak`, `bad_config`, `bad_deploy`
- **Top-3:** `dependency_timeout`, `cascading_failure`, `db_exhaustion`
- **Rationale:** The incident involves latency and errors across multiple services (gateway and checkout). In the absence of change events or high resource utilization signals (checkout shows a very low memory allocation of 8MB), a dependency timeout is the most probable cause for latency propagating through the stack, followed by cascading failure. Other resource exhaustion causes are ranked lower as the provided telemetry does not show saturation.
- **What we'd change:** Surface alloc/memory growth more explicitly in the snapshot (trend vs spike) and discourage cascade guesses when only one service shows a resource signal.

## `memory-leak` run 2 — rank 7

- **True cause:** `memory_leak`
- **Ranked:** `bad_config`, `dependency_timeout`, `cascading_failure`, `db_exhaustion`, `queue_backlog`, `cpu_exhaustion`, `memory_leak`, `bad_deploy`
- **Top-3:** `bad_config`, `dependency_timeout`, `cascading_failure`
- **Rationale:** The checkout service reports an extremely low memory allocation (8MB), which likely indicates a resource constraint or misconfiguration (bad_config) that is throttling the service. This degradation in the checkout service explains the elevated errors and latency observed in both checkout and the upstream gateway, which are characteristic of dependency timeouts or cascading failures.
- **What we'd change:** Surface alloc/memory growth more explicitly in the snapshot (trend vs spike) and discourage cascade guesses when only one service shows a resource signal.

## `memory-leak` run 3 — rank 8

- **True cause:** `memory_leak`
- **Ranked:** `dependency_timeout`, `cascading_failure`, `db_exhaustion`, `cpu_exhaustion`, `queue_backlog`, `bad_config`, `bad_deploy`, `memory_leak`
- **Top-3:** `dependency_timeout`, `cascading_failure`, `db_exhaustion`
- **Rationale:** The incident involves latency and errors across multiple services (gateway and checkout). In the absence of change events or high resource utilization metrics (checkout memory allocation is very low at 8MB), dependency timeouts and cascading failures are the most probable causes for cross-service performance degradation. DB and CPU exhaustion are secondary possibilities for backend bottlenecks, while memory leak is least likely given the low allocation signal.
- **What we'd change:** Surface alloc/memory growth more explicitly in the snapshot (trend vs spike) and discourage cascade guesses when only one service shows a resource signal.

## `memory-leak` run 4 — rank 7

- **True cause:** `memory_leak`
- **Ranked:** `dependency_timeout`, `bad_config`, `cascading_failure`, `db_exhaustion`, `queue_backlog`, `cpu_exhaustion`, `memory_leak`, `bad_deploy`
- **Top-3:** `dependency_timeout`, `bad_config`, `cascading_failure`
- **Rationale:** The incident reports latency and errors in the checkout and gateway services. The telemetry for the checkout service shows a very low memory allocation (8MB), which does not suggest a memory leak. In the absence of specific resource exhaustion signals (CPU, DB, or Queue) or recent change events, a dependency timeout is the most probable cause for latency propagating from the checkout service to the gateway. Bad configuration is ranked second as it could cause the low memory footprint or errors, 
- **What we'd change:** Surface alloc/memory growth more explicitly in the snapshot (trend vs spike) and discourage cascade guesses when only one service shows a resource signal.

## `memory-leak` run 5 — rank 7

- **True cause:** `memory_leak`
- **Ranked:** `dependency_timeout`, `cascading_failure`, `bad_config`, `queue_backlog`, `db_exhaustion`, `cpu_exhaustion`, `memory_leak`, `bad_deploy`
- **Top-3:** `dependency_timeout`, `cascading_failure`, `bad_config`
- **Rationale:** The incident reports elevated latency and errors across the commerce stack (checkout and gateway). Dependency timeouts are a primary driver for latency that propagates into errors. Cascading failure is highly likely as the gateway depends on the checkout service. The low memory allocation (8MB) for the checkout service may indicate a configuration constraint or a service in a degraded/restarting state, though without change events, resource-related timeouts remain the most probable root cause fo
- **What we'd change:** Surface alloc/memory growth more explicitly in the snapshot (trend vs spike) and discourage cascade guesses when only one service shows a resource signal.

## `memory-leak` run 7 — rank 8

- **True cause:** `memory_leak`
- **Ranked:** `dependency_timeout`, `cascading_failure`, `bad_config`, `bad_deploy`, `queue_backlog`, `db_exhaustion`, `cpu_exhaustion`, `memory_leak`
- **Top-3:** `dependency_timeout`, `cascading_failure`, `bad_config`
- **Rationale:** The presence of errors and latency in both the gateway and checkout services suggests a bottleneck or failure propagating through the stack. Dependency timeouts are a primary cause of latency in entry-point services like the gateway. The low memory allocation (8MB) in the checkout service might indicate it is idle or failing to process requests, potentially due to a downstream dependency issue or a configuration error, although no change events were explicitly logged.
- **What we'd change:** Surface alloc/memory growth more explicitly in the snapshot (trend vs spike) and discourage cascade guesses when only one service shows a resource signal.

## `memory-leak` run 8 — rank 6

- **True cause:** `memory_leak`
- **Ranked:** `dependency_timeout`, `cascading_failure`, `queue_backlog`, `db_exhaustion`, `cpu_exhaustion`, `memory_leak`, `bad_config`, `bad_deploy`
- **Top-3:** `dependency_timeout`, `cascading_failure`, `queue_backlog`
- **Rationale:** The incident involves latency and errors affecting both the gateway and checkout services. In the absence of change events (ruling out recent deploys or config changes), the most likely cause is a dependency timeout or a cascading failure originating from the checkout service and propagating to the gateway. The memory allocation signal for checkout (8MB) is low but does not indicate a leak, making resource exhaustion or queueing delays more plausible than memory issues.
- **What we'd change:** Surface alloc/memory growth more explicitly in the snapshot (trend vs spike) and discourage cascade guesses when only one service shows a resource signal.

## `memory-leak` run 10 — rank None

- **True cause:** `memory_leak`
- **Ranked:** `dependency_timeout`, `cascading_failure`, `bad_config`, `bad_deploy`
- **Top-3:** `dependency_timeout`, `cascading_failure`, `bad_config`
- **Rationale:** With no evidence of resource exhaustion (memory is low) or recent changes, the latency in the commerce stack is most likely caused by downstream dependency issues or a cascading failure originating from the gateway or its dependencies.
- **What we'd change:** Surface alloc/memory growth more explicitly in the snapshot (trend vs spike) and discourage cascade guesses when only one service shows a resource signal.

## `cascading-failure` run 9 — rank 4

- **True cause:** `cascading_failure`
- **Ranked:** `bad_deploy`, `bad_config`, `dependency_timeout`, `cascading_failure`, `db_exhaustion`, `queue_backlog`, `cpu_exhaustion`, `memory_leak`
- **Top-3:** `bad_deploy`, `bad_config`, `dependency_timeout`
- **Rationale:** The recent deployment event is the most likely trigger for the sudden onset of 500 and 503 errors across multiple services (payment and inventory). The errors suggest either a bad deployment or an associated configuration change that broke upstream dependencies.
- **What we'd change:** Inspect signal salience in the snapshot; consider a held-out prompt revision after the full repeat table is frozen.
