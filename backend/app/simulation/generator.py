"""Deterministic telemetry generator.

Given a seed and an anchor time, produces logs, metrics and deployments for all
scenario windows (incident start -180 min .. +60 min) plus low-resolution background
telemetry for the whole week, so dashboards have continuous data.
"""
from __future__ import annotations

import math
import random
import string
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.simulation.scenarios import SCENARIOS, LogEffect, MetricEffect, Scenario
from app.simulation.topology import (
    NOISE_LOG_TEMPLATES,
    NORMAL_LOG_TEMPLATES,
    SERVICE_BY_NAME,
    SERVICE_NAMES,
    metrics_for,
)

WINDOW_BEFORE_MIN = 180
WINDOW_AFTER_MIN = 60
METRIC_STEP_MIN = 2
BACKGROUND_STEP_MIN = 10
BACKGROUND_DAYS = 7
WORDS = ["shoe", "phone", "lamp", "desk", "watch", "bag", "mug", "sofa", "cable", "tent"]
GOLDEN = {"request_rate", "error_rate", "latency_p99_ms", "cpu_utilization", "memory_utilization",
          "connections_active", "redis_latency_ms", "messages_in_rate", "kafka_consumer_lag"}


@dataclass
class GeneratedData:
    logs: list[dict] = field(default_factory=list)
    metrics: list[tuple] = field(default_factory=list)  # (ts, service, metric_name, value)
    deployments: list[dict] = field(default_factory=list)
    incidents: list[dict] = field(default_factory=list)


def scenario_start(scenario: Scenario, anchor: datetime) -> datetime:
    return (anchor - timedelta(hours=scenario.hours_ago)).replace(second=0, microsecond=0)


def _fill(template: str, rng: random.Random) -> str:
    return template.format(
        ms=rng.randint(20, 4000) if "slow" in template or "took" in template or "pause" in template else rng.randint(8, 240),
        n=rng.randint(100, 99999),
        id="".join(rng.choices(string.ascii_lowercase + string.digits, k=8)),
        small=rng.randint(1, 11),
        secs=rng.randint(45, 420),
        pct=rng.randint(88, 99),
        word=rng.choice(WORDS),
    )


def _base_value(mean: float, jitter: float, metric: str, ts: datetime, rng: random.Random) -> float:
    seasonal = 1.0
    if metric in ("request_rate", "messages_in_rate"):
        # Daily traffic curve (peak around 19:00 UTC).
        seasonal = 1.0 + 0.25 * math.sin((ts.hour + ts.minute / 60 - 13) / 24 * 2 * math.pi)
    value = mean * seasonal + rng.gauss(0, jitter)
    return max(0.0, value)


def _apply_effect(effect: MetricEffect, minute: float, base: float, rng: random.Random) -> float | None:
    if not (effect.start_min <= minute <= effect.end_min):
        return None
    span = max(1, effect.end_min - effect.start_min)
    noise = 1.0 + rng.gauss(0, 0.02)
    if effect.shape == "step" or effect.shape == "spike":
        return effect.target * noise
    if effect.shape == "ramp":
        frac = (minute - effect.start_min) / span
        return (base + (effect.target - base) * frac) * noise
    if effect.shape == "sawtooth":
        phase = ((minute - effect.start_min) % effect.period_min) / effect.period_min
        low = base + (effect.target - base) * 0.45
        return (low + (effect.target - low) * phase) * noise
    raise ValueError(effect.shape)


def _window_minutes(start: datetime, before: int, after: int, step: int):
    for m in range(-before, after + 1, step):
        yield m, start + timedelta(minutes=m)


def generate(seed: int, anchor: datetime) -> GeneratedData:
    data = GeneratedData()
    anchor = anchor.replace(second=0, microsecond=0)
    windows: list[tuple[datetime, datetime]] = []

    for idx, sc in enumerate(SCENARIOS):
        rng = random.Random(seed * 1000 + idx)
        start = scenario_start(sc, anchor)
        windows.append((start - timedelta(minutes=WINDOW_BEFORE_MIN + 60), start + timedelta(minutes=WINDOW_AFTER_MIN + 60)))

        # --- metrics --------------------------------------------------------
        for service in SERVICE_NAMES:
            for metric, (mean, jitter) in metrics_for(service).items():
                effects = [e for e in sc.metric_effects if e.service == service and e.metric == metric]
                for minute, ts in _window_minutes(start, WINDOW_BEFORE_MIN, WINDOW_AFTER_MIN, METRIC_STEP_MIN):
                    base = _base_value(mean, jitter, metric, ts, rng)
                    value = base
                    for eff in effects:
                        v = _apply_effect(eff, minute, base, rng)
                        if v is not None:
                            value = v
                    if metric.endswith("utilization") or metric.endswith("_pct") or metric == "error_rate":
                        value = min(value, 100.0)
                    data.metrics.append((ts, service, metric, round(value, 3)))

        # --- logs -----------------------------------------------------------
        for service in SERVICE_NAMES:
            templates = NORMAL_LOG_TEMPLATES.get(service, [])
            for minute, ts in _window_minutes(start, WINDOW_BEFORE_MIN, WINDOW_AFTER_MIN, 1):
                if templates and rng.random() < 0.45:
                    data.logs.append(_log(ts, service, "INFO", _fill(rng.choice(templates), rng), rng))
        for service, level, template in NOISE_LOG_TEMPLATES:
            for minute, ts in _window_minutes(start, WINDOW_BEFORE_MIN, WINDOW_AFTER_MIN, 1):
                if rng.random() < 0.04:
                    data.logs.append(_log(ts, service, level, _fill(template, rng), rng))
        for eff in sc.log_effects:
            _emit_effect_logs(data, eff, start, rng)

        # --- deployments ----------------------------------------------------
        for dep in sc.deployments:
            data.deployments.append({
                "service": dep.service, "version": dep.version, "previous_version": dep.previous_version,
                "deployed_at": start + timedelta(minutes=dep.offset_min), "deployed_by": dep.deployed_by,
                "status": dep.status, "commit_sha": _sha(rng), "change_summary": dep.summary,
            })

        # --- incident record (simulated alert) --------------------------------
        data.incidents.append({
            "scenario_key": sc.key, "title": sc.title, "description": sc.description, "service": sc.incident_service,
            "affected_services": list(sc.affected_services), "severity": sc.severity, "started_at": start,
            "detected_at": start + timedelta(minutes=3),
        })

    _background(data, seed, anchor, windows)
    data.logs.sort(key=lambda r: r["ts"])
    return data


def _emit_effect_logs(data: GeneratedData, eff: LogEffect, start: datetime, rng: random.Random) -> None:
    for minute in range(eff.start_min, eff.end_min + 1):
        expected = eff.per_min
        count = int(expected) + (1 if rng.random() < expected - int(expected) else 0)
        for _ in range(count):
            ts = start + timedelta(minutes=minute, seconds=rng.randint(0, 59))
            data.logs.append(_log(ts, eff.service, eff.level, _fill(rng.choice(eff.templates), rng), rng))


def _log(ts: datetime, service: str, level: str, message: str, rng: random.Random) -> dict:
    kind = SERVICE_BY_NAME[service]["kind"]
    host = f"{service}-{rng.choice(['7d9f', '5c2a', '9b1e'])}-{rng.randint(1, 4)}" if kind == "service" else f"{service}-0"
    return {
        "ts": ts, "service": service, "level": level, "message": message, "host": host,
        "trace_id": "".join(rng.choices("0123456789abcdef", k=16)) if kind in ("service", "gateway") else None,
        "attributes": {"zone": SERVICE_BY_NAME[service]["zone"]},
    }


def _sha(rng: random.Random) -> str:
    return "".join(rng.choices("0123456789abcdef", k=40))


def _background(data: GeneratedData, seed: int, anchor: datetime, windows: list[tuple[datetime, datetime]]) -> None:
    rng = random.Random(seed * 7919)
    begin = anchor - timedelta(days=BACKGROUND_DAYS)
    t = begin
    in_window = lambda ts: any(a <= ts <= b for a, b in windows)  # noqa: E731
    while t <= anchor:
        if not in_window(t):
            for service in SERVICE_NAMES:
                for metric, (mean, jitter) in metrics_for(service).items():
                    if metric in GOLDEN:
                        data.metrics.append((t, service, metric, round(_base_value(mean, jitter, metric, t, rng), 3)))
        t += timedelta(minutes=BACKGROUND_STEP_MIN)

    # Routine, healthy background deployments (avoiding scenario windows).
    versions: dict[str, int] = {}
    t = begin
    while t <= anchor:
        t += timedelta(hours=rng.uniform(5, 11))
        if in_window(t) or t > anchor:
            continue
        service = rng.choice([s for s in SERVICE_NAMES if SERVICE_BY_NAME[s]["kind"] == "service"])
        versions[service] = versions.get(service, 0) + 1
        data.deployments.append({
            "service": service, "version": f"build-{versions[service]:03d}", "previous_version": None,
            "deployed_at": t, "deployed_by": rng.choice(["ci-bot", "bob", "carol", "dave"]), "status": "succeeded",
            "commit_sha": _sha(rng), "change_summary": rng.choice([
                "Dependency bumps", "Logging improvements", "Feature flag cleanup", "Minor UI copy changes", "Metrics labels refactor",
            ]),
        })
