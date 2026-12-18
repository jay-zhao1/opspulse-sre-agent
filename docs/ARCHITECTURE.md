# Architecture

## System overview

```mermaid
flowchart LR
    subgraph Browser
        UI[React SPA<br/>TanStack Query, Recharts]
    end
    subgraph Edge
        NGINX[nginx<br/>static files + /api proxy<br/>SSE buffering off]
    end
    subgraph Backend
        API[FastAPI API<br/>auth, RBAC, REST, SSE]
        W[Worker<br/>BLPOP job loop<br/>orphan recovery]
        subgraph Agent[Agent runtime]
            G[LangGraph StateGraph]
            EX[Tool executor<br/>validation, dedup, budget,<br/>retry+backoff, timeout]
            T[6 typed tools]
            LLM{LLM provider}
            SIM[Simulated reasoner<br/>Demo Mode]
            GEM[Gemini<br/>AI Mode]
        end
    end
    subgraph Data
        PG[(PostgreSQL 16 + pgvector<br/>telemetry, incidents, KB vectors,<br/>traces, evidence, checkpoints)]
        R[(Redis<br/>job queue + pub/sub)]
    end

    UI --> NGINX --> API
    API -- enqueue job --> R
    R -- BLPOP --> W
    W --> G
    G --> EX --> T --> PG
    G --> LLM
    LLM --> SIM
    LLM --> GEM
    G -- checkpoints --> PG
    G -- trace events --> R
    R -- pub/sub wake-ups --> API
    API -- SSE stream --> UI
    API --> PG
```

* **API** (`backend/app/main.py`) serves REST and SSE. Starting an investigation
  inserts an `investigations` row (`queued`) and pushes the id onto the Redis list
  `opspulse:jobs`. If Redis is down, it falls back to an in-process thread so a
  single-container dev setup still works.
* **Worker** (`backend/app/worker.py`) pops jobs, runs the graph, writes a
  heartbeat, and on startup re-queues `running` investigations whose heartbeat is
  older than 90 s (crashed workers). They resume from the last checkpoint.
* **Agent** runs as a LangGraph `StateGraph` compiled with a `PostgresSaver`
  checkpointer; `thread_id` is the investigation id.
* **Tools** read only stored data (logs, metrics, deployments, dependency graph,
  knowledge base). Nothing is generated at query time.
* **Streaming**: every agent step is persisted (`agent_steps`) and published on
  Redis. The SSE endpoint replays from the database by sequence number and uses
  Redis messages only as wake-ups, so a reconnecting client never misses a step.

## Agent state graph

```mermaid
stateDiagram-v2
    [*] --> initialize
    initialize --> plan
    plan --> execute_tools: tool calls proposed
    plan --> report: LLM decides to conclude
    plan --> cancelled: cancel requested
    execute_tools --> analyze
    analyze --> plan: continue (budget and iterations left)
    analyze --> report: concluded / budget exhausted / max iterations
    analyze --> cancelled: cancel requested
    report --> [*]
    cancelled --> [*]
```

| Node | What it does |
|---|---|
| `initialize` | Builds the investigation window around the incident start, sets the budget and iteration limit from runtime settings, records the system prompt. |
| `plan` | The LLM sees the incident, the evidence so far (summarised with IDs) and current hypotheses, and returns up to `agent_max_parallel_tools` tool calls, or `finish_investigation`. In AI Mode this is Gemini function calling with mode `ANY`. |
| `execute_tools` | Runs the calls in parallel through the executor. Each call: Pydantic input validation → duplicate check (sha256 of tool + canonical args; a duplicate reuses earlier evidence and costs no budget) → budget check → up to `1 + tool_max_retries` attempts (default 4) with exponential backoff and jitter; invalid-input errors are not retried → per-call timeout (thread pool + Postgres `statement_timeout`) → evidence `EV-###` allocated → `tool_executions` row. |
| `analyze` | The LLM updates hypotheses (confidence, supporting and contradicting evidence IDs, status) and lists missing information. When evidence contradicts the leading hypothesis, the LLM returns a strategy note and the analysis step is flagged `strategy_change`, so the pivot is visible in the trace. Termination checks happen here. |
| `report` | The LLM writes a structured `InvestigationReport` (JSON schema). `validate_report` removes evidence IDs that don't exist, and if the root cause has no valid supporting evidence it lowers confidence to "low" (≤ 0.3) and says so. |
| `cancelled` | Terminal node when a user cancels. |

**State** (`InvestigationState`, `backend/app/agent/graph.py`): `incident`,
`window`, `messages`, `evidence`, `hypotheses`, `tool_history`, `pending_calls`,
`tool_budget`, `budget_remaining`, `iteration`, `max_iterations`,
`missing_information`, `status`, `termination_reason`, `strategy_notes`,
`report`, `token_usage`.

**Termination reasons**: `agent_concluded` (the LLM chose to finish),
`no_further_actions` (the planner proposed nothing new), `budget_exhausted`,
`max_iterations`, `cancelled`; baseline runs record `baseline_single_call`.
A run that raises is marked `failed` with a structured error. A run that ends early still produces a
report and states its uncertainty.

**Recovery**: because state is checkpointed after every node, `POST
/investigations/{id}/resume` (or the worker's orphan recovery) calls
`graph.stream(None, config)` and continues from the last completed node. The
test suite simulates a crash after a node and checks that the resumed run
finishes with the same evidence numbering.

## Data model (ER)

```mermaid
erDiagram
    users ||--o{ incidents : creates
    users ||--o{ investigations : starts
    users ||--o{ knowledge_documents : uploads
    users ||--o{ evaluation_runs : starts
    incidents ||--o{ incident_events : has
    incidents ||--o{ investigations : has
    investigations ||--o{ agent_steps : traces
    investigations ||--o{ tool_executions : runs
    investigations ||--o{ evidence : collects
    tool_executions ||--o{ evidence : produces
    evaluation_runs ||--o{ evaluation_results : contains
    evaluation_runs ||--o{ investigations : spawns
    knowledge_documents ||--o{ knowledge_chunks : split_into
    services ||--o{ service_dependencies : "source/target (by name)"

    incidents {
        string id PK "INC-1001"
        string title
        string service
        string severity "P1..P4"
        string status
        timestamptz started_at
        jsonb affected_services
        jsonb labels "restricted, alertname"
        text resolution
    }
    investigations {
        uuid id PK
        string incident_id FK
        string mode "agent|baseline"
        string status
        string termination_reason
        int tool_budget
        int tool_calls_used
        jsonb hypotheses
        jsonb report
        int input_tokens
        int output_tokens
        float cost_usd
        timestamptz heartbeat_at
    }
    tool_executions {
        int id PK
        string tool_name
        jsonb arguments
        string status "success|error|duplicate|rejected|timeout"
        int attempts
        float duration_ms
        jsonb result
        string error
    }
    evidence {
        int id PK
        string evidence_id "EV-001"
        string source_tool
        string summary
        jsonb data
    }
    knowledge_chunks {
        int id PK
        int document_id FK
        text content
        vector embedding "768, HNSW cosine"
        string embedding_model
    }
    log_entries {
        int id PK
        timestamptz ts
        string service
        string level
        text message
        string trace_id
    }
    metric_points {
        int id PK
        timestamptz ts
        string service
        string metric_name
        float value
    }
    deployments {
        int id PK
        string service
        string version
        timestamptz deployed_at
        string status
        text change_summary
    }
```

Other tables: `audit_logs` (who did what, from which IP), `system_settings`
(runtime-editable agent settings), and LangGraph's own `checkpoints*` tables.
Telemetry tables join to services by name, as a real observability store would.

## Sequence: investigation

```mermaid
sequenceDiagram
    actor E as Engineer
    participant UI as React UI
    participant API as FastAPI
    participant R as Redis
    participant W as Worker
    participant G as LangGraph agent
    participant DB as Postgres

    E->>UI: Start investigation
    UI->>API: POST /api/incidents/{id}/investigations
    API->>DB: insert investigation (queued), audit log
    API->>R: RPUSH opspulse:jobs
    API-->>UI: 202 {id}
    UI->>API: GET /api/investigations/{id}/stream (SSE)
    W->>R: BLPOP
    W->>G: run(investigation_id)
    loop until concluded / budget / iterations / cancel
        G->>G: plan (LLM chooses tools)
        G->>DB: tools query logs, metrics, deploys, KB
        G->>DB: tool_executions, evidence, agent_steps, checkpoint
        G->>R: publish step
        R-->>API: wake-up
        API-->>UI: SSE "step" events
        G->>G: analyze (update hypotheses)
    end
    G->>G: report + validation
    G->>DB: investigation completed, report
    API-->>UI: SSE "done"
```

## Sequence: evaluation run

```mermaid
sequenceDiagram
    actor E as Engineer
    participant API as FastAPI
    participant Q as Queue/worker
    participant Ev as Evaluation runner
    participant G as Agent / baseline
    participant DB as Postgres

    E->>API: POST /api/evaluation/runs {modes, repetitions, budget, failure rate}
    API->>DB: evaluation_run (pending)
    API->>Q: enqueue
    Q->>Ev: run_evaluation(run_id)
    loop each scenario × repetition × mode
        Ev->>DB: create evaluation incident (symptoms only, no ground truth)
        Ev->>G: run investigation (same LLM for both modes)
        G->>DB: report, evidence, usage
        Ev->>DB: score vs ground truth → evaluation_results
    end
    Ev->>DB: aggregate summary (by mode, by scenario)
    E->>API: GET /api/evaluation/runs/{id}/export?format=csv
```

## Sequence: RAG retrieval

```mermaid
sequenceDiagram
    participant G as Agent
    participant T as search_runbooks / search_past_incidents
    participant Emb as Embedder
    participant PG as pgvector

    G->>T: {query, service?, top_k}
    T->>Emb: embed(query)
    T->>PG: ORDER BY embedding <=> :q (HNSW), filter doc_type, embedding_model
    PG-->>T: 25 nearest candidates
    T->>T: score = 0.75·cosine + 0.25·keyword overlap, max 2 chunks per document
    T-->>G: chunks with document title, type, source, chunk index, score → evidence EV-###
```

## Design notes

* **Why a worker and a queue?** Investigations take seconds (Demo) to minutes
  (AI). Keeping them out of the request path lets the API stay responsive, lets
  workers scale separately, and makes crash recovery possible.
* **Why Postgres for everything?** Telemetry, vectors, traces and checkpoints in
  one transactional store keeps the demo deployable with one database. In
  production, logs and metrics would come from Loki/Elasticsearch and
  Prometheus through the same tool interfaces.
* **Evidence IDs** are allocated per investigation under a row lock and are
  unique (`investigation_id, evidence_id`). Reports may only cite these IDs.
* **Configuration**: environment variables (`backend/app/core/config.py`) for
  infrastructure and secrets; agent limits are runtime-editable by admins
  (`system_settings`, validated bounds) without a restart.
* **Secrets** never reach the browser: `/api/system/info` reports only whether a
  key is configured.
