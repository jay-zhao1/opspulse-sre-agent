"""Investigation tools.

Every tool has a typed Pydantic input schema, queries real stored data, and returns a
``ToolOutput`` (structured result + human summary + machine-readable signals). The
executor turns each successful output into an Evidence record with a unique ID.
"""
from __future__ import annotations

import math
import re
import statistics
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.patterns import PATTERN_BY_CATEGORY, match_log_message
from app.models import (
    Deployment,
    Incident,
    LogEntry,
    MetricPoint,
    Service,
    ServiceDependency,
)
from app.rag import store as kb


# --------------------------------------------------------------------------- inputs
class TimeRange(BaseModel):
    start_time: datetime
    end_time: datetime

    @model_validator(mode="after")
    def _order(self):
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        if self.end_time - self.start_time > timedelta(days=7):
            raise ValueError("time range must not exceed 7 days")
        return self


class QueryLogsInput(BaseModel):
    """Search application logs of one service within a time window."""

    service: str = Field(description="Service name, e.g. checkout-service")
    start_time: datetime = Field(description="ISO-8601 start of the window")
    end_time: datetime = Field(description="ISO-8601 end of the window")
    keyword: str | None = Field(default=None, description="Optional case-insensitive substring filter")

    @model_validator(mode="after")
    def _order(self):
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        return self


class QueryMetricsInput(BaseModel):
    """Fetch a metric time series for a service with baseline comparison and anomaly detection."""

    service: str
    metric_name: str = Field(description="e.g. error_rate, latency_p99_ms, cpu_utilization, memory_utilization")
    time_range: TimeRange


class RecentDeploymentsInput(BaseModel):
    """List deployments for a service (or '*' for all services) within a time range."""

    service: str = Field(description="Service name, or '*' for all services")
    time_range: TimeRange


class SearchRunbooksInput(BaseModel):
    """Semantic search over runbooks, service documentation and failure patterns."""

    query: str = Field(min_length=3, max_length=500)


class SearchPastIncidentsInput(BaseModel):
    """Semantic search over historical incident reports and postmortems."""

    query: str = Field(min_length=3, max_length=500)


class ServiceDependenciesInput(BaseModel):
    """Get upstream callers and downstream dependencies of a service."""

    service: str

    @field_validator("service")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()


# --------------------------------------------------------------------------- output
@dataclass
class ToolOutput:
    source_type: str
    title: str
    summary: str
    data: dict
    service: str | None = None
    signals: list[dict] = field(default_factory=list)


class ToolInputError(ValueError):
    """Arguments are syntactically valid but semantically wrong (e.g. unknown service)."""


class TransientToolError(RuntimeError):
    """Retryable failure (e.g. injected chaos, transient DB error)."""


def _known_service(db: Session, name: str) -> None:
    if not db.scalar(select(Service.id).where(Service.name == name)):
        names = db.scalars(select(Service.name).order_by(Service.name)).all()
        raise ToolInputError(f"Unknown service '{name}'. Known services: {', '.join(names)}")


_NORMALIZE = [
    (re.compile(r"\b[0-9a-f]{16,}\b"), "<hex>"),
    (re.compile(r"\b(u|c|r|ord|pay)_[a-z0-9]{6,}\b"), r"\1_<id>"),
    (re.compile(r"\d+(\.\d+)?"), "<n>"),
]


def normalize_message(msg: str) -> str:
    for rx, repl in _NORMALIZE:
        msg = rx.sub(repl, msg)
    return msg


def _service_names(db: Session) -> list[str]:
    return list(db.scalars(select(Service.name)).all())


# --------------------------------------------------------------------------- tools
def query_logs(db: Session, args: QueryLogsInput) -> ToolOutput:
    _known_service(db, args.service)
    base = select(LogEntry).where(
        LogEntry.service == args.service, LogEntry.ts >= args.start_time, LogEntry.ts <= args.end_time
    )
    if args.keyword:
        base = base.where(LogEntry.message.ilike(f"%{args.keyword}%"))
    rows = db.scalars(base.order_by(LogEntry.ts).limit(5000)).all()
    by_level = Counter(r.level for r in rows)
    groups: dict[tuple[str, str], dict] = {}
    for r in rows:
        key = (r.level, normalize_message(r.message))
        g = groups.setdefault(key, {"level": r.level, "template": key[1], "count": 0, "first_seen": r.ts,
                                    "last_seen": r.ts, "example": r.message, "example_log_id": r.id})
        g["count"] += 1
        g["last_seen"] = r.ts
    level_rank = {"ERROR": 0, "WARN": 1, "INFO": 2, "DEBUG": 3}
    top = sorted(groups.values(), key=lambda g: (level_rank.get(g["level"], 9), -g["count"]))[:8]
    services = _service_names(db)
    signals: list[dict] = []
    for g in top:
        if g["level"] not in ("ERROR", "WARN"):
            continue
        cats = match_log_message(g["example"])
        mentions = [s for s in services if s != args.service and s in g["example"]]
        signals.append({"type": "log_pattern", "level": g["level"], "count": g["count"], "template": g["template"],
                        "categories": cats, "mentions": mentions, "first_seen": g["first_seen"].isoformat()})
    samples = [{"log_id": r.id, "ts": r.ts.isoformat(), "level": r.level, "message": r.message, "host": r.host}
               for r in rows if r.level in ("ERROR", "WARN")][:8]
    first_error = next((r.ts for r in rows if r.level == "ERROR"), None)
    err, warn = by_level.get("ERROR", 0), by_level.get("WARN", 0)
    top_txt = "; ".join(f"[{g['level']}] x{g['count']} {g['example'][:110]}" for g in top if g["level"] != "INFO")[:600]
    summary = (f"{len(rows)} log lines for {args.service} ({err} ERROR, {warn} WARN)"
               + (f" matching '{args.keyword}'" if args.keyword else "")
               + (f". First ERROR at {first_error.isoformat()}" if first_error else ". No ERROR lines")
               + (f". Top patterns: {top_txt}" if top_txt else ""))
    return ToolOutput(
        source_type="logs", service=args.service,
        title=f"Logs: {args.service} ({err} errors, {warn} warnings)",
        summary=summary,
        data={"service": args.service, "window": [args.start_time.isoformat(), args.end_time.isoformat()],
              "keyword": args.keyword, "total": len(rows), "by_level": dict(by_level),
              "top_patterns": [{**g, "first_seen": g["first_seen"].isoformat(), "last_seen": g["last_seen"].isoformat()} for g in top],
              "samples": samples, "first_error_at": first_error.isoformat() if first_error else None},
        signals=signals,
    )


def _series(db: Session, service: str, metric: str, start: datetime, end: datetime) -> list[tuple[datetime, float]]:
    stmt = (select(MetricPoint.ts, MetricPoint.value)
            .where(MetricPoint.service == service, MetricPoint.metric_name == metric,
                   MetricPoint.ts >= start, MetricPoint.ts <= end)
            .order_by(MetricPoint.ts))
    return [(t, v) for t, v in db.execute(stmt).all()]


def query_metrics(db: Session, args: QueryMetricsInput) -> ToolOutput:
    _known_service(db, args.service)
    start, end = args.time_range.start_time, args.time_range.end_time
    available = sorted(db.scalars(select(MetricPoint.metric_name).where(MetricPoint.service == args.service)
                                  .distinct()).all())
    points = _series(db, args.service, args.metric_name, start, end)
    if not points:
        return ToolOutput(
            source_type="metrics", service=args.service,
            title=f"Metric {args.metric_name} not found for {args.service}",
            summary=f"No data for metric '{args.metric_name}' on {args.service} in the window. "
                    f"Available metrics: {', '.join(available)}",
            data={"service": args.service, "metric_name": args.metric_name, "found": False, "available_metrics": available},
            signals=[{"type": "metric_missing", "metric": args.metric_name, "available_metrics": available}],
        )
    span = end - start
    baseline = _series(db, args.service, args.metric_name, start - span, start)
    values = [v for _, v in points]
    b_values = [v for _, v in baseline] or values[: max(1, len(values) // 4)]
    b_mean = statistics.fmean(b_values)
    b_std = statistics.pstdev(b_values) if len(b_values) > 1 else 0.0
    b_std = max(b_std, abs(b_mean) * 0.05, 1e-6)
    peak, trough = max(values), min(values)
    z_up, z_down = (peak - b_mean) / b_std, (b_mean - trough) / b_std
    anomaly = "none"
    rel_up = (peak - b_mean) / max(abs(b_mean), 1e-6)
    if z_up >= 4 and (rel_up >= 0.5 or peak - b_mean >= 1.0):
        anomaly = "spike"
    elif z_down >= 4 and (b_mean - trough) / max(abs(b_mean), 1e-6) >= 0.5:
        anomaly = "drop"
    # least-squares slope per hour (computed before onset detection for gradual trends)
    t0 = points[0][0]
    xs = [(t - t0).total_seconds() / 3600 for t, _ in points]
    slope = 0.0
    if len(xs) > 2 and xs[-1] > 0:
        mx, my = statistics.fmean(xs), statistics.fmean(values)
        denom = sum((x - mx) ** 2 for x in xs) or 1.0
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, values)) / denom
    # Long-term baseline (median of the preceding 12h) catches slow degradations such as
    # leaks, where the immediately preceding window is already elevated.
    long_vals = [v for _, v in _series(db, args.service, args.metric_name, start - timedelta(hours=12), start - span)]
    long_median = None
    if anomaly == "none" and len(long_vals) >= 10:
        long_median = statistics.median(long_vals)
        mad = statistics.median(abs(v - long_median) for v in long_vals) * 1.4826
        mad = max(mad, abs(long_median) * 0.05, 1e-6)
        if (peak - long_median) / mad >= 4 and (peak - long_median) / max(abs(long_median), 1e-6) >= 0.3:
            anomaly = "spike"
            b_mean, b_std = long_median, mad
    if anomaly == "none" and slope > 0 and xs[-1] > 0 and slope * xs[-1] >= 0.2 * max(abs(b_mean), 1e-6) \
            and peak > b_mean + 2 * b_std:
        anomaly = "rising"  # gradual growth (e.g. leaks, lag) that a z-score on the peak can miss
    onset = None
    if anomaly in ("spike", "drop"):
        thr = 3 * b_std
        for t, v in points:
            if abs(v - b_mean) > thr and abs(v - b_mean) / max(abs(b_mean), 1e-6) >= 0.3:
                onset = t
                break
    step = max(1, math.ceil(len(points) / 60))
    sampled = [{"ts": t.isoformat(), "value": round(v, 3)} for t, v in points[::step]]
    change_pct = (statistics.fmean(values[-max(1, len(values) // 3):]) - b_mean) / max(abs(b_mean), 1e-6) * 100
    stats = {"min": round(trough, 3), "max": round(peak, 3), "avg": round(statistics.fmean(values), 3),
             "last": round(values[-1], 3), "baseline_avg": round(b_mean, 3), "baseline_std": round(b_std, 3),
             "change_pct": round(change_pct, 1), "z_score_peak": round(z_up, 1), "trend_per_hour": round(slope, 3),
             "long_term_median": round(long_median, 3) if long_median is not None else None}
    direction = "up" if anomaly in ("spike", "rising") else "down" if anomaly == "drop" else "flat"
    summary = (f"{args.metric_name} on {args.service}: avg {stats['avg']} (baseline {stats['baseline_avg']}), "
               f"peak {stats['max']}, change {stats['change_pct']}%, anomaly={anomaly}"
               + (f" starting {onset.isoformat()}" if onset else "")
               + (f", trend {stats['trend_per_hour']}/h" if abs(slope) > 0 else ""))
    return ToolOutput(
        source_type="metrics", service=args.service,
        title=f"Metric: {args.service} {args.metric_name} ({anomaly})",
        summary=summary,
        data={"service": args.service, "metric_name": args.metric_name, "found": True, "stats": stats,
              "anomaly": anomaly, "onset": onset.isoformat() if onset else None, "points": sampled,
              "available_metrics": available},
        signals=[{"type": "metric_anomaly", "metric": args.metric_name, "anomaly": anomaly, "direction": direction,
                  "z": stats["z_score_peak"], "change_pct": stats["change_pct"],
                  "onset": onset.isoformat() if onset else None, "available_metrics": available}],
    )


def get_recent_deployments(db: Session, args: RecentDeploymentsInput) -> ToolOutput:
    start, end = args.time_range.start_time, args.time_range.end_time
    stmt = select(Deployment).where(Deployment.deployed_at >= start, Deployment.deployed_at <= end)
    if args.service != "*":
        _known_service(db, args.service)
        stmt = stmt.where(Deployment.service == args.service)
    deps = db.scalars(stmt.order_by(Deployment.deployed_at.desc()).limit(50)).all()
    items = [{"deployment_id": d.id, "service": d.service, "version": d.version, "previous_version": d.previous_version,
              "deployed_at": d.deployed_at.isoformat(), "deployed_by": d.deployed_by, "status": d.status,
              "commit_sha": d.commit_sha[:10], "change_summary": d.change_summary} for d in deps]
    scope = "all services" if args.service == "*" else args.service
    summary = (f"{len(items)} deployment(s) for {scope} between {start.isoformat()} and {end.isoformat()}"
               + (": " + "; ".join(f"{i['service']} {i['version']} at {i['deployed_at']} ({i['change_summary']})" for i in items[:6])
                  if items else ""))
    return ToolOutput(
        source_type="deployments", service=None if args.service == "*" else args.service,
        title=f"Deployments: {scope} ({len(items)})", summary=summary,
        data={"service": args.service, "window": [start.isoformat(), end.isoformat()], "deployments": items},
        signals=[{"type": "deployment", "service": i["service"], "version": i["version"], "deployed_at": i["deployed_at"],
                  "change_summary": i["change_summary"]} for i in items],
    )


def _kb_output(db: Session, query: str, doc_types: list[str], source_type: str, label: str) -> ToolOutput:
    hits = kb.search(db, query, doc_types=doc_types, top_k=4)
    results = [{"chunk_id": h.chunk_id, "document_id": h.document_id, "title": h.title, "doc_type": h.doc_type,
                "service": h.service, "source_uri": h.source_uri, "section": h.heading, "score": round(h.score, 3),
                "excerpt": h.content[:700]} for h in hits]
    summary = f"{len(results)} {label} result(s) for '{query}'" + (
        ": " + "; ".join(f"{r['title']} [{r['section'] or 'intro'}] (score {r['score']})" for r in results) if results else "")
    return ToolOutput(
        source_type=source_type, title=f"{label.title()}: {query[:60]}", summary=summary,
        data={"query": query, "results": results},
        signals=[{"type": "knowledge", "title": r["title"], "doc_type": r["doc_type"], "score": r["score"],
                  "source_uri": r["source_uri"]} for r in results],
    )


def search_runbooks(db: Session, args: SearchRunbooksInput) -> ToolOutput:
    return _kb_output(db, args.query, ["runbook", "service_doc", "failure_pattern"], "runbook", "runbook")


def search_past_incidents(db: Session, args: SearchPastIncidentsInput) -> ToolOutput:
    out = _kb_output(db, args.query, ["postmortem", "incident_report"], "past_incident", "past incident")
    ids = [r.get("title", "").split(":")[0].replace("Postmortem ", "") for r in out.data["results"]]
    rows = db.scalars(select(Incident).where(Incident.id.in_(ids))).all() if ids else []
    out.data["incidents"] = [{"incident_id": i.id, "title": i.title, "service": i.service, "severity": i.severity,
                              "root_cause": i.root_cause, "resolution": i.resolution_summary,
                              "category": (i.labels or {}).get("category")} for i in rows]
    return out


def get_service_dependencies(db: Session, args: ServiceDependenciesInput) -> ToolOutput:
    _known_service(db, args.service)
    svc_rows = {s.name: s for s in db.scalars(select(Service)).all()}
    down = db.scalars(select(ServiceDependency).where(ServiceDependency.source == args.service)).all()
    up = db.scalars(select(ServiceDependency).where(ServiceDependency.target == args.service)).all()
    me = svc_rows[args.service]
    downstream = [{"service": d.target, "type": d.dep_type, "critical": d.critical, "kind": svc_rows[d.target].kind,
                   "zone": svc_rows[d.target].zone} for d in down]
    upstream = [{"service": d.source, "type": d.dep_type, "critical": d.critical} for d in up]
    summary = (f"{args.service} ({me.kind}, tier {me.tier}, zone {me.zone}) depends on: "
               + (", ".join(f"{d['service']} [{d['type']}{', critical' if d['critical'] else ''}]" for d in downstream) or "nothing")
               + ". Called by: " + (", ".join(u["service"] for u in upstream) or "nobody"))
    return ToolOutput(
        source_type="dependencies", service=args.service, title=f"Dependencies: {args.service}", summary=summary,
        data={"service": args.service, "kind": me.kind, "tier": me.tier, "zone": me.zone, "team": me.team,
              "downstream": downstream, "upstream": upstream},
        signals=[{"type": "dependency", "service": d["service"], "critical": d["critical"], "kind": d["kind"],
                  "zone": d["zone"]} for d in downstream],
    )


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    fn: Callable[[Session, BaseModel], ToolOutput]


TOOLS: dict[str, ToolSpec] = {
    t.name: t
    for t in [
        ToolSpec("query_logs", "Query application logs for a service in a time window, optionally filtered by keyword. "
                 "Returns level counts, grouped message patterns and samples.", QueryLogsInput, query_logs),
        ToolSpec("query_metrics", "Query a metric time series for a service. Returns stats, baseline comparison "
                 "(previous equal-length window), anomaly classification, onset time and available metric names.",
                 QueryMetricsInput, query_metrics),
        ToolSpec("get_recent_deployments", "List deployments for a service ('*' for all) in a time range.",
                 RecentDeploymentsInput, get_recent_deployments),
        ToolSpec("search_runbooks", "Semantic search over runbooks, service docs and failure-pattern references.",
                 SearchRunbooksInput, search_runbooks),
        ToolSpec("search_past_incidents", "Semantic search over historical incidents and postmortems.",
                 SearchPastIncidentsInput, search_past_incidents),
        ToolSpec("get_service_dependencies", "Get downstream dependencies and upstream callers of a service.",
                 ServiceDependenciesInput, get_service_dependencies),
    ]
}


def pattern_metric_names(category: str) -> list[str]:
    p = PATTERN_BY_CATEGORY.get(category)
    return [m for m, _ in p.metric_signals] if p else []


def count_services(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Service)) or 0
