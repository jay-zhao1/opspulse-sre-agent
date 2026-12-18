import { Activity } from "lucide-react";
import { useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { ErrorBox } from "../components/ui";
import { useAuth } from "../lib/auth";

const DEMO = [
  ["admin@opspulse.dev", "admin123", "Admin"],
  ["engineer@opspulse.dev", "engineer123", "Engineer"],
  ["viewer@opspulse.dev", "viewer123", "Viewer"],
];

export default function Login() {
  const { user, login } = useAuth();
  const nav = useNavigate();
  const [email, setEmail] = useState("engineer@opspulse.dev");
  const [password, setPassword] = useState("engineer123");
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  if (user) return <Navigate to="/" replace />;
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr(null);
    try { await login(email, password); nav("/"); } catch (x) { setErr(x); } finally { setBusy(false); }
  };
  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <div className="w-full max-w-sm">
        <div className="mb-6 flex items-center justify-center gap-2">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[var(--series-1)] text-white"><Activity /></div>
          <div><div className="text-lg font-bold">OpsPulse</div><div className="text-xs muted">AI Incident Investigation Platform</div></div>
        </div>
        <form onSubmit={submit} className="card space-y-3 p-5">
          <div><label className="label" htmlFor="email">Email</label><input id="email" className="input" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="username" /></div>
          <div><label className="label" htmlFor="pw">Password</label><input id="pw" type="password" className="input" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" /></div>
          <ErrorBox error={err} />
          <button className="btn-primary w-full justify-center" disabled={busy}>{busy ? "Signing in..." : "Sign in"}</button>
          <div className="border-t border-[var(--border)] pt-3">
            <div className="mb-2 text-xs muted">Demo accounts</div>
            <div className="flex gap-2">{DEMO.map(([e, p, r]) => (
              <button type="button" key={e} className="btn-secondary flex-1 justify-center !text-xs" onClick={() => { setEmail(e); setPassword(p); }}>{r}</button>
            ))}</div>
          </div>
        </form>
      </div>
    </div>
  );
}
