"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { download, post } from "@/lib/api";
import { decide as sendDecision, withAuthority } from "@/lib/actions";
import { useAuth } from "@/lib/auth";
import { hhmm, inr, n, pct } from "@/lib/format";
import { FileDown, TriangleAlert } from "lucide-react";
import { PlanCompare, WhatIf } from "./PlanTools";

// the critic's confidence formula: these weights times each component add up to the score
const CONF_PARTS: [string, number, string][] = [
  ["constraint_satisfaction", 0.35, "Constraints met"], ["data_freshness", 0.25, "Data freshness"],
  ["forecast_certainty", 0.2, "Forecast certainty"], ["historical_similarity", 0.2, "Past cases"],
];

/** One bar = the confidence score, split into what each part contributes (weight × value). */
function ConfStack({ c, color }: { c: any; color: string }) {
  const comps = c?.components || {};
  return (
    <div>
      <div className="flex h-2.5 rounded overflow-hidden bg-track" role="img"
        aria-label={`Confidence ${Math.round((c?.score || 0) * 100)}%: ` + CONF_PARTS.map(([k, w, l]) => `${l} ${Math.round(w * (comps[k] || 0) * 100)} points`).join(", ")}>
        {CONF_PARTS.map(([k, w, l], i) => (
          <div key={k} title={`${l}: ${Math.round((comps[k] || 0) * 100)} × ${w} = ${Math.round(w * (comps[k] || 0) * 100)} pts`}
            style={{ width: `${w * (comps[k] || 0) * 100}%`, background: color, opacity: 1 - i * 0.2, borderRight: "1px solid var(--color-panel)" }} />
        ))}
      </div>
      <div className="flex flex-wrap gap-x-2.5 gap-y-0.5 mt-1 text-[11.5px] text-dim">
        {CONF_PARTS.map(([k, w, l], i) => (
          <span key={k} className={c?.weakest === k ? "text-caution" : ""}>
            <i className="inline-block w-2 h-2 rounded-sm mr-1 align-middle" style={{ background: color, opacity: 1 - i * 0.2 }} />
            {l} <span className="num">{Math.round(w * (comps[k] || 0) * 100)}</span>
          </span>
        ))}
      </div>
    </div>
  );
}

// series colours come from the theme (deeper shades in light mode)
const PLAN_COLORS = ["var(--plan-a)", "var(--plan-b)", "var(--plan-c)"];

function Radar({ plans }: { plans: any[] }) {
  const axes = plans[0] ? Object.keys(plans[0].radar || {}) : [];
  const R = 76; // leaves room for the longest axis labels at either side
  const cx = 120;
  const cy = 112;
  const pt = (i: number, v: number) => {
    const a = (Math.PI * 2 * i) / axes.length - Math.PI / 2;
    return [cx + Math.cos(a) * R * (v / 100), cy + Math.sin(a) * R * (v / 100)];
  };
  return (
    <svg viewBox="-40 -14 320 254" className="w-full max-w-[340px] mx-auto" role="img" aria-label="Radar chart comparing the plans on cost, passengers, crew and operations, CO2 and confidence">
      {[25, 50, 75, 100].map((r) => (
        <polygon key={r} points={axes.map((_, i) => pt(i, r).join(",")).join(" ")} fill="none" style={{ stroke: "var(--color-track)" }} />
      ))}
      {axes.map((a, i) => {
        const [x, y] = pt(i, 118);
        const [lx, ly] = pt(i, 100);
        return (
          <g key={a}>
            <line x1={cx} y1={cy} x2={lx} y2={ly} style={{ stroke: "var(--color-track)" }} />
            {/* labels on the left/right edge anchor inward so long words are never clipped */}
            <text x={x} y={y + 3} textAnchor={x < cx - 10 ? "end" : x > cx + 10 ? "start" : "middle"} fontSize="13" style={{ fill: "var(--color-fg2)" }}>
              {a.charAt(0).toUpperCase() + a.slice(1)}
            </text>
          </g>
        );
      })}
      {plans.map((p, k) => (
        <polygon key={p.id} points={axes.map((a, i) => pt(i, p.radar[a]).join(",")).join(" ")}
          style={{ fill: PLAN_COLORS[k], stroke: PLAN_COLORS[k] }} fillOpacity={p.recommended ? 0.22 : 0.08} strokeWidth={p.recommended ? 2.2 : 1.2} />
      ))}
    </svg>
  );
}

function ConfRing({ value, color }: { value: number; color: string }) {
  const r = 20;
  const c = 2 * Math.PI * r;
  return (
    <svg viewBox="0 0 52 52" className="w-14 h-14">
      <circle cx="26" cy="26" r={r} style={{ stroke: "var(--color-track)" }} strokeWidth="5" fill="none" />
      <circle cx="26" cy="26" r={r} style={{ stroke: color }} strokeWidth="5" fill="none" strokeDasharray={`${c * value} ${c}`} strokeLinecap="round" transform="rotate(-90 26 26)" />
      <text x="26" y="30" textAnchor="middle" fontSize="13" fontWeight="700" style={{ fontFamily: "var(--font-display)", fill: "var(--color-fg)" }}>{Math.round(value * 100)}</text>
    </svg>
  );
}

const KPI_ROWS: [string, string, (k: any) => string][] = [
  ["Direct cost", "direct_cost", (k) => inr(k.direct_cost)],
  ["Passenger delay (minutes)", "pax_delay_minutes", (k) => n(k.pax_delay_minutes)],
  ["Stranded overnight", "stranded_overnight", (k) => n(k.stranded_overnight)],
  ["Re-accommodated same day", "rebooked_same_day", (k) => n(k.rebooked_same_day)],
  ["Missed connections unprotected", "missed_unprotected", (k) => n(k.missed_unprotected)],
  ["Cancellations", "cancellations", (k) => n(k.cancellations)],
  ["Crew breaches unresolved", "crew_unresolved", (k) => n(k.crew_unresolved)],
  ["Reserve crews used", "reserves_used", (k) => n(k.reserves_used)],
  ["Rail / partner moves", "rail_transfers", (k) => `${n(k.rail_transfers)} / ${n(k.interline)}`],
  ["Priority passengers protected", "priority_protected_pct", (k) => `${k.priority_protected_pct}%`],
  ["Families kept together", "groups_together", (k) => (k.groups_rebooked ? `${k.groups_together} of ${k.groups_rebooked}` : "—")],
  ["Pets rebooked same day", "pets_same_day", (k) => (k.pets_rebooked ? `${k.pets_same_day} of ${k.pets_rebooked}` : "—")],
  ["CO₂ vs schedule", "co2_delta_t", (k) => `${k.co2_delta_t > 0 ? "+" : ""}${k.co2_delta_t} t`],
];
const PRIMARY = new Set(["direct_cost", "pax_delay_minutes", "stranded_overnight", "rebooked_same_day", "cancellations", "priority_protected_pct"]);
const LOWER_BETTER = new Set(["direct_cost", "pax_delay_minutes", "stranded_overnight", "missed_unprotected", "cancellations", "crew_unresolved", "reserves_used", "co2_delta_t"]);

export default function PlansPanel({ live, did, onError }: { live: any; did: string | null; onError: (e: string) => void }) {
  const payload = did ? live.plans[did] : null;
  const d = did ? live.disruptions[did] : null;
  const impact = did ? live.impacts[did] : null;
  const [weights, setWeights] = useState<Record<string, number>>({ cost: 30, passengers: 40, ops: 20, co2: 10 });
  const [protect, setProtect] = useState<string[]>([]);
  const [q, setQ] = useState("");
  const [chat, setChat] = useState<{ q: string; a: string; src?: string }[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const auth = useAuth();
  const canDecide = auth.can("controller");
  const canReject = auth.can("supervisor");

  useEffect(() => {
    if (payload?.weights) {
      const w = payload.weights;
      setWeights({ cost: Math.round(w.cost * 100), passengers: Math.round(w.passengers * 100), ops: Math.round(w.ops * 100), co2: Math.round(w.co2 * 100) });
    }
  }, [payload?.revision, did]);
  useEffect(() => { setChat([]); setProtect([]); }, [did]);

  // M re-plan, R reject, C compare: the handlers change every render, so the listener reads them from a ref
  const keys = useRef<Record<string, () => void>>({});
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || (e.target as HTMLElement).closest("input, textarea, select, [contenteditable=true]")) return;
      const fn = keys.current[e.key.toLowerCase()];
      if (fn) { e.preventDefault(); fn(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const plans: any[] = payload?.plans || [];
  const awaiting = d?.status === "awaiting_approval";
  const best = useMemo(() => {
    const out: Record<string, number> = {};
    for (const [, key] of KPI_ROWS) {
      const vals = plans.map((p) => p.kpis?.[key] ?? 0);
      out[key] = LOWER_BETTER.has(key) ? Math.min(...vals) : Math.max(...vals);
    }
    return out;
  }, [plans]);

  if (!did || !d) {
    keys.current = {};
    return <div className="text-sm text-dim p-6 text-center">Select a disruption to review its recovery plans. Simulate an event on the left to start.</div>;
  }
  if (!payload || plans.length === 0) {
    keys.current = {};
    if (d.status === "rejected") return <div className="text-sm text-dim p-6 text-center">Plans rejected — manual control.</div>;
    return (
      <div className="space-y-3" aria-busy="true">
        <p className="text-[14px] text-dim">The Planner and Critic agents are building and scoring recovery options…</p>
        <div className="grid md:grid-cols-3 gap-3">
          {[0, 1, 2].map((i) => (
            <div key={i} className="rounded-xl border border-line p-4 space-y-3">
              <div className="flex justify-between"><div className="skeleton h-6 w-40" /><div className="skeleton h-12 w-12 !rounded-full" /></div>
              <div className="skeleton h-2.5" />
              {[0, 1, 2, 3, 4].map((j) => <div key={j} className="skeleton h-4" />)}
              <div className="skeleton h-9" />
            </div>
          ))}
        </div>
      </div>
    );
  }

  const decide = async (body: any, key: string) => {
    setBusy(key);
    try {
      await sendDecision(did, body);
    } catch (e: any) {
      onError(e.message);
    } finally {
      setBusy(null);
    }
  };
  const ask = async (question: string) => {
    if (!question.trim()) return;
    setBusy("ask");
    try {
      const r = await post(`/api/disruptions/${did}/ask`, { question });
      setChat((c) => [...c, { q: question, a: r.answer, src: r.source }]);
      setQ("");
    } catch (e: any) {
      onError(e.message);
    } finally {
      setBusy(null);
    }
  };
  const diff = payload.diff;
  const candidates = (impact?.affected_trips || []).filter((t: any) => t.mode === "flight").slice(0, 14);
  const replan = () => decide({ action: "modify", protect, weights: Object.fromEntries(Object.entries(weights).map(([k, v]) => [k, v / 100])) }, "modify");
  const reject = () => {
    if (window.confirm("Reject all plans and handle this event manually? AEGIS will keep the current state.")) decide({ action: "reject", reason: reason || "Manual handling" }, "reject");
  };
  const conflicts = (live.conflicts || []).filter((c: any) => c.disruptions.includes(did));
  keys.current = {
    c: () => document.getElementById("plan-compare")?.scrollIntoView({ behavior: "smooth", block: "start" }),
    ...(awaiting && canDecide && !busy ? { m: replan } : {}),
    ...(awaiting && canReject && !busy ? { r: reject } : {}),
  };
  const report = async () => {
    try {
      await download(`/api/disruptions/${did}/report.md`, `aegis_report_${did}.md`);
    } catch (e: any) {
      onError(e.message);
    }
  };

  return (
    <div className="space-y-4">
      {/* headline */}
      <div className="flex flex-wrap items-start gap-3 justify-between">
        <div className="max-w-[980px]">
          <div className="text-[13px] text-dim">Revision {payload.revision}, {awaiting ? "waiting for your approval" : String(d.status).replace("_", " ")}</div>
          <p className="text-[16px] mt-1 text-fg max-w-[80ch]"><span className="text-ai font-bold">✦ AEGIS recommends:</span> {payload.headline}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {awaiting && (canDecide
            ? <span className="chip border border-caution/70 bg-caution/10 text-caution">Your approval is needed · press <kbd className="kbd !text-[11px]">A</kbd> for the recommended plan</span>
            : <span className="chip border border-line text-dim">Waiting for a controller to approve</span>)}
          <button className="btn !py-1 text-[13px]" onClick={report} title="Post-incident report: detection, plans weighed, the plan carried out, who was told (Markdown)">
            <FileDown size={14} aria-hidden="true" /> Incident report
          </button>
        </div>
      </div>
      {conflicts.map((c: any, i: number) => (
        <div key={i} role="status" className="rounded-lg border border-warn/60 bg-warn/10 px-3 py-2 text-[14px] text-warnfg flex gap-2">
          <TriangleAlert size={16} aria-hidden="true" className="text-warn shrink-0 mt-0.5" />
          <span><b>Competes with {c.disruptions.filter((x: string) => x !== did).map((x: string) => live.disruptions[x]?.title || x).join(", ")}:</b> {c.detail}</span>
        </div>
      ))}
      {payload.countersign && (
        <div role="status" className="rounded-lg border border-caution/70 bg-caution/10 px-3 py-2 text-[14px] text-caution">
          {payload.countersign.by} approved plan {payload.countersign.label}. It needs a supervisor’s countersignature
          before it runs ({payload.countersign.why}).
        </div>
      )}

      {diff && (
        <div className="rounded-xl border border-ai/40 bg-ai/5 p-3 text-[14px] slide-in">
          <b className="text-aifg">What changed since revision {diff.previous_revision}:</b>{" "}
          window now {hhmm(d.start)}–{hhmm(d.start + d.est_duration)}.{" "}
          Recommended {diff.strategy_changed ? <b>switches from {diff.previous_label} · {diff.previous_title} to {diff.new_label}</b> : <>stays <b>{diff.new_label}</b></>}.{" "}
          Cost <b className={diff.cost_delta <= 0 ? "text-ok" : "text-warn"}>{diff.cost_delta <= 0 ? "−" : "+"}{inr(Math.abs(diff.cost_delta))}</b>,{" "}
          passenger delay <b className={diff.pax_delay_delta <= 0 ? "text-ok" : "text-warn"}>{diff.pax_delay_delta <= 0 ? "−" : "+"}{n(Math.abs(diff.pax_delay_delta))} min</b>,{" "}
          overnight {diff.stranded_delta <= 0 ? "−" : "+"}{Math.abs(diff.stranded_delta)}. Confidence {pct(diff.confidence_prev)} → {pct(diff.confidence_new)}.
        </div>
      )}

      <div className="grid xl:grid-cols-[1fr_300px] gap-4">
        {/* plan cards */}
        <div className="grid md:grid-cols-3 gap-3">
          {plans.map((p, k) => {
            const isActive = payload.active_plan === p.id || p.status === "approved";
            return (
              <div key={p.id} className={`rounded-xl border p-4 flex flex-col gap-3 ${p.recommended ? "border-ai/60 bg-ai/[0.05]" : "border-line"} ${isActive ? "ring-2 ring-ok/60" : ""}`}>
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="h-7 w-7 rounded-lg grid place-items-center font-black text-ink" style={{ background: PLAN_COLORS[k] }}>{p.label}</span>
                      <span className="font-bold text-[16px]">{p.title}</span>
                    </div>
                    <div className="text-[13px] text-dim mt-1">{p.tagline}</div>
                    <div className="flex gap-1.5 mt-2 flex-wrap">
                      {p.recommended && <span className="chip border border-ai/60 text-aifg bg-ai/10">✦ Recommended</span>}
                      {p.pareto && <span className="chip border border-line text-fg2" title="No other plan is better on every measure">Pareto-optimal</span>}
                      {isActive && <span className="chip border border-ok/60 text-okfg bg-ok/10">✓ Running</span>}
                      {p.status === "superseded" && <span className="chip border border-line text-dim">superseded</span>}
                    </div>
                  </div>
                  <div className="text-center">
                    <ConfRing value={p.confidence?.score || 0} color={PLAN_COLORS[k]} />
                    <div className="text-[12px] text-dim -mt-0.5">confidence</div>
                  </div>
                </div>

                <ConfStack c={p.confidence} color={PLAN_COLORS[k]} />
                {p.recommended && (
                  <p className="text-[13px] rounded-lg bg-ai/10 border border-ai/30 px-2.5 py-1.5">
                    <b className="text-aifg">Why this one:</b> {(p.pros || [])[0] || "best weighted balance"}
                    {p.pareto ? ", and no other plan beats it on every measure" : ""}. Weakest point: {String(p.confidence?.weakest || "").replace(/_/g, " ")}.
                  </p>
                )}

                <table className="w-full text-[13.5px]">
                  <tbody>
                    {KPI_ROWS.filter(([, key]) => PRIMARY.has(key)).map(([label, key, fmt]) => (
                      <tr key={key} className="border-t border-line/70">
                        <td className="py-1.5 text-dim">{label}</td>
                        <td className={`py-1.5 text-right num ${plans.length > 1 && (p.kpis?.[key] ?? 0) === best[key] ? "text-ok font-bold" : ""}`}>{fmt(p.kpis)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <details className="text-[12.5px] -mt-1">
                  <summary className="cursor-pointer text-dim hover:text-fg">More figures</summary>
                  <table className="w-full mt-1">
                    <tbody>
                      {KPI_ROWS.filter(([, key]) => !PRIMARY.has(key)).map(([label, key, fmt]) => (
                        <tr key={key} className="border-t border-line/60">
                          <td className="py-1 text-dim">{label}</td>
                          <td className={`py-1 text-right num ${plans.length > 1 && (p.kpis?.[key] ?? 0) === best[key] ? "text-ok" : ""}`}>{fmt(p.kpis)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </details>

                <p className="text-[13.5px] text-fg leading-snug">{p.explanation}</p>
                <div className="grid grid-cols-2 gap-3 text-[12.5px]">
                  <ul className="space-y-1">{(p.pros || []).map((x: string) => <li key={x} className="text-okfg"><span className="text-ok">+</span> {x}</li>)}</ul>
                  <ul className="space-y-1">{(p.cons || []).map((x: string) => <li key={x} className="text-warnfg"><span className="text-warn">−</span> {x}</li>)}</ul>
                </div>

                <button className="text-left text-[12.5px] text-act hover:underline" onClick={() => setExpanded(expanded === p.id ? null : p.id)} aria-expanded={expanded === p.id}>
                  {expanded === p.id ? "Hide the actions and costs" : "Show the actions and costs"}
                </button>
                {expanded === p.id && (
                  <div className="space-y-2 slide-in">
                    <ul className="text-[11.5px] space-y-1 max-h-48 overflow-auto scroll-thin pr-1">
                      {p.actions.map((a: any, i: number) => (
                        <li key={i} className="flex gap-1.5"><span className={`chip !px-1.5 border border-line ${a.type === "cancel" ? "text-warn" : a.type === "crew_reserve" ? "text-act" : "text-dim"}`}>{a.type.replace("_", " ")}</span><span className="text-fg2">{a.detail}</span></li>
                      ))}
                    </ul>
                    <table className="w-full text-[11.5px]">
                      <tbody>
                        {Object.entries(p.cost_breakdown || {}).map(([kk, v]: any) => (
                          <tr key={kk} className="border-t border-line/50"><td className="py-0.5 text-dim">{kk}</td><td className={`py-0.5 text-right num ${v < 0 ? "text-ok" : ""}`}>{inr(v)}</td></tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                <div className="mt-auto pt-1">
                  {awaiting ? (
                    <button className={`btn w-full ${p.recommended ? "btn-ok" : ""}`} disabled={!!busy || !canDecide} title={canDecide ? undefined : "Only a controller or supervisor can approve"} onClick={() => { const body = withAuthority(p.strategy, { action: "approve", plan_id: p.id, reason: p.recommended ? "AI recommendation accepted" : "Controller override" }); if (body) decide(body, p.id); }}>
                      {busy === p.id ? "Approving…" : payload.countersign?.plan_id === p.id ? `Countersign plan ${p.label} (supervisor)` : p.recommended ? `Approve plan ${p.label} and notify travellers` : `Approve plan ${p.label} instead`}
                    </button>
                  ) : (
                    <div className="text-[13px] text-dim text-center">{isActive ? "Approved and running. Travellers have been told." : String(p.status).replace("_", " ")}</div>
                  )}
                </div>
              </div>
            );
          })}
        </div>

        {/* right rail: radar, weights, protect, ask */}
        <div className="space-y-3">
          <div className="rounded-xl border border-line p-3">
            <div className="panel-h">How the plans compare</div>
            <p className="text-[12px] text-dim mb-1">Further from the centre is better. No plan wins on every axis.</p>
            <Radar plans={plans} />
            <div className="flex justify-center gap-3 text-[11px]">
              {plans.map((p, k) => <span key={p.id} style={{ color: PLAN_COLORS[k] }}>■ {p.label} {p.title}</span>)}
            </div>
          </div>

          {awaiting && canDecide && (
            <div className="rounded-xl border border-line p-3 space-y-2">
              <div className="panel-h">Your priorities</div>
              {Object.keys(weights).map((w) => (
                <div key={w} className="flex items-center gap-2 text-[12px]">
                  <span className="w-20 capitalize text-dim">{w === "ops" ? "crew & ops" : w === "co2" ? "CO₂" : w}</span>
                  <input type="range" aria-label={`Weight for ${w === "ops" ? "crew and operations" : w}`} min={0} max={80} value={weights[w]} onChange={(e) => setWeights({ ...weights, [w]: Number(e.target.value) })} className="flex-1" />
                  <span className="num w-8 text-right">{weights[w]}</span>
                </div>
              ))}
              <div className="panel-h pt-1">Flights that must not be cancelled</div>
              <div className="flex flex-wrap gap-1.5 max-h-24 overflow-auto scroll-thin">
                {candidates.map((t: any) => (
                  <button key={t.id} onClick={() => setProtect((p) => (p.includes(t.id) ? p.filter((x) => x !== t.id) : [...p, t.id]))}
                    className={`chip border ${protect.includes(t.id) ? "border-act/70 bg-act/15 text-actfg" : "border-line text-dim"}`}>
                    {t.number} {t.origin}→{t.dest}
                  </button>
                ))}
              </div>
              <button className="btn btn-primary w-full" disabled={!!busy} onClick={replan} title="Shortcut: M">
                {busy === "modify" ? "Re-planning…" : <>↻ Re-plan with my constraints <kbd className="kbd !text-[11px] !bg-transparent">M</kbd></>}
              </button>
              <div className="flex gap-2">
                <input value={reason} onChange={(e) => setReason(e.target.value)} aria-label="Reason for rejecting, kept in the audit trail" name="reject-reason" autoComplete="off" placeholder="Reason for the audit trail…" className="flex-1 rounded-lg bg-ink border border-line px-2 py-1.5 text-[12px]" />
                <button className="btn btn-danger" disabled={!!busy || !canReject} title={canReject ? "Shortcut: R" : "Rejecting every plan needs a supervisor"} onClick={reject}>Reject plans</button>
              </div>
            </div>
          )}

          <div className="rounded-xl border border-line p-3">
            <div className="panel-h mb-2">Ask AEGIS why</div>
            <div className="space-y-2 max-h-56 overflow-auto scroll-thin text-[12.5px] pr-1">
              {chat.map((c, i) => (
                <div key={i} className="space-y-1">
                  <div className="text-act">{c.q}</div>
                  <div className="text-fg bg-ai/5 border border-ai/25 rounded-lg p-2">{c.a}{c.src && c.src !== "rules" && <span className="text-ai text-[11px]"> ✦</span>}</div>
                </div>
              ))}
            </div>
            <div className="flex flex-wrap gap-1.5 my-2">
              {["Why not plan A?", "Why not plan B?", "How confident is the recommendation?", "What happens to crew?"].map((s) => (
                <button key={s} className="chip border border-line text-dim hover:text-fg" onClick={() => ask(s)}>{s}</button>
              ))}
            </div>
            <form onSubmit={(e) => { e.preventDefault(); ask(q); }} className="flex gap-2">
              <input value={q} onChange={(e) => setQ(e.target.value)} id="ask-aegis" aria-label="Ask AEGIS about the trade-offs" name="ask-aegis" autoComplete="off" placeholder="For example, why not plan B…" className="flex-1 rounded-lg bg-ink border border-line px-2 py-1.5 text-[12px]" />
              <button className="btn" disabled={busy === "ask"}>{busy === "ask" ? "…" : "Ask"}</button>
            </form>
          </div>
        </div>
      </div>

      <div className="grid 2xl:grid-cols-2 gap-4">
        <WhatIf d={d} onError={onError} />
        {plans.length > 1 && <PlanCompare plans={plans} onError={onError} />}
      </div>
    </div>
  );
}
