"""Help desk: a traveller hands their chat over to a person; controllers answer from the dashboard."""
from __future__ import annotations

import time

from .. import engine
from ..bus import bus
from ..util import new_id

AGENT = "Help Desk"
MAX_TEXT, MAX_MESSAGES = 500, 200


def _clean(text) -> str:
    text = str(text or "").strip()[:MAX_TEXT]
    if not text:
        raise ValueError("The message is empty.")
    return text


def _add(h: dict, who: str, text: str, by: str | None = None) -> None:
    if len(h["messages"]) >= MAX_MESSAGES:
        raise ValueError("This chat is full. Please go to the service desk.")
    h["messages"].append({"n": len(h["messages"]), "who": who, "text": text, "by": by, "ts": time.time()})


def _waiting(h: dict) -> bool:
    """Open, and the last word isn't ours."""
    return h["status"] == "open" and (not h["messages"] or h["messages"][-1]["who"] != "staff")


def counts(twin) -> dict:
    with twin.lock:
        rows = list(twin.handoffs.values())
        return {"open": sum(h["status"] == "open" for h in rows), "waiting": sum(_waiting(h) for h in rows)}


def _changed(twin) -> None:
    # /ws has no sign-in, so it only says that something changed; the chats are fetched with a signed-in request
    bus.emit("handoff", counts(twin), keep=False)


def current(twin, pnr: str) -> dict | None:
    """The traveller's latest chat with a person (what their own page shows)."""
    h = twin.handoffs.get(twin.handoff_by_pnr.get(pnr.upper(), ""))
    if not h:
        return None
    return {"id": h["id"], "status": h["status"], "closed_by": h["closed_by"], "messages": list(h["messages"])}


def start(twin, pnr: str, lang: str | None, chat) -> dict:
    with twin.lock:
        pnr = pnr.upper()
        now = current(twin, pnr)
        if now and now["status"] == "open":
            return now
        b = twin.world["bookings"][twin.pnr_idx[pnr]]
        p = twin.world["passengers"][b["pax_id"]]
        h = {"id": new_id("HD"), "pnr": pnr, "name": p["name"], "lang": str(lang or p["lang"])[:5], "needs": p["needs"],
             "priority": engine.priority_score(p, b), "route": f"{b['origin']} → {b['dest']}", "status": "open",
             "closed_by": None, "ts": time.time(), "messages": []}
        for m in (chat if isinstance(chat, list) else [])[-30:]:
            text = str(m.get("text") or "").strip()[:MAX_TEXT] if isinstance(m, dict) else ""
            if text:
                _add(h, "traveller" if m.get("who") == "me" else "assistant", text)
        twin.handoffs[h["id"]] = h
        twin.handoff_by_pnr[pnr] = h["id"]
    twin.log(f"passenger:{pnr}", "asked_for_a_person", {"handoff": h["id"]})
    bus.trace(AGENT, f"PNR {pnr} asked to talk to a person ({len(h['messages'])} chat messages handed over)")
    _changed(twin)
    return current(twin, pnr)


def traveller_message(twin, pnr: str, text: str) -> dict:
    with twin.lock:
        h = twin.handoffs.get(twin.handoff_by_pnr.get(pnr.upper(), ""))
        if not h or h["status"] != "open":
            raise ValueError("This chat has ended.")
        _add(h, "traveller", _clean(text))
    _changed(twin)
    return current(twin, pnr)


def queue(twin) -> list[dict]:
    """Open chats first: unanswered before answered, then by priority, then longest waiting. Closed ones last."""
    with twin.lock:
        rows = [{**h, "messages": list(h["messages"]), "waiting": _waiting(h)}
                for h in twin.handoffs.values()]
    rows.sort(key=lambda h: (h["status"] != "open", not h["waiting"], -h["priority"], h["ts"]))
    return rows[:100]


def reply(twin, hid: str, text: str, name: str, actor: str) -> None:
    with twin.lock:
        h = twin.handoffs[hid]
        if h["status"] != "open":
            raise ValueError("This chat has ended.")
        _add(h, "staff", _clean(text), name)
    twin.log(actor, "help_desk_reply", {"handoff": hid, "pnr": h["pnr"]})
    _changed(twin)


def close(twin, hid: str, by: str, actor: str) -> None:
    """by: 'staff' or 'traveller'."""
    with twin.lock:
        h = twin.handoffs[hid]
        if h["status"] != "open":
            return
        h["status"], h["closed_by"] = "closed", by
    twin.log(actor, "help_desk_closed", {"handoff": hid, "pnr": h["pnr"]})
    _changed(twin)
