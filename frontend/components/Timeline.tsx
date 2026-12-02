"use client";
import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api";
import { hhmm, n } from "@/lib/format";
import { ModeIcon } from "./icons";

const PLAN_COLORS = ["var(--plan-a)", "var(--plan-b)", "var(--plan-c)"];
const MAX_ROWS = 24;

type Row = { id: string; number: string; mode: string; origin: string; dest: string; pax: number; sched: number; before: number; after: number | null; afterDelay: number; cancelled: boolean; planOnly?: boolean };

/**
 * Before / after: each affected departure on a time axis. The hatched grey bar is how late it leaves if nobody acts
 * (the Impact agent's do-nothing propagation); the coloured bar is how late it leaves under the chosen plan.
 */
export function TimelinePanel({ live, did }: { live: any; did: string | null }) {
  const im = did ? live.impacts?.[did] : null;
  const d = did ? live.disruptions?.[did] : null;
  const payload = did ? live.plans?.[did] : null;
  const plans: any[] = payload?.plans || [];
  const [pick, setPick] = useState<string | null>(null);
  const [detail, setDetail] = useState<Record<string, any>>({});
  const [asTable, setAsTable] = useState(false);
  const [hover, setHover] = useState<string | null>(null);

  const planId = pick && plans.some((p) => p.id === pick) ? pick : (plans.find((p) => p.recommended) || plans[0])?.id;
  const planIdx = Math.max(0, plans.findIndex((p) => p.id === planId));
  const plan = plans[planIdx];

  useEffect(() => {
    if (!planId || detail[planId]) return;
    api(`/api/plans/${planId}`).then((r) => setDetail((x) => ({ ...x, [planId]: r }))).catch(() => {});
  }, [planId]);

  const rows: Row[] = useMemo(() => {
    if (!im?.affected_trips) return [];
    const sched = detail[planId || ""]?.schedule as any[] | undefined;
    const byId: Record<string, any> = {};
    for (const s of sched || []) byId[s.id] = s;
    const affected = new Set((im.affected_trips as any[]).map((t) => t.id));
    const fromImpact: Row[] = (im.affected_trips as any[])
      .slice()
      .sort((a, b) => b.delay - a.delay)
      .slice(0, MAX_ROWS)
      .map((t) => {
        const s = byId[t.id];
        const cancelled = s?.status === "cancelled";
        const after = !sched ? null : cancelled ? null : s ? s.est_dep : t.sched_dep;
        return { id: t.id, number: t.number, mode: t.mode, origin: t.origin, dest: t.dest, pax: t.pax, sched: t.sched_dep, before: t.est_dep,
          after, afterDelay: !sched ? 0 : cancelled ? 0 : s ? s.delay : 0, cancelled };
      });
    // trips the plan itself changes that would otherwise run on time (e.g. short-haul legs cancelled for a rail bridge)
    const fromPlan: Row[] = (sched || [])
      .filter((s) => !affected.has(s.id) && (s.status === "cancelled" || s.delay >= 5))
      .map((s) => ({ id: s.id, number: s.number, mode: s.mode || "flight", origin: s.origin, dest: s.dest, pax: 0, sched: s.sched_dep,
        before: s.sched_dep, after: s.status === "cancelled" ? null : s.est_dep, afterDelay: s.status === "cancelled" ? 0 : s.delay,
        cancelled: s.status === "cancelled", planOnly: true }));
    return [...fromImpact, ...fromPlan].sort((a, b) => a.sched - b.sched);
  }, [im, detail, planId]);

  if (!did || !d) return <div className="text-sm text-dim p-6 text-center">Select a disruption to see its departures before and after the plan.</div>;
  if (!im) return <TimelineSkeleton />;
  if (!rows.length) return <div className="text-sm text-dim p-6 text-center">No departures are delayed by this event.</div>;
  const loaded = !!detail[planId || ""];

  // time axis
  const t0 = Math.floor((Math.min(...rows.map((r) => r.sched), d.start ?? Infinity) - 20) / 60) * 60;
  const t1 = Math.ceil((Math.max(...rows.map((r) => Math.max(r.before, r.after ?? 0))) + 20) / 60) * 60;
  const W = 1000, LEFT = 150, RIGHT = 16, ROW = 26, TOP = 26;
  const H = TOP + rows.length * ROW + 8;
  const x = (m: number) => LEFT + ((m - t0) / (t1 - t0)) * (W - LEFT - RIGHT);
  const ticks: number[] = [];
  const step = t1 - t0 > 600 ? 120 : 60;
  for (let m = t0; m <= t1; m += step) ticks.push(m);

  const sumBefore = rows.reduce((a, r) => a + (r.before - r.sched) * r.pax, 0);
  const sumAfter = rows.reduce((a, r) => a + r.afterDelay * r.pax, 0);
  const cancelledN = rows.filter((r) => r.cancelled).length;
  const planOnlyN = rows.filter((r) => r.planOnly).length;
  const color = PLAN_COLORS[planIdx] || PLAN_COLORS[0];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <div role="radiogroup" aria-label="Plan to compare" className="flex gap-1">
          {plans.map((p, k) => (
            <button key={p.id} role="radio" aria-checked={p.id === planId} onClick={() => setPick(p.id)}
              className={`chip border ${p.id === planId ? "border-act/70 bg-act/10 text-fg" : "border-line text-dim hover:text-fg"}`}>
              <i className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: PLAN_COLORS[k] }} /> {p.label} · {p.title}{p.recommended ? " ✦" : ""}
            </button>
          ))}
        </div>
        <span className="flex items-center gap-3 text-[12.5px] text-fg2">
          <span className="flex items-center gap-1.5"><i className="inline-block h-2.5 w-4 rounded-sm hatch" /> If nobody acts</span>
          <span className="flex items-center gap-1.5"><i className="inline-block h-2.5 w-4 rounded-sm" style={{ background: color }} /> With plan {plan?.label}</span>
          <span className="flex items-center gap-1.5"><i className="inline-block h-3 w-[2px] bg-fg2" /> Scheduled</span>
        </span>
        <button className="btn btn-ghost !py-1 text-[12.5px] ml-auto" onClick={() => setAsTable(!asTable)} aria-pressed={asTable}>{asTable ? "Show chart" : "Show as table"}</button>
      </div>

      <div className="grid sm:grid-cols-3 gap-2">
        <Stat label="Passenger-minutes of delay, if nobody acts" value={n(sumBefore)} />
        <Stat label={`Passenger-minutes of delay, plan ${plan?.label ?? ""}`} value={loaded ? n(sumAfter) : "…"}
          sub={loaded && sumBefore > 0 ? deltaText(sumBefore, sumAfter) : undefined} />
        <Stat label="Departures cancelled by the plan" value={loaded ? String(cancelledN) : "…"} sub={cancelledN ? "passengers rebooked" : undefined} />
      </div>

      {asTable ? (
        <div className="rounded-xl border border-line overflow-auto max-h-[520px] scroll-thin">
          <table className="w-full text-[13px]">
            <thead className="text-dim sticky top-0 bg-panel"><tr>{["Trip", "Route", "Scheduled", "If nobody acts", `Plan ${plan?.label ?? ""}`, "Passengers"].map((h) => <th key={h} className="text-left px-3 py-1.5 font-medium">{h}</th>)}</tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className="border-t border-line/60">
                  <td className="px-3 py-1 num font-bold">{r.number}</td><td className="px-3">{r.origin}→{r.dest}</td>
                  <td className="px-3 num">{hhmm(r.sched)}</td>
                  <td className="px-3 num">{hhmm(r.before)} <span className="text-warn">+{Math.round(r.before - r.sched)}m</span></td>
                  <td className="px-3 num">{!loaded ? "…" : r.cancelled ? <span className="text-dim">cancelled</span> : <>{hhmm(r.after)} <span className={r.afterDelay >= 15 ? "text-caution" : "text-ok"}>+{r.afterDelay}m</span></>}</td>
                  <td className="px-3 num">{r.pax}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="rounded-xl border border-line p-2 overflow-x-auto scroll-thin">
          <svg viewBox={`0 0 ${W} ${H}`} className="w-full min-w-[720px]" role="img"
            aria-label={`Departure times of ${rows.length} affected trips, if nobody acts and under plan ${plan?.label}`}>
            <defs>
              <pattern id="tl-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                <rect width="6" height="6" style={{ fill: "var(--color-track)" }} />
                <line x1="0" y1="0" x2="0" y2="6" style={{ stroke: "var(--color-dim)" }} strokeWidth="2" />
              </pattern>
            </defs>
            {/* disruption window */}
            {d.start != null && d.est_duration != null && (
              <g>
                <rect x={x(Math.max(t0, d.start))} y={TOP - 6} width={Math.max(0, x(Math.min(t1, d.start + d.est_duration)) - x(Math.max(t0, d.start)))} height={H - TOP}
                  style={{ fill: "var(--color-warn)" }} fillOpacity={0.07} />
                <text x={x(Math.max(t0, d.start)) + 4} y={H - 4} fontSize="11" style={{ fill: "var(--color-dim)" }}>disruption window</text>
              </g>
            )}
            {ticks.map((m) => (
              <g key={m}>
                <line x1={x(m)} x2={x(m)} y1={TOP - 6} y2={H} style={{ stroke: "var(--color-line)" }} strokeDasharray="2 4" />
                <text x={x(m)} y={14} textAnchor="middle" fontSize="12" className="num" style={{ fill: "var(--color-dim)" }}>{hhmm(m)}</text>
              </g>
            ))}
            {rows.map((r, i) => {
              const y = TOP + i * ROW;
              const mid = y + ROW / 2;
              const dim = hover && hover !== r.id ? 0.4 : 1;
              return (
                <g key={r.id} opacity={dim} onMouseEnter={() => setHover(r.id)} onMouseLeave={() => setHover(null)}>
                  <title>{`${r.number} ${r.origin}→${r.dest} · ${r.pax} passengers\nScheduled ${hhmm(r.sched)}\nIf nobody acts ${hhmm(r.before)} (+${Math.round(r.before - r.sched)} min)\n${!loaded ? "" : r.cancelled ? `Plan ${plan?.label}: cancelled, passengers rebooked` : `Plan ${plan?.label}: ${hhmm(r.after)} (+${r.afterDelay} min)`}`}</title>
                  <rect x={0} y={y} width={W} height={ROW} fill="transparent" />
                  {i % 2 === 0 && <rect x={LEFT} y={y} width={W - LEFT - RIGHT} height={ROW} style={{ fill: "var(--color-hover)" }} fillOpacity={0.5} />}
                  <foreignObject x={4} y={y + 4} width={20} height={18}><ModeIcon mode={r.mode} size={14} className="text-dim" /></foreignObject>
                  <text x={24} y={mid + 4} fontSize="12.5" fontWeight="700" className="num" style={{ fill: "var(--color-fg)" }}>{r.number}</text>
                  <text x={86} y={mid + 4} fontSize="11.5" style={{ fill: "var(--color-dim)" }}>{r.origin}→{r.dest}{r.planOnly ? " *" : ""}</text>
                  {/* do-nothing delay */}
                  <rect x={x(r.sched)} y={y + 4} width={Math.max(2, x(r.before) - x(r.sched))} height={8} rx={2} fill="url(#tl-hatch)" />
                  {/* plan */}
                  {loaded && (r.cancelled ? (
                    <text x={x(r.sched) + 6} y={y + 23} fontSize="11" fontWeight="700" style={{ fill: "var(--color-fg2)" }}>✕ cancelled, rebooked</text>
                  ) : (
                    <rect x={x(r.sched)} y={y + 14} width={Math.max(2, x(r.after as number) - x(r.sched))} height={8} rx={2} style={{ fill: color }} />
                  ))}
                  <line x1={x(r.sched)} x2={x(r.sched)} y1={y + 2} y2={y + ROW - 2} style={{ stroke: "var(--color-fg2)" }} strokeWidth={2} />
                  {/* one direct label per row: the change, or the delay when the plan leaves it as is */}
                  {(() => {
                    const was = Math.round(r.before - r.sched);
                    const end = Math.max(x(r.before), loaded && !r.cancelled ? x(r.after as number) : 0);
                    const changed = loaded && !r.cancelled && Math.abs(was - r.afterDelay) >= 5;
                    if (r.cancelled && loaded) return null;
                    return (
                      <text x={end + 6} y={mid + 4} fontSize="11.5" className="num" style={{ fill: "var(--color-fg2)" }}>
                        {changed ? <><tspan style={{ fill: "var(--color-dim)" }}>+{was}m → </tspan><tspan fontWeight="700" style={{ fill: "var(--color-fg)" }}>+{r.afterDelay}m</tspan></> : `+${loaded ? r.afterDelay : was}m`}
                      </text>
                    );
                  })()}
                </g>
              );
            })}
          </svg>
        </div>
      )}
      <p className="text-[12.5px] text-dim">
        The {rows.length - planOnlyN} most delayed of {im.affected_trips.length} affected departures{planOnlyN ? `, plus ${planOnlyN} marked * that plan ${plan?.label} changes although they would otherwise run on time` : ""}. Grey hatched bars are the Impact agent&apos;s do-nothing propagation; coloured bars are the engine&apos;s schedule for the plan. Hover a row for details.
      </p>
    </div>
  );
}

// "38% less" only when the plan actually moves departures; otherwise say where its benefit lies
function deltaText(before: number, after: number): { text: string; good: boolean } {
  const pct = Math.round((1 - after / before) * 100);
  if (Math.abs(pct) < 2) return { text: "about the same: this plan saves through crew and rebooking, not departure times", good: false };
  return pct > 0 ? { text: `${pct}% less`, good: true } : { text: `${-pct}% more`, good: false };
}

function Stat({ label, value, sub }: { label: string; value: string; sub?: string | { text: string; good: boolean } }) {
  const s = typeof sub === "string" ? { text: sub, good: false } : sub;
  return (
    <div className="rounded-xl border border-line p-3">
      <div className="text-[12px] text-dim">{label}</div>
      <div className="num text-[22px] text-fg leading-tight">{value}</div>
      {s && <div className={`text-[12.5px] mt-0.5 ${s.good ? "text-okfg" : "text-dim"}`}>{s.text}</div>}
    </div>
  );
}

export function TimelineSkeleton() {
  return (
    <div className="space-y-2 p-2" aria-busy="true" aria-label="Loading">
      <div className="grid sm:grid-cols-3 gap-2">{[0, 1, 2].map((i) => <div key={i} className="skeleton h-16" />)}</div>
      {Array.from({ length: 7 }).map((_, i) => <div key={i} className="skeleton h-5" style={{ width: `${55 + ((i * 37) % 40)}%` }} />)}
    </div>
  );
}
