# Fault simulation guide

OpsPulse ships a deterministic simulator so the agent has realistic,
internally consistent data to investigate without a real production system.
Everything lives in `backend/app/simulation/`.

## What is simulated

* **Topology** (`topology.py`): 17 services (gateway, checkout, payment, fraud,
  order, inventory, user, catalog, search, recommendation, notification, three
  Postgres databases, Redis, Kafka, an external email provider) and 25 typed
  dependency edges (http, grpc, sql, cache, kafka).
* **Baseline telemetry** (`generator.py`): for every service, golden-signal
  metrics (request rate, error rate, p50/p99 latency, CPU, memory) plus
  kind-specific metrics (DB connections, Redis latency, consumer lag, packet loss,
  and so on) and normal INFO/WARN/DEBUG log lines. Seven days of 10-minute
  background points plus 2-minute points and per-minute logs around each
  scenario window (−180 to +60 minutes).
* **Scenario effects**: each scenario adds metric effects (step, ramp,
  sawtooth, spike), log lines with real-looking signatures, deployments, and
  **distractors**: unrelated deploys, blips on other services, misleading log
  lines. Symptoms propagate along the dependency graph, so the alerting service
  is often not the root cause.
* **Knowledge base** (`knowledge_docs.py`): 10 runbooks, service docs, a
  failure-patterns guide and 8 historical incident reports and postmortems,
  some deliberately misleading (similar symptoms, different cause).
* **Determinism**: a fixed seed (`SIMULATION_SEED`, default 42) and a time
  anchor make every reseed identical relative to "now".

## The eight scenarios

| Key | Alert (what the agent sees) | Ground-truth root cause | Distractors |
|---|---|---|---|
| `db_pool_exhaustion` | P1 "Checkout failing to place orders" on checkout-service | order-service connection pool exhausted by a long-transaction export job | unrelated catalog-service deploy 18 min before; checkout errors are a symptom |
| `memory_leak` | P3 "Recommendations intermittently unavailable" | recommendation-service v1.12.0 cache without eviction → OOMKilled restarts | short search CPU blip, unrelated user-service deploy |
| `cpu_saturation` | P2 "Search latency above 5 seconds" | search-service CPU saturated by crawler leading-wildcard queries | unrelated user-service deploy 40 min before |
| `bad_deployment` | P1 "Spike in checkout 500 errors" | checkout-service v2.14.0 serializer regression (KeyError) | email-provider slowness, Redis latency blip |
| `redis_timeout` | P2 "Login and product pages slow with intermittent 504s" on user-service | redis-cache blocked by `KEYS session:*` cron, maxclients reached | higher DB load on postgres-users/inventory (fallback effect) |
| `downstream_failure` | P1 "Payments failing at checkout" on checkout-service | fraud-service outage → payment-service circuit breaker opens | payment-service config deploy 2 h before |
| `kafka_consumer_lag` | P3 "Order confirmation emails delayed 30+ minutes" | notification-service rebalance loop after `max.poll.records=2000` | Kafka brokers healthy, email-provider slightly slower, unrelated search deploy |
| `network_packet_loss` | P2 "Inventory checks timing out" ("DB team says postgres-inventory looks fine") | ~8% packet loss in zone us-central1-b between inventory-service and its DB | DB connection timeouts look like a database problem |

Each scenario also defines `key_terms` and `key_signals` (which logs, metrics,
deployments or dependency facts prove the cause). The evaluator uses them to
score evidence coverage. The incident created from a scenario contains only
the symptoms; the scenario key is stored in a hidden column and is never sent
to the agent or shown to Viewers.

## Triggering faults

* **UI**: *Incidents → Simulate alert*, pick a scenario. This creates a new
  incident from the scenario's alert, pointing at the seeded telemetry window.
* **API**: `POST /api/simulation/alerts {"scenario_key": "redis_timeout"}`
  (Engineer or Admin).
* **Alertmanager-style webhook**: `POST /api/alerts/webhook` with
  `{"alerts":[{"labels":{"alertname":"...","service":"checkout-service","severity":"critical"},"annotations":{"summary":"..."},"startsAt":"..."}]}`.
* **Ground truth** for engineers: `GET /api/simulation/scenarios`.
* **Seeded incidents**: `INC-1001`…`INC-1008` (one per scenario; those older
  than 30 hours are pre-marked resolved but can still be investigated).

## Tool failure injection (chaos)

Admins can set `tool_failure_injection_rate` (0–0.9) in *Settings → Agent* or
per evaluation run. Each tool attempt then fails with a transient error at that
rate, exercising retries, backoff and error reporting. Failed calls appear in
the trace with their attempt count.

## Reseeding

```bash
cd backend
python -m app.simulation.seed --reset     # truncates and regenerates everything, anchored to now
```

The API also seeds automatically on first start when `SEED_ON_STARTUP=true`
(the default in Docker Compose). Seeding takes about 3 seconds and creates
about 169k metric points, 20k log lines, 25 deployments, 16 incidents and
36 knowledge documents (156 chunks).

## Adding a scenario

1. Add a `Scenario` to `SCENARIOS` in `scenarios.py`: alert text, incident and
   root-cause services, `metric_effects`, `log_effects`, `deployments`,
   `key_signals`, `key_terms`, `distractors`, and a `hours_ago` slot that
   doesn't overlap other windows.
2. If it is a new failure category, add a `FailurePattern` in
   `backend/app/agent/patterns.py` (log signatures, metric signals, checks,
   actions) so the Demo-Mode reasoner can recognise it, and a runbook in
   `knowledge_docs.py`.
3. Reseed and run `pytest tests/test_agent.py`; the scenario test is
   parametrised over every scenario.
