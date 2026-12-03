"use client";
import { useRef, useState } from "react";
import { LogOut, ShieldCheck, UserRound } from "lucide-react";
import { ROLE_HELP, type Role, useAuth } from "@/lib/auth";
import { useAutoClear } from "@/lib/useAutoClear";
import ThemeToggle from "./ThemeToggle";

export function SignInScreen() {
  const auth = useAuth();
  const [u, setU] = useState("");
  const [p, setP] = useState("");
  const [err, setErr] = useState<string | null>(null);
  useAutoClear(err, () => setErr(null));
  const [busy, setBusy] = useState(false);
  const pwRef = useRef<HTMLInputElement>(null);

  const submit = async (username: string, password: string) => {
    setBusy(true);
    setErr(null);
    try {
      await auth.login(username, password);
    } catch (e: any) {
      setErr(e.message || String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen grid place-items-center p-4">
      <div className="absolute top-4 right-4"><ThemeToggle /></div>
      <div className="w-full max-w-[420px] panel p-6">
        <div className="flex items-baseline gap-3">
          <h1 className="display text-[26px] font-bold tracking-tight">AEGIS</h1>
          <span className="text-dim text-[14px]">Operations control, Delhi</span>
        </div>
        <p className="text-[14px] text-fg2 mt-2">Sign in so every decision in the audit trail carries your name and role.</p>
        <form className="mt-5 space-y-3" onSubmit={(e) => { e.preventDefault(); submit(u, p); }}>
          <label className="block">
            <span className="text-[13px] font-bold text-fg2">Username</span>
            <input value={u} onChange={(e) => setU(e.target.value)} name="username" autoComplete="username" autoFocus required
              className="mt-1 w-full rounded-lg bg-ink border border-line px-3 py-2 text-[15px]" />
          </label>
          <label className="block">
            <span className="text-[13px] font-bold text-fg2">Password</span>
            <input ref={pwRef} value={p} onChange={(e) => setP(e.target.value)} type="password" name="password" autoComplete="current-password" required
              className="mt-1 w-full rounded-lg bg-ink border border-line px-3 py-2 text-[15px]" />
          </label>
          {err && <p role="alert" className="text-[13px] text-warnfg">{err}</p>}
          <button className="btn btn-primary w-full !py-2.5" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
        </form>

        {auth.demoUsers.length > 0 && (
          <div className="mt-6 border-t border-line pt-4">
            <div className="panel-h mb-2">Demo accounts: pick one, then enter its password (same as the username)</div>
            <div className="space-y-1.5">
              {auth.demoUsers.map((d) => (
                <button key={d.username} type="button" disabled={busy}
                  onClick={() => { setU(d.username); setP(""); setErr(null); pwRef.current?.focus(); }}
                  className="w-full text-left rounded-lg border border-line px-3 py-2 hover:bg-hover transition-colors">
                  <div className="flex items-center gap-2 text-[14px]">
                    <RoleBadge role={d.role} />
                    <b>{d.name}</b>
                    <span className="text-dim num text-[12px] ml-auto">{d.username}</span>
                  </div>
                  <div className="text-[12.5px] text-dim mt-0.5">{ROLE_HELP[d.role]}</div>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export function RoleBadge({ role }: { role: Role }) {
  const tone = role === "supervisor" ? "border-ai/60 text-aifg" : role === "controller" ? "border-act/60 text-actfg" : "border-line text-dim";
  return <span className={`chip border ${tone} capitalize`}>{role === "supervisor" && <ShieldCheck size={12} aria-hidden="true" />}{role}</span>;
}

/** Header widget: who is signed in, with sign-out. */
export function UserMenu() {
  const auth = useAuth();
  if (!auth.enabled || !auth.user) return null;
  return (
    <div className="flex items-center gap-2 text-[13px]" title={ROLE_HELP[auth.user.role]}>
      <UserRound size={16} aria-hidden="true" className="text-dim" />
      <span className="hidden md:inline font-bold text-fg">{auth.user.name}</span>
      <RoleBadge role={auth.user.role} />
      <button className="btn btn-ghost !px-2 !py-1" onClick={auth.logout} aria-label="Sign out" title="Sign out"><LogOut size={15} /></button>
    </div>
  );
}
