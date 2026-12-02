"""Re-planner — reacts to new information (nowcast updates, field reports, repair completion)
and triggers a new plan revision with a 'what changed' diff for the controller."""
from __future__ import annotations

import time

from ..bus import bus
from ..sim.feeds import UPDATES


def _find(twin, kind: str, station: str | None = None, asset: str | None = None):
    for d in sorted(twin.disruptions.values(), key=lambda x: -(x.get("detected_ts") or 0)):
        if d.get("kind") != kind or d.get("status") in ("rejected", "resolved", "detecting"):
            continue
        if station and d.get("station") != station:
            continue
        if asset and d.get("asset_id") != asset:
            continue
        return d
    return None


def apply_update(twin, orch, name: str) -> dict:
    u = UPDATES[name]
    if name in ("storm_clears_early", "storm_extends"):
        d = _find(twin, "weather", station=u["station"])
        if not d:
            raise ValueError("No active weather disruption at DEL — inject the thunderstorm first")
        old = d["est_duration"]
        new = u["duration"]
        if name == "storm_clears_early":
            twin.weather_override[u["station"]] = {"wind_kt": 16.0, "gust_kt": 24.0, "visibility_m": 3500, "weather_code": 61, "precip_mm": 2.0}
        else:
            twin.weather_override[u["station"]].update({"gust_kt": 55.0, "weather_code": 99})
        twin.log("feed:weather", "nowcast_update", {"update": name, "old_duration": old, "new_duration": new}, d["id"])
        bus.trace("Sentinel", f"{u['title']} — closure {old} → {new} min", disruption_id=d["id"])
        orch.replan(d["id"], {"est_duration": new, "p90_duration": round(new * 1.15)}, u["title"])
        return {"disruption_id": d["id"], "old_duration": old, "new_duration": new}
    if name == "repair_extended":
        d = _find(twin, "asset", asset=u["asset"])
        if not d:
            raise ValueError("No active asset disruption on NDLS–AGC — inject the signal failure first")
        twin.asset_modes[u["asset"]]["fault_hint"] = u["fault"]
        bus.trace("Infra Triage", f"{u['title']} — re-triaging with field evidence", disruption_id=d["id"])
        orch.replan(d["id"], {}, u["title"], hint_fault=u["fault"], skip_triage=False)
        return {"disruption_id": d["id"], "fault": u["fault"]}
    raise KeyError(name)


def work_order_resolved(twin, orch, wo_id: str) -> dict:
    wo = twin.work_orders[wo_id]
    wo["status"] = "resolved"
    wo["resolved_at"] = twin.sim_now()
    twin.asset_modes[wo["asset_id"]] = {"mode": "repaired", "since": time.time(), "fault": None}
    d = twin.disruptions.get(wo["disruption_id"])
    out = {"work_order": wo_id}
    bus.emit("work_order", wo)
    twin.log("field:maintenance", "work_order_resolved", {"id": wo_id, "at": wo["resolved_at"]}, wo["disruption_id"])
    if d and d["kind"] == "asset" and d.get("status") in ("recovering", "awaiting_approval"):
        actual = max(5, round(wo["resolved_at"] - d["start"]))
        if actual < d["est_duration"] - 5:
            orch.replan(d["id"], {"est_duration": actual, "p90_duration": actual},
                        f"Work order {wo_id} closed — section restored after {actual} min (planned {d['est_duration']})")
            out["replanned"] = True
        else:
            d["status"] = "resolved"
            bus.emit("disruption", twin.disruption_summary(d))
    elif d and d["kind"] == "weather":
        bus.trace("Infra Triage", f"{wo_id} closed: runway inspected and serviceable", disruption_id=d["id"])
    return out
