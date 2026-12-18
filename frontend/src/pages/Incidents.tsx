import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Search, Zap } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { Incident, Page } from "../api/types";
import { Badge, Card, ErrorBox, Modal, PageHeader, Pagination, SeverityBadge, Spinner, StatusBadge } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtTime } from "../lib/format";

const STATUSES = ["open", "investigating", "mitigated", "resolved", "closed"];

export default function Incidents() {
  const { can } = useAuth();
  const [f, setF] = useState({ q: "", status: "", severity: "", service: "", source: "", page: 1 });
  const [creating, setCreating] = useState(false);
  const [simulating, setSimulating] = useState(false);
  const services = useQuery({ queryKey: ["services"], queryFn: () => api<any[]>("/api/services") });
  const { data, isLoading } = useQuery({
    queryKey: ["incidents", f],
    queryFn: () => api<Page<Incident>>("/api/incidents", { params: { ...f, page_size: 15 } }),
  });
  const set = (k: string, v: string) => setF((s) => ({ ...s, [k]: v, page: 1 }));
  return (
    <>
      <PageHeader title="Incident Management" subtitle="Track, filter and investigate production incidents"
        actions={can("engineer") && <>
          <button className="btn-secondary" onClick={() => setSimulating(true)}><Zap size={15} />Simulate alert</button>
          <button className="btn-primary" onClick={() => setCreating(true)}><Plus size={15} />New incident</button>
        </>} />
      <Card pad={false}>
        <div className="flex flex-wrap gap-2 border-b border-[var(--border)] p-3">
          <div className="relative min-w-52 flex-1"><Search size={14} className="absolute left-2.5 top-2.5 muted" />
            <input className="input !pl-8" placeholder="Search title, description, ID..." value={f.q} onChange={(e) => set("q", e.target.value)} aria-label="Search incidents" /></div>
          <select className="input !w-auto" value={f.status} onChange={(e) => set("status", e.target.value)} aria-label="Status"><option value="">All statuses</option>{STATUSES.map((s) => <option key={s}>{s}</option>)}</select>
          <select className="input !w-auto" value={f.severity} onChange={(e) => set("severity", e.target.value)} aria-label="Severity"><option value="">All severities</option>{["P1", "P2", "P3", "P4"].map((s) => <option key={s}>{s}</option>)}</select>
          <select className="input !w-auto" value={f.service} onChange={(e) => set("service", e.target.value)} aria-label="Service"><option value="">All services</option>{services.data?.map((s) => <option key={s.name}>{s.name}</option>)}</select>
          <select className="input !w-auto" value={f.source} onChange={(e) => set("source", e.target.value)} aria-label="Source"><option value="">All sources</option>{["manual", "alert", "historical"].map((s) => <option key={s}>{s}</option>)}</select>
        </div>
        {isLoading ? <Spinner /> : (
          <div className="overflow-x-auto"><table className="table">
            <thead><tr><th>ID</th><th>Incident</th><th>Severity</th><th>Status</th><th>Source</th><th>Started</th><th>AI investigation</th></tr></thead>
            <tbody>{data?.items.map((i) => (
              <tr key={i.id}>
                <td className="mono text-xs"><Link className="text-[var(--series-1)]" to={`/incidents/${i.id}`}>{i.id}</Link></td>
                <td className="max-w-md"><Link to={`/incidents/${i.id}`} className="font-medium hover:underline">{i.title}</Link>
                  <div className="text-xs muted">{i.service}{i.affected_services.length > 1 && ` +${i.affected_services.length - 1}`} {i.labels?.restricted && <Badge tone="red">restricted</Badge>}</div></td>
                <td><SeverityBadge severity={i.severity} /></td><td><StatusBadge status={i.status} /></td>
                <td><Badge>{i.source}</Badge></td><td className="whitespace-nowrap text-xs muted">{fmtTime(i.started_at)}</td>
                <td className="text-xs">{i.latest_investigation ? <Link to={`/workspace/${i.id}?inv=${i.latest_investigation.id}`} className="hover:underline">
                  <StatusBadge status={i.latest_investigation.status} />{i.latest_investigation.root_cause && <div className="max-w-56 truncate muted">{i.latest_investigation.root_cause}</div>}</Link> : <span className="muted">-</span>}</td>
              </tr>))}</tbody>
          </table></div>
        )}
        {data && <Pagination page={f.page} pageSize={15} total={data.total} onPage={(p) => setF((s) => ({ ...s, page: p }))} />}
      </Card>
      <CreateIncident open={creating} onClose={() => setCreating(false)} services={services.data ?? []} />
      <SimulateAlert open={simulating} onClose={() => setSimulating(false)} />
    </>
  );
}

function CreateIncident({ open, onClose, services }: { open: boolean; onClose: () => void; services: any[] }) {
  const nav = useNavigate();
  const qc = useQueryClient();
  const [form, setForm] = useState({ title: "", description: "", service: "checkout-service", severity: "P2", affected: [] as string[], restricted: false, started_at: "" });
  const m = useMutation({
    mutationFn: () => api<Incident>("/api/incidents", { method: "POST", body: {
      title: form.title, description: form.description, service: form.service, severity: form.severity,
      affected_services: [form.service, ...form.affected.filter((a) => a !== form.service)], restricted: form.restricted,
      started_at: form.started_at ? new Date(form.started_at).toISOString() : undefined } }),
    onSuccess: (inc) => { qc.invalidateQueries({ queryKey: ["incidents"] }); onClose(); nav(`/incidents/${inc.id}`); },
  });
  return (
    <Modal open={open} onClose={onClose} title="Create incident">
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); m.mutate(); }}>
        <div><label className="label">Title</label><input className="input" required minLength={3} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></div>
        <div><label className="label">Description (symptoms)</label><textarea className="input" rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></div>
        <div className="grid grid-cols-2 gap-3">
          <div><label className="label">Affected service</label><select className="input" value={form.service} onChange={(e) => setForm({ ...form, service: e.target.value })}>{services.map((s) => <option key={s.name}>{s.name}</option>)}</select></div>
          <div><label className="label">Severity</label><select className="input" value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}>{["P1", "P2", "P3", "P4"].map((s) => <option key={s}>{s}</option>)}</select></div>
        </div>
        <div><label className="label">Other affected services</label>
          <select multiple className="input h-24" value={form.affected} onChange={(e) => setForm({ ...form, affected: Array.from(e.target.selectedOptions).map((o) => o.value) })}>{services.map((s) => <option key={s.name}>{s.name}</option>)}</select></div>
        <div><label className="label">Start time (optional; defaults to now). Pick a time inside seeded telemetry for meaningful investigations.</label>
          <input type="datetime-local" className="input" value={form.started_at} onChange={(e) => setForm({ ...form, started_at: e.target.value })} /></div>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form.restricted} onChange={(e) => setForm({ ...form, restricted: e.target.checked })} />Restricted (visible only to admins and me)</label>
        <ErrorBox error={m.error} />
        <div className="flex justify-end gap-2"><button type="button" className="btn-secondary" onClick={onClose}>Cancel</button><button className="btn-primary" disabled={m.isPending}>Create</button></div>
      </form>
    </Modal>
  );
}

function SimulateAlert({ open, onClose }: { open: boolean; onClose: () => void }) {
  const nav = useNavigate();
  const qc = useQueryClient();
  const scenarios = useQuery({ queryKey: ["eval-scenarios"], queryFn: () => api<any[]>("/api/evaluation/scenarios"), enabled: open });
  const m = useMutation({
    mutationFn: (key: string) => api<{ incident_id: string }>("/api/simulation/alerts", { method: "POST", body: { scenario_key: key } }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["incidents"] }); onClose(); nav(`/incidents/${r.incident_id}`); },
  });
  return (
    <Modal open={open} onClose={onClose} title="Fire a simulated monitoring alert">
      <p className="mb-3 text-sm muted">Creates an incident from a fault scenario, as Alertmanager would. Only the symptoms are included; the root cause must be found by investigating telemetry.</p>
      <div className="space-y-2">{scenarios.data?.map((s) => (
        <button key={s.key} className="card flex w-full items-center justify-between gap-2 p-3 text-left hover:bg-[var(--surface-2)]" onClick={() => m.mutate(s.key)} disabled={m.isPending}>
          <div><div className="text-sm font-medium">{s.title}</div><div className="text-xs muted">{s.incident_service}</div></div><SeverityBadge severity={s.severity} />
        </button>))}</div>
      <ErrorBox error={m.error} />
    </Modal>
  );
}
