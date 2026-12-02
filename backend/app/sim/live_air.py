"""Live air traffic over India — real ADS-B positions, aircraft types and routes.

* Positions: OpenSky Network state vectors (free; anonymous or with an OpenSky API client for higher limits).
* Enrichment: adsbdb.com (no key) — aircraft type/registration by ICAO24, origin/destination by callsign.

Everything is cached so the demo stays within free-tier limits, and every failure degrades to
"last known data" (marked stale) instead of an error.
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

log = logging.getLogger("aegis.live_air")

# India FIR-ish bounding box
BBOX = {"lamin": 6.5, "lomin": 68.0, "lamax": 35.5, "lomax": 97.5}
TTL = float(os.getenv("LIVE_FLIGHTS_TTL", "45"))  # seconds between OpenSky calls (anonymous: 400 credits/day, 4 per call)
UA = {"User-Agent": "aegis-prototype/1.0"}
IST = timezone(timedelta(hours=5, minutes=30))

AIRLINES = {
    "AIC": "Air India", "IGO": "IndiGo", "AKJ": "Akasa Air", "SEJ": "SpiceJet", "AXB": "Air India Express",
    "VTI": "Vistara", "IAD": "AIX Connect", "LLR": "Alliance Air", "FLG": "Fly91", "SDG": "Star Air",
    "UAE": "Emirates", "QTR": "Qatar Airways", "ETD": "Etihad", "SIA": "Singapore Airlines", "THY": "Turkish Airlines",
    "BAW": "British Airways", "DLH": "Lufthansa", "AFR": "Air France", "FDB": "flydubai", "ABY": "Air Arabia",
    "OMA": "Oman Air", "GFA": "Gulf Air", "SVA": "Saudia", "KAC": "Kuwait Airways", "THA": "Thai Airways",
    "MAS": "Malaysia Airlines", "CPA": "Cathay Pacific", "FDX": "FedEx", "UPS": "UPS", "BLX": "Blue Dart",
}

_lock = threading.Lock()
_cache: dict = {"ts": 0.0, "data": None, "error": None}
_aircraft: dict[str, dict | None] = {}   # icao24 -> type info (None = unknown)
_routes: dict[str, dict | None] = {}     # callsign -> route info (None = unknown)
_pending: set[str] = set()
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="adsbdb")
_token: dict = {"value": None, "exp": 0.0}
# heading history per aircraft (one sample per OpenSky refresh) → holding-pattern detection near Delhi
_track: dict[str, deque] = {}
HUB = (28.56, 77.10)


def _turned(icao: str) -> float:
    """Total degrees turned across the recent heading samples (a holding pattern keeps turning)."""
    h = list(_track.get(icao, ()))
    tot = 0.0
    for (_, a), (_, b) in zip(h, h[1:]):
        d = abs(b - a) % 360
        tot += min(d, 360 - d)
    return tot


def _is_holding(f: dict) -> bool:
    h = _track.get(f["icao24"])
    if not h or len(h) < 4 or f["on_ground"] or (f["alt_ft"] or 99999) > 22000:
        return False
    if h[-1][0] - h[0][0] < 120:  # need at least 2 minutes of history
        return False
    return _haversine_km(f["lat"], f["lon"], *HUB) <= 70 and _turned(f["icao24"]) >= 300


def _get_json(url: str, headers: dict | None = None, timeout: float = 10) -> dict | None:
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def _opensky_headers() -> dict:
    """OAuth2 client-credentials (optional). Set OPENSKY_CLIENT_ID / OPENSKY_CLIENT_SECRET for 10x the free quota."""
    cid, secret = os.getenv("OPENSKY_CLIENT_ID"), os.getenv("OPENSKY_CLIENT_SECRET")
    if not cid or not secret:
        return {}
    if not _token["value"] or time.time() > _token["exp"] - 60:
        body = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": cid, "client_secret": secret}).encode()
        req = urllib.request.Request(
            "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token",
            data=body, headers={**UA, "Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=10) as r:
            tok = json.loads(r.read().decode("utf-8"))
        _token.update(value=tok["access_token"], exp=time.time() + int(tok.get("expires_in", 1800)))
    return {"Authorization": f"Bearer {_token['value']}"}


def _haversine_km(la1, lo1, la2, lo2) -> float:
    p1, p2 = math.radians(la1), math.radians(la2)
    dp, dl = p2 - p1, math.radians(lo2 - lo1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


# ---------------------------------------------------------------- enrichment (adsbdb)
def _lookup_aircraft(icao24: str) -> None:
    try:
        d = _get_json(f"https://api.adsbdb.com/v0/aircraft/{icao24}")
        a = (d or {}).get("response", {})
        a = a.get("aircraft") if isinstance(a, dict) else None
        _aircraft[icao24] = {"type": a.get("type"), "icao_type": a.get("icao_type"), "manufacturer": a.get("manufacturer"),
                             "registration": a.get("registration"), "owner": a.get("registered_owner"),
                             "photo": a.get("url_photo_thumbnail")} if a else None
    except Exception as e:  # leave uncached so it is retried later
        log.debug("adsbdb aircraft %s: %s", icao24, e)
    finally:
        _pending.discard("a:" + icao24)


def _airport(a: dict | None) -> dict | None:
    if not a:
        return None
    return {"iata": a.get("iata_code"), "icao": a.get("icao_code"), "name": a.get("name"), "city": a.get("municipality"),
            "lat": a.get("latitude"), "lon": a.get("longitude")}


def _lookup_route(callsign: str) -> None:
    try:
        d = _get_json(f"https://api.adsbdb.com/v0/callsign/{urllib.parse.quote(callsign)}")
        r = (d or {}).get("response", {})
        r = r.get("flightroute") if isinstance(r, dict) else None
        _routes[callsign] = {"flight": r.get("callsign_iata") or callsign, "airline": (r.get("airline") or {}).get("name"),
                             "origin": _airport(r.get("origin")), "destination": _airport(r.get("destination"))} if r else None
    except Exception as e:
        log.debug("adsbdb callsign %s: %s", callsign, e)
    finally:
        _pending.discard("r:" + callsign)


def _enrich_async(flights: list[dict], budget: int = 24) -> None:
    """Queue lookups for flights we know nothing about yet — closest-to-hub first, a few per refresh."""
    n = 0
    for f in flights:
        if n >= budget:
            break
        if f["icao24"] not in _aircraft and "a:" + f["icao24"] not in _pending:
            _pending.add("a:" + f["icao24"]); _pool.submit(_lookup_aircraft, f["icao24"]); n += 1
        cs = f["callsign"]
        if cs and cs not in _routes and "r:" + cs not in _pending:
            _pending.add("r:" + cs); _pool.submit(_lookup_route, cs); n += 1


def _decorate(f: dict) -> dict:
    ac = _aircraft.get(f["icao24"]) or {}
    rt = _routes.get(f["callsign"]) or {}
    feed_type, feed_reg = f.get("_type"), f.get("_reg")  # adsb.lol already knows type/registration
    f = {k: v for k, v in f.items() if not k.startswith("_")}
    out = {**f, "type": ac.get("icao_type") or ac.get("type") or feed_type, "type_full": ac.get("type"),
           "registration": ac.get("registration") or feed_reg,
           "airline": rt.get("airline") or AIRLINES.get((f["callsign"] or "")[:3]), "flight": rt.get("flight"),
           "origin": rt.get("origin"), "destination": rt.get("destination"), "eta": None, "eta_min": None,
           "holding": _is_holding(f)}
    dst = rt.get("destination")
    if dst and dst.get("lat") is not None and f["speed_kt"] and f["speed_kt"] > 60 and not f["on_ground"]:
        km = _haversine_km(f["lat"], f["lon"], dst["lat"], dst["lon"])
        mins = km / (f["speed_kt"] * 1.852) * 60 + 8  # + approach
        out["eta_min"] = round(mins)
        out["eta"] = (datetime.now(IST) + timedelta(minutes=mins)).strftime("%H:%M")
    return out


# ---------------------------------------------------------------- positions (OpenSky, fallback community feeds)
# OpenSky blocks or stalls anonymous requests from cloud hosts (Render, AWS, ...). adsb.lol and adsb.fi are free,
# keyless community feeds (same readsb JSON) that work from the cloud; each serves 250 nm circles, so India is tiled.
# Cloud hosts share IPs, so either may answer HTTP 429: each circle tries adsb.lol, then adsb.fi, and a provider
# that rate-limits is skipped for the rest of the round. Whatever arrives is kept.
SOURCE = os.getenv("LIVE_FLIGHTS_SOURCE", "auto").lower()  # auto | opensky | adsblol (= community feeds)
ADSBLOL_POINTS = [(28.6, 77.1), (19.1, 72.9), (22.6, 88.4), (13.0, 77.6)]  # Delhi (demo hub) first
ADSBLOL_GAP_S = 1.5  # adsb.fi allows ~1 request/s
PROVIDERS = [
    ("adsb.lol", lambda p: f"https://api.adsb.lol/v2/point/{p[0]}/{p[1]}/250", "ac"),
    ("adsb.fi", lambda p: f"https://opendata.adsb.fi/api/v2/lat/{p[0]}/lon/{p[1]}/dist/250", "aircraft"),
]
SOURCES = {"opensky": "OpenSky Network (ADS-B) + adsbdb", "adsblol": "adsb.lol / adsb.fi (ADS-B) + adsbdb"}
SHORT = {"opensky": "OpenSky ADS-B", "adsblol": "Community ADS-B"}
_opensky_down_until = 0.0  # after an OpenSky failure in auto mode, use the community feeds for a while


def _fetch_point(url: str, key: str) -> list[dict]:
    d = _get_json(url, timeout=10) or {}
    return d.get(key) or []


def _fetch_adsblol() -> dict:
    seen: dict[str, dict] = {}
    ok, limited, errors = 0, set(), []
    for i, p in enumerate(ADSBLOL_POINTS):
        if i:
            time.sleep(ADSBLOL_GAP_S)
        res = None
        for name, url, key in PROVIDERS:
            if name in limited:
                continue
            res = _safe(_fetch_point, url(p), key)
            if res is not None:
                break
            errors.append(f"{name}: {_last_point_error[0]}")
            if "429" in _last_point_error[0]:
                limited.add(name)
        if res is None:
            if len(limited) == len(PROVIDERS):
                break  # every provider is rate-limiting us: stop this round, keep what we have
            continue
        ok += 1
        for a in res:
            lat, lon = a.get("lat"), a.get("lon")
            if lat is None or lon is None or a.get("hex") in seen:
                continue
            alt = a.get("alt_baro")
            on_ground = alt == "ground"
            alt_ft = None if on_ground or alt is None else (a.get("alt_geom") or alt)
            rate = a.get("baro_rate") if a.get("baro_rate") is not None else a.get("geom_rate")
            seen[a["hex"]] = {
                "icao24": a["hex"], "callsign": (a.get("flight") or "").strip(), "country": "", "lat": lat, "lon": lon,
                "alt_ft": round(alt_ft) if isinstance(alt_ft, (int, float)) else None, "on_ground": on_ground,
                "speed_kt": round(a["gs"]) if a.get("gs") is not None else None,
                "heading": round(a.get("track") or a.get("true_heading") or 0),
                "vrate_fpm": round(rate) if rate is not None else 0,
                "squawk": a.get("squawk"), "last_contact": time.time() - (a.get("seen_pos") or 0),
                "_type": a.get("t"), "_reg": a.get("r"),
            }
    if not ok:
        raise RuntimeError("community ADS-B feeds unreachable (" + "; ".join(dict.fromkeys(errors)) + ")")
    return {"time": time.time(), "flights": list(seen.values())}


_last_point_error: list[str] = [""]


def _safe(fn, *args):
    try:
        return fn(*args)
    except Exception as e:
        _last_point_error[0] = f"{e.__class__.__name__}: {e}"
        log.debug("%s%s: %s", fn.__name__, args, e)
        return None


def _fetch_any() -> tuple[str, dict]:
    """Return (source_key, data). In auto mode: OpenSky first, adsb.lol if it fails or was failing recently."""
    global _opensky_down_until
    if SOURCE == "adsblol" or (SOURCE == "auto" and time.time() < _opensky_down_until):
        return "adsblol", _fetch_adsblol()
    try:
        return "opensky", _fetch_states()
    except Exception as e:
        if SOURCE == "opensky":
            raise
        log.warning("OpenSky failed (%s); switching to adsb.lol for 10 min", e)
        _opensky_down_until = time.time() + 600
        try:
            return "adsblol", _fetch_adsblol()
        except Exception as e2:
            raise RuntimeError(f"OpenSky: {e.__class__.__name__}: {e} | {e2}") from e2


def _fetch_states() -> dict:
    q = urllib.parse.urlencode(BBOX)
    d = _get_json(f"https://opensky-network.org/api/states/all?{q}", headers=_opensky_headers(), timeout=8)
    if not d or "states" not in d:
        raise RuntimeError("OpenSky returned no data")
    flights = []
    for s in d.get("states") or []:
        lon, lat = s[5], s[6]
        if lat is None or lon is None:
            continue
        alt_m = s[13] if s[13] is not None else s[7]
        flights.append({
            "icao24": s[0], "callsign": (s[1] or "").strip(), "country": s[2], "lat": lat, "lon": lon,
            "alt_ft": round(alt_m * 3.28084) if alt_m is not None else None, "on_ground": bool(s[8]),
            "speed_kt": round(s[9] * 1.94384) if s[9] is not None else None,
            "heading": round(s[10]) if s[10] is not None else 0,
            "vrate_fpm": round(s[11] * 196.85) if s[11] is not None else 0,
            "squawk": s[14], "last_contact": s[4],
        })
    return {"time": d.get("time") or time.time(), "flights": flights}


def _refresh() -> None:
    """Runs in a background thread so a slow or blocked feed never stalls the API request."""
    try:
        src, data = _fetch_any()
        with _lock:
            _cache.update(data=data, ts=time.time(), error=None, source=src)
            t_now = data["time"] or time.time()
            for f in data["flights"]:
                if not f["on_ground"]:
                    _track.setdefault(f["icao24"], deque(maxlen=8)).append((t_now, f["heading"] or 0))
    except Exception as e:  # rate-limited / offline: keep serving last good data
        with _lock:
            _cache["error"] = str(e) or e.__class__.__name__
            _cache["ts"] = time.time() - TTL + 15  # retry in ~15 s, not on every request
        log.warning("Live flights fetch failed: %s", e)
    finally:
        with _lock:
            _cache["refreshing_since"] = 0.0
        _first_done.set()


_first_done = threading.Event()


def get_live_flights(force: bool = False) -> dict:
    with _lock:
        stale = time.time() - _cache["ts"] >= TTL or _cache["data"] is None and _cache["error"] is None
        busy = time.time() - (_cache.get("refreshing_since") or 0) < 60  # a refresh stuck >60 s is abandoned
        if (stale or force) and not busy:
            _cache["refreshing_since"] = time.time()
            threading.Thread(target=_refresh, daemon=True, name="live-flights").start()
    if _cache["data"] is None:
        _first_done.wait(timeout=15)  # first call: wait briefly for initial data instead of returning empty
    with _lock:
        data = _cache["data"] or {"time": None, "flights": []}
        src = _cache.get("source") or ("adsblol" if SOURCE == "adsblol" or time.time() < _opensky_down_until else "opensky")
    flights = data["flights"]
    # enrich airborne aircraft near the DEL hub first (that is where the demo storm sits)
    _enrich_async(sorted([f for f in flights if not f["on_ground"]], key=lambda f: _haversine_km(f["lat"], f["lon"], 28.56, 77.10)))
    out = [_decorate(f) for f in flights]
    return {
        "source": SOURCES[src], "source_short": SHORT[src],
        "authenticated": bool(os.getenv("OPENSKY_CLIENT_ID")),
        "time": data["time"], "fetched_ago_s": round(time.time() - _cache["ts"]) if _cache["data"] else None,
        "stale": _cache["error"] is not None, "error": _cache["error"],
        "count": len(out), "airborne": sum(1 for f in out if not f["on_ground"]),
        "enriched": sum(1 for f in out if f["type"] or f["origin"]), "flights": out,
        # flight-status signal from real data: aircraft circling near Delhi (airport congestion / flow control)
        "holding": [{"callsign": f["callsign"] or f["icao24"], "alt_ft": f["alt_ft"], "turned_deg": round(_turned(f["icao24"]))}
                    for f in out if f["holding"]],
    }


def near(flights: list[dict], lat: float, lon: float, km: float) -> list[dict]:
    return [f for f in flights if _haversine_km(f["lat"], f["lon"], lat, lon) <= km]
