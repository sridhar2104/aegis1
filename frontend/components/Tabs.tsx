"use client";
import { useEffect, useRef, useState } from "react";
import { api, download, post } from "@/lib/api";
import { LANG, hhmm, inr, n, isPet, needLabel } from "@/lib/format";
import { Camera, Download, Image as ImageIcon, Megaphone, PawPrint, Send, Smartphone, Timer, Video } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { ModeIcon } from "./icons";

/* ------------------------------------------------------------------ Impact */
const PRIORITY_FILTERS: [string, string][] = [["", "All"], ["minor", "Minors alone"], ["medical", "Medical"], ["wheelchair", "Wheelchair"], ["pets", "With pets"], ["loyalty", "Loyalty"]];
export function ImpactPanel({ live, did }: { live: any; did: string | null }) {
  const im = did ? live.impacts[did] : null;
  const [group, setGroup] = useState("");
  if (!im) return <div className="text-sm text-dim p-6 text-center">The Impact agent will map the cascade once a disruption is detected.</div>;
  const rows: any[] = im.priority_pax || [];
  const shown = group ? rows.filter((p) => p.groups?.includes(group)) : rows.filter((p) => p.rank <= 40);
  const tiles = [
    ["Flights affected", im.flights_affected], ["Trains affected", im.trains_affected], ["Passengers", n(im.pax_affected)],
    ["Missed connections", im.missed_connections], ["Need rebooking", n(im.needs_rebooking)], ["Crew duty breaches", im.crew_breaches?.length],
    ["Priority passengers", im.priority_count], ["Cascade waves", im.max_wave],
  ];
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-8 gap-2">
        {tiles.map(([l, v]) => (
          <div key={l as string} className="rounded-xl border border-line p-3"><div className="text-[11px] text-dim">{l}</div><div className="num text-lg font-semibold text-cautionfg">{v ?? "—"}</div></div>
        ))}
      </div>
      <div className="text-[12px] text-dim">
        Dependency graph: {im.graph?.nodes} trips · {im.graph?.edges} rotation / crew / connection edges · {im.cascade?.length} knock-on edges.
        {" "}{im.baseline_label}: <b className="text-warn">{inr(im.baseline?.direct_cost)}</b>, {n(im.baseline?.stranded_overnight)} stranded.
      </div>
      <div className="grid xl:grid-cols-[1.3fr_1fr] gap-4">
        <div className="rounded-xl border border-line overflow-hidden">
          <div className="panel-h px-3 pt-3 pb-2">Impacted flights &amp; trains (do-nothing propagation)</div>
          <div className="max-h-80 overflow-auto scroll-thin">
            <table className="w-full text-[12px]">
              <thead className="text-dim sticky top-0 bg-panel"><tr>{["", "Trip", "Route", "Sched", "Est.", "Delay", "Pax", "Wave"].map((h) => <th key={h} className="text-left px-3 py-1.5 font-medium">{h}</th>)}</tr></thead>
              <tbody>
                {im.affected_trips.map((t: any) => (
                  <tr key={t.id} className="border-t border-line/60">
                    <td className="px-3 text-dim"><ModeIcon mode={t.mode} size={14} /></td>
                    <td className="px-3 py-1 num font-semibold">{t.number}</td>
                    <td className="px-3">{t.origin}→{t.dest}</td>
                    <td className="px-3 num">{hhmm(t.sched_dep)}</td>
                    <td className="px-3 num">{hhmm(t.est_dep)}</td>
                    <td className={`px-3 num ${t.delay >= 120 ? "text-warn" : t.delay >= 15 ? "text-caution" : ""}`}>+{t.delay}m</td>
                    <td className="px-3 num">{t.pax}</td>
                    <td className="px-3 num">{t.wave ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        <div className="space-y-4">
          <div className="rounded-xl border border-line overflow-hidden">
            <div className="panel-h px-3 pt-3 pb-2">Crew duty-time breaches (FDP 13h)</div>
            {im.crew_breaches?.length ? (
              <table className="w-full text-[12px]">
                <tbody>
                  {im.crew_breaches.map((b: any) => (
                    <tr key={b.crew_set} className="border-t border-line/60">
                      <td className="px-3 py-1.5"><div className="font-semibold num">{b.trip_number}</div><div className="text-dim">{b.crew_set}</div></td>
                      <td className="px-3 text-dim">{(b.crew || []).join(" · ")}</td>
                      <td className="px-3 text-warn num whitespace-nowrap">+{b.over_by}m over<br /><span className="text-dim">limit {b.limit_hhmm}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : <div className="px-3 pb-3 text-[12px] text-dim">No crew legality issues.</div>}
          </div>
          <div className="rounded-xl border border-line overflow-hidden">
            <div className="px-3 pt-3 pb-2 space-y-2">
              <div className="panel-h">Priority passengers ({im.priority_count})</div>
              <p className="text-[12px] text-dim">The + numbers are priority points. The traveller with the most points is rebooked and notified first.</p>
              <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter priority passengers">
                {PRIORITY_FILTERS.map(([k, label]) => {
                  const count = k ? im.priority_groups?.[k] ?? 0 : im.priority_count;
                  return (
                    <button key={k} type="button" aria-pressed={group === k} disabled={!!k && !count} onClick={() => setGroup(k)}
                      className={`chip border disabled:opacity-45 ${group === k ? "border-act/60 text-actfg bg-act/10" : "border-line text-dim hover:text-fg"}`}>
                      {k === "pets" && <PawPrint size={12} aria-hidden="true" />} {label} <span className="num">{n(count)}</span>
                    </button>
                  );
                })}
              </div>
              {shown.length < (group ? im.priority_groups?.[group] ?? 0 : im.priority_count) && <div className="text-[12px] text-dim">Showing the highest {shown.length}.</div>}
            </div>
            <div className="max-h-96 overflow-auto scroll-thin">
              <table className="w-full text-[12px]">
                <thead className="text-dim sticky top-0 bg-panel"><tr>{["Rank", "Passenger", "Points", "Trip"].map((x) => <th key={x} className="text-left px-3 py-1.5 font-medium">{x}</th>)}</tr></thead>
                <tbody>
                  {shown.map((p: any) => (
                    <tr key={p.pax_id} className="border-t border-line/60 align-top">
                      <td className="px-3 py-1.5 num font-semibold">{p.rank}</td>
                      <td className="px-3 py-1.5"><div>{p.name}</div><div className="text-dim num">{p.pnr}</div></td>
                      <td className="px-3 py-1.5">
                        <div className="font-semibold num">{p.score} points</div>
                        {(p.why || []).map(([reason, pts]: [string, number]) => <div key={reason}>{reason} <span className="num text-dim">+{pts}</span></div>)}
                        {p.declared?.length > 0 && <div className="text-cautionfg" title="Added by the traveller, not at booking">Please check: {p.declared.map(needLabel).join(", ")}</div>}
                      </td>
                      <td className="px-3 py-1.5 text-dim">{p.itinerary}<br />{needLabel(String(p.issue))}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ Work orders */
export function WorkOrders({ live, onError }: { live: any; onError: (e: string) => void }) {
  const canAct = useAuth().can("controller");
  const wos = (Object.values(live.workOrders || {}) as any[]).sort((a, b) => b.created_ts - a.created_ts);
  const now = live.simNow;
  if (!wos.length) return <div className="text-sm text-dim p-6 text-center">No work orders. The Infra Triage agent raises them automatically on asset faults.</div>;
  const set = async (id: string, status: string) => {
    try { await post(`/api/workorders/${id}/status`, { status }); } catch (e: any) { onError(e.message); }
  };
  return (
    <div className="grid lg:grid-cols-2 gap-3">
      {wos.map((w) => {
        const span = Math.max(w.p90_min, 1);
        const elapsed = Math.max(0, Math.min(span, now - w.planned_start));
        return (
          <div key={w.id} className="rounded-2xl border border-line p-4 space-y-3">
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="num font-bold">{w.id}</span>
                  <span className={`chip border ${w.priority === "P1" ? "border-warn/50 text-warnfg bg-warn/10" : "border-caution/40 text-cautionfg"}`}>{w.priority}</span>
                  <span className={`chip border ${w.status === "resolved" ? "border-ok/50 text-okfg" : "border-line text-fg2"}`}>{w.status.replace("_", " ")}</span>
                  {w.revision > 0 && <span className="chip border border-ai/40 text-aifg">revised</span>}
                  {w.source !== "rules" && <span className="chip border border-ai/40 text-aifg">✦ {w.source}</span>}
                </div>
                <div className="text-sm mt-1">{w.asset_name}</div>
                <div className="text-[12px] text-dim">{w.location}{w.segment ? ` · section ${w.segment.join("–")}` : ""}</div>
              </div>
              <div className="text-right text-[12px]">
                <div className="text-dim">Repair window</div>
                <div className="num text-lg font-semibold text-actfg">P50 {w.p50_min}m</div>
                <div className="num text-dim">P90 {w.p90_min}m · ready ≈ {hhmm(w.p50_at)}</div>
              </div>
            </div>
            <div>
              <div className="relative h-3 rounded-full bg-track overflow-hidden">
                <div className="absolute inset-y-0 left-0 bg-act/30" style={{ width: `${(w.p50_min / span) * 100}%` }} />
                <div className="absolute inset-y-0 left-0 bg-act" style={{ width: `${(elapsed / span) * 100}%`, opacity: 0.7 }} />
                <div className="absolute inset-y-0 w-0.5 bg-white" style={{ left: `${(w.p50_min / span) * 100}%` }} />
              </div>
              <div className="flex justify-between text-[10.5px] text-dim num mt-1">
                <span>start {hhmm(w.planned_start)}</span><span>crew ETA {w.crew_eta}m{w.parts_delay ? ` · parts +${w.parts_delay}m (${w.part_source})` : ""}</span><span>P90 {hhmm(w.p90_at)}</span>
              </div>
            </div>
            <div>
              <div className="panel-h mb-1">Root-cause ranking</div>
              {(w.causes || []).map((c: any) => (
                <div key={c.fault} className="flex items-center gap-2 text-[12px] py-0.5">
                  <span className="w-48 truncate" title={c.evidence}>{c.label}</span>
                  <div className="flex-1 h-1.5 rounded bg-track"><div className="h-1.5 rounded bg-caution" style={{ width: `${c.probability * 100}%` }} /></div>
                  <span className="num w-9 text-right">{Math.round(c.probability * 100)}%</span>
                </div>
              ))}
            </div>
            <div className="grid md:grid-cols-2 gap-3 text-[12px]">
              <div>
                <div className="panel-h mb-1">Assigned</div>
                <div>{w.crew_name || "—"}</div>
                <div className="text-dim">Skills: {(w.skills || []).join(", ")}</div>
                {w.part && <div className="text-dim">Part: {w.part} from {w.part_source}</div>}
                {w.safety && <div className="text-cautionfg mt-1">⚠ {w.safety}</div>}
              </div>
              <div>
                <div className="panel-h mb-1">Procedure</div>
                <ol className="list-decimal pl-4 space-y-0.5 text-fg2">{(w.steps || []).map((s: string, i: number) => <li key={i}>{s}</li>)}</ol>
              </div>
            </div>
            {w.status !== "resolved" && canAct && (
              <div className="flex gap-2">
                {["en_route", "in_progress"].map((s) => <button key={s} className="btn" onClick={() => set(w.id, s)}>{s.replace("_", " ")}</button>)}
                <button className="btn btn-ok ml-auto" onClick={() => set(w.id, "resolved")}>✓ Mark repaired (triggers re-plan)</button>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

/* ------------------------------------------------------------------ Notifications */
// message text with every web link rendered as a real hyperlink (opens the traveller page)
function Linkified({ text }: { text: string }) {
  const parts = text.split(/(https?:\/\/[^\s]+)/g);
  return (
    <>
      {parts.map((p, i) =>
        /^https?:\/\//.test(p) ? (
          <a key={i} href={p} target="_blank" rel="noopener noreferrer" className="text-act underline underline-offset-2 hover:text-actfg break-all">{p}</a>
        ) : (
          <span key={i}>{p}</span>
        ),
      )}
    </>
  );
}
export function Notifications({ live, onError }: { live: any; onError: (e: string) => void }) {
  const canSend = useAuth().can("controller");
  const [delivery, setDelivery] = useState<any>(null);
  const [sending, setSending] = useState<string | null>(null);
  useEffect(() => { api("/api/delivery").then(setDelivery).catch(() => {}); }, []);
  const sendLive = async (id: string) => {
    setSending(id);
    try {
      const r = await post(`/api/notifications/${id}/send-live`);
      setItems((xs) => xs.map((x) => (x.id === id ? { ...x, live_delivery: r } : x)));
    } catch (e: any) {
      onError(e.message);
    } finally {
      setSending(null);
    }
  };
  const [items, setItems] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [lang, setLang] = useState<string>("");
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("");
  const [chan, setChan] = useState("");
  const [matched, setMatched] = useState(0);
  const stats = Object.values(live.notifStats || {}) as any[];
  const sig = stats.map((s) => `${s.disruption_id}:${s.revision}:${s.total}`).join("|");
  const qs = new URLSearchParams(Object.entries({ lang, category: cat, channel: chan, q: q.trim() }).filter(([, v]) => v)).toString();
  // the export holds traveller contact details, so it needs the sign-in token (a plain link can't send it)
  const downloadCsv = () => download(`/api/notifications.csv${qs ? `?${qs}` : ""}`, "aegis_notifications.csv").catch((e) => onError(e.message || String(e)));
  const [summary, setSummary] = useState<any>(null);
  const [reminding, setReminding] = useState(false);
  useEffect(() => { api("/api/notifications/summary").then(setSummary).catch(() => {}); }, [sig, live.selfService?.length, reminding]);
  const remind = async () => {
    if (!window.confirm(`Send a reminder to ${n(summary?.waiting)} travellers who haven't accepted, changed or refunded yet?`)) return;
    setReminding(true);
    try {
      await post("/api/notifications/remind", {});
    } catch (e: any) {
      onError(e.message);
    } finally {
      setReminding(false);
    }
  };
  useEffect(() => {
    const t = setTimeout(() => {
      api(`/api/notifications?limit=200${qs ? `&${qs}` : ""}`).then((r) => { setItems(r.items); setTotal(r.total); setMatched(r.matched ?? r.items.length); }).catch(() => {});
    }, 200);
    return () => clearTimeout(t);
  }, [sig, qs, live.selfService?.length, live.liveDelivery?.ts, summary?.reminders_sent]);
  const byLang: Record<string, number> = {};
  const byChan: Record<string, number> = {};
  const byCat: Record<string, number> = {};
  for (const s of stats) {
    for (const [k, v] of Object.entries(s.by_lang || {})) byLang[k] = (byLang[k] || 0) + (v as number);
    for (const [k, v] of Object.entries(s.by_channel || {})) byChan[k] = (byChan[k] || 0) + (v as number);
    for (const [k, v] of Object.entries(s.by_category || {})) byCat[k] = (byCat[k] || 0) + (v as number);
  }
  const Bar = ({ data, color }: { data: Record<string, number>; color: string }) => {
    const max = Math.max(1, ...Object.values(data));
    return (
      <div className="space-y-1">
        {Object.entries(data).sort((a, b) => b[1] - a[1]).map(([k, v]) => (
          <div key={k} className="flex items-center gap-2 text-[12px]">
            <span className="w-20 text-dim">{LANG[k] || k.replace("_", " ")}</span>
            <div className="flex-1 h-2 rounded bg-track"><div className="h-2 rounded" style={{ width: `${(v / max) * 100}%`, background: color }} /></div>
            <span className="num w-12 text-right">{n(v)}</span>
          </div>
        ))}
      </div>
    );
  };
  return (
    <div className="space-y-4">
      {delivery && (
        <div className={`rounded-xl border px-3 py-2 text-[13px] flex flex-wrap items-center gap-2 ${delivery.configured ? "border-ok/50 bg-ok/5" : "border-line"}`}>
          <Smartphone size={16} aria-hidden="true" className={delivery.configured ? "text-ok" : "text-dim"} />
          {delivery.configured ? (
            <span><b className="text-okfg">Real delivery on:</b> {delivery.channel === "whatsapp" ? "WhatsApp" : "SMS"} to the demo phone <span className="num">{delivery.recipient}</span>
              {delivery.auto ? ", sent automatically for the top-priority traveller on every approval." : "."} Use “Send to my phone” on any message.</span>
          ) : (
            <span className="text-dim">Deliveries to travellers are simulated (their numbers are made up). To receive a real SMS or WhatsApp on your own phone, add the Twilio settings and <code>DEMO_RECIPIENT</code> to <code>backend/.env</code>.</span>
          )}
        </div>
      )}
      {!total && <div className="text-sm text-dim p-4 text-center">Notifications go out the moment a controller approves a plan — priority passengers first, in each traveller's language.</div>}
      {total > 0 && summary?.travellers > 0 && (
        <section className="rounded-xl border border-line p-3" aria-labelledby="delivery-h">
          <div className="flex flex-wrap items-center gap-2 mb-3">
            <h3 id="delivery-h" className="panel-h">Delivery and response</h3>
            <span className="text-[12px] text-dim">Answered = the traveller accepted, changed or refunded on their page</span>
            {canSend && summary.waiting > 0 && (
              <button className="btn !py-1 text-[13px] ml-auto" disabled={reminding} onClick={remind} title="One reminder each, priority passengers first">
                <Send size={13} aria-hidden="true" /> {reminding ? "Sending…" : `Remind ${n(summary.waiting)} who haven’t answered`}
              </button>
            )}
          </div>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            {[
              ["Travellers told", n(summary.travellers), `${n(summary.delivered)} delivered`, ""],
              ["Answered", `${Math.round((100 * summary.answered) / summary.travellers)}%`, `${n(summary.answered)} travellers`, "text-ok"],
              ["Still waiting", n(summary.waiting), `${n(summary.waiting_priority)} priority`, summary.waiting_priority ? "text-caution" : ""],
              ["Reminders sent", n(summary.reminders_sent), `${n(summary.messages)} messages in all`, ""],
            ].map(([label, big, sub, tone]) => (
              <div key={label} className="rounded-lg bg-panel2 px-3 py-2">
                <div className="text-[12px] text-dim">{label}</div>
                <div className={`num text-[22px] leading-tight ${tone}`}>{big}</div>
                <div className="text-[12px] text-dim">{sub}</div>
              </div>
            ))}
          </div>
          <div className="grid md:grid-cols-2 gap-x-6 gap-y-1 mt-3">
            {[["By language", summary.by_lang], ["By channel", summary.by_channel]].map(([title, rows]: any) => (
              <div key={title}>
                <div className="text-[12px] text-dim mb-1">{title}: share answered</div>
                {Object.entries(rows).sort((a: any, b: any) => b[1].sent - a[1].sent).map(([k, v]: any) => (
                  <div key={k} className="flex items-center gap-2 text-[12px]">
                    <span className="w-20">{LANG[k] || k}</span>
                    <div className="flex-1 h-2 rounded bg-track" role="img" aria-label={`${v.answered} of ${v.sent} answered`}>
                      <div className="h-2 rounded bg-ok" style={{ width: `${(100 * v.answered) / Math.max(1, v.sent)}%` }} />
                    </div>
                    <span className="num w-24 text-right text-dim">{n(v.answered)} / {n(v.sent)}</span>
                  </div>
                ))}
              </div>
            ))}
          </div>
        </section>
      )}
      {total > 0 && (
        <div className="grid md:grid-cols-3 gap-3">
          <div className="rounded-xl border border-line p-3"><div className="panel-h mb-2">By language</div><Bar data={byLang} color="var(--color-ai)" /></div>
          <div className="rounded-xl border border-line p-3"><div className="panel-h mb-2">By channel</div><Bar data={byChan} color="var(--color-act)" /></div>
          <div className="rounded-xl border border-line p-3"><div className="panel-h mb-2">By outcome</div><Bar data={byCat} color="var(--color-ok)" />
            {live.selfService?.length > 0 && <div className="mt-3 text-[12px] text-ok">{live.selfService.length} self-service actions · latest: {live.selfService[0].pnr} — {live.selfService[0].message}</div>}
          </div>
        </div>
      )}
      {total > 0 && (
        <div className="rounded-xl border border-line">
          <div className="flex items-center gap-2 px-3 pt-3 pb-2 flex-wrap">
            <span className="panel-h">Outbox · {n(total)} sent{qs && ` · ${n(matched)} match`}</span>
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search PNR or passenger name…"
              className="ml-2 w-56 rounded-lg border border-line bg-ink px-2.5 py-1 text-[12px] outline-none focus:border-act/60" />
            <select value={cat} onChange={(e) => setCat(e.target.value)} className="btn !py-1 !px-2 text-[12px]">
              <option value="">All outcomes</option>
              <option value="delayed">Delayed</option>
              <option value="rebooked">Rebooked</option>
              <option value="next_day">Next day + hotel</option>
            </select>
            <select value={chan} onChange={(e) => setChan(e.target.value)} className="btn !py-1 !px-2 text-[12px]">
              <option value="">All channels</option>
              <option value="whatsapp">WhatsApp</option>
              <option value="sms">SMS</option>
              <option value="email">Email</option>
            </select>
            <button type="button" onClick={downloadCsv} className="btn !py-1 text-[12px]" title="Every notification as a spreadsheet: who, what, when, channel"><Download size={13} aria-hidden="true" /> CSV</button>
            <div className="ml-auto flex gap-1">
              {["", "en", "hi", "ta", "te", "bn", "mr"].map((l) => (
                <button key={l} onClick={() => setLang(l)} className={`chip border ${lang === l ? "border-act/60 text-actfg bg-act/10" : "border-line text-dim"}`}>{l ? LANG[l] : "All"}</button>
              ))}
            </div>
          </div>
          <div className="max-h-96 overflow-auto scroll-thin divide-y divide-line/60">
            {items.map((m, i) => (
              <div key={`${m.id}-${i}`} className="px-3 py-2 text-[12.5px] flex gap-3">
                <div className="w-36 shrink-0">
                  <div className="font-semibold truncate">{m.name}</div>
                  <div className="num text-dim">{m.pnr}</div>
                  <div className="flex gap-1 mt-0.5 flex-wrap">
                    <span className="chip !px-1.5 border border-ai/40 text-aifg">{LANG[m.lang] || m.lang}</span>
                    <span className="chip !px-1.5 border border-line text-dim">{m.channel}</span>
                    {m.priority >= 30 && <span className="chip !px-1.5 border border-caution/40 text-cautionfg">priority</span>}
                    {m.needs?.filter(isPet).map((x: string) => <span key={x} className="chip !px-1.5 border border-act/40 text-actfg">{needLabel(x)}</span>)}
                  </div>
                </div>
                <div className="flex-1 min-w-0">
                  <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-dim mb-0.5 num">
                    <span>To: <span className="text-fg2">{m.to || "—"}</span></span>
                    <span>{new Date(m.ts * 1000).toLocaleTimeString()}</span>
                    <span className="text-ok" title="Simulated delivery to the traveller's (made-up) number">✓ {m.status}</span>
                    {m.live_delivery && (m.live_delivery.status === "sent"
                      ? <span className="chip !py-0 !px-1.5 border border-ok/50 text-okfg" title={`Twilio id ${m.live_delivery.sid}`}>real {m.live_delivery.channel} sent to {m.live_delivery.to}</span>
                      : <span className="chip !py-0 !px-1.5 border border-warn/50 text-warnfg" title={m.live_delivery.error}>real delivery failed</span>)}
                    <span className="chip !py-0 !px-1.5 border border-line">{(m.category || "").replace("_", " ")}</span>
                    {m.revision > 1 && <span className="chip !py-0 !px-1.5 border border-ai/40 text-aifg">rev {m.revision}</span>}
                  </div>
                  <div className="text-fg2 leading-snug"><Linkified text={m.content} /></div>
                </div>
                <div className="flex flex-col gap-1 self-start shrink-0">
                  <a href={`/passenger/${m.pnr}`} target="_blank" className="btn !py-1">Open as traveller ↗</a>
                  {delivery?.configured && canSend && (
                    <button className="btn !py-1 text-[12px]" disabled={sending === m.id} onClick={() => sendLive(m.id)} title="Send this exact message to the demo phone">
                      <Send size={13} aria-hidden="true" /> {sending === m.id ? "Sending…" : "Send to my phone"}
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ Crowd + vision */
export function CrowdPanel({ live }: { live: any }) {
  const [zones, setZones] = useState<any[]>([]);
  const [res, setRes] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<string | null>(null);
  const [camZone, setCamZone] = useState("T3 Help / Rebooking Desk");
  const [camOn, setCamOn] = useState(false);
  const [auto, setAuto] = useState(false);
  const [camErr, setCamErr] = useState<string | null>(null);
  const [rerouted, setRerouted] = useState<any>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  useEffect(() => {
    const load = () => api("/api/crowd").then(setZones).catch(() => {});
    load();
    const iv = setInterval(load, 4000);
    return () => clearInterval(iv);
  }, []);
  // stop the camera when leaving the tab
  useEffect(() => () => streamRef.current?.getTracks().forEach((t) => t.stop()), []);

  const send = async (b64: string, mime: string) => {
    setBusy(true);
    setPreview(b64);
    setRerouted(null);
    try {
      setRes(await post("/api/crowd/analyze", { image_base64: b64, mime, zone: camZone }));
      setZones(await api("/api/crowd"));
    } catch (e: any) {
      setCamErr(e.message);
    } finally {
      setBusy(false);
    }
  };
  const analyzeFile = (f: File) => {
    const reader = new FileReader();
    reader.onload = () => send(String(reader.result), f.type);
    reader.readAsDataURL(f);
  };
  const startCam = async () => {
    setCamErr(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: { width: 1280, height: 720 }, audio: false });
      streamRef.current = stream;
      setCamOn(true);
      setTimeout(() => {
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
          videoRef.current.play().catch(() => {});
        }
      }, 50);
    } catch (e: any) {
      setCamErr("Camera not available: " + (e?.message || e) + ". Allow camera access, or upload a CCTV image instead.");
    }
  };
  const stopCam = () => {
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
    setCamOn(false);
    setAuto(false);
  };
  const capture = () => {
    const v = videoRef.current;
    if (!v || !v.videoWidth) return;
    const c = document.createElement("canvas");
    c.width = 960;
    c.height = Math.round((v.videoHeight / v.videoWidth) * 960);
    c.getContext("2d")?.drawImage(v, 0, 0, c.width, c.height);
    send(c.toDataURL("image/jpeg", 0.8), "image/jpeg");
  };
  // auto-scan: re-analyse the live feed every 20 s (like a CCTV monitor), only while the camera is on
  useEffect(() => {
    if (!auto || !camOn) return;
    capture();
    const iv = setInterval(capture, 20000);
    return () => clearInterval(iv);
  }, [auto, camOn, camZone]);

  const reroute = async (zone: string) => {
    try {
      setRerouted(await post("/api/crowd/reroute", { zone }));
      setZones(await api("/api/crowd"));
    } catch (e: any) {
      setRerouted({ error: e.message });
    }
  };
  const stations = Array.from(new Set(zones.map((z) => z.station)));
  const zoneNames = zones.map((z) => z.zone);
  return (
    <div className="grid xl:grid-cols-[1.4fr_1fr] gap-4">
      <div className="grid md:grid-cols-2 gap-3">
        {stations.map((st) => (
          <div key={st} className="rounded-xl border border-line p-3">
            <div className="panel-h mb-2">{st === "DEL" ? "Delhi T3" : "New Delhi station"} · crowd density</div>
            <div className="space-y-2">
              {zones.filter((z) => z.station === st).map((z) => (
                <div key={z.zone}>
                  <div className="flex justify-between text-[12px]">
                    <span>{z.zone}{z.camera && <span className="text-act inline-flex items-center gap-1"> · <Camera size={12} aria-hidden="true" /> camera {z.camera.people} ppl</span>}</span>
                    <span className="num text-dim">{n(z.people)} ppl · wait {z.wait_min}m</span>
                  </div>
                  <div className="h-2 rounded bg-track mt-0.5"><div className="h-2 rounded transition-all" style={{ width: `${z.density * 100}%`, background: z.status === "critical" ? "var(--color-warn)" : z.status === "busy" ? "var(--color-caution)" : "var(--color-ok)" }} /></div>
                  {z.advice && !z.rerouted && (
                    <div className="flex items-center gap-2 mt-0.5">
                      <div className="text-[11.5px] text-cautionfg flex-1">↪ {z.advice}</div>
                      {z.alternate && <button className="chip border border-caution/50 text-cautionfg hover:bg-caution/10" onClick={() => reroute(z.zone)}><Megaphone size={13} aria-hidden="true" /> Re-route</button>}
                    </div>
                  )}
                  {z.rerouted && <div className="text-[11px] text-ok mt-0.5">✓ Re-routing to {z.rerouted.to} · {n(z.rerouted.notified)} passengers alerted</div>}
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
      <div className="rounded-xl border border-line p-3 space-y-3">
        <div className="panel-h">Vision agent · CCTV / live camera</div>
        <p className="text-[12px] text-dim">Point the live camera at a queue (or upload a CCTV frame). Gemini Vision estimates head-count, density and queue length; crowded zones get a re-route to the nearest alternative.</p>
        <label className="text-[12px] text-dim flex items-center gap-2">Camera zone
          <select className="btn !py-1 !px-2 text-[12px] flex-1" value={camZone} onChange={(e) => setCamZone(e.target.value)}>
            {(zoneNames.length ? zoneNames : [camZone]).map((zn) => <option key={zn} value={zn}>{zn}</option>)}
          </select>
        </label>
        <div className="flex flex-wrap gap-2">
          {!camOn ? (
            <button className="btn btn-ai" onClick={startCam}><Video size={15} aria-hidden="true" /> Live camera</button>
          ) : (
            <>
              <button className="btn btn-ai" onClick={capture} disabled={busy}>{busy ? "Analysing…" : <><Camera size={15} aria-hidden="true" /> Capture &amp; analyse</>}</button>
              <button className={`btn ${auto ? "btn-ok" : ""}`} onClick={() => setAuto(!auto)}><Timer size={15} aria-hidden="true" /> {auto ? "Auto-scan on (20 s)" : "Auto-scan"}</button>
              <button className="btn" onClick={stopCam}>Stop camera</button>
            </>
          )}
          <input ref={fileRef} type="file" accept="image/*" className="hidden" onChange={(e) => e.target.files?.[0] && analyzeFile(e.target.files[0])} />
          <button className="btn" onClick={() => fileRef.current?.click()} disabled={busy}><ImageIcon size={15} aria-hidden="true" /> Upload CCTV frame</button>
        </div>
        {camErr && <div className="text-[12px] text-warn">{camErr}</div>}
        {camOn && <video ref={videoRef} muted playsInline className="rounded-lg w-full max-h-56 object-cover border border-act/40 bg-black" />}
        {!camOn && preview && <img src={preview} alt="frame" className="rounded-lg max-h-48 object-cover w-full border border-line" />}
        {res && (
          <div className="text-[12.5px] space-y-1">
            <div>{res.zone}: <b className="num">{res.people_count}</b> people · density <b className="num">{res.density}</b> · queue <b className="num">{res.queue_length_m} m</b></div>
            <div className="text-cautionfg">↪ {res.recommendation}</div>
            {res.alternate && (
              <button className="btn btn-danger !py-1" onClick={() => reroute(res.zone)}><Megaphone size={13} aria-hidden="true" /> Re-route passengers to {res.alternate}</button>
            )}
            <div className="text-[11px] text-dim">source: {res.source}{res.note ? ` — ${res.note}` : ""}</div>
          </div>
        )}
        {rerouted && (
          <div className={`text-[12px] ${rerouted.error ? "text-warn" : "text-ok"}`}>
            {rerouted.error ? rerouted.error : `✓ ${rerouted.message}`}
          </div>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ Audit */
export function AuditPanel({ live }: { live: any }) {
  const [rows, setRows] = useState<any[]>([]);
  useEffect(() => {
    api("/api/audit?limit=200").then(setRows).catch(() => {});
  }, [live.traces?.length]);
  return (
    <div className="rounded-xl border border-line max-h-[460px] overflow-auto scroll-thin">
      <table className="w-full text-[12px]">
        <thead className="text-dim sticky top-0 bg-panel"><tr>{["Time", "Actor", "Action", "Details"].map((h) => <th key={h} className="text-left px-3 py-2 font-medium">{h}</th>)}</tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className="border-t border-line/60 align-top">
              <td className="px-3 py-1.5 num text-dim whitespace-nowrap">{new Date(r.ts * 1000).toLocaleTimeString()}</td>
              <td className={`px-3 py-1.5 whitespace-nowrap ${r.actor.startsWith("human") ? "text-cautionfg" : r.actor.startsWith("agent") ? "text-aifg" : "text-dim"}`}>{r.actor}</td>
              <td className="px-3 py-1.5">{r.action}</td>
              <td className="px-3 py-1.5 text-dim num break-all">{JSON.stringify(r.payload).slice(0, 220)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
