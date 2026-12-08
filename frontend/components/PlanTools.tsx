"use client";
import { useEffect, useState } from "react";
import { api, post } from "@/lib/api";
import { hhmm, inr, n } from "@/lib/format";
import { FlaskConical, GitCompareArrows } from "lucide-react";

const HIGHER_BETTER = new Set(["rebooked_same_day", "priority_protected_pct", "rail_transfers"]);
const KPI_NAME: Record<string, string> = {
  direct_cost: "Direct cost", pax_delay_minutes: "Passenger delay (min)", stranded_overnight: "Stranded overnight",
  rebooked_same_day: "Same-day re-accommodation", cancellations: "Cancellations", crew_unresolved: "Crew breaches unresolved",
  reserves_used: "Reserve crews", rail_transfers: "Moved to rail", co2_delta_t: "CO₂ (t)", priority_protected_pct: "Priority protected (%)",
};
const fmt = (key: string, v: number) => (key === "direct_cost" ? inr(v) : key === "co2_delta_t" ? String(v) : n(v));
const signed = (key: string, v: number) => `${v > 0 ? "+" : "−"}${fmt(key, Math.abs(v))}`;

/** Re-score the three strategies for a different outage length. Nothing is stored and nothing can be approved from here. */
export function WhatIf({ d, onError }: { d: any; onError: (e: string) => void }) {
  const base = d.est_duration || 90;
  const [dur, setDur] = useState(base);
  const [res, setRes] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setDur(base); setRes(null); }, [d.id, d.revision, base]);
  const run = async () => {
    setBusy(true);
    try {
      setRes(await post(`/api/disruptions/${d.id}/whatif`, { duration: dur }));
    } catch (e: any) {
      onError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="rounded-xl border border-line p-3" aria-labelledby="whatif-h">
      <div className="flex flex-wrap items-center gap-2">
        <FlaskConical size={15} aria-hidden="true" className="text-ai" />
        <h3 id="whatif-h" className="panel-h">What if it lasts longer or shorter?</h3>
        <span className="text-[12px] text-dim ml-auto">Sandbox: nothing is sent or approved</span>
      </div>
      <form className="flex flex-wrap items-center gap-3 mt-2" onSubmit={(e) => { e.preventDefault(); run(); }}>
        <label htmlFor="whatif-dur" className="text-[13px] text-dim">Outage length</label>
        <input id="whatif-dur" type="range" min={15} max={Math.max(300, base * 2)} step={5} value={dur} onChange={(e) => setDur(Number(e.target.value))} className="flex-1 min-w-[160px]" />
        <span className="num text-[15px] whitespace-nowrap">{dur} min <span className="text-dim text-[12px]">({dur === base ? "forecast" : `${dur > base ? "+" : "−"}${Math.abs(dur - base)}`})</span></span>
        <span className="text-[12px] text-dim num">ends {hhmm((d.start || 0) + dur)}</span>
        <button className="btn btn-ai !py-1" disabled={busy}>{busy ? "Scoring…" : "Score the plans"}</button>
      </form>
      {busy && !res && <div className="grid grid-cols-3 gap-2 mt-3" aria-busy="true">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-16" />)}</div>}
      {res && (
        <div className={`mt-3 transition-opacity ${busy ? "opacity-50" : ""}`} aria-live="polite">
          <p className="text-[13px] mb-2">
            At <b className="num">{res.duration} min</b> AEGIS would recommend <b className="text-aifg">plan {res.recommended}</b>
            {res.current_recommended && (res.switches
              ? <span className="text-caution">, not plan {res.current_recommended}: the recommendation changes</span>
              : <span className="text-dim">, the same as now</span>)}.
          </p>
          <div className="overflow-x-auto">
            <table className="w-full text-[13px] min-w-[520px]">
              <thead><tr className="text-dim text-left"><th className="font-normal py-1">Plan</th><th className="font-normal text-right">Cost</th><th className="font-normal text-right">Pax delay</th><th className="font-normal text-right">Overnight</th><th className="font-normal text-right">Cancelled</th><th className="font-normal text-right">Confidence</th></tr></thead>
              <tbody>
                {res.plans.map((p: any) => (
                  <tr key={p.label} className={`border-t border-line/70 ${p.recommended ? "text-aifg font-bold" : ""}`}>
                    <td className="py-1.5">{p.recommended ? "✦ " : ""}{p.label} · {p.title}{p.infeasible && <span className="text-warn text-[11px]"> (can’t run)</span>}</td>
                    <td className="text-right num">{inr(p.direct_cost)}</td>
                    <td className="text-right num">{n(p.pax_delay_minutes)}</td>
                    <td className="text-right num">{n(p.stranded_overnight)}</td>
                    <td className="text-right num">{n(p.cancellations)}</td>
                    <td className="text-right num">{Math.round(p.confidence * 100)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}

/** Two plans side by side: what changes for the network if you pick one over the other. */
export function PlanCompare({ plans, onError }: { plans: any[]; onError: (e: string) => void }) {
  const first = () => (plans.find((p) => p.recommended) || plans[0])?.id;
  const second = () => (plans.find((p) => p.id !== first()) || plans[0])?.id;
  const [a, setA] = useState<string>(first);
  const [b, setB] = useState<string>(second);
  const [res, setRes] = useState<any>(null);
  const ids = plans.map((p) => p.id).join();
  useEffect(() => { setA(first()); setB(second()); }, [ids]);
  useEffect(() => {
    setRes(null);
    if (!a || !b || a === b) return;
    let stop = false;
    api(`/api/plans/compare?a=${a}&b=${b}`).then((r) => !stop && setRes(r)).catch((e) => onError(e.message));
    return () => { stop = true; };
  }, [a, b]);
  const pick = (v: string, set: (x: string) => void, label: string) => (
    <select aria-label={label} value={v} onChange={(e) => set(e.target.value)} className="btn !py-1 !px-2 text-[13px]">
      {plans.map((p) => <option key={p.id} value={p.id}>{p.label} · {p.title}</option>)}
    </select>
  );
  const trips = (rows: any[]) => (rows.length ? <span className="text-warnfg">{rows.map((t) => `${t.number} ${t.origin}→${t.dest}`).join(", ")}</span> : <span className="text-dim">none</span>);
  return (
    <section id="plan-compare" className="rounded-xl border border-line p-3 scroll-mt-24" aria-labelledby="cmp-h">
      <div className="flex flex-wrap items-center gap-2">
        <GitCompareArrows size={15} aria-hidden="true" className="text-act" />
        <h3 id="cmp-h" className="panel-h">Compare two plans</h3>
        <span className="ml-auto flex items-center gap-2 text-[13px]">{pick(a, setA, "First plan")} <span className="text-dim">vs</span> {pick(b, setB, "Second plan")}</span>
      </div>
      {a === b && <p className="text-[13px] text-dim mt-2">Pick two different plans.</p>}
      {a !== b && !res && <div className="skeleton h-24 mt-3" aria-busy="true" />}
      {res && (
        <div className="grid lg:grid-cols-2 gap-4 mt-3 text-[13px]">
          <table className="w-full">
            <thead><tr className="text-dim text-left"><th className="font-normal py-1">Measure</th><th className="font-normal text-right">{res.a.label}</th><th className="font-normal text-right">{res.b.label}</th><th className="font-normal text-right">{res.b.label} vs {res.a.label}</th></tr></thead>
            <tbody>
              {res.kpis.map((r: any) => (
                <tr key={r.key} className="border-t border-line/70">
                  <td className="py-1 text-dim">{KPI_NAME[r.key] || r.key}</td>
                  <td className="text-right num">{fmt(r.key, r.a)}</td>
                  <td className="text-right num">{fmt(r.key, r.b)}</td>
                  <td className={`text-right num ${r.delta === 0 ? "text-dim" : (r.delta < 0) !== HIGHER_BETTER.has(r.key) ? "text-ok" : "text-warn"}`}>{r.delta === 0 ? "same" : signed(r.key, r.delta)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="space-y-2">
            <div><b>Cancelled only in {res.a.label}:</b> {trips(res.cancelled_only_a)}</div>
            <div><b>Cancelled only in {res.b.label}:</b> {trips(res.cancelled_only_b)}</div>
            <div><b>Reserve crews</b> only in {res.a.label}: {res.reserve_only_a.join(", ") || "none"}; only in {res.b.label}: {res.reserve_only_b.join(", ") || "none"}</div>
            <div>
              <b>Departs at a different time</b> <span className="text-dim">({res.retimed_total} trips, biggest first)</span>
              <ul className="mt-1 max-h-32 overflow-auto scroll-thin space-y-0.5 num">
                {res.retimed.slice(0, 10).map((t: any) => (
                  <li key={t.id}>{t.number} {t.origin}→{t.dest}: {hhmm(t.a_dep)} in {res.a.label}, {hhmm(t.b_dep)} in {res.b.label} <span className={t.diff > 0 ? "text-warnfg" : "text-okfg"}>({t.diff > 0 ? "+" : "−"}{Math.abs(t.diff)} min)</span></li>
                ))}
                {!res.retimed.length && <li className="text-dim">No timing differences.</li>}
              </ul>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
