import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { Badge, Card, PageHeader, Spinner, StatusBadge } from "../components/ui";
import { fmtTime } from "../lib/format";

const HEALTH = { healthy: "var(--good)", degraded: "var(--warning)", critical: "var(--critical)" } as Record<string, string>;
const W = 150, H = 44, GX = 190, GY = 62;

function layout(nodes: any[], edges: any[]) {
  const incoming = new Map<string, number>();
  edges.forEach((e) => incoming.set(e.target, (incoming.get(e.target) ?? 0) + 1));
  const depth = new Map<string, number>();
  const roots = nodes.filter((n) => !incoming.get(n.id)).map((n) => n.id);
  const visit = (id: string, d: number, seen: Set<string>) => {
    if (seen.has(id)) return;
    if ((depth.get(id) ?? -1) < d) depth.set(id, d);
    edges.filter((e) => e.source === id).forEach((e) => visit(e.target, d + 1, new Set([...seen, id])));
  };
  roots.forEach((r) => visit(r, r === "api-gateway" ? 0 : 1, new Set()));
  const cols = new Map<number, string[]>();
  nodes.forEach((n) => { const d = depth.get(n.id) ?? 0; cols.set(d, [...(cols.get(d) ?? []), n.id]); });
  const pos = new Map<string, { x: number; y: number }>();
  const maxRows = Math.max(...[...cols.values()].map((c) => c.length));
  [...cols.entries()].forEach(([d, ids]) => {
    ids.sort();
    const offset = ((maxRows - ids.length) * GY) / 2;
    ids.forEach((id, i) => pos.set(id, { x: 20 + d * GX, y: 20 + offset + i * GY }));
  });
  return { pos, width: 40 + (Math.max(...cols.keys()) + 1) * GX, height: 40 + maxRows * GY };
}

export default function Services() {
  const { data, isLoading } = useQuery({ queryKey: ["graph"], queryFn: () => api("/api/services/graph"), refetchInterval: 30000 });
  const [sel, setSel] = useState<string | null>(null);
  const geo = useMemo(() => (data ? layout(data.nodes, data.edges) : null), [data]);
  if (isLoading || !data || !geo) return <Spinner />;
  const node = data.nodes.find((n: any) => n.id === sel);
  const related = new Set(sel ? data.edges.filter((e: any) => e.source === sel || e.target === sel).flatMap((e: any) => [e.source, e.target]) : []);
  return (
    <>
      <PageHeader title="Service Dependency Map" subtitle={`Health from the last 30 minutes of telemetry (as of ${fmtTime(data.as_of)}). Click a service for details.`} />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_300px]">
        <Card pad={false}>
          <div className="flex flex-wrap gap-3 border-b border-[var(--border)] px-4 py-2 text-xs">
            {Object.entries(HEALTH).map(([k, c]) => <span key={k} className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full" style={{ background: c }} />{k}</span>)}
            <span className="flex items-center gap-1.5"><span className="h-0.5 w-5 bg-[var(--text-secondary)]" />critical dependency</span>
            <span className="flex items-center gap-1.5"><span className="h-0.5 w-5 border-t border-dashed border-[var(--text-secondary)]" />optional</span>
          </div>
          <div className="overflow-auto p-2">
            <svg width={geo.width} height={geo.height} role="img" aria-label="Service dependency graph">
              <defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="var(--text-secondary)" /></marker></defs>
              {data.edges.map((e: any) => {
                const a = geo.pos.get(e.source)!, b = geo.pos.get(e.target)!;
                const x1 = a.x + W, y1 = a.y + H / 2, x2 = b.x, y2 = b.y + H / 2;
                const dim = sel && !(e.source === sel || e.target === sel);
                return <path key={e.source + e.target} d={`M${x1},${y1} C${x1 + 40},${y1} ${x2 - 40},${y2} ${x2},${y2}`} fill="none" stroke="var(--text-secondary)"
                  strokeOpacity={dim ? 0.12 : 0.6} strokeWidth={sel && !dim ? 2 : 1.2} strokeDasharray={e.critical ? undefined : "4 3"} markerEnd="url(#arrow)" />;
              })}
              {data.nodes.map((n: any) => {
                const p = geo.pos.get(n.id)!;
                const dim = sel && sel !== n.id && !related.has(n.id);
                return (
                  <g key={n.id} transform={`translate(${p.x},${p.y})`} onClick={() => setSel(n.id === sel ? null : n.id)} className="cursor-pointer" opacity={dim ? 0.35 : 1}>
                    <rect width={W} height={H} rx={8} fill="var(--surface-1)" stroke={sel === n.id ? "var(--series-1)" : "var(--border)"} strokeWidth={sel === n.id ? 2 : 1} />
                    <rect width={4} height={H - 12} x={6} y={6} rx={2} fill={HEALTH[n.health]} />
                    <text x={16} y={19} fontSize={12} fontWeight={600} fill="var(--text-primary)">{n.id}</text>
                    <text x={16} y={34} fontSize={10} fill="var(--text-secondary)">{n.kind} | {n.zone}{n.open_incidents.length ? ` | ${n.open_incidents.length} inc` : ""}</text>
                    {n.open_incidents.length > 0 && <circle cx={W - 8} cy={8} r={4} fill="var(--critical)" />}
                  </g>);
              })}
            </svg>
          </div>
        </Card>
        <Card title={node ? node.id : "Service details"}>
          {!node ? <p className="text-sm muted">Select a service on the map.</p> : (
            <div className="space-y-3 text-sm">
              <div className="flex items-center gap-2"><StatusBadge status={node.health === "healthy" ? "success" : node.health === "degraded" ? "mitigated" : "failed"} /><span className="capitalize">{node.health}</span></div>
              <div className="flex flex-wrap gap-1"><Badge>{node.kind}</Badge><Badge>tier {node.tier}</Badge><Badge>{node.team}</Badge><Badge>{node.zone}</Badge></div>
              <div><div className="label">Recent metrics (30 min avg)</div>
                {Object.entries(node.metrics).map(([k, v]) => <div key={k} className="flex justify-between text-xs"><span className="muted">{k}</span><span className="tabular-nums">{String(v)}</span></div>)}</div>
              <div><div className="label">Depends on</div><div className="flex flex-wrap gap-1">{data.edges.filter((e: any) => e.source === node.id).map((e: any) => <button key={e.target} onClick={() => setSel(e.target)}><Badge tone="blue">{e.target}</Badge></button>)}</div></div>
              <div><div className="label">Called by</div><div className="flex flex-wrap gap-1">{data.edges.filter((e: any) => e.target === node.id).map((e: any) => <button key={e.source} onClick={() => setSel(e.source)}><Badge>{e.source}</Badge></button>)}</div></div>
              {node.open_incidents.length > 0 && <div><div className="label">Open incidents</div>{node.open_incidents.map((i: string) => <Link key={i} className={clsx("mono mr-2 text-xs text-[var(--series-1)]")} to={`/incidents/${i}`}>{i}</Link>)}</div>}
              <div className="flex gap-2 pt-1"><Link className="btn-secondary !text-xs" to={`/logs?service=${node.id}`}>Logs</Link><Link className="btn-secondary !text-xs" to="/metrics">Metrics</Link></div>
            </div>)}
        </Card>
      </div>
    </>
  );
}
