"""Deterministic operations engine — the 'math' the LLM is never trusted with.

* propagate()        : delay propagation through aircraft rotations, station closures
                       (slot-controlled reopening) and rail corridor blocks (hold / divert / manual working)
* crew_check()       : flight-duty-period legality per crew set
* resolve_crew()     : reserve call-out or cancellation when a crew goes illegal
* classify()         : which bookings are delayed, misconnected or cancelled
* rebook()           : capacity-constrained, priority-ordered re-accommodation
                       (direct, 1-stop via hub, airport->rail multimodal, next-day fallback)
* cost_and_kpis()    : ₹ cost model + passenger / ops / CO2 KPIs
"""
from __future__ import annotations

import copy
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import rules
from .data.seed import CO_LOCATED, HUBS, PET_LIMIT, RAIL_TO_AIR, TURN, block_time, station_coords
from .util import haversine_km

MCT = 45                 # minimum connecting time at hubs (min)
REBOOK_MCT = 60          # MCT used when building new 1-stop itineraries
ARR_SPACING = 2.5        # min between arrivals after a station reopens (~24/hr)
DEP_SPACING = 2.0        # min between departures after reopening
CREW_POST = 30           # post-flight duty minutes
AIR_TO_RAIL_TRANSFER = 75
DAY_END = 24 * 60 + 90   # last acceptable same-day arrival (01:30 next day)
INTERLINE_SEATS = 18     # partner-carrier seats purchasable per O&D for the evening

COST = {
    "meal": 450,                 # per pax delayed past the DGCA threshold for the flight's block time (rules.MEAL_AFTER)
    "hotel": 5500,               # per pax stranded overnight (hotel + transfers)
    "rebook_handling": 250,      # per rebooked pax
    "goodwill_cancel": 1500,     # per pax on a discretionary cancellation (weather is extraordinary)
    # airline-caused cancellation compensation: rules.cancel_compensation(block time)
    "reserve_callout": 18000,    # per reserve crew set
    "flight_delay_min": 220,     # crew OT, parking, APU per flight-minute of delay
    "flight_cancel_saving": -1100,  # per block-minute not flown (fuel, nav, landing fees)
    "rail_transfer": 650,
    "interline": 5200,           # partner-carrier seat purchase per pax        # rail ticket + airport->station transfer per pax
    "train_divert": 25000,       # extra traction energy + path per diverted train
    "train_manual": 4000,        # manual (paper line-clear) working per train
    "train_relief_crew": 6000,
    "rail_meal": 150,
    "diversion": 450000,         # per diverted flight: extra fuel, alternate airport fees, ferry to destination
    "spare_aircraft": 350000,    # standby aircraft activation: positioning, standby crew, catering transfer
    "pax_delay_min_soft": 6,     # soft cost / NPS impact per passenger-minute (reported separately)
}
CO2_T_PER_FLIGHT_MIN = 0.13      # A320-class ~2.5t fuel/h -> ~7.9t CO2/h
CO2_T_PER_RAIL_PAX = 0.004


@dataclass
class Constraints:
    closures: dict = field(default_factory=dict)          # station -> (start, end)
    corridor_blocks: dict = field(default_factory=dict)   # "A|B" -> (start, end)
    corridor_mode: str = "hold"                           # hold | divert | manual
    divert_extra: int = 55
    manual_extra: int = 20
    manual_headway: int = 15
    hold_headway: int = 8
    cancelled: set = field(default_factory=set)
    cancel_reason: dict = field(default_factory=dict)     # trip -> "discretionary" | "crew" | "multimodal" | "technical"
    grounded: dict = field(default_factory=dict)          # aircraft reg -> (start, end): aircraft on ground (AOG)
    reserve_from: dict = field(default_factory=dict)      # crew_set -> trip id where a reserve takes over
    relief_crew: set = field(default_factory=set)         # train crew sets relieved
    slow: dict = field(default_factory=dict)              # station -> (start, end): low visibility / crosswind rate cut
    now: float | None = None                              # flights departed by now are airborne: they can't ground-hold

    def clone(self) -> "Constraints":
        return copy.deepcopy(self)


def seg_key(a: str, b: str) -> str:
    return "|".join(sorted((a, b)))


# ----------------------------------------------------------------------------- propagation

def propagate(world: dict, c: Constraints) -> dict:
    trips = world["trips"]
    est: dict[str, dict] = {}
    arr_next: dict[str, float] = {}
    dep_next: dict[str, float] = {}
    seg_next: dict[str, float] = {}
    for t in sorted(trips.values(), key=lambda x: (x["sched_dep"], x["id"])):
        tid = t["id"]
        if tid in c.cancelled:
            est[tid] = {"dep": t["sched_dep"], "arr": t["sched_arr"], "delay": 0, "status": "cancelled"}
            continue
        if t["mode"] == "flight":
            ready = t["sched_dep"]
            prev = t.get("prev")
            while prev and prev in c.cancelled:
                prev = trips[prev].get("prev")
            if prev and prev in est:
                ready = max(ready, est[prev]["arr"] + TURN.get(t["vtype"], 40))
            dep = ready
            gnd = c.grounded.get(t["vehicle"])
            if gnd and dep >= gnd[0] - 5 and dep < gnd[1]:
                dep = gnd[1]  # aircraft on ground: this leg waits for the repair / replacement
            o = t["origin"]
            ocl = c.closures.get(o)
            osl = c.slow.get(o)
            if ocl and dep >= ocl[0] and dep < max(ocl[1], dep_next.get(o, ocl[1])):
                dep = max(dep, ocl[1], dep_next.get(o, ocl[1]))
                dep_next[o] = dep + DEP_SPACING
            elif osl and osl[0] <= dep < osl[1]:
                dep = max(dep, dep_next.get(o, dep))
                dep_next[o] = dep + rules.LVP_DEP_SPACING
            airborne = c.now is not None and dep <= c.now
            arr = dep + t["block"]
            d = t["dest"]
            dcl = c.closures.get(d)
            dsl = c.slow.get(d)
            want = arr
            if dcl and arr >= dcl[0] and arr < max(dcl[1], arr_next.get(d, dcl[1])):
                want = max(arr, dcl[1], arr_next.get(d, dcl[1]))
                arr_next[d] = want + ARR_SPACING
            elif dsl and dsl[0] <= arr < dsl[1]:
                want = max(arr, arr_next.get(d, arr))
                arr_next[d] = want + rules.LVP_ARR_SPACING
            extra = {}
            if want > arr and airborne and want - arr > rules.MAX_AIRBORNE_HOLD:
                # A2: already in the air with only MAX_AIRBORNE_HOLD of holding fuel: divert, refuel, continue later
                alt = alternate(world, d, arr, c)
                at_alt = arr + block_time(d, alt, t["vtype"])
                onward = block_time(alt, d, t["vtype"])
                final = max(want, at_alt + rules.DIVERT_TURN + onward)
                arr_next[d] = max(arr_next.get(d, 0), final + ARR_SPACING)
                extra = {"divert_to": alt, "divert_arr": at_alt}
                arr = final
            elif want > arr and not airborne:
                dep = want - t["block"]  # ground-hold at origin
                arr = want
            else:
                arr = want  # airborne holding (within fuel) or no restriction
            delay = max(0.0, arr - t["sched_arr"])
            est[tid] = {"dep": dep, "arr": arr, "delay": delay,
                        "dep_delay": max(0.0, dep - t["sched_dep"]),
                        "status": "diverted" if extra else "delayed" if delay >= 15 else "on_time", **extra}
        else:
            delay = 0.0
            dep_delay = 0.0
            for i, (a, b, t_in, _t_out) in enumerate(t["segments"]):
                key = seg_key(a, b)
                blk = c.corridor_blocks.get(key)
                if not blk:
                    continue
                s, e = blk
                enter = t_in + delay
                if c.corridor_mode == "hold":
                    frontier = max(e, seg_next.get(key, e))
                    if s <= enter < frontier:
                        new_enter = frontier
                        seg_next[key] = new_enter + c.hold_headway
                        delay += new_enter - enter
                elif c.corridor_mode == "divert":
                    if s <= enter < e:
                        delay += c.divert_extra
                elif c.corridor_mode == "manual":
                    if s <= enter < e:
                        new_enter = max(enter, seg_next.get(key, s))
                        seg_next[key] = new_enter + c.manual_headway
                        delay += (new_enter - enter) + c.manual_extra
                if i == 0:
                    dep_delay = delay
            est[tid] = {"dep": t["sched_dep"] + dep_delay, "arr": t["sched_arr"] + delay, "delay": delay,
                        "dep_delay": dep_delay, "status": "delayed" if delay >= 15 else "on_time"}
    return est


def alternate(world: dict, dest: str, at: float, c: Constraints) -> str:
    """Nearest other airport that is open when the diverting flight gets there."""
    la, lo = station_coords(dest)
    open_ = [code for code, st in world["stations"].items() if st["kind"] == "airport" and code != dest
             and not (code in c.closures and c.closures[code][0] <= at < c.closures[code][1])]
    return min(open_, key=lambda code: haversine_km(la, lo, *station_coords(code)))


# ----------------------------------------------------------------------------- crew

RESERVE_REPORT = 60   # a reserve crew signs on this long before the first leg it takes over


def _duty_breach(trips: dict, est: dict, cs: dict, legs: list, start: float, max_fdp: float, flight: bool) -> dict | None:
    """First leg of `legs` that breaks the duty rules for a crew that signed on at `start`, or None."""
    limit = start + max_fdp
    for i, lg in enumerate(legs, 1):
        end = est[lg]["arr"] + CREW_POST
        cap, rule, max_landings = limit, "flight duty period", rules.MAX_LANDINGS
        if not flight:
            rule, max_landings = "loco pilot duty", None
        elif rules.touches_wocl(start, end):
            cap, rule = min(limit, start + rules.WOCL_MAX_FDP), "duty into the WOCL (02:00-06:00)"
            max_landings = rules.WOCL_MAX_LANDINGS
        too_many = max_landings is not None and i > max_landings
        if end > cap or too_many:
            return {"crew_set": cs["id"], "kind": cs["kind"], "trip": lg, "vehicle": cs["vehicle"],
                    "station": trips[lg]["origin"], "over_by": max(0, round(end - cap)), "limit_at": cap,
                    "rule": f"{i} landings, limit {max_landings}" if too_many else rule, "members": len(cs["members"])}
    return None


def crew_check(world: dict, est: dict, c: Constraints) -> list[dict]:
    trips = world["trips"]
    breaches = []
    for cs in world["crew_sets"].values():
        legs = [lg for lg in cs["legs"] if lg not in c.cancelled]
        if not legs:
            continue
        if cs["kind"] == "train":
            if cs["id"] not in c.relief_crew:
                b = _duty_breach(trips, est, cs, legs, cs["duty_start"], cs["fdp_limit"], False)
                breaches += [b] if b else []
            continue
        takeover = c.reserve_from.get(cs["id"])
        flown = legs[: legs.index(takeover)] if takeover in legs else legs  # a reserve crew flies from the takeover on
        # A3: FDTL limit depends on how many landings this crew makes, and is cut if the duty reaches the WOCL
        # (fdp_limit is the rostered cap, which a company may set below the regulation)
        b = flown and _duty_breach(trips, est, cs, flown, cs["duty_start"],
                                   min(cs["fdp_limit"], rules.max_fdp(len(flown), cs["duty_start"])), True)
        if not b and takeover in legs:
            # A4: the reserve crew is held to the same rules, from its own sign-on
            rest = legs[legs.index(takeover):]
            sign_on = est[takeover]["dep"] - RESERVE_REPORT
            b = _duty_breach(trips, est, cs, rest, sign_on, rules.max_fdp(len(rest), sign_on), True)
            if b:
                b["reserve"] = True
        if b:
            breaches.append(b)
    return breaches


def reserve_key(station: str, vtype: str) -> str:
    """A4: reserves are counted per base and type rating: an A320-family crew can't fly an ATR."""
    return f"{station}/{rules.TYPE_FAMILY.get(vtype, vtype)}"


def resolve_crew(world: dict, c: Constraints, reserves: dict, protect: set, max_iter: int = 5):
    """Mutates c. Returns (est, actions, unresolved_breaches)."""
    trips = world["trips"]
    actions = []
    unresolved = []
    est = propagate(world, c)
    for _ in range(max_iter):
        breaches = crew_check(world, est, c)
        if not breaches:
            break
        # protected trips get reserves first, then by time of breach
        breaches.sort(key=lambda b: (b["trip"] not in protect, est[b["trip"]]["dep"]))
        changed = False
        for b in breaches:
            cs = world["crew_sets"][b["crew_set"]]
            if cs["kind"] == "train":
                c.relief_crew.add(cs["id"])
                actions.append({"type": "relief_crew", "trip": b["trip"], "crew_set": cs["id"],
                                "detail": f"Relief loco crew for {b['trip']} (would exceed duty by {b['over_by']} min)"})
                changed = True
                continue
            legs = [lg for lg in cs["legs"] if lg not in c.cancelled]
            idx = legs.index(b["trip"])
            # a reserve that would itself go illegal is not replaced by another one: the legs it can't fly are cancelled
            options = [] if b.get("reserve") else [
                lg for lg in legs[: idx + 1] if reserves.get(reserve_key(trips[lg]["origin"], trips[lg]["vtype"]), 0) > 0]
            if options:
                take = options[-1]
                reserves[reserve_key(trips[take]["origin"], trips[take]["vtype"])] -= 1
                c.reserve_from[cs["id"]] = take
                actions.append({"type": "crew_reserve", "trip": take, "crew_set": cs["id"],
                                "station": trips[take]["origin"],
                                "detail": f"Call {rules.TYPE_FAMILY.get(trips[take]['vtype'], '')}-rated reserve crew at "
                                          f"{trips[take]['origin']} to operate {take} onward"})
            else:
                for lg in legs[idx:]:
                    c.cancelled.add(lg)
                    c.cancel_reason[lg] = "crew"
                unresolved.append(b)
                actions.append({"type": "cancel", "trip": b["trip"], "reason": "crew",
                                "detail": f"Cancel {', '.join(legs[idx:])}: " + (
                                    f"reserve crew on {cs['vehicle']} would break {b['rule']}" if b.get("reserve") else
                                    f"crew {cs['id']} illegal, no {rules.TYPE_FAMILY.get(trips[b['trip']]['vtype'], '')}"
                                    f"-rated reserve at {b['station']}")})
            changed = True
        est = propagate(world, c)
        if not changed:
            break
    return est, actions, unresolved


# ----------------------------------------------------------------------------- classification

def booking_index(world: dict) -> dict:
    idx = defaultdict(list)
    for b in world["bookings"].values():
        for lg in b["legs"]:
            idx[lg].append(b["id"])
    return idx


def classify(world: dict, est: dict, c: Constraints, locked: dict | None = None) -> dict:
    """Return {'delayed': {bid: delay}, 'needs': {bid: (from_station, ready_time, reason)}, 'missed': [bid]}"""
    trips = world["trips"]
    locked = locked or {}
    delayed, needs, missed = {}, {}, []
    for b in world["bookings"].values():
        if b["id"] in locked:
            continue
        legs = b["legs"]
        broken_at = None
        reason = None
        for i, lg in enumerate(legs):
            if lg in c.cancelled:
                broken_at, reason = i, "cancelled"
                break
            if i > 0 and est[lg]["dep"] < est[legs[i - 1]]["arr"] + MCT:
                broken_at, reason = i, "missed_connection"
                break
        if broken_at is None:
            d = est[legs[-1]]["arr"] - trips[legs[-1]]["sched_arr"]
            if d >= 15:
                delayed[b["id"]] = d
            continue
        if broken_at == 0:
            t0 = trips[legs[0]]
            needs[b["id"]] = (t0["origin"], t0["sched_dep"] - 20, reason, 0)
        else:
            prev = legs[broken_at - 1]
            needs[b["id"]] = (trips[prev]["dest"], est[prev]["arr"] + 20, reason, broken_at)
            if reason == "missed_connection":
                missed.append(b["id"])
    return {"delayed": delayed, "needs": needs, "missed": missed}


def priority_reasons(pax: dict, booking: dict) -> list[tuple[str, int]]:
    """Why a traveller ranks where they do: [(reason, points)]."""
    needs, why = pax["needs"], []
    if "unaccompanied_minor" in needs:
        why.append(("Unaccompanied minor", 120))
    care = [x for x in ("medical", "wheelchair") if x in needs]
    if care:
        why.append((" + ".join(care).capitalize(), 100))
    # animal welfare: after people needing assistance, ahead of loyalty status alone; the hold is the harsher wait
    if "pet_in_hold" in needs:
        why.append(("Pet in hold", 70))
    elif "pet_in_cabin" in needs:
        why.append(("Pet in cabin", 50))
    tier = {"platinum": 45, "gold": 30, "silver": 12}.get(pax["tier"], 0)
    if tier:
        why.append((f"{pax['tier'].capitalize()} member", tier))
    if booking.get("cls") == "J":
        why.append(("Business class", 25))
    if len(booking["legs"]) > 1:
        why.append(("Connecting trip", 10))
    return why


def priority_score(pax: dict, booking: dict) -> int:
    return sum(pts for _, pts in priority_reasons(pax, booking))


# ----------------------------------------------------------------------------- rebooking

def _seat_map(world: dict, est: dict, c: Constraints, exclude: set, locked: dict) -> dict:
    load = Counter()
    for b in world["bookings"].values():
        if b["id"] in exclude:
            # keep the legs already flown before the break
            continue
        legs = locked.get(b["id"], b["legs"])
        for lg in legs:
            if lg not in c.cancelled:
                load[lg] += 1
    return {tid: t["capacity"] - load[tid] for tid, t in world["trips"].items() if tid not in c.cancelled}


def pet_kind(pax: dict) -> str | None:
    """'pet_in_cabin' / 'pet_in_hold' when this passenger travels with a pet, else None."""
    return next((x for x in pax["needs"] if x.startswith("pet_")), None)


def pet_bookings(world: dict) -> list[tuple[str, str]]:
    """[(booking id, pet kind)], computed once per world: the plan search needs it hundreds of times."""
    rows = world.get("_pet_bookings")  # dropped when a traveller adds or removes a pet
    if rows is None:
        pax = world["passengers"]
        rows = [(b["id"], k) for b in world["bookings"].values() if (k := pet_kind(pax[b["pax_id"]]))]
        world["_pet_bookings"] = rows
    return rows


def pet_space(world: dict, legs_of) -> dict:
    """Free pet places per trip and kind. `legs_of(booking id)` returns the trips that booking occupies."""
    left = {tid: dict(PET_LIMIT[t["vtype"]]) for tid, t in world["trips"].items()}
    for bid, kind in pet_bookings(world):
        for lg in legs_of(bid):
            if lg in left:
                left[lg][kind] -= 1
    return left


def party_seats(seats: dict, space: dict, size: int, pets: Counter) -> dict:
    """The seat map as a party travelling together sees it: a trip without room for all of them and all their pets
    counts as full."""
    if size == 1 and not pets:
        return seats
    return {tid: n if n >= size and all(space[tid][k] >= q for k, q in pets.items()) else 0 for tid, n in seats.items()}


def party_pets(world: dict, bids) -> Counter:
    kinds = (pet_kind(world["passengers"][world["bookings"][b]["pax_id"]]) for b in bids)
    return Counter(k for k in kinds if k)


def _departures(world: dict, est: dict, c: Constraints) -> dict:
    by_origin = defaultdict(list)
    for tid, t in world["trips"].items():
        if tid in c.cancelled:
            continue
        by_origin[t["origin"]].append(tid)
        if t["mode"] == "train":
            # intermediate boarding not modelled; endpoints only
            pass
    for k in by_origin:
        by_origin[k].sort(key=lambda x: est[x]["dep"])
    return by_origin


CARE_MCT = 90             # connection time for travellers using a wheelchair or with a medical need
UM_LATEST_ARR = 22 * 60   # an unaccompanied minor is never rebooked to land after 22:00


def care_rules(needs) -> dict:
    """A8: what a rebooking may offer travellers who need care. Unaccompanied minors: direct flights only, no rail
    transfer, no partner airline, land by 22:00 (else a protected morning flight with a staff escort).
    Wheelchair / medical: longer connections, no partner airline (assistance can't be confirmed there)."""
    needs = set(needs)
    minor = "unaccompanied_minor" in needs
    assist = minor or bool({"wheelchair", "medical"} & needs)
    return {"minor": minor, "direct_only": minor, "rail": not minor, "no_partner": assist,
            "latest_arr": UM_LATEST_ARR if minor else None, "mct": CARE_MCT if assist else REBOOK_MCT,
            "medical": "medical" in needs}


def search_options(world, est, seats, by_origin, frm, dest, ready, allow_rail, exclude_trips=(), limit=4,
                   at_airport=True, mct=REBOOK_MCT, direct_only=False, latest_arr=None):
    trips = world["trips"]
    found = []

    def ok(tid, t_ready):
        return tid not in exclude_trips and seats.get(tid, 0) > 0 and est[tid]["dep"] >= t_ready

    # direct
    for tid in by_origin.get(frm, []):
        if trips[tid]["dest"] == dest and ok(tid, ready):
            found.append({"legs": [tid], "dep": est[tid]["dep"], "arr": est[tid]["arr"], "mode": trips[tid]["mode"]})
            if len(found) >= 2:
                break
    # one-stop via hub
    for h in ([] if direct_only else HUBS):
        if h in (frm, dest):
            continue
        n = 0
        for t1 in by_origin.get(frm, []):
            if trips[t1]["dest"] != h or not ok(t1, ready) or trips[t1]["mode"] != "flight":
                continue
            n += 1
            if n > 3:
                break
            for t2 in by_origin.get(h, []):
                if trips[t2]["dest"] == dest and ok(t2, est[t1]["arr"] + mct):
                    found.append({"legs": [t1, t2], "dep": est[t1]["dep"], "arr": est[t2]["arr"] + 10, "mode": "flight"})
                    break
    # multimodal: airport -> co-located rail station
    if allow_rail:
        rf = CO_LOCATED.get(frm, frm if frm in RAIL_TO_AIR else None)
        rd = CO_LOCATED.get(dest, dest if dest in RAIL_TO_AIR else None)
        if rf and rd and rf != rd:
            t_ready = ready + (AIR_TO_RAIL_TRANSFER if (frm in CO_LOCATED and at_airport) else 15)
            for tid in by_origin.get(rf, []):
                if trips[tid]["dest"] == rd and ok(tid, t_ready):
                    found.append({"legs": [tid], "dep": est[tid]["dep"], "arr": est[tid]["arr"], "mode": "train"})
                    break
    if latest_arr is not None:
        found = [o for o in found if o["arr"] <= latest_arr]
    found.sort(key=lambda o: (o["arr"], len(o["legs"])))
    # dedupe by legs
    out, seen = [], set()
    for o in found:
        k = tuple(o["legs"])
        if k not in seen:
            seen.add(k)
            out.append(o)
    return out[:limit]


def rebook(world: dict, est: dict, c: Constraints, needs: dict, allow_rail: bool, now: float,
           locked: dict | None = None) -> list[dict]:
    trips, bookings, pax = world["trips"], world["bookings"], world["passengers"]
    locked = locked or {}
    seats = _seat_map(world, est, c, exclude=set(needs), locked=locked)
    # passengers who already flew a leg before the break keep that seat
    for bid, (frm, ready, reason, k) in needs.items():
        for lg in bookings[bid]["legs"][:k]:
            if lg in seats:
                seats[lg] -= 1
    # same for pets: travellers being rebooked only hold a pet place on the legs already flown
    space = pet_space(world, lambda bid: bookings[bid]["legs"][:needs[bid][3]] if bid in needs
                      else locked.get(bid, bookings[bid]["legs"]))
    by_origin = _departures(world, est, c)
    partner = Counter({(a, b): INTERLINE_SEATS for a in HUBS for b in world["stations"]})
    partner.update({(b, a): INTERLINE_SEATS for a in HUBS for b in world["stations"]})
    closure_end = {st: e for st, (s_, e) in c.closures.items()}
    # people travelling together are rebooked as one party, at the priority of their highest-ranked member
    parties = defaultdict(list)
    for bid in needs:
        parties[bookings[bid].get("group") or bid].append(bid)
    order = sorted(parties.values(), key=lambda bids: (
        -max(priority_score(pax[bookings[b]["pax_id"]], bookings[b]) for b in bids), needs[bids[0]][1]))
    out = []
    for bids in order:
        # the members share the same trips, so one search answers for all of them
        frm, ready, reason, k = needs[bids[0]]
        b = bookings[bids[0]]
        size, pets = len(bids), party_pets(world, bids)
        care = care_rules(n for x in bids for n in pax[bookings[x]["pax_id"]]["needs"])
        # passengers not yet travelling are notified proactively: they can take an earlier
        # departure (up to 2h earlier) or go straight to the rail station instead of the airport
        at_airport = k > 0 or trips[b["legs"][0]]["sched_dep"] - now < 100
        if k == 0:
            ready = max(now + 40, trips[b["legs"][0]]["sched_dep"] - 120)
        ready = max(ready, now + 30)
        orig_arr = trips[b["legs"][-1]]["sched_arr"]

        def assign(**a):
            for x in bids:
                out.append({"booking": x, "reason": reason, "from": frm, "delay": max(0.0, a["new_arr"] - orig_arr), **a,
                            **({"pet": True} if pet_kind(pax[bookings[x]["pax_id"]]) else {}),
                            # staff see these on the new booking: escort for a minor, fresh medical clearance
                            **({"escort": True} if care["minor"] else {}),
                            **({"medical_clearance": True} if care["medical"] else {})})

        opts = search_options(world, est, party_seats(seats, space, size, pets), by_origin, frm, b["dest"], ready,
                              allow_rail and care["rail"], exclude_trips=set(b["legs"]), limit=1, at_airport=at_airport,
                              mct=care["mct"], direct_only=care["direct_only"], latest_arr=care["latest_arr"])
        both_air = world["stations"][frm]["kind"] == "airport" and world["stations"][b["dest"]]["kind"] == "airport"
        h = sum(ord(ch) for ch in frm + b["dest"])
        if ((not opts or opts[0]["arr"] > DAY_END) and both_air and partner[(frm, b["dest"])] >= size and not pets
                and not care["no_partner"]):
            # (never for pets: a place for the animal on another airline can't be confirmed from here)
            # interline: buy a seat on a partner carrier's evening service on the same O&D
            partner[(frm, b["dest"])] -= size
            blk = block_time(frm, b["dest"])
            dep = max(ready + 30, closure_end.get(frm, 0) + 45, closure_end.get(b["dest"], 0) + 30 - blk)
            if dep + blk <= DAY_END:
                assign(kind="interline", legs=b["legs"][:k] + [f"PX{2000 + h % 900}"], new_legs=[f"PX{2000 + h % 900}"],
                       new_dep=dep, new_arr=dep + blk, partner=True)
                continue
        if opts and opts[0]["arr"] <= DAY_END:
            o = opts[0]
            for lg in o["legs"]:
                seats[lg] -= size
                for pet, q in pets.items():
                    space[lg][pet] -= q
            assign(kind="rail" if o["mode"] == "train" else "same_day", legs=b["legs"][:k] + o["legs"],
                   new_legs=o["legs"], new_dep=o["dep"], new_arr=o["arr"])
        else:
            # protected next-morning departure (synthetic recovery flight / first wave)
            dep = 24 * 60 + 6 * 60 + 30 + (h % 8) * 15   # first-wave recovery departures 06:30-08:15
            assign(kind="next_day", legs=b["legs"][:k], new_legs=[f"AX9{h % 90 + 10}"], new_dep=dep,
                   new_arr=dep + (block_time(frm, b["dest"]) if both_air else 240))
    return out


# ----------------------------------------------------------------------------- KPIs

def cost_and_kpis(world: dict, est: dict, c: Constraints, cls: dict, assignments: list[dict],
                  actions: list[dict]) -> tuple[dict, dict]:
    trips, bookings, pax = world["trips"], world["bookings"], world["passengers"]
    bidx = booking_index(world)
    cost = defaultdict(float)

    # flight / train ops
    flight_delay_min = 0.0
    cancelled_flights = [t for t in c.cancelled if trips[t]["mode"] == "flight"]
    for tid, e in est.items():
        t = trips[tid]
        if e["status"] == "cancelled":
            continue
        if t["mode"] == "flight":
            flight_delay_min += e["delay"]
    cost["Flight delay ops (crew OT, parking)"] += flight_delay_min * COST["flight_delay_min"]
    cost["Cancelled-flight ops saving"] += sum(trips[t]["block"] for t in cancelled_flights) * COST["flight_cancel_saving"]

    reserve_sets = sum(1 for a in actions if a["type"] == "crew_reserve")
    cost["Reserve crew call-out"] += reserve_sets * COST["reserve_callout"]
    relief = sum(1 for a in actions if a["type"] == "relief_crew")
    cost["Relief loco crew"] += relief * COST["train_relief_crew"]
    cost["Train diversion"] += sum(1 for a in actions if a["type"] == "divert") * COST["train_divert"]
    cost["Manual line-clear working"] += sum(1 for a in actions if a["type"] == "manual_working") * COST["train_manual"]
    cost["Spare aircraft activation"] += sum(1 for a in actions if a["type"] == "spare_aircraft") * COST["spare_aircraft"]
    diversions = sum(1 for e in est.values() if e["status"] == "diverted")
    cost["Diversions (fuel, alternate fees)"] += diversions * COST["diversion"]

    # passengers
    pax_delay = 0.0
    meals = 0
    for bid, d in cls["delayed"].items():
        pax_delay += d
        last = trips[bookings[bid]["legs"][-1]]
        is_train = last["mode"] == "train"
        # A9: DGCA meal threshold depends on the flight's block time (2 / 3 / 4 h); rail keeps 2 h
        if d > (120 if is_train else rules.meal_after(last["block"])):
            meals += 1
            cost["Meals & refreshments (DGCA delay thresholds)"] += COST["rail_meal"] if is_train else COST["meal"]
    stranded = 0
    interline = 0
    rail_moves = 0
    same_day = 0
    for a in assignments:
        pax_delay += a["delay"]
        cost["Rebooking handling"] += COST["rebook_handling"]
        if a["kind"] == "next_day":
            stranded += 1
            cost["Hotels & transfers (overnight)"] += COST["hotel"]
        elif a["kind"] == "rail":
            rail_moves += 1
            same_day += 1
            cost["Airport→rail transfers"] += COST["rail_transfer"]
        elif a["kind"] == "interline":
            same_day += 1
            interline += 1
            cost["Interline (partner carrier) seats"] += COST["interline"]
        else:
            same_day += 1
            if a["delay"] > rules.meal_after(trips[bookings[a["booking"]]["legs"][-1]]["block"]):
                meals += 1
                cost["Meals & refreshments (DGCA delay thresholds)"] += COST["meal"]
        # compensation on cancellations
        first_cancel = next((lg for lg in bookings[a["booking"]]["legs"] if lg in c.cancelled), None)
        if first_cancel:
            r = c.cancel_reason.get(first_cancel, "discretionary")
            # A9: crew legality and technical (AOG) cancellations are airline caused → DGCA compensation by block time.
            # Weather / planned cancellations during a closure are extraordinary circumstances: goodwill only.
            airline_caused = r in ("crew", "technical")
            label = {"crew": "Crew-caused cancellation compensation", "technical": "Technical (AOG) cancellation compensation"}
            cost[label.get(r, "Goodwill (planned cancellations)")] += (
                rules.cancel_compensation(trips[first_cancel]["block"]) if airline_caused else COST["goodwill_cancel"])

    affected_pax = len(cls["delayed"]) + len(assignments)
    # priority protection
    pri_total, pri_ok = 0, 0
    a_by_b = {a["booking"]: a for a in assignments}
    for bid in list(cls["delayed"].keys()) + list(a_by_b.keys()):
        p = pax[bookings[bid]["pax_id"]]
        if priority_score(p, bookings[bid]) >= 30:
            pri_total += 1
            a = a_by_b.get(bid)
            d = a["delay"] if a else cls["delayed"][bid]
            if (not a or a["kind"] != "next_day") and d <= 180:
                pri_ok += 1

    pets = [a for a in assignments if pet_kind(pax[bookings[a["booking"]]["pax_id"]])]

    parties = defaultdict(list)
    for a in assignments:
        if bookings[a["booking"]].get("group"):
            parties[bookings[a["booking"]]["group"]].append((a["kind"], tuple(a["new_legs"])))
    parties = [v for v in parties.values() if len(v) > 1]

    missed_total = len(cls["missed"])
    missed_unprotected = sum(1 for bid in cls["missed"] if a_by_b.get(bid, {}).get("kind") == "next_day")

    # CO2 delta vs schedule (flights not flown save, rail transfers add a little)
    co2 = -sum(trips[t]["block"] for t in cancelled_flights) * CO2_T_PER_FLIGHT_MIN + rail_moves * CO2_T_PER_RAIL_PAX

    flights_delayed = sum(1 for tid, e in est.items() if trips[tid]["mode"] == "flight" and e["status"] == "delayed")
    trains_delayed = sum(1 for tid, e in est.items() if trips[tid]["mode"] == "train" and e["status"] == "delayed")
    total_cost = sum(cost.values())
    kpis = {
        "direct_cost": round(total_cost),
        "pax_affected": affected_pax,
        "pax_delay_minutes": round(pax_delay),
        "avg_delay_min": round(pax_delay / affected_pax, 1) if affected_pax else 0.0,
        "soft_cost": round(pax_delay * COST["pax_delay_min_soft"]),
        "flights_delayed": flights_delayed,
        "trains_delayed": trains_delayed,
        "cancellations": len(cancelled_flights),
        "rebooked_same_day": same_day,
        "rail_transfers": rail_moves,
        "interline": interline,
        "stranded_overnight": stranded,
        "missed_connections": missed_total,
        "missed_unprotected": missed_unprotected,
        "crew_unresolved": sum(1 for a in actions if a["type"] == "cancel" and a.get("reason") == "crew"),
        "reserves_used": reserve_sets,
        "priority_total": pri_total,
        "pets_rebooked": len(pets),
        "groups_rebooked": len(parties),
        "groups_together": sum(1 for v in parties if len(set(v)) == 1),
        "pets_same_day": sum(1 for a in pets if a["kind"] != "next_day"),
        "priority_protected_pct": round(100 * pri_ok / pri_total, 1) if pri_total else 100.0,
        "co2_delta_t": round(co2, 1),
        "meals": meals,
        "diversions": diversions,
        "reaccommodation_pct": round(100 * same_day / len(assignments), 1) if assignments else 100.0,
    }
    return kpis, {k: round(v) for k, v in cost.items() if abs(v) >= 1}
