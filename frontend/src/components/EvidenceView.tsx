import clsx from "clsx";
import { BookOpen, Boxes, FileText, GitBranch, History, LineChart as LineIcon } from "lucide-react";
import { Line, LineChart, ResponsiveContainer, Tooltip, YAxis } from "recharts";
import type { Evidence } from "../api/types";
import { fmtTime } from "../lib/format";
import { Badge, Collapsible, JsonView } from "./ui";

const ICONS: Record<string, any> = { logs: FileText, metrics: LineIcon, deployments: GitBranch, dependencies: Boxes, runbook: BookOpen, past_incident: History };

export function EvidenceChip({ id, onClick, tone }: { id: string; onClick?: (id: string) => void; tone?: "support" | "contra" }) {
  return (
    <button onClick={() => onClick?.(id)}
      className={clsx("mono rounded px-1 py-0.5 text-[10px] font-semibold",
        tone === "contra" ? "bg-[var(--critical)]/12 text-[var(--critical)]" : "bg-[var(--series-1)]/12 text-[var(--series-1)]")}>{id}</button>
  );
}

function MetricSpark({ e }: { e: Evidence }) {
  const pts = e.data.points as { ts: string; value: number }[] | undefined;
  if (!pts?.length) return null;
  return (
    <div className="h-20">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={pts} margin={{ top: 4, right: 4, left: 4, bottom: 4 }}>
          <YAxis hide domain={["auto", "auto"]} />
          <Tooltip contentStyle={{ background: "var(--surface-1)", border: "1px solid var(--border)", fontSize: 11 }} labelFormatter={(_, p) => fmtTime(p?.[0]?.payload?.ts)} />
          <Line dataKey="value" stroke={e.data.anomaly === "none" ? "var(--series-1)" : "var(--series-8)"} strokeWidth={2} dot={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

export function EvidenceCard({ e, highlighted }: { e: Evidence; highlighted?: boolean }) {
  const Icon = ICONS[e.source_type] ?? FileText;
  return (
    <div id={`ev-${e.evidence_id}`} className={clsx("rounded-lg border p-2.5 transition", highlighted ? "border-[var(--series-1)] ring-2 ring-[var(--series-1)]/30" : "border-[var(--border)]")}>
      <Collapsible header={
        <div className="flex items-start gap-2">
          <Icon size={14} className="mt-0.5 shrink-0 muted" />
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5"><span className="mono text-[11px] font-semibold text-[var(--series-1)]">{e.evidence_id}</span><Badge>{e.source_type}</Badge></div>
            <div className="truncate text-xs font-medium">{e.title}</div>
          </div>
        </div>}>
        <div className="space-y-2 text-xs">
          <p className="muted">{e.summary}</p>
          {e.source_type === "metrics" && <MetricSpark e={e} />}
          {e.source_type === "logs" && e.data.samples?.length > 0 && (
            <div className="mono max-h-40 space-y-1 overflow-auto rounded bg-[var(--surface-2)] p-2 text-[10px]">
              {e.data.samples.map((s: any) => <div key={s.log_id}><span className={s.level === "ERROR" ? "text-[var(--critical)]" : "text-[var(--serious)]"}>{s.level}</span> <span className="muted">{s.ts.slice(11, 19)}</span> {s.message}</div>)}
            </div>)}
          {(e.source_type === "runbook" || e.source_type === "past_incident") && e.data.results?.map((r: any) => (
            <div key={r.chunk_id} className="rounded bg-[var(--surface-2)] p-2"><div className="font-medium">{r.title} <span className="muted">({r.score})</span></div><div className="muted">{r.source_uri}{r.section && ` > ${r.section}`}</div></div>))}
          {e.source_type === "deployments" && e.data.deployments?.map((d: any) => (
            <div key={d.deployment_id} className="flex justify-between gap-2"><span>{d.service} <b>{d.version}</b> - {d.change_summary}</span><span className="muted whitespace-nowrap">{fmtTime(d.deployed_at)}</span></div>))}
          <Collapsible header={<span className="text-[11px] text-[var(--series-1)]">Raw data</span>}><JsonView value={e.data} max={220} /></Collapsible>
        </div>
      </Collapsible>
    </div>
  );
}
