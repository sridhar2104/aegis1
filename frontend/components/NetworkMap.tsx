"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { API } from "@/lib/api";
import { useTheme } from "./ThemeToggle";
import { hhmm } from "@/lib/format";
import { Flame, Map as MapIcon, Tag } from "lucide-react";

const H = 560;
// Each view = latitude band + centre longitude. The longitude span is derived from the panel's real width,
// so the Mercator map (and the basemap tiles under it) keep their true aspect ratio at any screen size.
const VIEWS: Record<string, { lat: [number, number]; lon0: number; label: string; tileZ: number }> = {
  india: { lat: [8.6, 33.4], lon0: 80.0, label: "India", tileZ: 6 },
  north: { lat: [25.3, 31.4], lon0: 78.6, label: "North corridor", tileZ: 8 },
  delhi: { lat: [27.4, 29.65], lon0: 77.15, label: "Delhi airspace", tileZ: 9 },
};
type View = keyof typeof VIEWS;
type Box = { lat: [number, number]; lon: [number, number]; W: number; tileZ: number };

// Web Mercator, so street-map tiles line up exactly underneath the network
const mercY = (lat: number) => Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360));
function makeBox(view: View, W: number): Box {
  const v = VIEWS[view];
  const spanDeg = (((mercY(v.lat[1]) - mercY(v.lat[0])) * W) / H) * (180 / Math.PI);
  return { lat: v.lat, lon: [v.lon0 - spanDeg / 2, v.lon0 + spanDeg / 2], W, tileZ: v.tileZ };
}
// free camera for zoom & pan: centre longitude (deg), centre Mercator-y (rad), visible Mercator-y span (rad)
type Cam = { lon: number; my: number; span: number };
const invMercY = (y: number) => (Math.atan(Math.sinh(y)) * 180) / Math.PI;
const SPAN_MIN = 0.012; // ≈ 0.7° of latitude: airport level
const SPAN_MAX = 0.75;  // a little wider than all of India
function camOf(view: View): Cam {
  const v = VIEWS[view];
  const a = mercY(v.lat[0]);
  const b = mercY(v.lat[1]);
  return { lon: v.lon0, my: (a + b) / 2, span: b - a };
}
function boxOf(c: Cam, W: number): Box {
  const lonSpan = (((c.span * W) / H) * 180) / Math.PI;
  const tileZ = Math.max(3, Math.min(12, Math.round(Math.log2((360 / lonSpan) * (W / 256))) + 1));
  return { lat: [invMercY(c.my - c.span / 2), invMercY(c.my + c.span / 2)], lon: [c.lon - lonSpan / 2, c.lon + lonSpan / 2], W, tileZ };
}
const clampCam = (c: Cam): Cam => ({
  span: Math.min(SPAN_MAX, Math.max(SPAN_MIN, c.span)),
  lon: Math.min(98, Math.max(62, c.lon)),
  my: Math.min(mercY(38), Math.max(mercY(2), c.my)),
});

function proj(b: Box, lat: number, lon: number) {
  return {
    x: ((lon - b.lon[0]) / (b.lon[1] - b.lon[0])) * b.W,
    y: ((mercY(b.lat[1]) - mercY(lat)) / (mercY(b.lat[1]) - mercY(b.lat[0]))) * H,
  };
}

// airliner silhouette, nose pointing up (north), centred on 0,0
const PLANE = "M0,-9 L1.3,-7.2 L1.3,-2.4 L9,2.2 L9,3.8 L1.3,1.6 L1.1,6 L3.4,7.6 L3.4,8.8 L0,8 L-3.4,8.8 L-3.4,7.6 L-1.1,6 L-1.3,1.6 L-9,3.8 L-9,2.2 L-1.3,-2.4 L-1.3,-7.2 Z";
const IST_OFFSET_MIN = 330;

// dark basemap tiles (Esri Dark Gray Canvas — no API key) + place-name reference layer
const ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas";
const tileLon = (x: number, z: number) => (x / 2 ** z) * 360 - 180;
const tileLat = (y: number, z: number) => (Math.atan(Math.sinh(Math.PI * (1 - (2 * y) / 2 ** z))) * 180) / Math.PI;
function tilesFor(b: Box) {
  const z = b.tileZ;
  const n = 2 ** z;
  const tx = (lon: number) => Math.floor(((lon + 180) / 360) * n);
  const ty = (lat: number) => Math.floor(((1 - Math.log(Math.tan((lat * Math.PI) / 180) + 1 / Math.cos((lat * Math.PI) / 180)) / Math.PI) / 2) * n);
  const out: { key: string; x: number; y: number; w: number; h: number; tx: number; ty: number; z: number }[] = [];
  for (let x = tx(b.lon[0]); x <= tx(b.lon[1]); x++) {
    for (let y = ty(b.lat[1]); y <= ty(b.lat[0]); y++) {
      const p = proj(b, tileLat(y, z), tileLon(x, z));
      const q = proj(b, tileLat(y + 1, z), tileLon(x + 1, z));
      out.push({ key: `${z}/${x}/${y}`, x: p.x, y: p.y, w: q.x - p.x, h: q.y - p.y, tx: x, ty: y, z });
    }
  }
  return out;
}

function arcPath(a: { x: number; y: number }, b: { x: number; y: number }, bend = 0.18) {
  const mx = (a.x + b.x) / 2;
  const my = (a.y + b.y) / 2;
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const cx = mx - dy * bend;
  const cy = my + dx * bend;
  return { d: `M${a.x},${a.y} Q${cx},${cy} ${b.x},${b.y}`, cx, cy };
}

function qpoint(a: any, c: any, b: any, t: number) {
  const x = (1 - t) * (1 - t) * a.x + 2 * (1 - t) * t * c.x + t * t * b.x;
  const y = (1 - t) * (1 - t) * a.y + 2 * (1 - t) * t * c.y + t * t * b.y;
  return { x, y };
}
// tangent of the quadratic curve → compass heading in screen space
function qheading(a: any, c: any, b: any, t: number, reverse: boolean) {
  let dx = 2 * (1 - t) * (c.x - a.x) + 2 * t * (b.x - c.x);
  let dy = 2 * (1 - t) * (c.y - a.y) + 2 * t * (b.y - c.y);
  if (reverse) { dx = -dx; dy = -dy; }
  return (Math.atan2(dx, -dy) * 180) / Math.PI;
}

// simulated vertical profile for the mock schedule
function simProfile(t: any, frac: number) {
  const atr = t.vtype === "ATR72";
  const cruise = atr ? 17000 : 35000;
  const vmax = atr ? 270 : 450;
  const k = frac < 0.15 ? frac / 0.15 : frac > 0.8 ? (1 - frac) / 0.2 : 1;
  return { alt: Math.round((cruise * k) / 100) * 100, spd: Math.round(160 + (vmax - 160) * k) };
}

const fmtAlt = (ft?: number | null) => (ft == null ? "—" : ft >= 1000 ? `${Math.round(ft / 100) * 100}`.replace(/\B(?=(\d{3})+(?!\d))/g, ",") : `${ft}`);
const istNow = () => {
  const d = new Date();
  return (d.getUTCHours() * 60 + d.getUTCMinutes() + IST_OFFSET_MIN) % 1440;
};

// 3-line tracker label with a dark halo (readable over any line)
function TagLabel({ x, y, lines, color = "#f1f5f9", s = 1 }: { x: number; y: number; lines: string[]; color?: string; s?: number }) {
  const fs = 11.5 / s;
  return (
    <text x={x + 12 / s} y={y - (lines.length - 1) * fs * 0.6} fontSize={fs} fontWeight={700} fill={color}
      style={{ paintOrder: "stroke", stroke: "var(--map-halo)", strokeWidth: 3.2 / s, strokeLinejoin: "round" }} className="num pointer-events-none">
      {lines.map((l, i) => <tspan key={i} x={x + 12 / s} dy={i === 0 ? 0 : fs * 1.15}>{l}</tspan>)}
    </text>
  );
}

export default function NetworkMap({ live, focus }: { live: any; focus?: string | null }) {
  const snap = live.snap;
  const [view, setView] = useState<View>("india");
  const wrapRef = useRef<HTMLDivElement>(null);
  const [W, setW] = useState(1200);
  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => el.clientWidth && setW(Math.round((el.clientWidth / el.clientHeight) * H)));
    ro.observe(el);
    return () => ro.disconnect();
  }, [!!snap]);
  const theme = useTheme();
  const tone = theme === "light" ? "Light" : "Dark"; // Esri Canvas basemap to match the theme
  const [cam, setCam] = useState<Cam | null>(null); // null = use the selected preset view
  const goView = (v: View) => {
    setCam(null);
    setView(v);
  };
  const box = cam ? boxOf(cam, W) : makeBox(view, W);
  // zoom level used for icon sizes and label density (behaves like the nearest preset)
  const span = (cam ?? camOf(view)).span;
  const zv: View = span > 0.25 ? "india" : span > 0.07 ? "north" : "delhi";
  const svgRef = useRef<SVGSVGElement>(null);
  const drag = useRef<{ x: number; y: number; cam: Cam; moved: boolean } | null>(null);
  const suppressClick = useRef(false);
  // pointer position in map (viewBox) units
  const toMap = (clientX: number, clientY: number) => {
    const r = svgRef.current!.getBoundingClientRect();
    return { x: ((clientX - r.left) / r.width) * W, y: ((clientY - r.top) / r.height) * H };
  };
  // zoom by `factor` (<1 zooms in) keeping the point under (px, py) fixed
  const zoomAt = (factor: number, px?: number, py?: number) => {
    setCam((c0) => {
      const c = c0 ?? camOf(view);
      const next = Math.min(SPAN_MAX, Math.max(SPAN_MIN, c.span * factor));
      if (px === undefined || py === undefined) return clampCam({ ...c, span: next });
      const b = boxOf(c, W);
      const lonP = b.lon[0] + (px / W) * (b.lon[1] - b.lon[0]);
      const myP = c.my + c.span / 2 - (py / H) * c.span;
      const k = next / c.span;
      return clampCam({ lon: lonP - (lonP - c.lon) * k, my: myP - (myP - c.my) * k, span: next });
    });
  };
  // mouse wheel zooms the map only (the page does not scroll while the pointer is over the map)
  useEffect(() => {
    const el = svgRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      // zoom in proportion to how far the wheel / touchpad actually moved (touchpads send many tiny events),
      // so one mouse-wheel notch ≈ 15 % and a touchpad flick is smooth instead of jumping several levels
      const px = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY;
      const factor = Math.min(1.25, Math.max(0.8, Math.exp(px * 0.0014)));
      zoomAt(factor, ((e.clientX - r.left) / r.width) * W, ((e.clientY - r.top) / r.height) * H);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  });
  const [source, setSource] = useState<"sim" | "live">("live"); // real air traffic by default
  const [labels, setLabels] = useState(false);
  const [basemap, setBasemap] = useState(true);
  const [heat, setHeat] = useState(true);                      // passengers hit, per station
  const [waveSel, setWaveSel] = useState<number | null>(null); // highlight one cascade wave
  const [scrub, setScrub] = useState(0);                       // minutes ahead of the sim clock (projected positions)
  const [hover, setHover] = useState<any>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [adsb, setAdsb] = useState<any>(null);
  const [adsbErr, setAdsbErr] = useState<string | null>(null);
  const [receivedAt, setReceivedAt] = useState(0);
  const [, setTick] = useState(0);
  const disruptions = Object.values(live.disruptions || {}) as any[];
  const activeAsset = disruptions.find((d) => (d.kind === "asset" || d.kind === "status") && d.segment && !["resolved", "rejected"].includes(d.status))
    ?? disruptions.find((d) => d.kind === "asset" && !["resolved", "rejected"].includes(d.status));

  useEffect(() => {
    if (activeAsset && activeAsset.status === "analysing") goView("north");
  }, [activeAsset?.status]);

  // deep links for demos: /?map=live&view=delhi&labels=1
  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    if (q.get("map") === "live") setSource("live");
    if (q.get("map") === "sim") setSource("sim");
    const v = q.get("view");
    if (v && v in VIEWS) goView(v as View);
    if (q.get("labels") === "1") setLabels(true);
    if (q.get("basemap") === "0") setBasemap(false);
  }, []);

  // live ADS-B polling + 1 s dead-reckoning tick
  useEffect(() => {
    if (source !== "live") return;
    let stop = false;
    const load = async () => {
      try {
        const r = await fetch(`${API}/api/live-flights`, { cache: "no-store" });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const d = await r.json();
        if (!stop) { setAdsb(d); setReceivedAt(Date.now()); setAdsbErr(null); }
      } catch (e: any) {
        if (!stop) setAdsbErr(e.message || String(e));
      }
    };
    load();
    const poll = setInterval(load, 15000);
    const tick = setInterval(() => setTick((t) => t + 1), 1000);
    return () => { stop = true; clearInterval(poll); clearInterval(tick); };
  }, [source]);

  const stations = useMemo(() => {
    const m: Record<string, any> = {};
    for (const s of snap?.stations || []) m[s.id] = s;
    return m;
  }, [snap]);

  const waveByTrip = useMemo(() => {
    const m: Record<string, number> = {};
    for (const im of Object.values(live.impacts || {}) as any[]) {
      for (const r of im.affected_trips || []) if (r.wave !== null && r.wave !== undefined) m[r.id] = Math.min(m[r.id] ?? 99, r.wave);
    }
    return m;
  }, [live.impacts]);

  // open events only: passengers on affected trips, counted at both ends; and the trips in each cascade wave
  const { heatBy, waves } = useMemo(() => {
    const heatBy: Record<string, number> = {};
    const waves: Record<number, any[]> = {};
    for (const [did, im] of Object.entries(live.impacts || {}) as [string, any][]) {
      const d = live.disruptions?.[did];
      if (!d || ["resolved", "rejected"].includes(d.status)) continue;
      for (const r of im.affected_trips || []) {
        for (const s of [r.origin, r.dest]) heatBy[s] = (heatBy[s] || 0) + (r.pax || 0) / 2;
        if (r.wave !== null && r.wave !== undefined) (waves[r.wave] = waves[r.wave] || []).push(r);
      }
    }
    return { heatBy, waves };
  }, [live.impacts, live.disruptions]);
  const heatMax = Math.max(1, ...Object.values(heatBy));
  const waveKeys = Object.keys(waves).map(Number).sort((a, b) => a - b);

  if (!snap) {
    return <div className="panel h-[560px] grid place-items-center text-dim text-sm"><div className="skeleton h-[520px] w-[96%]" aria-label="Connecting to AEGIS backend" /></div>;
  }
  const P = (id: string) => {
    const s = stations[id];
    return s ? proj(box, s.lat, s.lon) : { x: -100, y: -100 };
  };
  const inView = (p: { x: number; y: number }) => p.x > -30 && p.x < W + 30 && p.y > -30 && p.y < H + 30;
  const now = live.simNow + (source === "sim" ? scrub : 0);
  const trips = snap.trips as any[];
  const flights = trips.filter((t) => t.mode === "flight");
  const trains = trips.filter((t) => t.mode === "train");
  const iconScale = (zv === "india" ? 0.85 : zv === "north" ? 1.05 : 1.2);

  // unique flight routes
  type Route = { a: string; b: string; worst: string; wave?: number; trips: any[] };
  const routes: Record<string, Route> = {};
  const rank: Record<string, number> = { on_time: 0, delayed: 1, cancelled: 2 };
  for (const t of flights) {
    const key = [t.origin, t.dest].sort().join("-");
    const pair = [t.origin, t.dest].sort();
    const r: Route = (routes[key] = routes[key] || { a: pair[0], b: pair[1], worst: "on_time", trips: [] });
    r.trips.push(t);
    if ((rank[t.status] ?? 0) > (rank[r.worst] ?? 0)) r.worst = t.status;
    const w = waveByTrip[t.id];
    if (w !== undefined) r.wave = Math.min(r.wave ?? 99, w);
  }
  const isOpen = (d: any) => !["resolved", "rejected"].includes(d.status);
  const weatherD = disruptions.filter((d) => d.kind === "weather" && isOpen(d));
  // airport closed by a storm or by runway flooding
  const closureD = disruptions.filter((d) => (d.kind === "weather" || d.profile === "air_closure") && isOpen(d));
  const floodD = closureD.filter((d) => d.reason_key === "flooding");
  const congestD = closureD.filter((d) => d.kind === "status"); // departures backing up (flight status feed)
  const aogD = disruptions.filter((d) => d.profile === "aircraft_grounded" && d.vehicle && isOpen(d));
  const aogVeh = new Set<string>(aogD.map((d) => d.vehicle));

  // ---------- simulated vehicles (positions from the digital twin's schedule)
  const simVehicles = trips.flatMap((t) => {
    if (t.status === "cancelled" || now < t.est_dep || now > t.est_arr) return [];
    const frac = (now - t.est_dep) / Math.max(1, t.est_arr - t.est_dep);
    if (t.mode === "train") {
      const stops = (t.stops || [t.origin, t.dest]).map((s: string) => P(s));
      const seg = Math.min(stops.length - 2, Math.floor(frac * (stops.length - 1)));
      const lf = frac * (stops.length - 1) - seg;
      return [{ t, frac, pt: { x: stops[seg].x + (stops[seg + 1].x - stops[seg].x) * lf, y: stops[seg].y + (stops[seg + 1].y - stops[seg].y) * lf }, hdg: 0 }];
    }
    const [sa, sb] = [t.origin, t.dest].sort();
    const a = P(sa);
    const b = P(sb);
    const { cx, cy } = arcPath(a, b);
    const rev = t.origin !== sa;
    const f = rev ? 1 - frac : frac;
    return [{ t, frac, pt: qpoint(a, { x: cx, y: cy }, b, f), hdg: qheading(a, { x: cx, y: cy }, b, f, rev) }];
  });

  // ---------- live aircraft (dead-reckoned between 15 s polls)
  const dt = Math.min(90, receivedAt ? (Date.now() - receivedAt) / 1000 + (adsb?.fetched_ago_s || 0) : 0);
  const liveFlights: any[] = source === "live" && adsb ? adsb.flights.map((f: any) => {
    let { lat, lon } = f;
    if (!f.on_ground && f.speed_kt) {
      const km = (f.speed_kt * 1.852 * dt) / 3600;
      const h = (f.heading * Math.PI) / 180;
      lat += (km * Math.cos(h)) / 111;
      lon += (km * Math.sin(h)) / (111 * Math.cos((lat * Math.PI) / 180));
    }
    return { ...f, pt: proj(box, lat, lon) };
  }) : [];
  const stormIds = new Set<string>((adsb?.storm_cells || []).flatMap((c: any) => c.airborne));
  const sel = source === "live" ? liveFlights.find((f) => f.icao24 === selected) : simVehicles.find((v) => v.t.id === selected);

  const simLabel = (v: any) => {
    const { alt, spd } = simProfile(v.t, v.frac);
    return [`${v.t.number} ${v.t.vtype}`, `^${fmtAlt(alt)} ${spd}kt`, `${v.t.origin} ${v.t.dest} ${hhmm(v.t.est_arr)}`];
  };
  const liveLabel = (f: any) => f.holding ? [`${f.callsign || f.icao24} holding`, `^${fmtAlt(f.alt_ft)} circling near DEL`] : [
    `${f.callsign || f.icao24}${f.type ? " " + f.type : ""}`,
    f.on_ground ? "on ground" : `^${fmtAlt(f.alt_ft)} ${f.speed_kt ?? "—"}kt`,
    f.origin || f.destination ? `${f.origin?.iata || "?"} ${f.destination?.iata || "?"}${f.eta ? " " + f.eta : ""}` : f.airline || f.country || "",
  ].filter(Boolean);

  return (
    <div ref={wrapRef} className="panel relative overflow-hidden h-[560px] text-fg">
      <div className="absolute left-3 right-3 top-2.5 z-10 flex flex-wrap items-start justify-between gap-2 pointer-events-none">
      <div className="pointer-events-auto flex flex-wrap items-center gap-2 rounded-xl bg-ink/80 backdrop-blur px-2 py-1.5 max-w-full">
        <span className="panel-h">Live network</span>
        <span className="inline-flex rounded-lg border border-line overflow-hidden text-[12px]">
          {([["sim", "Simulation (digital twin)"], ["live", "● Live ADS-B"]] as const).map(([k, l]) => (
            <button key={k} onClick={() => { setSource(k); setSelected(null); if (k === "live" && view === "india" && !cam) goView("delhi"); }}
              className={`px-2.5 py-1 font-semibold ${source === k ? (k === "live" ? "bg-ok/15 text-okfg" : "bg-act/15 text-actfg") : "text-dim hover:text-fg"}`}>{l}</button>
          ))}
        </span>
        {(Object.keys(VIEWS) as View[]).map((v) => (
          <button key={v} onClick={() => goView(v)}
            className={`chip border ${view === v && !cam ? "bg-act/15 border-act/60 text-actfg" : "border-line text-dim hover:text-fg"}`}>
            {VIEWS[v].label}
          </button>
        ))}
        <button onClick={() => setLabels(!labels)} className={`chip border ${labels ? "bg-act/15 border-act/60 text-actfg" : "border-line text-dim hover:text-fg"}`}>
          <Tag size={12} aria-hidden="true" /> Labels
        </button>
        <button onClick={() => setBasemap(!basemap)} className={`chip border ${basemap ? "bg-act/15 border-act/60 text-actfg" : "border-line text-dim hover:text-fg"}`}>
          <MapIcon size={12} aria-hidden="true" /> Map
        </button>
        <button onClick={() => setHeat(!heat)} aria-pressed={heat} title="Passengers on affected trips, per station"
          className={`chip border ${heat ? "bg-warn/15 border-warn/60 text-warnfg" : "border-line text-dim hover:text-fg"}`}>
          <Flame size={12} aria-hidden="true" /> Impact
        </button>
        {source === "sim" && waveKeys.length > 0 && (
          <span className="inline-flex items-center gap-1 text-[12px]" role="group" aria-label="Cascade waves">
            <span className="text-dim">Cascade</span>
            {[null, ...waveKeys].map((w) => (
              <button key={String(w)} onClick={() => setWaveSel(w)} aria-pressed={waveSel === w}
                title={w === null ? "Show every wave" : `Wave ${w}: ${waves[w].length} trips (${w === 0 ? "hit directly" : `knock-on, step ${w}`})`}
                className={`chip border !px-2 ${waveSel === w ? "bg-caution/20 border-caution/70 text-cautionfg" : "border-line text-dim hover:text-fg"}`}>
                {w === null ? "All" : w}
              </button>
            ))}
          </span>
        )}
      </div>
      <div className="pointer-events-auto flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-dim rounded-xl bg-ink/80 backdrop-blur px-2.5 py-1.5 max-w-full">
        {source === "sim" ? (
          <>
            <span className="flex items-center gap-1"><i className="inline-block w-3 h-[2px] bg-slate-500" /> on time</span>
            <span className="flex items-center gap-1"><i className="inline-block w-3 h-[2px] bg-amber-400" /> delayed</span>
            <span className="flex items-center gap-1"><i className="inline-block w-3 h-[2px] bg-rose-500" /> cancelled</span>
            <span className="flex items-center gap-1"><i className="inline-block w-3 h-[2px] bg-violet-400" /> rail</span>
          </>
        ) : (
          <span className={adsbErr || adsb?.stale ? "text-amber-300" : "text-emerald-300"}>
            {adsb ? `● ${adsb.airborne} airborne · ${adsb.enriched} identified${adsb.holding?.length ? ` · ${adsb.holding.length} holding near Delhi` : ""} · data ${Math.round(dt)}s old · ${adsb.source_short || "OpenSky ADS-B"}${adsb.stale ? " (rate-limited, last known)" : ""}`
              : adsbErr ? `Live feed unavailable: ${adsbErr}` : "Connecting to live ADS-B feed…"}
          </span>
        )}
      </div>
      </div>
      <svg ref={svgRef} viewBox={`0 0 ${W} ${H}`} className="map-svg w-full h-[560px] cursor-grab active:cursor-grabbing select-none" style={{ touchAction: "none" }}
        onClick={() => setSelected(null)}
        onClickCapture={(e) => {
          if (suppressClick.current) {
            suppressClick.current = false;
            e.stopPropagation();
          }
        }}
        onPointerDown={(e) => {
          if (e.button === 0) drag.current = { x: e.clientX, y: e.clientY, cam: cam ?? camOf(view), moved: false };
        }}
        onPointerMove={(e) => {
          const d = drag.current;
          if (!d) return;
          const dx = e.clientX - d.x;
          const dy = e.clientY - d.y;
          if (!d.moved && Math.hypot(dx, dy) < 4) return;
          if (!d.moved) {
            d.moved = true;
            try {
              e.currentTarget.setPointerCapture(e.pointerId); // keep panning even if the pointer leaves the map
            } catch {
              /* some pens / synthetic pointers can't be captured; panning still works */
            }
          }
          const r = e.currentTarget.getBoundingClientRect();
          const b = boxOf(d.cam, W);
          setCam(clampCam({ span: d.cam.span, lon: d.cam.lon - (dx / r.width) * (b.lon[1] - b.lon[0]), my: d.cam.my + (dy / r.height) * d.cam.span }));
        }}
        onPointerUp={() => {
          if (drag.current?.moved) suppressClick.current = true;
          drag.current = null;
        }}
        onPointerCancel={() => (drag.current = null)}
        onDoubleClick={(e) => {
          const m = toMap(e.clientX, e.clientY);
          zoomAt(1 / 1.8, m.x, m.y);
        }}>
        <defs>
          <radialGradient id="storm">
            <stop offset="0%" stopColor="#f43f5e" stopOpacity="0.55" />
            <stop offset="45%" stopColor="#a855f7" stopOpacity="0.25" />
            <stop offset="100%" stopColor="#0ea5e9" stopOpacity="0" />
          </radialGradient>
          <pattern id="grid" width="32" height="32" patternUnits="userSpaceOnUse">
            <path d="M32 0H0V32" fill="none" stroke="#0f1a2c" strokeWidth="1" />
          </pattern>
          <filter id="soft"><feGaussianBlur stdDeviation="2" /></filter>
        </defs>
        <rect width={W} height={H} fill="url(#grid)" />
        {/* coarse backdrop (few tiles, usually cached) so zooming never shows dark holes while sharper tiles load */}
        {basemap && box.tileZ > 5 && tilesFor({ ...box, tileZ: Math.max(4, box.tileZ - 3) }).map((t) => (
          <image key={`bg-${t.key}`} href={`${ESRI}/World_${tone}_Gray_Base/MapServer/tile/${t.z}/${t.ty}/${t.tx}`} x={t.x} y={t.y} width={t.w + 0.6} height={t.h + 0.6} preserveAspectRatio="none" />
        ))}
        {basemap && tilesFor(box).map((t) => (
          <g key={t.key}>
            <image href={`${ESRI}/World_${tone}_Gray_Base/MapServer/tile/${t.z}/${t.ty}/${t.tx}`} x={t.x} y={t.y} width={t.w + 0.6} height={t.h + 0.6} preserveAspectRatio="none" />
            <image href={`${ESRI}/World_${tone}_Gray_Reference/MapServer/tile/${t.z}/${t.ty}/${t.tx}`} x={t.x} y={t.y} width={t.w + 0.6} height={t.h + 0.6} preserveAspectRatio="none" opacity={0.75} />
          </g>
        ))}

        {/* impact heat: circle area ∝ passengers on affected trips touching the station */}
        {heat && Object.entries(heatBy).map(([sid, pax]) => {
          const s = stations[sid];
          if (!s || pax < 1) return null;
          const p = proj(box, s.lat, s.lon);
          const r = 8 + 34 * Math.sqrt(pax / heatMax);
          return (
            <g key={`heat-${sid}`} className="pointer-events-none">
              <circle cx={p.x} cy={p.y} r={r} fill="#f97316" fillOpacity={0.12 + 0.22 * (pax / heatMax)} filter="url(#soft)" />
              {zv !== "india" || pax / heatMax > 0.4 ? (
                <text x={p.x} y={p.y + r + 12} textAnchor="middle" fontSize={11} fontWeight={700} fill="#fdba74"
                  style={{ paintOrder: "stroke", stroke: "var(--map-halo)", strokeWidth: 3 }}>{Math.round(pax).toLocaleString("en-IN")} pax</text>
              ) : null}
            </g>
          );
        })}

        {/* storm cells (≈80 km radius) */}
        {weatherD.map((d) => {
          const p = P(d.station);
          // true 80 km radius (matches the backend's "aircraft inside the cell" count); kept visible on the India view
          const s0 = stations[d.station];
          const r = Math.max(40, s0 ? Math.abs(proj(box, s0.lat + 80 / 111, s0.lon).y - p.y) : 46);
          return (
            <g key={d.id}>
              <circle cx={p.x} cy={p.y} r={r} fill="url(#storm)" className="storm" />
              <circle cx={p.x} cy={p.y} r={r * 0.45} fill="none" stroke="#f43f5e" strokeOpacity=".6" className="pulse-ring" />
            </g>
          );
        })}

        {/* runway flooding: blue cell + label */}
        {floodD.map((d) => {
          const p = P(d.station);
          return (
            <g key={d.id} className="pointer-events-none">
              <circle cx={p.x} cy={p.y} r={34} fill="#0ea5e9" fillOpacity={0.16} stroke="#38bdf8" strokeOpacity={0.7} strokeDasharray="4 3" className="pulse-ring" />
              <text x={p.x + 12} y={p.y - 30} fill="#7dd3fc" fontSize={12} fontWeight={700}
                style={{ paintOrder: "stroke", stroke: "var(--map-halo)", strokeWidth: 3 }}>RWY 10/28 flooded</text>
            </g>
          );
        })}
        {/* departures backing up at an airport (flight status feed) */}
        {congestD.map((d) => {
          const p = P(d.station);
          return (
            <g key={d.id} className="pointer-events-none">
              <circle cx={p.x} cy={p.y} r={30} fill="none" stroke="#f59e0b" strokeWidth={2} strokeDasharray="5 4" className="pulse-ring" />
              <text x={p.x + 12} y={p.y + 34} fill="#fcd34d" fontSize={12} fontWeight={700}
                style={{ paintOrder: "stroke", stroke: "var(--map-halo)", strokeWidth: 3 }}>Departures backing up</text>
            </g>
          );
        })}
        {/* aircraft on ground (engine fault) */}
        {aogD.map((d) => {
          const p = P(d.station);
          return (
            <g key={d.id} className="pointer-events-none">
              <path d={PLANE} fill="#fb7185" stroke="#020617" strokeWidth={0.8} transform={`translate(${p.x - 22},${p.y + 4}) rotate(90) scale(1.3)`} />
              <text x={p.x - 8} y={p.y + 30} fill="#fda4af" fontSize={12} fontWeight={700} className="blink"
                style={{ paintOrder: "stroke", stroke: "var(--map-halo)", strokeWidth: 3 }}>{d.vehicle} AOG · engine</text>
            </g>
          );
        })}

        {source === "sim" && (
          <>
            {/* rail lines */}
            {trains.map((t) => {
              const stops = t.stops || [t.origin, t.dest];
              const pts = stops.map((s: string) => P(s));
              const col = t.status === "delayed" ? "#f59e0b" : "#8b5cf6";
              return (
                <polyline key={t.id} points={pts.map((p: any) => `${p.x},${p.y}`).join(" ")} fill="none" stroke={col}
                  strokeOpacity={t.status === "delayed" ? 0.8 : 0.35} strokeWidth={t.status === "delayed" ? 2 : 1.2} strokeDasharray="4 3" />
              );
            })}
            {activeAsset?.segment && (() => {
              const a = P(activeAsset.segment[0]);
              const b = P(activeAsset.segment[1]);
              return (
                <g>
                  <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="#f43f5e" strokeWidth={5} strokeOpacity={0.35} filter="url(#soft)" />
                  <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="#fb7185" strokeWidth={2.5} className="blink" />
                  <text x={(a.x + b.x) / 2 + 8} y={(a.y + b.y) / 2} fill="#fda4af" fontSize={11} fontWeight={700}>⚠ {activeAsset.asset_id || (activeAsset.kind === "status" ? "trains running late" : "signal failure")}</text>
                </g>
              );
            })()}

            {/* flight routes */}
            {Object.entries(routes).map(([k, r]) => {
              const { d } = arcPath(P(r.a), P(r.b));
              const col = r.worst === "cancelled" ? "#f43f5e" : r.worst === "delayed" ? "#fbbf24" : "#475569";
              const hit = r.wave !== undefined;
              const inWave = waveSel !== null && r.trips.some((t) => waveByTrip[t.id] === waveSel);
              return (
                <path key={k} d={d} fill="none" stroke={inWave ? "#f97316" : col} strokeWidth={inWave ? 3.2 : hit ? 2 : 1}
                  strokeOpacity={waveSel !== null && !inWave ? 0.12 : r.worst === "on_time" ? 0.35 : 0.85}
                  strokeDasharray={r.worst === "cancelled" ? "5 4" : undefined}
                  className={hit ? "wave" : ""} style={hit ? { animationDelay: `${(r.wave || 0) * 0.55}s` } : undefined}
                  onMouseEnter={() => setHover({ route: k, trips: r.trips })} onMouseLeave={() => setHover(null)} />
              );
            })}

            {/* trains (dots) and aircraft (icons) */}
            {simVehicles.map((v) => {
              const t = v.t;
              if (!inView(v.pt)) return null;
              if (t.mode === "train") {
                return (
                  <g key={t.id} onMouseEnter={() => setHover({ trip: t })} onMouseLeave={() => setHover(null)}>
                    <circle cx={v.pt.x} cy={v.pt.y} r={4} fill="#c4b5fd" />
                    <circle cx={v.pt.x} cy={v.pt.y} r={8} fill="#c4b5fd" opacity={0.18} />
                    {labels && zv !== "india" && <TagLabel x={v.pt.x} y={v.pt.y} lines={[`${t.number}`, `${t.origin} ${t.dest} ${hhmm(t.est_arr)}`]} color="#ddd6fe" />}
                  </g>
                );
              }
              const isSel = selected === t.id;
              const col = isSel ? "#facc15" : aogVeh.has(t.vehicle) ? "#fb7185" : t.delay >= 15 ? "#fcd34d" : "#5eead4";
              return (
                <g key={t.id} className="cursor-pointer" onClick={(e) => { e.stopPropagation(); setSelected(t.id); }}
                  onMouseEnter={() => setHover({ trip: t })} onMouseLeave={() => setHover(null)}>
                  <path d={PLANE} fill={col} stroke="#020617" strokeWidth={0.8}
                    transform={`translate(${v.pt.x},${v.pt.y}) rotate(${v.hdg}) scale(${iconScale * (isSel ? 1.3 : 1)})`} />
                  {(isSel || hover?.trip?.id === t.id || labels) && <TagLabel x={v.pt.x} y={v.pt.y} lines={simLabel(v)} color={isSel ? "#fef08a" : "#f1f5f9"} />}
                </g>
              );
            })}
          </>
        )}

        {/* live ADS-B aircraft */}
        {source === "live" && liveFlights.map((f) => {
          if (!inView(f.pt)) return null;
          const isSel = selected === f.icao24;
          const inStorm = stormIds.has(f.callsign || f.icao24);
          const col = isSel ? "#facc15" : f.on_ground ? "#64748b" : inStorm ? "#fb7185" : f.holding ? "#f59e0b" : "#5eead4";
          const showLbl = isSel || hover?.live === f.icao24 || f.holding || (labels && (zv !== "india" || inStorm));
          return (
            <g key={f.icao24} className="cursor-pointer" onClick={(e) => { e.stopPropagation(); setSelected(f.icao24); }}
              onMouseEnter={() => setHover({ live: f.icao24 })} onMouseLeave={() => setHover(null)}>
              <path d={PLANE} fill={col} stroke="#020617" strokeWidth={0.8}
                transform={`translate(${f.pt.x},${f.pt.y}) rotate(${f.heading || 0}) scale(${iconScale * (f.on_ground ? 0.7 : 1) * (isSel ? 1.3 : 1)})`} />
              {showLbl && <TagLabel x={f.pt.x} y={f.pt.y} lines={liveLabel(f)} color={isSel ? "#fef08a" : "#f1f5f9"} />}
            </g>
          );
        })}

        {/* stations */}
        {Object.values(stations).map((s: any) => {
          const p = proj(box, s.lat, s.lon);
          if (!inView(p)) return null;
          const isRail = s.kind === "rail";
          if (isRail && source === "live") return null;
          const showLabel = !isRail || zv !== "india" || s.id === "NDLS";
          const closed = closureD.some((d) => d.station === s.id);
          const dx = isRail ? 7 : 8;
          const dy = isRail ? 12 : -7;
          return (
            <g key={s.id} className="pointer-events-none">
              {isRail ? (
                <rect x={p.x - 3} y={p.y - 3} width={6} height={6} rx={1.5} fill="#1e1b4b" stroke="#a78bfa" strokeWidth={1.2} />
              ) : (
                <circle cx={p.x} cy={p.y} r={s.hub ? 5.5 : 3.6} fill={closed ? "#f43f5e" : "#0b1220"}
                  stroke={closed ? "#fecdd3" : s.hub ? "#22d3ee" : "#64748b"} strokeWidth={1.4} />
              )}
              {showLabel && (
                <text x={p.x + dx} y={p.y + dy} fontSize={zv === "india" ? 12.5 : 13.5} fontWeight={s.hub ? 700 : 500}
                  fill={closed ? "#fda4af" : isRail ? "#c4b5fd" : "#cbd5e1"}>
                  {s.id}
                  {zv !== "india" && <tspan fill="#64748b" fontWeight={400}> {s.name}</tspan>}
                </text>
              )}
            </g>
          );
        })}
      </svg>

      {/* zoom controls */}
      <div className="absolute right-3 top-1/2 -translate-y-1/2 z-10 flex flex-col rounded-xl bg-ink/85 backdrop-blur border border-line overflow-hidden">
        <button className="h-9 w-9 grid place-items-center text-[18px] font-bold hover:bg-panel2 focus-visible:bg-panel2" aria-label="Zoom in" title="Zoom in (or scroll / double-click on the map)" onClick={() => zoomAt(1 / 1.5)}>+</button>
        <button className="h-9 w-9 grid place-items-center text-[18px] font-bold border-t border-line hover:bg-panel2 focus-visible:bg-panel2" aria-label="Zoom out" title="Zoom out" onClick={() => zoomAt(1.5)}>−</button>
        <button className="h-9 w-9 grid place-items-center text-[15px] border-t border-line hover:bg-panel2 focus-visible:bg-panel2 disabled:opacity-35" aria-label="Reset map view" title="Back to the selected view" disabled={!cam} onClick={() => setCam(null)}>⟲</button>
      </div>

      {/* selected-aircraft card */}
      {sel && (
        <div className="absolute right-4 top-12 z-20 panel px-4 py-3 text-xs w-[270px] slide-in">
          {source === "live" ? (
            <div className="space-y-1">
              <div className="flex items-center justify-between">
                <b className="text-sm text-yellow-200">{sel.flight || sel.callsign || sel.icao24}</b>
                <span className="chip border border-emerald-500/50 text-emerald-300">● LIVE ADS-B</span>
              </div>
              <div className="text-slate-300">{sel.airline || sel.country}</div>
              {(sel.origin || sel.destination) && (
                <div className="num"><b>{sel.origin?.iata || "?"}</b> {sel.origin?.city} → <b>{sel.destination?.iata || "?"}</b> {sel.destination?.city}</div>
              )}
              <div className="text-dim">{sel.type_full || sel.type || "Type pending lookup…"}{sel.registration && ` · ${sel.registration}`}</div>
              <div className="grid grid-cols-2 gap-x-3 gap-y-0.5 num pt-1">
                <span className="text-dim">Altitude</span><span>{sel.on_ground ? "on ground" : `${fmtAlt(sel.alt_ft)} ft`}</span>
                <span className="text-dim">Ground speed</span><span>{sel.speed_kt ?? "—"} kt</span>
                <span className="text-dim">Heading</span><span>{sel.heading}°</span>
                <span className="text-dim">Vertical rate</span><span>{sel.vrate_fpm > 0 ? "+" : ""}{sel.vrate_fpm} fpm</span>
                <span className="text-dim">Squawk</span><span>{sel.squawk || "—"}</span>
                <span className="text-dim">ETA (est.)</span><span>{sel.eta ? `${sel.eta} IST (${sel.eta_min} min)` : "—"}</span>
              </div>
              {stormIds.has(sel.callsign || sel.icao24) && <div className="text-rose-300 pt-1">⚠ Inside the active storm cell</div>}
            </div>
          ) : (() => {
            const t = sel.t;
            const { alt, spd } = simProfile(t, sel.frac);
            return (
              <div className="space-y-1">
                <div className="flex items-center justify-between">
                  <b className="text-sm text-yellow-200">{t.number}</b>
                  <span className="chip border border-cyan-500/50 text-cyan-200">SIMULATED</span>
                </div>
                <div className="text-slate-300">{t.name}</div>
                <div className="text-dim">{t.vtype} · {t.vehicle} · {t.load}/{t.capacity} pax</div>
                <div className="grid grid-cols-2 gap-x-3 gap-y-0.5 num pt-1">
                  <span className="text-dim">Scheduled</span><span>{hhmm(t.sched_dep)} → {hhmm(t.sched_arr)}</span>
                  <span className="text-dim">Estimated</span><span>{hhmm(t.est_dep)} → {hhmm(t.est_arr)}</span>
                  <span className="text-dim">Delay</span><span className={t.delay > 0 ? "text-amber-300" : "text-emerald-300"}>{t.delay > 0 ? `+${t.delay} min` : "on time"}</span>
                  <span className="text-dim">Altitude</span><span>{fmtAlt(alt)} ft</span>
                  <span className="text-dim">Speed</span><span>{spd} kt</span>
                  <span className="text-dim">Heading</span><span>{Math.round((sel.hdg + 360) % 360)}°</span>
                </div>
                {t.disruption && <div className="text-rose-300 pt-1">⚠ Affected by {t.disruption}</div>}
              </div>
            );
          })()}
        </div>
      )}

      <div className="absolute right-4 bottom-[54px] text-[9px] text-dim/70">{basemap && "Basemap © Esri, HERE, Garmin, © OpenStreetMap contributors"}</div>

      {/* weather + clock readout */}
      <div className="absolute left-4 bottom-3 flex gap-2">
        {["DEL", "BOM", "BLR"].map((c) => {
          const w = live.weather?.[c];
          if (!w) return null;
          const bad = (w.gust_kt || 0) >= 35 || (w.weather_code || 0) >= 95;
          return (
            <div key={c} className={`rounded-lg border px-2.5 py-1.5 text-[11px] ${bad ? "border-rose-500/50 bg-rose-500/10" : "border-line bg-ink/70"}`}>
              <div className="font-semibold text-slate-200">{c} <span className="text-dim font-normal">{w.condition}</span>
                {w.source && (
                  <span title={w.source === "live" ? "Real current conditions from Open-Meteo (refreshed every 10 min)" : w.source === "scenario" ? "Injected disruption scenario" : "Offline simulated baseline"}
                    className={`ml-1.5 chip !py-0 border ${w.source === "live" ? "border-emerald-500/50 text-emerald-300" : w.source === "scenario" ? "border-rose-500/50 text-rose-300" : "border-line text-dim"}`}>
                    {w.source === "live" ? "● LIVE" : w.source === "scenario" ? "SCENARIO" : "SIM"}
                  </span>
                )}
              </div>
              <div className="num text-dim">gust {Math.round(w.gust_kt)}kt · vis {Math.round((w.visibility_m || 0) / 100) / 10}km</div>
            </div>
          );
        })}
        {source === "live" && (adsb?.storm_cells || []).map((c: any) => (
          <div key={c.disruption_id} className="rounded-lg border border-rose-500/50 bg-rose-500/10 px-2.5 py-1.5 text-[11px]">
            <div className="font-semibold text-rose-200">{c.station} storm cell · {c.radius_km} km</div>
            <div className="num text-dim">{c.airborne.length} real aircraft airborne · {c.on_ground} on ground</div>
          </div>
        ))}
      </div>
      <div className="absolute right-4 bottom-3 text-right">
        <div className="text-[10px] text-dim uppercase tracking-widest">{source === "live" ? "Real time (IST)" : scrub ? `Projected +${scrub} min` : "Sim time (IST)"}</div>
        <div className={`num text-2xl font-semibold ${scrub && source === "sim" ? "text-amber-300" : "text-cyan-200"}`}>{hhmm(source === "live" ? istNow() : now)}</div>
      </div>

      {/* time scrubber: where every train and aircraft will be under the current plan */}
      {source === "sim" && (
        <div className="absolute left-4 bottom-[64px] z-10 flex items-center gap-2 rounded-xl bg-ink/85 backdrop-blur border border-line px-3 py-1.5 text-[12px]">
          <label htmlFor="map-scrub" className="text-dim whitespace-nowrap">Look ahead</label>
          <input id="map-scrub" type="range" min={0} max={240} step={5} value={scrub} onChange={(e) => setScrub(Number(e.target.value))} className="w-36 sm:w-48"
            aria-valuetext={scrub ? `${scrub} minutes ahead, ${hhmm(now)}` : "now"} />
          <span className="num w-14">{scrub ? `+${scrub}m` : "now"}</span>
          {scrub > 0 && <button className="btn btn-ghost !py-0 !px-1.5 text-[12px]" onClick={() => setScrub(0)}>Now</button>}
        </div>
      )}

      {/* trips in the selected cascade wave */}
      {source === "sim" && waveSel !== null && waves[waveSel] && (
        <div className="absolute left-3 top-[88px] z-20 panel px-3 py-2 text-[12px] w-[260px] max-h-[300px] overflow-auto scroll-thin slide-in">
          <div className="flex items-center justify-between mb-1">
            <b>Wave {waveSel} · {waves[waveSel].length} trips</b>
            <button className="btn btn-ghost !px-1 !py-0" aria-label="Close wave list" onClick={() => setWaveSel(null)}>×</button>
          </div>
          <p className="text-dim mb-1">{waveSel === 0 ? "Hit directly by the event." : `Delayed because a trip in wave ${waveSel - 1} was (same aircraft, crew or connecting passengers).`}</p>
          <ul className="space-y-0.5 num">
            {waves[waveSel].slice().sort((a: any, b: any) => b.delay - a.delay).map((t: any) => (
              <li key={t.id} className="flex justify-between gap-2"><span>{t.number} {t.origin}→{t.dest}</span><span className={t.delay > 0 ? "text-amber-300" : "text-dim"}>{t.delay > 0 ? `+${t.delay}m` : "—"} · {t.pax}</span></li>
            ))}
          </ul>
        </div>
      )}

      {hover && !hover.live && !(hover.trip && hover.trip.mode === "flight") && (
        <div className="absolute left-1/2 -translate-x-1/2 top-12 panel px-3 py-2 text-xs max-w-[420px] z-20 pointer-events-none">
          {hover.trip ? (
            <div><b>{hover.trip.number}</b> {hover.trip.origin}→{hover.trip.dest} · {hhmm(hover.trip.est_dep)}–{hhmm(hover.trip.est_arr)}
              {hover.trip.delay > 0 && <span className="text-amber-300"> (+{hover.trip.delay}m)</span>} · {hover.trip.load}/{hover.trip.capacity} pax</div>
          ) : (
            <div className="space-y-0.5">
              {hover.trips.slice(0, 6).map((t: any) => (
                <div key={t.id} className="num">
                  <b>{t.number}</b> {t.vtype} {t.origin}→{t.dest} {hhmm(t.sched_dep)}
                  {t.status === "cancelled" ? <span className="text-rose-300"> CANCELLED</span> : t.delay > 0 ? <span className="text-amber-300"> → {hhmm(t.est_dep)} (+{t.delay}m)</span> : <span className="text-emerald-300"> on time</span>}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
