import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, MessageSquarePlus } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import type { Incident, Investigation, Page } from "../api/types";
import { TimeSeries } from "../components/charts";
import { Badge, Card, ErrorBox, PageHeader, SeverityBadge, Spinner, StatusBadge } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtMs, fmtTime } from "../lib/format";

export default function IncidentDetail() {
  const { id } = useParams();
  const { can } = useAuth();
  const qc = useQueryClient();
  const { data: inc, isLoading, error } = useQuery({ queryKey: ["incident", id], queryFn: () => api<Incident>(`/api/incidents/${id}`) });
  const invs = useQuery({ queryKey: ["investigations", id], queryFn: () => api<Page<Investigation>>("/api/investigations", { params: { incident_id: id, page_size: 50 } }) });
  const start = inc ? new Date(inc.started_at) : null;
  const metrics = useQuery({
    enabled: !!inc,
    queryKey: ["incident-metrics", id],
    queryFn: () => api("/api/metrics", { params: { metric: "error_rate", service: inc!.affected_services.length ? inc!.affected_services : [inc!.service],
      start: new Date(start!.getTime() - 90 * 60000).toISOString(), end: new Date(start!.getTime() + 60 * 60000).toISOString() } }),
  });
  const update = useMutation({
    mutationFn: (body: any) => api(`/api/incidents/${id}`, { method: "PATCH", body }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["incident", id] }),
  });
  const [note, setNote] = useState("");
  const addNote = useMutation({
    mutationFn: () => api(`/api/incidents/${id}/notes`, { method: "POST", body: { message: note } }),
    onSuccess: () => { setNote(""); qc.invalidateQueries({ queryKey: ["incident", id] }); },
  });
  const [res, setRes] = useState<{ root_cause?: string; resolution_summary?: string }>({});
  if (isLoading) return <Spinner />;
  if (error || !inc) return <ErrorBox error={error ?? new Error("Not found")} />;
  return (
    <>
      <PageHeader title={inc.title}
        subtitle={<span className="flex flex-wrap items-center gap-2"><span className="mono">{inc.id}</span><SeverityBadge severity={inc.severity} /><StatusBadge status={inc.status} /><Badge>{inc.source}</Badge>{inc.labels?.restricted && <Badge tone="red">restricted</Badge>}</span>}
        actions={<Link className="btn-primary" to={`/workspace/${inc.id}`}><Bot size={15} />Open investigation workspace</Link>} />
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <Card title="Details">
            <p className="whitespace-pre-wrap text-sm">{inc.description || <span className="muted">No description</span>}</p>
            <dl className="mt-4 grid grid-cols-2 gap-3 text-sm md:grid-cols-4">
              <div><dt className="label">Primary service</dt><dd>{inc.service}</dd></div>
              <div><dt className="label">Started</dt><dd>{fmtTime(inc.started_at)}</dd></div>
              <div><dt className="label">Detected</dt><dd>{fmtTime(inc.detected_at)}</dd></div>
              <div><dt className="label">Resolved</dt><dd>{fmtTime(inc.resolved_at)}</dd></div>
            </dl>
            <div className="mt-3"><div className="label">Affected services</div><div className="flex flex-wrap gap-1">{inc.affected_services.map((s) => <Badge key={s} tone="blue">{s}</Badge>)}</div></div>
          </Card>
          <Card title="Error rate around incident start (%)">
            {metrics.data ? <TimeSeries data={metrics.data.points} keys={metrics.data.services} markers={[{ ts: metrics.data.points.reduce((best: any, p: any) => Math.abs(new Date(p.ts).getTime() - start!.getTime()) < Math.abs(new Date(best).getTime() - start!.getTime()) ? p.ts : best, metrics.data.points[0]?.ts), label: "incident start" }]} unit="%" /> : <Spinner />}
          </Card>
          <Card title="AI investigations" pad={false}>
            {!invs.data?.items.length ? <div className="p-4 text-sm muted">No investigations yet. Open the workspace to start one.</div> : (
              <table className="table"><thead><tr><th>Started</th><th>Mode</th><th>Status</th><th>Root cause</th><th>Tools</th><th>Latency</th></tr></thead>
                <tbody>{invs.data.items.map((i) => (
                  <tr key={i.id}><td className="text-xs"><Link className="text-[var(--series-1)]" to={`/workspace/${inc.id}?inv=${i.id}`}>{fmtTime(i.created_at)}</Link></td>
                    <td><Badge tone={i.mode === "agent" ? "violet" : "neutral"}>{i.mode}</Badge></td><td><StatusBadge status={i.status} /></td>
                    <td className="max-w-xs truncate text-xs">{i.report?.probable_root_cause.title ?? "-"}</td><td className="text-xs">{i.tool_calls_used}/{i.tool_budget}</td><td className="text-xs">{fmtMs(i.latency_ms)}</td></tr>))}</tbody></table>
            )}
          </Card>
          <Card title="Resolution">
            <div className="grid gap-3">
              <div><label className="label">Root cause</label><textarea className="input" rows={2} defaultValue={inc.root_cause ?? ""} onChange={(e) => setRes({ ...res, root_cause: e.target.value })} disabled={!can("engineer")} /></div>
              <div><label className="label">Resolution summary</label><textarea className="input" rows={2} defaultValue={inc.resolution_summary ?? ""} onChange={(e) => setRes({ ...res, resolution_summary: e.target.value })} disabled={!can("engineer")} /></div>
              {can("engineer") && <div className="flex justify-end"><button className="btn-primary" onClick={() => update.mutate(res)} disabled={update.isPending}>Save resolution</button></div>}
            </div>
          </Card>
        </div>
        <div className="space-y-4">
          {can("engineer") && <Card title="Update">
            <div className="grid grid-cols-2 gap-3">
              <div><label className="label">Status</label><select className="input" value={inc.status} onChange={(e) => update.mutate({ status: e.target.value })}>{["open", "investigating", "mitigated", "resolved", "closed"].map((s) => <option key={s}>{s}</option>)}</select></div>
              <div><label className="label">Severity</label><select className="input" value={inc.severity} onChange={(e) => update.mutate({ severity: e.target.value })}>{["P1", "P2", "P3", "P4"].map((s) => <option key={s}>{s}</option>)}</select></div>
            </div>
            <ErrorBox error={update.error} />
          </Card>}
          <Card title="Timeline & history">
            <ol className="relative space-y-3 border-l border-[var(--border)] pl-4">
              {inc.events?.map((e) => (
                <li key={e.id} className="text-sm">
                  <span className="absolute -left-1.5 mt-1.5 h-3 w-3 rounded-full border-2 border-[var(--surface-1)] bg-[var(--series-1)]" />
                  <div className="text-xs muted">{fmtTime(e.ts)} | {e.actor} | {e.event_type}</div>
                  <div>{e.message}</div>
                  {e.data?.investigation_id && <Link className="text-xs text-[var(--series-1)]" to={`/workspace/${inc.id}?inv=${e.data.investigation_id}`}>View investigation</Link>}
                </li>))}
            </ol>
            {can("engineer") && <form className="mt-4 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (note.trim()) addNote.mutate(); }}>
              <input className="input" placeholder="Add a note..." value={note} onChange={(e) => setNote(e.target.value)} />
              <button className="btn-secondary" aria-label="Add note"><MessageSquarePlus size={15} /></button></form>}
          </Card>
        </div>
      </div>
    </>
  );
}
