import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api/client";
import type { Investigation, Page } from "../api/types";
import { Badge, Card, Collapsible, Empty, JsonView, PageHeader, Spinner, Stat, StatusBadge } from "../components/ui";
import { fmtMs, fmtNum, fmtTime, fmtTimeSec, fmtUsd } from "../lib/format";

const TYPE_COLOR: Record<string, string> = { plan: "var(--series-7)", tool: "var(--series-3)", analysis: "var(--series-1)", report: "var(--series-6)", status: "var(--text-secondary)", error: "var(--series-8)" };

export default function Traces() {
  const { id } = useParams();
  const nav = useNavigate();
  const [includeEval, setIncludeEval] = useState(false);
  const [status, setStatus] = useState("");
  const list = useQuery({ queryKey: ["traces", includeEval, status], queryFn: () => api<Page<Investigation>>("/api/investigations", { params: { include_evaluation: includeEval, status: status || undefined, page_size: 100 } }) });
  return (
    <>
      <PageHeader title="Agent Execution Traces" subtitle="Step-by-step record of every investigation: tools, arguments, results, retries, tokens and cost" />
      <div className="grid gap-4 xl:grid-cols-[320px_minmax(0,1fr)]">
        <Card title="Investigations" pad={false} actions={<label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={includeEval} onChange={(e) => setIncludeEval(e.target.checked)} />eval runs</label>}>
          <div className="border-b border-[var(--border)] p-2"><select className="input" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status filter"><option value="">All statuses</option>{["completed", "running", "failed", "cancelled", "interrupted"].map((s) => <option key={s}>{s}</option>)}</select></div>
          <div className="max-h-[720px] overflow-auto">
            {list.isLoading ? <Spinner /> : list.data?.items.map((i) => (
              <button key={i.id} onClick={() => nav(`/traces/${i.id}`)} className={clsx("block w-full border-b border-[var(--border)] px-3 py-2 text-left hover:bg-[var(--surface-2)]", id === i.id && "bg-[var(--series-1)]/8")}>
                <div className="flex items-center justify-between"><span className="mono text-[11px] muted">{i.id.slice(0, 8)} | {i.incident_id}</span><StatusBadge status={i.status} /></div>
                <div className="truncate text-sm">{i.incident_title}</div>
                <div className="flex gap-2 text-[11px] muted"><span>{i.mode}</span><span>{fmtTime(i.created_at)}</span><span>{i.tool_calls_used} tools</span><span>{fmtMs(i.latency_ms)}</span></div>
              </button>))}
          </div>
        </Card>
        {id ? <TraceDetail id={id} /> : <Card><Empty>Select an investigation to inspect its trace.</Empty></Card>}
      </div>
    </>
  );
}

function TraceDetail({ id }: { id: string }) {
  const { data, isLoading } = useQuery({ queryKey: ["trace", id], queryFn: () => api(`/api/investigations/${id}/trace`), refetchInterval: (q) => (q.state.data && ["queued", "running"].includes(q.state.data.investigation.status) ? 2000 : false) });
  const [typeFilter, setTypeFilter] = useState("");
  if (isLoading || !data) return <Spinner />;
  const inv = data.investigation, t = data.totals;
  const steps = data.steps as any[];
  const t0 = steps.length ? new Date(steps[0].created_at).getTime() - (steps[0].duration_ms ?? 0) : 0;
  const tEnd = steps.length ? Math.max(...steps.map((s) => new Date(s.created_at).getTime())) : 1;
  const span = Math.max(1, tEnd - t0);
  const tokenData = steps.filter((s) => s.input_tokens).map((s) => ({ name: `#${s.seq} ${s.node}`, input: s.input_tokens, output: s.output_tokens }));
  return (
    <div className="min-w-0 space-y-4">
      <Card>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div><div className="mono text-xs muted">Investigation {inv.id}</div><div className="font-medium">{inv.mode} | {inv.llm_provider}/{inv.model_name}</div></div>
          <div className="flex items-center gap-2"><StatusBadge status={inv.status} /><Link className="btn-secondary !py-1 !text-xs" to={`/workspace/${inv.incident_id}?inv=${inv.id}`}>Open in workspace</Link></div>
        </div>
      </Card>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 2xl:grid-cols-6">
        <Stat label="Steps" value={t.steps} /><Stat label="Tool calls" value={t.tool_calls} hint={`${t.tool_success} succeeded`} />
        <Stat label="Retries" value={t.retries} /><Stat label="Tokens (in/out)" value={fmtNum(t.input_tokens + t.output_tokens)} hint={`${fmtNum(t.input_tokens)} / ${fmtNum(t.output_tokens)}${inv.llm_provider === "simulated" ? " (estimated)" : ""}`} />
        <Stat label="Est. cost" value={fmtUsd(t.cost_usd)} /><Stat label="Latency" value={fmtMs(t.latency_ms)} />
      </div>
      <Card title="Execution timeline" actions={<select className="input !w-auto !py-0.5 !text-xs" value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)} aria-label="Step type"><option value="">All step types</option>{Object.keys(TYPE_COLOR).map((k) => <option key={k}>{k}</option>)}</select>}>
        <div className="mb-3 flex flex-wrap gap-3 text-[11px]">{Object.entries(TYPE_COLOR).map(([k, c]) => <span key={k} className="flex items-center gap-1"><span className="h-2 w-3 rounded-sm" style={{ background: c }} />{k}</span>)}</div>
        <ol className="space-y-1.5">
          {steps.filter((s) => !typeFilter || s.step_type === typeFilter).map((s) => {
            const end = new Date(s.created_at).getTime();
            const left = ((end - (s.duration_ms ?? 0) - t0) / span) * 100;
            const width = Math.max(0.8, ((s.duration_ms ?? 0) / span) * 100);
            return (
              <li key={s.seq} className="rounded-lg border border-[var(--border)] p-2">
                <Collapsible header={
                  <div className="grid grid-cols-[minmax(0,1fr)_180px] items-center gap-3">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2 text-[11px] muted"><span className="mono">#{s.seq}</span><span className="font-semibold uppercase" style={{ color: TYPE_COLOR[s.step_type] }}>{s.node}</span>
                        {s.details?.status && <StatusBadge status={s.details.status} />}{s.details?.attempts > 1 && <Badge tone="orange">{s.details.attempts} attempts</Badge>}
                        <span>{fmtTimeSec(s.created_at)}</span><span>{fmtMs(s.duration_ms)}</span>{s.input_tokens > 0 && <span>{fmtNum(s.input_tokens + s.output_tokens)} tok | {fmtUsd(s.cost_usd)}</span>}</div>
                      <div className="truncate text-sm">{s.summary}</div>
                    </div>
                    <div className="relative h-3 rounded bg-[var(--surface-2)]" title={`${fmtMs(s.duration_ms)}`}><div className="absolute h-3 rounded" style={{ left: `${Math.min(99, Math.max(0, left))}%`, width: `${width}%`, background: TYPE_COLOR[s.step_type] }} /></div>
                  </div>}>
                  <div className="grid gap-2 md:grid-cols-2">
                    {s.details?.arguments && <div><div className="label">Tool arguments</div><JsonView value={s.details.arguments} max={200} /></div>}
                    <div className={s.details?.arguments ? "" : "md:col-span-2"}><div className="label">Details / result</div><JsonView value={s.details} max={300} /></div>
                  </div>
                </Collapsible>
              </li>);
          })}
        </ol>
      </Card>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Tool executions" pad={false}>
          <div className="max-h-80 overflow-auto"><table className="table"><thead><tr><th>Tool</th><th>Status</th><th>Tries</th><th>Duration</th><th>Evidence</th></tr></thead>
            <tbody>{data.tool_executions.map((x: any) => <tr key={x.id}><td className="mono text-xs">{x.tool_name}</td><td><StatusBadge status={x.status} /></td><td>{x.attempts}</td><td className="text-xs">{fmtMs(x.duration_ms)}</td><td className="mono text-xs">{x.evidence_ids.join(", ") || x.error?.slice(0, 40)}</td></tr>)}</tbody></table></div>
        </Card>
        <Card title="Token usage per LLM step">
          {tokenData.length ? <ResponsiveContainer width="100%" height={240}>
            <BarChart data={tokenData} margin={{ top: 4, right: 8, left: -8, bottom: 0 }}>
              <CartesianGrid stroke="var(--grid)" vertical={false} /><XAxis dataKey="name" fontSize={9} stroke="var(--text-secondary)" tickLine={false} interval={0} angle={-30} textAnchor="end" height={50} />
              <YAxis fontSize={10} stroke="var(--text-secondary)" tickLine={false} />
              <Tooltip contentStyle={{ background: "var(--surface-1)", border: "1px solid var(--border)", fontSize: 11 }} cursor={{ fill: "var(--surface-2)" }} />
              <Bar dataKey="input" stackId="t" fill="var(--series-1)" stroke="var(--surface-1)" name="input tokens" /><Bar dataKey="output" stackId="t" fill="var(--series-2)" stroke="var(--surface-1)" radius={[4, 4, 0, 0]} name="output tokens" />
            </BarChart></ResponsiveContainer> : <Empty>No LLM steps</Empty>}
        </Card>
      </div>
    </div>
  );
}
