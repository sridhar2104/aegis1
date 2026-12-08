"""Infra Triage Agent — root-cause ranking, automated work orders, repair-window estimation.

Repair window = crew ETA + log-normal time-to-repair quantile (P50 / P90) for the
most likely fault + parts lead time if the part is not at the nearest depot.
The P50 becomes the planning duration for rail recovery; the P50–P90 spread
feeds the planner's confidence score.
"""
from __future__ import annotations

import json
import math
import time

from ..bus import bus
from ..data.seed import FAULT_LIBRARY
from ..db import get_db
from ..llm import llm
from ..util import hhmm, new_id

AGENT = "Infra Triage"
# rules fallback repair procedure + safety note per asset kind (used when Gemini is unavailable)
FALLBACK_STEPS = {
    "track_circuit": (["Impose line block / speed restriction; protect the section (G&SR)",
                       "Test track relay & feed voltages at location box",
                       "Megger test signalling cable; locate fault if leakage",
                       "Replace faulty relay/unit; seal & tag",
                       "Joint testing with SM; restore signals; cancel caution order"],
                      "Work only under line block with protection flagmen posted both sides."),
    "runway": (["Close RWY 10/28; NOTAM issued, ATC informed",
                "Deploy drain pumps at RWY 28 end; clear blocked storm drains",
                "Sweep standing water; inspect surface for FOD and damage",
                "Continuous friction measurement (CFME) along the runway",
                "Report RWY serviceable to ATC / OCC; cancel NOTAM"],
               "No vehicle on the runway without ATC clearance; lightning watch in force."),
    "aircraft_engine": (["Ground the aircraft; enter defect in tech log (AOG)",
                         "Download engine trend data (EGT, bleed temps) from the FDR / ACMS",
                         "Ops test HP bleed valve per AMM; replace if stuck",
                         "Borescope combustor if EGT spread persists",
                         "Engine ground run; certify release to service (B1)"],
                        "Engine run only on the run up pad with fire cover; tag out the bleed system while working."),
}
Z90 = 1.2816


def _rule_causes(asset: dict, readings: dict, hint: str | None) -> list[dict]:
    lib = FAULT_LIBRARY.get(asset["kind"], [])
    if not lib:
        return []
    series = readings.get("series") or []
    sudden = len(series) >= 4 and abs(series[-1] - series[-4]) > 0.6 * abs(asset["nominal"] or 1)
    weights = []
    for (fid, label, med, sig, skills, part) in lib:
        w = 1.0
        if fid == "relay_failure":
            w = 2.6 if not sudden else 1.2
        if fid == "cable_damage":
            w = 1.0 if not sudden else 2.4
        if fid == "power_supply":
            w = 0.7
        if fid == "drainage_blockage":
            w = 3.0  # friction falls steadily with heavy rain on the weather feed
        if fid == "bleed_valve":
            w = 2.2 if not sudden else 0.9  # gradual EGT erosion
        if fid == "fuel_nozzle":
            w = 1.2
        if fid == "egt_probe":
            w = 0.7 if not sudden else 2.5  # a sensor fault shows as a step, not a drift
        if hint and fid == hint:
            w *= 4.0
        weights.append(w)
    tot = sum(weights)
    out = []
    for (fid, label, med, sig, skills, part), w in zip(lib, weights):
        ev = {"relay_failure": "Gradual voltage decay over ~10 readings matches relay coil degradation",
              "cable_damage": "Step drop + earth-leakage signature; recent storm/excavation risk",
              "power_supply": "Feed voltage on adjacent circuits nominal — less likely",
              "rail_joint": "Intermittent shunting pattern possible after heavy rain",
              "lamp_failure": "Lamp current drop with circuit continuity intact",
              "ils_transmitter": "DDM drift beyond tolerance on monitor",
              "fod_debris": "Post-storm debris expected on runway surface",
              "hydraulic_leak": "Pressure decay under load",
              "drainage_blockage": "Friction falling steadily under 38 mm/h rain; drains at RWY 28 end slow to clear",
              "bleed_valve": "Gradual EGT margin erosion over ~10 readings with bleed duct temperature high",
              "fuel_nozzle": "EGT spread between combustor sectors; borescope needed to confirm",
              "egt_probe": "Would show as a step change; drift pattern makes it less likely"}.get(fid, "Pattern match vs. fault library")
        out.append({"fault": fid, "label": label, "probability": round(w / tot, 2), "evidence": ev,
                    "median_repair": med, "sigma": sig, "skills": skills, "part": part})
    out.sort(key=lambda x: -x["probability"])
    return out


def _repair_window(cause: dict, crew: dict | None, location: str, parts: dict) -> dict:
    eta = (crew or {}).get("eta", {}).get(location, 90) if crew else 120
    med, sig = cause["median_repair"], cause["sigma"]
    p50 = med
    p90 = math.exp(math.log(med) + Z90 * sig)
    part = cause.get("part")
    part_delay, part_src = 0, None
    if part:
        stock = parts.get(part, {})
        if stock.get(location, 0) > 0:
            part_src = location
        else:
            src = max(stock.items(), key=lambda kv: kv[1], default=(None, 0))
            if src[1] > 0:
                part_delay, part_src = 75, src[0]
            else:
                part_delay, part_src = 240, "central stores"
    return {"crew_eta": eta, "repair_p50": round(p50), "repair_p90": round(p90), "parts_delay": part_delay,
            "part_source": part_src, "p50": round(eta + p50 + part_delay * 0.6),
            "p90": round(eta + p90 + part_delay)}


def triage(twin, event: dict, hint_fault: str | None = None) -> dict | None:
    world = twin.world
    now = twin.sim_now()
    if event["kind"] == "status":
        bus.trace(AGENT, "Status-feed event: no weather or equipment fault behind the delays, so no work order is needed",
                  disruption_id=event["id"])
        return None
    if event.get("reason_key") == "weather":
        bus.trace(AGENT, "Fog / crosswind event: nothing on the airfield to repair, so no work order is needed",
                  disruption_id=event["id"])
        return None
    if event["kind"] == "weather":
        # post-storm airside inspection work order (runway / FOD) gates reopening
        asset = next(a for a in world["assets"] if a["id"] == f"RWY-{event['station']}-28") if any(
            a["id"] == f"RWY-{event['station']}-28" for a in world["assets"]) else None
        if not asset:
            return None
        causes = _rule_causes(asset, {}, None)
        crew = next((m for m in world["maint_crews"] if "Airside ops" in m["skills"] and m["base"] == event["station"]), None)
        win = _repair_window(causes[0], crew, event["station"], world["parts"])
        wo = _make_wo(twin, event, asset, causes, crew, win, priority="P2",
                      steps=["Stand by at RWY 10/28 holding points until cell passes",
                             "Runway sweep for FOD and debris (2 sweeper vehicles)",
                             "Friction test + lighting check (AGL)",
                             "Report RWY serviceable to ATC / OCC"],
                      start_at=event["start"] + event["est_duration"] - 15, source="rules")
        bus.trace(AGENT, f"Work order {wo['id']}: post-storm runway/FOD inspection scheduled {hhmm(wo['planned_start'])}, "
                         f"{win['repair_p50']} min (P90 {win['repair_p90']})", disruption_id=event["id"])
        return wo

    asset = next(a for a in world["assets"] if a["id"] == event["asset_id"])
    hint = hint_fault or twin.asset_modes[asset["id"]].get("fault_hint")
    causes = _rule_causes(asset, event.get("readings", {}), hint)

    prompt = (
        "You are a railway S&T / airport engineering / aircraft maintenance fault-triage expert. Rank root causes for this failure.\n"
        f"Asset: {json.dumps({k: asset[k] for k in ('id', 'name', 'kind', 'station', 'segment', 'metric', 'nominal', 'unit', 'last_maintenance_days')})}\n"
        f"Telemetry (last readings): {event.get('readings')}\n"
        f"Candidate fault library: {[{'fault': c['fault'], 'label': c['label']} for c in causes]}\n"
        + (f"Field report hint: {hint}\n" if hint else "")
        + "Return JSON {\"causes\": [{\"fault\": one of the library ids, \"probability\": 0-1, \"evidence\": short}], "
          "\"steps\": [4-6 short safe-work steps], \"safety\": \"one line\"}"
    )

    steps, safety = FALLBACK_STEPS.get(asset["kind"], FALLBACK_STEPS["track_circuit"])

    def fb():
        return {"causes": [{"fault": c["fault"], "probability": c["probability"], "evidence": c["evidence"]} for c in causes],
                "steps": list(steps), "safety": safety}

    def valid(d):
        return isinstance(d, dict) and isinstance(d.get("causes"), list) and d["causes"] and \
            all(c.get("fault") in {x["fault"] for x in causes} for c in d["causes"])

    data, source = llm.json(prompt, fb, validate=valid)
    by_id = {c["fault"]: c for c in causes}
    merged = []
    for c in data["causes"]:
        base = dict(by_id[c["fault"]])
        base["probability"] = round(float(c.get("probability", base["probability"])), 2)
        base["evidence"] = c.get("evidence") or base["evidence"]
        merged.append(base)
    if hint:  # field confirmation dominates
        for m in merged:
            m["probability"] = 0.9 if m["fault"] == hint else round(0.1 / max(1, len(merged) - 1), 2)
    merged.sort(key=lambda x: -x["probability"])
    top = merged[0]
    loc = asset["station"]
    crew = next((m for m in sorted(world["maint_crews"], key=lambda m: m["eta"].get(loc, 999))
                 if all(s in m["skills"] for s in top["skills"][:1])), None)
    win = _repair_window(top, crew, loc, world["parts"])
    critical = event.get("segment") or asset["kind"] in ("runway", "aircraft_engine")
    wo = _make_wo(twin, event, asset, merged, crew, win, priority="P1" if critical else "P2",
                  steps=data.get("steps") or fb()["steps"], start_at=now, source=source,
                  safety=data.get("safety") or fb()["safety"])
    bus.trace(AGENT, f"Root cause: {top['label']} ({int(top['probability'] * 100)}%). Work order {wo['id']} → "
                     f"{crew['name'] if crew else 'unassigned'} (ETA {win['crew_eta']} min). Repair window "
                     f"P50 {win['p50']} min / P90 {win['p90']} min"
                     + (f"; part {top['part']} from {win['part_source']} (+{win['parts_delay']} min)" if win['parts_delay'] else ""),
              source=source, disruption_id=event["id"])
    return wo


def _make_wo(twin, event, asset, causes, crew, win, priority, steps, start_at, source, safety=None) -> dict:
    existing = next((w for w in twin.work_orders.values() if w["disruption_id"] == event["id"]), None)
    wid = existing["id"] if existing else new_id("WO")
    wo = {
        "id": wid, "disruption_id": event["id"], "asset_id": asset["id"], "asset_name": asset["name"],
        "location": asset["station"], "segment": asset.get("segment"), "priority": priority,
        "status": existing["status"] if existing else "assigned", "fault": causes[0]["fault"],
        "fault_label": causes[0]["label"], "causes": causes, "skills": causes[0]["skills"],
        "part": causes[0].get("part"), "part_source": win["part_source"], "parts_delay": win["parts_delay"],
        "crew_id": crew["id"] if crew else None, "crew_name": crew["name"] if crew else None,
        "crew_eta": win["crew_eta"], "repair_p50": win["repair_p50"], "repair_p90": win["repair_p90"],
        "p50_min": win["p50"], "p90_min": win["p90"], "planned_start": start_at,
        "p50_at": start_at + win["p50"], "p90_at": start_at + win["p90"], "steps": steps, "safety": safety,
        "source": source, "created_ts": existing["created_ts"] if existing else time.time(), "revision": (existing or {}).get("revision", 0) + (1 if existing else 0),
    }
    twin.work_orders[wid] = wo
    try:
        get_db().upsert("work_orders", {"id": wid, "disruption_id": event["id"], "asset_id": asset["id"], "fault": wo["fault"],
                                        "priority": priority, "status": wo["status"], "p50_min": wo["p50_min"],
                                        "p90_min": wo["p90_min"], "crew_id": wo["crew_id"], "data": wo, "created_ts": wo["created_ts"]})
    except Exception:
        pass
    twin.log("agent:infra", "work_order_created" if not existing else "work_order_revised",
             {"id": wid, "fault": wo["fault"], "p50": wo["p50_min"], "p90": wo["p90_min"]}, event["id"])
    from ..bus import bus as _bus
    _bus.emit("work_order", wo)
    return wo
