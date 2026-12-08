"""AEGIS — FastAPI application: REST + WebSocket API, feed loop, agent orchestration."""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from . import auth, delivery, insights
from . import graph as graph_mod
from .agents import critic, crowd, helpdesk, passenger, replanner, sentinel
from .bus import bus
from .config import settings
from .db import get_db
from .llm import llm
from .sim import feeds, live_air
from .twin import init_twin, twin

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("aegis")


async def feed_loop() -> None:
    """Every 2 s: weather + asset telemetry tick → Sentinel rule layer → orchestrator."""
    while True:
        try:
            feeds.weather_tick(twin)
            readings = feeds.asset_tick(twin)
            feeds.status_tick(twin)
            for sig in sentinel.detect(twin):
                graph_mod.get_orchestrator().on_signal(sig)
            twin.predictions = sentinel.predict(twin)
            replanner.gate_reopening(twin, graph_mod.get_orchestrator())
            bus.emit("tick", {"sim_now": twin.sim_now(), "rate": twin.rate, "paused": twin.paused_at is not None,
                              "assets": readings, "weather": twin.weather, "kpis": twin.kpis(),
                              "predictions": twin.predictions}, keep=False)
        except Exception as e:  # never let the loop die
            log.exception("feed loop error: %s", e)
        await asyncio.sleep(2.0)


async def live_weather_refresh() -> None:
    while True:
        data = await asyncio.to_thread(feeds.fetch_live_weather)
        log.info("live weather refresh: %s", "ok (" + ", ".join(data) + ")" if data else "unavailable, retry in 60 s")
        if data:
            twin.weather_live = data
            twin.weather_source = "open-meteo (live)"
        else:
            # keep the last good live reading if we have one; retry soon instead of waiting 10 minutes
            if not twin.weather_live:
                twin.weather_source = "simulated baseline"
        await asyncio.sleep(600 if data else 60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    bus.attach_loop(asyncio.get_running_loop())
    get_db()
    init_twin(persist=True)
    graph_mod.reset_orchestrator()
    log.info("AEGIS up · orchestrator=%s · gemini=%s · db=%s", graph_mod.get_orchestrator().kind, llm.enabled,
             get_db().kind)
    if settings.auth_enabled and auth.USING_DEMO_USERS:
        log.warning("Sign-in uses the public demo accounts (controller/controller, supervisor/supervisor). "
                    "Set AEGIS_USERS before sharing this server.")
    tasks = [asyncio.create_task(feed_loop()), asyncio.create_task(live_weather_refresh())]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="AEGIS — Disruption Recovery & Asset Response Orchestrator", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=False,
                   allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """S8: the API is never framed, sniffed or cached; HTTPS is remembered by the browser."""
    resp = await call_next(request)
    h = resp.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "no-referrer")
    h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.url.path.startswith("/api/"):
        # (not on /docs: the API explorer loads its own scripts)
        h.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        h.setdefault("Cache-Control", "no-store")
    return resp


def _404(what: str):
    raise HTTPException(status_code=404, detail=f"{what} not found")


# ----------------------------------------------------------------------------- guardrails: rate limits, request bodies

_hits: dict[str, deque] = defaultdict(deque)
_hits_lock = threading.Lock()


def limit(bucket: str, n: int, per: float = 60.0):
    """Dependency: at most n requests per `per` seconds per client IP in this bucket. Used on the public traveller
    endpoints (anyone with a PNR), sign-in, and calls that cost money (Gemini, speech)."""
    # shortcut: in memory and per process, and trusts X-Forwarded-For (Render's proxy sets it);
    # move to a gateway or a Redis limiter when running several workers or behind an untrusted proxy
    def dep(request: Request) -> None:
        fwd = request.headers.get("x-forwarded-for")
        ip = fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?")
        now = time.monotonic()
        with _hits_lock:
            q = _hits[f"{bucket}:{ip}"]
            while q and now - q[0] > per:
                q.popleft()
            if len(q) >= n:
                raise HTTPException(429, "Too many requests. Please wait a minute and try again.")
            q.append(now)

    return dep


PNR_READ = Depends(limit("pnr_read", 120))   # the traveller page polls about 26 times a minute
PNR_WRITE = Depends(limit("pnr_write", 30))
AI = Depends(limit("ai", 20))                # each call can be a paid Gemini request
STAFF = Depends(auth.require("viewer"))      # traveller names, PNRs, needs, contacts: staff only

LANGS = Literal["en", "hi", "ta", "te", "bn", "mr"]
Weight = Annotated[float, Field(ge=0, le=100)]


class LoginBody(BaseModel):
    username: str = Field("", max_length=64)
    password: str = Field("", max_length=256)


class DecisionBody(BaseModel):
    action: Literal["approve", "modify", "reject"]
    plan_id: str | None = Field(None, max_length=40)
    reason: str | None = Field(None, max_length=500)
    protect: list[Annotated[str, Field(max_length=20)]] = Field(default_factory=list, max_length=50)
    weights: dict[Literal["cost", "passengers", "ops", "co2"], Weight] | None = None
    # A10: number of the written line-clear authority (T/369(3b)) issued for manual working
    authority_ref: str | None = Field(None, min_length=3, max_length=40, pattern=r"^[A-Za-z0-9/()\- ]+$")


class QuestionBody(BaseModel):
    question: str = Field(..., min_length=1, max_length=500)


class ChoiceBody(BaseModel):
    action: Literal["accept", "option", "refund"]
    index: int = Field(0, ge=0, le=20)
    scope: Literal["me", "group"] = "me"


class NeedBody(BaseModel):
    need: str = Field(..., max_length=40)
    on: bool = True


class TextBody(BaseModel):
    text: str = Field(..., max_length=500)


class AssistantBody(BaseModel):
    pnr: str = Field(..., max_length=12)
    text: str = Field("", max_length=500)
    lang: LANGS | None = None


# ----------------------------------------------------------------------------- system

@app.get("/", include_in_schema=False)
def root():
    """Friendly landing page: this port is the API; the Control Tower UI runs on the frontend port."""
    from fastapi.responses import HTMLResponse

    ui = settings.portal_base
    return HTMLResponse(f"""<!doctype html><html><head><meta charset="utf-8"><title>AEGIS API</title>
<style>body{{font-family:system-ui,sans-serif;background:#0b1220;color:#e2e8f0;display:grid;place-items:center;height:100vh;margin:0}}
.c{{max-width:520px;padding:32px;border:1px solid #1e293b;border-radius:16px;background:#0f172a}}
a{{display:block;margin:10px 0;padding:12px 16px;border-radius:10px;background:#164e63;color:#cffafe;text-decoration:none;font-weight:600}}
a.s{{background:#1e293b;color:#cbd5e1;font-weight:500}}p{{color:#94a3b8}}</style></head><body><div class="c">
<h2>AEGIS backend is running ✓</h2>
<p>This port (8000) is the API used by the app. Open the Control Tower here:</p>
<a href="{ui}">▶ Open AEGIS Control Tower ({ui})</a>
<a class="s" href="{ui}/passenger">Traveller kiosk</a>
<a class="s" href="/docs">API documentation</a>
<a class="s" href="/api/health">Health check (JSON)</a>
</div></body></html>""")


TTS_VOICES = {"en": "en-IN-NeerjaNeural", "hi": "hi-IN-SwaraNeural", "ta": "ta-IN-PallaviNeural",
              "te": "te-IN-ShrutiNeural", "bn": "bn-IN-TanishaaNeural", "mr": "mr-IN-AarohiNeural"}
_tts_cache: dict[str, bytes] = {}


@app.post("/api/tts", dependencies=[Depends(limit("tts", 30))])
async def tts(body: dict = Body(...)):
    """Read a traveller message aloud in any of the 6 languages, for browsers without a voice for that language.
    Uses Microsoft's neural voices (edge-tts, no key). Returns audio/mpeg."""
    import hashlib

    from fastapi.responses import Response

    text = str(body.get("text") or "").strip()[:1500]
    voice = TTS_VOICES.get(body.get("lang") or "en")
    if not text or not voice:
        raise HTTPException(400, "text and a supported lang (en, hi, ta, te, bn, mr) are required")
    key = hashlib.sha256(f"{voice}|{text}".encode()).hexdigest()
    audio = _tts_cache.get(key)
    if audio is None:
        try:
            import edge_tts

            chunks = []
            async for c in edge_tts.Communicate(text, voice).stream():
                if c["type"] == "audio":
                    chunks.append(c["data"])
            audio = b"".join(chunks)
        except Exception as e:  # offline / service unavailable
            raise HTTPException(503, f"speech service unavailable: {e}")
        if not audio:
            raise HTTPException(503, "speech service returned no audio")
        if len(_tts_cache) > 200:
            _tts_cache.clear()
        _tts_cache[key] = audio
    return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "max-age=3600"})


@app.get("/api/health")
def health():
    return {"ok": True, "orchestrator": graph_mod.get_orchestrator().kind, "llm": llm.status(), "db": get_db().kind,
            "sim_now": twin.sim_now()}


# ----------------------------------------------------------------------------- sign-in

@app.post("/api/auth/login", dependencies=[Depends(limit("login", 10))])
def auth_login(body: LoginBody):
    user = auth.login(body.username.strip(), body.password)
    if not user:
        raise HTTPException(401, "Wrong username or password.")
    twin.log(f"human:{auth.actor(user)}", "signed_in", {"role": user["role"]})
    return {"token": auth.issue(user), "user": user}


@app.post("/api/auth/logout")
def auth_logout(user: dict = Depends(auth.require("viewer"))):
    """Sign out: the token is void from now on, even if someone copied it."""
    auth.revoke(user)
    twin.log(f"human:{auth.actor(user)}", "signed_out", {})
    return {"ok": True}


class RevokeBody(BaseModel):
    username: str = Field(..., min_length=1, max_length=40)


@app.post("/api/auth/revoke")
def auth_revoke(body: RevokeBody, user: dict = Depends(auth.require("supervisor"))):
    """Supervisor: end every open session of a user (lost device, end of shift)."""
    auth.revoke_all(body.username)
    twin.log(f"human:{auth.actor(user)}", "sessions_revoked", {"username": body.username})
    return {"ok": True}


@app.get("/api/auth/me")
def auth_me(authorization: str | None = Header(default=None)):
    """Who is signed in. Lists the built-in demo accounts (never passwords) only while they are the active users."""
    demo = settings.auth_enabled and auth.USING_DEMO_USERS
    return {"user": auth.public(auth.current_user(authorization)), "auth_enabled": settings.auth_enabled,
            "demo_users": [{"username": u["username"], "role": u["role"], "name": u["name"]} for u in auth.USERS.values()] if demo else []}


@app.get("/api/state", dependencies=[STAFF])
def state():
    snap = twin.snapshot()
    snap["llm"] = llm.status()
    snap["orchestrator"] = graph_mod.get_orchestrator().kind
    snap["handoffs"] = helpdesk.counts(twin)
    snap["traces"] = list(bus.traces)[-150:]
    snap["conflicts"] = insights.conflicts(twin)
    return snap


@app.get("/api/graph")
def graph_diagram():
    return {"mermaid": graph_mod.get_orchestrator().runner.mermaid(), "kind": graph_mod.get_orchestrator().kind}


@app.post("/api/reset")
def reset(user: dict = Depends(auth.require("supervisor"))):
    with twin.lock:
        init_twin(persist=True)
        bus.reset()
        graph_mod.reset_orchestrator()
    twin.log(f"human:{auth.actor(user)}", "day_reset", {})
    bus.emit("reset", {"sim_now": twin.sim_now()})
    return {"ok": True}


@app.post("/api/clock")
def clock(body: dict = Body(...), _user: dict = Depends(auth.require("controller"))):
    a = body.get("action")
    if a == "pause":
        twin.pause()
    elif a == "resume":
        twin.resume()
    elif a == "rate":
        twin.set_rate(float(body.get("rate", settings.sim_rate)))
    return {"sim_now": twin.sim_now(), "rate": twin.rate, "paused": twin.paused_at is not None}


# ----------------------------------------------------------------------------- scenarios / feeds

@app.get("/api/scenarios")
def scenarios():
    return {"scenarios": {k: {"title": v["title"], "kind": v["kind"]} for k, v in feeds.SCENARIOS.items()},
            "updates": {k: {"title": v["title"]} for k, v in feeds.UPDATES.items()}}


def _open_incident(key: str) -> dict | None:
    """The newest disruption for this sentinel key that is still in progress (asset ones end when repaired)."""
    for d in sorted(twin.disruptions.values(), key=lambda d: -(d.get("detected_ts") or 0)):
        if d.get("key") != key or d.get("status") in ("resolved", "rejected"):
            continue
        wo = twin.work_orders.get(d.get("work_order") or "")
        if d.get("kind") == "asset" and wo and wo.get("status") == "resolved":
            continue
        return d
    return None


@app.post("/api/scenarios/{name}/inject")
def inject(name: str, user: dict = Depends(auth.require("controller"))):
    if name not in feeds.SCENARIOS:
        _404("scenario")
    sc = feeds.SCENARIOS[name]
    key = sc.get("key") or (f"weather:{sc['station']}" if sc["kind"] == "weather" else f"asset:{sc['asset']}")
    # One incident per failed asset / storm: while it is still open, a repeat injection would be a duplicate.
    open_d = _open_incident(key)
    if open_d:
        state = {"awaiting_approval": "waiting for your approval", "recovering": "plan running"}.get(
            open_d.get("status"), open_d.get("status", "").replace("_", " "))
        hint = ("Mark its work order repaired in Work orders" if open_d.get("kind") == "asset"
                else "Update it with Storm clears early or Storm lasts longer")
        raise HTTPException(409, f"This event is already open ({open_d['id']}, {state}). "
                                 f"{hint}, or ask a supervisor to Reset the day.")
    # previous incident on this asset is finished → close it and let the Sentinel detect a fresh failure
    for d in twin.disruptions.values():
        if d.get("key") == key and d.get("status") not in ("resolved", "rejected"):
            d["status"] = "resolved"
            bus.emit("disruption", twin.disruption_summary(d))
    twin.active_keys.discard(key)
    out = feeds.inject(twin, name)
    twin.log(f"human:{auth.actor(user)}", "scenario_injected", {"scenario": name})
    bus.trace("Simulator", f"Feed perturbation injected: {out['title']} — Sentinel will detect it from the stream")
    return out


@app.post("/api/updates/{name}")
def update(name: str, user: dict = Depends(auth.require("controller"))):
    if name not in feeds.UPDATES:
        _404("update")
    try:
        out = replanner.apply_update(twin, graph_mod.get_orchestrator(), name)
        twin.log(f"human:{auth.actor(user)}", "new_information", {"update": name})
        return out
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@app.get("/api/weather")
def weather():
    return {"weather": twin.weather, "source": twin.weather_source}


@app.get("/api/live-flights")
async def live_flights():
    """Real aircraft over India right now (OpenSky ADS-B), enriched with type + route (adsbdb).
    For each active weather disruption, also lists the real aircraft inside its storm cell."""
    data = await asyncio.to_thread(live_air.get_live_flights)
    stations = twin.world["stations"]
    cells = []
    for d in twin.disruptions.values():
        if (d.get("kind") == "weather" or d.get("profile") == "air_closure") and d.get("status") not in ("resolved", "rejected")                 and d.get("station") in stations:
            s = stations[d["station"]]
            inside = live_air.near(data["flights"], s["lat"], s["lon"], 80)
            cells.append({"disruption_id": d["id"], "station": d["station"], "radius_km": 80,
                          "airborne": [f["callsign"] or f["icao24"] for f in inside if not f["on_ground"]],
                          "on_ground": sum(1 for f in inside if f["on_ground"])})
    return {**data, "storm_cells": cells}


# ----------------------------------------------------------------------------- disruptions & plans

@app.get("/api/disruptions", dependencies=[STAFF])
def disruptions():
    return [twin.disruption_summary(d) for d in twin.disruptions.values()]


@app.get("/api/disruptions/{did}", dependencies=[STAFF])
def disruption(did: str):
    d = twin.disruptions.get(did) or _404("disruption")
    im = d.get("impact") or {}
    return {**twin.disruption_summary(d), "impact": {k: v for k, v in im.items() if k != "baseline"} | (
        {"baseline": im["baseline"]["kpis"], "baseline_label": im["baseline"]["label"]} if im else {}),
            "headline": d.get("headline"), "rules": d.get("rules"), "readings": d.get("readings")}


@app.get("/api/disruptions/{did}/plans", dependencies=[STAFF])
def plans(did: str):
    if did not in twin.disruptions:
        _404("disruption")
    return graph_mod.plans_payload(did)


@app.get("/api/disruptions/{did}/report.md", dependencies=[STAFF])
def incident_report(did: str):
    """Post-incident report (Markdown): what was detected, the plans weighed, the one carried out, who was told."""
    from fastapi.responses import Response

    if did not in twin.disruptions:
        _404("disruption")
    return Response(insights.report_markdown(twin, did), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=aegis_report_{did}.md"})


class WhatIfBody(BaseModel):
    duration: int = Field(..., ge=15, le=600)


@app.post("/api/disruptions/{did}/whatif", dependencies=[STAFF, Depends(limit("whatif", 20))])
def what_if(did: str, body: WhatIfBody):
    """Score the recovery strategies for a different outage length. Nothing is stored; nothing can be approved."""
    d = twin.disruptions.get(did) or _404("disruption")
    if d.get("start") is None or not d.get("est_duration"):
        raise HTTPException(409, "AEGIS is still classifying this event; try again in a few seconds.")
    try:
        return insights.what_if(twin, did, body.duration)
    except RuntimeError as e:  # the live state changed under the run (dict resized); a retry sees the new state
        raise HTTPException(409, f"The network changed during the what-if run, try again ({e}).")


@app.get("/api/plans/compare", dependencies=[STAFF])
def compare_plans(a: str, b: str):
    if a not in twin.plans or b not in twin.plans:
        _404("plan")
    return insights.plan_diff(twin, a, b)


@app.get("/api/plans/{pid}", dependencies=[STAFF])
def plan(pid: str):
    p = twin.plans.get(pid) or _404("plan")
    trips = twin.world["trips"]
    est = [{"id": tid, "number": trips[tid]["number"], "mode": trips[tid]["mode"], "origin": trips[tid]["origin"], "dest": trips[tid]["dest"],
            "sched_dep": trips[tid]["sched_dep"], "est_dep": e["dep"], "delay": round(e.get("delay", 0)), "status": e["status"]}
           for tid, e in sorted(p["est"].items(), key=lambda kv: trips[kv[0]]["sched_dep"])]
    return {k: v for k, v in p.items() if k not in ("assignments", "est")} | {
        "schedule": est, "assignments_sample": p["assignments"][:50], "assignments_total": len(p["assignments"])}


@app.post("/api/disruptions/{did}/decision")
def decide(did: str, body: DecisionBody, user: dict = Depends(auth.require("controller"))):
    """body: {action: approve|modify|reject, plan_id?, reason?, protect?: [trip ids], weights?: {...}}
    The approver recorded in the audit trail is the signed-in user, never a name sent by the browser.
    Rejecting every plan (handing the event to manual control) needs a supervisor."""
    if did not in twin.disruptions:
        _404("disruption")
    if body.action == "approve" and body.plan_id not in twin.plans:
        raise HTTPException(400, "plan_id required for approve")
    # a plan from another event (or an older revision) must never be executed against this one
    if body.action == "approve" and body.plan_id not in (twin.disruptions[did].get("pending_plans") or []):
        raise HTTPException(409, "That plan is not one of the plans waiting for approval on this event.")
    if body.action == "reject" and auth.RANK[user["role"]] < auth.RANK["supervisor"]:
        raise HTTPException(403, "Only a supervisor can reject every plan and hand the event to manual control.")
    try:
        status = graph_mod.get_orchestrator().decide(did, {**body.model_dump(exclude_none=True),
                                                           "controller": auth.actor(user), "role": user["role"]})
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"ok": True, "status": status}


@app.post("/api/disruptions/{did}/ask")
def ask(did: str, body: QuestionBody, user: dict = Depends(auth.require("viewer"))):
    if did not in twin.disruptions:
        _404("disruption")
    ans, src = critic.answer_question(twin, did, body.question)
    twin.log(f"human:{auth.actor(user)}", "asked_explainer", {"q": body.question, "a": ans[:400]}, did)
    return {"answer": ans, "source": src}


# ----------------------------------------------------------------------------- work orders

@app.get("/api/workorders", dependencies=[STAFF])
def work_orders():
    return sorted(twin.work_orders.values(), key=lambda w: -w["created_ts"])


@app.post("/api/workorders/{wid}/status")
def wo_status(wid: str, body: dict = Body(...), user: dict = Depends(auth.require("controller"))):
    wo = twin.work_orders.get(wid) or _404("work order")
    st = body.get("status")
    if st == "resolved":
        twin.log(f"human:{auth.actor(user)}", "work_order_marked_repaired", {"id": wid}, wo["disruption_id"])
        return replanner.work_order_resolved(twin, graph_mod.get_orchestrator(), wid)
    if st not in ("assigned", "en_route", "in_progress"):
        raise HTTPException(400, "bad status")
    wo["status"] = st
    twin.log("field:maintenance", f"work_order_{st}", {"id": wid}, wo["disruption_id"])
    bus.emit("work_order", wo)
    return wo


# ----------------------------------------------------------------------------- notifications / passengers

@app.get("/api/notifications")
def notifications(limit: int = 200, disruption_id: str | None = None, lang: str | None = None,
                  category: str | None = None, channel: str | None = None, q: str | None = None,
                  _user: dict = Depends(auth.require("viewer"))):
    # names, PNRs, phone numbers and emails: staff only
    rows = _filter_notifications(disruption_id, lang, category, channel, q)
    return {"total": len(twin.notifications), "matched": len(rows), "items": rows[:max(0, min(limit, 1000))]}


def _filter_notifications(disruption_id=None, lang=None, category=None, channel=None, q=None) -> list[dict]:
    """Newest first. `q` matches PNR, passenger name or passenger id (case-insensitive)."""
    ql = (q or "").strip().lower()
    return [n for n in reversed(twin.notifications)
            if (not disruption_id or n["disruption_id"] == disruption_id) and (not lang or n["lang"] == lang)
            and (not category or n["category"] == category) and (not channel or n["channel"] == channel)
            and (not ql or ql in n["pnr"].lower() or ql in n["name"].lower() or ql in n["pax_id"].lower())]


@app.get("/api/notifications/summary", dependencies=[STAFF])
def notifications_summary(disruption_id: str | None = None):
    """Who was told, who has answered on the self-service page, who is still waiting; by language and channel."""
    return insights.notification_summary(twin, disruption_id)


class RemindBody(BaseModel):
    disruption_id: str | None = Field(None, max_length=40)


@app.post("/api/notifications/remind")
def notifications_remind(body: RemindBody, user: dict = Depends(auth.require("controller"))):
    """Send one reminder to every notified traveller who hasn't answered yet (priority passengers first)."""
    if body.disruption_id and body.disruption_id not in twin.disruptions:
        _404("disruption")
    return insights.send_reminders(twin, body.disruption_id, auth.actor(user))


@app.get("/api/conflicts", dependencies=[STAFF])
def conflicts():
    return insights.conflicts(twin)


@app.get("/api/delivery")
def delivery_status():
    """Whether real SMS/WhatsApp delivery to the demo phone is configured (never returns the full number)."""
    return delivery.status()


@app.post("/api/notifications/{nid}/send-live")
def send_live(nid: str, user: dict = Depends(auth.require("controller"))):
    """Send this notification's real text to the configured demo phone."""
    n = next((x for x in reversed(twin.notifications) if x["id"] == nid), None) or _404("notification")
    if not delivery.status()["configured"]:
        raise HTTPException(409, "Real delivery isn't set up. Add the Twilio settings and DEMO_RECIPIENT to backend/.env.")
    res = delivery.deliver_notification(n, n.get("disruption_id"))
    twin.log(f"human:{auth.actor(user)}", "sent_to_demo_phone", {"notification": nid, "pnr": n["pnr"], "status": res["status"]},
             n.get("disruption_id"))
    if res["status"] != "sent":
        raise HTTPException(502, f"Delivery failed: {res.get('error')}")
    return res


@app.get("/api/notifications.csv")
def notifications_csv(disruption_id: str | None = None, lang: str | None = None, category: str | None = None,
                      channel: str | None = None, q: str | None = None, _user: dict = Depends(auth.require("viewer"))):
    """Full outbox as a CSV (opens in Excel) — proof of who was told what, when, on which channel."""
    import csv
    import io
    from datetime import datetime

    from fastapi.responses import Response

    buf = io.StringIO()
    cols = ["sent_at", "disruption_id", "revision", "pnr", "pax_id", "name", "tier", "priority", "channel", "to",
            "lang", "category", "status", "content"]
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for n in _filter_notifications(disruption_id, lang, category, channel, q):
        w.writerow({**n, "sent_at": datetime.fromtimestamp(n["ts"]).strftime("%Y-%m-%d %H:%M:%S")})
    # BOM so Excel shows Hindi/Tamil/... correctly
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=aegis_notifications.csv"})


@app.get("/api/passengers/{pnr}", dependencies=[PNR_READ])
def passenger_view(pnr: str):
    try:
        return passenger.view(twin, pnr)
    except KeyError:
        _404("PNR")


@app.get("/api/passengers/{pnr}/options", dependencies=[PNR_READ])
def passenger_options(pnr: str):
    if pnr.upper() not in twin.pnr_idx:
        _404("PNR")
    return passenger.options(twin, pnr)


@app.post("/api/passengers/{pnr}/choice", dependencies=[PNR_WRITE])
def passenger_choice(pnr: str, body: ChoiceBody):
    if pnr.upper() not in twin.pnr_idx:
        _404("PNR")
    try:
        return passenger.choose(twin, pnr, body.model_dump())
    except ValueError as e:
        _refused(e)


def _refused(e: ValueError):
    """409 with a code the traveller page can translate."""
    raise HTTPException(409, {"code": getattr(e, "code", None), "message": str(e)})


@app.post("/api/passengers/{pnr}/needs", dependencies=[PNR_WRITE])
def passenger_needs(pnr: str, body: NeedBody):
    """body: {need: wheelchair|medical|pet_in_cabin|pet_in_hold, on: bool}. Self-declared; staff check it at the airport."""
    if pnr.upper() not in twin.pnr_idx:
        _404("PNR")
    try:
        return passenger.declare_need(twin, pnr, body.need, body.on)
    except ValueError as e:
        _refused(e)


# ----------------------------------------------------------------------------- help desk (talk to a person)

@app.get("/api/passengers/{pnr}/handoff", dependencies=[PNR_READ])
def handoff_view(pnr: str):
    if pnr.upper() not in twin.pnr_idx:
        _404("PNR")
    return helpdesk.current(twin, pnr)


@app.post("/api/passengers/{pnr}/handoff", dependencies=[PNR_WRITE])
def handoff_start(pnr: str, body: dict = Body(...)):
    """body: {lang, chat: [{who: me|bot, text}]}. Hands the chat with the assistant over to a person."""
    if pnr.upper() not in twin.pnr_idx:
        _404("PNR")
    return helpdesk.start(twin, pnr, body.get("lang"), body.get("chat"))


@app.post("/api/passengers/{pnr}/handoff/message", dependencies=[PNR_WRITE])
def handoff_message(pnr: str, body: TextBody):
    if pnr.upper() not in twin.pnr_idx:
        _404("PNR")
    try:
        return helpdesk.traveller_message(twin, pnr, body.text)
    except ValueError as e:
        _refused(e)


@app.post("/api/passengers/{pnr}/handoff/close", dependencies=[PNR_WRITE])
def handoff_leave(pnr: str):
    h = helpdesk.current(twin, pnr)
    if not h:
        _404("Chat")
    helpdesk.close(twin, h["id"], "traveller", f"passenger:{pnr.upper()}")
    return helpdesk.current(twin, pnr)


@app.get("/api/handoffs")
def handoffs(_user: dict = Depends(auth.require("viewer"))):
    return helpdesk.queue(twin)


@app.post("/api/handoffs/{hid}/{action}")
def handoff_act(hid: str, action: str, body: dict = Body(default={}), user: dict = Depends(auth.require("controller"))):
    """action: reply (body: {text}) or close."""
    if hid not in twin.handoffs or action not in ("reply", "close"):
        _404("Chat")
    try:
        if action == "reply":
            helpdesk.reply(twin, hid, body.get("text"), user["name"], f"human:{auth.actor(user)}")
        else:
            helpdesk.close(twin, hid, "staff", f"human:{auth.actor(user)}")
    except ValueError as e:
        raise HTTPException(409, str(e))
    return helpdesk.queue(twin)


@app.post("/api/assistant", dependencies=[AI])
def assistant(body: AssistantBody):
    pnr = body.pnr.upper()
    if pnr not in twin.pnr_idx:
        _404("PNR")
    return passenger.assistant(twin, pnr, body.text, body.lang)


@app.post("/api/transcribe", dependencies=[AI])
def transcribe(body: dict = Body(...)):
    """Voice input fallback: a short WAV recording from the traveller page → text (Gemini speech-to-text)."""
    import base64

    names = {"en": "English (India)", "hi": "Hindi", "ta": "Tamil", "te": "Telugu", "bn": "Bengali", "mr": "Marathi"}
    raw = str(body.get("audio_base64") or "")
    if not raw:
        raise HTTPException(400, "audio_base64 required")
    if len(raw) > 8_200_000:  # check before decoding: base64 of the 6 MB cap below
        raise HTTPException(413, "recording too long; keep it under 20 seconds")
    audio = base64.b64decode(raw.split(",")[-1])
    if len(audio) > 6_000_000:
        raise HTTPException(413, "recording too long; keep it under 20 seconds")
    text, src = llm.transcribe(audio, body.get("mime") or "audio/wav", names.get(body.get("lang") or "en", "English"))
    if text is None:
        raise HTTPException(503, "Speech recognition is unavailable right now (Gemini not reachable). Please type your question.")
    return {"text": text, "source": src}


@app.get("/api/sample-pnrs", dependencies=[PNR_READ])
def sample_pnrs():
    """Affected PNRs for the demo (one per language/category where possible)."""
    out, seen = [], set()
    for n in reversed(twin.notifications):
        key = (n["lang"], n["category"])
        if key in seen:
            continue
        seen.add(key)
        out.append({"pnr": n["pnr"], "name": n["name"], "lang": n["lang"], "category": n["category"]})
        if len(out) >= 12:
            break
    if not out:
        for b in list(twin.world["bookings"].values())[:6]:
            p = twin.world["passengers"][b["pax_id"]]
            out.append({"pnr": b["pnr"], "name": p["name"], "lang": p["lang"], "category": "none"})
    return out


# ----------------------------------------------------------------------------- crowd / audit / kpis

@app.get("/api/crowd", dependencies=[STAFF])
def crowd_zones():
    return crowd.zones(twin)


@app.post("/api/crowd/analyze")
def crowd_analyze(body: dict = Body(...), _user: dict = Depends(auth.require("controller"))):
    if not body.get("image_base64"):
        raise HTTPException(400, "image_base64 required")
    if len(str(body["image_base64"])) > 14_000_000:  # ~10 MB image
        raise HTTPException(413, "image too large; send a frame under 10 MB")
    data, src = crowd.analyze(body["image_base64"], body.get("mime", "image/jpeg"), body.get("zone", "camera"))
    data = crowd.record_camera(twin, body.get("zone", "camera"), data)
    bus.trace("Vision", f"{body.get('zone', 'camera')}: ~{data.get('people_count')} people, density {data.get('density')} — "
                        f"{data.get('recommendation')}", source=src)
    return {**data, "source": src}


@app.post("/api/crowd/reroute")
def crowd_reroute(body: dict = Body(...), _user: dict = Depends(auth.require("controller"))):
    """Vision agent action: send passengers from a crowded zone to its alternative (push + PA)."""
    try:
        return crowd.reroute(twin, body.get("zone", ""))
    except KeyError:
        raise HTTPException(400, f"no alternative configured for zone {body.get('zone')!r}")


@app.get("/api/audit")
def audit(limit: int = 300, _user: dict = Depends(auth.require("viewer"))):
    return list(reversed(twin.audit))[:max(0, min(limit, 2000))]


@app.get("/api/kpis")
def kpis():
    return twin.kpis()


@app.get("/api/selfservice", dependencies=[STAFF])
def selfservice():
    return list(twin.selfservice_events)


# ----------------------------------------------------------------------------- websocket

@app.websocket("/ws")
async def ws(websocket: WebSocket):
    # the stream carries traveller names, PNRs and contacts: the first message must be a valid sign-in token
    # (sent as a message, not in the URL, so it never lands in access logs)
    await websocket.accept()
    try:
        token = await asyncio.wait_for(websocket.receive_text(), timeout=10)
    except Exception:
        await websocket.close(code=4401)
        return
    if not auth.current_user(f"Bearer {token}" if token else None):
        await websocket.close(code=4401)
        return
    bus.connect(websocket)
    try:
        await websocket.send_json({"type": "hello", "ts": time.time(), "payload": {"sim_now": twin.sim_now()}})
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_json({"type": "pong", "ts": time.time(), "payload": {}})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        bus.disconnect(websocket)
