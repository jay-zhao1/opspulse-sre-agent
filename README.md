# OpsPulse — AI Incident Investigation Platform

OpsPulse investigates production incidents with a tool-using AI agent. An alert
becomes an incident; a LangGraph agent decides which telemetry to query (logs,
metrics, deployments, dependencies, runbooks, past incidents), collects evidence
with stable IDs, ranks and re-ranks hypotheses as evidence arrives, and writes a
root-cause report in which every claim cites evidence that actually exists.
An evaluation harness compares the agent with a direct-LLM baseline on eight
fault scenarios with known ground truth.

![Investigation workspace](docs/screenshots/04-workspace.png)

## Highlights

- **Stateful LangGraph agent** with a Postgres checkpointer: dynamic tool
  selection, parallel tool calls, bounded budget and iterations, retries with
  exponential backoff, timeouts, duplicate-call detection, cancellation,
  crash recovery and resume from the last checkpoint.
- **Six typed tools** over real stored data (Postgres): `query_logs`,
  `query_metrics` (with anomaly detection), `get_recent_deployments`,
  `search_runbooks`, `search_past_incidents`, `get_service_dependencies`.
  Every result becomes evidence `EV-###` and every call is traced.
- **RAG knowledge base** on pgvector: ingestion (md/txt/pdf/upload), heading-aware
  chunking, embeddings, HNSW index, hybrid vector + keyword ranking, source
  attribution and evidence-linked retrieval.
- **Grounded reports**: executive summary, timeline, root cause, alternatives,
  supporting and contradicting evidence, confidence, checks, corrective actions,
  missing information. A validator removes citations to unknown evidence and
  downgrades unsupported conclusions.
- **Two modes**, always labelled in the UI: **Demo Mode** (no API key; a
  deterministic, evidence-driven reasoning engine) and **AI Mode** (Gemini with
  function calling and structured output).
- **Evaluation harness**: baseline vs agent, repeated runs, failure injection,
  accuracy, diagnosis quality, evidence validity and coverage, tool success,
  latency, tokens, cost; CSV/JSON export and a dashboard.
- **Observability**: per-step traces (tool args, results, duration, retries,
  tokens, cost), live progress over Server-Sent Events, visual timeline.
- **Security**: JWT, RBAC (Admin / Engineer / Viewer), restricted incidents,
  audit log; API keys stay on the backend.
- **12-page React UI** (light and dark): dashboard, incidents, incident detail,
  investigation workspace, logs, metrics, deployments, service map, knowledge
  base, agent traces, evaluation, settings.

## Quick start

```bash
cp .env.example .env          # optional; defaults run Demo Mode
docker compose up --build
```

| What | Where |
|---|---|
| Web UI | http://localhost:8080 |
| API docs (Swagger) | http://localhost:8000/api/docs |
| Health | http://localhost:8000/api/health |

The API container runs migrations and seeds simulated telemetry, the knowledge
base and demo incidents on first start (about 3 seconds).

Demo accounts (also offered as one-click buttons on the login page):

| Role | Email | Password |
|---|---|---|
| Admin | admin@opspulse.dev | admin123 |
| Engineer | engineer@opspulse.dev | engineer123 |
| Viewer | viewer@opspulse.dev | viewer123 |

**Try it:** open *Incidents*, pick an open incident (or *Simulate alert*), click
*Open investigation workspace*, then *Start investigation*. Watch tools run, evidence arrive and
hypotheses move, then read the report. Run *Evaluation → New evaluation run* to
compare the agent with the baseline.

### AI Mode (Gemini)

Set `AGENT_MODE=ai` and `GEMINI_API_KEY=...` in `.env`, then
`docker compose up -d --build`. The header badge switches to *AI Mode*. If the
key is missing the platform stays in Demo Mode and says so. On startup the API
notices that stored knowledge-base vectors came from a different embedding model
and re-embeds them with Gemini embeddings (an admin can also trigger
`POST /api/knowledge/reindex`).

## Results (from an actual run)

Demo Mode, 8 scenarios × 3 repetitions × 2 modes, tool budget 14, 10% injected
tool failures. Raw data: [`docs/results/demo-eval-run.csv`](docs/results/demo-eval-run.csv),
[`docs/results/demo-eval-run.json`](docs/results/demo-eval-run.json).

| Metric | Tool-enabled agent | Direct-LLM baseline |
|---|---|---|
| Root-cause accuracy | 100% (24/24) | 50% (12/24) |
| Diagnosis quality score | 0.953 | 0.453 |
| Evidence validity | 100% | n/a (no evidence) |
| Evidence coverage of key signals | 92% | 0% |
| Tool success rate (after retries) | 100% | n/a |
| Avg tool calls | 10.1 | 0 |
| Latency mean / p95 | 456 ms / 977 ms | 6 ms / 7 ms |
| Avg tokens in / out (estimated) | 11,736 / 2,730 | 440 / 256 |
| Avg est. cost per incident | $0.010 | $0.0008 |

**Read these numbers carefully.** In Demo Mode both sides use the same
deterministic engine, and that engine and the scenarios were written together,
so this verifies the pipeline end to end; it is **not** a benchmark of LLM
capability. Token counts are estimates (characters / 4 of the real prompts) and
cost is what those prompts would cost on `gemini-2.5-flash`. AI Mode has been
tested only against a mocked Gemini client; run the same evaluation in AI Mode
to get real numbers. See [docs/EVALUATION.md](docs/EVALUATION.md).

## Documentation

| Document | Contents |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | System diagram, agent state graph, ER diagram, sequence diagrams, design notes |
| [docs/API.md](docs/API.md) | REST endpoints, auth, SSE stream, examples |
| [docs/LOCAL_DEVELOPMENT.md](docs/LOCAL_DEVELOPMENT.md) | Running without Docker, tests, CI |
| [docs/DEPLOYMENT_GCP.md](docs/DEPLOYMENT_GCP.md) | Google Cloud deployment: Cloud Run, Cloud SQL, Memorystore, Secret Manager |
| [docs/FAULT_SIMULATION.md](docs/FAULT_SIMULATION.md) | The eight scenarios, distractors, how to add one |
| [docs/EVALUATION.md](docs/EVALUATION.md) | Methodology, metrics, results, caveats |
| [docs/TRADEOFFS.md](docs/TRADEOFFS.md) | Design tradeoffs and known limitations |
| [INTERVIEW_GUIDE.md](INTERVIEW_GUIDE.md) / [INTERVIEW_GUIDE.zh-CN.md](INTERVIEW_GUIDE.zh-CN.md) | How to present and defend the project (English / 中文) |

## Tech stack

Frontend: React 19, TypeScript, Vite, Tailwind CSS v4, Recharts, TanStack Query,
React Router. Backend: Python 3.12, FastAPI, LangGraph, Pydantic v2, SQLAlchemy
2, Alembic, google-genai, structlog. Data: PostgreSQL 16 + pgvector, Redis 7.
Infra: Docker Compose, GitHub Actions, nginx.

## Repository layout

```
backend/
  app/agent/        LangGraph graph, tools, executor, prompts, LLM providers, report validator
  app/rag/          embeddings, chunking, pgvector store and hybrid search
  app/simulation/   topology, 8 fault scenarios, telemetry generator, KB documents, seeding
  app/evaluation/   evaluation runner and scoring
  app/api/          REST routers
  app/services/     runtime settings, pricing, events/queue
  app/worker.py     Redis queue worker with orphan recovery
  alembic/          migrations
  tests/            unit, integration, agent and evaluation tests
frontend/src/       pages, components, API client
docs/               documentation, results, screenshots
```

## Screenshots

| | |
|---|---|
| ![Dashboard](docs/screenshots/01-dashboard.png) | ![Evaluation](docs/screenshots/11-evaluation.png) |
| ![Trace](docs/screenshots/05-trace.png) | ![Service map](docs/screenshots/09-services.png) |
| ![Knowledge base](docs/screenshots/10-knowledge.png) | ![Dark mode](docs/screenshots/13-workspace-dark.png) |
