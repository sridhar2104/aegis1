"""End-to-end test of the agent workflow (runs without FastAPI / LangGraph / Gemini installed).

    cd backend && python -m pytest -q   (or: python tests/test_pipeline.py)
"""
import os
import sys
import time

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_aegis.db")
os.environ.setdefault("LIVE_WEATHER", "0")
os.environ.setdefault("GEMINI_API_KEY", "")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import engine, graph as G  # noqa: E402
from app.agents import crowd, critic, passenger, replanner, sentinel  # noqa: E402
from app.sim import feeds  # noqa: E402
from app.twin import init_twin, twin  # noqa: E402


def _tick(n=10):
    sigs = []
    for _ in range(n):
        feeds.weather_tick(twin)
        feeds.asset_tick(twin)
        sigs += sentinel.detect(twin)
    return sigs


def _setup():
    init_twin(persist=True)
    return G.Orchestrator(force_mini=True)


def test_weather_flow():
    orch = _setup()
    assert not _tick(10), "no false positives on a calm network"
    feeds.inject(twin, "thunderstorm_del")
    sigs = _tick(1)
    assert sigs and sigs[0]["kind"] == "weather"
    did = orch.on_signal(sigs[0], sync=True)
    d = twin.disruptions[did]
    assert d["status"] == "awaiting_approval", d["status"]
    assert d["impact"]["flights_affected"] > 10
    assert len(d["pending_plans"]) == 3
    plans = [twin.plans[p] for p in d["pending_plans"]]
    assert sum(p["recommended"] for p in plans) == 1
    for p in plans:
        assert 0.3 <= p["confidence"]["score"] <= 0.97
        assert p["explanation"]
    # explainer
    ans, _ = critic.answer_question(twin, did, "Why not plan A?")
    assert "A" in ans
    # controller modifies: protect a flight + re-weight toward passengers
    protect = [plans[1]["cancelled"][0]] if plans[1]["cancelled"] else []
    orch.decide(did, {"action": "modify", "protect": protect, "weights": {"passengers": 0.6, "cost": 0.2}}, sync=True)
    d = twin.disruptions[did]
    assert d["status"] == "awaiting_approval"
    new = [twin.plans[p] for p in d["pending_plans"]]
    for p in new:
        assert not set(protect) & set(p["cancelled"]) or p["strategy"] == "hold"
    rec = d["recommended"]
    orch.decide(did, {"action": "approve", "plan_id": rec, "controller": "Test Controller"}, sync=True)
    d = twin.disruptions[did]
    assert d["status"] == "recovering"
    assert twin.kpi["notified"] > 500
    assert any(n["lang"] == "hi" for n in twin.notifications)
    # passenger self-service
    n = next(n for n in twin.notifications if n["category"] == "rebooked")
    v = passenger.view(twin, n["pnr"])
    assert v["state"] in ("same_day", "rail")
    opts = passenger.options(twin, n["pnr"])
    if opts:
        passenger.choose(twin, n["pnr"], {"action": "option", "index": 0})
        assert twin.locked
    r = passenger.assistant(twin, n["pnr"], "मेरी फ्लाइट कब है?", "hi")
    assert r["reply"]
    # dynamic re-plan: storm clears early
    replanner.apply_update(twin, type("O", (), {"replan": lambda self, *a, **k: orch.replan(*a, **k, sync=True)})(), "storm_clears_early")
    d = twin.disruptions[did]
    assert d["revision"] == 2 and d["status"] == "awaiting_approval"
    assert d["replan_diff"] is not None
    orch.decide(did, {"action": "approve", "plan_id": d["recommended"]}, sync=True)
    assert twin.disruptions[did]["status"] == "recovering"
    z = crowd.zones(twin)
    assert any(x["station"] == "DEL" for x in z)
    print("weather flow OK:", twin.kpis())


def test_rail_flow():
    orch = _setup()
    _tick(10)
    feeds.inject(twin, "signal_failure_agc")
    twin.asset_modes["TC-NDLS-AGC-14"]["since"] = time.time() - 30  # fast-forward degradation
    sigs = [s for s in _tick(4) if s["kind"] == "asset"]
    assert sigs, "asset anomaly detected"
    did = orch.on_signal(sigs[0], sync=True)
    d = twin.disruptions[did]
    assert d["status"] == "awaiting_approval", d["status"]
    wo = twin.work_orders[d["work_order"]]
    assert wo["p90_min"] >= wo["p50_min"] > 0
    assert d["est_duration"] == wo["p50_min"]
    plans = [twin.plans[p] for p in d["pending_plans"]]
    assert {p["strategy"] for p in plans} == {"rail_hold", "rail_divert", "rail_manual"}
    orch.decide(did, {"action": "approve", "plan_id": d["recommended"]}, sync=True)
    # field report: cable damage → re-triage + re-plan
    replanner.apply_update(twin, type("O", (), {"replan": lambda self, *a, **k: orch.replan(*a, **k, sync=True)})(), "repair_extended")
    d = twin.disruptions[did]
    assert twin.work_orders[d["work_order"]]["fault"] == "cable_damage"
    assert d["status"] == "awaiting_approval" and d["revision"] == 2
    orch.decide(did, {"action": "reject", "reason": "test"}, sync=True)
    assert twin.disruptions[did]["status"] == "recovering"  # previous plan remains active
    print("rail flow OK:", twin.work_orders[d["work_order"]]["fault_label"], wo["p50_min"], "→", d["est_duration"])


def _inject_asset(orch, scenario, asset_id, ff=30):
    _tick(10)
    feeds.inject(twin, scenario)
    twin.asset_modes[asset_id]["since"] = time.time() - ff  # fast-forward degradation
    sigs = [s for s in _tick(4) if s["kind"] == "asset" and s["asset"]["id"] == asset_id]
    assert sigs, f"{asset_id} anomaly detected"
    assert not [s for s in _tick(1) if s["kind"] == "weather"], "heavy rain alone must not raise a storm"
    did = orch.on_signal(sigs[0], sync=True)
    d = twin.disruptions[did]
    assert d["status"] == "awaiting_approval", d["status"]
    return did, d


def test_runway_flood_flow():
    """spec 0001 AC-1, AC-3, AC-4, AC-5: runway flooding closes Delhi like a storm, with a drainage work order."""
    orch = _setup()
    did, d = _inject_asset(orch, "runway_flood_del", "RWY-DEL-28")
    assert d["profile"] == "air_closure" and d["station"] == "DEL" and "flooding" in d["title"].lower()
    plans = [twin.plans[p] for p in d["pending_plans"]]
    assert {p["strategy"] for p in plans} == {"hold", "consolidate", "multimodal"}
    assert d["impact"]["flights_affected"] > 0 and all(p["confidence"]["score"] > 0 for p in plans)
    wo = twin.work_orders[d["work_order"]]
    assert wo["fault"] == "drainage_blockage" and wo["priority"] == "P1" and wo["p90_min"] >= wo["p50_min"] > 0
    assert d["est_duration"] == wo["p50_min"]
    orch.decide(did, {"action": "approve", "plan_id": d["recommended"]}, sync=True)
    msgs = [n for n in twin.notifications if n["disruption_id"] == did]
    en = [n for n in msgs if n["lang"] == "en"]
    assert msgs and en and "runway flooding" in en[0]["content"]
    out = replanner.work_order_resolved(twin, type("O", (), {"replan": lambda self, *a, **k: orch.replan(*a, **k, sync=True)})(), wo["id"])
    assert out.get("replanned") or twin.disruptions[did]["status"] == "resolved"


def test_engine_fault_flow():
    """spec 0001 AC-2, AC-3, AC-4, AC-5: an engine alert grounds one aircraft; AOG strategies differ materially."""
    orch = _setup()
    asset = next(a for a in twin.world["assets"] if a["id"] == "AC-ENG-DEL")
    veh = asset["vehicle"]
    did, d = _inject_asset(orch, "engine_fault_del", "AC-ENG-DEL", ff=8)  # gradual drift, as in real time
    assert d["profile"] == "aircraft_grounded" and d["vehicle"] == veh and veh in d["title"]
    plans = {twin.plans[p]["strategy"]: twin.plans[p] for p in d["pending_plans"]}
    assert set(plans) == {"aog_hold", "aog_swap", "aog_cancel"}
    hold, swap, cancel = plans["aog_hold"], plans["aog_swap"], plans["aog_cancel"]
    # every directly hit trip belongs to the grounded aircraft
    assert d["impact"]["affected_trips"] and all(
        twin.world["trips"][r["id"]]["vehicle"] == veh for r in d["impact"]["affected_trips"] if r.get("wave") == 0)
    assert swap["cost_breakdown"].get("Spare aircraft activation", 0) > 0
    assert swap["kpis"]["pax_delay_minutes"] < hold["kpis"]["pax_delay_minutes"], "a spare aircraft must cut delay"
    assert cancel["cancelled"] and all(twin.world["trips"][t]["vehicle"] == veh for t in cancel["cancelled"])
    assert cancel["cost_breakdown"].get("Technical (AOG) cancellation compensation", 0) > 0
    wo = twin.work_orders[d["work_order"]]
    assert wo["fault"] == "bleed_valve" and wo["crew_name"].startswith("Line Maintenance") and wo["parts_delay"] > 0
    assert d["recommended"] == swap["id"], "spare swap removes all delay at similar cost"
    # controller overrides to Hold: delayed passengers are told the cause in their language
    orch.decide(did, {"action": "approve", "plan_id": hold["id"], "reason": "Controller override"}, sync=True)
    en = [n for n in twin.notifications if n["disruption_id"] == did and n["lang"] == "en"]
    assert en and "technical fault" in en[0]["content"]
    print("AOG OK:", veh, {k: (p["kpis"]["direct_cost"], p["kpis"]["pax_delay_minutes"]) for k, p in plans.items()},
          "WO", wo["fault_label"], wo["p50_min"], wo["p90_min"])


def _status_ticks(n):
    sigs = []
    for _ in range(n):
        feeds.weather_tick(twin)
        feeds.asset_tick(twin)
        feeds.status_tick(twin)
        sigs += sentinel.detect(twin)
    return sigs


def test_status_feed_no_false_alarms():
    """Normal day: everyday status-feed noise (a few minutes) never raises a status event."""
    _setup()
    assert not [s for s in _status_ticks(30) if s["kind"] == "status"]


def test_flight_status_feed_flow():
    """Detection from the FLIGHT STATUS feed: Delhi departures report unexplained delays → air plans + messages."""
    orch = _setup()
    feeds.inject(twin, "departures_late_del")
    twin.status_override["status:flight:DEL"]["since"] = time.time() - 30  # fast-forward the build-up
    sigs = [s for s in _status_ticks(2) if s["kind"] == "status"]
    assert sigs and sigs[0]["mode"] == "flight" and sigs[0]["where"] == "DEL" and len(sigs[0]["late"]) >= 3
    did = orch.on_signal(sigs[0], sync=True)
    d = twin.disruptions[did]
    assert d["status"] == "awaiting_approval" and d["kind"] == "status" and d["profile"] == "air_closure"
    assert "flight status feed" in d["title"] and not d.get("work_order"), "no physical fault → no work order"
    plans = [twin.plans[p] for p in d["pending_plans"]]
    assert {p["strategy"] for p in plans} == {"hold", "consolidate", "multimodal"}
    assert d["impact"]["flights_affected"] > 0
    orch.decide(did, {"action": "approve", "plan_id": d["recommended"]}, sync=True)
    en = [n for n in twin.notifications if n["disruption_id"] == did and n["lang"] == "en"]
    assert en and "congestion at Delhi" in en[0]["content"]


def test_train_status_feed_flow():
    """Detection from the TRAIN STATUS feed: trains on Delhi–Kanpur report running late → rail plans."""
    orch = _setup()
    key = [k for k in feeds.SCENARIOS["trains_late_ndls_cnb"]["key"].split()][0]
    feeds.inject(twin, "trains_late_ndls_cnb")
    twin.status_override[key]["since"] = time.time() - 30
    sigs = [s for s in _status_ticks(2) if s["kind"] == "status"]
    assert sigs and sigs[0]["mode"] == "train" and len(sigs[0]["late"]) >= 2
    did = orch.on_signal(sigs[0], sync=True)
    d = twin.disruptions[did]
    assert d["status"] == "awaiting_approval" and d["profile"] == "rail_block" and d["segment"] == ["NDLS", "CNB"]
    assert {twin.plans[p]["strategy"] for p in d["pending_plans"]} == {"rail_hold", "rail_divert", "rail_manual"}
    assert d["impact"]["trains_affected"] > 0
    # once handled, the same status pattern does not raise a duplicate event
    assert not [s for s in _status_ticks(2) if s["kind"] == "status" and s["key"] == key]


if __name__ == "__main__":
    t = time.time()
    test_weather_flow()
    test_rail_flow()
    print(f"all tests passed in {time.time() - t:.1f}s")


def test_reset_keeps_live_weather():
    """Regression: Reset used to wipe the live (Open Meteo) weather for up to 10 minutes."""
    init_twin(persist=False)
    live = {"BOM": {"temp_c": 27.0, "wind_kt": 5.0, "gust_kt": 9.0, "visibility_m": 9000, "weather_code": 1, "precip_mm": 0.0}}
    twin.weather_live, twin.weather_source = live, "open-meteo (live)"
    try:
        init_twin(persist=False)  # what POST /api/reset does
        assert twin.weather_source == "open-meteo (live)"
        feeds.weather_tick(twin)
        assert twin.weather["BOM"]["source"] == "live" and twin.weather["BOM"]["temp_c"] == 27.0
    finally:  # don't leak the fake one station "live" weather into later tests
        twin.weather_live, twin.weather_source = None, "simulated baseline"


def test_pets_are_on_the_priority_list():
    """Travellers with a pet are prioritised: after special assistance, ahead of loyalty status alone."""
    def score(*needs, tier="none"):
        return engine.priority_score({"needs": list(needs), "tier": tier}, {"cls": "Y", "legs": ["X"]})
    assert score("medical") > score("pet_in_hold") > score("pet_in_cabin") > score(tier="platinum") > score()
    orch = _setup()
    feeds.inject(twin, "thunderstorm_del")
    sigs = [s for s in _tick(2) if s["kind"] == "weather"]
    im = twin.disruptions[orch.on_signal(sigs[0], sync=True)]["impact"]
    listed = [p for p in im["priority_pax"] if any(x.startswith("pet_") for x in p["needs"])]
    assert im["pet_count"] == len(listed) > 0
    scores = [p["score"] for p in im["priority_pax"]]
    assert scores == sorted(scores, reverse=True)


def test_options_never_offer_current_flight():
    """Regression: a merely delayed passenger (no rebooking overlay) was offered the flight they are already on."""
    orch = _setup()
    feeds.inject(twin, "thunderstorm_del")
    sigs = [s for s in _tick(2) if s["kind"] == "weather"]
    did = orch.on_signal(sigs[0], sync=True)
    orch.decide(did, {"action": "approve", "plan_id": twin.disruptions[did]["pending_plans"][0]}, sync=True)
    delayed = [n for n in twin.notifications if n["category"] == "delayed"][:150]
    assert delayed
    for n in delayed:
        bid = twin.pnr_idx[n["pnr"]]
        a = twin.effective_booking(bid)
        current = set(a["legs"] if a else twin.world["bookings"][bid]["legs"])
        for o in passenger.options(twin, n["pnr"]):
            assert not set(o["legs"]) & current, f"{n['pnr']} offered its own trip {o['legs']}"
