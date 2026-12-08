"""LangGraph orchestration of the recovery workflow with human-in-the-loop approval.

    START → sentinel → infra_triage → impact → planner → critic → approval ⏸
                                                  ▲                   │
                                                  └──── modify ───────┤
                                                                      ├─ approve → execute → comms → END
                                                                      └─ reject  → END

* approval uses LangGraph `interrupt()`; the controller's decision resumes the
  thread with `Command(resume=decision)`. State is checkpointed in SQLite.
* Each re-plan (new information) runs as a new revision thread `<id>:r<n>`.
* If LangGraph is not installed, an equivalent minimal runner is used so the demo never breaks.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
import traceback
from typing import Any, TypedDict

from . import engine, guardrails, rules
from .agents import comms, critic, impact, infra, planner, sentinel
from .bus import bus
from .config import settings
from .db import get_db
from .twin import twin
from .util import hhmm, inr, new_id

log = logging.getLogger("aegis.graph")

try:  # pragma: no cover - exercised when langgraph is installed
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt

    HAVE_LANGGRAPH = True
except Exception:  # pragma: no cover
    HAVE_LANGGRAPH = False
    END, START = "__end__", "__start__"


class RecoveryState(TypedDict, total=False):
    disruption_id: str
    revision: int
    thread_id: str
    signal: dict
    event: dict
    skip_triage: bool
    hint_fault: str
    work_order_id: str
    impact_summary: str
    plan_ids: list
    recommended: str
    prev_plan_id: str
    protect: list
    weights: dict
    decision: dict
    auto_decision: dict
    status: str


# ----------------------------------------------------------------------------- nodes

def _d(state) -> dict:
    return twin.disruptions[state["disruption_id"]]


def sentinel_node(state: RecoveryState) -> dict:
    if state.get("event"):
        return {}
    ev = sentinel.classify(twin, state["signal"], did=state["disruption_id"])
    d = twin.disruptions.setdefault(ev["id"], {})
    d.update({**ev, "status": "detected", "revision": state.get("revision", 1), "detected_ts": time.time(),
              "thread_id": state["thread_id"], "key": state["signal"]["key"]})
    _persist_disruption(d)
    twin.log("agent:sentinel", "disruption_detected", {"title": ev["title"], "severity": ev["severity"]}, ev["id"])
    bus.emit("disruption", twin.disruption_summary(d))
    return {"event": ev}


def infra_node(state: RecoveryState) -> dict:
    if state.get("skip_triage"):
        return {}
    ev = dict(state["event"])
    wo = infra.triage(twin, ev, state.get("hint_fault"))
    if not wo:
        return {}
    d = _d(state)
    d["work_order"] = wo["id"]
    if ev["kind"] == "asset":
        # repair window becomes the planning duration for the outage
        ev["est_duration"] = wo["p50_min"]
        ev["p90_duration"] = wo["p90_min"]
        d["est_duration"], d["p90_duration"] = wo["p50_min"], wo["p90_min"]
        bus.trace("Orchestrator", f"Repair window fed to planner: outage P50 {wo['p50_min']} min / P90 {wo['p90_min']} min",
                  disruption_id=ev["id"])
    return {"event": ev, "work_order_id": wo["id"]}


def impact_node(state: RecoveryState) -> dict:
    ev = state["event"]
    d = _d(state)
    d["status"] = "analysing"
    im = impact.analyse(twin, ev)
    d["impact"] = im
    d["impact_summary"] = im["summary"]
    d["affected_trips"] = [r["id"] for r in im["affected_trips"]]
    bus.emit("impact", {"disruption_id": ev["id"], "revision": state.get("revision", 1),
                        **{k: v for k, v in im.items() if k != "baseline"}, "baseline": im["baseline"]["kpis"],
                        "baseline_label": im["baseline"]["label"]})
    bus.emit("disruption", twin.disruption_summary(d))
    return {"impact_summary": im["summary"]}


def planner_node(state: RecoveryState) -> dict:
    ev = state["event"]
    d = _d(state)
    d["status"] = "planning"
    plans = planner.generate(twin, ev, protect=state.get("protect"), revision=state.get("revision", 1))
    return {"plan_ids": [p["id"] for p in plans]}


def critic_node(state: RecoveryState) -> dict:
    ev = state["event"]
    d = _d(state)
    res = critic.evaluate(twin, ev, state["plan_ids"], weights=state.get("weights"), prev_plan_id=state.get("prev_plan_id"))
    d["pending_plans"] = state["plan_ids"]
    d["last_plans"] = state["plan_ids"]
    d["recommended"] = res["recommended"]
    d["weights"] = res["weights"]
    d["replan_diff"] = res["diff"]
    d["status"] = "awaiting_approval"
    d["awaiting_since"] = time.time()
    for pid in state["plan_ids"]:
        _persist_plan(twin.plans[pid])
    payload = plans_payload(ev["id"])
    bus.emit("plans", payload)
    bus.emit("approval_required", {"disruption_id": ev["id"], "revision": state.get("revision", 1),
                                   "recommended": res["recommended"], "title": d["title"], "diff": res["diff"]})
    bus.emit("disruption", twin.disruption_summary(d))
    best = twin.plans[res["recommended"]]
    upd: dict[str, Any] = {"recommended": res["recommended"]}
    if (settings.auto_approve_low and ev.get("severity") == "low" and best["confidence"]["score"] >= 0.85
            and best["strategy"] != "rail_manual"  # needs a written authority from a person
            and not guardrails.plan_problems(twin, best)):
        upd["auto_decision"] = {"action": "approve", "plan_id": res["recommended"], "controller": "auto-policy",
                                "reason": "Low severity & confidence ≥ 85% (autonomy level 2)"}
    return upd


def apply_decision(state: RecoveryState, decision: dict) -> dict:
    upd: dict[str, Any] = {"decision": decision}
    if decision.get("action") == "modify":
        upd["protect"] = decision.get("protect") or state.get("protect") or []
        upd["weights"] = decision.get("weights") or state.get("weights")
        upd["prev_plan_id"] = state.get("prev_plan_id") or state.get("recommended")
    return upd


def approval_node(state: RecoveryState) -> dict:
    decision = state.get("auto_decision")
    if not decision:
        decision = interrupt({"disruption_id": state["disruption_id"], "plan_ids": state.get("plan_ids"),
                              "recommended": state.get("recommended")})
    return apply_decision(state, decision)


def route_after_sentinel(state: RecoveryState) -> str:
    return "impact" if state.get("skip_triage") else "infra_triage"


def route_after_approval(state: RecoveryState) -> str:
    a = (state.get("decision") or {}).get("action")
    if a == "approve":
        return "execute"
    if a == "modify":
        return "planner"
    return "end"


def execute_node(state: RecoveryState) -> dict:
    dec = state["decision"]
    did = state["disruption_id"]
    d = twin.disruptions[did]
    plan = twin.plans[dec["plan_id"]]
    bookings_overlay = {a["booking"]: a for a in plan["assignments"]}
    with twin.lock:
        twin.apply_overlay(did, plan["est"], bookings_overlay)
        used: dict[str, int] = {}
        for cs, tid in plan["reserve_from"].items():
            t = twin.world["trips"][tid]
            k = engine.reserve_key(t["origin"], t["vtype"])
            used[k] = used.get(k, 0) + 1
        twin.reserves_used[did] = used
        if plan.get("spare"):
            twin.spares_used[did] = plan["spare"]
        else:
            twin.spares_used.pop(did, None)
        for pid in d.get("pending_plans", []):
            twin.plans[pid]["status"] = "approved" if pid == plan["id"] else "not_selected"
        prev_active = d.get("active_plan")
        if prev_active and prev_active in twin.plans:
            twin.plans[prev_active]["status"] = "superseded"
        d["active_plan"] = plan["id"]
        d["pending_plans"] = []
        d["status"] = "recovering"
        d["approved_ts"] = time.time()
        d["approved_by"] = dec.get("controller", "controller")
        secs = time.time() - d.get("detected_ts", time.time())
        twin.kpi["decisions"] += 1
        twin.kpi["decision_secs"].append(secs)
        base_cost = d["impact"]["baseline"]["kpis"]["direct_cost"]
        prev_saving = d.get("saving", 0)
        d["saving"] = max(0, base_cost - plan["kpis"]["direct_cost"])
        twin.kpi["savings"] += d["saving"] - prev_saving
        prev_counts = d.get("reacc_counts", (0, 0))
        same = plan["kpis"]["rebooked_same_day"]
        need = len(plan["assignments"])
        twin.kpi["reaccommodated"] += same - prev_counts[0]
        twin.kpi["rebook_needed"] += need - prev_counts[1]
        d["reacc_counts"] = (same, need)
    appr = {"id": new_id("APR"), "disruption_id": did, "plan_id": plan["id"], "controller": dec.get("controller", "controller"),
            "decision": "approve", "reason": dec.get("reason", ""), "data": {"revision": plan["revision"],
                                                                          "recommended": d.get("recommended") == plan["id"],
                                                                          "authority_ref": dec.get("authority_ref")},
            "ts": time.time()}
    try:
        get_db().upsert("approvals", appr)
        _persist_plan(plan)
        _persist_disruption(d)
    except Exception:
        pass
    override = d.get("recommended") != plan["id"]
    twin.log(f"human:{appr['controller']}", "plan_approved" + (" (override of AI recommendation)" if override else ""),
             {"plan": plan["id"], "label": plan["label"], "title": plan["title"], "cost": plan["kpis"]["direct_cost"],
              "decision_secs": round(secs, 1), "reason": dec.get("reason")}, did)
    bus.trace("Orchestrator", f"{appr['controller']} approved {plan['label']} · {plan['title']} in {secs:.0f}s"
              + (" (override of AI recommendation)" if override else "") + f". Executing {len(plan['est'])} schedule changes, "
              f"{len(plan['assignments']):,} re-accommodations. Saving vs reactive baseline {inr(d['saving'])}.",
              disruption_id=did)
    bus.emit("plan_executed", {"disruption_id": did, "plan_id": plan["id"], "label": plan["label"], "title": plan["title"],
                               "decision_secs": round(secs, 1), "saving": d["saving"], "kpis": plan["kpis"]})
    bus.emit("disruption", twin.disruption_summary(d))
    return {"status": "executed"}


def comms_node(state: RecoveryState) -> dict:
    did = state["disruption_id"]
    d = twin.disruptions[did]
    plan = twin.plans[state["decision"]["plan_id"]]
    comms.notify(twin, d, plan)
    bus.emit("kpis", twin.kpis())
    return {"status": "notified"}


def reject_finalize(state: RecoveryState) -> None:
    did = state["disruption_id"]
    d = twin.disruptions[did]
    dec = state.get("decision") or {}
    d["status"] = "rejected" if not d.get("active_plan") else "recovering"
    for pid in d.get("pending_plans", []):
        twin.plans[pid]["status"] = "rejected"
    d["pending_plans"] = []
    twin.log(f"human:{dec.get('controller', 'controller')}", "plans_rejected", {"reason": dec.get("reason")}, did)
    bus.trace("Orchestrator", f"Plans rejected by {dec.get('controller', 'controller')}: {dec.get('reason') or 'no reason'} — "
                              "manual control retained", disruption_id=did, level="warn")
    bus.emit("disruption", twin.disruption_summary(d))


def rejected_node(state: RecoveryState) -> dict:
    reject_finalize(state)
    return {"status": "rejected"}


NODES = {"sentinel": sentinel_node, "infra_triage": infra_node, "impact": impact_node, "planner": planner_node,
         "critic": critic_node, "execute": execute_node, "comms": comms_node}


# ----------------------------------------------------------------------------- persistence helpers

def _persist_plan(p: dict) -> None:
    try:
        get_db().upsert("plans", {"id": p["id"], "disruption_id": p["disruption_id"], "revision": p["revision"],
                                  "label": p["label"], "strategy": p["strategy"], "title": p["title"],
                                  "confidence": (p.get("confidence") or {}).get("score"), "recommended": int(bool(p.get("recommended"))),
                                  "status": p["status"], "kpis": p["kpis"], "explanation": p.get("explanation", ""),
                                  "data": {"actions": p["actions"], "cost": p["cost_breakdown"], "counts": p["action_counts"],
                                           "confidence": p.get("confidence")}, "created_ts": time.time()})
    except Exception as e:
        log.debug("persist plan failed: %s", e)


def _persist_disruption(d: dict) -> None:
    try:
        get_db().upsert("disruptions", {"id": d["id"], "kind": d["kind"], "title": d["title"], "station": d.get("station"),
                                        "severity": d.get("severity"), "start_min": d.get("start"),
                                        "est_duration": d.get("est_duration"), "confidence": d.get("confidence"),
                                        "status": d.get("status"), "revision": d.get("revision", 1),
                                        "data": twin.disruption_summary(d), "created_ts": d.get("detected_ts", time.time())})
    except Exception as e:
        log.debug("persist disruption failed: %s", e)


def plans_payload(did: str) -> dict:
    d = twin.disruptions[did]
    ids = d.get("pending_plans") or d.get("last_plans") or []
    out = []
    for pid in ids:
        p = twin.plans[pid]
        out.append({k: p.get(k) for k in ("id", "label", "title", "tagline", "strategy", "revision", "kpis", "cost_breakdown",
                                           "action_counts", "confidence", "radar", "pareto", "recommended", "explanation",
                                           "pros", "cons", "status", "score", "explanation_source", "allow_rail", "cancelled",
                                           "spare", "infeasible")}
                   | {"actions": p["actions"][:30]})
    return {"disruption_id": did, "revision": d.get("revision", 1), "plans": out, "headline": d.get("headline"),
            "weights": d.get("weights"), "diff": d.get("replan_diff"), "status": d.get("status"),
            "active_plan": d.get("active_plan"), "recommended": d.get("recommended"), "countersign": d.get("countersign")}


# ----------------------------------------------------------------------------- runners

class LangGraphRunner:  # pragma: no cover - requires langgraph
    kind = "langgraph"

    def __init__(self) -> None:
        g = StateGraph(RecoveryState)
        for name, fn in NODES.items():
            g.add_node(name, fn)
        g.add_node("approval", approval_node)
        g.add_node("rejected", rejected_node)
        g.add_edge(START, "sentinel")
        g.add_conditional_edges("sentinel", route_after_sentinel, {"infra_triage": "infra_triage", "impact": "impact"})
        g.add_edge("infra_triage", "impact")
        g.add_edge("impact", "planner")
        g.add_edge("planner", "critic")
        g.add_edge("critic", "approval")
        g.add_conditional_edges("approval", route_after_approval, {"execute": "execute", "planner": "planner", "end": "rejected"})
        g.add_edge("rejected", END)
        g.add_edge("execute", "comms")
        g.add_edge("comms", END)
        self.checkpointer = self._checkpointer()
        self.graph = g.compile(checkpointer=self.checkpointer)

    @staticmethod
    def _checkpointer():
        try:
            from langgraph.checkpoint.sqlite import SqliteSaver

            conn = sqlite3.connect(settings.checkpoint_db, check_same_thread=False)
            return SqliteSaver(conn)
        except Exception:
            from langgraph.checkpoint.memory import MemorySaver

            return MemorySaver()

    def start(self, thread_id: str, state: dict) -> None:
        self.graph.invoke(state, {"configurable": {"thread_id": thread_id}})

    def resume(self, thread_id: str, decision: dict) -> None:
        self.graph.invoke(Command(resume=decision), {"configurable": {"thread_id": thread_id}})

    def is_waiting(self, thread_id: str) -> bool:
        try:
            snap = self.graph.get_state({"configurable": {"thread_id": thread_id}})
            return "approval" in (snap.next or ())
        except Exception:
            return False

    def mermaid(self) -> str:
        try:
            return self.graph.get_graph().draw_mermaid()
        except Exception:
            return ""


class MiniRunner:
    """Dependency-free runner with identical routing + interrupt semantics."""
    kind = "mini"

    def __init__(self) -> None:
        self.paused: dict[str, dict] = {}

    def _run(self, thread_id: str, state: dict, node: str) -> None:
        while node not in (END, "end"):
            if node == "approval":
                if state.get("auto_decision"):
                    state.update(apply_decision(state, state.pop("auto_decision")))
                else:
                    self.paused[thread_id] = state
                    return
                node = route_after_approval(state)
                if node == "end":
                    reject_finalize(state)
                    return
                continue
            state.update(NODES[node](state) or {})
            node = {"sentinel": route_after_sentinel(state), "infra_triage": "impact", "impact": "planner",
                    "planner": "critic", "critic": "approval", "execute": "comms", "comms": END}[node]

    def start(self, thread_id: str, state: dict) -> None:
        self._run(thread_id, dict(state), "sentinel")

    def is_waiting(self, thread_id: str) -> bool:
        return thread_id in self.paused

    def resume(self, thread_id: str, decision: dict) -> None:
        state = self.paused.pop(thread_id)
        state.update(apply_decision(state, decision))
        node = route_after_approval(state)
        if node == "end":
            reject_finalize(state)
            return
        self._run(thread_id, state, node)

    def mermaid(self) -> str:
        return ("graph TD; START-->sentinel; sentinel-->infra_triage; sentinel-->impact; infra_triage-->impact; "
                "impact-->planner; planner-->critic; critic-->approval; approval-->|approve|execute; "
                "approval-->|modify|planner; approval-->|reject|END; execute-->comms; comms-->END")


class Orchestrator:
    def __init__(self, force_mini: bool = False) -> None:
        self.runner = MiniRunner() if (force_mini or not HAVE_LANGGRAPH) else LangGraphRunner()
        self.lock = threading.Lock()
        self.decide_lock = threading.Lock()

    @property
    def kind(self) -> str:
        return self.runner.kind

    def _bg(self, fn, *args, sync: bool = False) -> None:
        def wrap():
            try:
                fn(*args)
            except Exception as e:
                log.error("graph error: %s\n%s", e, traceback.format_exc())
                bus.trace("Orchestrator", f"Error: {e}", level="error")
        if sync:
            wrap()
        else:
            threading.Thread(target=wrap, daemon=True).start()

    def on_signal(self, signal: dict, sync: bool = False) -> str:
        did = new_id("DSR")
        twin.active_keys.add(signal["key"])
        tid = f"{did}:r1"
        twin.disruptions[did] = {"id": did, "status": "detecting", "revision": 1, "thread_id": tid, "key": signal["key"],
                                 "kind": signal["kind"], "title": "Analysing signal…", "detected_ts": time.time()}
        bus.trace("Sentinel", "Rule layer fired: " + "; ".join(signal["rules"]) + " — escalating to classification",
                  disruption_id=did)
        self._bg(self.runner.start, tid, {"disruption_id": did, "revision": 1, "thread_id": tid, "signal": signal}, sync=sync)
        return did

    def decide(self, did: str, decision: dict, sync: bool = False) -> str:
        """Returns "accepted", or "awaiting_countersign" when a supervisor must approve too."""
        # S5: two people deciding at the same moment: the second one sees the status the first one set and is refused
        with self.decide_lock:
            return self._decide(did, decision, sync)

    def _decide(self, did: str, decision: dict, sync: bool) -> str:
        d = twin.disruptions[did]
        if d.get("status") != "awaiting_approval":
            raise ValueError(f"disruption {did} is not awaiting approval (status {d.get('status')})")
        if decision.get("action") == "approve":
            plan = twin.plans[decision["plan_id"]]
            problems = guardrails.plan_problems(twin, plan)
            if plan["strategy"] == "rail_manual" and not (decision.get("authority_ref") or "").strip():
                # A10: trains pass a failed signal only on a written authority; its number goes in the audit log
                problems.append(f"Manual line-clear working needs the {rules.LINE_CLEAR_FORM} authority number "
                                "issued by the station master.")
            if problems:
                twin.log("guardrail", "approval_blocked", {"plan": decision["plan_id"], "problems": problems}, did)
                bus.trace("Guardrail", "Approval blocked: " + " ".join(problems), disruption_id=did, level="warn")
                raise ValueError("This plan can't run: " + " ".join(problems))
            # S4: a large plan needs two people: the first approval asks, a supervisor (another person) countersigns
            why = rules.needs_second_approval(plan["kpis"])
            if why:
                who = decision.get("controller", "controller")
                first = d.get("countersign")
                if not first or first["plan_id"] != plan["id"]:
                    d["countersign"] = {"plan_id": plan["id"], "label": plan["label"], "by": who, "why": why,
                                        "ts": time.time()}
                    twin.log(f"human:{who}", "approval_requested_countersign", {"plan": plan["id"], "why": why}, did)
                    bus.trace("Guardrail", f"{who} approved {plan['label']} · {plan['title']}; {why}, so a supervisor "
                                           "must countersign before it runs", disruption_id=did, level="warn")
                    bus.emit("plans", plans_payload(did))
                    bus.emit("disruption", twin.disruption_summary(d))
                    return "awaiting_countersign"
                if decision.get("role") not in (None, "supervisor"):
                    raise ValueError(f"Waiting for a supervisor to countersign ({why}).")
                if first["by"] == who:
                    raise ValueError(f"{who} already approved this plan; a different supervisor must countersign.")
                decision["countersign_of"] = first["by"]
        d.pop("countersign", None)
        # the critic publishes plans a moment before the graph parks at the interrupt — wait for it
        for _ in range(100):
            if self.runner.is_waiting(d["thread_id"]):
                break
            time.sleep(0.05)
        else:
            raise ValueError("approval checkpoint not ready yet — retry in a second")
        d["status"] = "executing" if decision.get("action") == "approve" else "replanning" if decision.get("action") == "modify" else "closing"
        twin.log(f"human:{decision.get('controller', 'controller')}", f"decision:{decision.get('action')}",
                 {k: v for k, v in decision.items() if k != "controller"}, did)
        self._bg(self.runner.resume, d["thread_id"], decision, sync=sync)
        return "accepted"

    def replan(self, did: str, event_changes: dict, reason: str, hint_fault: str | None = None,
               skip_triage: bool = True, sync: bool = False) -> None:
        d = twin.disruptions[did]
        rev = d.get("revision", 1) + 1
        prev_plan = d.get("active_plan") or d.get("recommended")
        if d.get("status") == "awaiting_approval" and isinstance(self.runner, MiniRunner):
            self.runner.paused.pop(d["thread_id"], None)
        for pid in d.get("pending_plans", []):
            twin.plans[pid]["status"] = "superseded"
        ev = {k: d[k] for k in ("id", "kind", "title", "station", "city", "segment", "reason_key", "start", "est_duration",
                                "p90_duration", "severity", "confidence", "summary", "data_age_min", "readings",
                                "profile", "vehicle") if k in d}
        if d.get("asset_id"):
            ev["asset_id"] = d["asset_id"]
        ev.update(event_changes)
        d.update(event_changes)
        tid = f"{did}:r{rev}"
        d.update({"revision": rev, "thread_id": tid, "status": "replanning", "pending_plans": [], "detected_ts": time.time()})
        twin.log("agent:replanner", "replan_triggered", {"reason": reason, "revision": rev, "changes": event_changes}, did)
        bus.trace("Re-planner", f"{reason} → revision {rev}: re-running impact → planner → critic"
                                + (f" (window now {hhmm(ev['start'])}–{hhmm(ev['start'] + ev['est_duration'])})" if 'est_duration' in event_changes else ""),
                  disruption_id=did)
        bus.emit("disruption", twin.disruption_summary(d))
        state = {"disruption_id": did, "revision": rev, "thread_id": tid, "event": ev, "skip_triage": skip_triage,
                 "prev_plan_id": prev_plan, "protect": [], "weights": d.get("weights")}
        if hint_fault:
            state["hint_fault"] = hint_fault
        self._bg(self.runner.start, tid, state, sync=sync)


orchestrator: Orchestrator | None = None


def get_orchestrator() -> Orchestrator:
    global orchestrator
    if orchestrator is None:
        orchestrator = Orchestrator()
    return orchestrator


def reset_orchestrator() -> Orchestrator:
    global orchestrator
    orchestrator = Orchestrator()
    return orchestrator
