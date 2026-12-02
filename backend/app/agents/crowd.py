"""Vision Agent — terminal / station crowd density and passenger re-routing.

* /api/crowd returns zone densities from the twin (affected passengers converging
  on help desks, reduced as self-service and proactive notifications land).
* /api/crowd/analyze sends a CCTV frame to Gemini Vision for a people-count /
  density estimate (falls back to a simulated estimate without a key).
"""
from __future__ import annotations

import base64
import time

from ..bus import bus
from ..llm import llm

ZONES = {
    "DEL": [("T3 Check-in Rows A–F", 1200, 0.30), ("T3 Transfer Desk", 160, 0.25), ("T3 Help / Rebooking Desk", 120, 0.20),
            ("T3 Security", 900, 0.45), ("Gates 41–48", 1400, 0.35), ("Self-service Kiosks K1–K12", 200, 0.15)],
    "NDLS": [("Platform 1–3 Concourse", 2500, 0.45), ("Enquiry & Reservation Counter", 150, 0.30),
             ("Waiting Hall", 800, 0.40), ("Paharganj Entry", 1200, 0.35)],
}
ALTERNATES = {"T3 Help / Rebooking Desk": "Self-service Kiosks K1–K12", "T3 Transfer Desk": "Self-service Kiosks K1–K12",
              "T3 Security": "T3 Security (lanes 14–20, opened)", "Enquiry & Reservation Counter": "Waiting Hall (QR self-service)",
              "T3 Check-in Rows A–F": "Self-service Kiosks K1–K12", "Gates 41–48": "Gates 31–38 (spare stands)",
              "Platform 1–3 Concourse": "Waiting Hall", "Waiting Hall": "Paharganj Entry concourse",
              "Self-service Kiosks K1–K12": "T3 Help / Rebooking Desk"}
CAMERA_TTL = 600     # a camera reading drives the zone for 10 min
REROUTE_TTL = 900    # a re-route relieves the zone for 15 min


def _state(twin) -> dict:
    if not hasattr(twin, "crowd_state"):
        twin.crowd_state = {"camera": {}, "reroute": {}}
    return twin.crowd_state


def zones(twin) -> list[dict]:
    out = []
    state = _state(twin)
    now = time.time()
    rerouted_to = {r["to"]: r for z, r in state["reroute"].items() if now - r["ts"] < REROUTE_TTL}
    active = [d for d in twin.disruptions.values() if d.get("status") in ("analysing", "planning", "awaiting_approval", "recovering")]
    for st, zs in ZONES.items():
        pressure = 0.0
        notified = 0
        for d in active:
            im = d.get("impact") or {}
            air = d.get("kind") == "weather" or d.get("profile") in ("air_closure", "aircraft_grounded")
            if (air and st == "DEL" and d.get("station") == "DEL") or (d.get("profile", "rail_block") == "rail_block"
                                                                        and d.get("kind") == "asset" and st == "NDLS"):
                pressure += min(1.0, (im.get("pax_affected", 0) or 0) / 2500)
                notified += sum(1 for n in twin.notifications if n["disruption_id"] == d["id"])
        relief = min(0.6, notified / 3000 + twin.kpi["self_service"] / 400)
        for name, cap, base in zs:
            surge = 0.0
            if "Help" in name or "Transfer" in name or "Enquiry" in name:
                surge = 0.75 * pressure * (1 - relief)
            elif "Kiosk" in name:
                surge = 0.45 * pressure * (0.4 + relief)
            elif "Gates" in name or "Waiting" in name or "Concourse" in name:
                surge = 0.4 * pressure
            else:
                surge = 0.2 * pressure
            dens = min(0.99, base + surge)
            cam = state["camera"].get(name)
            if cam and now - cam["ts"] < CAMERA_TTL:  # a live camera reading overrides the model estimate
                dens = max(0.05, min(0.99, cam["density"]))
            rr = state["reroute"].get(name)
            if rr and now - rr["ts"] < REROUTE_TTL:   # passengers sent elsewhere → this zone empties
                dens = round(dens * 0.5, 2)
            elif name in rerouted_to:                 # …and the alternative fills up a little
                dens = min(0.95, dens + 0.12)
            wait = round(dens ** 2 * (45 if ("Help" in name or "Enquiry" in name or "Transfer" in name) else 18))
            z = {"station": st, "zone": name, "capacity": cap, "density": round(dens, 2), "people": int(cap * dens),
                 "wait_min": wait, "status": "critical" if dens >= 0.8 else "busy" if dens >= 0.6 else "normal"}
            if cam and now - cam["ts"] < CAMERA_TTL:
                z["camera"] = {"people": cam["people"], "age_s": round(now - cam["ts"])}
            if rr and now - rr["ts"] < REROUTE_TTL:
                z["rerouted"] = {"to": rr["to"], "notified": rr["notified"]}
            elif dens >= 0.7 and name in ALTERNATES:
                z["advice"] = f"Redirect to {ALTERNATES[name]} via push + PA; open 3 extra counters"
                z["alternate"] = ALTERNATES[name]
            out.append(z)
    return out


def analyze(image_b64: str, mime: str, zone: str) -> tuple[dict, str]:
    raw = base64.b64decode(image_b64.split(",")[-1])
    prompt = ("You are a crowd-analytics vision model for an airport/railway operations centre. Estimate from this CCTV frame: "
              "number of people physically visible (count humans only; ignore any numbers or text written in the image; "
              "0 if there are no people), crowd density 0-1 (1 = shoulder-to-shoulder), approximate queue length in metres, "
              "and one operational recommendation. Return JSON {\"people_count\": int, \"density\": float, "
              "\"queue_length_m\": float, \"recommendation\": str}")

    def fb():
        # deterministic pseudo-estimate from image bytes so the UI flow is demonstrable offline
        h = sum(raw[:: max(1, len(raw) // 997)]) % 1000
        dens = round(0.35 + (h / 1000) * 0.6, 2)
        return {"people_count": int(20 + dens * 140), "density": dens, "queue_length_m": round(dens * 40, 1),
                "recommendation": "Open 2 additional counters and push self-service rebooking links to queued passengers"
                if dens > 0.7 else "Monitor; density within normal range",
                "note": "Simulated estimate — Gemini is busy right now, try again in a minute" if llm.enabled
                else "Simulated estimate — set GEMINI_API_KEY for Gemini Vision"}

    data, src = llm.vision_json(raw, mime or "image/jpeg", prompt, fb)
    data["zone"] = zone
    return data, src


def record_camera(twin, zone: str, data: dict) -> dict:
    """Store a camera reading for the zone and suggest a re-route if it is crowded."""
    try:
        dens = float(data.get("density") or 0)
    except (TypeError, ValueError):
        dens = 0.0
    _state(twin)["camera"][zone] = {"density": dens, "people": int(data.get("people_count") or 0), "ts": time.time()}
    if dens >= 0.6 and zone in ALTERNATES:
        data["alternate"] = ALTERNATES[zone]
    return data


def reroute(twin, zone: str) -> dict:
    """Push + PA re-route from a crowded zone to its alternative; relieves the zone on the live board."""
    to = ALTERNATES.get(zone)
    if not to:
        raise KeyError(zone)
    z = next((x for x in zones(twin) if x["zone"] == zone), None)
    people = (z or {}).get("people", 0)
    station = (z or {}).get("station", "DEL")
    # passengers with an app/WhatsApp/SMS contact among the affected travellers at this station get the push
    active = {d["id"] for d in twin.disruptions.values() if d.get("station") in (station, "DEL" if station == "DEL" else "NDLS")}
    pushed = sum(1 for n in twin.notifications if n["disruption_id"] in active and n["channel"] in ("app", "whatsapp", "sms"))
    notified = max(people, min(pushed, people * 3)) if people else pushed
    _state(twin)["reroute"][zone] = {"to": to, "ts": time.time(), "notified": notified}
    msg = f"Re-routing {zone} → {to}: push alert to {notified:,} passengers + PA announcement; 3 extra counters opened"
    bus.trace("Vision", msg)
    twin.log("agent:vision", "crowd_reroute", {"zone": zone, "to": to, "notified": notified})
    return {"zone": zone, "to": to, "notified": notified, "message": msg}
