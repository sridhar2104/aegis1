"use client";
import { useState } from "react";
import { hhmm } from "@/lib/format";
import { EventIcon } from "./icons";

const STATUS_WORDS: Record<string, [string, string]> = {
  detecting: ["AEGIS is analysing", "text-act"], detected: ["AEGIS is analysing", "text-act"], analysing: ["AEGIS is analysing", "text-act"],
  planning: ["Building recovery plans", "text-act"], replanning: ["Re-planning", "text-act"], executing: ["Carrying out the plan", "text-act"],
  awaiting_approval: ["Waiting for your approval", "text-caution"], recovering: ["Plan running", "text-ok"],
  resolved: ["Resolved", "text-dim"], rejected: ["Handled manually", "text-dim"], closing: ["Closing", "text-dim"],
};
const SEVERITY: Record<string, string> = { critical: "text-warn", high: "text-caution", medium: "text-cautionfg", low: "text-dim" };

export function DisruptionList({ live, selected, onSelect }: { live: any; selected: string | null; onSelect: (id: string) => void }) {
  const ds = (Object.values(live.disruptions || {}) as any[]).sort((a, b) => (b.detected_ts || 0) - (a.detected_ts || 0));
  return (
    <section className="panel p-4" aria-labelledby="events-h">
      <h2 id="events-h" className="panel-h mb-2">Events</h2>
      {ds.length === 0 && <p className="text-[13px] text-dim py-2">No disruptions. Simulate one above and watch AEGIS pick it up from the feed.</p>}
      <ul className="divide-y divide-line max-h-[330px] overflow-auto scroll-thin -mx-1">
        {ds.map((d) => {
          const [word, tone] = STATUS_WORDS[d.status] || [String(d.status || "").replace("_", " "), "text-dim"];
          const active = selected === d.id;
          return (
            <li key={d.id}>
              <button onClick={() => onSelect(d.id)} aria-current={active}
                className={`w-full text-left px-2 py-2.5 rounded-lg transition-colors ${active ? "bg-panel2 ring-1 ring-act/50" : "hover:bg-hover"}`}>
                <div className="flex gap-2.5">
                  <EventIcon d={d} size={18} strokeWidth={1.8} className="mt-0.5 shrink-0 text-fg2" />
                  <div className="min-w-0">
                    <div className="font-bold text-[14px] leading-snug">{d.title}</div>
                    <div className={`text-[13px] font-bold ${tone}`}>{word}{d.revision > 1 ? `, revision ${d.revision}` : ""}</div>
                    <div className="text-[12.5px] text-dim leading-snug mt-0.5">
                      {d.severity && <span className={`${SEVERITY[d.severity] || ""} capitalize`}>{d.severity}</span>}
                      {d.start != null && <span className="num">{d.severity ? ", " : ""}{hhmm(d.start)} to {hhmm((d.start || 0) + (d.est_duration || 0))}</span>}
                      {d.p90_duration ? <span> (could run to {hhmm((d.start || 0) + d.p90_duration)})</span> : null}
                    </div>
                  </div>
                </div>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

// the LangGraph workflow, in order; `agents` are the trace names each node writes under
const FLOW: { key: string; label: string; agents: string[] }[] = [
  { key: "sentinel", label: "Sentinel", agents: ["Sentinel"] },
  { key: "infra", label: "Infra triage", agents: ["Infra Triage"] },
  { key: "impact", label: "Impact", agents: ["Impact"] },
  { key: "planner", label: "Planner", agents: ["Planner", "Re-planner"] },
  { key: "critic", label: "Critic", agents: ["Critic"] },
  { key: "approval", label: "You approve", agents: ["Guardrail"] },
  { key: "execute", label: "Execute", agents: ["Orchestrator"] },
  { key: "comms", label: "Comms", agents: ["Comms"] },
];
const STEP_OF_STATUS: Record<string, number> = {
  detecting: 0, detected: 1, analysing: 2, planning: 3, replanning: 3, awaiting_approval: 5, executing: 6, closing: 5,
  recovering: 8, resolved: 8, rejected: 5,
};

/** The agent pipeline for one event: finished steps, the one working now, and where it waits for a person. */
function AgentFlow({ d, traces }: { d: any; traces: any[] }) {
  if (!d) return null;
  let at = STEP_OF_STATUS[d.status] ?? 0;
  // the newest trace for this event can be ahead of the status (e.g. the critic is scoring while status says planning)
  const last = traces.find((t) => t.disruption_id === d.id);
  const traced = last ? FLOW.findIndex((s) => s.agents.includes(last.agent)) : -1;
  if (at < 5 && traced > at && traced < 5) at = traced;
  const skipInfra = !d.work_order && at > 1;
  return (
    <ol className="flex flex-wrap items-center gap-y-1.5 mb-3" aria-label={`Agent pipeline for ${d.title}`}>
      {FLOW.map((s, i) => {
        const state = d.status === "rejected" && i >= 5 ? "stopped" : i === 1 && skipInfra ? "skipped" : i < at ? "done" : i === at ? (i === 5 ? "wait" : "work") : "todo";
        const tone = {
          done: "border-ok/50 text-okfg bg-ok/10", work: "border-act text-actfg bg-act/15 glow", wait: "border-caution text-caution bg-caution/10 glow",
          todo: "border-line text-dim", skipped: "border-line text-dim line-through opacity-60", stopped: "border-line text-dim opacity-60",
        }[state];
        return (
          <li key={s.key} className="flex items-center" aria-current={state === "work" || state === "wait" ? "step" : undefined}>
            <span className={`chip border !text-[11.5px] ${tone}`} title={state}>{state === "done" ? "✓ " : ""}{s.label}</span>
            {i < FLOW.length - 1 && <span aria-hidden="true" className="text-dim text-[11px] px-0.5">›</span>}
          </li>
        );
      })}
    </ol>
  );
}

export function TracePanel({ live, focus }: { live: any; focus?: string | null }) {
  const all = live.traces || [];
  const d = focus ? live.disruptions?.[focus] : null;
  const [mine, setMine] = useState(false);
  const traces = mine && d ? all.filter((t: any) => t.disruption_id === d.id) : all;
  return (
    <section className="panel p-4 flex flex-col xl:h-[560px]" aria-labelledby="trace-h">
      <div className="flex items-baseline justify-between mb-1">
        <h2 id="trace-h" className="panel-h">What the agents are doing</h2>
        <span className="text-[12px] text-dim">{traces.length} steps</span>
      </div>
      <AgentFlow d={d} traces={all} />
      <div className="flex items-center justify-between gap-2 mb-2">
        <p className="text-[12.5px] text-dim"><span className="text-ai">✦</span> marks a step reasoned by Gemini</p>
        {d && (
          <label className="flex items-center gap-1.5 text-[12px] text-dim cursor-pointer">
            <input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> This event only
          </label>
        )}
      </div>
      <ol className="flex-1 overflow-auto scroll-thin space-y-2.5 pr-1 max-h-[420px] xl:max-h-none">
        {traces.length === 0 && <li className="text-[13px] text-dim py-2">Watching weather, flight status and track sensors.</li>}
        {traces.map((t: any, i: number) => (
          <li key={i} className={`text-[13px] leading-snug border-l-2 pl-3 ${t.level === "error" ? "border-warn" : t.level === "warn" ? "border-caution" : t.source && t.source !== "rules" ? "border-ai/60" : "border-line"}`}>
            <div className="flex items-baseline gap-2">
              <span className="font-bold text-fg">{t.agent}</span>
              {t.source && t.source !== "rules" && <span className="text-ai text-[12px]" title={t.source}>✦</span>}
              <span className="num text-[11.5px] text-dim ml-auto">{new Date(t.ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</span>
            </div>
            <div className="text-fg2">{t.message}</div>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Spark({ values, nominal, bad }: { values: number[]; nominal: number; bad: boolean }) {
  if (!values || values.length < 2) return <div className="h-7" />;
  const lo = Math.min(...values, nominal);
  const hi = Math.max(...values, nominal);
  const span = hi - lo || 1;
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * 120},${28 - ((v - lo) / span) * 26 - 1}`).join(" ");
  const ny = 28 - ((nominal - lo) / span) * 26 - 1;
  return (
    <svg viewBox="0 0 120 28" className="w-[120px] h-7">
      <line x1="0" x2="120" y1={ny} y2={ny} style={{ stroke: "var(--color-track)" }} strokeDasharray="2 3" />
      <polyline points={pts} fill="none" style={{ stroke: bad ? "var(--color-warn)" : "var(--color-act)" }} strokeWidth="1.5" />
    </svg>
  );
}

export function AssetPanel({ live }: { live: any }) {
  const assets = live.assets || [];
  const pred: Record<string, any> = {};
  for (const p of live.predictions || []) pred[p.asset_id] = p;
  const warnings = live.predictions || [];
  return (
    <div className="space-y-3">
      {warnings.length > 0 && (
        <div role="status" className="rounded-xl border border-ai/60 bg-ai/10 px-3 py-2 text-[14px]">
          <b className="text-aifg">Early warning.</b> The Sentinel sees {warnings.length === 1 ? "an asset" : `${warnings.length} assets`} trending toward failure before any alarm has fired:
          <ul className="mt-1 space-y-0.5">
            {warnings.map((p: any) => (
              <li key={p.asset_id} className="text-fg2">
                <b className="text-fg">{p.name}</b>: {p.metric} at {p.deviation_pct}% of the alarm threshold, crossing in about <b className="num">{p.eta_s} s</b>
                {p.eta_sim_min ? <span className="text-dim"> (≈{p.eta_sim_min} sim min)</span> : null}. Trend fit R² {p.confidence}.
              </li>
            ))}
          </ul>
        </div>
      )}
    <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-2">
      {assets.map((a: any) => {
        const bad = a.mode === "degrading" || a.mode === "failed";
        const h = a.health_live ?? a.health;
        const p = pred[a.id];
        return (
          <div key={a.id} className={`rounded-xl border p-3 ${p ? "border-ai/60 bg-ai/5" : bad ? "border-warn/50 bg-warn/5" : "border-line"}`}>
            {p && <div className="chip border border-ai/60 text-aifg mb-1.5">Predicted failure in ~{p.eta_s} s</div>}
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-[12px] font-semibold truncate">{a.name}</div>
                <div className="text-[11px] text-dim num">{a.id} · {a.metric}</div>
              </div>
              <span className={`chip border ${a.mode === "failed" ? "border-warn/60 text-warnfg bg-warn/15 blink" : bad ? "border-caution/50 text-cautionfg" : a.mode === "repaired" ? "border-ok/50 text-okfg" : "border-line text-dim"}`}>{a.mode || "normal"}</span>
            </div>
            <div className="flex items-end justify-between mt-1.5">
              <Spark values={live.assetHist?.[a.id] || []} nominal={a.nominal} bad={bad} />
              <div className="text-right">
                <div className="num text-sm">{a.value ?? a.nominal}<span className="text-dim text-[11px]"> {a.unit}</span></div>
                <div className={`num text-[11px] ${h < 50 ? "text-warn" : h < 75 ? "text-caution" : "text-ok"}`}>health {h != null ? Math.round(h) : "—"}</div>
              </div>
            </div>
          </div>
        );
      })}
    </div>
    </div>
  );
}
