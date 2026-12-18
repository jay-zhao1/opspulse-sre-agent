from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db, incident_visibility_filter
from app.models import (
    Deployment,
    Incident,
    Investigation,
    LogEntry,
    MetricPoint,
    Service,
    ServiceDependency,
    User,
)

router = APIRouter(prefix="/api", tags=["telemetry"], dependencies=[Depends(get_current_user)])


def _data_now(db: Session) -> datetime:
    """Latest telemetry timestamp (simulated data is anchored at seed time)."""
    return db.scalar(select(func.max(MetricPoint.ts))) or datetime.now(timezone.utc)


@router.get("/services")
def list_services(db: Session = Depends(get_db)):
    return [{"name": s.name, "kind": s.kind, "tier": s.tier, "team": s.team, "zone": s.zone, "language": s.language,
             "description": s.description} for s in db.scalars(select(Service).order_by(Service.tier, Service.name)).all()]


@router.get("/services/graph", summary="Service dependency graph with current health")
def service_graph(at: datetime | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    now = at or _data_now(db)
    window_start = now - timedelta(minutes=30)
    rows = db.execute(
        select(MetricPoint.service, MetricPoint.metric_name, func.avg(MetricPoint.value))
        .where(MetricPoint.ts.between(window_start, now),
               MetricPoint.metric_name.in_(["error_rate", "latency_p99_ms", "cpu_utilization", "redis_latency_ms"]))
        .group_by(MetricPoint.service, MetricPoint.metric_name)
    ).all()
    stats: dict[str, dict] = defaultdict(dict)
    for svc, m, v in rows:
        stats[svc][m] = round(float(v), 2)
    open_inc = db.scalars(select(Incident).where(Incident.status.in_(["open", "investigating", "mitigated"]),
                                                 Incident.source != "evaluation", incident_visibility_filter(user))).all()
    incident_services: dict[str, list[str]] = defaultdict(list)
    for i in open_inc:
        for s in {i.service, *i.affected_services}:
            incident_services[s].append(i.id)
    nodes = []
    for s in db.scalars(select(Service)).all():
        st = stats.get(s.name, {})
        err = st.get("error_rate", 0)
        health = "critical" if err >= 10 else "degraded" if err >= 2 or st.get("cpu_utilization", 0) > 90 else "healthy"
        nodes.append({"id": s.name, "kind": s.kind, "tier": s.tier, "team": s.team, "zone": s.zone, "health": health,
                      "metrics": st, "open_incidents": incident_services.get(s.name, [])})
    edges = [{"source": d.source, "target": d.target, "type": d.dep_type, "critical": d.critical}
             for d in db.scalars(select(ServiceDependency)).all()]
    return {"as_of": now.isoformat(), "nodes": nodes, "edges": edges}


@router.get("/logs", summary="Search logs")
def search_logs(
    service: list[str] | None = Query(default=None),
    level: list[str] | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    start: datetime | None = None,
    end: datetime | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    end = end or _data_now(db) + timedelta(minutes=5)
    start = start or end - timedelta(hours=24)
    if end <= start:
        raise HTTPException(422, "end must be after start")
    stmt = select(LogEntry).where(LogEntry.ts.between(start, end))
    if service:
        stmt = stmt.where(LogEntry.service.in_(service))
    if level:
        stmt = stmt.where(LogEntry.level.in_(level))
    if q:
        stmt = stmt.where(LogEntry.message.ilike(f"%{q}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    hist_stmt = (select(func.date_trunc("hour", LogEntry.ts).label("bucket"), LogEntry.level, func.count())
                 .where(LogEntry.id.in_(select(stmt.subquery().c.id))).group_by("bucket", LogEntry.level).order_by("bucket"))
    hist: dict[str, dict] = {}
    for bucket, lvl, cnt in db.execute(hist_stmt).all():
        hist.setdefault(bucket.isoformat(), {"bucket": bucket.isoformat(), "INFO": 0, "WARN": 0, "ERROR": 0})[lvl] = cnt
    rows = db.scalars(stmt.order_by(LogEntry.ts.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": [{"id": r.id, "ts": r.ts.isoformat(), "service": r.service, "level": r.level, "message": r.message,
                       "host": r.host, "trace_id": r.trace_id, "attributes": r.attributes} for r in rows],
            "total": total or 0, "page": page, "page_size": page_size, "histogram": list(hist.values()),
            "window": {"start": start.isoformat(), "end": end.isoformat()}}


@router.get("/metrics/catalog", summary="Metric names available per service")
def metric_catalog(db: Session = Depends(get_db)):
    rows = db.execute(select(MetricPoint.service, MetricPoint.metric_name).distinct()).all()
    out: dict[str, list[str]] = defaultdict(list)
    for s, m in rows:
        out[s].append(m)
    return {s: sorted(v) for s, v in sorted(out.items())}


@router.get("/metrics", summary="Metric time series (one or more services)")
def metric_series(
    metric: str,
    service: list[str] = Query(...),
    start: datetime | None = None,
    end: datetime | None = None,
    db: Session = Depends(get_db),
):
    end = end or _data_now(db)
    start = start or end - timedelta(hours=6)
    span_h = (end - start).total_seconds() / 3600
    bucket_min = 2 if span_h <= 6 else 10 if span_h <= 48 else 30
    bucket = func.to_timestamp(func.floor(func.extract("epoch", MetricPoint.ts) / (bucket_min * 60)) * bucket_min * 60)
    rows = db.execute(
        select(bucket.label("b"), MetricPoint.service, func.avg(MetricPoint.value))
        .where(MetricPoint.metric_name == metric, MetricPoint.service.in_(service), MetricPoint.ts.between(start, end))
        .group_by("b", MetricPoint.service).order_by("b")
    ).all()
    series: dict[str, dict] = {}
    for b, svc, v in rows:
        series.setdefault(b.isoformat(), {"ts": b.isoformat()})[svc] = round(float(v), 3)
    return {"metric": metric, "services": service, "bucket_minutes": bucket_min, "points": list(series.values()),
            "window": {"start": start.isoformat(), "end": end.isoformat()}}


@router.get("/deployments")
def list_deployments(
    service: str | None = None,
    status: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    stmt = select(Deployment)
    if service:
        stmt = stmt.where(Deployment.service == service)
    if status:
        stmt = stmt.where(Deployment.status == status)
    if start:
        stmt = stmt.where(Deployment.deployed_at >= start)
    if end:
        stmt = stmt.where(Deployment.deployed_at <= end)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Deployment.deployed_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": [{"id": d.id, "service": d.service, "version": d.version, "previous_version": d.previous_version,
                       "deployed_at": d.deployed_at.isoformat(), "deployed_by": d.deployed_by, "status": d.status,
                       "commit_sha": d.commit_sha, "change_summary": d.change_summary, "environment": d.environment}
                      for d in rows], "total": total or 0, "page": page, "page_size": page_size}


@router.get("/dashboard/summary", summary="Operations dashboard aggregates")
def dashboard(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    vis = and_(incident_visibility_filter(user), Incident.source.in_(["manual", "alert"]))
    by_status = dict(db.execute(select(Incident.status, func.count()).where(vis).group_by(Incident.status)).all())
    open_by_sev = dict(db.execute(select(Incident.severity, func.count()).where(
        vis, Incident.status.in_(["open", "investigating", "mitigated"])).group_by(Incident.severity)).all())
    resolved = db.scalars(select(Incident).where(vis, Incident.resolved_at.is_not(None))).all()
    mttr = (sum((i.resolved_at - i.started_at).total_seconds() for i in resolved) / len(resolved) / 60) if resolved else None
    invs = db.scalars(select(Investigation).where(Investigation.evaluation_run_id.is_(None))).all()
    done = [i for i in invs if i.status == "completed" and i.mode == "agent"]
    now = _data_now(db)
    day0 = now - timedelta(days=7)
    trend: dict[str, dict] = {}
    for d in range(8):
        k = (day0 + timedelta(days=d)).date().isoformat()
        trend[k] = {"date": k, "P1": 0, "P2": 0, "P3": 0, "P4": 0}
    for inc in db.scalars(select(Incident).where(vis, Incident.started_at >= day0)).all():
        k = inc.started_at.date().isoformat()
        if k in trend:
            trend[k][inc.severity] += 1
    bucket = func.to_timestamp(func.floor(func.extract("epoch", MetricPoint.ts) / 1800) * 1800)
    golden = db.execute(
        select(bucket.label("b"), MetricPoint.metric_name, func.avg(MetricPoint.value))
        .where(MetricPoint.service == "api-gateway", MetricPoint.metric_name.in_(["error_rate", "latency_p99_ms", "request_rate"]),
               MetricPoint.ts >= now - timedelta(hours=48))
        .group_by("b", MetricPoint.metric_name).order_by("b")
    ).all()
    gseries: dict[str, dict] = {}
    for b, m, v in golden:
        gseries.setdefault(b.isoformat(), {"ts": b.isoformat()})[m] = round(float(v), 2)
    recent = db.scalars(select(Incident).where(vis).order_by(Incident.started_at.desc()).limit(6)).all()
    return {
        "as_of": now.isoformat(),
        "incidents": {"by_status": by_status, "open_by_severity": open_by_sev,
                      "open_total": sum(open_by_sev.values()), "mttr_minutes": round(mttr, 1) if mttr else None},
        "investigations": {
            "total": len(invs), "running": len([i for i in invs if i.status in ("queued", "running")]),
            "completed": len(done),
            "avg_latency_ms": round(sum(i.latency_ms or 0 for i in done) / len(done)) if done else None,
            "avg_tool_calls": round(sum(i.tool_calls_used for i in done) / len(done), 1) if done else None,
            "high_confidence": len([i for i in done if (i.report or {}).get("confidence_level") == "high"]),
        },
        "incident_trend": list(trend.values()),
        "gateway_series": list(gseries.values()),
        "recent_incidents": [{"id": i.id, "title": i.title, "severity": i.severity, "status": i.status,
                              "service": i.service, "started_at": i.started_at.isoformat()} for i in recent],
    }
