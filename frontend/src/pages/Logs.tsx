import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Search } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api/client";
import { useSystemInfo } from "../components/Layout";
import { RangePicker } from "../components/RangePicker";
import { Card, PageHeader, Pagination, Spinner } from "../components/ui";
import { fmtAxisTime, fmtTime } from "../lib/format";
import { RANGES, rangeWindow } from "../lib/range";

const LEVEL_COLOR: Record<string, string> = { ERROR: "var(--series-8)", WARN: "var(--series-4)", INFO: "var(--series-1)" };

export default function Logs() {
  const [sp] = useSearchParams();
  const info = useSystemInfo();
  const services = useQuery({ queryKey: ["services"], queryFn: () => api<any[]>("/api/services") });
  const [range, setRange] = useState("24h");
  const [f, setF] = useState({ service: sp.get("service") ?? "", level: "", q: sp.get("q") ?? "", page: 1 });
  const win = rangeWindow(info.data?.data_as_of, RANGES.find((r) => r.key === range)!.hours);
  const { data, isLoading } = useQuery({
    enabled: !!info.data, queryKey: ["logs", f, range, info.data?.data_as_of],
    queryFn: () => api("/api/logs", { params: { service: f.service || undefined, level: f.level || undefined, q: f.q || undefined, ...win, page: f.page, page_size: 100 } }),
  });
  const set = (k: string, v: string) => setF((s) => ({ ...s, [k]: v, page: 1 }));
  return (
    <>
      <PageHeader title="Logs Explorer" subtitle="Search structured application logs across services" actions={<RangePicker value={range} onChange={(k) => { setRange(k); set("page", "1"); }} />} />
      <Card pad={false}>
        <div className="flex flex-wrap gap-2 border-b border-[var(--border)] p-3">
          <div className="relative min-w-52 flex-1"><Search size={14} className="absolute left-2.5 top-2.5 muted" /><input className="input !pl-8" placeholder="Search message text (e.g. timeout, QueuePool, 503)" value={f.q} onChange={(e) => set("q", e.target.value)} aria-label="Search logs" /></div>
          <select className="input !w-auto" value={f.service} onChange={(e) => set("service", e.target.value)} aria-label="Service"><option value="">All services</option>{services.data?.map((s) => <option key={s.name}>{s.name}</option>)}</select>
          <select className="input !w-auto" value={f.level} onChange={(e) => set("level", e.target.value)} aria-label="Level"><option value="">All levels</option>{["ERROR", "WARN", "INFO"].map((l) => <option key={l}>{l}</option>)}</select>
        </div>
        {data?.histogram?.length > 0 && <div className="border-b border-[var(--border)] p-3">
          <ResponsiveContainer width="100%" height={110}>
            <BarChart data={data.histogram} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
              <CartesianGrid stroke="var(--grid)" vertical={false} />
              <XAxis dataKey="bucket" tickFormatter={fmtAxisTime} fontSize={10} stroke="var(--text-secondary)" tickLine={false} minTickGap={30} />
              <YAxis fontSize={10} stroke="var(--text-secondary)" tickLine={false} />
              <Tooltip labelFormatter={(l) => fmtTime(String(l))} contentStyle={{ background: "var(--surface-1)", border: "1px solid var(--border)", fontSize: 11 }} cursor={{ fill: "var(--surface-2)" }} />
              <Legend wrapperStyle={{ fontSize: 10 }} />
              {["ERROR", "WARN", "INFO"].map((l) => <Bar key={l} dataKey={l} stackId="a" fill={LEVEL_COLOR[l]} stroke="var(--surface-1)" strokeWidth={1} />)}
            </BarChart>
          </ResponsiveContainer>
        </div>}
        {isLoading ? <Spinner /> : (
          <div className="mono max-h-[620px] overflow-auto text-xs">
            {data?.items.map((l: any) => (
              <div key={l.id} className="flex gap-3 border-b border-[var(--border)] px-3 py-1.5 hover:bg-[var(--surface-2)]">
                <span className="whitespace-nowrap muted">{fmtTime(l.ts)}</span>
                <span className={clsx("w-11 shrink-0 font-semibold", l.level === "ERROR" ? "text-[var(--critical)]" : l.level === "WARN" ? "text-[color-mix(in_srgb,var(--warning)_75%,var(--text-primary))]" : "muted")}>{l.level}</span>
                <span className="w-40 shrink-0 truncate text-[var(--series-1)]">{l.service}</span>
                <span className="min-w-0 flex-1 break-words">{l.message}</span>
                <span className="hidden whitespace-nowrap muted lg:inline">{l.host}</span>
              </div>))}
            {data?.items.length === 0 && <div className="p-6 text-center muted">No logs match the filters in this window.</div>}
          </div>)}
        {data && <Pagination page={f.page} pageSize={100} total={data.total} onPage={(p) => setF((s) => ({ ...s, page: p }))} />}
      </Card>
    </>
  );
}
