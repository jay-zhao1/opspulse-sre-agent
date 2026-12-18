export const fmtTime = (s?: string | null) => (s ? new Date(s).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "-");
export const fmtTimeSec = (s?: string | null) => (s ? new Date(s).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "-");
export const fmtAxisTime = (s: string) => new Date(s).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
export const fmtMs = (ms?: number | null) => (ms == null ? "-" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);
export const fmtNum = (n?: number | null, d = 0) => (n == null ? "-" : n.toLocaleString(undefined, { maximumFractionDigits: d }));
export const fmtPct = (n?: number | null) => (n == null ? "N/A" : `${(n * 100).toFixed(0)}%`);
export const fmtUsd = (n?: number | null) => (n == null ? "-" : `$${n < 0.01 ? n.toFixed(5) : n.toFixed(3)}`);
export const ago = (s?: string | null) => {
  if (!s) return "-";
  const m = Math.round((Date.now() - new Date(s).getTime()) / 60000);
  if (m < 60) return `${m}m ago`;
  if (m < 48 * 60) return `${Math.round(m / 60)}h ago`;
  return `${Math.round(m / 1440)}d ago`;
};
export const SERIES = Array.from({ length: 8 }, (_, i) => `var(--series-${i + 1})`);
