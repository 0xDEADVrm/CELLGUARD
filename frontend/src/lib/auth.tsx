import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api, getToken, setToken } from "./api";

export type Role = "viewer" | "analyst" | "investigator" | "admin";
export interface User { username: string; role: Role }
const RANK: Record<Role, number> = { viewer: 0, analyst: 1, investigator: 2, admin: 3 };

interface Ctx { user: User | null; ready: boolean; login: (u: string, p: string) => Promise<void>; logout: () => void; can: (r: Role) => boolean }
const AuthCtx = createContext<Ctx>(null as unknown as Ctx);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const onLogout = () => setUser(null);
    window.addEventListener("cellguard:logout", onLogout);
    if (getToken()) api.get<User>("/api/auth/me").then(setUser).catch(() => setToken(null)).finally(() => setReady(true));
    else setReady(true);
    return () => window.removeEventListener("cellguard:logout", onLogout);
  }, []);
  const login = async (username: string, password: string) => {
    const r = await api.post<{ access_token: string; user: User }>("/api/auth/login", { username, password });
    setToken(r.access_token);
    setUser(r.user);
  };
  const logout = () => {
    api.post("/api/auth/logout").catch(() => undefined).finally(() => { setToken(null); setUser(null); });
  };
  const can = (r: Role) => !!user && RANK[user.role] >= RANK[r];
  return <AuthCtx.Provider value={{ user, ready, login, logout, can }}>{children}</AuthCtx.Provider>;
}

export const useAuth = () => useContext(AuthCtx);
