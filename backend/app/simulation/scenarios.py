"""Fault-injection scenario definitions with ground truth.

Each scenario declares *effects* (metric shapes, log bursts, deployments) relative to
the incident start (minute 0). The generator applies them on top of normal baseline
behaviour for every service, plus distractors, so the data is internally consistent:
the incident description only states symptoms, and the ground-truth root cause is only
discoverable by correlating logs, metrics, deployments and dependencies.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class MetricEffect:
    service: str
    metric: str
    shape: str  # step | ramp | sawtooth | spike
    start_min: int
    end_min: int
    target: float
    period_min: int = 30  # sawtooth period


@dataclass(frozen=True)
class LogEffect:
    service: str
    level: str
    templates: tuple[str, ...]
    per_min: float
    start_min: int
    end_min: int


@dataclass(frozen=True)
class DeploymentDef:
    service: str
    version: str
    previous_version: str
    offset_min: int
    summary: str
    deployed_by: str = "ci-bot"
    status: str = "succeeded"


@dataclass(frozen=True)
class KeySignal:
    """A piece of evidence an ideal investigation should surface (for coverage)."""

    source_type: str  # logs | metrics | deployments | dependencies
    service: str
    marker: str  # metric name, log substring or version


@dataclass(frozen=True)
class Scenario:
    key: str
    name: str
    category: str
    title: str
    description: str
    incident_service: str
    affected_services: tuple[str, ...]
    severity: str
    hours_ago: float
    root_cause_service: str
    accepted_services: tuple[str, ...]
    root_cause: str
    key_terms: tuple[str, ...]
    key_signals: tuple[KeySignal, ...]
    metric_effects: tuple[MetricEffect, ...] = field(default_factory=tuple)
    log_effects: tuple[LogEffect, ...] = field(default_factory=tuple)
    deployments: tuple[DeploymentDef, ...] = field(default_factory=tuple)
    distractors: str = ""


SCENARIOS: tuple[Scenario, ...] = (
    # 1 ---------------------------------------------------------------------------
    Scenario(
        key="db_pool_exhaustion",
        name="Database connection pool exhaustion",
        category="db_connection_pool_exhaustion",
        title="Checkout failing to place orders",
        description="Customers report checkout hangs and then fails with 'Something went wrong'. "
                    "checkout-service p99 latency is above 10s and 5xx responses are elevated.",
        incident_service="checkout-service",
        affected_services=("checkout-service", "order-service", "api-gateway"),
        severity="P1",
        hours_ago=3,
        root_cause_service="order-service",
        accepted_services=("order-service",),
        root_cause="order-service SQLAlchemy connection pool (size 20) exhausted: the order-export job holds "
                   "connections inside long transactions, so request handlers time out waiting for a connection.",
        key_terms=("pool", "connection", "order-service", "export"),
        key_signals=(
            KeySignal("logs", "order-service", "QueuePool limit"),
            KeySignal("metrics", "order-service", "db_pool_active_connections"),
            KeySignal("metrics", "order-service", "db_pool_wait_ms"),
        ),
        metric_effects=(
            MetricEffect("order-service", "db_pool_active_connections", "ramp", -12, 0, 20),
            MetricEffect("order-service", "db_pool_active_connections", "step", 0, 60, 20),
            MetricEffect("order-service", "db_pool_wait_ms", "ramp", -6, 2, 28000),
            MetricEffect("order-service", "db_pool_wait_ms", "step", 2, 60, 29500),
            MetricEffect("order-service", "latency_p99_ms", "step", 0, 60, 30000),
            MetricEffect("order-service", "error_rate", "step", 0, 60, 31),
            MetricEffect("checkout-service", "latency_p99_ms", "step", 0, 60, 12500),
            MetricEffect("checkout-service", "error_rate", "step", 1, 60, 24),
            MetricEffect("api-gateway", "error_rate", "step", 1, 60, 4.5),
            MetricEffect("postgres-orders", "connections_active", "step", -12, 60, 31),
            MetricEffect("postgres-orders", "query_latency_ms", "step", -12, 60, 5.5),
        ),
        log_effects=(
            LogEffect("order-service", "ERROR", (
                "sqlalchemy.exc.TimeoutError: QueuePool limit of size 20 overflow 0 reached, connection timed out, timeout 30.00",
                "Failed to acquire DB connection for POST /orders after 30000ms",
            ), 6, 0, 60),
            LogEffect("order-service", "WARN", (
                "Long-running transaction held connection for {secs}s (job=order-export, rows={n})",
            ), 1, -15, 60),
            LogEffect("checkout-service", "ERROR", (
                "POST http://order-service/orders failed: 503 Service Unavailable (upstream timeout after 10000ms)",
                "checkout aborted cart_id=c_{id}: order placement failed",
            ), 5, 1, 60),
        ),
        deployments=(
            DeploymentDef("order-service", "v3.8.0", "v3.7.4", -3 * 24 * 60, "Add scheduled order-export job (CSV for finance)"),
            DeploymentDef("catalog-service", "v5.3.1", "v5.3.0", -18, "Update product image CDN hostnames"),
        ),
        distractors="Unrelated catalog-service deploy 18 minutes before; checkout errors are a symptom of order-service.",
    ),
    # 2 ---------------------------------------------------------------------------
    Scenario(
        key="memory_leak",
        name="Application memory leak",
        category="memory_leak",
        title="Recommendations intermittently unavailable",
        description="The 'Recommended for you' widget is intermittently empty and recommendation-service "
                    "is returning errors. On-call noticed pods restarting.",
        incident_service="recommendation-service",
        affected_services=("recommendation-service",),
        severity="P3",
        hours_ago=23,
        root_cause_service="recommendation-service",
        accepted_services=("recommendation-service",),
        root_cause="Memory leak in recommendation-service v1.12.0: the new in-process user-embedding cache has no "
                   "eviction, so heap grows until pods are OOMKilled and restart.",
        key_terms=("memory", "leak", "cache", "oom"),
        key_signals=(
            KeySignal("metrics", "recommendation-service", "memory_utilization"),
            KeySignal("logs", "recommendation-service", "OOMKilled"),
            KeySignal("deployments", "recommendation-service", "v1.12.0"),
        ),
        metric_effects=(
            MetricEffect("recommendation-service", "memory_utilization", "ramp", -175, -40, 96),
            MetricEffect("recommendation-service", "memory_utilization", "sawtooth", -40, 60, 97, period_min=18),
            MetricEffect("recommendation-service", "pod_restarts", "step", -30, 60, 3),
            MetricEffect("recommendation-service", "gc_pause_ms", "ramp", -90, 0, 1400),
            MetricEffect("recommendation-service", "gc_pause_ms", "step", 0, 60, 1600),
            MetricEffect("recommendation-service", "error_rate", "step", -5, 60, 14),
            MetricEffect("recommendation-service", "latency_p99_ms", "step", -20, 60, 2600),
            MetricEffect("search-service", "cpu_utilization", "spike", 10, 16, 71),
        ),
        log_effects=(
            LogEffect("recommendation-service", "WARN", ("GC overhead: pause {ms}ms, heap {pct}% used",), 2, -90, 60),
            LogEffect("recommendation-service", "ERROR", (
                "java.lang.OutOfMemoryError: Java heap space at FeatureCache.put(FeatureCache.java:88)",
                "Container recommendation-service killed: OOMKilled (exit code 137)",
            ), 0.6, -30, 60),
        ),
        deployments=(
            DeploymentDef("recommendation-service", "v1.12.0", "v1.11.3", -190, "Introduce in-process user-embedding cache for faster scoring"),
            DeploymentDef("user-service", "v8.0.4", "v8.0.3", -50, "Bump password hashing library"),
        ),
        distractors="Short search-service CPU blip; unrelated user-service deploy.",
    ),
    # 3 ---------------------------------------------------------------------------
    Scenario(
        key="cpu_saturation",
        name="CPU saturation",
        category="cpu_saturation",
        title="Search latency above 5 seconds",
        description="Product search is very slow (p99 > 5s) and some searches time out. Started suddenly; "
                    "no reported changes by the catalog team.",
        incident_service="search-service",
        affected_services=("search-service", "api-gateway"),
        severity="P2",
        hours_ago=43,
        root_cause_service="search-service",
        accepted_services=("search-service",),
        root_cause="search-service CPU saturated (~99%) by a surge of expensive leading-wildcard queries from a "
                   "crawler client, causing CPU throttling and request queueing.",
        key_terms=("cpu", "crawler", "wildcard", "throttl"),
        key_signals=(
            KeySignal("metrics", "search-service", "cpu_utilization"),
            KeySignal("logs", "search-service", "CPU throttling"),
            KeySignal("metrics", "search-service", "request_rate"),
        ),
        metric_effects=(
            MetricEffect("search-service", "cpu_utilization", "ramp", -6, 0, 99),
            MetricEffect("search-service", "cpu_utilization", "step", 0, 60, 99),
            MetricEffect("search-service", "request_rate", "step", -8, 60, 690),
            MetricEffect("search-service", "request_queue_depth", "step", -2, 60, 340),
            MetricEffect("search-service", "latency_p99_ms", "step", -1, 60, 6200),
            MetricEffect("search-service", "error_rate", "step", 2, 60, 6.5),
            MetricEffect("api-gateway", "latency_p99_ms", "step", 0, 60, 900),
        ),
        log_effects=(
            LogEffect("search-service", "WARN", (
                "CPU throttling detected: cfs_throttled_periods={n} in last 60s",
                "Request queue depth {n} exceeds threshold 200",
                "Slow query: leading wildcard regex '*{word}*' took {ms}ms",
            ), 4, -5, 60),
            LogEffect("search-service", "ERROR", ("Search request timed out after 5000ms (queue wait {ms}ms)",), 1.5, 2, 60),
            LogEffect("api-gateway", "WARN", ("client crawler-bot-7 (198.51.100.23) request volume 9x baseline on /api/v1/search",), 0.5, -8, 60),
        ),
        deployments=(
            DeploymentDef("user-service", "v8.0.3", "v8.0.2", -40, "Fix avatar upload content-type"),
        ),
        distractors="Unrelated user-service deploy 40 minutes before.",
    ),
    # 4 ---------------------------------------------------------------------------
    Scenario(
        key="bad_deployment",
        name="Bad deployment causing HTTP 500 errors",
        category="bad_deployment",
        title="Spike in checkout 500 errors",
        description="Alert: checkout-service 5xx error rate above 25% for 5 minutes. Customers cannot complete purchases.",
        incident_service="checkout-service",
        affected_services=("checkout-service", "api-gateway"),
        severity="P1",
        hours_ago=67,
        root_cause_service="checkout-service",
        accepted_services=("checkout-service",),
        root_cause="checkout-service v2.14.0 introduced a serializer regression: requests without "
                   "'payment_method_token' raise KeyError, returning HTTP 500. Errors start right after the rollout.",
        key_terms=("v2.14.0", "deploy", "keyerror", "rollback"),
        key_signals=(
            KeySignal("deployments", "checkout-service", "v2.14.0"),
            KeySignal("logs", "checkout-service", "KeyError"),
            KeySignal("metrics", "checkout-service", "error_rate"),
        ),
        metric_effects=(
            MetricEffect("checkout-service", "error_rate", "step", -3, 60, 38),
            MetricEffect("checkout-service", "latency_p99_ms", "step", -3, 60, 260),
            MetricEffect("api-gateway", "error_rate", "step", -3, 60, 6),
            MetricEffect("email-provider", "latency_p99_ms", "spike", -30, 20, 1900),
            MetricEffect("redis-cache", "redis_latency_ms", "spike", 15, 18, 3.5),
        ),
        log_effects=(
            LogEffect("checkout-service", "ERROR", (
                "Unhandled exception in POST /checkout: KeyError: 'payment_method_token' (serializers/v2.py:142)",
                "500 Internal Server Error POST /api/v1/checkout request_id=r_{id}",
            ), 8, -3, 60),
            LogEffect("notification-service", "WARN", ("email-provider responded slowly ({ms}ms), retrying",), 1, -30, 20),
        ),
        deployments=(
            DeploymentDef("checkout-service", "v2.14.0", "v2.13.2", -4, "Refactor checkout request serializer (v2)", deployed_by="alice"),
            DeploymentDef("inventory-service", "v4.9.0", "v4.8.7", -95, "Batch reservation API"),
        ),
        distractors="email-provider slowness and a Redis latency blip unrelated to checkout errors.",
    ),
    # 5 ---------------------------------------------------------------------------
    Scenario(
        key="redis_timeout",
        name="Redis connection timeout",
        category="redis_timeout",
        title="Login and product pages slow with intermittent 504s",
        description="Users report slow logins and product pages; api-gateway shows intermittent 504 Gateway Timeout "
                    "for user-service and catalog-service routes.",
        incident_service="user-service",
        affected_services=("user-service", "catalog-service", "api-gateway"),
        severity="P2",
        hours_ago=91,
        root_cause_service="redis-cache",
        accepted_services=("redis-cache",),
        root_cause="redis-cache is saturated: a cleanup cron runs 'KEYS session:*' (O(N), blocking the single-threaded "
                   "server), latency jumps to ~450ms and clients pile up to maxclients, so user-service and "
                   "catalog-service Redis calls time out.",
        key_terms=("redis", "keys", "timeout", "maxclients"),
        key_signals=(
            KeySignal("metrics", "redis-cache", "redis_latency_ms"),
            KeySignal("logs", "user-service", "Timeout reading from socket"),
            KeySignal("logs", "redis-cache", "KEYS"),
        ),
        metric_effects=(
            MetricEffect("redis-cache", "redis_latency_ms", "step", -2, 60, 450),
            MetricEffect("redis-cache", "redis_connected_clients", "ramp", -2, 8, 10000),
            MetricEffect("redis-cache", "redis_connected_clients", "step", 8, 60, 10000),
            MetricEffect("redis-cache", "cpu_utilization", "step", -2, 60, 97),
            MetricEffect("user-service", "latency_p99_ms", "step", 0, 60, 5200),
            MetricEffect("user-service", "error_rate", "step", 0, 60, 18),
            MetricEffect("catalog-service", "latency_p99_ms", "step", 0, 60, 3100),
            MetricEffect("catalog-service", "error_rate", "step", 0, 60, 7),
            MetricEffect("postgres-users", "connections_active", "step", 0, 60, 55),
            MetricEffect("postgres-inventory", "cpu_utilization", "step", 0, 60, 62),
        ),
        log_effects=(
            LogEffect("user-service", "ERROR", (
                "redis.exceptions.TimeoutError: Timeout reading from socket (redis-cache:6379)",
                "Session lookup failed for user_id=u_{id}: Redis timeout after 500ms",
            ), 6, 0, 60),
            LogEffect("catalog-service", "WARN", ("Cache read failed, falling back to postgres-inventory: redis timeout after 300ms",), 4, 0, 60),
            LogEffect("redis-cache", "WARN", (
                "Slow log: KEYS session:* took {ms}ms (client=session-cleanup-cron)",
                "max number of clients reached (maxclients=10000)",
            ), 1.5, -2, 60),
        ),
        deployments=(
            DeploymentDef("catalog-service", "v5.3.0", "v5.2.1", -70, "Add product badges"),
        ),
        distractors="Higher DB load on postgres-users/postgres-inventory is a fallback effect, not the cause.",
    ),
    # 6 ---------------------------------------------------------------------------
    Scenario(
        key="downstream_failure",
        name="Downstream service dependency failure",
        category="downstream_dependency_failure",
        title="Payments failing at checkout",
        description="Checkout is returning 'Payment could not be processed' for most customers. checkout-service "
                    "error rate is elevated; payment team paged.",
        incident_service="checkout-service",
        affected_services=("checkout-service", "payment-service"),
        severity="P1",
        hours_ago=115,
        root_cause_service="fraud-service",
        accepted_services=("fraud-service",),
        root_cause="fraud-service outage (model servers refusing connections) makes payment-service fraud checks fail "
                   "with 503; payment-service circuit breaker opens and checkout payments fail.",
        key_terms=("fraud-service", "503", "circuit breaker", "dependency"),
        key_signals=(
            KeySignal("metrics", "fraud-service", "error_rate"),
            KeySignal("logs", "payment-service", "fraud-service"),
            KeySignal("dependencies", "payment-service", "fraud-service"),
        ),
        metric_effects=(
            MetricEffect("fraud-service", "error_rate", "step", -2, 60, 86),
            MetricEffect("fraud-service", "latency_p99_ms", "step", -2, 60, 4800),
            MetricEffect("payment-service", "error_rate", "step", -1, 60, 52),
            MetricEffect("payment-service", "circuit_breaker_open", "step", 1, 60, 1),
            MetricEffect("checkout-service", "error_rate", "step", -1, 60, 41),
            MetricEffect("api-gateway", "error_rate", "step", -1, 60, 5),
        ),
        log_effects=(
            LogEffect("payment-service", "ERROR", (
                "fraud-service call failed: 503 Service Unavailable (POST /v1/score)",
                "Circuit breaker 'fraud-service' state changed CLOSED -> OPEN (failure rate 87%)",
            ), 5, -1, 60),
            LogEffect("checkout-service", "ERROR", ("payment-service returned 502 for payment authorization cart_id=c_{id}",), 4, -1, 60),
            LogEffect("fraud-service", "ERROR", ("Model server unavailable: connection refused (model-host-{small}:8500)",
                                                 "No healthy model replicas in pool 'risk-v7'"), 4, -2, 60),
        ),
        deployments=(
            DeploymentDef("payment-service", "v6.4.1", "v6.4.0", -130, "Update currency rounding config"),
        ),
        distractors="payment-service config deploy 2h before is unrelated; checkout and payment errors are symptoms.",
    ),
    # 7 ---------------------------------------------------------------------------
    Scenario(
        key="kafka_consumer_lag",
        name="Kafka consumer lag",
        category="kafka_consumer_lag",
        title="Order confirmation emails delayed 30+ minutes",
        description="Customer support reports order confirmation emails arriving 30-60 minutes late. "
                    "No errors visible on the storefront.",
        incident_service="notification-service",
        affected_services=("notification-service", "kafka"),
        severity="P3",
        hours_ago=139,
        root_cause_service="notification-service",
        accepted_services=("notification-service",),
        root_cause="notification-service consumer group is stuck in a rebalance loop after max.poll.records was raised "
                   "to 2000: batches exceed max.poll.interval.ms, consumers are kicked out, offsets are not committed and "
                   "lag on order-events grows.",
        key_terms=("consumer lag", "rebalance", "max.poll", "kafka"),
        key_signals=(
            KeySignal("metrics", "notification-service", "kafka_consumer_lag"),
            KeySignal("logs", "notification-service", "rebalanc"),
            KeySignal("deployments", "notification-service", "v4.2.1"),
        ),
        metric_effects=(
            MetricEffect("notification-service", "kafka_consumer_lag", "ramp", -30, 60, 182000),
            MetricEffect("notification-service", "kafka_rebalances", "step", -30, 60, 6),
            MetricEffect("notification-service", "cpu_utilization", "step", -30, 60, 61),
            MetricEffect("email-provider", "latency_p99_ms", "step", -30, 60, 690),
        ),
        log_effects=(
            LogEffect("notification-service", "WARN", (
                "Consumer group notification-workers rebalancing (generation {n})",
                "max.poll.interval.ms (300000) exceeded: processing batch of 2000 records took {secs}s",
            ), 2, -30, 60),
            LogEffect("notification-service", "ERROR", (
                "CommitFailedException: Commit cannot be completed since the group has already rebalanced",
            ), 1, -28, 60),
        ),
        deployments=(
            DeploymentDef("notification-service", "v4.2.1", "v4.2.0", -36, "Tune consumer: max.poll.records 100 -> 2000 for throughput"),
            DeploymentDef("search-service", "v9.1.0", "v9.0.4", -12, "Synonym dictionary update"),
        ),
        distractors="Kafka brokers healthy; email-provider slightly slower; unrelated search deploy.",
    ),
    # 8 ---------------------------------------------------------------------------
    Scenario(
        key="network_packet_loss",
        name="Network latency and packet loss",
        category="network_latency_packet_loss",
        title="Inventory checks timing out",
        description="inventory-service availability checks are timing out intermittently, degrading checkout. "
                    "Database team says postgres-inventory looks fine.",
        incident_service="inventory-service",
        affected_services=("inventory-service", "checkout-service"),
        severity="P2",
        hours_ago=160,
        root_cause_service="inventory-service",
        accepted_services=("inventory-service", "postgres-inventory"),
        root_cause="Packet loss (~8%) and high latency in zone us-central1-b between inventory-service and "
                   "postgres-inventory cause TCP retransmits and connection timeouts; the database itself is healthy.",
        key_terms=("packet loss", "network", "us-central1-b", "retransmit"),
        key_signals=(
            KeySignal("metrics", "inventory-service", "network_packet_loss_pct"),
            KeySignal("logs", "inventory-service", "connection reset by peer"),
            KeySignal("metrics", "postgres-inventory", "query_latency_ms"),
        ),
        metric_effects=(
            MetricEffect("inventory-service", "network_packet_loss_pct", "step", -3, 60, 8.2),
            MetricEffect("postgres-inventory", "network_packet_loss_pct", "step", -3, 60, 7.9),
            MetricEffect("inventory-service", "tcp_retransmits", "step", -3, 60, 940),
            MetricEffect("inventory-service", "network_latency_ms", "step", -3, 60, 118),
            MetricEffect("postgres-inventory", "network_latency_ms", "step", -3, 60, 112),
            MetricEffect("inventory-service", "latency_p99_ms", "step", -2, 60, 4100),
            MetricEffect("inventory-service", "error_rate", "step", -1, 60, 12),
            MetricEffect("checkout-service", "latency_p99_ms", "step", -1, 60, 2300),
            MetricEffect("checkout-service", "error_rate", "step", -1, 60, 3.2),
            MetricEffect("inventory-service", "db_pool_wait_ms", "step", -2, 60, 900),
        ),
        log_effects=(
            LogEffect("inventory-service", "ERROR", (
                "psycopg.OperationalError: connection to postgres-inventory:5432 timed out",
                "read tcp 10.20.1.{small}:5432: connection reset by peer",
            ), 4, -2, 60),
            LogEffect("inventory-service", "WARN", ("TCP retransmission rate high on eth0: {n} retransmits/min (zone us-central1-b)",), 1, -3, 60),
            LogEffect("checkout-service", "WARN", ("inventory-service availability check slow ({ms}ms), using cached stock level",), 2, -1, 60),
        ),
        deployments=(
            DeploymentDef("order-service", "v3.7.4", "v3.7.3", -55, "Add order notes field"),
        ),
        distractors="DB connection timeouts look like a database problem but server-side query latency is normal.",
    ),
)

SCENARIO_BY_KEY = {s.key: s for s in SCENARIOS}
