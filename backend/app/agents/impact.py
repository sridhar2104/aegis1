"""Impact Agent — cascading impact analysis on a NetworkX dependency graph.

Nodes are trips. Edges are aircraft rotations, crew pairings and passenger
connections. Starting from trips directly hit by the disruption, a BFS walks
the graph and records each 'wave' of knock-on impact (used for the cascade
animation), then the engine quantifies delays, misconnections, crew-duty
breaches and priority passengers under a do-nothing scenario.
"""
from __future__ import annotations

from collections import Counter, defaultdict

import networkx as nx

from .. import engine
from ..bus import bus
from ..util import hhmm, inr

AGENT = "Impact"


def profile_of(event: dict) -> str:
    """air_closure (storm, runway flood) | air_capacity (fog, crosswind) | rail_block (corridor) |
    aircraft_grounded (AOG) | capacity_reduction."""
    if event.get("profile"):
        return event["profile"]
    if event["kind"] == "weather":
        return "air_closure"
    return "rail_block" if event.get("segment") else "capacity_reduction"


def constraints_for(event: dict, now: float | None = None) -> engine.Constraints:
    """`now`: flights already departed by then are airborne (they hold or divert instead of waiting on the ground)."""
    c = engine.Constraints(now=now)
    end = event["start"] + event["est_duration"]
    prof = profile_of(event)
    if prof == "air_closure":
        c.closures[event["station"]] = (event["start"], end)
    elif prof == "air_capacity":
        c.slow[event["station"]] = (event["start"], end)
    elif prof == "aircraft_grounded" and event.get("vehicle"):
        c.grounded[event["vehicle"]] = (event["start"], end)
    elif event.get("segment"):
        c.corridor_blocks[engine.seg_key(*event["segment"])] = (event["start"], end)
    return c


def build_graph(world: dict) -> nx.DiGraph:
    g = nx.DiGraph()
    trips = world["trips"]
    for tid in trips:
        g.add_node(tid)
    for t in trips.values():
        if t.get("next"):
            g.add_edge(t["id"], t["next"], kind="rotation")
    for cs in world["crew_sets"].values():
        for a, b in zip(cs["legs"], cs["legs"][1:]):
            if g.has_edge(a, b):
                g[a][b]["crew"] = True
            else:
                g.add_edge(a, b, kind="crew")
    conn = Counter()
    for bk in world["bookings"].values():
        for a, b in zip(bk["legs"], bk["legs"][1:]):
            conn[(a, b)] += 1
    for (a, b), n in conn.items():
        if g.has_edge(a, b):
            g[a][b]["pax"] = n
        else:
            g.add_edge(a, b, kind="connection", pax=n)
    return g


# filters on the priority list: key -> does this traveller belong to it?
PRIORITY_GROUPS = {
    "minor": lambda p: "unaccompanied_minor" in p["needs"],
    "medical": lambda p: "medical" in p["needs"],
    "wheelchair": lambda p: "wheelchair" in p["needs"],
    "pets": lambda p: engine.pet_kind(p) is not None,
    "loyalty": lambda p: p["tier"] != "none",
}


def priority_fields(twin, issues: dict) -> dict:
    """The ranked priority list for one event. issues: {booking id: what happened to it}."""
    w = twin.world
    pri = []
    for bid, issue in issues.items():
        bk = w["bookings"][bid]
        p = w["passengers"][bk["pax_id"]]
        why = engine.priority_reasons(p, bk)
        score = sum(pts for _, pts in why)
        if score >= 30:
            stops = [w["trips"][bk["legs"][0]]["origin"]] + [w["trips"][x]["dest"] for x in bk["legs"]]
            pri.append({"pax_id": p["id"], "name": p["name"], "pnr": bk["pnr"], "tier": p["tier"], "needs": list(p["needs"]),
                        "declared": list(p.get("declared", [])), "score": score, "why": why, "itinerary": " → ".join(stops),
                        "issue": issue, "groups": [k for k, test in PRIORITY_GROUPS.items() if test(p)]})
    pri.sort(key=lambda r: -r["score"])
    counts = {k: 0 for k in PRIORITY_GROUPS}
    shown = []
    for i, row in enumerate(pri):
        row["rank"] = i + 1
        # capped for the UI: the top 40 overall and the top 40 of every filter; travellers with pets are always listed
        if i < 40 or "pets" in row["groups"] or any(counts[k] < 40 for k in row["groups"]):
            shown.append(row)
        for k in row["groups"]:
            counts[k] += 1
    return {"priority_pax": shown, "priority_count": len(pri), "priority_groups": counts, "pet_count": counts["pets"]}


def analyse(twin, event: dict) -> dict:
    world = twin.world
    trips = world["trips"]
    c = constraints_for(event, twin.sim_now())
    est = engine.propagate(world, c)
    breaches = engine.crew_check(world, est, c)
    cls = engine.classify(world, est, c, locked=twin.locked_legs())

    # direct hits
    prof = profile_of(event)
    if prof == "aircraft_grounded":
        veh = event.get("vehicle")
        direct = [tid for tid in world["vehicles"].get(veh, {}).get("legs", []) if est[tid]["delay"] > 0]
    elif prof in ("air_closure", "air_capacity"):
        st, (s, e) = event["station"], (c.closures if prof == "air_closure" else c.slow)[event["station"]]
        direct = [tid for tid, t in trips.items() if t["mode"] == "flight" and (
            (t["origin"] == st and s <= t["sched_dep"] < e) or (t["dest"] == st and s <= t["sched_arr"] < e))]
    else:
        key = engine.seg_key(*event["segment"]) if event.get("segment") else None
        direct = [tid for tid, t in trips.items() if t["mode"] == "train" and est[tid]["delay"] >= 5 and key and any(
            engine.seg_key(a, b) == key for a, b, *_ in t["segments"])]
        if not direct and event.get("station"):
            direct = [tid for tid, t in trips.items() if t["origin"] == event["station"] and est[tid]["delay"] > 0]

    g = build_graph(world)
    missed_pairs = defaultdict(int)
    for bid in cls["missed"]:
        legs = world["bookings"][bid]["legs"]
        for a, b in zip(legs, legs[1:]):
            missed_pairs[(a, b)] += 1
    wave = {tid: 0 for tid in direct}
    cascade = []
    frontier = list(direct)
    while frontier:
        nxt = []
        for u in frontier:
            for v in g.successors(u):
                if v in wave:
                    continue
                ed = g[u][v]
                hit = est[v]["delay"] >= 15 or missed_pairs.get((u, v), 0) > 0
                if not hit:
                    continue
                wave[v] = wave[u] + 1
                kind = "connection" if missed_pairs.get((u, v)) else ed.get("kind", "rotation")
                cascade.append({"from": u, "to": v, "kind": kind, "wave": wave[v], "pax": missed_pairs.get((u, v), 0),
                                "from_st": trips[u]["dest"], "to_st": trips[v]["dest"]})
                nxt.append(v)
        frontier = nxt

    affected = sorted(set(wave) | {tid for tid, e in est.items() if e["delay"] >= 15},
                      key=lambda x: est[x]["dep"])
    load = Counter()
    for bk in world["bookings"].values():
        for lg in bk["legs"]:
            load[lg] += 1
    affected_rows = [{
        "id": tid, "number": trips[tid]["number"], "mode": trips[tid]["mode"], "name": trips[tid]["name"],
        "origin": trips[tid]["origin"], "dest": trips[tid]["dest"], "sched_dep": trips[tid]["sched_dep"],
        "est_dep": est[tid]["dep"], "sched_arr": trips[tid]["sched_arr"], "est_arr": est[tid]["arr"],
        "delay": round(est[tid]["delay"]), "pax": load[tid], "wave": wave.get(tid), "vehicle": trips[tid]["vehicle"],
    } for tid in affected]

    pax_ids = set()
    for bid in list(cls["delayed"]) + list(cls["needs"]):
        pax_ids.add(world["bookings"][bid]["pax_id"])
    issues = {bid: f"delayed {round(d)} min" for bid, d in cls["delayed"].items()}
    issues.update({bid: need[2] for bid, need in cls["needs"].items()})
    twin.impact_issues[event["id"]] = issues
    priority = priority_fields(twin, issues)

    crew_rows = []
    for b in breaches:
        cs = world["crew_sets"][b["crew_set"]]
        crew_rows.append({**b, "trip_number": trips[b["trip"]]["number"], "base": cs["base"],
                          "duty_start": cs["duty_start"], "limit_hhmm": hhmm(b["limit_at"]),
                          "crew": [f"{m['role']}: {m['name']}" for m in cs["members"][:2]]})

    # reactive baseline (no reserve crew, no proactive re-accommodation) — used for "₹ saved"
    cb = constraints_for(event, twin.sim_now())
    est_b, acts_b, _ = engine.resolve_crew(world, cb, {}, set())
    cls_b = engine.classify(world, est_b, cb, locked=twin.locked_legs())
    asg_b = engine.rebook(world, est_b, cb, cls_b["needs"], False, now=10_000)  # forces next-day: no proactive rebooking
    kpi_b, cost_b = engine.cost_and_kpis(world, est_b, cb, cls_b, asg_b, acts_b)

    flights = sum(1 for r in affected_rows if r["mode"] == "flight")
    trains = sum(1 for r in affected_rows if r["mode"] == "train")
    impact = {
        "flights_affected": flights, "trains_affected": trains, "pax_affected": len(pax_ids),
        "missed_connections": len(cls["missed"]), "needs_rebooking": len(cls["needs"]),
        "crew_breaches": crew_rows, **priority,
        "affected_trips": affected_rows, "cascade": cascade, "direct": direct,
        "max_wave": max([r["wave"] for r in cascade], default=0),
        "baseline": {"kpis": kpi_b, "cost": cost_b, "label": "Reactive baseline (no reserve crew, no proactive rebooking)"},
        "graph": {"nodes": g.number_of_nodes(), "edges": g.number_of_edges()},
    }
    impact["summary"] = (f"{flights} flights and {trains} trains affected · {len(pax_ids):,} passengers · "
                         f"{len(cls['missed'])} missed connections · {len(crew_rows)} crew duty breaches · "
                         f"{priority['priority_count']} priority passengers. Reactive baseline cost {inr(kpi_b['direct_cost'])}.")
    bus.trace(AGENT, f"Cascade over {g.number_of_nodes()}-node / {g.number_of_edges()}-edge dependency graph: "
                     f"{len(direct)} direct hits → {len(cascade)} knock-on edges across {impact['max_wave']} waves. "
                     + impact["summary"], disruption_id=event["id"], data={"waves": impact["max_wave"]})
    return impact
