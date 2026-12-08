"""Read-only analysis for the control room, built on the engine's numbers (never on the LLM):

* report_markdown()   : post-incident report for one disruption
* plan_diff()         : side-by-side difference between two plans
* what_if()           : re-score the recovery strategies for a different outage duration, without storing anything
* notification_summary() / send_reminders(): who was told, who has answered, nudging the rest
* conflicts()         : open disruptions competing for the same trips, reserve crews or standby aircraft
"""
from __future__ import annotations

import time
from collections import Counter, defaultdict
from datetime import datetime

from . import engine
from .agents import critic, planner
from .bus import bus
from .util import hhmm, inr


def _open(d: dict) -> bool:
    return d.get("status") not in ("resolved", "rejected")


# ----------------------------------------------------------------------------- post-incident report

def _ts(t: float | None) -> str:
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S") if t else "—"


def report_markdown(twin, did: str) -> str:
    d = twin.disruptions[did]
    im = d.get("impact") or {}
    plans = sorted((p for p in twin.plans.values() if p["disruption_id"] == did), key=lambda p: (p["revision"], p["label"]))
    active = twin.plans.get(d.get("active_plan") or "")
    notes = [n for n in twin.notifications if n["disruption_id"] == did]
    wo = twin.work_orders.get(d.get("work_order") or "")
    audit = sorted((a for a in twin.audit if a.get("disruption_id") == did), key=lambda a: a["ts"])
    start, dur = d.get("start") or 0, d.get("est_duration") or 0
    L = [f"# Post-incident report: {d.get('title')}", "",
         f"Disruption `{did}` · status **{str(d.get('status', '')).replace('_', ' ')}** · revision {d.get('revision', 1)} · "
         f"generated {_ts(time.time())}", "",
         "## Summary", "",
         f"- Severity: **{d.get('severity', '—')}**, window {hhmm(start)}–{hhmm(start + dur)} "
         f"(could run to {hhmm(start + (d.get('p90_duration') or dur))})",
         f"- What the Sentinel saw: {d.get('summary') or '—'}",
         f"- Rules fired: {', '.join(d.get('rules') or []) or '—'}",
         f"- Detected {_ts(d.get('detected_ts'))}; approved {_ts(d.get('approved_ts'))} by {d.get('approved_by') or '—'}"]
    if d.get("approved_ts") and d.get("detected_ts"):
        L.append(f"- Time to decision: **{round(d['approved_ts'] - d['detected_ts'])} s**")
    if im:
        L += ["", "## Impact", "", f"- {im.get('summary', '')}",
              f"- Cascade: {len(im.get('cascade') or [])} knock-on links across {im.get('max_wave', 0)} waves",
              f"- Reactive baseline cost: {inr(im.get('baseline', {}).get('kpis', {}).get('direct_cost'))}"]
    if plans:
        L += ["", "## Plans considered", "",
              "| Rev | Plan | Status | Cost | Pax delay (min) | Overnight | Cancellations | Confidence |",
              "|---|---|---|---|---|---|---|---|"]
        for p in plans:
            k = p["kpis"]
            star = " ★" if p.get("recommended") else ""
            L.append(f"| {p['revision']} | {p['label']} · {p['title']}{star} | {p['status'].replace('_', ' ')} | "
                     f"{inr(k['direct_cost'])} | {k['pax_delay_minutes']:,} | {k['stranded_overnight']} | {k['cancellations']} | "
                     f"{round(100 * (p.get('confidence') or {}).get('score', 0))}% |")
        L += ["", "★ = AEGIS recommendation for that revision."]
    if active:
        k = active["kpis"]
        L += ["", f"## Plan carried out: {active['label']} · {active['title']}", "",
              f"- {active.get('explanation') or ''}",
              f"- Saving versus reactive baseline: **{inr(d.get('saving', 0))}**",
              f"- {k['rebooked_same_day']:,} re-accommodated the same day, {k['stranded_overnight']} overnight, "
              f"{k['priority_protected_pct']}% of priority passengers protected, CO₂ {k['co2_delta_t']:+} t", "",
              "| Cost line | Amount |", "|---|---|"]
        L += [f"| {name} | {inr(v)} |" for name, v in sorted(active["cost_breakdown"].items(), key=lambda kv: -abs(kv[1]))]
        L += ["", "Key actions:", ""] + [f"- {a['detail']}" for a in active["actions"][:15]]
    if wo:
        L += ["", "## Work order", "",
              f"- `{wo['id']}` {wo['asset_name']}: {wo['fault_label']} · status **{wo['status'].replace('_', ' ')}**",
              f"- Crew {wo.get('crew_name') or '—'}, repair P50 {wo['p50_min']} min / P90 {wo['p90_min']} min"]
    if notes:
        by_lang, by_cat = Counter(n["lang"] for n in notes), Counter(n["category"] for n in notes)
        L += ["", "## Traveller notifications", "", f"- {len(notes):,} messages sent",
              "- By language: " + ", ".join(f"{k} {v:,}" for k, v in by_lang.most_common()),
              "- By outcome: " + ", ".join(f"{k.replace('_', ' ')} {v:,}" for k, v in by_cat.most_common())]
    if audit:
        L += ["", "## Decision log", "", "| Time | Who | What |", "|---|---|---|"]
        L += [f"| {_ts(a['ts'])} | {a['actor']} | {a['action'].replace('_', ' ')} |" for a in audit]
    L += ["", "---", "Figures come from the AEGIS deterministic engine; costs use the configured illustrative rates."]
    return "\n".join(L) + "\n"


# ----------------------------------------------------------------------------- plan comparison

DIFF_KPIS = ("direct_cost", "pax_delay_minutes", "stranded_overnight", "rebooked_same_day", "cancellations",
             "crew_unresolved", "reserves_used", "rail_transfers", "co2_delta_t", "priority_protected_pct")


def plan_diff(twin, a_id: str, b_id: str) -> dict:
    a, b = twin.plans[a_id], twin.plans[b_id]
    trips = twin.world["trips"]

    def trip(tid):
        t = trips[tid]
        return {"id": tid, "number": t["number"], "origin": t["origin"], "dest": t["dest"], "sched_dep": t["sched_dep"]}

    ca, cb = set(a["cancelled"]), set(b["cancelled"])
    retimed = []
    for tid in (set(a["est"]) | set(b["est"])) - ca - cb:
        da = a["est"].get(tid, {}).get("dep", trips[tid]["sched_dep"])
        db = b["est"].get(tid, {}).get("dep", trips[tid]["sched_dep"])
        if abs(da - db) >= 5:
            retimed.append({**trip(tid), "a_dep": da, "b_dep": db, "diff": round(db - da)})
    retimed.sort(key=lambda r: -abs(r["diff"]))

    def side(p):
        return {"id": p["id"], "label": p["label"], "title": p["title"],
                "rebooking": dict(Counter(x["kind"] for x in p["assignments"]))}

    return {
        "a": side(a), "b": side(b),
        "kpis": [{"key": k, "a": a["kpis"][k], "b": b["kpis"][k], "delta": round(b["kpis"][k] - a["kpis"][k], 1)} for k in DIFF_KPIS],
        "cancelled_only_a": [trip(t) for t in sorted(ca - cb)],
        "cancelled_only_b": [trip(t) for t in sorted(cb - ca)],
        "retimed": retimed[:25], "retimed_total": len(retimed),
        "reserve_only_a": sorted(set(a["reserve_from"]) - set(b["reserve_from"])),
        "reserve_only_b": sorted(set(b["reserve_from"]) - set(a["reserve_from"])),
    }


# ----------------------------------------------------------------------------- what-if

EVENT_KEYS = ("id", "kind", "title", "station", "city", "segment", "reason_key", "start", "est_duration", "p90_duration",
              "severity", "confidence", "summary", "data_age_min", "readings", "profile", "vehicle", "asset_id")


def what_if(twin, did: str, duration: int) -> dict:
    """The same three strategies, scored for an outage of `duration` minutes. Nothing is stored or approvable."""
    d = twin.disruptions[did]
    ev = {k: d[k] for k in EVENT_KEYS if k in d}
    spread = max(0, (d.get("p90_duration") or d["est_duration"]) - d["est_duration"])
    ev.update(est_duration=duration, p90_duration=duration + spread)
    with bus.muted():
        plans = planner.generate(twin, ev, revision=d.get("revision", 1), store=False)
        best, _ = critic.score_plans(ev, plans, d.get("weights"))
    rows = [{"label": p["label"], "title": p["title"], "strategy": p["strategy"], "recommended": p["recommended"],
             "confidence": p["confidence"]["score"], "infeasible": p.get("infeasible"),
             **{k: p["kpis"][k] for k in ("direct_cost", "pax_delay_minutes", "stranded_overnight", "cancellations",
                                          "crew_unresolved", "rebooked_same_day")}} for p in plans]
    ids = d.get("pending_plans") or d.get("last_plans") or []
    current = next((twin.plans[i] for i in ids if i in twin.plans and twin.plans[i].get("recommended")), None)
    return {"disruption_id": did, "duration": duration, "current_duration": d["est_duration"], "plans": rows,
            "recommended": best["label"], "current_recommended": current and current["label"],
            "switches": bool(current) and current["strategy"] != best["strategy"]}


# ----------------------------------------------------------------------------- notifications

def _latest_per_pnr(twin, did: str | None) -> dict:
    out = {}
    for n in twin.notifications:
        if (not did or n["disruption_id"] == did) and n["category"] != "reminder":
            out[n["pnr"]] = n
    return out


def _answered(twin) -> set:
    """PNRs whose traveller accepted, changed or refunded on the self-service page."""
    return {twin.world["bookings"][bid]["pnr"] for bid in twin.locked}


def notification_summary(twin, did: str | None = None) -> dict:
    latest = _latest_per_pnr(twin, did)
    answered = _answered(twin)
    by_lang: dict = defaultdict(lambda: {"sent": 0, "answered": 0})
    by_chan: dict = defaultdict(lambda: {"sent": 0, "answered": 0})
    for pnr, n in latest.items():
        for agg, key in ((by_lang, n["lang"]), (by_chan, n["channel"])):
            agg[key]["sent"] += 1
            agg[key]["answered"] += pnr in answered
    waiting = [n for p, n in latest.items() if p not in answered]
    return {
        "travellers": len(latest),
        "messages": sum(1 for n in twin.notifications if not did or n["disruption_id"] == did),
        "delivered": sum(1 for n in latest.values() if n["status"] == "delivered"),
        "answered": len(latest) - len(waiting), "waiting": len(waiting),
        "waiting_priority": sum(1 for n in waiting if n["priority"] >= 30),
        "reminders_sent": sum(1 for n in twin.notifications if n["category"] == "reminder" and (not did or n["disruption_id"] == did)),
        "by_category": dict(Counter(n["category"] for n in latest.values())),
        "by_lang": dict(by_lang), "by_channel": dict(by_chan),
    }


REMINDER = {"en": "Reminder:", "hi": "अनुस्मारक:", "ta": "நினைவூட்டல்:", "te": "రిమైండర్:", "bn": "অনুস্মারক:", "mr": "स्मरणपत्र:"}


def send_reminders(twin, did: str | None, actor: str) -> dict:
    """One reminder to every notified traveller who hasn't accepted, changed or refunded yet, priority first."""
    answered = _answered(twin)
    waiting = sorted((n for p, n in _latest_per_pnr(twin, did).items() if p not in answered), key=lambda n: -n["priority"])
    now = time.time()
    for i, n in enumerate(waiting):
        src = n.get("content_i18n") or {n["lang"]: n["content"]}
        i18n = {L: f"{REMINDER.get(L, REMINDER['en'])} {txt}" for L, txt in src.items()}
        r = {**n, "id": f"{n['id']}-R{int(now)}", "category": "reminder", "content": i18n.get(n["lang"], n["content"]),
             "content_i18n": i18n, "ts": now + i * 0.001, "status": "delivered"}
        twin.notifications.append(r)
        twin.notif_by_pnr[n["pnr"]].append(r)
    twin.log(f"human:{actor}", "reminders_sent", {"count": len(waiting)}, did)
    bus.trace("Comms", f"Reminder sent to {len(waiting):,} travellers who have not answered yet "
                       f"({sum(1 for n in waiting if n['priority'] >= 30)} priority passengers first)", disruption_id=did)
    return {"sent": len(waiting)}


# ----------------------------------------------------------------------------- multi-disruption conflicts

def conflicts(twin) -> list[dict]:
    """Open disruptions that compete for the same trips, reserve crews or standby aircraft. A plan approved for one
    event takes its reserves out of the pool, so the other event's waiting plans may no longer be feasible."""
    trips = twin.world["trips"]
    ds = [d for d in list(twin.disruptions.values()) if _open(d) and d.get("id")]
    out = []
    for i, a in enumerate(ds):
        for b in ds[i + 1:]:
            shared = set(a.get("affected_trips") or []) & set(b.get("affected_trips") or [])
            if shared:
                nums = sorted(trips[t]["number"] for t in shared)
                out.append({"kind": "shared_trips", "disruptions": [a["id"], b["id"]], "count": len(shared),
                            "detail": f"{len(shared)} trips are hit by both events ({', '.join(nums[:6])}"
                                      f"{'…' if len(nums) > 6 else ''}). Plan them together, or the second plan works "
                                      "from stale times."})
    pool = Counter(twin.world["reserves"])
    for used in twin.reserves_used.values():
        pool.subtract(used)
    want: dict = defaultdict(list)
    spares: dict = defaultdict(list)
    for d in ds:
        rec = next((twin.plans[p] for p in d.get("pending_plans") or [] if p in twin.plans and twin.plans[p].get("recommended")), None)
        if not rec:
            continue
        use = Counter(engine.reserve_key(trips[t]["origin"], trips[t]["vtype"]) for t in rec["reserve_from"].values())
        for k, n in use.items():
            want[k].append((d["id"], n))
        if rec.get("spare"):
            spares[rec["spare"]].append(d["id"])
    for k, rows in want.items():
        need = sum(n for _, n in rows)
        if len(rows) > 1 and need > pool[k]:
            out.append({"kind": "reserve_crew", "disruptions": [r[0] for r in rows], "count": need,
                        "detail": f"The recommended plans need {need} {k} reserve crew sets but only {max(0, pool[k])} "
                                  "are free. Approve one, then re-plan the other."})
    for reg, ids in spares.items():
        if len(ids) > 1:
            out.append({"kind": "spare_aircraft", "disruptions": ids, "count": len(ids),
                        "detail": f"Standby aircraft {reg} is in more than one recommended plan; only one event can have it."})
    return out
