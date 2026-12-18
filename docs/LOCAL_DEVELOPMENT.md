# Local development

## Option A: everything in Docker

```bash
docker compose up --build        # db, redis, api (migrates + seeds), worker, web
docker compose logs -f api worker
docker compose down              # keep data
docker compose down -v           # also delete the database volume
```

## Option B: run the code on your machine

Requirements: Python 3.12, Node 22, and Postgres 16 with pgvector plus Redis 7.
The easiest way to get the databases is Docker:

```bash
docker compose up -d db redis
```

### Backend

```bash
cd backend
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

export DATABASE_URL=postgresql+psycopg://opspulse:opspulse@localhost:5432/opspulse
export REDIS_URL=redis://localhost:6379/0
export JWT_SECRET=dev-only-change-me-0123456789abcdef

alembic upgrade head
python -m app.simulation.seed --reset            # ~3 s
uvicorn app.main:app --reload --port 8000        # API + Swagger at /api/docs
python -m app.worker                             # in a second terminal
```

Set `INLINE_WORKER=true` to run investigations in a thread inside the API
process instead of a separate worker (handy for debugging; no crash recovery).

### Frontend

```bash
cd frontend
npm ci
npm run dev        # http://localhost:5173, proxies /api to localhost:8000
```

`VITE_API_PROXY` changes the proxy target.

## Configuration

All backend settings are environment variables (`backend/app/core/config.py`).
The important ones:

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://postgres:postgres@localhost:5432/opspulse` | psycopg 3 driver |
| `REDIS_URL` | `redis://localhost:6379/0` | queue + pub/sub |
| `JWT_SECRET` | dev value | **set in production** |
| `AGENT_MODE` | `demo` | `ai` needs `GEMINI_API_KEY` |
| `GEMINI_API_KEY` | empty | backend only, never sent to the browser |
| `GEMINI_MODEL` | `gemini-2.5-flash` | any Gemini model with function calling |
| `GEMINI_EMBEDDING_MODEL` | `gemini-embedding-001` | 768-dim output |
| `AGENT_TOOL_BUDGET` | 14 | runtime-editable in Settings |
| `AGENT_MAX_ITERATIONS` | 8 | runtime-editable |
| `TOOL_TIMEOUT_SECONDS` | 10 | per tool attempt |
| `TOOL_MAX_RETRIES` | 3 | retries after the first attempt |
| `SEED_ON_STARTUP` | true | seeds only if the DB is empty |
| `INLINE_WORKER` | false | see above |
| `CORS_ORIGINS` | localhost UI origins | JSON list |

## Tests

```bash
cd backend
pytest -q                    # 50 tests (43 functions, parametrised), ~10 s; needs Postgres+pgvector on localhost
ruff check app tests
```

The test session creates a throwaway database (`opspulse_test`), runs the
Alembic migrations, seeds at a fixed time anchor and runs with an inline
worker. Override the server with `TEST_PG_BASE`.

| File | Covers |
|---|---|
| `test_unit.py` | log signatures, chunking, embeddings, report validation, generator determinism, no ground-truth leakage, scoring, cost |
| `test_tools_executor.py` | each tool on seeded data, validation errors, dedup, budget, retries, timeouts |
| `test_agent.py` | all 8 scenarios end to end, budget termination, crash + resume, cancellation, strategy change, baseline |
| `test_gemini.py` | Gemini provider with a fake client: function calls, finish, structured output with repair, analysis |
| `test_api.py` | auth, RBAC, restricted incidents, CRUD, investigation + SSE, telemetry, KB upload/search, evaluation + export, alerts, settings, audit |

Frontend: `npm run typecheck && npm run build`.

## CI

`.github/workflows/ci.yml` runs on pushes to `main` and on pull requests:

1. **backend**: Postgres (pgvector) and Redis service containers, `ruff`,
   migrations up → down → up, `pytest`.
2. **frontend**: `npm ci`, type check, production build.
3. **docker**: `docker compose build` of all images.

## Useful commands

```bash
python -m app.simulation.seed --reset          # regenerate all data anchored to now
alembic revision --autogenerate -m "change"    # new migration after editing models
curl localhost:8000/api/system/info            # active mode and limits
```
