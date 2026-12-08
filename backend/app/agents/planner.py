"""Recovery Planner — generates materially different recovery strategies and evaluates
each one with the deterministic engine (never with the LLM).

Air (station closure):
  A  Hold & Delay        — retime, slot-controlled reopening, reserves for crew breaches
  B  Cancel & Consolidate — cancel low-load round trips during the closure, freeing
                            aircraft/crew to absorb delay; consolidate passengers
  C  Multimodal Bridge   — move short-haul passengers with a rail alternative onto trains

Rail (corridor block):
  A  Hold for repair     — hold trains until the repair window P50 (from Infra Triage)
  B  Divert via chord    — reroute around the failed section (+run time, no waiting)
  C  Manual line-clear   — work trains past the failed section on paper authority

Aircraft on ground (engine fault):
  A  Hold for repair     — the rotation waits for the engine repair P50
  B  Spare aircraft swap — a standby aircraft takes over the rotation after a short preparation
  C  Cancel & rebook     — cancel the out-and-back pairs inside the repair window, rebook (incl. rail)

Runway flooding uses the air (station closure) strategies.
"""
from __future__ import annotations

from collections import Counter

from .. import engine, rules
from ..bus import bus
from ..data.seed import AIRCRAFT, CO_LOCATED, HUBS, block_time
from ..util import hhmm, inr, new_id
from .impact import constraints_for, profile_of

AGENT = "Planner"

STRATEGIES = {
    "hold": {"label": "A", "title": "Hold & Delay", "tagline": "Retime everything; reopen with slot control"},
    "consolidate": {"label": "B", "title": "Cancel & Consolidate", "tagline": "Cancel low-load rotations, protect the bank"},
    "multimodal": {"label": "C", "title": "Multimodal Bridge", "tagline": "Move short-haul passengers to rail"},
    "rail_hold": {"label": "A", "title": "Hold for Repair", "tagline": "Hold trains until repair window P50"},
    "rail_divert": {"label": "B", "title": "Divert via Alternate Route", "tagline": "Reroute around the failed section"},
    "rail_manual": {"label": "C", "title": "Manual Line-Clear Working", "tagline": "Pass signals at danger on written authority"},
    "aog_hold": {"label": "A", "title": "Hold for Repair", "tagline": "Rotation waits for the engine repair"},
    "aog_swap": {"label": "B", "title": "Spare Aircraft Swap", "tagline": "Standby aircraft takes over the rotation"},
    "aog_cancel": {"label": "C", "title": "Cancel & Rebook", "tagline": "Cancel legs inside the repair window, rebook"},
}
SPARE_PREP_MIN = 50  # standby aircraft: tow, crew briefing, catering & baggage transfer


def pick_spare(twin, event: dict) -> tuple[dict | None, int, str]:
    """A5: the standby aircraft that can take the grounded one's rotation: same type family (crew rating),
    at least as many seats (nobody offloaded), not already used for another event. Prefer one already at the
    station; otherwise it ferries in. Returns (spare, minutes until it is ready, why-not when none fits)."""
    world = twin.world
    gv = world["vehicles"][event["vehicle"]]
    used = {reg for did, reg in twin.spares_used.items() if did != event["id"]}
    fits = [s for s in world.get("spares", {}).values() if s["id"] not in used
            and rules.TYPE_FAMILY.get(s["type"]) == rules.TYPE_FAMILY.get(gv["type"]) and s["capacity"] >= AIRCRAFT[gv["type"]]]
    if not fits:
        return None, 0, (f"no standby aircraft of the {rules.TYPE_FAMILY.get(gv['type'], gv['type'])} family with "
                         f"{AIRCRAFT[gv['type']]}+ seats is free")
    st = event["station"]
    ready = {s["id"]: SPARE_PREP_MIN + (0 if s["base"] == st else block_time(s["base"], st, s["type"]) + 30) for s in fits}
    best = min(fits, key=lambda s: ready[s["id"]])
    return best, ready[best["id"]], ""


def _loads(world):
    load = Counter()
    for b in world["bookings"].values():
        for lg in b["legs"]:
            load[lg] += 1
    return load


def _round_trip_pairs(world, hub, est0, protect, min_delay=30, outstations=None, window=None):
    trips = world["trips"]
    load = _loads(world)
    pairs = []
    for veh in world["vehicles"].values():
        legs = veh["legs"]
        for a, b in zip(legs, legs[1:]):
            ta, tb = trips[a], trips[b]
            if ta["origin"] != hub or tb["dest"] != hub or ta["dest"] != tb["origin"]:
                continue
            if a in protect or b in protect:
                continue
            if outstations is not None and ta["dest"] not in outstations:
                continue
            in_window = window and window[0] - 60 <= ta["sched_dep"] <= window[1] + 240
            if est0[a]["delay"] < min_delay and not in_window:
                continue
            lf = (load[a] + load[b]) / (ta["capacity"] + tb["capacity"])
            # alternatives on the same O&D later today make cancellation cheaper
            alt = sum(1 for t in trips.values() if t["id"] not in (a, b) and t["mode"] == "flight"
                      and t["origin"] == ta["origin"] and t["dest"] == ta["dest"])
            pairs.append({"legs": (a, b), "lf": lf, "alt": alt, "delay": est0[a]["delay"], "out": ta["dest"]})
    return pairs


def _objective(twin, event, c, protect, allow_rail, now):
    world = twin.world
    est, actions, _ = engine.resolve_crew(world, c, twin.reserves_available(event["id"]), protect)
    cls = engine.classify(world, est, c, locked=twin.locked_legs())
    asg = engine.rebook(world, est, c, cls["needs"], allow_rail, now, locked=twin.locked_legs())
    k, _ = engine.cost_and_kpis(world, est, c, cls, asg, actions)
    return k["direct_cost"] + k["soft_cost"], k


def _search_cancellations(twin, event, base, pairs, protect, allow_rail, now, reason, max_pairs=4):
    """Greedy local search: repeatedly add the round-trip cancellation that most reduces
    (direct cost + passenger-delay soft cost). The first pick is forced so the strategy is
    materially different from Hold & Delay; later picks must improve the objective."""
    chosen, acts = [], []
    c = base.clone()
    best, _ = _objective(twin, event, c, protect, allow_rail, now)
    evals = 1
    pool = list(pairs)
    while pool and len(chosen) < max_pairs:
        scored = []
        for p in pool:
            cc = c.clone()
            for lg in p["legs"]:
                cc.cancelled.add(lg)
                cc.cancel_reason[lg] = reason
            val, _ = _objective(twin, event, cc, protect, allow_rail, now)
            evals += 1
            scored.append((val, p, cc))
        scored.sort(key=lambda x: x[0])
        val, p, cc = scored[0]
        if chosen and val >= best:
            break
        best, c = val, cc
        chosen.append(p)
        pool = [q for q in pool if q is not p]
        a, b = p["legs"]
        hub = twin.world["trips"][a]["origin"]
        acts.append({"type": "cancel", "trip": a, "reason": reason, "out": p["out"],
                     "detail": f"Cancel {a}/{b} {hub}⇄{p['out']} (load {round(p['lf'] * 100)}%) — frees aircraft & crew"})
    bus.trace(AGENT, f"Local search ({reason}): evaluated {evals} cancellation sets, kept {len(chosen)}",
              disruption_id=event["id"])
    return chosen, acts


def _finish(twin, event, key, c, extra_actions, protect, allow_rail, revision, now):
    world = twin.world
    reserves = twin.reserves_available(event["id"])
    est, crew_actions, unresolved = engine.resolve_crew(world, c, reserves, protect)
    cls = engine.classify(world, est, c, locked=twin.locked_legs())
    assignments = engine.rebook(world, est, c, cls["needs"], allow_rail, now, locked=twin.locked_legs())
    actions = extra_actions + crew_actions
    # retime actions (summarised)
    trips = world["trips"]
    retimes = sorted([(tid, e) for tid, e in est.items() if e["status"] == "delayed"], key=lambda x: -x[1]["delay"])
    for tid, e in retimes[:25]:
        t = trips[tid]
        actions.append({"type": "retime" if t["mode"] == "flight" else "hold_train", "trip": tid,
                        "detail": f"{t['number']} {t['origin']}→{t['dest']} {hhmm(t['sched_dep'])} → {hhmm(e['dep'])} (+{round(e['delay'])} min)"})
    # A2: flights already airborne that can't hold until the station reopens
    for tid, e in est.items():
        if e["status"] == "diverted":
            t = trips[tid]
            actions.insert(0, {"type": "air_divert", "trip": tid,
                               "detail": f"{t['number']} airborne {t['origin']}→{t['dest']}: holding fuel runs out, divert to "
                                         f"{e['divert_to']} (lands {hhmm(e['divert_arr'])}), refuel, continue to {t['dest']} "
                                         f"arriving {hhmm(e['arr'])}"})
    kpis, cost = engine.cost_and_kpis(world, est, c, cls, assignments, actions)
    counts = Counter(a["type"] for a in actions)
    counts["retime"] = sum(1 for tid, e in est.items() if e["status"] == "delayed" and trips[tid]["mode"] == "flight")
    counts["hold_train"] = sum(1 for tid, e in est.items() if e["status"] == "delayed" and trips[tid]["mode"] == "train")
    counts["rebook"] = sum(1 for a in assignments if a["kind"] == "same_day")
    counts["rail_transfer"] = sum(1 for a in assignments if a["kind"] == "rail")
    counts["next_day"] = sum(1 for a in assignments if a["kind"] == "next_day")
    counts["interline"] = sum(1 for a in assignments if a["kind"] == "interline")
    s = STRATEGIES[key]
    changed_trips = {tid: e for tid, e in est.items() if e["status"] != "on_time" or e.get("delay", 0) > 0}
    plan = {
        "id": new_id("PLN"), "disruption_id": event["id"], "revision": revision, "strategy": key,
        "label": s["label"], "title": s["title"], "tagline": s["tagline"],
        "kpis": kpis, "cost_breakdown": cost, "action_counts": dict(counts),
        "actions": actions[:60], "assignments": assignments, "est": changed_trips,
        "cancelled": sorted(c.cancelled), "reserve_from": dict(c.reserve_from), "relief_crew": sorted(c.relief_crew),
        "built_at": now,
        "reserves_after": reserves, "status": "proposed", "allow_rail": allow_rail,
        "constraints": {"closures": c.closures, "corridor_blocks": c.corridor_blocks, "mode": c.corridor_mode,
                        "grounded": c.grounded},
    }
    bus.trace(AGENT, f"Plan {s['label']} · {s['title']}: cost {inr(kpis['direct_cost'])}, "
                     f"{kpis['pax_delay_minutes']:,} pax-min delay, {kpis['stranded_overnight']} stranded, "
                     f"{kpis['cancellations']} cancellations, {kpis['reserves_used']} reserves",
              disruption_id=event["id"])
    return plan


def generate(twin, event: dict, protect: list | None = None, revision: int = 1, store: bool = True) -> list[dict]:
    """store=False: a what-if run; the plans are returned but never become approvable."""
    world = twin.world
    protect = set(protect or [])
    now = twin.sim_now()
    plans = []
    prof = profile_of(event)
    if prof == "aircraft_grounded":
        plans = _aog_plans(twin, event, protect, revision, now)
    elif prof in ("air_closure", "air_capacity"):
        hub = event["station"]
        base = constraints_for(event, now)
        est0 = engine.propagate(world, base)
        bus.trace(AGENT, f"Generating air strategies for {hub} "
                         f"{'closure' if prof == 'air_closure' else 'reduced arrival rate (low visibility / crosswind)'} "
                         f"{hhmm(event['start'])}–"
                         f"{hhmm(event['start'] + event['est_duration'])}"
                         + (f" · protecting {', '.join(sorted(protect))}" if protect else ""), disruption_id=event["id"])
        # A — Hold & Delay
        plans.append(_finish(twin, event, "hold", base.clone(), [], protect, False, revision, now))

        # B — Cancel & Consolidate (greedy local search over cancellation sets)
        win = (event["start"], event["start"] + event["est_duration"])
        pairs = _round_trip_pairs(world, hub, est0, protect, min_delay=40, window=win)
        chosen, acts = _search_cancellations(twin, event, base, pairs, protect, allow_rail=False, now=now,
                                             reason="discretionary", max_pairs=4)
        c = base.clone()
        for p in chosen:
            for lg in p["legs"]:
                c.cancelled.add(lg)
                c.cancel_reason[lg] = "discretionary"
        plans.append(_finish(twin, event, "consolidate", c, acts, protect, False, revision, now))

        # C — Multimodal Bridge (only rotations with a same-city rail alternative)
        mm_out = {k for k in CO_LOCATED if k != hub}
        pairs = _round_trip_pairs(world, hub, est0, protect, min_delay=20, outstations=mm_out, window=win)
        chosen, acts = _search_cancellations(twin, event, base, pairs, protect, allow_rail=True, now=now,
                                             reason="multimodal", max_pairs=4)
        c = base.clone()
        for p in chosen:
            for lg in p["legs"]:
                c.cancelled.add(lg)
                c.cancel_reason[lg] = "multimodal"
        acts = [dict(a, detail=a["detail"].replace("frees aircraft & crew",
                f"passengers to rail {CO_LOCATED[hub]}⇄{CO_LOCATED.get(a.get('out', ''), '?')}")) for a in acts]
        acts.append({"type": "rail_bridge", "detail": f"Block seats on {CO_LOCATED[hub]} Shatabdi / Vande Bharat services; "
                                                      "airport→station shuttle every 20 min; rail for all misconnects with a rail option"})
        plans.append(_finish(twin, event, "multimodal", c, acts, protect, True, revision, now))
    else:
        base = constraints_for(event, now)
        seg = event.get("segment") or ["?", "?"]
        bus.trace(AGENT, f"Generating rail strategies for {seg[0]}–{seg[1]} block from {hhmm(event['start'])}, repair P50 "
                         f"{event['est_duration']} min / P90 {event['p90_duration']} min", disruption_id=event["id"])
        affected = []
        key = engine.seg_key(*seg)
        for t in world["trips"].values():
            if t["mode"] == "train" and any(engine.seg_key(a, b) == key and event["start"] <= tin < event["start"] + event["est_duration"]
                                            for a, b, tin, _ in t["segments"]):
                affected.append(t["id"])
        # A — hold until repair P50
        c = base.clone()
        c.corridor_mode = "hold"
        plans.append(_finish(twin, event, "rail_hold", c, [], protect, False, revision, now))
        # B — divert via alternate route
        c = base.clone()
        c.corridor_mode = "divert"
        acts = [{"type": "divert", "trip": tid, "detail": f"Divert {tid} {world['trips'][tid]['name']} via alternate chord (+{c.divert_extra} min)"} for tid in affected]
        plans.append(_finish(twin, event, "rail_divert", c, acts, protect, False, revision, now))
        # C — manual line clear working
        c = base.clone()
        c.corridor_mode = "manual"
        acts = [{"type": "manual_working", "trip": tid, "detail": f"Work {tid} past failed section on T/369(3b) authority, 15 km/h (+{c.manual_extra} min, {c.manual_headway} min headway)"} for tid in affected]
        plans.append(_finish(twin, event, "rail_manual", c, acts, protect, False, revision, now))
    if store:
        for p in plans:
            twin.plans[p["id"]] = p
    return plans


def _aog_plans(twin, event, protect, revision, now) -> list[dict]:
    world = twin.world
    trips = world["trips"]
    veh = event["vehicle"]
    start, end = event["start"], event["start"] + event["est_duration"]
    base = constraints_for(event, now)
    future = [tid for tid in world["vehicles"][veh]["legs"] if trips[tid]["sched_dep"] >= start - 5]
    bus.trace(AGENT, f"Generating AOG strategies for {veh}: grounded {hhmm(start)}–{hhmm(end)} (repair P50 "
                     f"{event['est_duration']} min / P90 {event['p90_duration']} min), {len(future)} legs still to fly",
              disruption_id=event["id"])
    plans = []
    # A — hold the rotation until the engine is repaired
    plans.append(_finish(twin, event, "aog_hold", base.clone(), [], protect, False, revision, now))

    # B — spare aircraft takes the rotation after a short preparation (or a ferry from another base)
    c = base.clone()
    spare, ready_in, why_not = pick_spare(twin, event)
    if spare:
        c.grounded[veh] = (start, start + ready_in)
        where = "at " + event["station"] if spare["base"] == event["station"] else f"from {spare['base']} (ferry flight)"
        acts = [{"type": "spare_aircraft", "spare": spare["id"],
                 "detail": f"Activate standby {spare['type']} {spare['id']} {where}: takes over {veh}'s "
                           f"{len(future)} remaining legs, ready {hhmm(start + ready_in)} "
                           f"(tow, crew briefing, catering & baggage transfer)"}]
    else:
        acts = [{"type": "note", "detail": f"Spare swap not possible: {why_not}. Shown for comparison only."}]
    plan = _finish(twin, event, "aog_swap", c, acts, protect, False, revision, now)
    plan["spare"] = spare and spare["id"]
    if not spare:
        plan["infeasible"] = f"Spare aircraft swap can't run: {why_not}."
    plans.append(plan)

    # C — cancel out-and-back pairs that would leave before the repair ends; rebook everyone (rail allowed)
    c = base.clone()
    acts = []
    i = 0
    while i < len(future) and trips[future[i]]["sched_dep"] < end:
        pair = future[i:i + 2] if i + 1 < len(future) and trips[future[i]]["dest"] == trips[future[i + 1]]["origin"] else future[i:i + 1]
        if any(lg in protect for lg in pair):
            i += len(pair)
            continue
        for lg in pair:
            c.cancelled.add(lg)
            c.cancel_reason[lg] = "technical"
        t0 = trips[pair[0]]
        acts.append({"type": "cancel", "trip": pair[0], "reason": "technical",
                     "detail": f"Cancel {'/'.join(pair)} {t0['origin']}⇄{t0['dest']} — aircraft {veh} on ground"})
        i += len(pair)
    plans.append(_finish(twin, event, "aog_cancel", c, acts, protect, True, revision, now))
    return plans
