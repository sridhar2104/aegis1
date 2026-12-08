"""What-if, plan diff, incident report, reminders, conflicts, predictive alerts and the FDP table."""
import os
import sys
import time

os.environ.setdefault("DATABASE_URL", "sqlite:///./test_aegis.db")
os.environ.setdefault("LIVE_WEATHER", "0")
os.environ.setdefault("GEMINI_API_KEY", "")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import graph as G, insights, rules  # noqa: E402
from app.agents import passenger, sentinel  # noqa: E402
from app.bus import bus  # noqa: E402
from app.sim import feeds  # noqa: E402
from app.twin import init_twin, twin  # noqa: E402


def _storm():
    init_twin(persist=True)
    orch = G.Orchestrator(force_mini=True)
    feeds.inject(twin, "thunderstorm_del")
    feeds.weather_tick(twin)
    sig = next(s for s in sentinel.detect(twin) if s["kind"] == "weather")
    return orch, orch.on_signal(sig, sync=True)


def test_whatif_diff_report_reminders():
    orch, did = _storm()
    d = twin.disruptions[did]
    stored, traces = len(twin.plans), len(bus.traces)
    w = insights.what_if(twin, did, d["est_duration"] + 90)
    assert len(w["plans"]) == 3 and sum(p["recommended"] for p in w["plans"]) == 1
    assert len(twin.plans) == stored and len(bus.traces) == traces, "a what-if run must not store plans or trace"
    longer = {p["strategy"]: p for p in w["plans"]}
    shorter = {p["strategy"]: p for p in insights.what_if(twin, did, 30)["plans"]}
    assert longer["hold"]["pax_delay_minutes"] > shorter["hold"]["pax_delay_minutes"]

    a, b = d["pending_plans"][:2]
    diff = insights.plan_diff(twin, a, b)
    cost = next(r for r in diff["kpis"] if r["key"] == "direct_cost")
    assert cost["delta"] == twin.plans[b]["kpis"]["direct_cost"] - twin.plans[a]["kpis"]["direct_cost"]
    assert {t["id"] for t in diff["cancelled_only_b"]} == set(twin.plans[b]["cancelled"]) - set(twin.plans[a]["cancelled"])

    orch.decide(did, {"action": "approve", "plan_id": d["recommended"], "controller": "Test"}, sync=True)
    md = insights.report_markdown(twin, did)
    assert "## Plan carried out" in md and "## Traveller notifications" in md and "| Rev |" in md

    s = insights.notification_summary(twin, did)
    assert s["travellers"] > 500 and s["answered"] == 0 and s["waiting"] == s["travellers"]
    pnr = next(n["pnr"] for n in twin.notifications if n["category"] == "rebooked")
    passenger.choose(twin, pnr, {"action": "accept"})
    s2 = insights.notification_summary(twin, did)
    assert s2["answered"] >= 1 and s2["waiting"] == s2["travellers"] - s2["answered"]
    sent = insights.send_reminders(twin, did, "tester")["sent"]
    assert sent == s2["waiting"]
    rem = [n for n in twin.notifications if n["category"] == "reminder"]
    assert len(rem) == sent and pnr not in {n["pnr"] for n in rem}
    assert all(n["content_i18n"]["hi"].startswith(insights.REMINDER["hi"]) for n in rem[:20])
    assert insights.notification_summary(twin, did)["travellers"] == s2["travellers"], "reminders are not new travellers"


def test_conflicts_shared_trips():
    _, did = _storm()
    twin.disruptions["DSR-X"] = dict(twin.disruptions[did], id="DSR-X", status="awaiting_approval", pending_plans=[])
    c = insights.conflicts(twin)
    assert any(x["kind"] == "shared_trips" and set(x["disruptions"]) == {did, "DSR-X"} for x in c)


def test_predict_warns_before_failure():
    init_twin(persist=True)
    for _ in range(12):
        feeds.asset_tick(twin)
    assert not sentinel.predict(twin), "no warnings on healthy assets"
    feeds.inject(twin, "slow_drift_jp")
    st = twin.asset_modes["TC-NDLS-JP-07"]
    warned = None
    for k in range(1, 60):
        st["since"] = time.time() - 2 * k  # fast-forward the drift one tick at a time
        feeds.asset_tick(twin)
        if any(s["key"] == "asset:TC-NDLS-JP-07" for s in sentinel.detect(twin)):
            break
        if warned is None and any(p["asset_id"] == "TC-NDLS-JP-07" for p in sentinel.predict(twin)):
            warned = k
    assert warned is not None and k - warned >= 3, (warned, k)


def test_fdp_table_by_sign_on():
    assert rules.max_fdp(3, 7 * 60) > rules.max_fdp(3, 15 * 60) > rules.max_fdp(3, 20 * 60)
    assert rules.max_fdp(3, 2 * 60) == rules.max_fdp(3, 20 * 60), "after midnight is still the night band"
    assert rules.max_fdp(2) == 780 and rules.max_fdp(7, 8 * 60) == 0
