"""Simulated + live feeds: weather (Open-Meteo, keyless), asset-health telemetry stream, scenarios."""
from __future__ import annotations

import json
import math
import random
import time
import urllib.request

from .. import engine
from ..config import settings

BASE_WEATHER = {
    "DEL": {"temp_c": 31.0, "wind_kt": 8.0, "gust_kt": 14.0, "wind_dir": 290, "visibility_m": 6000, "weather_code": 2, "precip_mm": 0.0},
    "BOM": {"temp_c": 29.0, "wind_kt": 11.0, "gust_kt": 18.0, "wind_dir": 250, "visibility_m": 5000, "weather_code": 3, "precip_mm": 0.2},
    "BLR": {"temp_c": 26.0, "wind_kt": 9.0, "gust_kt": 15.0, "wind_dir": 80, "visibility_m": 8000, "weather_code": 1, "precip_mm": 0.0},
}
WMO = {0: "Clear", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 61: "Rain", 63: "Moderate rain",
       65: "Heavy rain", 80: "Rain showers", 95: "Thunderstorm", 96: "Thunderstorm with hail", 97: "Severe thunderstorm (CB)",
       99: "Thunderstorm with heavy hail"}
COORDS = {"DEL": (28.5562, 77.1), "BOM": (19.0896, 72.8656), "BLR": (13.1986, 77.7066)}

SCENARIOS = {
    "thunderstorm_del": {
        "title": "Severe thunderstorm cell approaching Delhi (IGI)",
        "kind": "weather", "station": "DEL",
        "weather": {"temp_c": 24.0, "wind_kt": 34.0, "gust_kt": 52.0, "wind_dir": 320, "visibility_m": 700, "weather_code": 97,
                    "precip_mm": 21.0},
    },
    # A7: no storm, but visibility under 800 m: low-visibility procedures cut the arrival rate (the airport stays open)
    "low_visibility_del": {
        "title": "Dense fog at Delhi (IGI): visibility 350 m, low-visibility procedures",
        "kind": "weather", "station": "DEL", "key": "wx-cap:DEL",
        "weather": {"temp_c": 9.0, "wind_kt": 3.0, "gust_kt": 5.0, "wind_dir": 270, "visibility_m": 350, "weather_code": 45,
                    "precip_mm": 0.0},
    },
    "signal_failure_agc": {
        "title": "Track-circuit degradation on NDLS–AGC corridor",
        "kind": "asset", "asset": "TC-NDLS-AGC-14", "fault": "relay_failure",
    },
    "runway_flood_del": {
        "title": "Runway 10/28 flooding at Delhi: friction falling as water builds up",
        "kind": "asset", "asset": "RWY-DEL-28", "fault": "drainage_blockage",
        # heavy rain on the weather card, but not a thunderstorm: only the runway sensor should fire
        "weather": {"temp_c": 25.0, "wind_kt": 14.0, "gust_kt": 22.0, "visibility_m": 1800, "weather_code": 65, "precip_mm": 38.0},
        "station": "DEL",
    },
    # slow decay: the predictive layer should warn well before the failure threshold is crossed
    "slow_drift_jp": {
        "title": "Track-circuit feed voltage slowly sagging on NDLS–JP corridor",
        "kind": "asset", "asset": "TC-NDLS-JP-07", "fault": "power_supply", "rate": 0.05,
    },
    "engine_fault_del": {
        "title": "Engine alert: EGT margin eroding on a Delhi based A320",
        "kind": "asset", "asset": "AC-ENG-DEL", "fault": "bleed_valve",
    },
    # status-feed events: no weather, no failed sensor; only the flight / train status feed shows trouble
    "departures_late_del": {
        "title": "Flight status feed: Delhi departures starting to report delays",
        "kind": "status", "mode": "flight", "station": "DEL", "delay": 55, "key": "status:flight:DEL",
    },
    "trains_late_ndls_cnb": {
        "title": "Train status feed: Lucknow-line trains reporting late between Delhi and Kanpur",
        "kind": "status", "mode": "train", "seg": engine.seg_key("NDLS", "CNB"), "delay": 50,
        "key": "status:train:" + engine.seg_key("NDLS", "CNB"),
    },
}
UPDATES = {
    "storm_clears_early": {"title": "Nowcast update: storm cell weakening, clears ~45 min early", "station": "DEL", "duration": 75},
    "storm_extends": {"title": "Nowcast update: second cell, closure extends", "station": "DEL", "duration": 170},
    "repair_extended": {"title": "Field report: cable damage found (not relay)", "asset": "TC-NDLS-AGC-14", "fault": "cable_damage"},
}


def fetch_live_weather() -> dict | None:
    """Open-Meteo current conditions (no API key). Returns None on any failure."""
    if not settings.live_weather:
        return None
    out = {}
    try:
        for code, (lat, lon) in COORDS.items():
            url = ("https://api.open-meteo.com/v1/forecast?latitude={:.4f}&longitude={:.4f}"
                   "&current=temperature_2m,wind_speed_10m,wind_gusts_10m,wind_direction_10m,weather_code,visibility,precipitation"
                   "&wind_speed_unit=kn").format(lat, lon)
            with urllib.request.urlopen(url, timeout=4) as r:
                cur = json.loads(r.read().decode())["current"]
            out[code] = {
                "temp_c": cur.get("temperature_2m"), "wind_kt": cur.get("wind_speed_10m"),
                "gust_kt": cur.get("wind_gusts_10m"), "wind_dir": cur.get("wind_direction_10m") or 0,
                "visibility_m": cur.get("visibility") or 8000,
                "weather_code": cur.get("weather_code"), "precip_mm": cur.get("precipitation") or 0.0,
            }
        return out
    except Exception:
        return None


def weather_tick(twin) -> None:
    for code, base in (twin.weather_live if hasattr(twin, "weather_live") and twin.weather_live else BASE_WEATHER).items():
        w = dict(base)
        if code in twin.weather_override:
            w.update(twin.weather_override[code])
        else:
            w["wind_kt"] = round((w.get("wind_kt") or 8) + random.uniform(-1.5, 1.5), 1)
            w["gust_kt"] = round(max(w["wind_kt"] + 3, (w.get("gust_kt") or 14) + random.uniform(-2, 2)), 1)
        w["condition"] = WMO.get(int(w.get("weather_code") or 0), "Cloudy")
        w["age_min"] = 2 if code not in twin.weather_override else 1
        # where this reading comes from: real Open-Meteo data, an injected scenario, or the offline baseline
        w["source"] = ("scenario" if code in twin.weather_override
                       else "live" if getattr(twin, "weather_live", None) else "simulated")
        twin.weather[code] = w


def _train_segment(t: dict, now: float, delay: float) -> str | None:
    """Section of line the train is on now (or next, if it has not left yet)."""
    segs = t.get("segments") or []
    for a, b, t_in, t_out in segs:
        if t_in + delay <= now < t_out + delay:
            return engine.seg_key(a, b)
    upcoming = [s for s in segs if s[2] + delay > now]
    return engine.seg_key(upcoming[0][0], upcoming[0][1]) if upcoming else None


def status_tick(twin) -> list[dict]:
    """Flight / train status feed: every departing flight and running train reports its current delay.
    `unexplained` is the part of the delay no known disruption accounts for: that is what the Sentinel watches."""
    now = twin.sim_now()
    est = twin.effective_est()
    overrides = getattr(twin, "status_override", {})
    feed = []
    for tid, t in twin.world["trips"].items():
        e = est[tid]
        if e["status"] == "cancelled":
            continue
        if t["mode"] == "flight":
            if not (now - 10 <= e["dep"] <= now + 150):
                continue
            seg = None
        else:
            if not (e["dep"] - 20 <= now <= e["arr"]):
                continue
            seg = _train_segment(t, now, e.get("delay", 0) or 0)
        extra = 0.0
        for o in overrides.values():
            ramp = min(o["delay"], o["delay"] * 0.25 * (time.time() - o["since"]) / 2.0)  # builds up over ~8 s
            if o["mode"] == "flight" and t["mode"] == "flight" and t["origin"] == o["station"]:
                extra = max(extra, ramp)
            if o["mode"] == "train" and t["mode"] == "train" and seg == o["seg"]:
                extra = max(extra, ramp)
        unexplained = extra + random.uniform(0, 9)  # everyday noise of a few minutes
        feed.append({"trip": tid, "number": t["number"], "mode": t["mode"], "origin": t["origin"], "dest": t["dest"],
                     "seg": seg, "planned_delay": round(e.get("delay", 0) or 0),
                     "reported_delay": round((e.get("delay", 0) or 0) + unexplained), "unexplained": round(unexplained)})
    twin.status_feed = feed
    return feed


def asset_tick(twin) -> list[dict]:
    """Emit one telemetry reading per asset; degrading assets drift toward failure."""
    readings = []
    real_now = time.time()
    for a in twin.world["assets"]:
        st = twin.asset_modes[a["id"]]
        nominal, noise = a["nominal"], a["noise"]
        if st["mode"] in ("degrading", "failed"):
            k = (real_now - st["since"]) / 2.0 * st.get("rate", 1.0)  # ticks since onset, scaled by decay speed
            if a["kind"] in ("track_circuit", "signal", "gpu", "ohe"):
                val = nominal * max(0.0, 1 - 0.11 * k) + random.gauss(0, noise)
            elif a["kind"] == "ils":
                val = nominal + 1.8 * k + random.gauss(0, noise)
            else:
                val = nominal * max(0.0, 1 - 0.06 * k) + random.gauss(0, noise)
            if (a["kind"] == "ils" and val > 12) or (a["kind"] != "ils" and val < nominal * 0.25):
                st["mode"] = "failed"
            health = max(0.0, min(100.0, 100 * (1 - abs(val - nominal) / max(abs(nominal), 10.0) * (1.0 if a["kind"] != "ils" else 0.9))))
        elif st["mode"] == "repaired":
            val = nominal + random.gauss(0, noise)
            health = 96.0
        else:
            val = nominal + random.gauss(0, noise)
            health = a["health"] + random.uniform(-0.4, 0.4)
        val = round(val, 3)
        twin.asset_hist[a["id"]].append(val)
        st["value"] = val
        st["health_live"] = round(max(0.0, min(100.0, health)), 1)
        readings.append({"id": a["id"], "metric": a["metric"], "value": val, "unit": a["unit"],
                         "health": st["health_live"], "mode": st["mode"]})
    return readings


def inject(twin, name: str) -> dict:
    sc = SCENARIOS[name]
    if sc["kind"] == "weather":
        twin.weather_override[sc["station"]] = dict(sc["weather"])
    elif sc["kind"] == "status":
        twin.status_override[sc["key"]] = {"mode": sc["mode"], "station": sc.get("station"), "seg": sc.get("seg"),
                                           "delay": sc["delay"], "since": time.time()}
    else:
        twin.asset_modes[sc["asset"]] = {"mode": "degrading", "since": time.time(), "fault": sc["fault"],
                                         "rate": sc.get("rate", 1.0)}
        if sc.get("weather"):  # e.g. heavy rain that comes with runway flooding
            twin.weather_override[sc["station"]] = dict(sc["weather"])
    twin.log("simulator", f"scenario injected: {name}", {"scenario": name, "title": sc["title"]})
    return {"scenario": name, **sc}


def zscore(series) -> float:
    xs = list(series)
    if len(xs) < 8:
        return 0.0
    hist, last = xs[:-3], xs[-3:]
    mu = sum(hist) / len(hist)
    sd = math.sqrt(sum((x - mu) ** 2 for x in hist) / len(hist)) or 1e-6
    return (sum(last) / 3 - mu) / sd
