"""Checks a recovery plan must pass before it runs. The engine builds plans, but the network keeps moving while a
controller reads them and other events change the same flights, so a plan is checked again at the moment of approval.

* S3 stale plan: travellers rebooked on departures that have already left
* S2 invariants: nobody on a cancelled trip, no trip over its seats or pet places, every crew within duty limits
"""
from __future__ import annotations

from collections import Counter

from . import engine
from .util import hhmm


def plan_problems(twin, plan: dict) -> list[str]:
    """Why this plan must not run now. Empty list = safe to execute."""
    w = twin.world
    trips, bookings = w["trips"], w["bookings"]
    now = twin.sim_now()
    did = plan["disruption_id"]
    cancelled = set(plan["cancelled"])
    mine = {a["booking"]: a for a in plan["assignments"]}
    problems = []
    if plan.get("infeasible"):
        problems.append(plan["infeasible"])
    # A5: the standby aircraft must still be free (another event may have taken it since this plan was built)
    if plan.get("spare") and any(reg == plan["spare"] and k != did for k, reg in twin.spares_used.items()):
        problems.append(f"Standby aircraft {plan['spare']} is already in use for another disruption.")

    # S3 — stale: a same-day rebooking onto a departure that has already gone can't be honoured
    gone = [a for a in plan["assignments"] if a["kind"] in ("same_day", "rail", "interline")
            and a.get("new_dep") is not None and a["new_dep"] < now]
    if gone:
        problems.append(f"Out of date: {len(gone)} travellers are rebooked on departures that have already left "
                        f"(plan built {hhmm(plan.get('built_at'))}, now {hhmm(now)}). Re-plan to refresh it.")

    # S2 — nobody may be left on a trip this plan cancels (rebooked or self-service choices alike)
    on_cancelled = [a["booking"] for a in plan["assignments"] if cancelled & set(a["legs"])]
    on_cancelled += [bid for bid, v in twin.locked.items() if cancelled & set(v.get("legs") or [])]
    if on_cancelled:
        pnrs = ", ".join(bookings[b]["pnr"] for b in on_cancelled[:5])
        problems.append(f"{len(on_cancelled)} travellers would still be on a cancelled trip ({pnrs}).")

    # where every booking would be after this plan: own choice > this plan > other events' plans > original
    others = [ov["bookings"] for k, ov in twin.overlays.items() if k != did]

    def legs_of(bid):
        if bid in twin.locked:
            return twin.locked[bid].get("legs") or []
        if bid in mine:
            return mine[bid]["legs"]
        a = None
        for ob in others:
            a = ob.get(bid, a)
        return a["legs"] if a else bookings[bid]["legs"]

    # S2 — seats and pet places on every trip that receives rebooked travellers
    targets = {lg for a in plan["assignments"] for lg in a["new_legs"] if lg in trips}
    if targets:
        load = Counter(lg for bid in bookings for lg in legs_of(bid) if lg in targets)
        over = [f"{trips[t]['number']} {load[t]}/{trips[t]['capacity']}" for t in sorted(targets)
                if load[t] > trips[t]["capacity"]]
        if over:
            problems.append("Over capacity: " + ", ".join(over[:5]) + ".")
        pet_targets = {lg for a in plan["assignments"] if a.get("pet") for lg in a["new_legs"] if lg in trips}
        if pet_targets:
            space = engine.pet_space(w, legs_of)
            pets_over = [trips[t]["number"] for t in sorted(pet_targets) if min(space[t].values()) < 0]
            if pets_over:
                problems.append("More pets than pet places on: " + ", ".join(pets_over[:5]) + ".")

    # S2 — crew duty limits under this plan's times, cancellations, reserve and relief crews
    est = {tid: plan["est"].get(tid) or {"dep": t["sched_dep"], "arr": t["sched_arr"], "delay": 0, "status": "on_time"}
           for tid, t in trips.items()}
    c = engine.Constraints(cancelled=cancelled, reserve_from=dict(plan.get("reserve_from") or {}),
                           relief_crew=set(plan.get("relief_crew") or []))
    breaches = engine.crew_check(w, est, c)
    if breaches:
        problems.append(f"{len(breaches)} crews would exceed their duty limit ("
                        + ", ".join(f"{b['crew_set']} on {trips[b['trip']]['number']} +{b['over_by']} min"
                                    for b in breaches[:3]) + ").")
    return problems
