import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { api } from "../api/client";
import { TimeSeries } from "../components/charts";
import { useSystemInfo } from "../components/Layout";
import { RangePicker } from "../components/RangePicker";
import { Card, Empty, PageHeader, Spinner } from "../components/ui";
import { fmtTime } from "../lib/format";
import { RANGES, rangeWindow } from "../lib/range";

export default function Metrics() {
  const info = useSystemInfo();
  const catalog = useQuery({ queryKey: ["metric-catalog"], queryFn: () => api<Record<string, string[]>>("/api/metrics/catalog") });
  const [range, setRange] = useState("24h");
  const [metric, setMetric] = useState("error_rate");
  const [selected, setSelected] = useState<string[]>(["checkout-service", "order-service", "api-gateway"]);
  const [showTable, setShowTable] = useState(false);
  const allMetrics = useMemo(() => [...new Set(Object.values(catalog.data ?? {}).flat())].sort(), [catalog.data]);
  const withMetric = useMemo(() => Object.entries(catalog.data ?? {}).filter(([, ms]) => ms.includes(metric)).map(([s]) => s), [catalog.data, metric]);
  const services = selected.filter((s) => withMetric.includes(s)).slice(0, 8);
  const win = rangeWindow(info.data?.data_as_of, RANGES.find((r) => r.key === range)!.hours);
  const series = useQuery({
    enabled: !!info.data && services.length > 0, queryKey: ["metrics", metric, services, range, info.data?.data_as_of],
    queryFn: () => api("/api/metrics", { params: { metric, service: services, ...win } }),
  });
  const toggle = (s: string) => setSelected((sel) => (sel.includes(s) ? sel.filter((x) => x !== s) : sel.length >= 8 ? sel : [...sel, s]));
  return (
    <>
      <PageHeader title="Metrics Explorer" subtitle="Compare a metric across up to 8 services" actions={<RangePicker value={range} onChange={setRange} />} />
      <div className="grid gap-4 lg:grid-cols-[260px_minmax(0,1fr)]">
        <Card title="Query">
          <label className="label">Metric</label>
          <select className="input" value={metric} onChange={(e) => setMetric(e.target.value)}>{allMetrics.map((m) => <option key={m}>{m}</option>)}</select>
          <div className="label mt-3">Services reporting {metric} ({withMetric.length})</div>
          <div className="max-h-96 space-y-1 overflow-auto">{withMetric.map((s) => (
            <label key={s} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={selected.includes(s)} onChange={() => toggle(s)} />{s}</label>))}</div>
        </Card>
        <Card title={`${metric}`} actions={<button className="text-xs text-[var(--series-1)]" onClick={() => setShowTable((t) => !t)}>{showTable ? "Show chart" : "Show table"}</button>}>
          {services.length === 0 ? <Empty>Select at least one service that reports this metric.</Empty> : series.isLoading || !series.data ? <Spinner /> : showTable ? (
            <div className="max-h-96 overflow-auto"><table className="table"><thead><tr><th>Time</th>{services.map((s) => <th key={s}>{s}</th>)}</tr></thead>
              <tbody>{series.data.points.map((p: any) => <tr key={p.ts}><td className="text-xs">{fmtTime(p.ts)}</td>{services.map((s) => <td key={s} className="tabular-nums text-xs">{p[s] ?? "-"}</td>)}</tr>)}</tbody></table></div>
          ) : <><TimeSeries data={series.data.points} keys={services} height={380} /><div className="mt-2 text-xs muted">Bucket: {series.data.bucket_minutes} min averages | {fmtTime(series.data.window.start)} to {fmtTime(series.data.window.end)}</div></>}
        </Card>
      </div>
    </>
  );
}
