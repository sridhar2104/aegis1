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


REOPEN_EXTEND_MIN = (15, 60)  # how far a closure is pushed back when the runway isn't certified yet (min, max)


def gate_reopening(twin, orch) -> None:
    """A1: a closed airport reopens only when its runway work order is resolved (inspected, swept, friction tested),
    never just because the planned closure time ran out. Called on every feed tick."""
    now = twin.sim_now()
    for d in list(twin.disruptions.values()):
        if d.get("profile") != "air_closure" or d.get("status") != "recovering":
            continue
        wo = twin.work_orders.get(d.get("work_order") or "")
        if not wo or wo["status"] == "resolved" or now < d["start"] + d["est_duration"] - 5:
            continue
        lo, hi = REOPEN_EXTEND_MIN
        extra = round(max(lo, min(hi, (wo.get("p50_at") or now) - now)))
        new = round(now - d["start"] + extra)
        twin.log("guardrail", "reopening_blocked", {"work_order": wo["id"], "old_duration": d["est_duration"],
                                                    "new_duration": new}, d["id"])
        bus.trace("Guardrail", f"{d.get('station')} is due to reopen but work order {wo['id']} ({wo.get('fault_label')}) "
                               f"is still {wo['status'].replace('_', ' ')}: runway not certified serviceable", disruption_id=d["id"],
                  level="warn")
        orch.replan(d["id"], {"est_duration": new, "p90_duration": new + 15},
                    f"Runway not certified serviceable (work order {wo['id']} open) — closure extended {extra} min")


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
