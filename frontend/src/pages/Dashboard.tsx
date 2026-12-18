import { useQuery } from "@tanstack/react-query";
import { Bot, Clock, Siren, Target } from "lucide-react";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api/client";
import { TimeSeries } from "../components/charts";
import { Card, PageHeader, SeverityBadge, Spinner, Stat, StatusBadge } from "../components/ui";
import { fmtMs, fmtTime } from "../lib/format";

const SEV_COLORS: Record<string, string> = { P1: "var(--series-8)", P2: "var(--series-2)", P3: "var(--series-4)", P4: "var(--series-1)" };

export default function Dashboard() {
  const { data, isLoading } = useQuery({ queryKey: ["dashboard"], queryFn: () => api("/api/dashboard/summary"), refetchInterval: 15000 });
  const graph = useQuery({ queryKey: ["graph"], queryFn: () => api("/api/services/graph") });
  if (isLoading || !data) return <Spinner />;
  const inc = data.incidents, inv = data.investigations;
  const unhealthy = (graph.data?.nodes ?? []).filter((n: any) => n.health !== "healthy");
  return (
    <>
      <PageHeader title="Operations Dashboard" subtitle={`Telemetry as of ${fmtTime(data.as_of)} (simulated platform "ShopFast")`} />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Open incidents" value={inc.open_total} icon={<Siren size={14} />} hint={Object.entries(inc.open_by_severity).map(([k, v]) => `${k}: ${v}`).join(" | ") || "none"} />
        <Stat label="MTTR (resolved)" value={inc.mttr_minutes ? `${inc.mttr_minutes} min` : "-"} icon={<Clock size={14} />} hint="Mean time from start to resolution" />
        <Stat label="AI investigations" value={inv.total} icon={<Bot size={14} />} hint={`${inv.completed} completed, ${inv.running} running`} />
        <Stat label="Avg investigation" value={fmtMs(inv.avg_latency_ms)} icon={<Target size={14} />} hint={inv.avg_tool_calls ? `${inv.avg_tool_calls} tool calls avg, ${inv.high_confidence} high-confidence` : "No completed agent runs yet"} />
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card title="Edge error rate (api-gateway, %)" className="lg:col-span-2">
          <TimeSeries data={data.gateway_series} keys={["error_rate"]} height={200} unit="%" />
        </Card>
        <Card title="Incidents per day (by severity)">
          <ResponsiveContainer width="100%" height={200}>
            <BarChart data={data.incident_trend} margin={{ top: 8, right: 8, left: -20, bottom: 0 }}>
              <CartesianGrid stroke="var(--grid)" vertical={false} />
              <XAxis dataKey="date" tickFormatter={(d) => d.slice(5)} stroke="var(--text-secondary)" fontSize={11} tickLine={false} />
              <YAxis allowDecimals={false} stroke="var(--text-secondary)" fontSize={11} tickLine={false} />
              <Tooltip contentStyle={{ background: "var(--surface-1)", border: "1px solid var(--border)", fontSize: 12 }} cursor={{ fill: "var(--surface-2)" }} />
              <Legend wrapperStyle={{ fontSize: 11 }} />
              {["P1", "P2", "P3", "P4"].map((s, i) => <Bar key={s} dataKey={s} stackId="a" fill={SEV_COLORS[s]} stroke="var(--surface-1)" strokeWidth={1} radius={i === 3 ? [4, 4, 0, 0] : 0} />)}
            </BarChart>
          </ResponsiveContainer>
        </Card>
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card title="Recent incidents" className="lg:col-span-2" pad={false} actions={<Link to="/incidents" className="text-xs text-[var(--series-1)]">View all</Link>}>
          <table className="table">
            <thead><tr><th>ID</th><th>Title</th><th>Severity</th><th>Status</th><th>Started</th></tr></thead>
            <tbody>{data.recent_incidents.map((i: any) => (
              <tr key={i.id}>
                <td className="mono text-xs"><Link className="text-[var(--series-1)]" to={`/incidents/${i.id}`}>{i.id}</Link></td>
                <td><div className="font-medium">{i.title}</div><div className="text-xs muted">{i.service}</div></td>
                <td><SeverityBadge severity={i.severity} /></td><td><StatusBadge status={i.status} /></td>
                <td className="text-xs muted">{fmtTime(i.started_at)}</td>
              </tr>))}</tbody>
          </table>
        </Card>
        <Card title="Service health (last 30 min of data)" actions={<Link to="/services" className="text-xs text-[var(--series-1)]">Map</Link>}>
          {unhealthy.length === 0 ? <div className="text-sm muted">All {graph.data?.nodes.length ?? 0} services healthy.</div> : (
            <ul className="space-y-2">{unhealthy.map((n: any) => (
              <li key={n.id} className="flex items-center justify-between text-sm"><span>{n.id}</span><StatusBadge status={n.health === "critical" ? "failed" : "mitigated"} /></li>))}</ul>
          )}
          <div className="mt-3 text-xs muted">{(graph.data?.nodes ?? []).filter((n: any) => n.open_incidents.length).length} services have open incidents.</div>
        </Card>
      </div>
    </>
  );
}
