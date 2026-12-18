"""Generic failure-pattern library.

This is operational domain knowledge (the kind an SRE carries in their head and the
kind found in the "Common failure patterns" knowledge base document). It is used by:

* the deterministic demo reasoning engine, to recognise signatures in *whatever*
  evidence the tools return, and
* the evaluation scorer, to map free-text diagnoses onto a root-cause category.

It contains no scenario identifiers, services or timestamps: the same patterns are
applied to any incident.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class FailurePattern:
    category: str
    name: str
    log_signatures: tuple[str, ...]
    # (metric_name, expected anomaly direction) - "up" or "down"
    metric_signals: tuple[tuple[str, str], ...]
    keywords: tuple[str, ...]
    diagnostic_checks: tuple[str, ...] = field(default_factory=tuple)
    corrective_actions: tuple[str, ...] = field(default_factory=tuple)
    # True if the pattern describes a failure *inside* the service where it is
    # observed (as opposed to a symptom propagated from a dependency).
    intrinsic: bool = True
    # True if a matching log line that names another service (whose name contains one of
    # the pattern keywords) points at that service, e.g. a Redis timeout logged by a client.
    attribute_to_mentioned: bool = False

    def log_regexes(self) -> list[re.Pattern[str]]:
        return [re.compile(s, re.IGNORECASE) for s in self.log_signatures]


PATTERNS: tuple[FailurePattern, ...] = (
    FailurePattern(
        category="db_connection_pool_exhaustion",
        name="Database connection pool exhaustion",
        log_signatures=(r"QueuePool limit", r"connection pool", r"acquire (a )?DB connection", r"Connection is not available",
                        r"too many connections", r"pool exhausted", r"held connection"),
        metric_signals=(("db_pool_active_connections", "up"), ("db_pool_wait_ms", "up")),
        keywords=("pool", "connection pool", "database connection", "db connection", "connections exhausted"),
        diagnostic_checks=("Compare db_pool_active_connections against the configured pool maximum",
                           "List long-running transactions in pg_stat_activity (state='idle in transaction')",
                           "Check for jobs or endpoints that hold connections across slow I/O"),
        corrective_actions=("Kill or pause the job holding connections", "Temporarily raise pool size / add overflow with DB headroom",
                            "Add statement and idle-in-transaction timeouts", "Fix the connection leak and add pool saturation alerts"),
    ),
    FailurePattern(
        category="memory_leak",
        name="Application memory leak",
        log_signatures=(r"OutOfMemoryError", r"OOMKilled", r"GC overhead", r"heap \d+% used", r"exit code 137", r"memory limit"),
        metric_signals=(("memory_utilization", "up"), ("pod_restarts", "up"), ("gc_pause_ms", "up")),
        keywords=("memory", "oom", "heap", "leak", "restarting", "restarts", "crashloop"),
        diagnostic_checks=("Plot memory_utilization over 6-24h to confirm monotonic growth between restarts",
                           "Capture a heap dump / profile before the next OOM", "Correlate growth start with deployments"),
        corrective_actions=("Roll back the release that introduced the growth", "Bound the offending cache (size/TTL eviction)",
                            "Temporarily increase memory limit and replicas to reduce OOM churn"),
    ),
    FailurePattern(
        category="cpu_saturation",
        name="CPU saturation",
        log_signatures=(r"CPU throttling", r"cfs_throttled", r"queue depth \d+ exceeds", r"thread pool saturated", r"regex .* took"),
        metric_signals=(("cpu_utilization", "up"), ("request_queue_depth", "up"), ("request_rate", "up")),
        keywords=("cpu", "slow", "saturat", "throttl", "high load"),
        diagnostic_checks=("Check cpu_utilization and throttling for the service pods", "Break down traffic by client / query type",
                           "Profile hot code paths (flame graph)"),
        corrective_actions=("Scale out / raise CPU limits", "Rate-limit or block the abusive client",
                            "Optimize or cache the expensive query path"),
    ),
    FailurePattern(
        category="bad_deployment",
        name="Bad deployment / code regression",
        log_signatures=(r"Unhandled exception", r"KeyError", r"TypeError", r"NullPointerException", r"AttributeError",
                        r"500 Internal Server Error", r"Traceback"),
        metric_signals=(("error_rate", "up"),),
        keywords=("deploy", "release", "rollout", "regression", "new version", "500"),
        diagnostic_checks=("Compare error onset with deployment timestamps", "Diff the release (changed code paths, config, schema)",
                           "Check if errors are limited to new-version pods / canary"),
        corrective_actions=("Roll back to the previous version", "Add a regression test and canary analysis gate",
                            "Re-deploy the fix behind a feature flag"),
    ),
    FailurePattern(
        category="redis_timeout",
        name="Redis connection timeout / saturation",
        log_signatures=(r"redis.*timeout", r"Timeout reading from socket", r"max number of clients", r"Slow log: KEYS",
                        r"redis timeout", r"Redis .*timed out"),
        metric_signals=(("redis_latency_ms", "up"), ("redis_connected_clients", "up"), ("cpu_utilization", "up")),
        keywords=("redis", "cache", "session"),
        attribute_to_mentioned=True,
        diagnostic_checks=("Inspect redis SLOWLOG for O(N) commands (KEYS, SMEMBERS on large sets)",
                           "Check connected_clients vs maxclients and client connection churn",
                           "Verify client-side timeouts and pool sizes"),
        corrective_actions=("Stop the offending O(N) command (replace KEYS with SCAN)", "Kill idle client connections / fix client pooling",
                            "Scale Redis or split hot keyspaces"),
    ),
    FailurePattern(
        category="downstream_dependency_failure",
        name="Downstream dependency failure",
        log_signatures=(r"Circuit breaker .*OPEN", r"returned 50[234]", r"call failed: 50[234]", r"upstream (timeout|error|connect)",
                        r"dependency .* unavailable", r"failed: 503"),
        metric_signals=(("error_rate", "up"), ("circuit_breaker_open", "up")),
        keywords=("upstream", "downstream", "dependency", "502", "503", "504", "third-party", "provider"),
        diagnostic_checks=("Walk the dependency graph and check error_rate/latency of each critical dependency",
                           "Check circuit breaker state and retry storms", "Check the dependency's own logs for its failure cause"),
        corrective_actions=("Fail over or degrade gracefully (fallback path)", "Engage the owning team of the failing dependency",
                            "Tune timeouts/circuit breakers to shed load quickly"),
        intrinsic=False,
    ),
    FailurePattern(
        category="kafka_consumer_lag",
        name="Kafka consumer lag",
        log_signatures=(r"rebalanc", r"CommitFailedException", r"max\.poll\.interval", r"consumer lag", r"poll timeout"),
        metric_signals=(("kafka_consumer_lag", "up"), ("kafka_rebalances", "up")),
        keywords=("kafka", "consumer", "lag", "queue", "delayed", "backlog", "emails delayed"),
        diagnostic_checks=("Check consumer group lag per partition", "Look for rebalance loops and poll interval violations",
                           "Compare per-message processing time with max.poll.interval.ms"),
        corrective_actions=("Reduce max.poll.records or increase max.poll.interval.ms", "Scale consumers up to partition count",
                            "Roll back recent consumer configuration changes"),
    ),
    FailurePattern(
        category="network_latency_packet_loss",
        name="Network latency and packet loss",
        log_signatures=(r"connection reset by peer", r"TCP retransmission", r"packet loss", r"no route to host",
                        r"i/o timeout", r"connection .* timed out"),
        metric_signals=(("network_packet_loss_pct", "up"), ("tcp_retransmits", "up"), ("network_latency_ms", "up")),
        keywords=("network", "packet", "latency", "timeout", "zone", "connectivity"),
        diagnostic_checks=("Compare packet loss/retransmits across zones", "Check cloud provider status for the zone",
                           "Verify server-side latency of the dependency is normal (rules out the dependency itself)"),
        corrective_actions=("Shift traffic away from the affected zone", "Increase client timeouts/retries with jitter temporarily",
                            "Open a provider support case with packet-loss evidence"),
    ),
    FailurePattern(
        category="disk_exhaustion",
        name="Disk exhaustion",
        log_signatures=(r"No space left on device", r"disk quota exceeded"),
        metric_signals=(("disk_utilization", "up"),),
        keywords=("disk", "storage", "space"),
        diagnostic_checks=("Check disk utilization and largest directories",),
        corrective_actions=("Free space / expand volume", "Fix log rotation"),
    ),
    FailurePattern(
        category="certificate_expiry",
        name="TLS certificate expiry",
        log_signatures=(r"certificate has expired", r"x509: certificate"),
        metric_signals=(),
        keywords=("certificate", "tls", "ssl", "x509"),
        diagnostic_checks=("Check certificate expiry dates on endpoints",),
        corrective_actions=("Rotate the certificate", "Automate renewal"),
    ),
    FailurePattern(
        category="dns_resolution_failure",
        name="DNS resolution failure",
        log_signatures=(r"Name or service not known", r"NXDOMAIN", r"no such host"),
        metric_signals=(),
        keywords=("dns", "resolve", "hostname"),
        diagnostic_checks=("Check resolver health and recent DNS changes",),
        corrective_actions=("Revert DNS change", "Add resolver redundancy"),
    ),
)

PATTERN_BY_CATEGORY = {p.category: p for p in PATTERNS}
CATEGORIES = [p.category for p in PATTERNS]


def match_log_message(message: str) -> list[str]:
    """Return categories whose log signatures match the message."""
    return [p.category for p in PATTERNS if any(r.search(message) for r in p.log_regexes())]


def classify_text(text: str) -> tuple[str | None, float]:
    """Best-effort mapping of free text (e.g. an LLM diagnosis) to a category.

    Returns (category, score). Used by the evaluation scorer when the model did not
    return an explicit category and by the demo baseline.
    """
    t = text.lower()
    best, best_score = None, 0.0
    for p in PATTERNS:
        score = 0.0
        score += sum(1.0 for kw in p.keywords if kw in t)
        score += sum(1.5 for r in p.log_regexes() if r.search(text))
        score += sum(0.75 for m, _ in p.metric_signals if m.replace("_", " ") in t or m in t)
        if p.name.lower() in t or p.category.replace("_", " ") in t:
            score += 3.0
        if score > best_score:
            best, best_score = p.category, score
    return best, best_score
