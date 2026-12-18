"""Service topology of the simulated e-commerce platform ("ShopFast")."""
from __future__ import annotations

SERVICES: list[dict] = [
    {"name": "api-gateway", "kind": "gateway", "tier": 1, "team": "edge", "zone": "us-central1-a", "language": "envoy",
     "description": "Public entry point. Routes /api/* traffic, terminates TLS, enforces rate limits."},
    {"name": "checkout-service", "kind": "service", "tier": 1, "team": "payments", "zone": "us-central1-a", "language": "python",
     "description": "Orchestrates the checkout flow: cart validation, payment authorization and order placement."},
    {"name": "payment-service", "kind": "service", "tier": 1, "team": "payments", "zone": "us-central1-a", "language": "java",
     "description": "Authorizes and captures card payments. Calls fraud-service for risk scoring before authorization."},
    {"name": "fraud-service", "kind": "service", "tier": 1, "team": "risk", "zone": "us-central1-c", "language": "python",
     "description": "Real-time fraud risk scoring backed by an ML model server pool."},
    {"name": "order-service", "kind": "service", "tier": 1, "team": "orders", "zone": "us-central1-a", "language": "python",
     "description": "Creates and tracks orders. Owns postgres-orders and publishes order-events to Kafka."},
    {"name": "inventory-service", "kind": "service", "tier": 1, "team": "orders", "zone": "us-central1-b", "language": "go",
     "description": "Stock reservations and availability checks. Owns postgres-inventory."},
    {"name": "user-service", "kind": "service", "tier": 1, "team": "identity", "zone": "us-central1-a", "language": "python",
     "description": "Authentication, sessions and user profiles. Sessions are cached in redis-cache."},
    {"name": "catalog-service", "kind": "service", "tier": 2, "team": "catalog", "zone": "us-central1-a", "language": "go",
     "description": "Product catalog API with read-through caching in redis-cache."},
    {"name": "search-service", "kind": "service", "tier": 2, "team": "catalog", "zone": "us-central1-c", "language": "java",
     "description": "Full-text product search, query parsing and ranking."},
    {"name": "recommendation-service", "kind": "service", "tier": 3, "team": "ml-platform", "zone": "us-central1-c", "language": "java",
     "description": "Personalized product recommendations served from an in-process feature cache."},
    {"name": "notification-service", "kind": "service", "tier": 2, "team": "growth", "zone": "us-central1-a", "language": "python",
     "description": "Consumes order-events from Kafka and sends transactional email/SMS."},
    {"name": "postgres-orders", "kind": "database", "tier": 1, "team": "dba", "zone": "us-central1-a", "language": None,
     "description": "PostgreSQL 16 primary for orders (Cloud SQL, 8 vCPU)."},
    {"name": "postgres-inventory", "kind": "database", "tier": 1, "team": "dba", "zone": "us-central1-b", "language": None,
     "description": "PostgreSQL 16 primary for inventory (Cloud SQL, 4 vCPU)."},
    {"name": "postgres-users", "kind": "database", "tier": 1, "team": "dba", "zone": "us-central1-a", "language": None,
     "description": "PostgreSQL 16 primary for users and profiles."},
    {"name": "redis-cache", "kind": "cache", "tier": 1, "team": "platform", "zone": "us-central1-a", "language": None,
     "description": "Shared Redis 7 (Memorystore) for sessions and catalog cache. maxclients=10000."},
    {"name": "kafka", "kind": "queue", "tier": 1, "team": "platform", "zone": "us-central1-a", "language": None,
     "description": "Kafka cluster (3 brokers). Topic order-events, 12 partitions."},
    {"name": "email-provider", "kind": "external", "tier": 3, "team": "growth", "zone": "external", "language": None,
     "description": "Third-party transactional email API (synthetic probe metrics only)."},
]

DEPENDENCIES: list[tuple[str, str, str, bool]] = [
    # (source, target, type, critical)
    ("api-gateway", "checkout-service", "http", True),
    ("api-gateway", "catalog-service", "http", True),
    ("api-gateway", "search-service", "http", False),
    ("api-gateway", "user-service", "http", True),
    ("api-gateway", "order-service", "http", True),
    ("api-gateway", "recommendation-service", "http", False),
    ("checkout-service", "payment-service", "grpc", True),
    ("checkout-service", "order-service", "http", True),
    ("checkout-service", "inventory-service", "grpc", True),
    ("checkout-service", "user-service", "http", True),
    ("checkout-service", "redis-cache", "cache", False),
    ("payment-service", "fraud-service", "http", True),
    ("order-service", "postgres-orders", "sql", True),
    ("order-service", "kafka", "kafka", True),
    ("order-service", "inventory-service", "grpc", True),
    ("inventory-service", "postgres-inventory", "sql", True),
    ("user-service", "redis-cache", "cache", True),
    ("user-service", "postgres-users", "sql", True),
    ("catalog-service", "redis-cache", "cache", True),
    ("catalog-service", "postgres-inventory", "sql", False),
    ("search-service", "catalog-service", "http", False),
    ("recommendation-service", "catalog-service", "http", False),
    ("recommendation-service", "redis-cache", "cache", False),
    ("notification-service", "kafka", "kafka", True),
    ("notification-service", "email-provider", "http", True),
]

SERVICE_NAMES = [s["name"] for s in SERVICES]
SERVICE_BY_NAME = {s["name"]: s for s in SERVICES}

# Baseline (mean, jitter) for each metric by service kind.
BASE_METRICS: dict[str, dict[str, tuple[float, float]]] = {
    "service": {
        "request_rate": (220.0, 25.0),
        "error_rate": (0.4, 0.15),
        "latency_p99_ms": (180.0, 25.0),
        "cpu_utilization": (38.0, 5.0),
        "memory_utilization": (52.0, 2.0),
        "pod_restarts": (0.0, 0.0),
        "network_packet_loss_pct": (0.02, 0.02),
        "tcp_retransmits": (12.0, 4.0),
    },
    "gateway": {
        "request_rate": (1400.0, 120.0),
        "error_rate": (0.3, 0.1),
        "latency_p99_ms": (240.0, 30.0),
        "cpu_utilization": (30.0, 4.0),
        "memory_utilization": (40.0, 2.0),
        "network_packet_loss_pct": (0.02, 0.02),
    },
    "database": {
        "cpu_utilization": (35.0, 5.0),
        "connections_active": (24.0, 3.0),
        "query_latency_ms": (4.0, 1.0),
        "replication_lag_s": (0.3, 0.1),
        "network_packet_loss_pct": (0.02, 0.02),
    },
    "cache": {
        "cpu_utilization": (22.0, 4.0),
        "redis_latency_ms": (0.9, 0.2),
        "redis_connected_clients": (320.0, 25.0),
        "redis_memory_utilization": (64.0, 1.5),
        "redis_evicted_keys": (0.0, 0.0),
    },
    "queue": {
        "broker_cpu_utilization": (28.0, 4.0),
        "messages_in_rate": (180.0, 20.0),
        "under_replicated_partitions": (0.0, 0.0),
    },
    "external": {
        "error_rate": (0.2, 0.1),
        "latency_p99_ms": (420.0, 60.0),
    },
}

# Extra per-service metrics.
EXTRA_METRICS: dict[str, dict[str, tuple[float, float]]] = {
    "order-service": {"db_pool_active_connections": (8.0, 2.0), "db_pool_wait_ms": (2.0, 1.0)},
    "inventory-service": {"db_pool_active_connections": (6.0, 2.0), "db_pool_wait_ms": (1.5, 0.8),
                          "network_latency_ms": (0.6, 0.15)},
    "user-service": {"db_pool_active_connections": (5.0, 1.5), "db_pool_wait_ms": (1.0, 0.5)},
    "notification-service": {"kafka_consumer_lag": (60.0, 25.0), "kafka_rebalances": (0.0, 0.0)},
    "recommendation-service": {"gc_pause_ms": (35.0, 10.0)},
    "search-service": {"gc_pause_ms": (40.0, 10.0), "request_queue_depth": (4.0, 2.0)},
    "payment-service": {"circuit_breaker_open": (0.0, 0.0)},
    "postgres-inventory": {"network_latency_ms": (0.5, 0.1)},
}


def metrics_for(service: str) -> dict[str, tuple[float, float]]:
    kind = SERVICE_BY_NAME[service]["kind"]
    out = dict(BASE_METRICS[kind])
    out.update(EXTRA_METRICS.get(service, {}))
    return out


# Request-log templates per service (normal traffic).
NORMAL_LOG_TEMPLATES: dict[str, list[str]] = {
    "api-gateway": ["GET /api/v1/products 200 {ms}ms upstream=catalog-service", "POST /api/v1/checkout 200 {ms}ms upstream=checkout-service",
                    "GET /api/v1/search?q=*** 200 {ms}ms upstream=search-service"],
    "checkout-service": ["checkout completed order_id=ord_{id} amount_cents={n} in {ms}ms", "cart validated cart_id=c_{id} items={small}"],
    "payment-service": ["authorization approved payment_id=pay_{id} risk_score=0.{small}", "capture succeeded payment_id=pay_{id}"],
    "fraud-service": ["risk score computed request_id=r_{id} score=0.{small} model=v7 latency={ms}ms"],
    "order-service": ["order created order_id=ord_{id} status=PENDING", "published order-events offset={n} partition={small}"],
    "inventory-service": ["reservation ok sku=SKU-{n} qty={small}", "availability check sku=SKU-{n} in_stock=true"],
    "user-service": ["session validated user_id=u_{id}", "login succeeded user_id=u_{id} mfa=false"],
    "catalog-service": ["GET /products/{n} cache=hit {ms}ms", "GET /products/{n} cache=miss db=postgres-inventory {ms}ms"],
    "search-service": ["query executed terms=2 hits={n} took={ms}ms", "index refresh completed shard={small}"],
    "recommendation-service": ["served recommendations user_id=u_{id} items=12 {ms}ms"],
    "notification-service": ["email sent template=order_confirmation order_id=ord_{id} provider=email-provider",
                             "consumed order-events batch size={small} lag={small}"],
    "postgres-orders": ["checkpoint complete: wrote {n} buffers", "autovacuum: processing table orders"],
    "postgres-inventory": ["checkpoint complete: wrote {n} buffers"],
    "postgres-users": ["checkpoint complete: wrote {n} buffers"],
    "redis-cache": ["DB saved on disk", "Background saving terminated with success"],
    "kafka": ["[Controller] partition order-events-{small} leader elected", "Log segment rolled for order-events-{small}"],
    "email-provider": ["probe ok status=202 latency={ms}ms"],
}

# Benign noise present in every window — distractors for the agent.
NOISE_LOG_TEMPLATES: list[tuple[str, str, str]] = [
    ("checkout-service", "WARN", "coupon validation slow: promo-service fallback used ({ms}ms)"),
    ("catalog-service", "WARN", "image resize cache miss for SKU-{n}"),
    ("user-service", "ERROR", "login failed for user_id=u_{id}: invalid password"),
    ("api-gateway", "WARN", "client 203.0.113.{small} exceeded soft rate limit (429 returned)"),
    ("search-service", "WARN", "query parser: unsupported operator '~' ignored"),
    ("order-service", "WARN", "deprecated field 'gift_wrap' used by client ios-4.2"),
    ("notification-service", "WARN", "SMS provider responded slowly ({ms}ms), retried once"),
    ("payment-service", "ERROR", "card declined payment_id=pay_{id} reason=insufficient_funds"),
    ("inventory-service", "WARN", "reservation for SKU-{n} expired before confirmation"),
    ("recommendation-service", "WARN", "feature vector missing for new user u_{id}; using popular items"),
]
