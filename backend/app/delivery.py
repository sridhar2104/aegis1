"""Real message delivery for demos (Twilio SMS or WhatsApp).

The seeded passengers have made-up phone numbers, so AEGIS never texts them. Instead, when delivery is configured,
it sends the real, personalised message of the highest-priority affected traveller to ONE demo phone of your choice
(DEMO_RECIPIENT), and you can push any other notification to that phone from the Travellers tab.

Configure in backend/.env:
    TWILIO_ACCOUNT_SID=ACxxxxxxxx
    TWILIO_AUTH_TOKEN=xxxxxxxx
    DELIVERY_CHANNEL=whatsapp          # or sms
    TWILIO_FROM=whatsapp:+14155238886  # the Twilio WhatsApp sandbox number, or your Twilio SMS number (+1...)
    DEMO_RECIPIENT=+9198xxxxxxxx       # your own phone, E.164
    AUTO_LIVE_DELIVERY=1               # send automatically on every approval (0 = only from the button)

For the WhatsApp sandbox, first send the "join <code>" message from your phone to the sandbox number (Twilio console).
Uses the Twilio REST API over HTTPS with the standard library, so there is no extra dependency.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .bus import bus

log = logging.getLogger("aegis.delivery")


def _cfg() -> dict:
    return {
        "sid": os.getenv("TWILIO_ACCOUNT_SID", "").strip(),
        "token": os.getenv("TWILIO_AUTH_TOKEN", "").strip(),
        "from": os.getenv("TWILIO_FROM", "").strip(),
        "to": os.getenv("DEMO_RECIPIENT", "").strip(),
        "channel": (os.getenv("DELIVERY_CHANNEL", "sms").strip().lower() or "sms"),
        "auto": os.getenv("AUTO_LIVE_DELIVERY", "1").strip().lower() in ("1", "true", "yes", "on"),
    }


def mask(number: str) -> str:
    digits = number.replace("whatsapp:", "")
    return digits[:3] + "•" * max(0, len(digits) - 7) + digits[-4:] if len(digits) > 7 else "•" * len(digits)


def status() -> dict:
    c = _cfg()
    ok = bool(c["sid"] and c["token"] and c["from"] and c["to"])
    return {"configured": ok, "channel": c["channel"], "recipient": mask(c["to"]) if c["to"] else None,
            "auto": c["auto"] and ok, "provider": "twilio" if ok else None}


def send(text: str) -> dict:
    """Send one message to the demo phone. Returns {status: sent|failed, sid?, error?}."""
    c = _cfg()
    if not (c["sid"] and c["token"] and c["from"] and c["to"]):
        return {"status": "not_configured", "error": "Set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM and DEMO_RECIPIENT in backend/.env"}
    wa = c["channel"] == "whatsapp"
    to = c["to"] if not wa or c["to"].startswith("whatsapp:") else f"whatsapp:{c['to']}"
    frm = c["from"] if not wa or c["from"].startswith("whatsapp:") else f"whatsapp:{c['from']}"
    body = urllib.parse.urlencode({"To": to, "From": frm, "Body": text[:1500]}).encode()
    req = urllib.request.Request(f"https://api.twilio.com/2010-04-01/Accounts/{c['sid']}/Messages.json", data=body, method="POST")
    req.add_header("Authorization", "Basic " + base64.b64encode(f"{c['sid']}:{c['token']}".encode()).decode())
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode())
        return {"status": "sent", "sid": data.get("sid"), "provider_status": data.get("status")}
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode()).get("message") or str(e)
        except Exception:
            msg = str(e)
        return {"status": "failed", "error": msg}
    except Exception as e:  # offline, DNS, timeout
        return {"status": "failed", "error": str(e)}


def deliver_notification(n: dict, disruption_id: str | None = None) -> dict:
    """Send a notification's real content to the demo phone and record the outcome on the notification."""
    st = status()
    res = send(n["content"])
    n["live_delivery"] = {**res, "channel": st["channel"], "to": st["recipient"], "ts": time.time()}
    if res["status"] == "sent":
        bus.trace("Comms", f"Real {st['channel'].upper()} sent to the demo phone {st['recipient']}: {n['name']}'s message "
                           f"({n['lang']}, {n['category']}). Twilio id {res.get('sid')}.", disruption_id=disruption_id)
    else:
        bus.trace("Comms", f"Real {st['channel']} delivery failed: {res.get('error')}", level="warn", disruption_id=disruption_id)
    bus.emit("live_delivery", {"notification_id": n["id"], "pnr": n["pnr"], **n["live_delivery"]})
    return n["live_delivery"]


def auto_deliver(rows: list[dict], disruption_id: str) -> None:
    """After an approval: send the top-priority traveller's message to the demo phone, off the request thread."""
    st = status()
    if not st["auto"] or not rows:
        return
    top = max(rows, key=lambda r: r.get("priority", 0))
    threading.Thread(target=deliver_notification, args=(top, disruption_id), daemon=True).start()
