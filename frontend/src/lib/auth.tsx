import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api, tokenStore } from "../api/client";
import type { Role, User } from "../api/types";

interface AuthCtx {
  user: User | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => void;
  can: (min: Role) => boolean;
}
const Ctx = createContext<AuthCtx>(null as unknown as AuthCtx);
const RANK: Record<Role, number> = { viewer: 0, engineer: 1, admin: 2 };

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    if (!tokenStore.get()) { setLoading(false); return; }
    api<User>("/api/auth/me").then(setUser).catch(() => tokenStore.clear()).finally(() => setLoading(false));
  }, []);
  const login = async (email: string, password: string) => {
    const r = await api<{ access_token: string; user: User }>("/api/auth/login", { method: "POST", body: { email, password } });
    tokenStore.set(r.access_token);
    setUser(r.user);
  };
  const logout = () => { tokenStore.clear(); setUser(null); location.href = "/login"; };
  const can = (min: Role) => !!user && RANK[user.role] >= RANK[min];
  return <Ctx.Provider value={{ user, loading, login, logout, can }}>{children}</Ctx.Provider>;
}
export const useAuth = () => useContext(Ctx);
