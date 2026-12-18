import { CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { fmtAxisTime, fmtTime, SERIES } from "../lib/format";

const axis = { stroke: "var(--text-secondary)", fontSize: 11, tickLine: false, axisLine: { stroke: "var(--grid)" } };

export function ChartTooltip({ active, payload, label }: any) {
  if (!active || !payload?.length) return null;
  return (
    <div className="card px-3 py-2 text-xs shadow-lg">
      <div className="mb-1 font-medium">{fmtTime(label)}</div>
      {payload.map((p: any) => (
        <div key={p.dataKey} className="flex items-center gap-2">
          <span className="inline-block h-2 w-2 rounded-full" style={{ background: p.color }} />
          <span className="muted">{p.name}</span>
          <span className="ml-auto tabular-nums" style={{ color: "var(--text-primary)" }}>{typeof p.value === "number" ? p.value.toLocaleString(undefined, { maximumFractionDigits: 2 }) : p.value}</span>
        </div>
      ))}
    </div>
  );
}

export function TimeSeries({ data, keys, height = 220, markers = [], unit }: {
  data: Record<string, any>[]; keys: string[]; height?: number; markers?: { ts: string; label: string }[]; unit?: string;
}) {
  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
        <CartesianGrid stroke="var(--grid)" vertical={false} />
        <XAxis dataKey="ts" tickFormatter={fmtAxisTime} minTickGap={40} {...axis} />
        <YAxis width={52} {...axis} tickFormatter={(v) => `${Number(v).toLocaleString(undefined, { notation: "compact" })}${unit ?? ""}`} />
        <Tooltip content={<ChartTooltip />} cursor={{ stroke: "var(--text-secondary)", strokeDasharray: "3 3" }} />
        {keys.length > 1 && <Legend iconType="plainline" wrapperStyle={{ fontSize: 11, color: "var(--text-secondary)" }} />}
        {markers.map((m) => (
          <ReferenceLine key={m.ts + m.label} x={m.ts} stroke="var(--critical)" strokeDasharray="4 3"
            label={{ value: m.label, position: "insideTopLeft", fontSize: 10, fill: "var(--text-secondary)" }} />
        ))}
        {keys.map((k, i) => (
          <Line key={k} type="monotone" dataKey={k} name={k} stroke={SERIES[i % 8]} strokeWidth={2} dot={false} activeDot={{ r: 4, stroke: "var(--surface-1)", strokeWidth: 2 }} isAnimationActive={false} connectNulls />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
}
