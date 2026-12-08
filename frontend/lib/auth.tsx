"use client";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { AUTH_EXPIRED, api, post, setToken } from "./api";

export type Role = "viewer" | "controller" | "supervisor";
export type User = { username: string; name: string; role: Role };
const RANK: Record<Role, number> = { viewer: 0, controller: 1, supervisor: 2 };

type AuthState = {
  user: User | null;
  ready: boolean;
  enabled: boolean;
  demoUsers: { username: string; name: string; role: Role }[];
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
  /** true when the signed-in user holds at least this role */
  can: (role: Role) => boolean;
};

const Ctx = createContext<AuthState | null>(null);

export function useAuthState(): AuthState {
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);
  const [enabled, setEnabled] = useState(true);
  const [demoUsers, setDemoUsers] = useState<AuthState["demoUsers"]>([]);

  const check = useCallback(async () => {
    try {
      const me = await api("/api/auth/me");
      setEnabled(me.auth_enabled);
      setDemoUsers(me.demo_users || []);
      setUser(me.user);
      setReady(true);
    } catch {
      // backend not reachable yet: try again shortly
      setTimeout(check, 2000);
    }
  }, []);

  useEffect(() => {
    check();
    const expired = () => {
      setToken(null);
      setUser(null);
    };
    window.addEventListener(AUTH_EXPIRED, expired);
    return () => window.removeEventListener(AUTH_EXPIRED, expired);
  }, [check]);

  const login = useCallback(async (username: string, password: string) => {
    const r = await post("/api/auth/login", { username, password });
    setToken(r.token);
    setUser(r.user);
  }, []);
  const logout = useCallback(() => {
    post("/api/auth/logout", {}).catch(() => {}); // void the token on the server too, then forget it here
    setToken(null);
    setUser(null);
  }, []);
  const can = useCallback((role: Role) => !!user && RANK[user.role] >= RANK[role], [user]);

  return { user, ready, enabled, demoUsers, login, logout, can };
}

export const AuthProvider = Ctx.Provider;

export function useAuth(): AuthState {
  const a = useContext(Ctx);
  if (!a) throw new Error("useAuth outside AuthProvider");
  return a;
}

export const ROLE_HELP: Record<Role, string> = {
  viewer: "Can see everything and ask AEGIS why. Can't change the network.",
  controller: "Approves or re-plans recovery plans, runs scenarios, moves work orders.",
  supervisor: "Everything a controller can do, plus reject all plans and reset the day.",
};
