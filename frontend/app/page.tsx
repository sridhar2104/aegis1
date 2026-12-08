"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import NetworkMap from "@/components/NetworkMap";
import PlansPanel from "@/components/PlansPanel";
import { AssetPanel, DisruptionList, TracePanel } from "@/components/SidePanels";
import { AuditPanel, CrowdPanel, ImpactPanel, Notifications, WorkOrders } from "@/components/Tabs";
import { PhaseRail, ScenarioPanel, Toast, TopBar } from "@/components/TopBar";
import { ApprovalBanner, ConnectionBanner, HelpDeskBanner, ShortcutHelp, ToastStack, useEventAlerts } from "@/components/Alerts";
import { DemoCaption, useDemo } from "@/components/Demo";
import { TimelinePanel } from "@/components/Timeline";
import { HelpDesk } from "@/components/HelpDesk";
import Waking from "@/components/Waking";
import { SignInScreen } from "@/components/SignIn";
import { decide, recommendedPlan, withAuthority } from "@/lib/actions";
import { AuthProvider, useAuth, useAuthState } from "@/lib/auth";
import { useLive } from "@/lib/useLive";

// workspace tabs grouped by the phase of the job they belong to
const GROUPS: { phase: string; tabs: [string, string][] }[] = [
  { phase: "Decide", tabs: [["plans", "Recovery plans"], ["timeline", "Before / after"], ["impact", "Impact"]] },
  { phase: "Repair", tabs: [["workorders", "Work orders"], ["assets", "Asset health"]] },
  { phase: "Notify", tabs: [["comms", "Travellers"], ["helpdesk", "Help desk"], ["crowd", "Crowd & vision"]] },
  { phase: "Record", tabs: [["audit", "Audit trail"]] },
];
const TAB_KEYS = GROUPS.flatMap((g) => g.tabs.map(([k]) => k));

export default function Page() {
  const auth = useAuthState();
  return (
    <AuthProvider value={auth}>
      {!auth.ready ? <BootSkeleton /> : auth.enabled && !auth.user ? <SignInScreen /> : <ControlTower />}
    </AuthProvider>
  );
}

function ControlTower() {
  const live = useLive();
  const auth = useAuth();
  const [tab, setTab] = useState<string>("plans");
  const [selected, setSelected] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [help, setHelp] = useState(false);
  const tabRefs = useRef<Record<string, HTMLButtonElement | null>>({});
  const alerts = useEventAlerts(live);

  const ds = useMemo(() => (Object.values(live.disruptions) as any[]).sort((a, b) => (b.detected_ts || 0) - (a.detected_ts || 0)), [live.disruptions]);
  const demo = useDemo(live, { setTab, setSelected, onError: setErr, controller: auth.user?.name || "controller", canReset: auth.can("supervisor") });

  useEffect(() => {
    if (!selected && ds.length) setSelected(ds[0].id);
    if (selected && !live.disruptions[selected]) setSelected(ds[0]?.id || null);
  }, [ds.length, selected]);

  useEffect(() => {
    if (live.approvalFlag && !demo.running) {
      setSelected(live.approvalFlag.did);
      setTab("plans");
    }
  }, [live.approvalFlag?.ts]);
  useEffect(() => {
    if (live.lastExec && !demo.running) setTab("comms");
  }, [live.lastExec?.plan_id]);

  const openTab = (t: string) => {
    setTab(t);
    document.getElementById("workspace")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const approveRecommended = useCallback(async () => {
    const d = selected ? live.disruptions[selected] : null;
    if (!d || d.status !== "awaiting_approval") return setErr("Nothing is waiting for approval on the selected event.");
    if (!auth.can("controller")) return setErr("Only a controller or supervisor can approve plans.");
    const p = recommendedPlan(live, selected);
    if (!p) return setErr("Plans are still being built.");
    openTab("plans");
    if (!window.confirm(`Approve plan ${p.label} · ${p.title} for “${d.title}” and notify every affected traveller?`)) return;
    try {
      const body = withAuthority(p.strategy, { action: "approve", plan_id: p.id, reason: "AI recommendation accepted (keyboard)" });
      if (body) await decide(d.id, body);
    } catch (e: any) {
      setErr(e.message || String(e));
    }
  }, [selected, live, auth]);

  // keyboard shortcuts (off while typing)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (el.closest("input, textarea, select, [contenteditable=true]")) return;
      if (e.key === "Escape") return setHelp(false);
      if (e.key === "?") return setHelp((h) => !h);
      if (help) return;
      const k = e.key.toLowerCase();
      if (k === "a") {
        e.preventDefault();
        approveRecommended();
      } else if (/^[1-9]$/.test(e.key) && TAB_KEYS[Number(e.key) - 1]) {
        openTab(TAB_KEYS[Number(e.key) - 1]);
      } else if (k === "j" || k === "k") {
        if (!ds.length) return;
        const i = Math.max(0, ds.findIndex((d) => d.id === selected));
        setSelected(ds[(i + (k === "j" ? 1 : ds.length - 1)) % ds.length].id);
      } else if (e.key === "/") {
        e.preventDefault();
        openTab("plans");
        setTimeout(() => document.getElementById("ask-aegis")?.focus(), 50);
      } else if (e.key === " " && !el.closest("button, a")) {
        e.preventDefault();
        if (auth.can("controller")) live.setClock({ action: live.paused ? "resume" : "pause" }).catch((x: any) => setErr(x.message));
      } else if (k === "d") {
        if (!auth.can("controller")) return;
        demo.running ? demo.stop() : demo.start();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [help, approveRecommended, ds, selected, live.paused, auth, demo.running]);

  // tabs: one row with roving focus, arrow keys move between tabs (WAI-ARIA tabs pattern)
  const onTabKey = (e: React.KeyboardEvent) => {
    const i = TAB_KEYS.indexOf(tab);
    let next: number | null = null;
    if (e.key === "ArrowRight") next = (i + 1) % TAB_KEYS.length;
    else if (e.key === "ArrowLeft") next = (i - 1 + TAB_KEYS.length) % TAB_KEYS.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = TAB_KEYS.length - 1;
    if (next === null) return;
    e.preventDefault();
    setTab(TAB_KEYS[next]);
    tabRefs.current[TAB_KEYS[next]]?.focus();
  };

  const badge: Record<string, { v: number; tone: string } | undefined> = {
    helpdesk: live.handoffs.waiting ? { v: live.handoffs.waiting, tone: "bg-caution text-ink" } : undefined,
    plans: (() => { const w = ds.filter((d) => d.status === "awaiting_approval").length; return w ? { v: w, tone: "bg-caution text-ink" } : undefined; })(),
    workorders: Object.keys(live.workOrders).length ? { v: Object.keys(live.workOrders).length, tone: "bg-track text-fg" } : undefined,
    comms: live.kpis?.notified ? { v: live.kpis.notified, tone: "bg-track text-fg" } : undefined,
  };

  return (
    <div>
      <TopBar live={live} onError={setErr} onHelp={() => setHelp(true)} alerts={alerts} />
      <ConnectionBanner connected={live.connected} />
      <ApprovalBanner live={live} onReview={(did) => { setSelected(did); openTab("plans"); }} />
      {tab !== "helpdesk" && <HelpDeskBanner waiting={live.handoffs.waiting} onOpen={() => openTab("helpdesk")} />}
      <main id="main" tabIndex={-1} className="mx-auto max-w-[1680px] px-5 py-5 space-y-5 outline-none">
        {!live.snap ? <DashboardSkeleton /> : (
          <>
            <PhaseRail live={live} onOpen={openTab} />

            <div className="grid gap-4 xl:grid-cols-[290px_minmax(0,1fr)_340px] items-start">
              <div className="flex flex-col gap-4 order-2 xl:order-1">
                <ScenarioPanel live={live} onError={setErr} onDemo={() => (demo.running ? demo.stop() : demo.start())} demoRunning={demo.running} />
                <DisruptionList live={live} selected={selected} onSelect={setSelected} />
              </div>
              <div className="order-1 xl:order-2 min-w-0">
                <NetworkMap live={live} focus={selected} />
              </div>
              <div className="order-3">
                <TracePanel live={live} focus={selected} />
              </div>
            </div>

            <section id="workspace" className="panel scroll-mt-20" aria-label="Workspace">
              <div role="tablist" aria-label="Workspace" onKeyDown={onTabKey} className="flex flex-wrap items-end gap-x-6 gap-y-3 border-b border-line px-4 pt-3 overflow-x-auto">
                {GROUPS.map((g) => (
                  <div key={g.phase} role="presentation">
                    <div className="text-[12px] text-dim mb-1 pl-1" aria-hidden="true">{g.phase}</div>
                    <div className="flex gap-1" role="presentation">
                      {g.tabs.map(([k, label]) => (
                        <button key={k} ref={(el) => { tabRefs.current[k] = el; }} role="tab" id={`tab-${k}`} aria-controls="tabpanel"
                          aria-selected={tab === k} tabIndex={tab === k ? 0 : -1} onClick={() => setTab(k)}
                          title={`Shortcut: ${TAB_KEYS.indexOf(k) + 1}`}
                          className={`relative px-3 pb-2.5 pt-1.5 text-[14px] font-bold rounded-t-md transition-colors whitespace-nowrap ${tab === k ? "text-fg" : "text-dim hover:text-fg"}`}>
                          {label}
                          {badge[k] && <span className={`ml-1.5 num rounded-full px-1.5 py-px text-[11px] ${badge[k]!.tone}`}>{badge[k]!.v > 9999 ? "9k+" : badge[k]!.v.toLocaleString()}</span>}
                          {tab === k && <span className="absolute left-2 right-2 -bottom-px h-[3px] rounded-full bg-act" />}
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
                <a href="/passenger" target="_blank" rel="noopener noreferrer" className="ml-auto mb-2.5 btn btn-ghost text-[13px]">Open traveller kiosk ↗</a>
              </div>
              <div id="tabpanel" role="tabpanel" aria-labelledby={`tab-${tab}`} tabIndex={0} className="p-4 outline-none">
                {tab === "plans" && <PlansPanel live={live} did={selected} onError={setErr} />}
                {tab === "timeline" && <TimelinePanel live={live} did={selected} />}
                {tab === "impact" && <ImpactPanel live={live} did={selected} />}
                {tab === "workorders" && <WorkOrders live={live} onError={setErr} />}
                {tab === "comms" && <Notifications live={live} onError={setErr} />}
                {tab === "helpdesk" && <HelpDesk live={live} onError={setErr} />}
                {tab === "crowd" && <CrowdPanel live={live} />}
                {tab === "assets" && <AssetPanel live={live} />}
                {tab === "audit" && <AuditPanel live={live} />}
              </div>
            </section>
          </>
        )}

        <footer className="text-[13px] text-dim text-center pb-6">
          The engine computes every number, Gemini explains them, and a person approves every plan. Press <kbd className="kbd">?</kbd> for shortcuts.
        </footer>
      </main>
      <ShortcutHelp open={help} onClose={() => setHelp(false)} />
      <ToastStack alerts={alerts} onReview={(did) => { setSelected(did); openTab("plans"); }} />
      <DemoCaption demo={demo} />
      <Toast msg={err} onClose={() => setErr(null)} />
    </div>
  );
}

function DashboardSkeleton() {
  return (
    <div className="space-y-5" aria-busy="true" aria-label="Connecting to AEGIS">
      <Waking />
      <div className="grid md:grid-cols-3 gap-3">{[0, 1, 2].map((i) => <div key={i} className="panel p-4 space-y-2"><div className="skeleton h-4 w-24" /><div className="skeleton h-7 w-40" /><div className="skeleton h-3 w-3/4" /></div>)}</div>
      <div className="grid gap-4 xl:grid-cols-[290px_minmax(0,1fr)_340px]">
        <div className="panel p-4 space-y-2">{Array.from({ length: 6 }).map((_, i) => <div key={i} className="skeleton h-12" />)}</div>
        <div className="panel p-4"><div className="skeleton h-[480px]" /></div>
        <div className="panel p-4 space-y-3">{Array.from({ length: 8 }).map((_, i) => <div key={i} className="skeleton h-8" />)}</div>
      </div>
    </div>
  );
}

function BootSkeleton() {
  return (
    <div className="mx-auto max-w-[1680px] px-5 py-5">
      <DashboardSkeleton />
    </div>
  );
}
