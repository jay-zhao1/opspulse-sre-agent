import clsx from "clsx";
import { AlertOctagon, AlertTriangle, CheckCircle2, CircleDot, Info, Loader2, X, XCircle } from "lucide-react";
import { useState, type ReactNode } from "react";

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {subtitle && <p className="mt-0.5 text-sm muted">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Card({ title, actions, children, className, pad = true }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; pad?: boolean }) {
  return (
    <section className={clsx("card", className)}>
      {(title || actions) && (
        <header className="flex items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-2.5">
          <h2 className="text-sm font-semibold">{title}</h2>
          {actions}
        </header>
      )}
      <div className={pad ? "p-4" : ""}>{children}</div>
    </section>
  );
}

const SEV: Record<string, { cls: string; icon: ReactNode }> = {
  P1: { cls: "bg-[var(--critical)]/15 text-[var(--critical)] border-[var(--critical)]/40", icon: <AlertOctagon size={12} /> },
  P2: { cls: "bg-[var(--serious)]/15 text-[var(--serious)] border-[var(--serious)]/40", icon: <AlertTriangle size={12} /> },
  P3: { cls: "bg-[var(--warning)]/15 text-[color-mix(in_srgb,var(--warning)_70%,var(--text-primary))] border-[var(--warning)]/50", icon: <Info size={12} /> },
  P4: { cls: "bg-[var(--surface-2)] muted border-[var(--border)]", icon: <CircleDot size={12} /> },
};
export function SeverityBadge({ severity }: { severity: string }) {
  const s = SEV[severity] ?? SEV.P4;
  return <span className={clsx("inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-xs font-semibold", s.cls)}>{s.icon}{severity}</span>;
}

const STATUS_STYLE: Record<string, string> = {
  open: "text-[var(--critical)]", investigating: "text-[var(--series-1)]", mitigated: "text-[var(--serious)]",
  resolved: "text-[var(--good)]", closed: "muted", completed: "text-[var(--good)]", running: "text-[var(--series-1)]",
  queued: "muted", failed: "text-[var(--critical)]", cancelled: "muted", interrupted: "text-[var(--serious)]",
  success: "text-[var(--good)]", error: "text-[var(--critical)]", timeout: "text-[var(--serious)]", duplicate: "muted", rejected: "text-[var(--serious)]",
  supported: "text-[var(--good)]", refuted: "text-[var(--critical)]", active: "text-[var(--series-1)]", uncertain: "muted",
};
export function StatusBadge({ status }: { status: string }) {
  const icon = ["completed", "resolved", "success", "supported"].includes(status) ? <CheckCircle2 size={12} />
    : ["failed", "error", "refuted", "open"].includes(status) ? <XCircle size={12} />
    : status === "running" || status === "investigating" ? <Loader2 size={12} className="animate-spin" /> : <CircleDot size={12} />;
  return <span className={clsx("inline-flex items-center gap-1 text-xs font-medium capitalize", STATUS_STYLE[status] ?? "muted")}>{icon}{status}</span>;
}

export function Badge({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "blue" | "green" | "red" | "orange" | "violet" }) {
  const map = {
    neutral: "bg-[var(--surface-2)] muted", blue: "bg-[var(--series-1)]/12 text-[var(--series-1)]", green: "bg-[var(--good)]/12 text-[var(--good)]",
    red: "bg-[var(--critical)]/12 text-[var(--critical)]", orange: "bg-[var(--serious)]/15 text-[var(--serious)]", violet: "bg-[var(--series-7)]/12 text-[var(--series-7)]",
  };
  return <span className={clsx("inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium", map[tone])}>{children}</span>;
}

export function Stat({ label, value, hint, icon }: { label: string; value: ReactNode; hint?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="card p-4">
      <div className="flex items-center justify-between text-xs font-medium muted">{label}{icon}</div>
      <div className="mt-1 text-2xl font-semibold tracking-tight">{value}</div>
      {hint && <div className="mt-0.5 text-xs muted">{hint}</div>}
    </div>
  );
}

export function Spinner({ label }: { label?: string }) {
  return <div className="flex items-center gap-2 p-6 text-sm muted"><Loader2 size={16} className="animate-spin" />{label ?? "Loading..."}</div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="p-8 text-center text-sm muted">{children}</div>;
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  return <div className="rounded-lg border border-[var(--critical)]/40 bg-[var(--critical)]/10 px-3 py-2 text-sm text-[var(--critical)]">{(error as Error).message}</div>;
}

export function ConfidenceBar({ value, status }: { value: number; status?: string }) {
  const color = status === "refuted" ? "var(--critical)" : value >= 0.75 ? "var(--good)" : value >= 0.5 ? "var(--series-1)" : "var(--serious)";
  return (
    <div className="flex items-center gap-2" title={`Confidence ${(value * 100).toFixed(0)}%`}>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-2)]">
        <div className="h-full rounded-full transition-all" style={{ width: `${Math.max(3, value * 100)}%`, background: color }} />
      </div>
      <span className="w-9 text-right text-xs tabular-nums muted">{(value * 100).toFixed(0)}%</span>
    </div>
  );
}

export function JsonView({ value, max = 320 }: { value: unknown; max?: number }) {
  return (
    <pre className="mono overflow-auto rounded-lg bg-[var(--surface-2)] p-3 text-[11px] leading-relaxed" style={{ maxHeight: max }}>
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

export function Modal({ open, onClose, title, children, wide }: { open: boolean; onClose: () => void; title: string; children: ReactNode; wide?: boolean }) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-auto bg-black/40 p-4 pt-16" onClick={onClose}>
      <div className={clsx("card w-full shadow-2xl", wide ? "max-w-3xl" : "max-w-lg")} onClick={(e) => e.stopPropagation()}>
        <header className="flex items-center justify-between border-b border-[var(--border)] px-4 py-3">
          <h3 className="font-semibold">{title}</h3>
          <button className="muted hover:opacity-70" onClick={onClose} aria-label="Close"><X size={18} /></button>
        </header>
        <div className="p-4">{children}</div>
      </div>
    </div>
  );
}

export function Tabs({ tabs, value, onChange }: { tabs: { key: string; label: ReactNode }[]; value: string; onChange: (k: string) => void }) {
  return (
    <div className="flex gap-1 border-b border-[var(--border)]">
      {tabs.map((t) => (
        <button key={t.key} onClick={() => onChange(t.key)}
          className={clsx("-mb-px border-b-2 px-3 py-2 text-sm font-medium", value === t.key ? "border-[var(--series-1)] text-[var(--series-1)]" : "border-transparent muted hover:text-[var(--text-primary)]")}>
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function Collapsible({ header, children, defaultOpen = false }: { header: ReactNode; children: ReactNode; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div>
      <div role="button" tabIndex={0} className="w-full cursor-pointer text-left" aria-expanded={open}
        onClick={(e) => { if ((e.target as HTMLElement).closest("button, a")) return; setOpen((o) => !o); }}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setOpen((o) => !o); } }}>{header}</div>
      {open && <div className="mt-2">{children}</div>}
    </div>
  );
}

export function Pagination({ page, pageSize, total, onPage }: { page: number; pageSize: number; total: number; onPage: (p: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  return (
    <div className="flex items-center justify-between px-3 py-2 text-xs muted">
      <span>{total.toLocaleString()} results</span>
      <div className="flex items-center gap-2">
        <button className="btn-secondary !py-0.5" disabled={page <= 1} onClick={() => onPage(page - 1)}>Prev</button>
        <span>Page {page} / {pages}</span>
        <button className="btn-secondary !py-0.5" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</button>
      </div>
    </div>
  );
}
