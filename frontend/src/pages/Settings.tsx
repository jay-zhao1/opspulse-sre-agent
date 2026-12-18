import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { User } from "../api/types";
import { ModeBadge, useSystemInfo } from "../components/Layout";
import { Badge, Card, ErrorBox, PageHeader, Pagination, Spinner, Tabs } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtTime } from "../lib/format";
import { useTheme } from "../lib/theme";

export default function SettingsPage() {
  const { can } = useAuth();
  const [tab, setTab] = useState("profile");
  const tabs = [{ key: "profile", label: "Profile & appearance" }, { key: "system", label: "System" },
    ...(can("admin") ? [{ key: "agent", label: "Agent settings" }, { key: "users", label: "Users" }, { key: "audit", label: "Audit log" }] : [])];
  return (
    <>
      <PageHeader title="User & System Settings" />
      <Tabs tabs={tabs} value={tab} onChange={setTab} />
      <div className="mt-4">
        {tab === "profile" && <Profile />}{tab === "system" && <SystemTab />}{tab === "agent" && <AgentSettings />}{tab === "users" && <Users />}{tab === "audit" && <Audit />}
      </div>
    </>
  );
}

function Profile() {
  const { user } = useAuth();
  const { dark, toggle } = useTheme();
  const perms = useQuery({ queryKey: ["perms"], queryFn: () => api("/api/me/permissions") });
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <Card title="Profile"><dl className="space-y-2 text-sm"><div><dt className="label">Name</dt><dd>{user?.full_name}</dd></div><div><dt className="label">Email</dt><dd>{user?.email}</dd></div><div><dt className="label">Role</dt><dd><Badge tone="blue">{user?.role}</Badge></dd></div></dl></Card>
      <Card title="Appearance"><label className="flex items-center justify-between text-sm">Dark mode<input type="checkbox" checked={dark} onChange={toggle} /></label></Card>
      <Card title="Permissions" className="md:col-span-2"><div className="flex flex-wrap gap-2">{perms.data && Object.entries(perms.data).filter(([k]) => k !== "role").map(([k, v]) => <Badge key={k} tone={v ? "green" : "neutral"}>{v ? "yes" : "no"} | {k.replace(/_/g, " ")}</Badge>)}</div></Card>
    </div>
  );
}

function SystemTab() {
  const { data } = useSystemInfo();
  const health = useQuery({ queryKey: ["health"], queryFn: () => api("/api/health") });
  if (!data) return <Spinner />;
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <Card title="Operating mode">
        <ModeBadge info={data} />
        <dl className="mt-3 space-y-1.5 text-sm">
          {[["LLM provider", data.llm_provider], ["Model", data.model], ["Pricing reference", data.pricing_model], ["Embedding model", data.embedding_model],
            ["Requested mode (AGENT_MODE)", data.requested_mode], ["Gemini key configured", data.ai_key_configured ? "yes" : "no"], ["Job queue", data.queue], ["Version", data.version]].map(([k, v]) =>
            <div key={k} className="flex justify-between gap-4"><dt className="muted">{k}</dt><dd className="mono text-xs">{v}</dd></div>)}
        </dl>
        {data.requested_mode === "ai" && !data.ai_key_configured && <div className="mt-3"><ErrorBox error={new Error("AGENT_MODE=ai but GEMINI_API_KEY is not set: running in Demo Mode.")} /></div>}
        <p className="mt-3 text-xs muted">API keys stay on the backend. Switch modes with AGENT_MODE and GEMINI_API_KEY environment variables.</p>
      </Card>
      <Card title="Health">
        {health.data && <dl className="space-y-1.5 text-sm">{Object.entries(health.data).map(([k, v]) => <div key={k} className="flex justify-between"><dt className="muted">{k}</dt><dd>{String(v)}</dd></div>)}</dl>}
        <div className="mt-3 text-xs"><a className="text-[var(--series-1)]" href="/api/docs" target="_blank" rel="noreferrer">OpenAPI / Swagger docs</a></div>
      </Card>
    </div>
  );
}

function AgentSettings() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["admin-settings"], queryFn: () => api("/api/admin/settings") });
  const [vals, setVals] = useState<Record<string, number>>({});
  useEffect(() => { if (data) setVals(data.values); }, [data]);
  const m = useMutation({ mutationFn: () => api("/api/admin/settings", { method: "PUT", body: vals }), onSuccess: () => { qc.invalidateQueries({ queryKey: ["admin-settings"] }); qc.invalidateQueries({ queryKey: ["system-info"] }); } });
  if (!data) return <Spinner />;
  return (
    <Card title="Agent guard rails (runtime)">
      <div className="grid gap-4 md:grid-cols-2">{Object.entries(data.editable).map(([k, meta]: any) => (
        <div key={k}><label className="label">{k.replace(/_/g, " ")} <span className="muted">({meta.min} - {meta.max}, default {data.defaults[k]})</span></label>
          <input className="input" type="number" step={meta.type === "float" ? 0.05 : 1} min={meta.min} max={meta.max} value={vals[k] ?? ""} onChange={(e) => setVals({ ...vals, [k]: Number(e.target.value) })} /></div>))}</div>
      <ErrorBox error={m.error} />
      <div className="mt-4 flex justify-end"><button className="btn-primary" onClick={() => m.mutate()} disabled={m.isPending}>Save</button></div>
    </Card>
  );
}

function Users() {
  const qc = useQueryClient();
  const { user: me } = useAuth();
  const { data } = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/api/admin/users") });
  const [form, setForm] = useState({ email: "", full_name: "", password: "", role: "viewer" });
  const create = useMutation({ mutationFn: () => api("/api/admin/users", { method: "POST", body: form }), onSuccess: () => { setForm({ email: "", full_name: "", password: "", role: "viewer" }); qc.invalidateQueries({ queryKey: ["users"] }); } });
  const update = useMutation({ mutationFn: ({ id, body }: { id: number; body: any }) => api(`/api/admin/users/${id}`, { method: "PATCH", body }), onSuccess: () => qc.invalidateQueries({ queryKey: ["users"] }) });
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <Card title="Users" pad={false} className="lg:col-span-2">
        <table className="table"><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Active</th></tr></thead>
          <tbody>{data?.map((u) => <tr key={u.id}><td>{u.full_name}</td><td className="text-xs">{u.email}</td>
            <td><select className="input !w-auto !py-0.5" value={u.role} disabled={u.id === me?.id} onChange={(e) => update.mutate({ id: u.id, body: { role: e.target.value } })}>{["admin", "engineer", "viewer"].map((r) => <option key={r}>{r}</option>)}</select></td>
            <td><input type="checkbox" checked={u.is_active} disabled={u.id === me?.id} onChange={(e) => update.mutate({ id: u.id, body: { is_active: e.target.checked } })} /></td></tr>)}</tbody></table>
        <div className="p-3"><ErrorBox error={update.error} /></div>
      </Card>
      <Card title="Add user">
        <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
          <input className="input" placeholder="Full name" required value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
          <input className="input" placeholder="Email" type="email" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
          <input className="input" placeholder="Password (min 8)" type="password" minLength={8} required value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
          <select className="input" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>{["viewer", "engineer", "admin"].map((r) => <option key={r}>{r}</option>)}</select>
          <ErrorBox error={create.error} /><button className="btn-primary w-full justify-center" disabled={create.isPending}>Create user</button>
        </form>
      </Card>
    </div>
  );
}

function Audit() {
  const [page, setPage] = useState(1);
  const [action, setAction] = useState("");
  const { data } = useQuery({ queryKey: ["audit", page, action], queryFn: () => api("/api/admin/audit-logs", { params: { page, action: action || undefined, page_size: 30 } }) });
  return (
    <Card pad={false} title="Audit log" actions={<input className="input !w-48 !py-1" placeholder="Filter action..." value={action} onChange={(e) => { setAction(e.target.value); setPage(1); }} />}>
      <div className="overflow-x-auto"><table className="table"><thead><tr><th>Time</th><th>User</th><th>Action</th><th>Resource</th><th>Details</th><th>IP</th></tr></thead>
        <tbody>{data?.items.map((a: any) => <tr key={a.id}><td className="whitespace-nowrap text-xs">{fmtTime(a.ts)}</td><td className="text-xs">{a.user_email ?? "-"}</td><td><Badge tone="blue">{a.action}</Badge></td><td className="mono text-xs">{a.resource_type}:{a.resource_id ?? "-"}</td><td className="mono max-w-xs truncate text-[11px] muted">{JSON.stringify(a.details)}</td><td className="text-xs muted">{a.ip_address}</td></tr>)}</tbody></table></div>
      {data && <Pagination page={page} pageSize={30} total={data.total} onPage={setPage} />}
    </Card>
  );
}
