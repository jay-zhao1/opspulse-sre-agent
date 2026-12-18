# Deploying to Google Cloud

A production-shaped deployment on managed services. Commands use `gcloud`;
replace the variables at the top. Check current flags in the linked docs before
running, since Cloud Run and Cloud SQL options change.

## Target architecture

```mermaid
flowchart LR
    U[Users] --> WEB[Cloud Run service<br/>opspulse-web<br/>nginx + SPA]
    WEB -- /api --> API[Cloud Run service<br/>opspulse-api<br/>FastAPI]
    API -- jobs --> MR[(Memorystore<br/>Redis)]
    WP[Cloud Run worker pool<br/>opspulse-worker] -- BLPOP --> MR
    API --> SQL[(Cloud SQL<br/>PostgreSQL 16 + pgvector)]
    WP --> SQL
    WP -- HTTPS --> GEM[Gemini API]
    SM[Secret Manager] -.-> API
    SM -.-> WP
    AR[Artifact Registry] -.images.-> WEB & API & WP
    subgraph VPC[VPC: private IPs, Direct VPC egress]
        MR
        SQL
    end
```

| Component | Service | Notes |
|---|---|---|
| Web UI | Cloud Run service | nginx serves the SPA and proxies `/api` to the API service (`API_UPSTREAM`) |
| API | Cloud Run service | stateless; request timeout raised to 3600 s for SSE |
| Worker | Cloud Run **worker pool** | long-running, no HTTP port; scale instances for throughput |
| Database | Cloud SQL for PostgreSQL 16 | `vector` extension is supported; private IP only |
| Queue / pub-sub | Memorystore for Redis | private IP only |
| Secrets | Secret Manager | `GEMINI_API_KEY`, `JWT_SECRET`, DB password |
| Images | Artifact Registry | built by Cloud Build or CI |
| Networking | Direct VPC egress | Cloud Run reaches private IPs of Cloud SQL and Redis; egress to Gemini goes out normally |

## 1. Variables and APIs

```bash
PROJECT=my-project
REGION=us-central1
REPO=opspulse
NET=default
SUBNET=default
gcloud config set project $PROJECT
gcloud services enable run.googleapis.com sqladmin.googleapis.com redis.googleapis.com \
  secretmanager.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
  servicenetworking.googleapis.com compute.googleapis.com
```

## 2. Private networking

Cloud SQL private IP needs private services access on the VPC:

```bash
gcloud compute addresses create google-managed-services --global \
  --purpose=VPC_PEERING --prefix-length=16 --network=$NET
gcloud services vpc-peerings connect --service=servicenetworking.googleapis.com \
  --ranges=google-managed-services --network=$NET
```

## 3. Cloud SQL (PostgreSQL + pgvector)

```bash
gcloud sql instances create opspulse-db --database-version=POSTGRES_16 \
  --region=$REGION --tier=db-custom-2-7680 --network=$NET --no-assign-ip \
  --availability-type=REGIONAL --backup --enable-point-in-time-recovery
gcloud sql databases create opspulse --instance=opspulse-db
DB_PASS=$(openssl rand -base64 24)
gcloud sql users create opspulse --instance=opspulse-db --password="$DB_PASS"
DB_IP=$(gcloud sql instances describe opspulse-db --format='value(ipAddresses[0].ipAddress)')
```

The first migration runs `CREATE EXTENSION IF NOT EXISTS vector`. On Cloud SQL
this needs a user with `cloudsqlsuperuser`; if the `opspulse` user lacks it,
connect once as `postgres` and run `CREATE EXTENSION vector;` in the `opspulse`
database.

## 4. Memorystore for Redis

```bash
gcloud redis instances create opspulse-redis --region=$REGION --tier=standard \
  --size=1 --network=$NET --redis-version=redis_7_2
REDIS_IP=$(gcloud redis instances describe opspulse-redis --region=$REGION --format='value(host)')
```

## 5. Secrets

```bash
printf '%s' "postgresql+psycopg://opspulse:${DB_PASS}@${DB_IP}:5432/opspulse" | \
  gcloud secrets create opspulse-database-url --data-file=-
openssl rand -hex 32 | tr -d '\n' | gcloud secrets create opspulse-jwt-secret --data-file=-
printf '%s' "$GEMINI_API_KEY" | gcloud secrets create opspulse-gemini-key --data-file=-

gcloud iam service-accounts create opspulse-runtime
SA=opspulse-runtime@$PROJECT.iam.gserviceaccount.com
for s in opspulse-database-url opspulse-jwt-secret opspulse-gemini-key; do
  gcloud secrets add-iam-policy-binding $s --member=serviceAccount:$SA \
    --role=roles/secretmanager.secretAccessor
done
```

The Gemini key lives only in Secret Manager and the backend's environment;
the browser never sees it (`/api/system/info` only reports whether it is set).

## 6. Build images

```bash
gcloud artifacts repositories create $REPO --repository-format=docker --location=$REGION
IMG=$REGION-docker.pkg.dev/$PROJECT/$REPO
gcloud builds submit backend  --tag $IMG/backend:v1
gcloud builds submit frontend --tag $IMG/web:v1
```

## 7. Deploy

Shared settings for API and worker:

```bash
COMMON=(--region=$REGION --service-account=$SA
  --network=$NET --subnet=$SUBNET --vpc-egress=private-ranges-only
  --set-secrets=DATABASE_URL=opspulse-database-url:latest,JWT_SECRET=opspulse-jwt-secret:latest,GEMINI_API_KEY=opspulse-gemini-key:latest
  --set-env-vars=REDIS_URL=redis://$REDIS_IP:6379/0,AGENT_MODE=ai,GEMINI_MODEL=gemini-2.5-flash,ENVIRONMENT=production,LOG_JSON=true)
```

Migrations and the one-time seed run as a Cloud Run job:

```bash
gcloud run jobs deploy opspulse-migrate --image=$IMG/backend:v1 "${COMMON[@]}" \
  --command=sh --args=-c,"alembic upgrade head && python -m app.simulation.seed"
gcloud run jobs execute opspulse-migrate --region=$REGION --wait
```

API (`SEED_ON_STARTUP=false` in production; the job above seeds):

```bash
gcloud run deploy opspulse-api --image=$IMG/backend:v1 "${COMMON[@]}" \
  --update-env-vars=SEED_ON_STARTUP=false,CORS_ORIGINS='["https://YOUR-WEB-URL"]' \
  --port=8000 --timeout=3600 --min-instances=1 --cpu=1 --memory=1Gi \
  --no-allow-unauthenticated
API_URL=$(gcloud run services describe opspulse-api --region=$REGION --format='value(status.url)')
```

Worker (a worker pool runs continuously and has no HTTP endpoint):

```bash
gcloud run worker-pools deploy opspulse-worker --image=$IMG/backend:v1 "${COMMON[@]}" \
  --command=python --args=-m,app.worker --instances=2 --cpu=1 --memory=1Gi
```

Web UI:

```bash
gcloud run deploy opspulse-web --image=$IMG/web:v1 --region=$REGION \
  --set-env-vars=API_UPSTREAM=$API_URL --port=8080 --allow-unauthenticated
```

The nginx config is a template: `PORT` (Cloud Run injects 8080) and
`API_UPSTREAM` are substituted at container start, and nginx sends the
upstream's own host name (`proxy_ssl_server_name on`), so proxying to a
`*.run.app` URL works.

If the API is deployed with `--no-allow-unauthenticated`, nginx's calls need an
identity token. The simplest secure setup is to put both services behind one
external HTTPS load balancer with path routing (`/api/*` → API, `/*` → web) and
Cloud Armor, and use internal ingress for the API; alternatively, allow
unauthenticated invocation of the API and rely on the app's JWT auth.

## 8. Operations

* **Scaling**: API scales on requests; worker pool instance count sets
  investigation throughput (each worker runs one job at a time). Investigations
  are idempotent to resume, and orphaned runs (stale heartbeat > 90 s) are
  re-queued by any worker on startup.
* **Logs**: the backend writes JSON logs with request IDs, which Cloud Logging
  parses. Every agent step is also in the `agent_steps` table and the Traces UI.
* **Health**: `/api/health` checks DB and Redis; use it for a startup probe.
* **Backups**: Cloud SQL automated backups and point-in-time recovery (enabled
  above). Redis holds only the queue and transient events.
* **Cost controls**: set `AGENT_TOOL_BUDGET` and `AGENT_MAX_ITERATIONS`; every
  investigation records tokens and estimated cost, so per-incident spend is
  visible on the Evaluation and Traces pages. Add a Gemini quota or budget alert.
* **Security**: rotate `JWT_SECRET` and the DB password in Secret Manager (new
  revision picks up `:latest`), keep Cloud SQL and Redis private-IP only, and
  replace the seeded demo users with real accounts (*Settings → Users*) or put
  Identity-Aware Proxy in front.

References: [Direct VPC egress](https://docs.cloud.google.com/run/docs/configuring/vpc-direct-vpc),
[Cloud Run worker pools](https://docs.cloud.google.com/run/docs/deploy-worker-pools),
[Memorystore from Cloud Run](https://docs.cloud.google.com/run/docs/integrate/redis-memorystore).
