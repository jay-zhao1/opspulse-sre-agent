import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { AlertTriangle, Ban, Bot, Brain, CheckCircle2, FileCheck2, Play, RotateCcw, Shuffle, Wrench } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, tokenStore } from "../api/client";
import type { AgentStep, Evidence, Incident, Investigation, Page } from "../api/types";
import { EvidenceCard, EvidenceChip } from "../components/EvidenceView";
import { Badge, Card, Collapsible, ConfidenceBar, ErrorBox, JsonView, PageHeader, SeverityBadge, Spinner, StatusBadge } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtMs, fmtNum, fmtTime, fmtTimeSec, fmtUsd } from "../lib/format";

const ACTIVE = ["queued", "running"];

function useInvestigationStream(inv?: Investigation) {
  const [steps, setSteps] = useState<AgentStep[]>([]);
  const qc = useQueryClient();
  useEffect(() => {
    setSteps([]);
    if (!inv) return;
    let closed = false;
    api<AgentStep[]>(`/api/investigations/${inv.id}/steps`).then((s) => !closed && setSteps(s));
    if (!ACTIVE.includes(inv.status)) return () => { closed = true; };
    const es = new EventSource(`/api/investigations/${inv.id}/stream?access_token=${tokenStore.get()}`);
    es.addEventListener("step", (ev) => {
      const s = JSON.parse((ev as MessageEvent).data) as AgentStep;
      setSteps((prev) => (prev.some((p) => p.seq === s.seq) ? prev : [...prev, s].sort((a, b) => a.seq - b.seq)));
      if (s.step_type === "tool") qc.invalidateQueries({ queryKey: ["evidence", inv.id] });
      if (s.step_type === "analysis" || s.step_type === "report") qc.invalidateQueries({ queryKey: ["investigation", inv.id] });
    });
    es.addEventListener("done", () => { es.close(); qc.invalidateQueries({ queryKey: ["investigation", inv.id] }); qc.invalidateQueries({ queryKey: ["investigations"] }); qc.invalidateQueries({ queryKey: ["evidence", inv.id] }); qc.invalidateQueries({ queryKey: ["incident"] }); });
    es.onerror = () => { /* browser retries automatically */ };
    return () => { closed = true; es.close(); };
  }, [inv?.id, inv && ACTIVE.includes(inv.status)]);
  return steps;
}

function IncidentPicker() {
  const { data } = useQuery({ queryKey: ["incidents", "picker"], queryFn: () => api<Page<Incident>>("/api/incidents", { params: { page_size: 30, source: ["alert", "manual"] } }) });
  return (
    <>
      <PageHeader title="AI Investigation Workspace" subtitle="Choose an incident to investigate" />
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {data?.items.map((i) => (
          <Link key={i.id} to={`/workspace/${i.id}`} className="card p-4 hover:border-[var(--series-1)]">
            <div className="flex items-center justify-between"><span className="mono text-xs muted">{i.id}</span><SeverityBadge severity={i.severity} /></div>
            <div className="mt-1 font-medium">{i.title}</div>
            <div className="mt-1 flex items-center justify-between text-xs muted"><span>{i.service}</span><StatusBadge status={i.latest_investigation?.status ?? i.status} /></div>
          </Link>))}
      </div>
    </>
  );
}

export default function Workspace() {
  const { incidentId } = useParams();
  if (!incidentId) return <IncidentPicker />;
  return <WorkspaceInner incidentId={incidentId} />;
}

function WorkspaceInner({ incidentId }: { incidentId: string }) {
  const { can, user } = useAuth();
  const qc = useQueryClient();
  const [sp, setSp] = useSearchParams();
  const [highlight, setHighlight] = useState<string | null>(null);
  const [budget, setBudget] = useState<number | "">("");
  const incident = useQuery({ queryKey: ["incident", incidentId], queryFn: () => api<Incident>(`/api/incidents/${incidentId}`) });
  const list = useQuery({ queryKey: ["investigations", incidentId], queryFn: () => api<Page<Investigation>>("/api/investigations", { params: { incident_id: incidentId, page_size: 50 } }) });
  const invId = sp.get("inv") ?? list.data?.items[0]?.id;
  const inv = useQuery({
    enabled: !!invId, queryKey: ["investigation", invId],
    queryFn: () => api<Investigation>(`/api/investigations/${invId}`),
    refetchInterval: (q) => (q.state.data && ACTIVE.includes(q.state.data.status) ? 2000 : false),
  });
  const evidence = useQuery({ enabled: !!invId, queryKey: ["evidence", invId], queryFn: () => api<Evidence[]>(`/api/investigations/${invId}/evidence`) });
  const steps = useInvestigationStream(inv.data);
  const feedEnd = useRef<HTMLDivElement>(null);
  useEffect(() => { if (inv.data && ACTIVE.includes(inv.data.status)) feedEnd.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }); }, [steps.length]);

  const start = useMutation({
    mutationFn: (body: any) => api<Investigation>(`/api/incidents/${incidentId}/investigations`, { method: "POST", body }),
    onSuccess: (i) => { qc.invalidateQueries({ queryKey: ["investigations", incidentId] }); setSp({ inv: i.id }); },
  });
  const control = useMutation({
    mutationFn: (action: "cancel" | "resume") => api<Investigation>(`/api/investigations/${invId}/${action}`, { method: "POST" }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["investigation", invId] }); },
  });
  const jump = (id: string) => { setHighlight(id); document.getElementById(`ev-${id}`)?.scrollIntoView({ behavior: "smooth", block: "center" }); };

  const i = inv.data;
  const report = i?.report;
  const hyps = useMemo(() => [...(i?.hypotheses ?? [])].sort((a, b) => b.confidence - a.confidence), [i?.hypotheses]);
  const iteration = Math.max(0, ...steps.filter((s) => s.details?.iteration).map((s) => s.details.iteration));
  const liveTokens = steps.reduce((a, s) => a + s.input_tokens + s.output_tokens, 0);
  const canControl = i && (user?.role === "admin" || (user?.role === "engineer" && (i.created_by == null || i.created_by === user.id)));

  if (incident.isLoading) return <Spinner />;
  const inc = incident.data!;
  const evIds = new Set(evidence.data?.map((e) => e.evidence_id));
  const supportIds = new Set(report?.probable_root_cause.evidence_ids ?? hyps[0]?.supporting_evidence ?? []);

  return (
    <>
      <PageHeader title="AI Investigation Workspace"
        subtitle={<span className="flex items-center gap-2"><Link to={`/incidents/${inc.id}`} className="mono text-[var(--series-1)]">{inc.id}</Link><span>{inc.title}</span></span>}
        actions={<>
          {list.data && list.data.items.length > 0 && (
            <select className="input !w-auto" value={invId} onChange={(e) => setSp({ inv: e.target.value })} aria-label="Select investigation">
              {list.data.items.map((x) => <option key={x.id} value={x.id}>{fmtTime(x.created_at)} | {x.mode} | {x.status}</option>)}
            </select>)}
          {can("engineer") && <>
            <input className="input !w-20" type="number" min={1} max={40} placeholder="budget" value={budget} onChange={(e) => setBudget(e.target.value ? Number(e.target.value) : "")} title="Tool-call budget" aria-label="Tool call budget" />
            <button className="btn-secondary" disabled={start.isPending} onClick={() => start.mutate({ mode: "baseline" })} title="Direct LLM diagnosis without tools"><Brain size={15} />Baseline</button>
            <button className="btn-primary" disabled={start.isPending} onClick={() => start.mutate({ mode: "agent", tool_budget: budget || undefined })}><Play size={15} />Start investigation</button>
          </>}
        </>} />
      <ErrorBox error={start.error || control.error} />
      <div className="mt-3 grid gap-4 xl:grid-cols-[280px_minmax(0,1fr)_340px]">
        {/* LEFT: incident context */}
        <div className="space-y-4">
          <Card title="Incident">
            <div className="flex items-center gap-2"><SeverityBadge severity={inc.severity} /><StatusBadge status={inc.status} /></div>
            <p className="mt-2 text-sm">{inc.description}</p>
            <dl className="mt-3 space-y-1.5 text-xs">
              <div className="flex justify-between"><dt className="muted">Primary service</dt><dd className="font-medium">{inc.service}</dd></div>
              <div className="flex justify-between"><dt className="muted">Started</dt><dd>{fmtTime(inc.started_at)}</dd></div>
              <div className="flex justify-between"><dt className="muted">Detected</dt><dd>{fmtTime(inc.detected_at)}</dd></div>
            </dl>
          </Card>
          <Card title="Affected services">
            <div className="flex flex-wrap gap-1">{inc.affected_services.map((s) => <Badge key={s} tone="blue">{s}</Badge>)}</div>
            {report && !inc.affected_services.includes(report.probable_root_cause.service) && (
              <div className="mt-2 text-xs"><span className="muted">Root cause located in </span><Badge tone="red">{report.probable_root_cause.service}</Badge></div>)}
          </Card>
          <Card title="Incident timeline">
            <ol className="relative space-y-2.5 border-l border-[var(--border)] pl-3 text-xs">
              {(report?.timeline ?? []).map((t, k) => (
                <li key={k}><span className="absolute -left-1 mt-1 h-2 w-2 rounded-full bg-[var(--series-8)]" />
                  <div className="muted">{fmtTime(t.time)}</div><div>{t.event}</div><div className="mt-0.5 flex gap-1">{t.evidence_ids.map((e) => <EvidenceChip key={e} id={e} onClick={jump} />)}</div></li>))}
              {(inc.events ?? []).map((e) => (
                <li key={`e${e.id}`}><span className="absolute -left-1 mt-1 h-2 w-2 rounded-full bg-[var(--series-1)]" />
                  <div className="muted">{fmtTime(e.ts)} | {e.actor}</div><div>{e.message}</div></li>))}
            </ol>
          </Card>
        </div>

        {/* CENTER: live progress */}
        <div className="min-w-0 space-y-4">
          {!i ? (
            <Card><div className="flex flex-col items-center gap-3 py-10 text-center"><Bot size={36} className="muted" />
              <div className="font-medium">No investigation yet</div>
              <div className="max-w-md text-sm muted">Start an investigation. The agent will choose tools dynamically, collect evidence, generate and test hypotheses, and produce an evidence-linked report.</div></div></Card>
          ) : (<>
            <Card>
              <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
                <div className="flex items-center gap-2"><StatusBadge status={i.status} /><Badge tone={i.mode === "agent" ? "violet" : "neutral"}>{i.mode}</Badge><span className="text-xs muted">{i.llm_provider} / {i.model_name}</span></div>
                <div className="text-xs"><span className="muted">Tools </span><b>{i.tool_calls_used}</b>/{i.tool_budget}</div>
                {i.mode === "agent" && <div className="text-xs"><span className="muted">Iteration </span><b>{iteration}</b></div>}
                <div className="text-xs"><span className="muted">Tokens </span><b>{fmtNum(i.input_tokens + i.output_tokens || liveTokens)}</b></div>
                <div className="text-xs"><span className="muted">Est. cost </span><b>{fmtUsd(i.cost_usd)}</b></div>
                <div className="text-xs"><span className="muted">Latency </span><b>{fmtMs(i.latency_ms)}</b></div>
                {i.attempts > 1 && <Badge tone="orange">resumed x{i.attempts - 1}</Badge>}
                <div className="ml-auto flex gap-2">
                  {canControl && ACTIVE.includes(i.status) && <button className="btn-danger !py-1" onClick={() => control.mutate("cancel")}><Ban size={14} />Cancel</button>}
                  {canControl && ["interrupted", "failed"].includes(i.status) && <button className="btn-primary !py-1" onClick={() => control.mutate("resume")}><RotateCcw size={14} />Resume from checkpoint</button>}
                  <Link className="btn-secondary !py-1" to={`/traces/${i.id}`}>Trace</Link>
                </div>
              </div>
              {i.mode === "agent" && <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-[var(--surface-2)]"><div className="h-full rounded-full bg-[var(--series-1)] transition-all" style={{ width: `${(i.tool_calls_used / i.tool_budget) * 100}%` }} /></div>}
              {i.error && <div className="mt-3"><ErrorBox error={new Error(i.error)} /></div>}
            </Card>

            {hyps.length > 0 && <Card title="Diagnostic hypotheses">
              <div className="space-y-3">{hyps.map((h) => (
                <div key={h.id} className={clsx("rounded-lg border p-3", h.status === "refuted" ? "border-[var(--border)] opacity-60" : "border-[var(--border)]")}>
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2"><span className="mono text-xs muted">{h.id}</span><span className={clsx("text-sm font-medium", h.status === "refuted" && "line-through")}>{h.title}</span></div>
                    <StatusBadge status={h.status} />
                  </div>
                  <div className="mt-2"><ConfidenceBar value={h.confidence} status={h.status} /></div>
                  <p className="mt-1.5 text-xs muted">{h.description}</p>
                  <div className="mt-1.5 flex flex-wrap items-center gap-1 text-[11px]">
                    {h.supporting_evidence.length > 0 && <span className="muted">supports:</span>}{h.supporting_evidence.map((e) => <EvidenceChip key={e} id={e} onClick={jump} />)}
                    {h.contradicting_evidence.length > 0 && <span className="ml-2 muted">contradicts:</span>}{h.contradicting_evidence.map((e) => <EvidenceChip key={e} id={e} onClick={jump} tone="contra" />)}
                  </div>
                </div>))}</div>
            </Card>}

            <Card title={<span className="flex items-center gap-2">Live investigation {ACTIVE.includes(i.status) && <span className="h-2 w-2 animate-pulse rounded-full bg-[var(--good)]" />}</span>}>
              <ol className="space-y-2">
                {steps.map((s) => <StepItem key={s.seq} s={s} onEvidence={jump} />)}
                {ACTIVE.includes(i.status) && <li className="flex items-center gap-2 text-xs muted"><span className="h-2 w-2 animate-ping rounded-full bg-[var(--series-1)]" />Agent working...</li>}
              </ol>
              <div ref={feedEnd} />
            </Card>

            {report && <ReportView report={report} onEvidence={jump} evIds={evIds} />}
          </>)}
        </div>

        {/* RIGHT: evidence */}
        <div className="space-y-4">
          <Card title="Confidence">
            {report ? (<>
              <div className="flex items-center gap-2">
                {report.confidence_level === "high" ? <CheckCircle2 size={18} className="text-[var(--good)]" /> : <AlertTriangle size={18} className={report.confidence_level === "medium" ? "text-[var(--warning)]" : "text-[var(--critical)]"} />}
                <span className="font-semibold capitalize">{report.confidence_level} confidence</span>
              </div>
              <div className="mt-2"><ConfidenceBar value={report.probable_root_cause.confidence} /></div>
              {report.validation && <div className="mt-2 text-xs muted">{report.validation.valid_citations}/{report.validation.cited_evidence} citations valid{report.validation.warnings.map((w) => <div key={w} className="text-[var(--serious)]">{w}</div>)}</div>}
            </>) : hyps[0] ? <><div className="text-xs muted">Leading: {hyps[0].title}</div><div className="mt-1"><ConfidenceBar value={hyps[0].confidence} status={hyps[0].status} /></div></> : <div className="text-sm muted">No hypotheses yet</div>}
          </Card>
          <Card title={`Collected evidence (${evidence.data?.length ?? 0})`}>
            <div className="max-h-[560px] space-y-2 overflow-y-auto pr-1">
              {evidence.data?.length ? [...evidence.data].sort((a, b) => Number(supportIds.has(b.evidence_id)) - Number(supportIds.has(a.evidence_id))).map((e) => <EvidenceCard key={e.id} e={e} highlighted={highlight === e.evidence_id} />)
                : <div className="text-sm muted">Evidence appears here as tools run.</div>}
            </div>
          </Card>
          <Card title="Recommended next steps">
            {report ? (
              <ul className="list-disc space-y-1 pl-4 text-xs">{report.recommended_corrective_actions.slice(0, 4).map((a) => <li key={a}>{a}</li>)}</ul>
            ) : hyps[0]?.next_checks?.length ? (
              <ul className="list-disc space-y-1 pl-4 text-xs">{hyps[0].next_checks.map((a) => <li key={a}>{a}</li>)}</ul>
            ) : <div className="text-xs muted">Shown once hypotheses form.</div>}
            {(report?.missing_information ?? i?.missing_information ?? []).length > 0 && <>
              <div className="label mt-3">Missing information</div>
              <ul className="list-disc space-y-1 pl-4 text-xs muted">{(report?.missing_information ?? i?.missing_information ?? []).map((m) => <li key={m}>{m}</li>)}</ul></>}
          </Card>
        </div>
      </div>
    </>
  );
}

const STEP_ICON: Record<string, any> = { plan: Brain, tool: Wrench, analysis: Shuffle, report: FileCheck2, status: Bot, error: AlertTriangle };

function StepItem({ s, onEvidence }: { s: AgentStep; onEvidence: (id: string) => void }) {
  const Icon = STEP_ICON[s.step_type] ?? Bot;
  const strategy = s.details?.strategy_change;
  const toolStatus = s.details?.status as string | undefined;
  return (
    <li className={clsx("rounded-lg border p-2.5", strategy ? "border-[var(--serious)]/60 bg-[var(--serious)]/5" : s.step_type === "error" ? "border-[var(--critical)]/50" : "border-[var(--border)]")}>
      <Collapsible header={
        <div className="flex items-start gap-2">
          <Icon size={14} className={clsx("mt-0.5 shrink-0", s.step_type === "tool" ? "text-[var(--series-3)]" : s.step_type === "plan" ? "text-[var(--series-7)]" : "muted")} />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5 text-[11px] muted">
              <span className="mono">#{s.seq}</span><span className="font-semibold uppercase">{s.node}</span>
              {toolStatus && <StatusBadge status={toolStatus} />}
              {s.details?.attempts > 1 && <Badge tone="orange">{s.details.attempts} attempts</Badge>}
              {strategy && <Badge tone="orange">strategy change</Badge>}
              <span className="ml-auto">{fmtTimeSec(s.created_at)}{s.duration_ms ? ` | ${fmtMs(s.duration_ms)}` : ""}{s.input_tokens ? ` | ${fmtNum(s.input_tokens + s.output_tokens)} tok` : ""}</span>
            </div>
            <div className="mt-0.5 text-sm">{s.summary}</div>
            {s.details?.evidence_ids?.length > 0 && <div className="mt-1 flex gap-1">{s.details.evidence_ids.map((e: string) => <EvidenceChip key={e} id={e} onClick={onEvidence} />)}</div>}
          </div>
        </div>}>
        <div className="pl-6">
          {s.step_type === "tool" && <div className="mb-2 text-xs"><span className="muted">Arguments</span><JsonView value={s.details.arguments} max={160} />{s.details.rationale && <div className="mt-1 muted">Why: {s.details.rationale}</div>}</div>}
          <JsonView value={s.details} max={260} />
        </div>
      </Collapsible>
    </li>
  );
}

function ReportView({ report, onEvidence, evIds }: { report: NonNullable<Investigation["report"]>; onEvidence: (id: string) => void; evIds: Set<string> }) {
  const chips = (ids: string[], tone?: "contra") => <span className="inline-flex flex-wrap gap-1">{ids.map((e) => <EvidenceChip key={e} id={e} onClick={evIds.has(e) ? onEvidence : undefined} tone={tone} />)}</span>;
  const rc = report.probable_root_cause;
  return (
    <Card title="Investigation report">
      <div className="space-y-4 text-sm">
        <section><h3 className="label">Executive summary</h3><p>{report.executive_summary}</p></section>
        <section className="rounded-lg border border-[var(--series-1)]/40 bg-[var(--series-1)]/5 p-3">
          <h3 className="label">Probable root cause</h3>
          <div className="font-semibold">{rc.title}</div>
          <div className="mt-1 flex flex-wrap gap-2 text-xs"><Badge tone="blue">{rc.category}</Badge><Badge>{rc.service}</Badge><span className="muted">confidence {(rc.confidence * 100).toFixed(0)}%</span></div>
          <p className="mt-2 text-xs">{rc.description}</p><div className="mt-2">{chips(rc.evidence_ids)}</div>
        </section>
        {report.uncertainty_statement && <div className="rounded-lg border border-[var(--warning)]/50 bg-[var(--warning)]/10 p-2 text-xs"><AlertTriangle size={12} className="mr-1 inline" />{report.uncertainty_statement}</div>}
        <div className="grid gap-4 md:grid-cols-2">
          <section><h3 className="label">Supporting evidence</h3><ul className="space-y-1 text-xs">{report.supporting_evidence.map((s) => <li key={s.evidence_id} className="flex gap-2">{chips([s.evidence_id])}<span>{s.explanation}</span></li>)}</ul></section>
          <section><h3 className="label">Contradicting evidence</h3>{report.contradicting_evidence.length ? <ul className="space-y-1 text-xs">{report.contradicting_evidence.map((s) => <li key={s.evidence_id} className="flex gap-2">{chips([s.evidence_id], "contra")}<span>{s.explanation}</span></li>)}</ul> : <p className="text-xs muted">None found for the leading hypothesis.</p>}</section>
        </div>
        {report.alternative_hypotheses.length > 0 && <section><h3 className="label">Alternative hypotheses</h3><ul className="space-y-2 text-xs">{report.alternative_hypotheses.map((a) => (
          <li key={a.title} className="rounded border border-[var(--border)] p-2"><div className="flex justify-between"><b>{a.title}</b><span className="muted">{(a.confidence * 100).toFixed(0)}%</span></div><div className="muted">{a.reason_less_likely}</div><div className="mt-1">{chips(a.evidence_ids)}</div></li>))}</ul></section>}
        <div className="grid gap-4 md:grid-cols-2">
          <section><h3 className="label">Recommended diagnostic checks</h3><ul className="list-disc space-y-1 pl-4 text-xs">{report.recommended_diagnostic_checks.map((c) => <li key={c}>{c}</li>)}</ul></section>
          <section><h3 className="label">Recommended corrective actions</h3><ul className="list-disc space-y-1 pl-4 text-xs">{report.recommended_corrective_actions.map((c) => <li key={c}>{c}</li>)}</ul></section>
        </div>
        {report.strategy_notes && report.strategy_notes.length > 0 && <Collapsible header={<span className="text-xs text-[var(--series-1)]">Strategy notes ({report.strategy_notes.length})</span>}>
          <ol className="list-decimal space-y-1 pl-4 text-xs muted">{report.strategy_notes.map((n, k) => <li key={k}>{n}</li>)}</ol></Collapsible>}
        <div className="text-xs muted">Termination: {report.termination_reason}</div>
      </div>
    </Card>
  );
}
