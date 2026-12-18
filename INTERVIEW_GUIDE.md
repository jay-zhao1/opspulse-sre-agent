# OpsPulse — Interview Guide (English)

中文版: [INTERVIEW_GUIDE.zh-CN.md](INTERVIEW_GUIDE.zh-CN.md)

How to present OpsPulse and answer follow-up questions. Numbers quoted here come
from the evaluation run in `docs/results/`; say clearly what they do and do not
show.

---

## 1. 30-second introduction

> OpsPulse is an AI incident investigation platform. When an alert fires, a
> LangGraph agent decides which telemetry to look at — logs, metrics,
> deployments, the dependency graph, runbooks and past incidents — collects
> evidence with stable IDs, updates its hypotheses as evidence comes in, and
> writes a root-cause report where every claim has to cite real evidence. I
> built the full stack: FastAPI, Postgres with pgvector, Redis, a React UI, and
> an evaluation harness that compares the agent against a plain LLM on eight
> fault scenarios with known ground truth.

## 2. Two-minute introduction

> On-call engineers spend the first half hour of an incident gathering context:
> which service is actually broken, what changed, does this look like anything
> we've seen before. OpsPulse automates that investigation.
>
> An incident comes in from an alert webhook or a user. A worker picks it up
> and runs a LangGraph state machine: **plan** — the LLM chooses tools;
> **execute** — a tool executor validates arguments, rejects duplicates,
> enforces a budget, retries with backoff and applies timeouts; **analyze** —
> the LLM updates ranked hypotheses with supporting and contradicting evidence;
> and it loops until it's confident or hits its budget, then writes a
> structured report. Every result becomes evidence like `EV-007`, and a
> validator strips any citation that doesn't exist and downgrades conclusions
> without support. State is checkpointed in Postgres after every node, so a
> crashed worker's investigation resumes where it stopped.
>
> The knowledge base is RAG on pgvector with hybrid vector and keyword search,
> so the agent can pull runbooks and past postmortems with source attribution.
>
> To check that tools actually help, I built eight fault scenarios — DB pool
> exhaustion, memory leak, Redis timeouts, a downstream outage and so on — with
> consistent logs, metrics, deploys and deliberate distractors. In demo mode the
> agent found the root cause in 24 of 24 runs and the description-only baseline
> in 12 of 24, failing exactly where the alerting service wasn't the cause. I'm
> careful to say that demo mode uses a deterministic engine I wrote alongside
> the scenarios, so that verifies the pipeline; the same harness runs against
> Gemini in AI mode for a real comparison.
>
> The UI shows the investigation live over Server-Sent Events, with traces,
> token and cost accounting, and role-based access control.

## 3. Architecture (whiteboard version)

```
Browser ──> nginx ──> FastAPI (REST, SSE, JWT/RBAC)
                         │  enqueue
                         ▼
                      Redis (queue + pub/sub) ──> Worker ──> LangGraph agent
                                                                │  tools
                         Postgres + pgvector  <─────────────────┘
          (incidents, telemetry, KB vectors, evidence, traces, checkpoints)
                                                     LLM: Gemini (AI) | simulated (Demo)
```

Key points to draw: the API never runs the agent in the request; the worker
and API share state only through Postgres and Redis; the SSE endpoint replays
steps from the DB and uses Redis only as a wake-up.

## 4. Demo walkthrough (5 minutes)

1. **Dashboard**: open incidents, MTTR, service health, error-rate chart. Point
   out the *Demo Mode* badge.
2. **Incidents → INC-1008** ("Checkout failing to place orders"). Note the alert
   is on checkout-service.
3. **Workspace → Start investigation.** Narrate: the agent queries checkout logs,
   sees `pool timeout` errors mentioning order-service, checks the dependency
   graph, queries order-service metrics (DB connections pinned at the pool
   limit), weighs the unrelated catalog-service deploy that happened shortly
   before (wrong service), searches the runbook, concludes. The exact path is
   in the live step list. Show a strategy change if one
   appears.
4. **Report**: root cause, confidence, supporting and contradicting evidence,
   click an `EV-` chip to see the raw data.
5. **Trace page**: each tool call with arguments, duration, attempts, tokens,
   cost.
6. **Evaluation**: run baseline vs agent, show the table and the per-scenario
   chart, export CSV. State the demo-mode caveat.
7. **Settings** (as admin): tool budget, failure injection, audit log. Log in as
   Viewer to show RBAC.

## 5. LangGraph state design

State (`InvestigationState`): `incident`, `window`, `messages`, `evidence`,
`hypotheses`, `tool_history`, `pending_calls`, `tool_budget`,
`budget_remaining`, `iteration`, `max_iterations`, `missing_information`,
`status`, `termination_reason`, `strategy_notes`, `report`, `token_usage`.

Nodes: `initialize → plan → execute_tools → analyze → (plan | report | cancelled)`.

* Conditional edges after `plan` and `analyze` implement termination:
  agent concluded, no further actions, budget exhausted, max iterations,
  cancelled.
* The checkpointer is `PostgresSaver`; `thread_id` = investigation id. Resume
  = `graph.stream(None, config)`.
* Why separate `plan` and `analyze`? Planning picks actions; analysis updates
  beliefs. Splitting them makes each a smaller, schema-validated output and
  makes the trace readable.

## 6. Tool calling

* Six tools, each with a Pydantic input model and a typed output
  (`summary`, `data`, `source_type`). The same models generate the Gemini
  function declarations.
* AI Mode uses Gemini function calling (mode `ANY`, plus a `finish_investigation`
  function) so the model must either act or explicitly stop.
* The executor is the safety boundary: validation → dedup (sha256 of tool +
  canonical args) → budget → attempts with exponential backoff + jitter →
  timeout (thread + Postgres `statement_timeout`) → evidence allocation →
  `tool_executions` row. Errors come back to the model as structured results,
  not exceptions, so it can change course.
* `query_metrics` does the statistics (baseline window, z-score, 12-hour median
  baseline, trend and onset detection) so the LLM reasons over findings, not
  raw points.

## 7. RAG

* Sources: runbooks, service docs, past incident reports and postmortems, a
  failure-patterns guide; uploads (md, txt, pdf, json, yaml).
* Heading-aware chunking (900 chars, 120 overlap), heading kept as context.
* Embeddings: Gemini `gemini-embedding-001` (768 dims) in AI Mode; a local
  hashing embedder in Demo Mode. Each chunk stores its embedding model; the API
  re-embeds at startup if the model changed.
* pgvector HNSW cosine index; take 25 nearest, re-rank with
  0.75 × cosine + 0.25 × keyword overlap, max 2 chunks per document.
* Results carry document title, type, source and chunk index and become
  evidence, so the report cites the runbook it used.
* Two misleading historical incidents exist on purpose, to test that the agent
  weighs telemetry over similar-looking history.

## 8. Database schema

Core tables: `incidents`, `incident_events`, `investigations`, `agent_steps`,
`tool_executions`, `evidence`, `knowledge_documents`, `knowledge_chunks`
(vector), `log_entries`, `metric_points`, `deployments`, `services`,
`service_dependencies`, `evaluation_runs`, `evaluation_results`, `users`,
`audit_logs`, `system_settings`, plus LangGraph checkpoint tables. Composite
indexes on `(service, ts)` and `(service, metric_name, ts)`; evidence is unique
on `(investigation_id, evidence_id)`. Migrations via Alembic; CI runs
upgrade → downgrade → upgrade.

## 9. Error handling and reliability

* Transient tool errors: retried with backoff; permanent (bad input): returned
  to the model immediately.
* Timeouts per tool attempt; LLM calls have their own timeout and retry on
  408/429/5xx.
* Structured output that fails validation gets one repair attempt, then a
  fallback.
* Worker crash: heartbeat goes stale → another worker re-queues it → resumes from
  checkpoint. Tested by raising a simulated crash after a node.
* Cancellation: flag checked between nodes; the run ends in `cancelled` with a
  trace step.
* Chaos: configurable failure-injection rate to prove retries work.

## 10. Security

* JWT (HS256) auth, bcrypt passwords, RBAC: Viewer (read), Engineer (investigate,
  edit), Admin (settings, users, audit).
* Restricted incidents hidden from Viewers at the query level, including in
  lists and traces.
* Audit log for every write action.
* API keys only in backend env / Secret Manager; `/system/info` reports only
  whether a key is set.
* Input validation everywhere (Pydantic), upload size and type limits,
  parameterised SQL.
* Prompt-injection surface: tool outputs (logs, docs) are data inside the
  prompt; the model can only call whitelisted read-only tools, and the executor
  validates every call, so injected text can't trigger actions.

## 11. Evaluation

* Same incident text, same LLM provider; the baseline has no tools.
* Metrics: root-cause accuracy (category + service), diagnosis score, evidence
  validity, evidence coverage of key signals, tool success, tool calls, latency,
  tokens, cost; repeated runs with std.
* Demo-mode result: agent 100% vs baseline 50% accuracy, coverage 92% vs 0%,
  ~10 tool calls, ~0.5 s, ~$0.01 estimated per incident.
* **Honest framing**: demo engine and scenarios share an author, so this
  verifies the pipeline. AI-mode numbers require a key and have not been run.

## 12. Scalability

* API is stateless → horizontal scaling. Workers scale independently; each job
  is isolated by investigation id.
* Bottlenecks in order: LLM latency/rate limits → telemetry queries → Postgres
  writes for traces. Mitigations: per-tenant concurrency limits, caching tool
  results by args hash, moving telemetry to a real TSDB/log store, batching
  trace writes.
* SSE: one DB poll per wake-up per client; for many viewers, fan out from a
  single subscriber per investigation.

## 13. Tradeoffs to mention

Explicit graph vs free ReAct; Postgres for everything vs specialised stores;
Redis list vs a queue with acks; deterministic demo engine vs real LLM; keyword
diagnosis scoring vs LLM-as-judge. See `docs/TRADEOFFS.md`.

---

## 14. Questions and answers

**Q1. Why LangGraph instead of a simple loop?**
Checkpointing, explicit state, conditional edges and streaming come built in.
The loop *is* simple, but persistence and resume would otherwise be hand-built.

**Q2. How does the agent decide which tool to call?**
In AI Mode the LLM sees the incident, a compact evidence summary with IDs,
current hypotheses, remaining budget and the tool schemas, and returns function
calls. Nothing is hard-coded per scenario; the planner prompt only describes
investigation strategy (start broad, follow dependencies, verify).

**Q3. What stops it from looping forever?**
A tool budget, max iterations, duplicate detection that returns cached evidence
without spending budget, and the analyze node's termination checks.

**Q4. How do you prevent hallucinated evidence?**
Evidence IDs are allocated by the server. The report validator removes any
cited ID that doesn't exist for that investigation and, if the root cause has no
valid support left, lowers confidence to low and says so. Validity is a tracked
metric.

**Q5. What if two hypotheses conflict?**
Hypotheses carry supporting and contradicting evidence. When new evidence
contradicts the leader, the analysis emits a strategy note and the next plan
targets the discriminating check (e.g. server-side DB latency vs client
timeouts).

**Q6. How does checkpoint recovery work?**
PostgresSaver stores state after each node keyed by investigation id. On
resume we call `stream(None, config)`; LangGraph continues from the next node.
The worker's heartbeat lets other workers detect and re-queue orphaned runs.

**Q7. Why is the tool timeout implemented with threads and statement_timeout?**
Python can't kill a thread, so the thread enforces the wait and Postgres
enforces the query. The limitation is documented.

**Q8. How do retries avoid thundering herds?**
Exponential backoff with jitter, a small retry cap, and non-retryable errors
fail fast.

**Q9. Why pgvector instead of a vector database?**
The corpus is small, and keeping vectors next to the metadata gives joins,
filters and transactions for free. HNSW makes it fast enough. A dedicated store
is worth it at millions of chunks or with heavy filtering needs.

**Q10. Why hybrid search?**
Ops text is full of exact tokens — error strings, metric names, flags like
`max.poll.records`. Embeddings blur them; keyword overlap catches them.

**Q11. How do you chunk documents?**
By headings, up to 900 characters with 120 overlap, keeping the heading in the
chunk so a retrieved step still says which runbook section it came from.

**Q12. What happens when the embedding model changes?**
Each chunk records its model, search only compares like with like, and the API
re-embeds stale chunks at startup.

**Q13. How is the data simulated without being trivially easy?**
Faults propagate through the dependency graph, so the alerting service is often
a victim; each scenario has distractors (unrelated deploys, blips, misleading
past incidents); background noise and normal warnings exist everywhere.

**Q14. How do you know the scenarios don't leak the answer?**
The incident only contains symptoms; the scenario key is hidden from the agent
and Viewers, and a unit test checks that descriptions don't contain
ground-truth terms.

**Q15. Why compare against a direct-LLM baseline?**
It isolates the value of tools and evidence: same model, same description, the
only difference is access to telemetry.

**Q16. Are your evaluation numbers meaningful?**
In demo mode they verify the system; they are not a model benchmark, because I
wrote the reasoning engine and scenarios. The meaningful comparison is AI mode,
which the harness supports but I haven't run without a key. I'd rather say that
than overclaim.

**Q17. How do you measure evidence coverage?**
Each scenario lists key signals (source type, service, marker). Coverage is the
share of those found inside evidence the report actually cites.

**Q18. What does it cost per investigation?**
About 12k input and 3k output tokens in the demo prompts, around one cent on
Gemini 2.5 Flash list prices. Every run records tokens and cost, so the real
number in AI mode is visible.

**Q19. How do you stream progress to the UI?**
Server-Sent Events. Steps are persisted with a sequence number; the endpoint
replays after the last seen sequence and waits on Redis pub/sub for new ones.
EventSource can't send headers, so the token is accepted as a query parameter
on that endpoint only.

**Q20. Why SSE and not WebSockets?**
Traffic is one-way, SSE goes through proxies easily, reconnects automatically
and works with plain HTTP. Commands (cancel, resume) are normal REST calls.

**Q21. How is RBAC enforced?**
Dependencies on each route check role; a shared query filter hides restricted
incidents everywhere; investigation control checks ownership or admin. Tests
cover Viewer, Engineer and Admin paths.

**Q22. Where are secrets kept?**
Backend environment, Secret Manager in GCP. The frontend never receives keys;
the system info endpoint only reports whether one is configured.

**Q23. How would you handle prompt injection in logs or documents?**
Treat tool output as data, never as instructions; allow only read-only
whitelisted tools; validate every call; cap output size; and keep a human in
the loop for any remediation action.

**Q24. How would you scale to 1,000 incidents a day?**
More worker instances, per-tenant concurrency limits, caching tool results by
arguments hash, real telemetry backends, and a queue with acknowledgements.
1,000 a day is about one every 90 seconds, which a few workers handle easily;
LLM rate limits are the first constraint.

**Q25. What would you change for multiple teams?**
Tenancy on every table, per-team service ownership, row-level security in
Postgres, and per-team knowledge bases.

**Q26. Why a separate worker process?**
Investigations outlive HTTP requests; separating them keeps the API responsive,
lets workers scale independently, and enables crash recovery.

**Q27. How do you test an LLM agent?**
Deterministic engine for end-to-end tests across all scenarios; a fake Gemini
client to test function-call parsing, structured output and repair; unit tests
for the executor (dedup, budget, retries, timeouts); API tests for the full
flow including SSE.

**Q28. What was the hardest bug?**
Memory-leak detection returned "no anomaly": the comparison window before the
incident was already elevated by the slow leak. I added a 12-hour median/MAD
baseline and trend detection, which is how real anomaly detectors handle slow
drifts.

**Q29. What are the main limitations?**
AI mode not validated against live Gemini; synthetic scenarios; keyword-based
diagnosis scoring; timeouts can't kill threads; single-tenant RBAC.

**Q30. What would you build next?**
Run AI-mode evaluations across models, add LLM-as-judge scoring, connect real
Prometheus/Loki backends, post reports to Slack/PagerDuty, and a gated
remediation layer.

**Q31. How do you decide when the agent is done?**
The planner can call `finish_investigation`; the demo engine concludes when the
top hypothesis is high-confidence, supported by evidence, and a runbook has been
checked. Budget and iteration limits are hard stops, and the report states the
termination reason.

**Q32. How do you keep the report structured?**
A Pydantic `InvestigationReport` schema exported as JSON schema to Gemini's
structured output; invalid output gets one repair attempt; the validator then
checks citations.

**Q33. What observability does the platform itself have?**
JSON logs with request IDs, per-step traces with durations, tokens and cost,
tool execution records with attempts and errors, an audit log, and health
checks on DB and Redis.

**Q34. How did you keep the frontend maintainable?**
Typed API client and types, TanStack Query for caching and invalidation, a small
shared component set, CSS variables for light and dark themes, and charts with a
fixed, validated colour order.
