export const RANGES = [
  { key: "1h", label: "1h", hours: 1 }, { key: "6h", label: "6h", hours: 6 }, { key: "24h", label: "24h", hours: 24 },
  { key: "3d", label: "3d", hours: 72 }, { key: "7d", label: "7d", hours: 168 },
];
export function rangeWindow(asOf: string | null | undefined, hours: number, endOverride?: string) {
  const end = endOverride ? new Date(endOverride) : asOf ? new Date(new Date(asOf).getTime() + 5 * 60000) : new Date();
  return { start: new Date(end.getTime() - hours * 3600000).toISOString(), end: end.toISOString() };
}
