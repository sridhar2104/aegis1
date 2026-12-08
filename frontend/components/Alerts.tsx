"use client";
import { useEffect, useRef, useState } from "react";
import { Headset, Siren, WifiOff, X } from "lucide-react";
import { elapsed } from "@/lib/actions";
import { EventIcon } from "./icons";

/** Ticks once a second so countdowns re-render. */
export function useNow(ms = 1000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const iv = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(iv);
  }, [ms]);
  return now;
}

/** Full-width banner while the backend link is down (after a short grace period, so a reload doesn't flash it). */
export function ConnectionBanner({ connected }: { connected: boolean }) {
  const [show, setShow] = useState(false);
  useEffect(() => {
    if (connected) return setShow(false);
    const t = setTimeout(() => setShow(true), 2500);
    return () => clearTimeout(t);
  }, [connected]);
  if (!show) return null;
  return (
    <div role="alert" className="border-b border-warn/50 bg-warn/10 text-warnfg">
      <div className="mx-auto max-w-[1680px] px-5 py-2 flex items-center gap-2.5 text-[14px]">
        <WifiOff size={16} aria-hidden="true" className="text-warn shrink-0" />
        <b>Reconnecting to the AEGIS server…</b>
        <span className="text-dim hidden sm:inline">Figures on screen may be out of date. Check the backend is running on port 8000.</span>
        <span className="ml-auto h-2 w-2 rounded-full bg-warn blink" aria-hidden="true" />
      </div>
    </div>
  );
}

/** Travellers who asked for a person and have no answer yet: only someone here can reply to them. */
export function HelpDeskBanner({ waiting, onOpen }: { waiting: number; onOpen: () => void }) {
  if (!waiting) return null;
  return (
    <div role="status" className="border-b border-act/50 bg-act/10">
      <div className="mx-auto max-w-[1680px] px-5 py-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[14px]">
        <Headset size={17} aria-hidden="true" className="text-actfg shrink-0" />
        <b className="text-actfg">{waiting === 1 ? "1 traveller is waiting" : `${waiting} travellers are waiting`} for a person to reply</b>
        <button className="btn !py-1 ml-auto" onClick={onOpen}>Open help desk</button>
      </div>
    </div>
  );
}

/**
 * The one attention moment: every disruption waiting for the controller, with a live timer since detection.
 * Also mirrors the wait into the browser tab title so it is visible from another tab.
 */
export function ApprovalBanner({ live, onReview }: { live: any; onReview: (did: string) => void }) {
  const now = useNow();
  const [dismissed, setDismissed] = useState<Record<string, boolean>>({});
  const baseTitle = useRef<string | null>(null);
  const waiting = (Object.values(live.disruptions || {}) as any[])
    .filter((d) => d.status === "awaiting_approval")
    .sort((a, b) => (a.detected_ts || 0) - (b.detected_ts || 0));
  const visible = waiting.filter((d) => !dismissed[`${d.id}:${d.revision}`]);

  useEffect(() => {
    if (baseTitle.current === null) baseTitle.current = document.title;
    const base = baseTitle.current;
    document.title = waiting.length ? `(${waiting.length}) Decision needed · ${base}` : base;
  }, [waiting.length]);

  if (!visible.length) return null;
  return (
    <div role="region" aria-label="Decisions waiting" className="border-b border-caution/60 bg-caution/10 glow-band">
      <div className="mx-auto max-w-[1680px] px-5 py-2 flex flex-col gap-1.5">
        {visible.map((d) => {
          const p = live.plans?.[d.id]?.plans?.find((x: any) => x.recommended);
          return (
            <div key={d.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[14px]">
              <Siren size={17} aria-hidden="true" className="text-caution shrink-0 blink-slow" />
              <b className="text-cautionfg">Decision needed</b>
              <span className="num text-[18px] text-caution" aria-label={`${elapsed(d.detected_ts, now)} since detection`}>{elapsed(d.detected_ts, now)}</span>
              <span className="text-dim">since detection</span>
              <span className="flex items-center gap-1.5 min-w-0 text-fg">
                <EventIcon d={d} size={15} className="text-fg2 shrink-0" />
                <span className="truncate">{d.title}{d.revision > 1 ? `, revision ${d.revision}` : ""}</span>
              </span>
              {p && <span className="text-dim hidden md:inline">AEGIS recommends <b className="text-aifg">{p.label} · {p.title}</b></span>}
              <span className="ml-auto flex items-center gap-2">
                <span className="text-[12px] text-dim hidden lg:inline">Press <kbd className="kbd">A</kbd> to approve</span>
                <button className="btn !py-1 !border-caution/70 text-cautionfg" onClick={() => onReview(d.id)}>Review plans</button>
                <button className="btn btn-ghost !px-1.5 !py-1" aria-label="Hide this alert" title="Hide this alert"
                  onClick={() => setDismissed((x) => ({ ...x, [`${d.id}:${d.revision}`]: true }))}><X size={15} /></button>
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

type Toast = { id: string; tone: "warn" | "caution" | "ok" | "ai"; title: string; body: string; did?: string };
const TONE: Record<Toast["tone"], string> = {
  warn: "border-l-warn text-warnfg", caution: "border-l-caution text-cautionfg", ok: "border-l-ok text-okfg", ai: "border-l-ai text-aifg",
};
const MUTE_KEY = "aegis-alerts-muted";

/** Short tones: three for a decision, one for information. Silently skipped if audio is blocked. */
let audio: AudioContext | null = null;
function chime(urgent: boolean) {
  try {
    audio = audio || new AudioContext();
    const ctx = audio;
    (urgent ? [880, 660, 880] : [660]).forEach((f, i) => {
      const o = ctx.createOscillator();
      const g = ctx.createGain();
      const t = ctx.currentTime + i * 0.16;
      o.frequency.value = f;
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.12, t + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.14);
      o.connect(g).connect(ctx.destination);
      o.start(t);
      o.stop(t + 0.15);
    });
  } catch {
    /* no audio device or autoplay policy */
  }
}

/**
 * Watches the live state for moments that need eyes: a new event, a decision waiting, an early failure warning,
 * a plan running. Shows a toast; with sound on, also chimes and, when the tab is hidden, raises a browser notification.
 */
export function useEventAlerts(live: any) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [muted, setMuted] = useState(true);
  const mutedRef = useRef(true);
  const seen = useRef<Set<string> | null>(null);
  useEffect(() => {
    mutedRef.current = localStorage.getItem(MUTE_KEY) !== "0";
    setMuted(mutedRef.current);
  }, []);

  const push = (t: Toast, urgent = false) => {
    setToasts((xs) => [t, ...xs.filter((x) => x.id !== t.id)].slice(0, 4));
    setTimeout(() => setToasts((xs) => xs.filter((x) => x.id !== t.id)), urgent ? 15000 : 8000);
    if (mutedRef.current) return;
    chime(urgent);
    if (document.hidden && "Notification" in window && Notification.permission === "granted") new Notification(`AEGIS · ${t.title}`, { body: t.body, tag: t.id });
  };

  useEffect(() => {
    if (!live.snap) return;
    const ds = Object.values(live.disruptions || {}) as any[];
    const keys: [string, any][] = [
      ...ds.filter((d) => d.severity).map((d): [string, any] => [`d:${d.id}`, d]),
      ...ds.filter((d) => d.status === "awaiting_approval").map((d): [string, any] => [`a:${d.id}:${d.revision}`, d]),
      ...(live.predictions || []).map((p: any): [string, any] => [`p:${p.asset_id}`, p]),
      ...(live.lastExec ? [[`x:${live.lastExec.plan_id}`, live.lastExec] as [string, any]] : []),
    ];
    if (!seen.current) { // first look after load: what is already there is not news
      seen.current = new Set(keys.map(([k]) => k));
      return;
    }
    for (const [k, v] of keys) {
      if (seen.current.has(k)) continue;
      seen.current.add(k);
      if (k.startsWith("d:")) push({ id: k, tone: v.severity === "critical" || v.severity === "high" ? "warn" : "caution", title: "New disruption detected", body: `${v.title} (${v.severity})`, did: v.id });
      else if (k.startsWith("a:")) push({ id: k, tone: "caution", title: "Decision needed", body: `Recovery plans are ready for ${v.title}`, did: v.id }, true);
      else if (k.startsWith("p:")) push({ id: k, tone: "ai", title: "Early warning", body: `${v.name}: failure expected in about ${v.eta_s} s` });
      else push({ id: k, tone: "ok", title: "Plan running", body: `${v.label} · ${v.title} approved; travellers are being told`, did: v.disruption_id });
    }
  }, [live.snap, live.disruptions, live.predictions, live.lastExec]);

  const toggleMute = () => {
    mutedRef.current = !mutedRef.current;
    setMuted(mutedRef.current);
    localStorage.setItem(MUTE_KEY, mutedRef.current ? "1" : "0");
    if (!mutedRef.current) {
      chime(false); // also unlocks audio: this click is the user gesture browsers require
      if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
    }
  };
  return { toasts, muted, toggleMute, dismiss: (id: string) => setToasts((xs) => xs.filter((x) => x.id !== id)) };
}

export function ToastStack({ alerts, onReview }: { alerts: ReturnType<typeof useEventAlerts>; onReview: (did: string) => void }) {
  return (
    <div className="fixed right-4 top-20 z-50 flex w-[min(380px,calc(100vw-2rem))] flex-col gap-2" role="region" aria-label="Alerts" aria-live="polite">
      {alerts.toasts.map((t) => (
        <div key={t.id} className={`panel-raised !rounded-xl border-l-4 px-3.5 py-2.5 slide-in ${TONE[t.tone]}`}>
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <div className="font-bold text-[14px]">{t.title}</div>
              <div className="text-[13px] text-fg2 leading-snug">{t.body}</div>
            </div>
            <button className="btn btn-ghost !px-1 !py-0.5" aria-label="Dismiss" onClick={() => alerts.dismiss(t.id)}><X size={14} /></button>
          </div>
          {t.did && <button className="btn !py-0.5 !px-2 mt-1.5 text-[12px]" onClick={() => { onReview(t.did!); alerts.dismiss(t.id); }}>Open</button>}
        </div>
      ))}
    </div>
  );
}

export const SHORTCUTS: [string, string][] = [
  ["A", "Approve the recommended plan for the selected event"],
  ["M", "Re-plan with your priorities and protected flights"],
  ["R", "Reject every plan (supervisor)"],
  ["C", "Jump to the plan comparison"],
  ["1 – 9", "Switch workspace tab"],
  ["J / K", "Next / previous event"],
  ["/", "Ask AEGIS why"],
  ["Space", "Pause or resume the clock"],
  ["D", "Start or stop the guided demo"],
  ["?", "Show or hide this list"],
  ["Esc", "Close dialogs"],
];

export function ShortcutHelp({ open, onClose }: { open: boolean; onClose: () => void }) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/50 p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-labelledby="kb-h" className="panel-raised w-full max-w-md p-5 slide-in" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between mb-3">
          <h2 id="kb-h" className="font-bold text-[16px]">Keyboard shortcuts</h2>
          <button className="btn btn-ghost !px-1.5 !py-1" onClick={onClose} aria-label="Close"><X size={16} /></button>
        </div>
        <table className="w-full text-[14px]">
          <tbody>
            {SHORTCUTS.map(([k, v]) => (
              <tr key={k} className="border-t border-line/70">
                <td className="py-2 pr-4 whitespace-nowrap">{k.split(" / ").map((x, i) => <span key={x}>{i > 0 && " / "}<kbd className="kbd">{x}</kbd></span>)}</td>
                <td className="py-2 text-fg2">{v}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="text-[12.5px] text-dim mt-3">Shortcuts are off while you type in a text box.</p>
      </div>
    </div>
  );
}
