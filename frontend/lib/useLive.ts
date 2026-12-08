"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, getToken, post, WS_URL } from "./api";

export type Live = ReturnType<typeof useLive>;

export function useLive() {
  const [snap, setSnap] = useState<any>(null);
  const [connected, setConnected] = useState(false);
  const [traces, setTraces] = useState<any[]>([]);
  const [disruptions, setDisruptions] = useState<Record<string, any>>({});
  const [impacts, setImpacts] = useState<Record<string, any>>({});
  const [plans, setPlans] = useState<Record<string, any>>({});
  const [workOrders, setWorkOrders] = useState<Record<string, any>>({});
  const [notifStats, setNotifStats] = useState<Record<string, any>>({});
  const [assetHist, setAssetHist] = useState<Record<string, number[]>>({});
  const [assets, setAssets] = useState<any[]>([]);
  const [predictions, setPredictions] = useState<any[]>([]); // Sentinel early warnings: assets trending toward failure
  const [weather, setWeather] = useState<any>({});
  const [kpis, setKpis] = useState<any>({});
  const [simNow, setSimNow] = useState<number>(0);
  const [rate, setRate] = useState<number>(0.5);
  const [paused, setPaused] = useState(false);
  const [approvalFlag, setApprovalFlag] = useState<{ did: string; ts: number } | null>(null);
  const [selfService, setSelfService] = useState<any[]>([]);
  const [lastExec, setLastExec] = useState<any>(null);
  const [liveDelivery, setLiveDelivery] = useState<any>(null);
  const [handoffs, setHandoffs] = useState<{ open: number; waiting: number }>({ open: 0, waiting: 0 }); // new object on every help desk change
  const simRef = useRef({ base: 0, at: 0, rate: 0.5, paused: false });
  const wsRef = useRef<WebSocket | null>(null);

  // the server answers every clock command with the new clock: show it at once instead of on the next tick
  const setClock = useCallback(async (body: { action: string; rate?: number }) => {
    const c = await post("/api/clock", body);
    simRef.current = { base: c.sim_now, at: Date.now(), rate: c.rate, paused: c.paused };
    setSimNow(c.sim_now);
    setRate(c.rate);
    setPaused(c.paused);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const s = await api("/api/state");
      setSnap(s);
      setKpis(s.kpis);
      setAssets(s.assets);
      setPredictions(s.predictions || []);
      setWeather(s.weather);
      setRate(s.rate);
      setPaused(s.paused);
      setHandoffs(s.handoffs || { open: 0, waiting: 0 });
      simRef.current = { base: s.sim_now, at: Date.now(), rate: s.rate, paused: s.paused };
      setDisruptions((prev) => {
        const next: Record<string, any> = {};
        for (const d of s.disruptions) next[d.id] = { ...(prev[d.id] || {}), ...d };
        return next;
      });
      const wo: Record<string, any> = {};
      for (const w of s.work_orders) wo[w.id] = w;
      setWorkOrders(wo);
      if (s.traces) setTraces((t) => (t.length ? t : s.traces.slice().reverse()));
      // hydrate plans/impacts for existing disruptions (page reload mid-demo)
      for (const d of s.disruptions) {
        if (d.status === "awaiting_approval" || d.active_plan) {
          api(`/api/disruptions/${d.id}/plans`).then((p) => setPlans((x) => ({ ...x, [d.id]: p }))).catch(() => {});
          api(`/api/disruptions/${d.id}`).then((full) => full.impact && setImpacts((x) => ({ ...x, [d.id]: { disruption_id: d.id, ...full.impact } }))).catch(() => {});
        }
      }
    } catch (e) {
      /* backend not up yet */
    }
  }, []);

  useEffect(() => {
    refresh();
    const iv = setInterval(refresh, 8000);
    return () => clearInterval(iv);
  }, [refresh]);

  // smooth client-side sim clock
  useEffect(() => {
    const iv = setInterval(() => {
      const s = simRef.current;
      if (!s.at) return;
      setSimNow(s.paused ? s.base : s.base + ((Date.now() - s.at) / 1000) * s.rate);
    }, 250);
    return () => clearInterval(iv);
  }, []);

  useEffect(() => {
    let stop = false;
    let retry: any;
    const connect = () => {
      const ws = new WebSocket(WS_URL);
      wsRef.current = ws;
      ws.onopen = () => {
        ws.send(getToken() || ""); // first message signs the stream in (it carries traveller data)
        setConnected(true);
      };
      ws.onclose = () => {
        setConnected(false);
        if (!stop) retry = setTimeout(connect, 1500);
      };
      ws.onerror = () => ws.close();
      ws.onmessage = (ev) => {
        let msg: any;
        try {
          msg = JSON.parse(ev.data);
        } catch {
          return;
        }
        const p = msg.payload;
        switch (msg.type) {
          case "tick":
            simRef.current = { base: p.sim_now, at: Date.now(), rate: p.rate, paused: p.paused };
            setRate(p.rate);
            setPaused(p.paused);
            setKpis(p.kpis);
            setWeather(p.weather);
            setPredictions(p.predictions || []);
            setAssets((prev) => {
              const byId: Record<string, any> = {};
              for (const a of prev) byId[a.id] = a;
              return p.assets.map((r: any) => ({ ...(byId[r.id] || {}), ...r, health_live: r.health }));
            });
            setAssetHist((h) => {
              const next = { ...h };
              for (const r of p.assets) next[r.id] = [...(h[r.id] || []), r.value].slice(-40);
              return next;
            });
            break;
          case "trace":
            setTraces((t) => [p, ...t].slice(0, 300));
            break;
          case "disruption":
            setDisruptions((d) => ({ ...d, [p.id]: { ...(d[p.id] || {}), ...p } }));
            break;
          case "impact":
            setImpacts((x) => ({ ...x, [p.disruption_id]: p }));
            refresh();
            break;
          case "impact_priority":
            // a traveller added a special need: only the ranking changed
            setImpacts((x) => (x[p.disruption_id] ? { ...x, [p.disruption_id]: { ...x[p.disruption_id], ...p } } : x));
            break;
          case "handoff":
            setHandoffs(p);
            break;
          case "plans":
            setPlans((x) => ({ ...x, [p.disruption_id]: p }));
            break;
          case "approval_required":
            setApprovalFlag({ did: p.disruption_id, ts: Date.now() });
            break;
          case "plan_executed":
            setLastExec(p);
            refresh();
            api(`/api/disruptions/${p.disruption_id}/plans`).then((pl) => setPlans((x) => ({ ...x, [p.disruption_id]: pl }))).catch(() => {});
            break;
          case "work_order":
            setWorkOrders((w) => ({ ...w, [p.id]: p }));
            break;
          case "notifications":
            setNotifStats((x) => ({ ...x, [p.disruption_id]: p }));
            break;
          case "live_delivery":
            setLiveDelivery(p);
            break;
          case "kpis":
            setKpis(p);
            break;
          case "self_service":
            setSelfService((s) => [p, ...s].slice(0, 50));
            break;
          case "reset":
            setTraces([]);
            setDisruptions({});
            setImpacts({});
            setPlans({});
            setWorkOrders({});
            setNotifStats({});
            setSelfService([]);
            setLastExec(null);
            refresh();
            break;
        }
      };
    };
    connect();
    const ping = setInterval(() => wsRef.current?.readyState === 1 && wsRef.current.send("ping"), 20000);
    return () => {
      stop = true;
      clearTimeout(retry);
      clearInterval(ping);
      wsRef.current?.close();
    };
  }, [refresh]);

  return {
    snap, connected, traces, disruptions, impacts, plans, workOrders, notifStats, assetHist, assets, weather, predictions,
    conflicts: (snap?.conflicts || []) as any[], // refreshed with the 8 s state poll
    kpis, simNow, rate, paused, approvalFlag, selfService, lastExec, liveDelivery, handoffs, refresh, setClock, setPlans,
  };
}
