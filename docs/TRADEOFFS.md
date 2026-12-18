# Design tradeoffs and known limitations

## Tradeoffs

| Decision | Why | Cost |
|---|---|---|
| **LangGraph with an explicit plan → execute → analyze loop** instead of a free-form ReAct agent | Each phase is a node, so it is checkpointed, traced and testable; budget, cancellation and termination are enforced in code, not left to the prompt | Less flexible than letting the model interleave thought and action freely; one extra LLM call per iteration (analyze) |
| **Tool executor owns safety** (validation, dedup, budget, retries, timeouts) | The model can't exceed limits or loop on the same query, whatever it outputs | Some legitimate re-queries with tiny argument changes still count against the budget |
| **Evidence IDs + report validator** | Makes hallucinated citations detectable and removable; unsupported conclusions are downgraded, not hidden | The validator checks that cited evidence exists, not that it actually supports the sentence |
| **Postgres for telemetry, vectors, traces and checkpoints** | One database to run and back up; transactional evidence allocation | Not a real log/metrics store; at production volume tools should query Loki/Elasticsearch/Prometheus/BigQuery behind the same interfaces |
| **Redis list queue + worker** | Simple, visible, enough for this scale; heartbeat-based orphan recovery | No per-job acknowledgements or dead-letter queue (a Redis Stream or Cloud Tasks/PubSub would add these) |
| **SSE replays from the DB, Redis only wakes it up** | A reconnecting client never misses a step; works even if Redis pub/sub drops messages | DB polling on each wake-up; fine for tens of viewers, not thousands |
| **Hybrid retrieval (0.75 vector + 0.25 keyword)** | Exact terms in runbooks (error strings, metric names) matter in ops; pure embeddings miss them | Fixed weights, no learned reranker |
| **Deterministic Demo Mode engine** | Runs anywhere with no key, makes tests and demos reproducible, and exercises the full pipeline | It is rule-based; it is not evidence that an LLM would reason the same way |
| **Runtime-editable agent settings** | Admins can tune budget, timeouts and chaos without redeploying | Settings are cached per process (short TTL); changes reach workers within seconds, not instantly |
| **Sync SQLAlchemy in FastAPI** (async only for SSE) | Simpler code; DB work is short | Each request holds a thread; heavy concurrent load would want async drivers |

## Known limitations

* **AI Mode is not validated against the live Gemini API.** No API key was
  available while building, so the Gemini provider is tested with a mocked
  client only. Prompt quality, tool-choice quality, latency and real token cost
  in AI Mode are unmeasured.
* **Evaluation results are pipeline verification, not a model benchmark.** In
  Demo Mode the reasoning engine and the scenarios were authored together; see
  [EVALUATION.md](EVALUATION.md).
* **Synthetic data.** Eight scenarios on a 17-service simulated system. Real
  incidents are messier (partial telemetry, multiple concurrent faults, unknown
  services).
* **Tool timeouts can't kill a running thread.** A timed-out tool call is
  abandoned and reported; Postgres `statement_timeout` stops the query itself,
  but Python code in the tool keeps running until it returns.
* **Inline fallback.** If Redis is unavailable the API runs investigations in
  an in-process thread; such runs stop if the API process dies and stay `running` until
  a worker's orphan recovery (stale heartbeat) re-queues them.
* **Demo embeddings** are a local hashing embedder (with an ops synonym list)
  so search works without a key. They are much weaker than Gemini embeddings.
* **Single tenant.** RBAC has three global roles plus a "restricted incident"
  flag; there are no teams, projects or per-service ownership.
* **Auth** is local email/password + JWT with no refresh tokens, password
  reset or SSO. Demo accounts with known passwords are seeded; replace them in
  any shared deployment.
* **Frontend bundle** is one ~875 kB chunk (Recharts); route-level code
  splitting would cut first-load size.
* **No remediation.** The agent recommends actions but never executes them; a
  safe action layer (approvals, dry runs) is future work.

## What I would do next

1. Run the evaluation in AI Mode with several Gemini models and publish the
   numbers next to the Demo results.
2. Add an LLM-as-judge or human-rated diagnosis score alongside the
   keyword-based one, and a harder baseline (multi-turn, no tools).
3. Swap telemetry tools onto real backends (Prometheus, Loki, Cloud Logging)
   behind the existing tool interfaces.
4. Move the queue to Redis Streams or Pub/Sub with acknowledgements and a
   dead-letter queue.
5. Add Slack/PagerDuty integration to post the report back to the incident
   channel.
