"""Sentinel Agent — detects disruptions from weather + asset-health feeds.

Two-stage: cheap deterministic rules fire instantly (thresholds, z-score
anomaly), then Gemini classifies severity / duration / impact as structured
JSON. Rules alone are a complete fallback.
"""
from __future__ import annotations

import json
from collections import defaultdict
from statistics import median

from .. import rules
from ..bus import bus
from ..data.seed import AIRPORTS, RAIL
from ..llm import llm
from ..sim.feeds import zscore
from ..util import clamp, hhmm, new_id

AGENT = "Sentinel"


def detect(twin) -> list[dict]:
    """Rule layer, run on every feed tick. Returns raw signals not yet being handled."""
    signals = []
    for code, w in twin.weather.items():
        key = f"weather:{code}"
        if key in twin.active_keys:
            continue
        gust, vis, wx = w.get("gust_kt") or 0, w.get("visibility_m") or 9999, int(w.get("weather_code") or 0)
        rules = []
        if gust >= 35:
            rules.append(f"gusts {gust:.0f} kt ≥ 35 kt")
        if vis < 800:
            rules.append(f"visibility {vis:.0f} m < 800 m")
        if wx >= 95:
            rules.append(f"WMO code {wx} (thunderstorm)")
        if len(rules) >= 2 or wx >= 96:
            signals.append({"kind": "weather", "key": key, "station": code, "readings": dict(w), "rules": rules})
            continue
        lim = weather_limits(code, w)
        if lim and f"wx-cap:{code}" not in twin.active_keys:
            signals.append({"kind": "weather_limits", "key": f"wx-cap:{code}", "station": code, "readings": dict(w), **lim})
    for a in twin.world["assets"]:
        key = f"asset:{a['id']}"
        if key in twin.active_keys:
            continue
        hist = list(twin.asset_hist[a["id"]])
        if len(hist) < 4:
            continue
        nominal = a["nominal"]
        if a["kind"] == "ils":
            dev = [abs(x - nominal) for x in hist[-2:]]
            breach = all(d > 6 for d in dev)
        else:
            dev = [abs(x - nominal) / abs(nominal) for x in hist[-2:]]
            breach = all(d > 0.15 for d in dev)
        # z-score against the asset's known nominal & sensor noise (not the recent window), so a failure is caught
        # even when the window already contains bad readings (inject right after reset, or a repeat failure)
        z = (sum(hist[-3:]) / 3 - nominal) / (a.get("noise") or 1e-6)
        if breach and abs(z) > 5:
            signals.append({"kind": "asset", "key": key, "asset": a, "z": round(z, 1),
                            "series": [round(x, 3) for x in hist[-20:]],
                            "rules": [f"{a['metric']} deviates >15% from nominal {nominal}{a['unit']}", f"z-score {z:.1f}"]})
    signals += _status_signals(twin)
    return signals


PREDICT_WINDOW = 12      # readings (2 s apart) used for the trend
PREDICT_HORIZON = 90     # ticks (3 min real time): only warn about failures this close


def _breach_dev(a: dict) -> float:
    """Absolute deviation from nominal at which detect() fires for this asset."""
    return 6.0 if a["kind"] == "ils" else 0.15 * abs(a["nominal"])


def predict(twin) -> list[dict]:
    """Early warning: fit a straight line to each healthy-looking asset's recent deviation from nominal and estimate
    when it will cross the failure threshold. Runs every tick; traces each asset once per warning."""
    out = []
    seen = getattr(twin, "predicted", set())
    for a in twin.world["assets"]:
        aid = a["id"]
        hist = list(twin.asset_hist[aid])[-PREDICT_WINDOW:]
        if f"asset:{aid}" in twin.active_keys or twin.asset_modes[aid].get("mode") == "failed" or len(hist) < 8:
            seen.discard(aid)
            continue
        dev = [abs(x - a["nominal"]) for x in hist]
        n = len(dev)
        xm, ym = (n - 1) / 2, sum(dev) / n
        sxx = sum((i - xm) ** 2 for i in range(n))
        slope = sum((i - xm) * (d - ym) for i, d in enumerate(dev)) / sxx
        now_dev = ym + slope * (n - 1 - xm)
        thr, noise = _breach_dev(a), a.get("noise") or 1e-6
        # a real trend, not sensor noise: rising, already several sigma off, and a steady line
        ss_tot = sum((d - ym) ** 2 for d in dev) or 1e-9
        r2 = 1 - sum((d - (ym + slope * (i - xm))) ** 2 for i, d in enumerate(dev)) / ss_tot
        if slope <= 0 or now_dev < 4 * noise or now_dev >= thr or r2 < 0.6:
            seen.discard(aid)
            continue
        ticks = (thr - now_dev) / slope
        if ticks > PREDICT_HORIZON:
            continue
        p = {"asset_id": aid, "name": a["name"], "kind": a["kind"], "station": a["station"], "segment": a.get("segment"),
             "metric": a["metric"], "unit": a["unit"], "value": hist[-1], "nominal": a["nominal"],
             "deviation_pct": round(100 * now_dev / thr), "eta_s": round(ticks * 2),
             "eta_sim_min": round(ticks * 2 * twin.rate / 60, 1), "confidence": round(r2, 2)}
        out.append(p)
        if aid not in seen:
            seen.add(aid)
            twin.log("agent:sentinel", "failure_predicted", {k: p[k] for k in ("asset_id", "eta_s", "deviation_pct")})
            bus.trace(AGENT, f"Early warning: {a['name']} {a['metric']} trending toward failure — at "
                             f"{p['deviation_pct']}% of the alarm threshold, crossing in ~{p['eta_s']} s "
                             f"(trend fit R² {p['confidence']}). Send a maintainer before it fails.", level="warn")
    twin.predicted = seen
    return sorted(out, key=lambda p: p["eta_s"])


def weather_limits(code: str, w: dict) -> dict | None:
    """A7: no storm, but the runway can't be used at the normal rate: visibility under the low-visibility threshold,
    or a crosswind above the company limit. Visibility under the landing minima stops arrivals altogether."""
    vis = w.get("visibility_m") or 9999
    gust = w.get("gust_kt") or w.get("wind_kt") or 0
    xw = rules.crosswind_kt(gust, w.get("wind_dir") or 0, rules.RUNWAY_HEADING.get(code, 0))
    minima = rules.LANDING_MINIMA_M.get(code, 550)
    found = []
    if vis < minima:
        found.append(f"visibility {vis:.0f} m below landing minima {minima} m")
    elif vis < rules.LVP_VIS_M:
        found.append(f"visibility {vis:.0f} m < {rules.LVP_VIS_M} m: low-visibility procedures")
    if xw > rules.CROSSWIND_LIMIT_KT:
        found.append(f"crosswind {xw:.0f} kt on runway {rules.RUNWAY_HEADING.get(code, 0) // 10:02d} > "
                     f"{rules.CROSSWIND_LIMIT_KT} kt limit")
    return {"rules": found, "below_minima": vis < minima, "crosswind_kt": round(xw)} if found else None


def _limits_fallback(sig: dict) -> dict:
    w = sig["readings"]
    fog = (w.get("visibility_m") or 9999) < rules.LVP_VIS_M
    dur = 150 if fog else 90
    what = "dense fog" if fog else f"a {sig['crosswind_kt']} kt crosswind"
    if sig["below_minima"]:
        summary = (f"{what.capitalize()} at {AIRPORTS[sig['station']][0]} has taken visibility below the landing minima. "
                   f"No arrivals until it lifts, expected in ~{dur} min.")
    else:
        summary = (f"{what.capitalize()} at {AIRPORTS[sig['station']][0]}: the airport stays open but the arrival rate is cut "
                   f"(one of our arrivals every {rules.LVP_ARR_SPACING} min) for ~{dur} min.")
    return {"severity": "high" if sig["below_minima"] else "medium", "est_duration_min": dur,
            "p90_duration_min": round(dur * 1.5 / 5) * 5, "confidence": 0.8, "summary": summary,
            "operational_impact": "runway_closure" if sig["below_minima"] else "capacity_reduction"}


LATE_MIN = 25  # a trip is "late" when the status feed reports this much delay no known disruption explains


def _status_signals(twin) -> list[dict]:
    """Flight / train status feed rules: several departures from one airport, or several trains on one
    section of line, all reporting unexplained delay at the same time."""
    feed = getattr(twin, "status_feed", []) or []
    out = []
    groups = defaultdict(list)
    for r in feed:
        if r["unexplained"] < LATE_MIN:
            continue
        if r["mode"] == "flight":
            groups[("flight", r["origin"])].append(r)
        elif r.get("seg"):
            groups[("train", r["seg"])].append(r)
    for (mode, where), late in groups.items():
        need = 3 if mode == "flight" else 2
        key = f"status:{mode}:{where}"
        if len(late) < need or key in twin.active_keys:
            continue
        med = round(median(r["unexplained"] for r in late))
        what = "departures from " + where if mode == "flight" else "trains on " + where.replace("|", "–")
        out.append({"kind": "status", "mode": mode, "key": key, "where": where, "late": late[:10], "median": med,
                    "rules": [f"{len(late)} {what} reporting ≥{LATE_MIN} min late on the {mode} status feed",
                              f"median unexplained delay {med} min"]})
    return out


def _status_fallback(sig: dict) -> dict:
    n, med = len(sig["late"]), sig["median"]
    dur = clamp(med * 1.8, 45, 150)
    sev = "high" if n >= 5 or med >= 45 else "medium"
    numbers = ", ".join(r["number"] for r in sig["late"][:5])
    if sig["mode"] == "flight":
        summary = (f"Flight status feed: {n} departures from {sig['where']} are reporting a median {med} min delay "
                   f"with no weather or equipment fault behind it ({numbers}). Likely air traffic flow control or "
                   f"ground congestion; treat as reduced departure capacity for about {round(dur)} min.")
    else:
        summary = (f"Train status feed: {n} trains on {sig['where'].replace('|', '–')} are running a median {med} min "
                   f"late ({numbers}). Likely slow running or path congestion on the section; regulate trains "
                   f"for about {round(dur)} min.")
    return {"severity": sev, "est_duration_min": round(dur / 5) * 5, "p90_duration_min": round(dur * 1.4 / 5) * 5,
            "confidence": 0.74, "summary": summary,
            "operational_impact": "capacity_reduction" if sig["mode"] == "flight" else "corridor_block"}


def _weather_fallback(sig: dict, now: float) -> dict:
    w = sig["readings"]
    gust = w.get("gust_kt") or 0
    code = int(w.get("weather_code") or 0)
    sev = "critical" if gust >= 50 or code >= 97 else "high" if gust >= 42 or code >= 95 else "medium"
    dur = clamp(90 + (gust - 35) * 1.8, 60, 180)
    return {
        "severity": sev, "est_duration_min": round(dur / 5) * 5, "p90_duration_min": round(dur * 1.3 / 5) * 5,
        "confidence": 0.86 if sev == "critical" else 0.78,
        "summary": (f"Convective cell over {AIRPORTS[sig['station']][0]}: gusts {gust:.0f} kt, visibility "
                    f"{w.get('visibility_m', 0):.0f} m. Runway operations suspended for arrivals and departures; "
                    f"expect ~{round(dur)} min closure followed by slot-controlled recovery."),
        "operational_impact": "runway_closure",
    }


def profile_for(asset: dict) -> str:
    """How a failed asset is planned: closes an airport, blocks a rail corridor, or grounds one aircraft."""
    if asset["kind"] == "runway":
        return "air_closure"
    if asset["kind"] == "aircraft_engine":
        return "aircraft_grounded"
    return "rail_block" if asset.get("segment") else "capacity_reduction"


def _asset_fallback(sig: dict) -> dict:
    a = sig["asset"]
    corridor = a.get("segment")
    sev = "high" if corridor else "medium"
    if a["kind"] == "ils":
        sev = "medium"
    last = sig["series"][-1]
    if a["kind"] == "runway":
        return {"severity": "high", "est_duration_min": 90, "p90_duration_min": 150, "confidence": 0.82,
                "summary": (f"{a['name']}: friction μ fell from {a['nominal']} to {last} as standing water builds up "
                            f"(z={sig['z']}). Braking action poor; runway closed for drainage and inspection."),
                "operational_impact": "runway_closure"}
    if a["kind"] == "aircraft_engine":
        return {"severity": "high", "est_duration_min": 120, "p90_duration_min": 200, "confidence": 0.8,
                "summary": (f"{a['name']}: EGT margin eroded from {a['nominal']}{a['unit']} to {last}{a['unit']} "
                            f"(z={sig['z']}). Aircraft {a.get('vehicle')} grounded (AOG) for engine troubleshooting; "
                            f"its remaining rotation is at risk."),
                "operational_impact": "aircraft_grounded"}
    seg_txt = f"{corridor[0]}–{corridor[1]}" if corridor else a["station"]
    return {
        "severity": sev, "est_duration_min": 60, "p90_duration_min": 110, "confidence": 0.8,
        "summary": (f"{a['name']}: {a['metric']} collapsed from {a['nominal']}{a['unit']} to "
                    f"{sig['series'][-1]}{a['unit']} (z={sig['z']}). Section {seg_txt} shows track occupied; "
                    f"signals at danger. Trains must be held or worked past on authority."),
        "operational_impact": "corridor_block" if corridor else "capacity_reduction",
    }


def classify(twin, sig: dict, did: str | None = None) -> dict:
    now = twin.sim_now()
    if sig["kind"] == "status":
        fb = lambda: _status_fallback(sig)  # noqa: E731
        rows = [{k: r[k] for k in ("number", "origin", "dest", "reported_delay", "unexplained")} for r in sig["late"]]
        prompt = (
            "You are the duty manager of an Indian airline and rail operations control centre. The "
            f"{sig['mode']} status feed shows trips running late with no known weather or equipment cause.\n"
            f"Where: {sig['where']}. Current sim time {hhmm(now)}. Late trips: {json.dumps(rows)}\nRules fired: {sig['rules']}\n"
            "Return JSON: {\"severity\": \"low|medium|high|critical\", \"est_duration_min\": int (how long the congestion lasts, 30-180), "
            "\"p90_duration_min\": int, \"confidence\": float 0-1, \"summary\": \"2 sentences for controllers, name the likely cause\", "
            "\"operational_impact\": \"capacity_reduction|corridor_block\"}"
        )
    elif sig["kind"] == "weather_limits":
        fb = lambda: _limits_fallback(sig)  # noqa: E731
        prompt = (
            "You are an aviation operations meteorologist for an Indian airline OCC. Fog or crosswind is limiting "
            "runway use; there is no thunderstorm.\n"
            f"Station: {sig['station']} ({AIRPORTS[sig['station']][0]}). Current sim time {hhmm(now)}.\n"
            f"Readings: {json.dumps(sig['readings'])}\nRules fired: {sig['rules']}\n"
            "Return JSON: {\"severity\": \"low|medium|high|critical\", \"est_duration_min\": int (how long it lasts, 30-240), "
            "\"p90_duration_min\": int, \"confidence\": float 0-1, \"summary\": \"2 sentences for controllers\", "
            "\"operational_impact\": \"runway_closure|capacity_reduction\"}"
        )
    elif sig["kind"] == "weather":
        fb = lambda: _weather_fallback(sig, now)  # noqa: E731
        prompt = (
            "You are an aviation operations meteorologist for an Indian airline OCC. Classify this disruption.\n"
            f"Station: {sig['station']} ({AIRPORTS[sig['station']][0]}). Current sim time {hhmm(now)}.\n"
            f"Readings: {json.dumps(sig['readings'])}\nRules fired: {sig['rules']}\n"
            "Return JSON: {\"severity\": \"low|medium|high|critical\", \"est_duration_min\": int (runway closure, 30-240), "
            "\"p90_duration_min\": int, \"confidence\": float 0-1, \"summary\": \"2 sentences for controllers\", "
            "\"operational_impact\": \"runway_closure|capacity_reduction\"}"
        )
    else:
        fb = lambda: _asset_fallback(sig)  # noqa: E731
        a = sig["asset"]
        prompt = (
            "You are a railway/airport infrastructure and aircraft engine reliability engineer. Classify this asset-health anomaly.\n"
            f"Asset: {a['id']} — {a['name']} (kind {a['kind']}), corridor {a.get('segment')}. "
            f"Metric {a['metric']} nominal {a['nominal']}{a['unit']}. Last 20 readings: {sig['series']}. z={sig['z']}.\n"
            "Return JSON: {\"severity\": \"low|medium|high|critical\", \"est_duration_min\": int (provisional outage), "
            "\"p90_duration_min\": int, \"confidence\": float 0-1, \"summary\": \"2 sentences for controllers\", "
            "\"operational_impact\": \"corridor_block|runway_closure|aircraft_grounded|capacity_reduction\"}"
        )

    def valid(d):
        return isinstance(d, dict) and d.get("severity") in ("low", "medium", "high", "critical") and \
            isinstance(d.get("est_duration_min"), (int, float))

    data, source = llm.json(prompt, fb, validate=valid)
    rule = fb()
    # guard rails: LLM may refine but cannot push duration outside a sane band around the rules estimate
    dur = clamp(float(data.get("est_duration_min", rule["est_duration_min"])), rule["est_duration_min"] * 0.6, rule["est_duration_min"] * 1.6)
    p90 = max(dur, float(data.get("p90_duration_min", rule["p90_duration_min"])))

    did = did or new_id("DSR")
    if sig["kind"] == "status":
        if sig["mode"] == "flight":
            st = sig["where"]
            city = AIRPORTS.get(st, (st,))[0]
            ev = {"id": did, "kind": "status", "title": f"{city} departures backing up (flight status feed)", "station": st,
                  "city": city, "segment": None, "reason_key": "congestion", "profile": "air_closure"}
        else:
            a, b = sig["where"].split("|")
            seg = ["NDLS", "CNB"] if {a, b} == {"NDLS", "CNB"} else [a, b]
            city = RAIL.get(seg[0], (seg[0],))[0]
            ev = {"id": did, "kind": "status", "title": f"Trains running late, {seg[0]}–{seg[1]} (train status feed)",
                  "station": seg[0], "city": city, "segment": seg, "reason_key": "congestion", "profile": "rail_block"}
        # flights: the congestion affects departures from now on; trains: the delays began building while the
        # late trains were already on the section, so the window opens ~45 min back to include them
        ev.update(start=round(now if sig["mode"] == "flight" else now - 45), readings={"late": [{k: r[k] for k in ("number", "reported_delay", "unexplained")} for r in sig["late"]],
                                              "median": sig["median"]})
    elif sig["kind"] == "weather_limits":
        st = sig["station"]
        below = sig["below_minima"]
        # kind "weather" so storm updates, the map and the crowd model treat it as weather; the profile decides the plan
        ev = {"id": did, "kind": "weather", "station": st, "city": AIRPORTS[st][0], "segment": None, "reason_key": "weather",
              "title": (f"Visibility below landing minima — {AIRPORTS[st][0]} arrivals stopped" if below
                        else f"Low visibility / crosswind — {AIRPORTS[st][0]} arrival rate cut"),
              "profile": "air_closure" if below else "air_capacity", "start": round(now), "readings": sig["readings"]}
    elif sig["kind"] == "weather":
        st = sig["station"]
        ev = {"id": did, "kind": "weather", "title": f"Severe thunderstorm — {AIRPORTS[st][0]} runway closure",
              "station": st, "city": AIRPORTS[st][0], "segment": None, "reason_key": "thunderstorm", "profile": "air_closure",
              "start": round(now + 8), "readings": sig["readings"]}
    else:
        a = sig["asset"]
        seg = a.get("segment")
        city = RAIL.get(a["station"], AIRPORTS.get(a["station"], (a["station"],)))[0]
        title = (f"Runway 10/28 flooding — {city} runway closure" if a["kind"] == "runway"
                 else f"Engine alert — {a.get('vehicle')} grounded (AOG)" if a["kind"] == "aircraft_engine"
                 else f"{a['name']} failure")
        reason = ("signal" if a["kind"] in ("track_circuit", "signal") else "flooding" if a["kind"] == "runway" else "technical")
        ev = {"id": did, "kind": "asset", "title": title, "station": a["station"], "city": city,
              "segment": seg, "asset_id": a["id"], "reason_key": reason, "profile": profile_for(a),
              "start": round(now), "readings": {"series": sig["series"], "z": sig["z"], "metric": a["metric"]}}
        if a.get("vehicle"):
            ev["vehicle"] = a["vehicle"]
            # alert raised in flight → the aircraft is grounded (and the repair clock starts) when it lands
            for lg in twin.world["vehicles"].get(a["vehicle"], {}).get("legs", []):
                e = twin.effective_trip(lg)
                if e["dep"] <= now < e["arr"]:
                    t = twin.world["trips"][lg]
                    ev.update(start=round(e["arr"]), in_flight=lg, station=t["dest"],
                              city=AIRPORTS.get(t["dest"], (t["dest"],))[0])
                    bus.trace(AGENT, f"{a['vehicle']} is airborne on {t['number']} {t['origin']}→{t['dest']}: "
                                     f"AOG from landing at {hhmm(e['arr'])}", disruption_id=did)
                    break
    ev.update({"severity": data.get("severity", rule["severity"]), "est_duration": round(dur), "p90_duration": round(p90),
               "confidence": round(float(clamp(data.get("confidence", rule["confidence"]), 0.3, 0.99)), 2),
               "summary": data.get("summary") or rule["summary"], "impact_type": data.get("operational_impact", rule["operational_impact"]),
               "rules": sig["rules"], "source": source, "data_age_min": 1 if sig["kind"] == "asset" else 2})
    bus.trace(AGENT, f"Detected: {ev['title']} · severity {ev['severity'].upper()} · est {ev['est_duration']} min "
                     f"(P90 {ev['p90_duration']}) · rules: {', '.join(sig['rules'])}", source=source, disruption_id=did)
    return ev
