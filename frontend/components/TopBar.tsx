"use client";
import { useState } from "react";
import { post } from "@/lib/api";
import { hhmm, inr, n } from "@/lib/format";
import ThemeToggle from "./ThemeToggle";
import { SCENARIO_ICON } from "./icons";
import { UserMenu } from "./SignIn";
import { useAuth } from "@/lib/auth";
import { useAutoClear } from "@/lib/useAutoClear";
import { Bell, BellOff, Clapperboard, Keyboard, Pause, Play, RotateCcw } from "lucide-react";

/* ------------------------------------------------------------------ header KPI strip: stays in view while scrolling */
function KpiStrip({ live }: { live: any }) {
  const k = live.kpis || {};
  const open = (Object.values(live.disruptions || {}) as any[]).filter((d) => !["resolved", "rejected"].includes(d.status));
  const pax = open.reduce((a, d) => a + (live.impacts?.[d.id]?.pax_affected || 0), 0);
  const manual = (k.manual_baseline_min ?? 45) * 60;
  const items: [string, string, string?][] = [
    ["Open events", n(open.length), open.length ? "text-caution" : undefined],
    ["Passengers affected", n(pax)],
    ["Decision time", k.avg_decision_secs != null ? `${Math.round(k.avg_decision_secs)} s` : "—", k.avg_decision_secs != null ? "text-ok" : undefined],
    ["By hand", `${Math.round(manual / 60)} min`],
    ["Saved", inr(k.savings || 0), k.savings ? "text-ok" : undefined],
    ["Travellers told", n(k.notified || 0)],
    ["Self-service", n(k.self_service || 0)],
  ];
  return (
    <dl className="hidden lg:flex items-center gap-x-5 border-t border-line/70 mx-auto max-w-[1680px] px-5 py-1.5 text-[12.5px]" aria-label="Key figures">
      {items.map(([label, value, tone]) => (
        <div key={label} className="flex items-baseline gap-1.5">
          <dt className="text-dim">{label}</dt>
          <dd className={`num text-[14px] ${tone || "text-fg"}`}>{value}</dd>
        </div>
      ))}
      {k.avg_decision_secs != null && (
        <div className="flex items-center gap-2 ml-auto" title="AEGIS decision time against the manual baseline">
          <span className="text-dim">vs manual</span>
          <span className="h-1.5 w-28 rounded bg-track overflow-hidden"><span className="block h-full bg-ok" style={{ width: `${Math.max(2, Math.min(100, (100 * k.avg_decision_secs) / manual))}%` }} /></span>
          <span className="num text-okfg">{Math.round(manual / Math.max(1, k.avg_decision_secs))}× faster</span>
        </div>
      )}
    </dl>
  );
}

/* ------------------------------------------------------------------ header: identity + system state + clock */
export function TopBar({ live, onError, onHelp, alerts }: { live: any; onError: (e: string) => void; onHelp: () => void; alerts?: { muted: boolean; toggleMute: () => void } }) {
  const llm = live.snap?.llm;
  const auth = useAuth();
  const canRun = auth.can("controller");
  const run = async (fn: () => Promise<any>) => {
    try {
      await fn();
    } catch (e: any) {
      onError(e.message || String(e));
    }
  };
  // a clock shows the minute that has started (no rounding up); the next-day marker is set apart from the time
  const [time, day] = hhmm(Math.floor(live.simNow)).split("+");
  return (
    <header className="sticky top-0 z-40 border-b border-line bg-ink/92 backdrop-blur">
      <div className="mx-auto max-w-[1680px] px-5 py-3 min-h-16 flex flex-wrap items-center gap-x-4 2xl:gap-x-6 gap-y-2">
        <div className="flex items-baseline gap-3">
          <h1 className="display text-[22px] font-bold tracking-tight text-fg">AEGIS</h1>
          <span className="text-dim text-[14px] whitespace-nowrap hidden sm:inline lg:hidden xl:inline">Operations control, Delhi</span>
        </div>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px]">
          <span className="flex items-center gap-1.5" title={live.connected ? "Receiving live updates" : "No connection to the AEGIS server"}>
            <span className={`h-2 w-2 rounded-full ${live.connected ? "bg-ok" : "bg-warn blink"}`} />
            <span className={live.connected ? "text-okfg" : "text-warnfg"}>{live.connected ? "Live" : "Offline"}</span>
          </span>
          <span className="flex items-center gap-1.5" title={llm?.enabled ? `Gemini ${llm.model_fast} / ${llm.model_pro}` : "No Gemini key: AEGIS uses its built-in rules"}>
            <span className={llm?.enabled ? "text-ai" : "text-dim"}>✦</span>
            <span className={llm?.enabled ? "text-aifg" : "text-dim"}>{llm?.enabled ? "Gemini reasoning" : "Rules only"}</span>
          </span>
          <span className="hidden 2xl:inline text-dim">{live.snap?.orchestrator === "langgraph" ? "LangGraph agents" : "Agent runner"}</span>
        </div>

        <div className="ml-auto flex flex-wrap items-center gap-1 2xl:gap-2">
          <div className="flex items-center gap-1 rounded-lg border border-line bg-panel pl-3 pr-1 py-1" title="Simulation clock (IST)">
            <span className="num text-[20px] text-fg whitespace-nowrap shrink-0">
              {time}
              {day && <span className="ml-1 text-[12px] text-dim" title={`${day} day${day === "1" ? "" : "s"} after the start of the simulation`}>+{day}</span>}
            </span>
            <button className="btn btn-ghost !px-2 !py-1 shrink-0" disabled={!canRun} aria-label={live.paused ? "Resume clock" : "Pause clock"} title={canRun ? "Pause or resume (Space)" : "Needs a controller"}
              onClick={() => run(() => live.setClock({ action: live.paused ? "resume" : "pause" }))}>
              {live.paused ? <Play size={15} aria-hidden="true" /> : <Pause size={15} aria-hidden="true" />}
            </button>
            <select aria-label="Clock speed" disabled={!canRun} className="bg-panel text-fg2 text-[13px] pr-1 rounded" value={String(live.rate)}
              onChange={(e) => run(() => live.setClock({ action: "rate", rate: Number(e.target.value) }))}>
              {[0, 0.25, 0.5, 1, 2, 4].map((r) => <option key={r} value={String(r)} className="bg-panel">{r}× speed</option>)}
            </select>
          </div>
          {alerts && (
            <button className="btn btn-ghost !px-2.5" onClick={alerts.toggleMute} aria-pressed={!alerts.muted}
              aria-label={alerts.muted ? "Turn on alert sounds and browser notifications" : "Mute alert sounds"}
              title={alerts.muted ? "Alerts are silent. Click for sound and desktop notifications" : "Alert sounds on"}>
              {alerts.muted ? <BellOff size={16} aria-hidden="true" /> : <Bell size={16} aria-hidden="true" className="text-act" />}
            </button>
          )}
          <button className="btn btn-ghost !px-2.5" onClick={onHelp} aria-label="Keyboard shortcuts" title="Keyboard shortcuts (?)"><Keyboard size={16} aria-hidden="true" /></button>
          <ThemeToggle compact />
          {auth.can("supervisor") && <button className="btn btn-ghost" onClick={() => { if (window.confirm("Reset the day? This clears every event, plan and notification.")) run(() => post("/api/reset")); }} aria-label="Reset the day" title="Clear all events and start the day again (supervisor)"><RotateCcw size={15} aria-hidden="true" /> Reset</button>}
          <UserMenu />
        </div>
      </div>
      <KpiStrip live={live} />
    </header>
  );
}

/* ------------------------------------------------------------------ simulate an event (the feed perturbations) */
const EVENTS = [
  { key: "storm", name: "Thunderstorm", where: "Delhi airport", path: "/api/scenarios/thunderstorm_del/inject" },
  { key: "fog", name: "Dense fog", where: "Delhi airport", path: "/api/scenarios/low_visibility_del/inject" },
  { key: "signal", name: "Signal failure", where: "Delhi to Agra rail", path: "/api/scenarios/signal_failure_agc/inject" },
  { key: "flood", name: "Runway flooding", where: "Delhi airport", path: "/api/scenarios/runway_flood_del/inject" },
  { key: "engine", name: "Engine fault", where: "One Delhi A320", path: "/api/scenarios/engine_fault_del/inject" },
  { key: "flights", name: "Departures late", where: "Flight status feed", path: "/api/scenarios/departures_late_del/inject" },
  { key: "trains", name: "Trains late", where: "Train status feed", path: "/api/scenarios/trains_late_ndls_cnb/inject" },
  { key: "drift", name: "Slow sensor drift", where: "Delhi to Jaipur rail", path: "/api/scenarios/slow_drift_jp/inject" },
];
const UPDATES = [
  { key: "early", name: "Storm clears early", path: "/api/updates/storm_clears_early", needs: "weather" },
  { key: "ext", name: "Storm lasts longer", path: "/api/updates/storm_extends", needs: "weather" },
  { key: "cable", name: "Field report: cable damage", path: "/api/updates/repair_extended", needs: "signal" },
];

export function ScenarioPanel({ live, onError, onDemo, demoRunning }: { live: any; onError: (e: string) => void; onDemo: () => void; demoRunning: boolean }) {
  const [busy, setBusy] = useState<string | null>(null);
  const canRun = useAuth().can("controller");
  const run = async (key: string, path: string) => {
    setBusy(key);
    try {
      await post(path);
    } catch (e: any) {
      onError(e.message || String(e));
    } finally {
      setTimeout(() => setBusy(null), 500);
    }
  };
  const open = (Object.values(live.disruptions || {}) as any[]).filter((d) => !["resolved", "rejected"].includes(d.status));
  const hasStorm = open.some((d) => d.kind === "weather");
  const hasSignal = open.some((d) => d.reason_key === "signal");
  return (
    <section className="panel p-4" aria-labelledby="sim-h">
      <div className="flex items-center justify-between gap-2">
        <h2 id="sim-h" className="panel-h">Simulate an event</h2>
        <button className="btn btn-ai !py-1 !px-2.5 text-[13px]" onClick={onDemo} disabled={!canRun} title={canRun ? "Play the four-minute demo with captions (D)" : "Needs a controller"}>
          <Clapperboard size={14} aria-hidden="true" /> {demoRunning ? "Stop demo" : "Guided demo"}
        </button>
      </div>
      <p className="text-[13px] text-dim mt-0.5 mb-3">{canRun ? "Each one disturbs a live feed. AEGIS has to notice it on its own." : "Viewers can watch; a controller runs the scenarios."}</p>
      <div className="grid grid-cols-2 gap-2">
        {EVENTS.map((e) => {
          const Icon = SCENARIO_ICON[e.key];
          return (
          <button key={e.key} disabled={!!busy || !canRun || demoRunning} onClick={() => run(e.key, e.path)}
            className="text-left rounded-lg border border-[rgba(238,90,95,.35)] bg-[rgba(238,90,95,.06)] px-3 py-2.5 hover:bg-[rgba(238,90,95,.14)] hover:border-[rgba(238,90,95,.6)] transition-colors disabled:opacity-50">
            <Icon size={20} strokeWidth={1.8} aria-hidden="true" className="text-warn" />
            <span className="block font-bold text-[14px] mt-1.5">{busy === e.key ? "Sending…" : e.name}</span>
            <span className="block text-[12px] text-dim">{e.where}</span>
          </button>
          );
        })}
      </div>
      <h3 className="panel-h mt-4 mb-1.5">New information</h3>
      <div className="flex flex-col gap-1">
        {UPDATES.map((u) => {
          const relevant = u.needs === "weather" ? hasStorm : hasSignal;
          return (
            <button key={u.key} disabled={!!busy || !relevant || !canRun || demoRunning} onClick={() => run(u.key, u.path)}
              title={relevant ? "AEGIS will re-plan with this information" : u.needs === "weather" ? "Needs an active thunderstorm" : "Needs an active signal failure"}
              className="btn btn-ghost !justify-start !px-2 !py-1.5 text-[13px] !font-normal disabled:!opacity-35">
              <span className="text-act">↻</span> {busy === u.key ? "Sending…" : u.name}
            </button>
          );
        })}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ the flight-phase rail: Detect → Decide → Notify */
export function PhaseRail({ live, onOpen }: { live: any; onOpen: (tab: string) => void }) {
  const k = live.kpis || {};
  const ds = (Object.values(live.disruptions || {}) as any[]);
  const open = ds.filter((d) => !["resolved", "rejected"].includes(d.status));
  const working = open.some((d) => ["detecting", "detected", "analysing", "planning", "executing", "replanning"].includes(d.status));
  const waiting = open.filter((d) => d.status === "awaiting_approval").length;
  const imps = Object.values(live.impacts || {}) as any[];
  const flights = imps.reduce((a, i) => a + (i.flights_affected || 0), 0);
  const trains = imps.reduce((a, i) => a + (i.trains_affected || 0), 0);
  const pax = imps.reduce((a, i) => a + (i.pax_affected || 0), 0);
  const counts = live.snap?.counts;
  const decided = k.avg_decision_secs != null;
  const notified = k.notified || 0;

  type Step = { n: number; title: string; state: "idle" | "work" | "wait" | "done"; big: string; line: string; sub?: string; tab: string };
  const steps: Step[] = [
    {
      n: 1, title: "Detect", tab: "impact",
      state: open.length ? (working ? "work" : "done") : "idle",
      big: open.length ? `${open.length} ${open.length === 1 ? "event" : "events"}` : "All clear",
      line: open.length ? `${flights} flights and ${trains} trains hit, ${n(pax)} passengers` : counts ? `Watching ${counts.flights} flights, ${counts.trains} trains and ${n(counts.passengers)} passengers` : "Connecting…",
      sub: open.length ? "Weather, flight status and track sensors" : "Weather, flight status and track sensors are normal",
    },
    {
      n: 2, title: "Decide", tab: "plans",
      state: waiting ? "wait" : decided ? "done" : open.length ? "work" : "idle",
      big: waiting ? `${waiting} waiting for you` : decided ? `${Math.round(k.avg_decision_secs)} s to decide` : open.length ? "Building plans" : "No decision needed",
      line: decided ? `About ${k.manual_baseline_min ?? 45} min by hand. ${k.savings ? `${inr(k.savings)} saved versus reacting late.` : ""}` : waiting ? "Compare the recovery plans and approve one" : "AEGIS proposes plans; you approve",
    },
    {
      n: 3, title: "Notify", tab: "comms",
      state: notified ? "done" : decided ? "work" : "idle",
      big: notified ? `${n(notified)} travellers told` : "Nobody to notify yet",
      line: notified ? `${k.reaccommodation_pct != null ? `${k.reaccommodation_pct}% rebooked the same day, ` : ""}${k.self_service || 0} chose for themselves` : "Personal messages in six languages after you approve",
    },
  ];
  const tone = {
    idle: { ring: "border-line", dot: "bg-track text-dim", big: "text-fg" },
    work: { ring: "border-act/60", dot: "bg-act text-ink", big: "text-fg" },
    wait: { ring: "border-caution glow", dot: "bg-caution text-ink", big: "text-caution" },
    done: { ring: "border-ok/50", dot: "bg-ok text-ink", big: "text-fg" },
  };
  return (
    <nav aria-label="Disruption workflow" className="grid md:grid-cols-3 gap-3">
      {steps.map((s, i) => {
        const t = tone[s.state];
        return (
          <button key={s.n} onClick={() => onOpen(s.tab)}
            className={`relative text-left rounded-xl border ${t.ring} bg-panel px-4 py-3 hover:bg-panel2 transition-colors`}>
            <div className="flex items-center gap-2.5">
              <span className={`display h-6 w-6 rounded-full grid place-items-center text-[13px] font-bold ${t.dot}`}>{s.state === "done" ? "✓" : s.n}</span>
              <span className="font-bold text-[15px]">{s.title}</span>
              {s.state === "work" && <span className="text-[12px] text-act">in progress</span>}
              {s.state === "wait" && <span className="text-[12px] text-caution">your turn</span>}
            </div>
            <div className={`num text-[24px] leading-tight mt-2 ${t.big}`}>{s.big}</div>
            <div className="text-[13px] text-dim mt-0.5 leading-snug">{s.line}</div>
            {i < 2 && <span aria-hidden className="hidden md:block absolute -right-[11px] top-1/2 -translate-y-1/2 z-10 text-dim text-[14px]">›</span>}
          </button>
        );
      })}
    </nav>
  );
}

export function Toast({ msg, onClose }: { msg: string | null; onClose: () => void }) {
  useAutoClear(msg, onClose);
  if (!msg) return null;
  return (
    <div role="status" className="fixed bottom-5 left-1/2 -translate-x-1/2 z-50 rounded-xl border border-warn/60 bg-panel px-4 py-2.5 text-[14px] text-warnfg shadow-2xl slide-in max-w-[640px]">
      {msg}
    </div>
  );
}
