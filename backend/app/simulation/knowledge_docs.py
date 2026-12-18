"""Seed content for the operational knowledge base.

Runbooks, postmortems and service docs are written like real internal documents.
Historical incidents deliberately cover only some failure categories and include
misleading near-matches, so retrieval supplements (never replaces) live evidence.
"""
from __future__ import annotations

from app.agent.patterns import PATTERNS
from app.simulation.topology import DEPENDENCIES, SERVICES

RUNBOOKS: list[dict] = [
    {
        "title": "Runbook: Database connection pool saturation",
        "service": None,
        "tags": ["database", "connection-pool", "postgres", "latency"],
        "content": """# Runbook: Database connection pool saturation

## Symptoms
- Request latency rises to the pool checkout timeout (typically 30s) and callers see 503/504.
- Application logs contain `QueuePool limit of size N overflow M reached` (SQLAlchemy) or
  `Connection is not available, request timed out` (HikariCP).
- `db_pool_active_connections` pinned at the configured maximum; `db_pool_wait_ms` spikes.

## Diagnosis
1. Confirm the pool is pinned: compare `db_pool_active_connections` with the pool max (order-service: 20).
2. Check the database itself: if DB CPU and `query_latency_ms` are normal, the database is not the bottleneck;
   connections are being *held* by the application.
3. In `pg_stat_activity`, look for sessions `idle in transaction` and long `xact_start` ages.
4. Look for batch jobs, exports or endpoints that keep a transaction open while doing slow work (I/O, HTTP calls).

## Mitigation
- Pause or kill the job holding connections; restart affected pods to release leaked connections.
- Temporarily increase pool overflow only if the database has headroom.
- Long term: set `idle_in_transaction_session_timeout`, move batch jobs to a separate pool / read replica,
  alert on pool utilization > 80%.
""",
    },
    {
        "title": "Runbook: High memory usage and OOMKilled pods",
        "service": None,
        "tags": ["memory", "oom", "kubernetes", "jvm"],
        "content": """# Runbook: High memory usage and OOMKilled pods

## Symptoms
- `memory_utilization` grows steadily between restarts (sawtooth pattern) and pods restart with exit code 137.
- Logs show `OutOfMemoryError`, `GC overhead`, long GC pauses; latency spikes during full GCs.

## Diagnosis
1. Plot memory over the last 6-24h. Monotonic growth independent of traffic suggests a leak, not load.
2. Correlate the start of the growth with deployments (new caches, listeners, buffers are common culprits).
3. Take a heap dump (`jcmd <pid> GC.heap_dump`) before the next OOM and inspect dominator trees.

## Mitigation
- Roll back the release that introduced the growth.
- Bound in-process caches (max size + TTL). Increase limits/replicas only as a stop-gap.
""",
    },
    {
        "title": "Runbook: High CPU utilization and latency",
        "service": None,
        "tags": ["cpu", "latency", "throttling", "traffic"],
        "content": """# Runbook: High CPU utilization and latency

## Symptoms
- `cpu_utilization` > 90%, CPU throttling (`cfs_throttled_periods`) and growing request queues.
- Latency grows for all endpoints, timeouts appear under load.

## Diagnosis
1. Check whether request volume changed (`request_rate`) and which clients drive it (gateway logs).
2. Identify expensive request types (slow query logs, profiler flame graphs).
3. Rule out noisy neighbours / node-level contention.

## Mitigation
- Rate-limit or block abusive clients at the gateway; scale out the service.
- Optimize the expensive path (e.g. disallow leading-wildcard queries, add caching).
""",
    },
    {
        "title": "Runbook: Elevated 5xx errors after a deployment (rollback procedure)",
        "service": None,
        "tags": ["deployment", "rollback", "5xx", "release"],
        "content": """# Runbook: Elevated 5xx errors after a deployment

## Symptoms
- Error rate jumps within minutes of a rollout; new exception types (KeyError, NullPointerException,
  TypeError) appear in logs. CPU and memory are typically normal.

## Diagnosis
1. Compare error onset with `get_recent_deployments` timestamps for the service *and* its dependencies.
2. Check whether errors come only from new-version pods.
3. Review the change summary / diff for serialization, schema or config changes.

## Mitigation
- Roll back: `deployctl rollback <service> --to <previous_version>`.
- Freeze further deploys for the service until a fix with a regression test is ready.
""",
    },
    {
        "title": "Runbook: Redis latency and client timeouts",
        "service": "redis-cache",
        "tags": ["redis", "cache", "timeout", "sessions"],
        "content": """# Runbook: Redis latency and client timeouts

## Symptoms
- Clients log `Timeout reading from socket` / `redis timeout`; services that depend on cached data slow down
  and fall back to databases (which then see extra load).
- `redis_latency_ms` jumps from ~1ms to hundreds of ms; `redis_connected_clients` climbs toward `maxclients` (10000).

## Diagnosis
1. `SLOWLOG GET 20` - look for O(N) commands such as `KEYS *`, large `SMEMBERS`, `HGETALL` on big hashes.
2. Redis is single-threaded: one blocking command stalls every client.
3. Check `INFO clients` for connection storms caused by client retries.

## Mitigation
- Stop the offending command / cron; replace `KEYS` with incremental `SCAN`.
- Tune client timeouts with jittered retries to avoid connection storms.
""",
    },
    {
        "title": "Runbook: Dependency failures and circuit breakers",
        "service": None,
        "tags": ["dependency", "circuit-breaker", "502", "503", "upstream"],
        "content": """# Runbook: Dependency failures and circuit breakers

## Symptoms
- A service returns 502/503 because a downstream call fails; logs mention `returned 503`, `call failed`,
  `Circuit breaker ... OPEN`.

## Diagnosis
1. Use the dependency graph (`get_service_dependencies`) to list critical downstream services.
2. Check error rate and latency of each critical dependency; follow the chain until you find the deepest
   service whose failure is *not* explained by its own dependencies.
3. Read that service's logs for its intrinsic failure cause.

## Mitigation
- Enable fallback/degraded mode, fail over, or page the owning team of the failing dependency.
- Do not restart the healthy callers - it will not help and may cause retry storms.
""",
    },
    {
        "title": "Runbook: Kafka consumer lag",
        "service": "kafka",
        "tags": ["kafka", "consumer-lag", "rebalance", "async"],
        "content": """# Runbook: Kafka consumer lag

## Symptoms
- Asynchronous work (emails, notifications) is delayed; `kafka_consumer_lag` grows steadily.

## Diagnosis
1. Check broker health first (`broker_cpu_utilization`, `under_replicated_partitions`). If brokers are healthy,
   the problem is the consumer.
2. Look for rebalance loops: `rebalancing (generation N)`, `CommitFailedException`, `max.poll.interval.ms exceeded`.
3. Compare per-batch processing time with `max.poll.interval.ms`; large `max.poll.records` values often cause this.

## Mitigation
- Reduce `max.poll.records` or raise `max.poll.interval.ms`; roll back recent consumer config changes.
- Scale consumers up to the partition count (order-events: 12).
""",
    },
    {
        "title": "Runbook: Network packet loss and zonal degradation",
        "service": None,
        "tags": ["network", "packet-loss", "zone", "latency"],
        "content": """# Runbook: Network packet loss and zonal degradation

## Symptoms
- Connection timeouts and `connection reset by peer` between services that are otherwise healthy.
- `network_packet_loss_pct` and `tcp_retransmits` rise for hosts in one zone.

## Diagnosis
1. Compare packet loss across zones; check the cloud provider status page.
2. Verify the *server-side* health of the dependency (e.g. DB CPU and `query_latency_ms`). Normal server-side latency
   with client-side timeouts points to the network path.

## Mitigation
- Drain traffic from the affected zone; fail over databases only if the zone remains impaired.
- Open a provider support case with packet loss graphs.
""",
    },
    {
        "title": "Runbook: Disk full on nodes or databases",
        "service": None,
        "tags": ["disk", "storage"],
        "content": """# Runbook: Disk full

## Symptoms
- `No space left on device` in logs, failed writes, database read-only mode.

## Mitigation
- Free space (rotate logs, drop temp files), expand the volume, fix log rotation.
""",
    },
    {
        "title": "Incident response process and severity levels",
        "service": None,
        "tags": ["process", "severity", "incident-command"],
        "content": """# Incident response process

## Severity levels
- **P1**: customer-facing outage of a tier-1 flow (checkout, login, payments). Page immediately; update every 15 min.
- **P2**: major degradation (latency, partial errors) of a tier-1/tier-2 service.
- **P3**: minor degradation or degraded non-critical feature (recommendations, delayed emails).
- **P4**: no customer impact.

## Roles
Incident commander, operations lead, communications lead. Mitigate first, root-cause second.
Every P1/P2 requires a blameless postmortem within 5 business days.
""",
    },
]

HISTORICAL_INCIDENTS: list[dict] = [
    {
        "id": "INC-0712", "days_ago": 124, "service": "order-service", "severity": "P1",
        "title": "Orders API timeouts during flash sale",
        "affected": ["order-service", "checkout-service"],
        "root_cause": "order-service connection pool (size 20) exhausted under 4x flash-sale traffic; requests waited 30s for connections.",
        "resolution": "Raised pool overflow, introduced PgBouncer, added pool utilization alert.",
        "category": "db_connection_pool_exhaustion",
        "timeline": "14:02 checkout latency alert; 14:09 order-service QueuePool errors found; 14:20 pool overflow raised; 14:31 recovered.",
    },
    {
        "id": "INC-0745", "days_ago": 98, "service": "search-service", "severity": "P2",
        "title": "search-service pods OOMKilled after synonym dictionary update",
        "affected": ["search-service"],
        "root_cause": "New synonym dictionary loaded fully into heap on every refresh, exhausting memory.",
        "resolution": "Rolled back dictionary; switched to memory-mapped loading.",
        "category": "memory_leak",
        "timeline": "09:15 restarts detected; 09:40 heap dump shows duplicate dictionaries; 10:05 rollback complete.",
    },
    {
        "id": "INC-0768", "days_ago": 71, "service": "checkout-service", "severity": "P1",
        "title": "Checkout 500 errors after v2.9.0 release",
        "affected": ["checkout-service", "api-gateway"],
        "root_cause": "v2.9.0 renamed a request field without backward compatibility; old mobile clients triggered KeyError (HTTP 500).",
        "resolution": "Rolled back to v2.8.4; added contract tests for mobile payloads.",
        "category": "bad_deployment",
        "timeline": "11:00 v2.9.0 deployed; 11:03 error rate 30%; 11:12 rollback; 11:15 recovered.",
    },
    {
        "id": "INC-0781", "days_ago": 55, "service": "user-service", "severity": "P2",
        "title": "Slow logins caused by Redis KEYS scan",
        "affected": ["user-service", "redis-cache"],
        "root_cause": "An ad-hoc maintenance script ran KEYS on the session keyspace, blocking redis-cache for seconds at a time.",
        "resolution": "Killed the script; rewrote it with SCAN; added a redis latency SLO alert.",
        "category": "redis_timeout",
        "timeline": "16:20 login latency alert; 16:31 SLOWLOG shows KEYS; 16:33 script stopped.",
    },
    {
        "id": "INC-0790", "days_ago": 40, "service": "inventory-service", "severity": "P2",
        "title": "Inventory errors during postgres-inventory failover",
        "affected": ["inventory-service", "postgres-inventory"],
        "root_cause": "Planned Cloud SQL maintenance triggered a failover; inventory-service connection pool held stale connections for 4 minutes.",
        "resolution": "Enabled pool pre-ping and shorter connection max lifetime.",
        "category": "database_failover",
        "timeline": "02:00 maintenance; 02:01 connection errors; 02:05 recovered automatically.",
    },
    {
        "id": "INC-0802", "days_ago": 33, "service": "notification-service", "severity": "P3",
        "title": "Email delivery delays due to email-provider outage",
        "affected": ["notification-service", "email-provider"],
        "root_cause": "Third-party email provider returned 503 for 50 minutes; notification-service retried with backoff and emails queued.",
        "resolution": "Provider recovered; added secondary provider failover.",
        "category": "downstream_dependency_failure",
        "timeline": "08:10 provider 503s; 08:15 retries increase; 09:00 provider recovered.",
    },
    {
        "id": "INC-0815", "days_ago": 21, "service": "payment-service", "severity": "P1",
        "title": "Payment authorization failures from expired TLS certificate",
        "affected": ["payment-service", "checkout-service"],
        "root_cause": "Client certificate for the card network gateway expired; all authorizations failed with x509 errors.",
        "resolution": "Rotated certificate; automated renewal with cert-manager.",
        "category": "certificate_expiry",
        "timeline": "00:00 certificate expired; 00:04 payment failures; 00:40 cert rotated.",
    },
    {
        "id": "INC-0822", "days_ago": 12, "service": "catalog-service", "severity": "P3",
        "title": "Catalog latency from runaway reindex cron",
        "affected": ["catalog-service"],
        "root_cause": "A reindex cron ran on API pods and saturated CPU for 25 minutes.",
        "resolution": "Moved the cron to a dedicated job pod with CPU limits.",
        "category": "cpu_saturation",
        "timeline": "13:00 cron start; 13:05 latency alert; 13:25 cron finished.",
    },
]


def postmortem_markdown(h: dict) -> str:
    return f"""# Postmortem {h['id']}: {h['title']}

**Severity:** {h['severity']}  |  **Primary service:** {h['service']}  |  **Affected:** {', '.join(h['affected'])}

## Summary
{h['root_cause']}

## Timeline
{h['timeline']}

## Root cause
{h['root_cause']}

## Resolution and follow-ups
{h['resolution']}

## Lessons learned
- Alert on the leading indicator, not only on customer-facing error rate.
- Check recent changes and dependency health early in the investigation.
"""


def service_doc_markdown(svc: dict) -> str:
    deps = [f"- {t} ({typ}{', critical' if crit else ''})" for s, t, typ, crit in DEPENDENCIES if s == svc["name"]]
    callers = [f"- {s}" for s, t, _, _ in DEPENDENCIES if t == svc["name"]]
    return f"""# Service: {svc['name']}

{svc['description']}

- **Kind:** {svc['kind']}  |  **Tier:** {svc['tier']}  |  **Team:** {svc['team']}  |  **Zone:** {svc['zone']}

## Dependencies
{chr(10).join(deps) or '- none'}

## Called by
{chr(10).join(callers) or '- none'}

## Operational notes
- Dashboards: request_rate, error_rate, latency_p99_ms, cpu_utilization, memory_utilization.
- On-call: #{svc['team']}-oncall. Escalate P1 incidents to the incident commander.
"""


def failure_patterns_markdown() -> str:
    parts = ["# Common failure patterns\n",
             "Reference catalogue of failure signatures used during triage.\n"]
    for p in PATTERNS:
        metrics = ", ".join(f"{m} ({d})" for m, d in p.metric_signals) or "n/a"
        parts.append(f"""## {p.name}

- **Log signatures:** {', '.join('`' + s + '`' for s in p.log_signatures)}
- **Metric signals:** {metrics}
- **Diagnostic checks:** {'; '.join(p.diagnostic_checks)}
- **Corrective actions:** {'; '.join(p.corrective_actions)}
""")
    return "\n".join(parts)


def all_documents() -> list[dict]:
    docs: list[dict] = []
    for svc in SERVICES:
        docs.append({"title": f"Service overview: {svc['name']}", "doc_type": "service_doc", "service": svc["name"],
                     "tags": [svc["kind"], svc["team"]], "content": service_doc_markdown(svc),
                     "source_uri": f"wiki://services/{svc['name']}"})
    for rb in RUNBOOKS:
        slug = rb["title"].lower().replace(" ", "-").replace(":", "")[:60]
        docs.append({"title": rb["title"], "doc_type": "runbook", "service": rb["service"], "tags": rb["tags"],
                     "content": rb["content"], "source_uri": f"wiki://runbooks/{slug}"})
    for h in HISTORICAL_INCIDENTS:
        docs.append({"title": f"Postmortem {h['id']}: {h['title']}", "doc_type": "postmortem", "service": h["service"],
                     "tags": [h["category"], h["severity"]], "content": postmortem_markdown(h),
                     "source_uri": f"incidents://{h['id']}/postmortem", "meta": {"incident_id": h["id"]}})
    docs.append({"title": "Common failure patterns", "doc_type": "failure_pattern", "service": None,
                 "tags": ["patterns", "triage"], "content": failure_patterns_markdown(),
                 "source_uri": "wiki://sre/failure-patterns"})
    return docs
