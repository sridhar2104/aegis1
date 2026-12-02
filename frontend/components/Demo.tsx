"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { Clapperboard, SkipForward, Square } from "lucide-react";
import { post } from "@/lib/api";
import { decide, recommendedPlan } from "@/lib/actions";
import { inr, n } from "@/lib/format";

/**
 * Guided demo: plays the README's four-minute script against the live backend, with captions.
 * Every step uses the real API (inject → wait for the agents → ask → approve → new info → re-plan),
 * so nothing is faked; it only waits for the pipeline and points the camera at the right tab.
 */
type Ctl = { setTab: (t: string) => void; setSelected: (id: string) => void; onError: (e: string) => void; controller: string; canReset: boolean };
type Caption = { step: number; total: number; title: string; body: string; waiting?: boolean };

class Stopped extends Error {}

const TOTAL = 8;

export function useDemo(live: any, ctl: Ctl) {
  const liveRef = useRef(live);
  liveRef.current = live;
  const ctlRef = useRef(ctl);
  ctlRef.current = ctl;
  const runId = useRef(0);
  const skip = useRef<(() => void) | null>(null);
  const [caption, setCaption] = useState<Caption | null>(null);
  const running = caption !== null;

  const stop = useCallback(() => {
    runId.current++;
    skip.current?.();
    setCaption(null);
  }, []);

  const start = useCallback(async () => {
    const id = ++runId.current;
    const alive = () => {
      if (runId.current !== id) throw new Stopped();
    };
    // sleep that can be cut short by "Next" and aborted by "Stop"
    const pause = (ms: number) =>
      new Promise<void>((res) => {
        const t = setTimeout(done, ms);
        function done() {
          clearTimeout(t);
          skip.current = null;
          res();
        }
        skip.current = done;
      }).then(alive);
    const waitFor = async <T,>(pick: (l: any) => T | null | undefined | false, timeoutMs = 60000): Promise<T> => {
      const t0 = Date.now();
      for (;;) {
        alive();
        const v = pick(liveRef.current);
        if (v) return v;
        if (Date.now() - t0 > timeoutMs) throw new Error("The demo timed out waiting for the agents. Is the backend running?");
        await new Promise((r) => setTimeout(r, 300));
      }
    };
    const say = (step: number, title: string, body: string, waiting = false) => {
      alive();
      setCaption({ step, total: TOTAL, title, body, waiting });
    };
    const { setTab, setSelected } = ctlRef.current;
    const approve = async (did: string, why: string) => {
      const p = recommendedPlan(liveRef.current, did);
      if (!p) throw new Error("No plan to approve.");
      await decide(did, { action: "approve", plan_id: p.id, reason: why, controller: ctlRef.current.controller });
      return p;
    };

    try {
      const hasEvents = Object.keys(liveRef.current.disruptions || {}).length > 0;
      if (hasEvents) {
        // a reset clears everyone's events, so only a supervisor may do it
        if (!ctlRef.current.canReset) {
          ctlRef.current.onError("The guided demo needs a clean day. Ask a supervisor to Reset, or sign in as supervisor and start it again.");
          return;
        }
        if (!window.confirm("The guided demo starts from a clean day. Reset all current events?")) return;
      }
      say(1, "A calm network", "Aircraft and trains move on the live map. AEGIS watches weather, flight and train status, and track and airport sensors every 2 seconds.");
      if (hasEvents) await post("/api/reset");
      await post("/api/clock", { action: "rate", rate: 1 });
      await pause(6000);

      say(2, "A thunderstorm hits Delhi", "We disturb the weather feed: gusts jump to 52 knots. Nobody tells AEGIS. The Sentinel agent has to notice on its own…", true);
      await post("/api/scenarios/thunderstorm_del/inject");
      const d = await waitFor((l) => (Object.values(l.disruptions || {}) as any[]).find((x) => x.kind === "weather"));
      setSelected(d.id);
      say(2, "Detected from the live feed", `“${d.title}”. The rule layer fired on the next tick; Gemini classifies severity and how long it will last.`);
      await pause(4000);

      say(3, "Mapping the knock-on effects", "The Impact agent walks a dependency graph of aircraft rotations, crew pairings and passenger connections.", true);
      const im = await waitFor((l) => l.impacts?.[d.id]);
      setTab("impact");
      say(3, "Mapping the knock-on effects",
        `${im.flights_affected} flights and ${im.trains_affected} trains hit, ${n(im.pax_affected)} passengers, ${im.missed_connections} missed connections and ${im.crew_breaches?.length || 0} crew duty-time breaches if we do nothing.`);
      await pause(7000);

      say(4, "Three costed recovery plans", "The Planner builds three different strategies; a deterministic engine computes every number; the Critic scores confidence.", true);
      await waitFor((l) => l.disruptions?.[d.id]?.status === "awaiting_approval" && l.plans?.[d.id]?.plans?.length);
      setTab("plans");
      const rec = recommendedPlan(liveRef.current, d.id);
      say(4, "Three costed recovery plans",
        `AEGIS recommends ${rec?.label} · ${rec?.title} at ${Math.round((rec?.confidence?.score || 0) * 100)}% confidence. Nothing happens until a person approves.`);
      await pause(8000);

      say(5, "The controller asks why", "“Why not plan B?”", true);
      const ans = await post(`/api/disruptions/${d.id}/ask`, { question: "Why not plan B?" });
      say(5, "The controller asks why", `“Why not plan B?” — ${ans.answer}`);
      await pause(9000);

      say(6, "Approve and notify", `Approving plan ${rec?.label}. Every affected traveller gets a personal message in their own language.`, true);
      await approve(d.id, "AI recommendation accepted (guided demo)");
      await waitFor((l) => l.lastExec?.disruption_id === d.id || (l.kpis?.notified || 0) > 0, 45000);
      setTab("comms");
      await pause(1500);
      const k1 = liveRef.current.kpis || {};
      say(6, "Travellers told", `${n(k1.notified)} notifications sent in 6 languages, priority passengers first. Each one can rebook themselves from the traveller page.`);
      await pause(7000);

      say(7, "New information: the storm clears early", "The nowcast changes. The Re-planner opens revision 2 and shows exactly what changed.", true);
      await post("/api/updates/storm_clears_early");
      await waitFor((l) => {
        const x = l.disruptions?.[d.id];
        return x && x.revision >= 2 && x.status === "awaiting_approval" && l.plans?.[d.id]?.revision >= 2;
      });
      setTab("plans");
      const diff = liveRef.current.plans?.[d.id]?.diff;
      say(7, "Revision 2", diff
        ? `Cost ${diff.cost_delta <= 0 ? "down" : "up"} ${inr(Math.abs(diff.cost_delta))}, passenger delay ${diff.pax_delay_delta <= 0 ? "down" : "up"} ${n(Math.abs(diff.pax_delay_delta))} minutes. Approving the revision.`
        : "A new revision is ready with the shorter window. Approving it.");
      await pause(7000);
      await approve(d.id, "Revision accepted (guided demo)");
      await waitFor((l) => l.disruptions?.[d.id]?.status !== "awaiting_approval", 30000);
      await pause(1500);

      const k = liveRef.current.kpis || {};
      say(8, "About a minute, not 45", `Average decision time ${k.avg_decision_secs != null ? `${Math.round(k.avg_decision_secs)} s` : "under a minute"} against about ${k.manual_baseline_min ?? 45} min by hand${k.savings ? `, ${inr(k.savings)} saved versus reacting late` : ""}. The engine computes every number, Gemini explains them, and a person approves every plan.`);
      await pause(15000);
      setCaption(null);
    } catch (e: any) {
      if (!(e instanceof Stopped)) {
        ctlRef.current.onError(e.message || String(e));
        setCaption(null);
      }
    }
  }, []);

  // stop the demo when the component unmounts
  useEffect(() => () => { runId.current++; }, []);

  return { caption, running, start, stop, next: () => skip.current?.() };
}

export function DemoCaption({ demo }: { demo: ReturnType<typeof useDemo> }) {
  const c = demo.caption;
  if (!c) return null;
  return (
    <div role="status" aria-live="polite" className="fixed bottom-4 left-1/2 -translate-x-1/2 z-50 w-[min(760px,calc(100vw-24px))] panel-raised !border-ai/60 p-4 slide-in">
      <div className="flex items-center gap-2 text-[12px] text-aifg">
        <Clapperboard size={14} aria-hidden="true" />
        <span className="font-bold">Guided demo</span>
        <span className="num text-dim">step {c.step} of {c.total}</span>
        <span className="ml-auto flex gap-1">
          <button className="btn btn-ghost !py-0.5 !px-2 text-[12px]" onClick={demo.next} disabled={c.waiting} title="Skip this pause">
            <SkipForward size={13} aria-hidden="true" /> Next
          </button>
          <button className="btn btn-ghost !py-0.5 !px-2 text-[12px]" onClick={demo.stop} title="Stop the demo (D)">
            <Square size={12} aria-hidden="true" /> Stop
          </button>
        </span>
      </div>
      <div className="mt-1.5 font-bold text-[17px] text-fg flex items-center gap-2">
        {c.title}
        {c.waiting && <span className="h-2 w-2 rounded-full bg-ai blink" aria-label="waiting for the agents" />}
      </div>
      <p className="text-[14px] text-fg2 mt-0.5 leading-snug">{c.body}</p>
      <div className="mt-3 h-1 rounded bg-track overflow-hidden">
        <div className="h-1 bg-ai transition-all duration-500" style={{ width: `${(c.step / c.total) * 100}%` }} />
      </div>
    </div>
  );
}
