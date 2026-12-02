"use client";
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

export function TracePanel({ live }: { live: any }) {
  const traces = live.traces || [];
  return (
    <section className="panel p-4 flex flex-col xl:h-[560px]" aria-labelledby="trace-h">
      <div className="flex items-baseline justify-between mb-1">
        <h2 id="trace-h" className="panel-h">What the agents are doing</h2>
        <span className="text-[12px] text-dim">{traces.length} steps</span>
      </div>
      <p className="text-[12.5px] text-dim mb-2"><span className="text-ai">✦</span> marks a step reasoned by Gemini</p>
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
  return (
    <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-2">
      {assets.map((a: any) => {
        const bad = a.mode === "degrading" || a.mode === "failed";
        const h = a.health_live ?? a.health;
        return (
          <div key={a.id} className={`rounded-xl border p-3 ${bad ? "border-warn/50 bg-warn/5" : "border-line"}`}>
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
  );
}
