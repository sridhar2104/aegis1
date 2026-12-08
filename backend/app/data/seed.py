"""Deterministic mock world: ~85 flights + 20 trains, ~16k passengers, crew rosters, assets.

Everything is generated from a seed so the demo is reproducible, but the
structure is realistic: aircraft rotations, hub connections, crew duty
periods (some deliberately tight), multimodal co-location (airport <-> rail
station) and an asset register with telemetry baselines.
"""
import random
from collections import defaultdict

from ..rules import LOCO_PILOT_MAX_DUTY, max_fdp
from ..util import haversine_km, pnr

AIRPORTS = {
    "DEL": ("Delhi", 28.5562, 77.1000),
    "BOM": ("Mumbai", 19.0896, 72.8656),
    "BLR": ("Bengaluru", 13.1986, 77.7066),
    "HYD": ("Hyderabad", 17.2403, 78.4294),
    "MAA": ("Chennai", 12.9941, 80.1709),
    "CCU": ("Kolkata", 22.6547, 88.4467),
    "AMD": ("Ahmedabad", 23.0772, 72.6347),
    "PNQ": ("Pune", 18.5821, 73.9197),
    "GOI": ("Goa", 15.3800, 73.8314),
    "JAI": ("Jaipur", 26.8242, 75.8122),
    "LKO": ("Lucknow", 26.7606, 80.8893),
    "COK": ("Kochi", 10.1520, 76.4019),
    "IXC": ("Chandigarh", 30.6735, 76.7885),
    "VNS": ("Varanasi", 25.4524, 82.8593),
}
RAIL = {
    "NDLS": ("New Delhi", 28.6430, 77.2194),
    "AGC": ("Agra Cantt", 27.1587, 77.9905),
    "GWL": ("Gwalior", 26.2183, 78.1828),
    "JP": ("Jaipur Jn", 26.9196, 75.7878),
    "CNB": ("Kanpur Central", 26.4537, 80.3505),
    "LJN": ("Lucknow Jn", 26.8329, 80.9223),
}
# airport -> rail station in the same city (enables multimodal recovery)
CO_LOCATED = {"DEL": "NDLS", "JAI": "JP", "LKO": "LJN"}
RAIL_TO_AIR = {v: k for k, v in CO_LOCATED.items()}
HUBS = ["DEL", "BOM", "BLR"]

AIRCRAFT = {"A320": 180, "A321": 220, "ATR72": 72}
# places for pets on each trip (illustrative): an ATR has no hold suitable for live animals
PET_LIMIT = {"A320": {"pet_in_cabin": 3, "pet_in_hold": 2}, "A321": {"pet_in_cabin": 4, "pet_in_hold": 3},
             "ATR72": {"pet_in_cabin": 2, "pet_in_hold": 0}, "train": {"pet_in_cabin": 6, "pet_in_hold": 3}}
TURN = {"A320": 40, "A321": 45, "ATR72": 30}
SPARES = [("VT-ASP", "A320", "DEL"), ("VT-ASQ", "A321", "BOM")]

FIRST = ["Aarav", "Vivaan", "Aditya", "Ananya", "Diya", "Ishaan", "Kavya", "Meera", "Rohan", "Saanvi", "Arjun",
         "Priya", "Rahul", "Sneha", "Karthik", "Lakshmi", "Venkat", "Divya", "Suresh", "Anjali", "Farhan", "Zoya",
         "Imran", "Sana", "Gurpreet", "Harpreet", "Joseph", "Maria", "Arnab", "Riya", "Sourav", "Pooja", "Nikhil",
         "Neha", "Manoj", "Sunita", "Tenzin", "Aisha", "Vikram", "Shreya"]
LAST = ["Sharma", "Verma", "Iyer", "Reddy", "Nair", "Banerjee", "Chatterjee", "Patel", "Shah", "Deshmukh",
        "Kulkarni", "Gupta", "Singh", "Khan", "Das", "Menon", "Rao", "Pillai", "Mehta", "Joshi", "Bose",
        "Mukherjee", "Chopra", "Kapoor", "Agarwal", "Fernandes", "D'Souza", "Naidu", "Krishnan", "Mishra"]
REGION_LANG = {"MAA": "ta", "HYD": "te", "CCU": "bn", "BOM": "mr", "PNQ": "mr"}
CREW_ROLES_JET = ["Captain", "First Officer", "Cabin Lead", "Cabin Crew", "Cabin Crew", "Cabin Crew"]
CREW_ROLES_ATR = ["Captain", "First Officer", "Cabin Lead", "Cabin Crew"]

OUTSTATIONS = {
    "DEL": ["BOM", "BLR", "HYD", "MAA", "CCU", "AMD", "PNQ", "GOI", "COK", "VNS", "IXC", "JAI", "LKO"],
    "BOM": ["DEL", "BLR", "GOI", "AMD", "HYD", "MAA", "CCU", "COK"],
    "BLR": ["DEL", "BOM", "HYD", "MAA", "COK", "GOI", "CCU", "PNQ"],
}


def station_coords(code):
    if code in AIRPORTS:
        return AIRPORTS[code][1], AIRPORTS[code][2]
    return RAIL[code][1], RAIL[code][2]


def block_time(o, d, vtype="A320"):
    (la1, lo1), (la2, lo2) = station_coords(o), station_coords(d)
    km = haversine_km(la1, lo1, la2, lo2)
    speed = 480 if vtype == "ATR72" else 760
    return int(5 * round((km / speed * 60 + 28) / 5))


def _tail_specs(rng):
    specs = []
    # DEL bank — the storm hub. Deliberately dense between 15:30 and 19:30.
    del_types = ["A320", "A321", "A320", "A320", "A321", "A320", "A320", "A320", "A321"]
    for i, vt in enumerate(del_types):
        start_out = i % 3 == 1  # some aircraft arrive into DEL during the storm
        specs.append(("DEL", vt, rng.randint(13 * 60 + 40, 16 * 60 + 30), start_out, None))
    # ATR shuttles with rail alternatives (multimodal candidates)
    specs.append(("DEL", "ATR72", 15 * 60 + 5, False, ["JAI", "LKO", "JAI"]))
    specs.append(("DEL", "ATR72", 15 * 60 + 50, False, ["LKO", "JAI", "IXC"]))
    specs.append(("DEL", "ATR72", 14 * 60 + 40, True, ["JAI", "IXC", "LKO"]))
    for _ in range(6):
        specs.append(("BOM", rng.choice(["A320", "A321"]), rng.randint(13 * 60 + 30, 16 * 60 + 40), rng.random() < 0.3, None))
    for _ in range(5):
        specs.append(("BLR", "A320", rng.randint(13 * 60 + 30, 16 * 60 + 40), rng.random() < 0.3, None))
    return specs


def _gen_flights(rng):
    trips, crew_sets, vehicles = {}, {}, {}
    fno = 201
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    for ti, (hub, vt, start, start_out, forced) in enumerate(_tail_specs(rng)):
        reg = f"VT-A{letters[ti // 24 % 24]}{letters[ti % 24]}"
        pool = OUTSTATIONS[hub] if not forced else forced
        legs_plan = []
        if forced:
            outs = list(forced)
        else:
            weighted = pool + [x for x in pool if x in ("BOM", "BLR", "HYD", "CCU", "DEL", "MAA")] * 2
            outs = []
            while len(outs) < 3:
                o = rng.choice(weighted)
                if not outs or outs[-1] != o:
                    outs.append(o)
        if start_out:
            legs_plan.append((outs[0], hub))
            for o in outs[1:]:
                legs_plan += [(hub, o), (o, hub)]
        else:
            for o in outs:
                legs_plan += [(hub, o), (o, hub)]
        t = start
        prev = None
        leg_ids = []
        for (o, d) in legs_plan:
            if t > 23 * 60 + 10 or len(leg_ids) >= (6 if vt == "ATR72" else 4):
                break
            blk = block_time(o, d, vt)
            tid = f"AX{fno}"
            fno += 2 if rng.random() < 0.6 else 3
            trips[tid] = {
                "id": tid, "mode": "flight", "number": tid, "name": f"{AIRPORTS[o][0]} → {AIRPORTS[d][0]}",
                "origin": o, "dest": d, "sched_dep": t, "sched_arr": t + blk, "block": blk,
                "vehicle": reg, "vtype": vt, "capacity": AIRCRAFT[vt], "prev": prev, "next": None,
                "crew_set": f"CS-{reg}", "segments": None,
            }
            if prev:
                trips[prev]["next"] = tid
            leg_ids.append(tid)
            prev = tid
            t = t + blk + TURN[vt] + rng.choice([0, 5, 10, 15])
        vehicles[reg] = {"id": reg, "type": vt, "base": hub, "legs": leg_ids}
        # crew set: same crew for the whole rotation (simplification of a pairing)
        first_dep = trips[leg_ids[0]]["sched_dep"]
        last_arr = trips[leg_ids[-1]]["sched_arr"]
        fdp = max_fdp(len(leg_ids), first_dep - 60)  # FDTL limit for this many landings and sign-on time (rules.py)
        if rng.random() < 0.55:
            # tight crew: flew morning sectors already; only 10-110 min of slack left
            slack = rng.randint(10, 110)
            duty_start = min(first_dep - 60, last_arr + 30 + slack - fdp)
        else:
            duty_start = first_dep - 60
        roles = CREW_ROLES_ATR if vt == "ATR72" else CREW_ROLES_JET
        members = [{"id": f"C{ti:02d}{k}", "name": f"{rng.choice(FIRST)} {rng.choice(LAST)}", "role": r}
                   for k, r in enumerate(roles)]
        crew_sets[f"CS-{reg}"] = {
            "id": f"CS-{reg}", "kind": "flight", "vehicle": reg, "base": hub, "legs": leg_ids,
            "duty_start": duty_start, "fdp_limit": fdp, "members": members,
        }
    return trips, crew_sets, vehicles


TRAIN_LINES = [
    # (name, stops [(station, run_minutes_from_prev)], departures)
    ("Gatimaan Exp", [("NDLS", 0), ("AGC", 100), ("GWL", 75)], [14 * 60 + 10, 15 * 60 + 30, 16 * 60 + 40, 17 * 60 + 50]),
    ("Taj Shatabdi", [("GWL", 0), ("AGC", 75), ("NDLS", 105)], [14 * 60 + 30, 15 * 60 + 50, 17 * 60 + 5, 18 * 60 + 20]),
    ("Pink City Shatabdi", [("NDLS", 0), ("JP", 270)], [14 * 60 + 45, 16 * 60 + 20, 18 * 60 + 5, 20 * 60 + 40]),
    ("Ajmer Shatabdi", [("JP", 0), ("NDLS", 265)], [15 * 60 + 0, 16 * 60 + 40, 18 * 60 + 30, 20 * 60 + 15]),
    ("Lucknow Vande Bharat", [("NDLS", 0), ("CNB", 285), ("LJN", 75)], [15 * 60 + 10, 16 * 60 + 55, 19 * 60 + 20]),
    ("Lucknow Mail", [("LJN", 0), ("CNB", 75), ("NDLS", 290)], [14 * 60 + 20, 16 * 60 + 0, 18 * 60 + 40]),
]


def _gen_trains(rng):
    trips, crew_sets = {}, {}
    num = 12401
    for name, stops, deps in TRAIN_LINES:
        for dep in deps:
            tid = str(num)
            num += 2
            t = dep
            stop_rows, segments = [], []
            for i, (st, run) in enumerate(stops):
                if i == 0:
                    stop_rows.append({"station": st, "arr": None, "dep": t})
                else:
                    seg_in = t
                    t = t + run
                    segments.append([stops[i - 1][0], st, seg_in, t])
                    last = i == len(stops) - 1
                    stop_rows.append({"station": st, "arr": t, "dep": None if last else t + 3})
                    if not last:
                        t += 3
            cap = rng.choice([360, 420, 480, 560])
            trips[tid] = {
                "id": tid, "mode": "train", "number": tid, "name": name,
                "origin": stops[0][0], "dest": stops[-1][0], "sched_dep": dep, "sched_arr": t,
                "block": t - dep, "vehicle": f"RAKE-{tid}", "vtype": "train", "capacity": cap,
                "prev": None, "next": None, "crew_set": f"LP-{tid}", "stops": stop_rows, "segments": segments,
            }
            crew_sets[f"LP-{tid}"] = {
                "id": f"LP-{tid}", "kind": "train", "vehicle": f"RAKE-{tid}", "base": stops[0][0], "legs": [tid],
                "duty_start": dep - 30, "fdp_limit": LOCO_PILOT_MAX_DUTY,
                "members": [{"id": f"LP{tid}a", "name": f"{rng.choice(FIRST)} {rng.choice(LAST)}", "role": "Loco Pilot"},
                            {"id": f"LP{tid}b", "name": f"{rng.choice(FIRST)} {rng.choice(LAST)}", "role": "Asst. Loco Pilot"},
                            {"id": f"LP{tid}c", "name": f"{rng.choice(FIRST)} {rng.choice(LAST)}", "role": "Train Manager"}],
            }
    return trips, crew_sets


def _pick_lang(rng, o, d):
    for st in (o, d):
        if st in REGION_LANG and rng.random() < 0.45:
            return REGION_LANG[st]
    return "hi" if rng.random() < 0.52 else "en"


def _new_pax(rng, pid, o, d):
    r = rng.random()
    tier = "platinum" if r < 0.03 else "gold" if r < 0.09 else "silver" if r < 0.2 else "none"
    needs = []
    n = rng.random()
    if n < 0.015:
        needs.append("wheelchair")
    elif n < 0.020:
        needs.append("unaccompanied_minor")
    elif n < 0.025:
        needs.append("medical")
    # own random stream per passenger, so adding pets leaves the rest of the seeded world unchanged
    r_pet = random.Random(f"pet-{pid}").random()
    if r_pet < 0.010:
        needs.append("pet_in_cabin")   # travels with its owner
    elif r_pet < 0.015:
        needs.append("pet_in_hold")    # live animal carried in the hold
    lang = _pick_lang(rng, o, d)
    name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
    channel = "whatsapp" if rng.random() < 0.55 else ("sms" if rng.random() < 0.6 else "email")
    if tier in ("gold", "platinum"):
        channel = "app"
    return {"id": pid, "name": name, "lang": lang, "tier": tier, "needs": needs,
            "phone": f"+91 9{rng.randint(100000000, 999999999)}"[:15],
            "email": f"{name.split()[0].lower()}.{pid.lower()}@example.in", "channel": channel}


def _gen_bookings(rng, trips):
    passengers, bookings = {}, {}
    load = defaultdict(int)
    pid_n, bid_n = 1, 1
    used_pnr = set()
    pet_load = defaultdict(int)

    def add(legs, cls="Y"):
        nonlocal pid_n, bid_n
        o, d = trips[legs[0]]["origin"], trips[legs[-1]]["dest"]
        pid = f"P{pid_n:05d}"
        pid_n += 1
        passengers[pid] = p = _new_pax(rng, pid, o, d)
        for need in [x for x in p["needs"] if x in PET_LIMIT["A320"]]:
            if any(pet_load[lg, need] >= PET_LIMIT[trips[lg]["vtype"]][need] for lg in legs):
                p["needs"].remove(need)  # no pet place left on this trip, so it isn't sold
            else:
                for lg in legs:
                    pet_load[lg, need] += 1
        code = pnr(rng)
        while code in used_pnr:
            code = pnr(rng)
        used_pnr.add(code)
        bid = f"B{bid_n:05d}"
        bid_n += 1
        bookings[bid] = {"id": bid, "pnr": code, "pax_id": pid, "legs": list(legs), "origin": o, "dest": d, "cls": cls}
        for lg in legs:
            load[lg] += 1

    flights = [t for t in trips.values() if t["mode"] == "flight"]
    targets = {t["id"]: int(t["capacity"] * rng.uniform(0.62, 0.9)) for t in trips.values()}
    targets.update({t["id"]: int(t["capacity"] * rng.uniform(0.6, 0.88)) for t in trips.values() if t["mode"] == "train"})

    # connecting itineraries via hubs
    for f1 in flights:
        if f1["dest"] not in HUBS:
            continue
        for f2 in flights:
            if f2["origin"] != f1["dest"] or f2["dest"] == f1["origin"]:
                continue
            gap = f2["sched_dep"] - f1["sched_arr"]
            if 50 <= gap <= 210:
                k = rng.randint(3, 14)
                for _ in range(k):
                    if load[f1["id"]] < targets[f1["id"]] and load[f2["id"]] < targets[f2["id"]]:
                        add([f1["id"], f2["id"]], "J" if rng.random() < 0.08 else "Y")
    # point-to-point
    for t in trips.values():
        while load[t["id"]] < targets[t["id"]]:
            add([t["id"]], "J" if (t["mode"] == "flight" and rng.random() < 0.07) else ("CC" if t["mode"] == "train" else "Y"))
    return passengers, bookings


def _form_groups(passengers, bookings):
    """Link some travellers on the same trips into families (2-4 people who must stay together). Each keeps their own
    PNR. Uses its own random stream, so the rest of the seeded day is unchanged."""
    rng = random.Random("groups")
    same_trip = defaultdict(list)
    for b in bookings.values():
        if "unaccompanied_minor" not in passengers[b["pax_id"]]["needs"]:
            same_trip[tuple(b["legs"]), b["cls"]].append(b)
    n = 0
    for rows in same_trip.values():
        i = 0
        while i < len(rows) - 1:
            if rng.random() >= 0.05:
                i += 1
                continue
            members = rows[i:i + rng.choice([2, 2, 3, 3, 4])]
            n += 1
            surname = passengers[members[0]["pax_id"]]["name"].split()[-1]
            for b in members:
                b["group"] = f"G{n:04d}"
                p = passengers[b["pax_id"]]
                p["name"] = f"{p['name'].split()[0]} {surname}"
            i += len(members)


ASSETS = [
    # id, name, kind, station, segment, metric, nominal, unit, noise
    ("TC-NDLS-AGC-14", "Track circuit 14 (NDLS–AGC Up line)", "track_circuit", "AGC", ["NDLS", "AGC"], "relay_voltage", 9.6, "V", 0.08),
    ("SIG-AGC-H7", "Home signal H7, Agra Cantt", "signal", "AGC", ["NDLS", "AGC"], "lamp_current", 1.20, "A", 0.02),
    ("PM-NDLS-112", "Point machine 112, New Delhi yard", "point_machine", "NDLS", None, "throw_time", 4.4, "s", 0.12),
    ("OHE-CNB-03", "OHE section 3, Kanpur", "ohe", "CNB", ["CNB", "LJN"], "catenary_kv", 25.0, "kV", 0.15),
    ("TC-NDLS-JP-07", "Track circuit 7 (NDLS–JP)", "track_circuit", "JP", ["NDLS", "JP"], "relay_voltage", 9.5, "V", 0.08),
    ("ILS-DEL-28", "ILS localizer RWY 28, Delhi", "ils", "DEL", None, "ddm_deviation", 0.0, "μA", 0.6),
    ("RWY-DEL-28", "Runway 10/28 surface sensors, Delhi", "runway", "DEL", None, "friction_mu", 0.62, "μ", 0.01),
    ("JB-DEL-T3-41", "Jet bridge 41, Delhi T3", "jet_bridge", "DEL", None, "hydraulic_bar", 180.0, "bar", 2.0),
    ("BHS-DEL-T3", "Baggage handling sorter, Delhi T3", "baggage", "DEL", None, "sorter_rate", 92.0, "%", 1.5),
    ("ILS-BOM-27", "ILS localizer RWY 27, Mumbai", "ils", "BOM", None, "ddm_deviation", 0.0, "μA", 0.6),
    ("JB-BOM-T2-12", "Jet bridge 12, Mumbai T2", "jet_bridge", "BOM", None, "hydraulic_bar", 178.0, "bar", 2.0),
    ("GPU-BLR-07", "Ground power unit 7, Bengaluru", "gpu", "BLR", None, "output_v", 115.0, "V", 0.4),
]

# fault library: kind -> [(fault, label, median repair min, sigma, skills, part)]
FAULT_LIBRARY = {
    "track_circuit": [
        ("relay_failure", "Track relay (QN1) failure", 45, 0.45, ["S&T signalling"], "relay_QN1"),
        ("cable_damage", "Signalling cable damage", 150, 0.55, ["S&T signalling", "Cable jointing"], "signal_cable_24c"),
        ("power_supply", "Track feed power supply fault", 40, 0.40, ["S&T signalling", "Electrical"], "ips_module"),
        ("rail_joint", "Insulated rail joint failure", 70, 0.5, ["P-Way", "S&T signalling"], "glued_joint"),
    ],
    "signal": [
        ("lamp_failure", "Signal LED unit failure", 25, 0.30, ["S&T signalling"], "led_unit"),
        ("cable_damage", "Signal cable damage", 140, 0.55, ["S&T signalling", "Cable jointing"], "signal_cable_24c"),
    ],
    "ils": [("ils_transmitter", "ILS localizer transmitter fault", 90, 0.5, ["CNS engineering"], "ils_tx_card")],
    "runway": [
        ("drainage_blockage", "Standing water: storm drain blockage", 75, 0.45, ["Airside ops", "Airport engineering"], "drain_pump"),
        ("fod_debris", "Storm debris / FOD on runway", 20, 0.35, ["Airside ops"], None),
    ],
    "aircraft_engine": [
        ("bleed_valve", "HP bleed valve stuck (engine 2)", 110, 0.45, ["B1 engine"], "hp_bleed_valve"),
        ("fuel_nozzle", "Fuel nozzle coking, borescope needed", 240, 0.5, ["B1 engine", "Borescope"], None),
        ("egt_probe", "EGT thermocouple / harness fault", 50, 0.4, ["B1 engine"], "egt_harness"),
    ],
    "jet_bridge": [("hydraulic_leak", "Hydraulic leak", 60, 0.4, ["Airport engineering"], "hydraulic_seal_kit")],
}

MAINT_CREWS = [
    {"id": "MC-ST-AGC", "name": "S&T Signal Gang, Agra", "base": "AGC", "skills": ["S&T signalling", "Cable jointing"], "eta": {"AGC": 18, "NDLS": 150}},
    {"id": "MC-ST-NDLS", "name": "S&T Signal Gang, New Delhi", "base": "NDLS", "skills": ["S&T signalling", "Electrical"], "eta": {"NDLS": 15, "AGC": 140, "JP": 220}},
    {"id": "MC-PWAY-AGC", "name": "P-Way Gang, Agra", "base": "AGC", "skills": ["P-Way"], "eta": {"AGC": 25}},
    {"id": "MC-DEL-AIR", "name": "Airside Ops Team, Delhi", "base": "DEL", "skills": ["Airside ops"], "eta": {"DEL": 10}},
    {"id": "MC-DEL-CNS", "name": "CNS Engineering, Delhi", "base": "DEL", "skills": ["CNS engineering"], "eta": {"DEL": 15}},
    {"id": "MC-DEL-ENG", "name": "Airport Engineering, Delhi", "base": "DEL", "skills": ["Airport engineering", "Electrical"], "eta": {"DEL": 12}},
    {"id": "MC-DEL-AME", "name": "Line Maintenance (B1 engineers), Delhi", "base": "DEL", "skills": ["B1 engine", "Borescope"], "eta": {"DEL": 20}},
]
PARTS = {
    "relay_QN1": {"AGC": 0, "NDLS": 6},
    "signal_cable_24c": {"AGC": 1, "NDLS": 3},
    "ips_module": {"AGC": 1, "NDLS": 2},
    "glued_joint": {"AGC": 2},
    "led_unit": {"AGC": 4},
    "ils_tx_card": {"DEL": 1},
    "hydraulic_seal_kit": {"DEL": 3},
    "drain_pump": {"DEL": 2},
    "egt_harness": {"DEL": 2},
    "hp_bleed_valve": {"BOM": 1},
}

# small library of past disruptions for "historical similarity" in confidence scoring
HISTORY = [
    {"id": "H-2025-07-DEL-TS", "kind": "weather", "station": "DEL", "duration": 95, "severity": 3,
     "outcomes": {"hold": 0.58, "consolidate": 0.84, "multimodal": 0.74}},
    {"id": "H-2025-06-BOM-RAIN", "kind": "weather", "station": "BOM", "duration": 180, "severity": 4,
     "outcomes": {"hold": 0.41, "consolidate": 0.79, "multimodal": 0.55}},
    {"id": "H-2024-12-DEL-FOG", "kind": "weather", "station": "DEL", "duration": 240, "severity": 4,
     "outcomes": {"hold": 0.37, "consolidate": 0.81, "multimodal": 0.83}},
    {"id": "H-2025-03-DEL-DUST", "kind": "weather", "station": "DEL", "duration": 60, "severity": 2,
     "outcomes": {"hold": 0.82, "consolidate": 0.64, "multimodal": 0.6}},
    {"id": "H-2025-08-AGC-TC", "kind": "asset", "station": "AGC", "duration": 55, "severity": 3,
     "outcomes": {"rail_hold": 0.79, "rail_divert": 0.61, "rail_manual": 0.83}},
    {"id": "H-2024-11-CNB-OHE", "kind": "asset", "station": "CNB", "duration": 190, "severity": 4,
     "outcomes": {"rail_hold": 0.35, "rail_divert": 0.8, "rail_manual": 0.52}},
    # runway flooding (air closure strategies) and aircraft on ground (engine) cases
    {"id": "H-2025-08-DEL-FLOOD", "kind": "asset", "station": "DEL", "duration": 80, "severity": 3,
     "outcomes": {"hold": 0.71, "consolidate": 0.74, "multimodal": 0.68}},
    {"id": "H-2024-07-BOM-FLOOD", "kind": "asset", "station": "BOM", "duration": 150, "severity": 4,
     "outcomes": {"hold": 0.46, "consolidate": 0.79, "multimodal": 0.52}},
    {"id": "H-2025-02-DEL-AOG", "kind": "asset", "station": "DEL", "duration": 150, "severity": 3,
     "outcomes": {"aog_hold": 0.44, "aog_swap": 0.86, "aog_cancel": 0.67}},
    {"id": "H-2024-10-BOM-AOG", "kind": "asset", "station": "BOM", "duration": 300, "severity": 4,
     "outcomes": {"aog_hold": 0.3, "aog_swap": 0.81, "aog_cancel": 0.73}},
]


def generate_world(seed: int = 42) -> dict:
    rng = random.Random(seed)
    stations = {}
    for code, (name, lat, lon) in AIRPORTS.items():
        stations[code] = {"id": code, "name": name, "kind": "airport", "lat": lat, "lon": lon, "hub": code in HUBS}
    for code, (name, lat, lon) in RAIL.items():
        stations[code] = {"id": code, "name": name, "kind": "rail", "lat": lat, "lon": lon, "hub": code == "NDLS"}
    ftrips, fcrew, vehicles = _gen_flights(rng)
    ttrips, tcrew = _gen_trains(rng)
    trips = {**ftrips, **ttrips}
    crew_sets = {**fcrew, **tcrew}
    passengers, bookings = _gen_bookings(rng, trips)
    _form_groups(passengers, bookings)
    assets = [
        {"id": a[0], "name": a[1], "kind": a[2], "station": a[3], "segment": a[4], "metric": a[5],
         "nominal": a[6], "unit": a[7], "noise": a[8], "health": round(rng.uniform(78, 97), 1),
         "last_maintenance_days": rng.randint(6, 140)}
        for a in ASSETS
    ]
    # engine health sensor on the Delhi aircraft with the most departures still ahead (the engine fault scenario)
    later = lambda v: sum(1 for lg in v["legs"] if trips[lg]["sched_dep"] >= 16 * 60 + 10)
    aog = max((v for v in vehicles.values() if v["base"] == "DEL" and v["type"] in ("A320", "A321")),
              key=lambda v: (later(v), v["id"]))
    assets.append({"id": "AC-ENG-DEL", "name": f"Engine 2 EGT margin, {aog['type']} {aog['id']}", "kind": "aircraft_engine",
                   "station": "DEL", "segment": None, "metric": "egt_margin", "nominal": 42.0, "unit": "°C", "noise": 0.6,
                   "health": round(rng.uniform(80, 92), 1), "last_maintenance_days": rng.randint(20, 90), "vehicle": aog["id"]})
    # reserve crews by base and type rating ("station/family"): A4 — a crew may only fly types it is rated on
    reserves = {"DEL/A320": 2, "BOM/A320": 1, "BLR/A320": 1, "DEL/ATR": 1}
    # standby aircraft with no rotation of their own (A5: an AOG swap needs one of the same family, as big or bigger)
    spares = {reg: {"id": reg, "type": vt, "base": base, "capacity": AIRCRAFT[vt]} for reg, vt, base in SPARES}
    return {
        "stations": stations, "trips": trips, "crew_sets": crew_sets, "vehicles": vehicles,
        "passengers": passengers, "bookings": bookings, "assets": assets, "reserves": reserves, "spares": spares,
        "maint_crews": [dict(m) for m in MAINT_CREWS], "parts": {k: dict(v) for k, v in PARTS.items()},
    }
