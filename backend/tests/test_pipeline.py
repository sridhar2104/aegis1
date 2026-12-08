"""End-to-end test of the agent workflow (runs without FastAPI / LangGraph / Gemini installed).

    cd backend && python -m pytest -q   (or: python tests/test_pipeline.py)
"""
import os
import sys
import time

import pytest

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
    # A10: manual line-clear working is approved only with the written authority's number
    manual = next(p for p in plans if p["strategy"] == "rail_manual")
    with pytest.raises(ValueError, match="authority"):
        orch.decide(did, {"action": "approve", "plan_id": manual["id"]}, sync=True)
    orch.decide(did, {"action": "approve", "plan_id": d["recommended"], "authority_ref": "T369-NDLS-0412"}, sync=True)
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


def _pet_counts():
    """Pets on board per (trip, kind) in the live state, with each trip's limit."""
    left = engine.pet_space(twin.world, lambda bid: (twin.effective_booking(bid) or twin.world["bookings"][bid])["legs"])
    return {(tid, k): n for tid, kinds in left.items() for k, n in kinds.items()}


def test_pet_safe_rebooking():
    """Pets are only rebooked or offered onto trips with a free pet place, never onto a partner airline."""
    orch = _setup()
    assert min(_pet_counts().values()) >= 0, "the seeded day respects the limits"
    feeds.inject(twin, "thunderstorm_del")
    sigs = [s for s in _tick(2) if s["kind"] == "weather"]
    did = orch.on_signal(sigs[0], sync=True)
    d = twin.disruptions[did]
    kinds = dict(engine.pet_bookings(twin.world))
    for pid in d["pending_plans"]:
        plan = twin.plans[pid]
        pets = [a for a in plan["assignments"] if a["booking"] in kinds]
        assert plan["kpis"]["pets_rebooked"] == len(pets)
        assert all(a["kind"] != "interline" for a in pets)
    best = max(d["pending_plans"], key=lambda pid: twin.plans[pid]["kpis"]["pets_rebooked"])
    assert twin.plans[best]["kpis"]["pets_rebooked"] > 0
    orch.decide(did, {"action": "approve", "plan_id": best}, sync=True)
    assert min(_pet_counts().values()) >= 0, "no trip carries more pets than it has places"
    # the message says so, and self-service offers only trips with a place left
    moved = {a["booking"] for a in twin.plans[best]["assignments"]} & set(kinds)
    pnrs = {twin.world["bookings"][b]["pnr"] for b in moved}
    assert all("Your pet's place is confirmed" in n["content_i18n"]["en"] for n in twin.notifications if n["pnr"] in pnrs)
    offered = 0
    for bid, kind in kinds.items():
        for o in passenger.options(twin, twin.world["bookings"][bid]["pnr"]):
            left = _pet_counts() if not offered else left
            offered += 1
            assert all(left[lg, kind] > 0 for lg in o["legs"])
    assert offered


def test_assistant_pet_and_hotel_answers():
    _setup()
    by_kind = {k: twin.world["bookings"][b]["pnr"] for b, k in engine.pet_bookings(twin.world)}
    petless = next(b["pnr"] for b in twin.world["bookings"].values() if not twin.world["passengers"][b["pax_id"]]["needs"])
    for lang, q in {"en": "Can my pet travel with me?", "hi": "क्या मेरा पालतू साथ जा सकता है?", "ta": "என் செல்லப்பிராணி வரலாமா?",
                    "te": "నా పెంపుడు జంతువు రావచ్చా?", "bn": "আমার পোষা প্রাণী যেতে পারবে?", "mr": "माझा पाळीव प्राणी येऊ शकतो का?"}.items():
        for key, pnr in [*by_kind.items(), ("pet_none", petless)]:
            r = passenger.assistant(twin, pnr, q, lang)
            assert r["intent"] == "pet" and r["reply"] == passenger.REPLIES[lang][key], (lang, key)
    assert passenger.assistant(twin, petless, "Is my dog confirmed?", "en")["intent"] == "pet"  # must not accept a plan
    assert passenger.assistant(twin, petless, "what is my location", "en")["intent"] != "pet"
    for lang in passenger.REPLIES:  # every language has every template
        assert passenger.REPLIES[lang].keys() == passenger.REPLIES["en"].keys()
    r = passenger.assistant(twin, petless, "Do I get a hotel?", "en")["reply"]
    assert r.startswith("Your trip is on time. A hotel is covered only if")


def _storm(orch):
    feeds.inject(twin, "thunderstorm_del")
    sigs = [s for s in _tick(2) if s["kind"] == "weather"]
    return orch.on_signal(sigs[0], sync=True)


def test_families_stay_together():
    orch = _setup()
    book, pax = twin.world["bookings"], twin.world["passengers"]
    assert twin.groups
    for bids in twin.groups.values():
        assert 2 <= len(bids) <= 4 and len({tuple(book[b]["legs"]) for b in bids}) == 1
        assert len({pax[book[b]["pax_id"]]["name"].split()[-1] for b in bids}) == 1
        assert not any("unaccompanied_minor" in pax[book[b]["pax_id"]]["needs"] for b in bids)
    did = _storm(orch)
    best = max(twin.disruptions[did]["pending_plans"], key=lambda p: twin.plans[p]["kpis"]["groups_rebooked"])
    k = twin.plans[best]["kpis"]
    assert k["groups_rebooked"] == k["groups_together"] > 0
    orch.decide(did, {"action": "approve", "plan_id": best}, sync=True)
    load = twin.effective_load()
    assert all(load[t["id"]] <= t["capacity"] for t in twin.world["trips"].values()), "no trip is overbooked"
    # one person rebooks the whole family; a refund only ever covers the person who asked
    moved = {a["booking"] for a in twin.plans[best]["assignments"]}
    bids = next(g for g in twin.groups.values() if g[0] in moved and passenger.options(twin, book[g[0]]["pnr"]))
    pnr = book[bids[0]]["pnr"]
    assert passenger.view(twin, pnr)["party_size"] == len(bids) == len(passenger.view(twin, pnr)["companions"]) + 1
    o = passenger.options(twin, pnr)[0]
    passenger.choose(twin, pnr, {"action": "option", "index": o["index"], "scope": "group"})
    assert all(twin.locked[b]["new_legs"] == (o["legs"] or o["numbers"]) for b in bids)
    other = next(g for g in twin.groups.values() if g[0] in moved and g[0] not in twin.locked)
    passenger.choose(twin, book[other[0]]["pnr"], {"action": "refund", "scope": "group"})
    assert other[0] in twin.locked and other[1] not in twin.locked


def test_self_declared_needs():
    orch = _setup()
    did = _storm(orch)
    d = twin.disruptions[did]
    book, pax = twin.world["bookings"], twin.world["passengers"]
    bid = next(b for b in twin.impact_issues[did] if engine.priority_score(pax[book[b]["pax_id"]], book[b]) == 0)
    pnr, before = book[bid]["pnr"], d["impact"]["priority_count"]
    v = passenger.declare_need(twin, pnr, "medical", True)
    assert v["priority_score"] == 100 and v["declared"] == ["medical"]
    row = next(r for r in d["impact"]["priority_pax"] if r["pnr"] == pnr)
    assert d["impact"]["priority_count"] == before + 1 and row["why"] == [("Medical", 100)] and row["declared"] == ["medical"]
    assert passenger.declare_need(twin, pnr, "medical", False)["priority_score"] == 0
    assert d["impact"]["priority_count"] == before
    for r in d["impact"]["priority_pax"]:
        assert r["score"] == sum(x for _, x in r["why"])
    # needs from the booking can't be removed here, minors can't be self-declared, and a full trip takes no more pets
    booked = next(b for b, k in engine.pet_bookings(twin.world))
    for need, on, who in [(engine.pet_kind(pax[book[booked]["pax_id"]]), False, booked), ("unaccompanied_minor", True, bid)]:
        try:
            passenger.declare_need(twin, book[who]["pnr"], need, on)
            raise AssertionError("should be refused")
        except ValueError:
            pass
    added = 0
    trip = next(t for t in twin.world["trips"].values() if t["vtype"] == "A320")
    for b in twin.booking_idx[trip["id"]]:
        if not engine.pet_kind(pax[book[b]["pax_id"]]):
            try:
                passenger.declare_need(twin, book[b]["pnr"], "pet_in_cabin", True)
                added += 1
            except passenger.Refused as e:
                assert e.code == "no_pet_place"
                break
    else:
        raise AssertionError("the pet limit was never reached")
    assert added <= 3 and min(_pet_counts().values()) >= 0


def test_help_desk():
    _setup()
    from app.agents import helpdesk
    pnr = next(iter(twin.pnr_idx))
    h = helpdesk.start(twin, pnr, "ta", [{"who": "me", "text": "hi"}, {"who": "bot", "text": "hello"}, "junk"])
    assert [m["who"] for m in h["messages"]] == ["traveller", "assistant"]
    assert helpdesk.start(twin, pnr, "ta", [])["id"] == h["id"], "one open chat per traveller"
    helpdesk.traveller_message(twin, pnr, "x" * 900)
    q = helpdesk.queue(twin)
    assert helpdesk.counts(twin) == {"open": 1, "waiting": 1}
    assert q[0]["waiting"] and len(q[0]["messages"][-1]["text"]) == helpdesk.MAX_TEXT
    helpdesk.reply(twin, h["id"], "On my way", "Asha", "human:Asha")
    assert not helpdesk.queue(twin)[0]["waiting"] and passenger.view(twin, pnr)["handoff"]["messages"][-1]["by"] == "Asha"
    helpdesk.close(twin, h["id"], "staff", "human:Asha")
    assert helpdesk.counts(twin) == {"open": 0, "waiting": 0}
    try:
        helpdesk.traveller_message(twin, pnr, "hello?")
        raise AssertionError("closed chats take no messages")
    except ValueError:
        pass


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


# ----------------------------------------------------------------------------- guardrails S2 S3 A8 A1

def _storm_open(orch):
    feeds.inject(twin, "thunderstorm_del")
    did = orch.on_signal(_tick(1)[0], sync=True)
    return did, twin.disruptions[did]


def _sync(orch):
    return type("O", (), {"replan": lambda self, *a, **k: orch.replan(*a, **k, sync=True)})()


def test_guardrail_blocks_stale_and_broken_plans():
    import copy

    from app import guardrails

    orch = _setup()
    did, d = _storm_open(orch)
    rec = twin.plans[d["recommended"]]
    assert guardrails.plan_problems(twin, rec) == [], "a fresh engine plan passes every check"

    # S3: the clock moves past the rebooked departures → approval refused
    twin.sim_base += 24 * 60
    try:
        assert any("Out of date" in p for p in guardrails.plan_problems(twin, rec))
        try:
            orch.decide(did, {"action": "approve", "plan_id": rec["id"]}, sync=True)
            raise AssertionError("stale plan was approved")
        except ValueError as e:
            assert "can't run" in str(e)
        assert twin.disruptions[did]["status"] == "awaiting_approval"
    finally:
        twin.sim_base -= 24 * 60

    # S2: someone left on a cancelled trip
    a = next(x for x in rec["assignments"] if x["kind"] == "same_day")
    broken = copy.deepcopy(rec)
    broken["cancelled"] = sorted(set(broken["cancelled"]) | set(a["new_legs"]))
    assert any("cancelled trip" in p for p in guardrails.plan_problems(twin, broken))

    # S2: a trip over its seats
    t = twin.world["trips"][a["new_legs"][0]]
    cap, t["capacity"] = t["capacity"], 1
    try:
        assert any("Over capacity" in p for p in guardrails.plan_problems(twin, rec))
    finally:
        t["capacity"] = cap

    # S2: a crew over its duty limit
    cs = next(c for c in twin.world["crew_sets"].values() if c["kind"] == "flight"
              and any(lg not in rec["cancelled"] for lg in c["legs"]) and c["id"] not in rec["reserve_from"])
    lim, cs["fdp_limit"] = cs["fdp_limit"], 1
    try:
        assert any("duty limit" in p for p in guardrails.plan_problems(twin, rec))
    finally:
        cs["fdp_limit"] = lim


def test_care_rules_for_vulnerable_travellers():
    """A8: unaccompanied minors direct only, never by partner airline or rail, home by 22:00 (else a morning flight
    with an escort); wheelchair / medical travellers get at least 90 min to connect."""
    orch = _setup()
    did, d = _storm_open(orch)
    pax, bookings, trips = twin.world["passengers"], twin.world["bookings"], twin.world["trips"]
    minors = care = 0
    for pid in d["pending_plans"]:
        for a in twin.plans[pid]["assignments"]:
            needs = pax[bookings[a["booking"]]["pax_id"]]["needs"]
            if "unaccompanied_minor" in needs:
                minors += 1
                assert a["kind"] in ("same_day", "next_day") and a.get("escort")
                assert a["kind"] == "next_day" or (len(a["new_legs"]) == 1 and a["new_arr"] <= engine.UM_LATEST_ARR)
            if {"wheelchair", "medical"} & set(needs):
                care += 1
                assert a["kind"] != "interline"
                if a["kind"] == "same_day" and len(a["new_legs"]) == 2:
                    est = twin.plans[pid]["est"]
                    arr1 = est.get(a["new_legs"][0], {}).get("arr", trips[a["new_legs"][0]]["sched_arr"])
                    dep2 = est.get(a["new_legs"][1], {}).get("dep", trips[a["new_legs"][1]]["sched_dep"])
                    assert dep2 - arr1 >= engine.CARE_MCT
    assert minors and care, "the storm should affect some minors and assisted travellers"


def test_runway_reopens_only_after_inspection():
    """A1: when the closure time runs out but the runway work order is still open, the closure is extended."""
    orch = _setup()
    did, d = _storm_open(orch)
    orch.decide(did, {"action": "approve", "plan_id": d["recommended"]}, sync=True)
    wo = twin.work_orders[d["work_order"]]
    assert wo["status"] != "resolved"
    old = d["est_duration"]
    twin.sim_base += d["start"] + old - twin.sim_now() + 1   # the planned reopening time has come
    replanner.gate_reopening(twin, _sync(orch))
    d = twin.disruptions[did]
    assert d["revision"] == 2 and d["est_duration"] > old and d["status"] == "awaiting_approval"
    assert any(a["action"] == "reopening_blocked" for a in twin.audit)
    # once the runway is certified, reaching the new reopening time changes nothing
    orch.decide(did, {"action": "approve", "plan_id": d["recommended"]}, sync=True)
    wo["status"] = "resolved"
    twin.sim_base += d["start"] + d["est_duration"] - twin.sim_now() + 1
    replanner.gate_reopening(twin, _sync(orch))
    assert twin.disruptions[did]["revision"] == 2


# ----------------------------------------------------------------------------- aviation rules (rules.py)

def test_fdtl_landings_and_night_limits():
    """A3: FDP depends on landings; a duty that runs into 02:00-06:00 allows 10 h and 2 landings. A10: loco pilot 11 h."""
    from app import rules

    init_twin(persist=True)
    w = twin.world
    c = engine.Constraints()
    est = engine.propagate(w, c)
    base = {b["crew_set"] for b in engine.crew_check(w, est, c)}
    cs = next(x for x in w["crew_sets"].values() if x["kind"] == "flight" and len(x["legs"]) >= 3 and x["id"] not in base)
    # push the last leg's arrival to 02:30 the next morning: third landing inside the WOCL → illegal
    late = {k: dict(v) for k, v in est.items()}
    late[cs["legs"][-1]]["arr"] = 26 * 60 + 30
    hit = next(b for b in engine.crew_check(w, late, c) if b["crew_set"] == cs["id"])
    assert "landings" in hit["rule"] or "WOCL" in hit["rule"]
    assert rules.max_fdp(6) < rules.max_fdp(2) and rules.max_fdp(7) == 0
    lp = next(x for x in w["crew_sets"].values() if x["kind"] == "train")
    assert lp["fdp_limit"] == rules.LOCO_PILOT_MAX_DUTY == 660


def test_airborne_flight_holds_or_diverts():
    """A2: a flight already in the air can't wait on the ground: it holds (fuel permitting) or diverts."""
    init_twin(persist=True)
    w = twin.world
    t = next(x for x in w["trips"].values() if x["mode"] == "flight" and x["dest"] == "DEL" and not x.get("prev"))
    now = t["sched_dep"] + 10
    long_ = engine.Constraints(now=now, closures={"DEL": (t["sched_arr"] - 5, t["sched_arr"] + 120)})
    e = engine.propagate(w, long_)[t["id"]]
    assert e["status"] == "diverted" and e["divert_to"] != "DEL" and e["dep"] == t["sched_dep"]
    assert e["arr"] >= t["sched_arr"] + 120
    short = engine.Constraints(now=now, closures={"DEL": (t["sched_arr"] - 5, t["sched_arr"] + 20)})
    e = engine.propagate(w, short)[t["id"]]
    assert e["status"] != "diverted" and e["dep"] == t["sched_dep"] and e["arr"] >= t["sched_arr"] + 20
    # not yet departed: ground-hold at the origin as before
    e = engine.propagate(w, engine.Constraints(now=t["sched_dep"] - 30, closures=long_.closures))[t["id"]]
    assert e["status"] != "diverted" and e["dep"] > t["sched_dep"]


def test_passenger_rights_tables():
    """A9: DGCA-style compensation by block time; meal thresholds by block time."""
    from app import rules

    assert [rules.cancel_compensation(b) for b in (55, 90, 150)] == [5000, 7500, 10000]
    assert [rules.meal_after(b) for b in (100, 200, 320)] == [120, 180, 240]


def test_spare_aircraft_must_exist_and_fit():
    """A5: the swap plan names a real standby aircraft; with none free it is shown but can't be approved."""
    from app import guardrails
    from app.agents import planner

    orch = _setup()
    did, d = _inject_asset(orch, "engine_fault_del", "AC-ENG-DEL", ff=8)
    swap = next(twin.plans[p] for p in d["pending_plans"] if twin.plans[p]["strategy"] == "aog_swap")
    spare = twin.world["spares"][swap["spare"]]
    gv = twin.world["vehicles"][d["vehicle"]]
    assert spare["capacity"] >= twin.world["trips"][gv["legs"][0]]["capacity"]
    twin.spares_used.update({"other-1": "VT-ASP", "other-2": "VT-ASQ"})
    try:
        assert planner.pick_spare(twin, d)[0] is None
        assert any("already in use" in p for p in guardrails.plan_problems(twin, swap))
        with pytest.raises(ValueError):
            orch.decide(did, {"action": "approve", "plan_id": swap["id"]}, sync=True)
    finally:
        twin.spares_used.pop("other-1")
        twin.spares_used.pop("other-2")


def test_fog_cuts_arrival_rate_without_closing():
    """A7: fog under the LVP threshold (no storm) → reduced arrival rate, no runway work order."""
    orch = _setup()
    assert not _tick(5)
    feeds.inject(twin, "low_visibility_del")
    sigs = _tick(1)
    assert sigs and sigs[0]["kind"] == "weather_limits" and sigs[0]["key"] == "wx-cap:DEL"
    did = orch.on_signal(sigs[0], sync=True)
    d = twin.disruptions[did]
    assert d["profile"] == "air_capacity" and d["reason_key"] == "weather" and not d.get("work_order")
    plans = [twin.plans[p] for p in d["pending_plans"]]
    assert {p["strategy"] for p in plans} == {"hold", "consolidate", "multimodal"}
    assert plans[0]["kpis"]["flights_delayed"] > 0
    # a crosswind above the limit also counts; a calm, clear day does not
    assert sentinel.weather_limits("DEL", {"visibility_m": 9000, "gust_kt": 40, "wind_dir": 190})
    assert not sentinel.weather_limits("DEL", {"visibility_m": 9000, "gust_kt": 40, "wind_dir": 100})


def test_assistant_prompt_has_no_names_or_medical_detail(monkeypatch):
    """S6: Gemini gets no traveller or companion names and no medical detail."""
    init_twin(persist=True)
    seen = {}

    def fake_json(prompt, fallback, validate=None, **kw):
        seen["prompt"] = prompt
        return fallback(), "rules"

    monkeypatch.setattr(passenger.llm, "json", fake_json)
    b = next(b for b in twin.world["bookings"].values() if b.get("group"))
    p = twin.world["passengers"][b["pax_id"]]
    p["needs"] = list(set(p["needs"]) | {"medical"})
    passenger.assistant(twin, b["pnr"], "what is happening", "en")
    mates = [twin.world["passengers"][x["pax_id"]]["name"] for x in twin.world["bookings"].values()
             if x.get("group") == b["group"]]
    assert not any(n.split()[0] in seen["prompt"] for n in mates)
    assert "medical" not in seen["prompt"] and "needs assistance" in seen["prompt"]


# ----------------------------------------------------------------------------- S4, S5, A4

def test_two_people_cant_approve_at_once():
    """S5: two approvals racing for the same event: exactly one runs."""
    import threading

    orch = _setup()
    did, d = _storm_open(orch)
    out = []

    def go():
        try:
            out.append(orch.decide(did, {"action": "approve", "plan_id": d["recommended"]}, sync=True))
        except ValueError as e:
            out.append(str(e))

    th = [threading.Thread(target=go) for _ in range(2)]
    for t in th:
        t.start()
    for t in th:
        t.join()
    assert sorted(o == "accepted" for o in out) == [False, True], out


def test_big_plan_needs_supervisor_countersign(monkeypatch):
    """S4: above the limit, the first approval only asks; a different supervisor must countersign."""
    from app import rules

    monkeypatch.setattr(rules, "SECOND_APPROVAL_COST_INR", 0)
    orch = _setup()
    did, d = _storm_open(orch)
    pid = d["recommended"]
    ask = {"action": "approve", "plan_id": pid, "controller": "Asha Rao (controller)", "role": "controller"}
    assert orch.decide(did, ask, sync=True) == "awaiting_countersign"
    assert twin.disruptions[did]["status"] == "awaiting_approval" and twin.disruptions[did]["countersign"]
    with pytest.raises(ValueError, match="supervisor"):
        orch.decide(did, ask, sync=True)
    with pytest.raises(ValueError, match="different supervisor"):
        orch.decide(did, {**ask, "controller": "Asha Rao (controller)", "role": "supervisor"}, sync=True)
    assert orch.decide(did, {**ask, "controller": "Vikram Iyer (supervisor)", "role": "supervisor"}, sync=True) == "accepted"
    assert twin.disruptions[did]["status"] in ("recovering", "executing")


def test_reserve_crew_must_hold_the_type_rating():
    """A4: an ATR-rated reserve can't take over an A320 rotation."""
    init_twin(persist=True)
    w = twin.world
    cs = next(x for x in w["crew_sets"].values() if x["kind"] == "flight" and w["vehicles"][x["vehicle"]]["type"] != "ATR72"
              and w["trips"][x["legs"][0]]["origin"] == "DEL")
    # make this crew illegal on its last leg
    cs["fdp_limit"] = 1
    st = w["trips"][cs["legs"][0]]["origin"]
    _, acts, _ = engine.resolve_crew(w, engine.Constraints(), {f"{st}/ATR": 5}, set())
    assert not any(a["type"] == "crew_reserve" and a["crew_set"] == cs["id"] for a in acts)
    _, acts, _ = engine.resolve_crew(w, engine.Constraints(), {f"{st}/A320": 5}, set())
    assert any(a["type"] == "crew_reserve" and a["crew_set"] == cs["id"] for a in acts)
    assert engine.reserve_key("DEL", "A321") == "DEL/A320"
