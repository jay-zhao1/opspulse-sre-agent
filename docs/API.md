# API reference

Interactive OpenAPI docs: **http://localhost:8000/api/docs** (Swagger UI, with
an *Authorize* button that uses the OAuth2 password flow) and `/api/redoc`.
Machine-readable schema: `/api/openapi.json`.

## Authentication

```bash
curl -s -X POST localhost:8000/api/auth/login \
  -H 'content-type: application/json' \
  -d '{"email":"engineer@opspulse.dev","password":"engineer123"}'
# {"access_token":"eyJ...","token_type":"bearer","user":{...}}
```

Send `Authorization: Bearer <token>` on every request. Tokens are HS256 JWTs
(default lifetime 12 h, `JWT_EXPIRE_MINUTES`). Because `EventSource` cannot set
headers, the SSE endpoint also accepts `?access_token=`.

## Roles

| Capability | Viewer | Engineer | Admin |
|---|---|---|---|
| Read incidents, telemetry, KB, traces, evaluations | ✓ | ✓ | ✓ |
| Restricted incidents (`labels.restricted=true`) | – | ✓ | ✓ |
| Create/update incidents, notes, simulate alerts | – | ✓ | ✓ |
| Start, cancel, resume investigations | – | own + unrestricted | all |
| Add/upload/delete KB documents, run evaluations | – | ✓ | ✓ |
| Scenario ground truth | – | ✓ | ✓ |
| Runtime settings, users, audit log, KB reindex, simulated crash | – | – | ✓ |

Write actions are recorded in `audit_logs` (user, action, target, details, IP).

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/auth/login` | Log in (JSON) |
| POST | `/api/auth/token` | OAuth2 password flow (Swagger) |
| GET | `/api/auth/me` | Current user |
| GET | `/api/me/permissions` | Permissions of current user |
| GET | `/api/incidents` | List with `status`, `severity`, `service`, `q`, `sort`, `page`, `page_size` |
| POST | `/api/incidents` | Create incident |
| GET / PATCH | `/api/incidents/{id}` | Get / update (status changes create timeline events) |
| POST | `/api/incidents/{id}/notes` | Add a note to the timeline |
| POST | `/api/incidents/{id}/investigations` | Start investigation `{"mode":"agent"\|"baseline"}` → 202, 409 if one is already running |
| GET | `/api/investigations` | List (filter by incident) |
| GET | `/api/investigations/{id}` | Status, hypotheses, report, usage |
| GET | `/api/investigations/{id}/steps` | Agent steps |
| GET | `/api/investigations/{id}/evidence` | Evidence `EV-###` |
| GET | `/api/investigations/{id}/tools` | Tool executions |
| GET | `/api/investigations/{id}/trace` | Full trace: steps, tool executions, usage |
| POST | `/api/investigations/{id}/cancel` | Request cancellation |
| POST | `/api/investigations/{id}/resume` | Resume an interrupted or failed run from its checkpoint |
| GET | `/api/investigations/{id}/stream` | Server-Sent Events |
| GET | `/api/services`, `/api/services/graph` | Services; dependency graph with health |
| GET | `/api/logs` | Log search (`service`, `level`, `q`, `start`, `end`) + histogram |
| GET | `/api/metrics/catalog`, `/api/metrics` | Metric names; bucketed series |
| GET | `/api/deployments` | Deployments |
| GET | `/api/dashboard/summary` | Dashboard aggregates |
| GET / POST | `/api/knowledge/documents` | List / ingest text |
| GET / DELETE | `/api/knowledge/documents/{id}` | Get / delete |
| POST | `/api/knowledge/upload` | Upload a file (≤ 5 MB; md, txt, rst, log, pdf, json, yaml) |
| GET | `/api/knowledge/search` | Hybrid search with source attribution |
| POST | `/api/knowledge/reindex` | Re-embed all chunks with the active embedder |
| GET | `/api/evaluation/scenarios` | Scenario names |
| GET / POST | `/api/evaluation/runs` | List / start run |
| GET | `/api/evaluation/runs/{id}` | Run with summary and results |
| GET | `/api/evaluation/runs/{id}/export?format=csv\|json` | Export |
| GET | `/api/simulation/scenarios` | Scenarios with ground truth |
| POST | `/api/simulation/alerts` | Fire a simulated alert |
| POST | `/api/alerts/webhook` | Alertmanager-compatible webhook |
| GET | `/api/health` | Liveness/readiness (DB and Redis) |
| GET | `/api/system/info` | Active mode, model, limits (no secrets) |
| GET / PUT | `/api/admin/settings` | Runtime agent settings |
| GET / POST / PATCH | `/api/admin/users[/{id}]` | User management |
| GET | `/api/admin/audit-logs` | Audit log |

## Example: run an investigation and stream it

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/auth/login -H 'content-type: application/json' \
  -d '{"email":"engineer@opspulse.dev","password":"engineer123"}' | jq -r .access_token)

INV=$(curl -s -X POST localhost:8000/api/incidents/INC-1008/investigations \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"mode":"agent"}' | jq -r .id)

curl -N "localhost:8000/api/investigations/$INV/stream?access_token=$TOKEN"
```

SSE events:

| Event | Data |
|---|---|
| `state` | Investigation status, tool calls used, tokens, cost (sent on every poll) |
| `step` | One agent step: `seq`, `node` (initialize, plan, execute_tools, analyze, report, cancelled), `step_type` (status, plan, tool, analysis, report, error; analysis steps carry `details.strategy_change`), `summary`, `details`, `duration_ms`, tokens, cost |
| `done` | Final status |

The stream replays from the start (or after `?after=<seq>`), so a client that
connects late or reconnects sees every step. Each step event carries `id: <seq>`.

## Errors

Errors are JSON: `{"detail": "..."}` with standard status codes (400, 401, 403,
404, 409, 422 with field errors). Tool failures inside an investigation do not
fail the request; they are recorded as tool executions with `status`
(`error`, `timeout`, `rejected`), `error` and `attempts`.
