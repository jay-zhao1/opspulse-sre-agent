import clsx from "clsx";
import { RANGES } from "../lib/range";

export function RangePicker({ value, onChange }: { value: string; onChange: (k: string) => void }) {
  return (
    <div className="inline-flex rounded-lg border border-[var(--border)] bg-[var(--surface-1)] p-0.5" role="group" aria-label="Time range">
      {RANGES.map((r) => (
        <button key={r.key} onClick={() => onChange(r.key)} className={clsx("rounded-md px-2.5 py-1 text-xs font-medium", value === r.key ? "bg-[var(--series-1)] text-white" : "muted hover:bg-[var(--surface-2)]")}>{r.label}</button>
      ))}
    </div>
  );
}
