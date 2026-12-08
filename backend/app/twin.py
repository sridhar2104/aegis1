"""Digital twin of the network: base schedule + applied recovery overlays + sim clock + live stores."""
from __future__ import annotations

import threading
import time
from collections import Counter, defaultdict, deque

from .config import settings
from .data.seed import generate_world
from .db import get_db
from .util import new_id, parse_hhmm


class Twin:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.reset()

    # ------------------------------------------------------------------ lifecycle
    def reset(self, seed: int | None = None, persist: bool = True) -> None:
        with self.lock:
            self.world = generate_world(seed if seed is not None else settings.seed)
            self.booking_idx = defaultdict(list)
            for b in self.world["bookings"].values():
                for lg in b["legs"]:
                    self.booking_idx[lg].append(b["id"])
            self.pnr_idx = {b["pnr"]: b["id"] for b in self.world["bookings"].values()}
            self.groups = defaultdict(list)           # group id -> booking ids of people travelling together
            for b in self.world["bookings"].values():
                if b.get("group"):
                    self.groups[b["group"]].append(b["id"])
            self.impact_issues: dict[str, dict] = {}  # disruption_id -> {booking id: issue}, to re-rank priorities
            self.handoffs: dict[str, dict] = {}       # help desk chats
            self.handoff_by_pnr: dict[str, str] = {}  # pnr -> latest chat
            self.t0 = time.time()
            self.sim_base = float(parse_hhmm(settings.sim_start))
            self.rate = settings.sim_rate
            self.paused_at: float | None = None
            # overlays: disruption_id -> {"trips": {tid: est}, "bookings": {bid: assignment}}
            self.overlays: dict[str, dict] = {}
            self.locked: dict[str, dict] = {}         # bid -> self-service choice (legs etc.)
            self.disruptions: dict[str, dict] = {}
            self.plans: dict[str, dict] = {}          # plan_id -> full plan (incl. heavy details)
            self.work_orders: dict[str, dict] = {}
            self.notifications: deque = deque(maxlen=20000)
            self.notif_by_pnr: dict[str, list] = defaultdict(list)
            self.audit: deque = deque(maxlen=2000)
            self.weather: dict[str, dict] = {}
            self.weather_source = "simulated baseline"
            self.weather_live = None
            self.weather_override: dict[str, dict] = {}
            # vision agent: latest camera reading per zone + active passenger re-routes
            self.crowd_state: dict[str, dict] = {"camera": {}, "reroute": {}}
            # flight / train status feed and injected status-feed scenarios
            self.status_override: dict[str, dict] = {}
            self.status_feed: list[dict] = []
            self.asset_modes: dict[str, dict] = {a["id"]: {"mode": "normal", "since": 0.0, "fault": None}
                                                 for a in self.world["assets"]}
            self.asset_hist: dict[str, deque] = {a["id"]: deque(maxlen=60) for a in self.world["assets"]}
            self.active_keys: set[str] = set()       # dedupe keys for sentinel ("weather:DEL")
            self.predicted: set[str] = set()         # assets with an early-failure warning already traced
            self.predictions: list[dict] = []        # latest Sentinel.predict() output, for the snapshot
            self.reserves_used: dict[str, dict] = {}   # disruption_id -> {"station/type family": n}
            self.spares_used: dict[str, str] = {}      # disruption_id -> standby aircraft registration
            self.kpi = {"decisions": 0, "decision_secs": [], "savings": 0.0, "notified": 0,
                        "self_service": 0, "reaccommodated": 0, "rebook_needed": 0}
            self.selfservice_events: deque = deque(maxlen=200)
        if persist:
            try:
                self._persist_seed()
            except Exception as e:  # persistence must never block the demo
                print("[twin] persistence skipped:", e)

    def _persist_seed(self) -> None:
        db = get_db()
        db.clear()
        w = self.world
        db.bulk_insert("stations", [{"id": s["id"], "name": s["name"], "kind": s["kind"], "lat": s["lat"], "lon": s["lon"]}
                                    for s in w["stations"].values()])
        db.bulk_insert("trips", [{"id": t["id"], "mode": t["mode"], "number": t["number"], "name": t["name"],
                                  "origin": t["origin"], "dest": t["dest"], "sched_dep": t["sched_dep"],
                                  "sched_arr": t["sched_arr"], "vehicle": t["vehicle"], "vtype": t["vtype"],
                                  "capacity": t["capacity"], "crew_set": t["crew_set"],
                                  "data": {"stops": t.get("stops"), "segments": t.get("segments")}}
                                 for t in w["trips"].values()])
        db.bulk_insert("crew", [{"id": m["id"], "crew_set": cs["id"], "name": m["name"], "role": m["role"],
                                 "base": cs["base"], "duty_start": cs["duty_start"], "fdp_limit": cs["fdp_limit"]}
                                for cs in w["crew_sets"].values() for m in cs["members"]])
        db.bulk_insert("passengers", [{"id": p["id"], "name": p["name"], "lang": p["lang"], "tier": p["tier"],
                                       "needs": p["needs"], "phone": p["phone"], "email": p["email"], "channel": p["channel"]}
                                      for p in w["passengers"].values()])
        db.bulk_insert("bookings", [{"id": b["id"], "pnr": b["pnr"], "pax_id": b["pax_id"], "legs": b["legs"],
                                     "origin": b["origin"], "dest": b["dest"], "cls": b["cls"]}
                                    for b in w["bookings"].values()])
        db.bulk_insert("assets", [{"id": a["id"], "name": a["name"], "kind": a["kind"], "station": a["station"],
                                   "segment": a["segment"], "metric": a["metric"], "nominal": a["nominal"],
                                   "unit": a["unit"], "health": a["health"]} for a in w["assets"]])

    # ------------------------------------------------------------------ clock
    def sim_now(self) -> float:
        ref = self.paused_at if self.paused_at is not None else time.time()
        return self.sim_base + (ref - self.t0) * self.rate

    def pause(self) -> None:
        if self.paused_at is None:
            self.paused_at = time.time()

    def resume(self) -> None:
        if self.paused_at is not None:
            self.t0 += time.time() - self.paused_at
            self.paused_at = None

    def set_rate(self, rate: float) -> None:
        now = self.sim_now()
        self.rate = max(0.0, rate)
        self.sim_base = now
        self.t0 = time.time() if self.paused_at is None else self.paused_at

    # ------------------------------------------------------------------ effective state
    def effective_trip(self, tid: str) -> dict:
        t = self.world["trips"][tid]
        e = {"dep": t["sched_dep"], "arr": t["sched_arr"], "delay": 0, "status": "on_time"}
        for ov in self.overlays.values():
            if tid in ov["trips"]:
                e = ov["trips"][tid]
        return e

    def effective_est(self) -> dict:
        return {tid: self.effective_trip(tid) for tid in self.world["trips"]}

    def effective_booking(self, bid: str) -> dict | None:
        if bid in self.locked:
            return self.locked[bid]
        a = None
        for ov in self.overlays.values():
            if bid in ov["bookings"]:
                a = ov["bookings"][bid]
        return a

    def effective_load(self) -> Counter:
        est = self.effective_est()
        load = Counter()
        for b in self.world["bookings"].values():
            a = self.effective_booking(b["id"])
            legs = a["legs"] if a else b["legs"]
            for lg in legs:
                if lg in est and est[lg]["status"] != "cancelled":
                    load[lg] += 1
        return load

    def reserves_available(self, exclude_did: str | None = None) -> dict:
        left = dict(self.world["reserves"])
        for did, used in self.reserves_used.items():
            if did == exclude_did:
                continue
            for st, n in used.items():
                left[st] = left.get(st, 0) - n
        return {k: max(0, v) for k, v in left.items()}

    def locked_legs(self) -> dict:
        return {bid: v["legs"] for bid, v in self.locked.items()}

    def apply_overlay(self, did: str, trips: dict, bookings: dict) -> None:
        with self.lock:
            self.overlays[did] = {"trips": trips, "bookings": bookings}

    # ------------------------------------------------------------------ audit
    def log(self, actor: str, action: str, payload: dict | None = None, disruption_id: str | None = None) -> dict:
        row = {"id": new_id("AUD"), "actor": actor, "action": action, "disruption_id": disruption_id,
               "payload": payload or {}, "ts": time.time()}
        self.audit.append(row)
        try:
            get_db().upsert("audit_log", row)
        except Exception:
            pass
        return row

    # ------------------------------------------------------------------ snapshot for UI
    def snapshot(self) -> dict:
        with self.lock:
            w = self.world
            est = self.effective_est()
            load = self.effective_load()
            affected = {}
            for d in self.disruptions.values():
                for tid in d.get("affected_trips", []):
                    affected[tid] = d["id"]
            trips = []
            for t in w["trips"].values():
                e = est[t["id"]]
                trips.append({
                    "id": t["id"], "mode": t["mode"], "number": t["number"], "name": t["name"],
                    "origin": t["origin"], "dest": t["dest"], "sched_dep": t["sched_dep"], "sched_arr": t["sched_arr"],
                    "est_dep": e["dep"], "est_arr": e["arr"], "delay": round(e.get("delay", 0)), "status": e["status"],
                    "vehicle": t["vehicle"], "vtype": t["vtype"], "capacity": t["capacity"], "load": load[t["id"]],
                    "disruption": affected.get(t["id"]),
                    "stops": [s["station"] for s in t["stops"]] if t.get("stops") else None,
                })
            return {
                "sim_now": self.sim_now(), "rate": self.rate, "paused": self.paused_at is not None,
                "stations": list(w["stations"].values()), "trips": trips,
                "disruptions": [self.disruption_summary(d) for d in self.disruptions.values()],
                "work_orders": list(self.work_orders.values()),
                "assets": [{**a, **self.asset_modes[a["id"]]} for a in w["assets"]],
                "weather": self.weather, "weather_source": self.weather_source, "predictions": self.predictions,
                "kpis": self.kpis(), "counts": {
                    "flights": sum(1 for t in w["trips"].values() if t["mode"] == "flight"),
                    "trains": sum(1 for t in w["trips"].values() if t["mode"] == "train"),
                    "passengers": len(w["passengers"]), "bookings": len(w["bookings"]),
                    "crew": sum(len(cs["members"]) for cs in w["crew_sets"].values()),
                },
            }

    def disruption_summary(self, d: dict) -> dict:
        keys = ["id", "kind", "title", "station", "segment", "city", "severity", "start", "est_duration",
                "p90_duration", "confidence", "status", "revision", "summary", "detected_ts", "approved_ts",
                "active_plan", "pending_plans", "work_order", "impact_summary", "source", "replan_diff", "thread_id",
                "profile", "vehicle", "asset_id", "reason_key", "countersign"]
        return {k: d.get(k) for k in keys}

    def kpis(self) -> dict:
        k = self.kpi
        secs = k["decision_secs"]
        avg = sum(secs) / len(secs) if secs else None
        return {
            "active_disruptions": sum(1 for d in self.disruptions.values() if d.get("status") not in ("resolved", "rejected")),
            "decisions": k["decisions"],
            "avg_decision_secs": round(avg, 1) if avg is not None else None,
            "manual_baseline_min": settings.manual_decision_baseline_min,
            "savings": round(k["savings"]),
            "notified": k["notified"],
            "self_service": k["self_service"],
            "reaccommodation_pct": round(100 * k["reaccommodated"] / k["rebook_needed"], 1) if k["rebook_needed"] else None,
        }


twin = Twin.__new__(Twin)  # constructed lazily by init_twin() so DB setup happens at app start


def init_twin(persist: bool = True) -> Twin:
    global twin
    t = Twin.__new__(Twin)
    t.lock = threading.RLock()
    t.reset(persist=persist)
    # live weather describes the real world, not demo state: keep it across a reset
    # (otherwise the map shows simulated weather until the next 10 minute refresh)
    if getattr(twin, "weather_live", None):
        t.weather_live, t.weather_source = twin.weather_live, twin.weather_source
    twin.__dict__.update(t.__dict__)
    return twin
