import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import {
  Activity, BookOpen, Bot, FlaskConical, GitBranch, LayoutDashboard, LogOut, Moon, Network, ScrollText, Settings, Siren, Sun, Waypoints, LineChart,
} from "lucide-react";
import { NavLink, Outlet } from "react-router-dom";
import { api } from "../api/client";
import type { SystemInfo } from "../api/types";
import { useAuth } from "../lib/auth";
import { useTheme } from "../lib/theme";

const NAV = [
  { section: "Operate", items: [
    { to: "/", label: "Operations Dashboard", icon: LayoutDashboard, end: true },
    { to: "/incidents", label: "Incidents", icon: Siren },
    { to: "/workspace", label: "Investigation Workspace", icon: Bot },
  ] },
  { section: "Observe", items: [
    { to: "/logs", label: "Logs Explorer", icon: ScrollText },
    { to: "/metrics", label: "Metrics Explorer", icon: LineChart },
    { to: "/deployments", label: "Deployments", icon: GitBranch },
    { to: "/services", label: "Service Map", icon: Network },
  ] },
  { section: "AI", items: [
    { to: "/knowledge", label: "Knowledge Base", icon: BookOpen },
    { to: "/traces", label: "Agent Traces", icon: Waypoints },
    { to: "/evaluation", label: "Evaluation", icon: FlaskConical },
  ] },
  { section: "Admin", items: [{ to: "/settings", label: "Settings", icon: Settings }] },
];

export function ModeBadge({ info }: { info?: SystemInfo }) {
  if (!info) return null;
  const ai = info.mode === "ai";
  return (
    <span title={`${info.llm_provider} / ${info.model}`}
      className={clsx("inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-semibold",
        ai ? "border-[var(--series-7)]/50 bg-[var(--series-7)]/10 text-[var(--series-7)]" : "border-[var(--series-3)]/50 bg-[var(--series-3)]/10 text-[var(--series-3)]")}>
      <span className={clsx("h-1.5 w-1.5 rounded-full", ai ? "bg-[var(--series-7)]" : "bg-[var(--series-3)]")} />
      {info.mode_label}
    </span>
  );
}

export function useSystemInfo() {
  return useQuery({ queryKey: ["system-info"], queryFn: () => api<SystemInfo>("/api/system/info"), staleTime: 60_000 });
}

export default function Layout() {
  const { user, logout } = useAuth();
  const { dark, toggle } = useTheme();
  const { data: info } = useSystemInfo();
  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r border-[var(--border)] bg-[var(--surface-1)] md:flex">
        <div className="flex items-center gap-2 px-4 py-4">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--series-1)] text-white"><Activity size={18} /></div>
          <div>
            <div className="text-sm font-bold leading-tight">OpsPulse</div>
            <div className="text-[11px] muted leading-tight">AI Incident Investigation</div>
          </div>
        </div>
        <nav className="flex-1 overflow-y-auto px-2 pb-4">
          {NAV.map((s) => (
            <div key={s.section} className="mt-3">
              <div className="px-2 pb-1 text-[10px] font-semibold uppercase tracking-wider muted">{s.section}</div>
              {s.items.map((it) => (
                <NavLink key={it.to} to={it.to} end={"end" in it ? it.end : false}
                  className={({ isActive }) => clsx("flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-sm",
                    isActive ? "bg-[var(--series-1)]/12 font-medium text-[var(--series-1)]" : "hover:bg-[var(--surface-2)]")}>
                  <it.icon size={16} />{it.label}
                </NavLink>
              ))}
            </div>
          ))}
        </nav>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex items-center justify-between gap-3 border-b border-[var(--border)] bg-[var(--surface-1)]/90 px-4 py-2.5 backdrop-blur md:px-6">
          <div className="flex items-center gap-2 md:hidden"><Activity size={18} className="text-[var(--series-1)]" /><span className="font-bold">OpsPulse</span></div>
          <div className="hidden md:block"><ModeBadge info={info} /></div>
          <div className="flex items-center gap-3">
            <button className="btn-secondary !px-2" onClick={toggle} aria-label="Toggle theme" title="Toggle light/dark mode">{dark ? <Sun size={16} /> : <Moon size={16} />}</button>
            <div className="text-right text-xs leading-tight">
              <div className="font-medium">{user?.full_name}</div>
              <div className="muted capitalize">{user?.role}</div>
            </div>
            <button className="btn-secondary !px-2" onClick={logout} title="Sign out" aria-label="Sign out"><LogOut size={16} /></button>
          </div>
        </header>
        <nav className="flex gap-1 overflow-x-auto border-b border-[var(--border)] bg-[var(--surface-1)] px-2 py-1 md:hidden">
          {NAV.flatMap((s) => s.items).map((it) => (
            <NavLink key={it.to} to={it.to} end={"end" in it ? it.end : false} className={({ isActive }) => clsx("whitespace-nowrap rounded-md px-2 py-1 text-xs", isActive ? "bg-[var(--series-1)]/12 text-[var(--series-1)]" : "muted")}>{it.label}</NavLink>
          ))}
        </nav>
        <main className="min-w-0 flex-1 p-4 md:p-6"><div className="md:hidden mb-3"><ModeBadge info={info} /></div><Outlet /></main>
      </div>
    </div>
  );
}
