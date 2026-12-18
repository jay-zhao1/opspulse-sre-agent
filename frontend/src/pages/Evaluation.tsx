import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Download, FlaskConical, Play } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, download } from "../api/client";
import { Badge, Card, Empty, ErrorBox, Modal, PageHeader, Spinner, StatusBadge } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtMs, fmtNum, fmtPct, fmtTime, fmtUsd } from "../lib/format";

const MODE_COLOR = { baseline: "var(--series-2)", agent: "var(--series-1)" } as Record<string, string>;

export default function Evaluation() {
  const { id } = useParams();
  const nav = useNavigate();
  const { can } = useAuth();
  const [creating, setCreating] = useState(false);
  const runs = useQuery({ queryKey: ["eval-runs"], queryFn: () => api<any[]>("/api/evaluation/runs"), refetchInterval: (q) => (q.state.data?.some((r) => ["queued", "running"].includes(r.status)) ? 2000 : false) });
  const selected = id ?? runs.data?.find((r) => r.status === "completed")?.id ?? runs.data?.[0]?.id;
  return (
    <>
      <PageHeader title="Agent Evaluation" subtitle="Direct-LLM baseline vs tool-enabled agent on fault scenarios with known ground truth. All numbers come from stored runs."
        actions={can("engineer") && <button className="btn-primary" onClick={() => setCreating(true)}><Play size={15} />New evaluation run</button>} />
      <div className="grid gap-4 xl:grid-cols-[280px_minmax(0,1fr)]">
        <Card title="Runs" pad={false}>
          {runs.isLoading ? <Spinner /> : !runs.data?.length ? <Empty>No runs yet.</Empty> : runs.data.map((r) => (
            <button key={r.id} onClick={() => nav(`/evaluation/${r.id}`)} className={clsx("block w-full border-b border-[var(--border)] px-3 py-2 text-left hover:bg-[var(--surface-2)]", selected === r.id && "bg-[var(--series-1)]/8")}>
              <div className="flex items-center justify-between"><span className="text-sm font-medium">{r.name}</span><StatusBadge status={r.status} /></div>
              <div className="text-[11px] muted">{fmtTime(r.created_at)} | {r.llm_provider} | {r.config.repetitions}x | {r.progress}/{r.total}</div>
              {r.status === "running" && <div className="mt-1 h-1 rounded bg-[var(--surface-2)]"><div className="h-1 rounded bg-[var(--series-1)]" style={{ width: `${(r.progress / Math.max(1, r.total)) * 100}%` }} /></div>}
            </button>))}
        </Card>
        {selected ? <RunDetail id={selected} /> : <Card><Empty><FlaskConical className="mx-auto mb-2" />Start an evaluation run to compare the baseline and the agent.</Empty></Card>}
      </div>
      <NewRun open={creating} onClose={() => setCreating(false)} />
    </>
  );
}

const METRICS: { key: string; label: string; fmt: (v: any) => string; better?: "high" | "low" }[] = [
  { key: "root_cause_accuracy", label: "Root-cause accuracy", fmt: fmtPct, better: "high" },
  { key: "accuracy_std_across_repetitions", label: "Accuracy std (across reps)", fmt: (v) => (v == null ? "-" : v.toFixed(3)) },
  { key: "diagnosis_score", label: "Diagnosis quality score", fmt: (v) => (v == null ? "-" : v.toFixed(3)), better: "high" },
  { key: "evidence_validity", label: "Evidence validity", fmt: fmtPct, better: "high" },
  { key: "evidence_coverage", label: "Evidence coverage", fmt: fmtPct, better: "high" },
  { key: "tool_success_rate", label: "Tool success rate", fmt: fmtPct },
  { key: "avg_tool_calls", label: "Avg tool calls", fmt: (v) => fmtNum(v, 1) },
  { key: "latency_ms_mean", label: "Latency (mean)", fmt: (v) => fmtMs(v == null ? null : Math.round(v)), better: "low" },
  { key: "latency_ms_p95", label: "Latency (p95)", fmt: (v) => fmtMs(v == null ? null : Math.round(v)), better: "low" },
  { key: "avg_input_tokens", label: "Avg input tokens", fmt: (v) => fmtNum(v), better: "low" },
  { key: "avg_output_tokens", label: "Avg output tokens", fmt: (v) => fmtNum(v), better: "low" },
  { key: "avg_cost_usd", label: "Avg est. cost / incident", fmt: fmtUsd, better: "low" },
  { key: "total_cost_usd", label: "Total est. cost", fmt: fmtUsd },
  { key: "errors", label: "Failed runs", fmt: (v) => String(v ?? 0), better: "low" },
];

function RunDetail({ id }: { id: string }) {
  const { data, isLoading } = useQuery({ queryKey: ["eval-run", id], queryFn: () => api(`/api/evaluation/runs/${id}`), refetchInterval: (q) => (q.state.data && ["queued", "running"].includes(q.state.data.status) ? 2000 : false) });
  const [showRows, setShowRows] = useState(false);
  if (isLoading || !data) return <Spinner />;
  const bm = data.summary?.by_mode ?? {};
  const modes = Object.keys(bm).sort();
  const quality = ["root_cause_accuracy", "diagnosis_score", "evidence_coverage"].map((k) => ({ metric: METRICS.find((m) => m.key === k)!.label, ...Object.fromEntries(modes.map((m) => [m, bm[m][k] ?? 0])) }));
  const scen = Object.entries(data.summary?.by_scenario ?? {}).map(([k, v]: any) => ({ scenario: k, ...Object.fromEntries(modes.map((m) => [m, v[m]?.diagnosis_score ?? 0])) }));
  return (
    <div className="min-w-0 space-y-4">
      <Card>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div><div className="font-semibold">{data.name}</div>
            <div className="text-xs muted">{data.llm_provider} / {data.model_name} | scenarios: {data.config.scenarios?.length ?? 8} | modes: {data.config.modes.join(", ")} | repetitions: {data.config.repetitions} | tool budget {data.config.tool_budget} | injected tool failure rate {data.config.tool_failure_injection_rate}</div></div>
          <div className="flex items-center gap-2"><StatusBadge status={data.status} /><span className="text-xs muted">{data.progress}/{data.total}</span>
            <button className="btn-secondary !py-1 !text-xs" onClick={() => download(`/api/evaluation/runs/${id}/export?format=csv`, `evaluation-${id.slice(0, 8)}.csv`)}><Download size={13} />CSV</button>
            <button className="btn-secondary !py-1 !text-xs" onClick={() => download(`/api/evaluation/runs/${id}/export?format=json`, `evaluation-${id.slice(0, 8)}.json`)}><Download size={13} />JSON</button></div>
        </div>
        {data.llm_provider === "simulated" && <div className="mt-3 rounded-lg border border-[var(--warning)]/50 bg-[var(--warning)]/10 p-2 text-xs">Demo-mode run: both modes use the deterministic simulated reasoning engine, token counts are estimates (chars/4) and cost is what those prompts would cost on {data.model_name === "opspulse-sim-reasoner-v1" ? "the configured Gemini model" : data.model_name}. The demo engine and the scenarios were written together, so these numbers verify the pipeline; they are not a benchmark of LLM capability. Run in AI Mode for a real Gemini comparison.</div>}
        {data.error && <div className="mt-2"><ErrorBox error={new Error(data.error)} /></div>}
      </Card>
      {modes.length > 0 && <>
        <Card title="Comparison" pad={false}>
          <table className="table"><thead><tr><th>Metric</th>{modes.map((m) => <th key={m}><span className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-full" style={{ background: MODE_COLOR[m] }} />{m === "agent" ? "Tool-enabled agent" : "Direct LLM baseline"} (n={bm[m].runs})</span></th>)}</tr></thead>
            <tbody>{METRICS.map((mt) => {
              const vals = modes.map((m) => bm[m][mt.key]);
              const nums = vals.filter((v) => typeof v === "number") as number[];
              const best = mt.better && nums.length > 1 ? (mt.better === "high" ? Math.max(...nums) : Math.min(...nums)) : null;
              return <tr key={mt.key}><td className="text-sm">{mt.label}</td>{vals.map((v, k) => <td key={k} className={clsx("tabular-nums", best != null && v === best && "font-semibold text-[var(--good)]")}>{mt.fmt(v)}</td>)}</tr>;
            })}</tbody></table>
        </Card>
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title="Quality metrics (0-1)">
            <ResponsiveContainer width="100%" height={240}>
              <BarChart data={quality} margin={{ top: 4, right: 8, left: -16, bottom: 0 }} barGap={2}>
                <CartesianGrid stroke="var(--grid)" vertical={false} /><XAxis dataKey="metric" fontSize={10} stroke="var(--text-secondary)" tickLine={false} />
                <YAxis domain={[0, 1]} fontSize={10} stroke="var(--text-secondary)" tickLine={false} />
                <Tooltip contentStyle={{ background: "var(--surface-1)", border: "1px solid var(--border)", fontSize: 11 }} cursor={{ fill: "var(--surface-2)" }} formatter={(v: any) => Number(v).toFixed(3)} />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                {modes.map((m) => <Bar key={m} dataKey={m} fill={MODE_COLOR[m]} radius={[4, 4, 0, 0]} maxBarSize={36} />)}
              </BarChart>
            </ResponsiveContainer>
          </Card>
          <Card title="Diagnosis score by scenario">
            <ResponsiveContainer width="100%" height={240}>
              <BarChart data={scen} margin={{ top: 4, right: 8, left: -16, bottom: 0 }} barGap={1}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="scenario" fontSize={9} stroke="var(--text-secondary)" tickLine={false} interval={0} angle={-25} textAnchor="end" height={60} />
                <YAxis domain={[0, 1]} fontSize={10} stroke="var(--text-secondary)" tickLine={false} />
                <Tooltip contentStyle={{ background: "var(--surface-1)", border: "1px solid var(--border)", fontSize: 11 }} cursor={{ fill: "var(--surface-2)" }} formatter={(v: any) => Number(v).toFixed(3)} />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                {modes.map((m) => <Bar key={m} dataKey={m} fill={MODE_COLOR[m]} radius={[4, 4, 0, 0]} maxBarSize={14} />)}
              </BarChart>
            </ResponsiveContainer>
          </Card>
        </div>
        <Card title="Per-scenario breakdown" pad={false}>
          <div className="overflow-x-auto"><table className="table"><thead><tr><th>Scenario</th>{modes.map((m) => <th key={m}>{m}: accuracy</th>)}{modes.map((m) => <th key={m + "p"}>{m}: predicted</th>)}<th>agent tools</th></tr></thead>
            <tbody>{Object.entries(data.summary.by_scenario).map(([k, v]: any) => <tr key={k}><td className="font-medium">{k}</td>{modes.map((m) => <td key={m}>{fmtPct(v[m]?.accuracy)}</td>)}{modes.map((m) => <td key={m + "p"} className="text-xs">{v[m]?.predicted_categories.join(", ")}</td>)}<td>{fmtNum(v.agent?.avg_tool_calls, 1)}</td></tr>)}</tbody></table></div>
        </Card>
      </>}
      <Card title={`Individual results (${data.results.length})`} actions={<button className="text-xs text-[var(--series-1)]" onClick={() => setShowRows((s) => !s)}>{showRows ? "Hide" : "Show"}</button>}>
        {showRows && <div className="max-h-[480px] overflow-auto"><table className="table"><thead><tr><th>Rep</th><th>Scenario</th><th>Mode</th><th>Correct</th><th>Predicted</th><th>Score</th><th>Coverage</th><th>Tools</th><th>Latency</th><th>Tokens</th><th>Trace</th></tr></thead>
          <tbody>{data.results.map((r: any) => <tr key={r.investigation_id}><td>{r.repetition}</td><td className="text-xs">{r.scenario_key}</td><td><Badge tone={r.mode === "agent" ? "blue" : "orange"}>{r.mode}</Badge></td>
            <td>{r.root_cause_correct ? <StatusBadge status="success" /> : <StatusBadge status="error" />}</td><td className="text-xs">{r.predicted_category} @ {r.predicted_service}</td>
            <td className="tabular-nums">{r.diagnosis_score.toFixed(2)}</td><td>{fmtPct(r.evidence_coverage)}</td><td>{r.tool_calls}</td><td className="text-xs">{fmtMs(r.latency_ms)}</td><td className="text-xs">{fmtNum(r.input_tokens + r.output_tokens)}</td>
            <td><Link className="text-xs text-[var(--series-1)]" to={`/traces/${r.investigation_id}`}>view</Link></td></tr>)}</tbody></table></div>}
      </Card>
    </div>
  );
}

function NewRun({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const nav = useNavigate();
  const scenarios = useQuery({ queryKey: ["eval-scenarios"], queryFn: () => api<any[]>("/api/evaluation/scenarios"), enabled: open });
  const [form, setForm] = useState({ name: "Baseline vs agent", repetitions: 3, tool_budget: 14, tool_failure_injection_rate: 0.1, scenarios: [] as string[] });
  const m = useMutation({
    mutationFn: () => api("/api/evaluation/runs", { method: "POST", body: { ...form, scenarios: form.scenarios.length ? form.scenarios : null, modes: ["baseline", "agent"] } }),
    onSuccess: (r: any) => { qc.invalidateQueries({ queryKey: ["eval-runs"] }); onClose(); nav(`/evaluation/${r.id}`); },
  });
  return (
    <Modal open={open} onClose={onClose} title="New evaluation run">
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); m.mutate(); }}>
        <div><label className="label">Name</label><input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
        <div className="grid grid-cols-3 gap-3">
          <div><label className="label">Repetitions</label><input type="number" min={1} max={10} className="input" value={form.repetitions} onChange={(e) => setForm({ ...form, repetitions: Number(e.target.value) })} /></div>
          <div><label className="label">Tool budget</label><input type="number" min={1} max={40} className="input" value={form.tool_budget} onChange={(e) => setForm({ ...form, tool_budget: Number(e.target.value) })} /></div>
          <div><label className="label">Tool failure rate</label><input type="number" step={0.05} min={0} max={0.9} className="input" value={form.tool_failure_injection_rate} onChange={(e) => setForm({ ...form, tool_failure_injection_rate: Number(e.target.value) })} /></div>
        </div>
        <div><label className="label">Scenarios (none selected = all 8)</label>
          <div className="grid grid-cols-2 gap-1">{scenarios.data?.map((s) => <label key={s.key} className="flex items-center gap-2 text-xs"><input type="checkbox" checked={form.scenarios.includes(s.key)} onChange={(e) => setForm({ ...form, scenarios: e.target.checked ? [...form.scenarios, s.key] : form.scenarios.filter((k) => k !== s.key) })} />{s.name}</label>)}</div></div>
        <p className="text-xs muted">Both modes receive the same incident description and use the same LLM provider/model. Tool failure injection exercises retries and backoff.</p>
        <ErrorBox error={m.error} />
        <div className="flex justify-end gap-2"><button type="button" className="btn-secondary" onClick={onClose}>Cancel</button><button className="btn-primary" disabled={m.isPending}>Start</button></div>
      </form>
    </Modal>
  );
}
