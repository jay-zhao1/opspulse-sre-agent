# Evaluation methodology and results

## Question

Does giving the model tools (logs, metrics, deployments, dependencies, runbooks,
past incidents) produce better root-cause analysis than asking the same model
to diagnose from the incident description alone?

## Setup

* **Scenarios**: the eight fault scenarios in
  [FAULT_SIMULATION.md](FAULT_SIMULATION.md), each with ground truth (category,
  accepted root-cause services, key terms, key signals).
* For each scenario × repetition the runner creates a fresh **evaluation
  incident** containing only the alert symptoms (title, description, service,
  affected services, severity, start time). Ground truth is never in the prompt.
* **Direct-LLM baseline**: one LLM call with the incident description and an
  instruction that no tools or telemetry are available. Same output schema.
* **Tool-enabled agent**: the full LangGraph agent with the same LLM provider,
  the same incident, a tool budget (default 14) and max iterations (default 8).
* **Repetitions** (default 3) and optional **tool failure injection** to test
  robustness.
* Code: `backend/app/evaluation/runner.py` and `scoring.py`. Start from the UI
  (*Evaluation → New evaluation run*) or `POST /api/evaluation/runs`.

## Metrics

| Metric | Definition |
|---|---|
| Root-cause accuracy | Predicted category equals the ground-truth category **and** predicted service is one of the accepted services. If the model answers category `other`, the text is mapped to a category by keyword patterns (recorded as `category_inferred_from_text`). |
| Diagnosis quality score (0–1) | 0.5 × category match + 0.25 × service match + 0.25 × fraction of scenario key terms present in the root-cause text. |
| Evidence validity | Fraction of evidence IDs cited by the report that exist for that investigation (computed by the report validator before stripping invalid ones). n/a when nothing is cited. |
| Evidence coverage | Fraction of the scenario's key signals (e.g. "logs: order-service: QueuePool limit") that appear in evidence the report cites. Measures whether conclusions are backed by the right data, not just any data. |
| Tool success rate | Successful tool executions ÷ all executions except duplicates (validation and budget rejections count as failures). Retries that eventually succeed count as success. |
| Tool calls | Executions counted against the budget. |
| Latency | Wall-clock time of the investigation (mean, p50, p95). |
| Tokens, cost | From the provider's usage metadata in AI Mode. In Demo Mode, estimated as characters ÷ 4 of the exact prompts and responses, priced at the configured Gemini model (`backend/app/services/pricing.py`). |
| Accuracy std | Standard deviation of per-repetition accuracy, to show run-to-run variance. |

Results are stored per run (`evaluation_results`), aggregated by mode and by
scenario, shown on the Evaluation page and exportable as CSV or JSON.

## Results (actual run, Demo Mode)

Run `f8b12f2e`, 2026-12-18, Docker Compose stack: 8 scenarios × 3 repetitions ×
2 modes = 48 investigations, tool budget 14, injected tool failure rate 0.1.
Raw data: [results/demo-eval-run.csv](results/demo-eval-run.csv),
[results/demo-eval-run.json](results/demo-eval-run.json).

| Metric | Tool-enabled agent (n=24) | Direct-LLM baseline (n=24) |
|---|---|---|
| Root-cause accuracy | **100%** | 50% |
| Diagnosis quality | **0.953** | 0.453 |
| Evidence validity | 100% | n/a |
| Evidence coverage | 92% | 0% |
| Tool success rate | 100% | n/a |
| Avg tool calls | 10.1 | 0 |
| Latency mean / p50 / p95 | 456 / 399 / 977 ms | 6 / 6 / 7 ms |
| Avg input / output tokens (est.) | 11,736 / 2,730 | 440 / 256 |
| Avg est. cost per incident | $0.0103 | $0.0008 |
| Accuracy std across repetitions | 0.000 | 0.000 |

Per scenario:

| Scenario | Agent accuracy | Agent diagnosis | Agent coverage | Agent tool calls | Baseline accuracy | Baseline predicted |
|---|---|---|---|---|---|---|
| memory_leak | 100% | 1.000 | 100% | 9 | 100% | memory_leak |
| redis_timeout | 100% | 1.000 | 100% | 12 | 0% | cpu_saturation |
| bad_deployment | 100% | 0.938 | 100% | 6 | 100% | bad_deployment |
| cpu_saturation | 100% | 0.875 | 100% | 9 | 100% | cpu_saturation |
| db_pool_exhaustion | 100% | 0.938 | 100% | 11 | 0% | network_latency_packet_loss |
| downstream_failure | 100% | 1.000 | 67% | 11 | 0% | bad_deployment |
| kafka_consumer_lag | 100% | 0.938 | 100% | 9 | 100% | kafka_consumer_lag |
| network_packet_loss | 100% | 0.938 | 67% | 14 (budget exhausted) | 0% | other |

### How to read this

* **The pattern is the expected one.** The baseline gets the scenarios where the
  alert text names the cause's symptom on the right service (memory, CPU, a
  recent release, consumer lag). It fails exactly where the alerting service is
  not the root cause (Redis behind user-service, order-service behind checkout,
  fraud-service behind payment) or where the description is misleading
  ("the DB team says the database looks fine"). Finding those requires
  following the dependency graph and reading telemetry.
* **This is not an LLM benchmark.** In Demo Mode both modes use the same
  deterministic, rule-based reasoning engine, and that engine and the scenarios
  were written by the same author. 100% agent accuracy therefore shows that the
  pipeline works (tools return the right evidence, the agent follows it,
  reports cite it and are scored correctly); it says nothing about how well a
  real model reasons. Variance is zero because the engine is deterministic.
* **Cost and tokens are estimates** in Demo Mode, computed from real prompt
  sizes at Gemini 2.5 Flash list prices. The agent uses about 25× more tokens
  than the baseline; the cost per incident is still about one cent at that
  price.
* **Robustness**: with 10% of tool attempts failing, retries recovered every
  call (tool success 100% after retries); each execution records its attempt
  count in the trace.

## Running it in AI Mode

1. Set `AGENT_MODE=ai` and `GEMINI_API_KEY` and restart.
2. *Evaluation → New evaluation run*, 3 or more repetitions.
3. Export CSV/JSON. Token counts and cost now come from Gemini's
   `usage_metadata`, and accuracy std across repetitions becomes meaningful.

No AI Mode results are included in this repository because no API key was
available while building it. The Gemini integration is covered by tests with a
mocked client (`backend/tests/test_gemini.py`), not by live calls.

## Threats to validity

* Eight synthetic scenarios are a small, author-designed set; a real
  evaluation needs incidents written by other people, ideally from real
  postmortems.
* Ground-truth categories come from a fixed taxonomy; a correct diagnosis that
  uses different words can be mis-scored (mitigated by text-to-category mapping,
  which is recorded per result).
* Key-term scoring rewards vocabulary overlap, not reasoning quality. An
  LLM-as-judge or human review would be a better diagnosis-quality measure.
* The baseline gets the same one-shot schema but no chance to ask questions;
  a stronger baseline would be the same agent with tools disabled but allowed
  to reason over several turns.
