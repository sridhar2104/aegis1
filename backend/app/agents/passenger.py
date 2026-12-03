"""Passenger self-service + multilingual (voice/text) assistant for kiosk, web and phone."""
from __future__ import annotations

import json
import time

from .. import engine
from ..bus import bus
from ..data.seed import block_time
from ..llm import llm
from ..util import hhmm, new_id

AGENT = "Passenger Assistant"


def _itinerary(twin, legs):
    trips = twin.world["trips"]
    rows = []
    for lg in legs:
        if lg not in trips:
            rows.append({"id": lg, "number": lg, "mode": "flight", "origin": "?", "dest": "?", "dep": None, "arr": None,
                         "status": "recovery flight"})
            continue
        t = trips[lg]
        e = twin.effective_trip(lg)
        rows.append({"id": lg, "number": t["number"], "name": t["name"], "mode": t["mode"], "origin": t["origin"],
                     "dest": t["dest"], "sched_dep": t["sched_dep"], "sched_arr": t["sched_arr"], "dep": e["dep"],
                     "arr": e["arr"], "delay": round(e.get("delay", 0)), "status": e["status"]})
    return rows


def view(twin, pnr: str) -> dict:
    bid = twin.pnr_idx.get(pnr.upper())
    if not bid:
        raise KeyError(pnr)
    w = twin.world
    b = w["bookings"][bid]
    p = w["passengers"][b["pax_id"]]
    a = twin.effective_booking(bid)
    current_legs = a["legs"] if a else b["legs"]
    current = _itinerary(twin, current_legs) if current_legs else []
    if a and a.get("kind") in ("next_day", "interline"):
        done = [x for x in (a.get("legs") or []) if x in w["trips"]]
        current = _itinerary(twin, done) + [{
            "id": a["new_legs"][0], "number": a["new_legs"][0], "mode": "flight", "origin": a["from"], "dest": b["dest"],
            "dep": a["new_dep"], "arr": a["new_arr"], "delay": round(a["delay"]),
            "status": "confirmed (next day)" if a["kind"] == "next_day" else "partner carrier (interline)"}]
    return {
        "pnr": b["pnr"], "booking_id": bid, "passenger": p, "origin": b["origin"], "dest": b["dest"], "cls": b["cls"],
        "original": _itinerary(twin, b["legs"]), "current": current,
        "state": (a or {}).get("kind", "original"), "locked": bid in twin.locked,
        "choice": (twin.locked.get(bid) or {}).get("choice"),
        "notifications": twin.notif_by_pnr.get(b["pnr"], [])[-5:],
        "priority_score": engine.priority_score(p, b), "sim_now": twin.sim_now(),
    }


def options(twin, pnr: str) -> list[dict]:
    bid = twin.pnr_idx[pnr.upper()]
    w = twin.world
    b = w["bookings"][bid]
    est = twin.effective_est()
    load = twin.effective_load()
    seats = {tid: t["capacity"] - load[tid] for tid, t in w["trips"].items() if est[tid]["status"] != "cancelled"}
    by_origin = {}
    for tid, t in w["trips"].items():
        if est[tid]["status"] != "cancelled":
            by_origin.setdefault(t["origin"], []).append(tid)
    for k in by_origin:
        by_origin[k].sort(key=lambda x: est[x]["dep"])
    now = twin.sim_now()
    a = twin.effective_booking(bid)
    frm = (a or {}).get("from") or b["origin"]
    # never offer the trips the passenger is already on (a merely delayed booking has no overlay → its own legs)
    current_legs = a["legs"] if a else b["legs"]
    opts = engine.search_options(w, est, seats, by_origin, frm, b["dest"], now + 40, allow_rail=True,
                                 exclude_trips=set(current_legs or []), limit=4, at_airport=False)
    out = []
    for i, o in enumerate(opts):
        legs = o["legs"]
        out.append({"index": i, "legs": legs, "numbers": [w["trips"][x]["number"] for x in legs], "mode": o["mode"],
                    "dep": o["dep"], "arr": o["arr"], "dep_hhmm": hhmm(o["dep"]), "arr_hhmm": hhmm(o["arr"]),
                    "seats": min(seats[x] for x in legs), "via": [w["trips"][x]["dest"] for x in legs[:-1]],
                    "label": " + ".join(w["trips"][x]["number"] for x in legs) + (" (train)" if o["mode"] == "train" else "")})
    # a disrupted passenger always gets at least the protected next-morning departure with hotel & meals
    # (same rule the planner uses), so the options list is never empty when they need to act
    current_legs = a["legs"] if a else b["legs"]
    disrupted = a is not None or any(est.get(lg, {}).get("status") in ("delayed", "cancelled") for lg in current_legs)
    if disrupted and (a or {}).get("kind") != "next_day":
        nd = next_day_option(w, frm, b["dest"])
        out.append({"index": len(out), "legs": [], "numbers": [nd["number"]], "mode": "next_day", "dep": nd["dep"], "arr": nd["arr"],
                    "dep_hhmm": hhmm(nd["dep"] % 1440), "arr_hhmm": hhmm(nd["arr"] % 1440), "seats": 40, "via": [],
                    "label": f"{nd['number']} (tomorrow, hotel & meals)"})
    return out


def next_day_option(world: dict, frm: str, dest: str) -> dict:
    """The protected first-wave departure tomorrow morning (mirrors engine.rebook's next_day assignment)."""
    h = sum(ord(ch) for ch in frm + dest)
    dep = 24 * 60 + 6 * 60 + 30 + (h % 8) * 15
    both_air = world["stations"][frm]["kind"] == "airport" and world["stations"][dest]["kind"] == "airport"
    arr = dep + (block_time(frm, dest) if both_air else 240)
    return {"number": f"AX9{h % 90 + 10}", "dep": dep, "arr": arr}


def choose(twin, pnr: str, choice: dict) -> dict:
    bid = twin.pnr_idx[pnr.upper()]
    b = twin.world["bookings"][bid]
    action = choice.get("action")
    a = twin.effective_booking(bid)
    if action == "accept":
        legs = (a or {}).get("legs") or b["legs"]
        twin.locked[bid] = {**(a or {"kind": "original", "legs": b["legs"]}), "legs": legs, "choice": "accepted", "ts": time.time()}
        msg = "Accepted the proposed itinerary"
    elif action == "refund":
        twin.locked[bid] = {"kind": "refund", "legs": [], "choice": "refund", "ts": time.time(), "from": b["origin"],
                            "new_legs": [], "new_dep": None, "new_arr": None, "delay": 0}
        msg = "Requested full refund"
    elif action == "option":
        opts = options(twin, pnr)
        o = next((x for x in opts if x["index"] == int(choice.get("index", 0))), None)
        if not o:
            raise ValueError("option no longer available")
        frm = (a or {}).get("from") or b["origin"]
        prefix = []
        for lg in b["legs"]:
            if twin.world["trips"][lg]["origin"] == frm:
                break
            prefix.append(lg)
        if o["mode"] == "next_day":
            twin.locked[bid] = {"kind": "next_day", "legs": prefix, "new_legs": o["numbers"], "new_dep": o["dep"], "new_arr": o["arr"],
                                "from": frm, "delay": max(0, o["arr"] - twin.world["trips"][b["legs"][-1]]["sched_arr"]),
                                "choice": f"switched to {o['label']}", "ts": time.time()}
            msg = f"Switched to {o['numbers'][0]} tomorrow {o['dep_hhmm']} with hotel & meals"
            return _finish_choice(twin, b, action, msg)
        twin.locked[bid] = {"kind": "rail" if o["mode"] == "train" else "same_day", "legs": prefix + o["legs"],
                            "new_legs": o["legs"], "new_dep": o["dep"], "new_arr": o["arr"], "from": (a or {}).get("from", b["origin"]),
                            "delay": max(0, o["arr"] - twin.world["trips"][b["legs"][-1]]["sched_arr"]),
                            "choice": f"switched to {o['label']}", "ts": time.time()}
        msg = f"Switched to {o['label']} departing {o['dep_hhmm']}"
    else:
        raise ValueError("unknown action")
    return _finish_choice(twin, b, action, msg)


def _finish_choice(twin, b, action, msg):
    pnr = b["pnr"]
    twin.kpi["self_service"] += 1
    ev = {"id": new_id("SS"), "pnr": b["pnr"], "action": action, "message": msg, "ts": time.time()}
    twin.selfservice_events.appendleft(ev)
    twin.log(f"passenger:{b['pnr']}", "self_service", {"action": action, "message": msg})
    bus.emit("self_service", ev)
    bus.trace(AGENT, f"PNR {b['pnr']}: {msg} (self-service) — seat inventory updated, re-planner will lock this choice")
    return view(twin, pnr)


INTENT_WORDS = {
    "refund": ["refund", "money back", "रिफंड", "पैसे", "पैसा", "பணம்", "రీఫండ్", "ফেরত", "রিফান্ড", "परतावा"],
    "options": ["change", "other", "alternative", "earlier", "train", "rebook", "बदल", "दूसरी", "ट्रेन", "रेल", "विकल्प", "மாற்ற", "ரயில்", "రైలు", "ఇతర", "বিকল্প", "ট্রেন", "पर्याय"],
    "hotel": ["hotel", "meal", "food", "voucher", "होटल", "खाना", "भोजन", "वाउचर", "ஹோட்டல்", "హోటల్", "হোটেল", "हॉटेल", "जेवण"],
    "accept": ["accept", "ok", "okay", "fine", "confirm", "yes", "ठीक", "हाँ", "हां", "சரி", "సరే", "ঠিক", "हो"],
    "status": ["status", "when", "time", "delay", "कब", "स्थिति", "समय", "देरी", "எப்போது", "ఎప్పుడు", "কখন", "केव्हा", "कधी"],
}
REPLIES = {
    "en": {"status": "Your current itinerary: {itin}.", "options": "I found these options: {opts}. Say or tap the one you want.",
           "refund": "I can process a full refund to your original payment method. Tap 'Refund' to confirm.",
           "hotel": "{hotel}", "accept": "Great — your itinerary is confirmed: {itin}.", "unknown": "I can tell you your status, show alternatives, arrange a refund, or explain hotel and meal vouchers.",
           "hotel_yes": "Your hotel and meals are covered tonight; show voucher at the transfer desk.", "hotel_no": "Meal vouchers apply for delays over two hours; your current delay is {delay} minutes."},
    "hi": {"status": "आपकी वर्तमान यात्रा: {itin}।", "options": "ये विकल्प उपलब्ध हैं: {opts}। जो चाहिए वह बोलें या चुनें।",
           "refund": "हम आपकी पूरी राशि मूल भुगतान माध्यम में लौटा सकते हैं। पुष्टि के लिए 'रिफ़ंड' दबाएँ।",
           "hotel": "{hotel}", "accept": "बहुत बढ़िया — आपकी यात्रा पक्की है: {itin}।", "unknown": "मैं आपकी स्थिति बता सकता हूँ, विकल्प दिखा सकता हूँ, रिफ़ंड या होटल-भोजन वाउचर में मदद कर सकता हूँ।",
           "hotel_yes": "आज रात होटल और भोजन हमारी ओर से है; ट्रांसफ़र डेस्क पर वाउचर दिखाएँ।", "hotel_no": "दो घंटे से अधिक देरी पर भोजन वाउचर मिलता है; आपकी वर्तमान देरी {delay} मिनट है।"},
    "ta": {"status": "உங்கள் தற்போதைய பயணம்: {itin}.", "options": "இந்த மாற்று வழிகள் உள்ளன: {opts}. வேண்டியதைச் சொல்லுங்கள் அல்லது தேர்ந்தெடுக்கவும்.",
           "refund": "முழுத் தொகையையும் உங்கள் அசல் கட்டண முறைக்குத் திருப்பித் தர முடியும். உறுதிப்படுத்த 'பணம் திருப்பு' அழுத்தவும்.",
           "hotel": "{hotel}", "accept": "நன்று — உங்கள் பயணம் உறுதி செய்யப்பட்டது: {itin}.", "unknown": "உங்கள் பயண நிலை, மாற்று வழிகள், பணம் திருப்புதல், ஹோட்டல் மற்றும் உணவு வவுச்சர் பற்றி உதவ முடியும்.",
           "hotel_yes": "இன்றிரவு ஹோட்டல் மற்றும் உணவு எங்கள் பொறுப்பு; பரிமாற்ற மையத்தில் வவுச்சரைக் காட்டுங்கள்.", "hotel_no": "இரண்டு மணி நேரத்திற்கு மேல் தாமதமானால் உணவு வவுச்சர் வழங்கப்படும்; உங்கள் தற்போதைய தாமதம் {delay} நிமிடங்கள்."},
    "te": {"status": "మీ ప్రస్తుత ప్రయాణం: {itin}.", "options": "ఈ ప్రత్యామ్నాయాలు అందుబాటులో ఉన్నాయి: {opts}. మీకు కావలసినది చెప్పండి లేదా ఎంచుకోండి.",
           "refund": "మీ పూర్తి మొత్తాన్ని అసలు చెల్లింపు విధానానికి తిరిగి ఇవ్వగలము. నిర్ధారించడానికి 'రీఫండ్' నొక్కండి.",
           "hotel": "{hotel}", "accept": "బాగుంది — మీ ప్రయాణం ఖరారైంది: {itin}.", "unknown": "మీ ప్రయాణ స్థితి, ప్రత్యామ్నాయాలు, రీఫండ్, హోటల్ మరియు భోజన వోచర్ల గురించి సహాయం చేయగలను.",
           "hotel_yes": "ఈ రాత్రి హోటల్ మరియు భోజనం మా బాధ్యత; ట్రాన్స్‌ఫర్ డెస్క్ వద్ద వోచర్ చూపించండి.", "hotel_no": "రెండు గంటలకు మించిన ఆలస్యానికి భోజన వోచర్ లభిస్తుంది; మీ ప్రస్తుత ఆలస్యం {delay} నిమిషాలు."},
    "bn": {"status": "আপনার বর্তমান যাত্রা: {itin}।", "options": "এই বিকল্পগুলি উপলব্ধ: {opts}। যেটি চান বলুন বা বেছে নিন।",
           "refund": "আপনার সম্পূর্ণ টাকা মূল পেমেন্ট মাধ্যমে ফেরত দেওয়া যাবে। নিশ্চিত করতে 'রিফান্ড' চাপুন।",
           "hotel": "{hotel}", "accept": "দারুণ — আপনার যাত্রা নিশ্চিত হয়েছে: {itin}।", "unknown": "আমি আপনার যাত্রার অবস্থা, বিকল্প, রিফান্ড এবং হোটেল ও খাবারের ভাউচার নিয়ে সাহায্য করতে পারি।",
           "hotel_yes": "আজ রাতের হোটেল ও খাবারের খরচ আমাদের; ট্রান্সফার ডেস্কে ভাউচার দেখান।", "hotel_no": "দুই ঘণ্টার বেশি দেরিতে খাবারের ভাউচার দেওয়া হয়; আপনার বর্তমান দেরি {delay} মিনিট।"},
    "mr": {"status": "तुमचा सध्याचा प्रवास: {itin}.", "options": "हे पर्याय उपलब्ध आहेत: {opts}. हवा तो सांगा किंवा निवडा.",
           "refund": "तुमची संपूर्ण रक्कम मूळ पेमेंट पद्धतीवर परत करता येईल. खात्री करण्यासाठी 'परतावा' दाबा.",
           "hotel": "{hotel}", "accept": "छान — तुमचा प्रवास निश्चित झाला आहे: {itin}.", "unknown": "मी तुमच्या प्रवासाची स्थिती, पर्याय, परतावा आणि हॉटेल व जेवणाच्या व्हाउचरबद्दल मदत करू शकतो.",
           "hotel_yes": "आज रात्रीचे हॉटेल आणि जेवण आमच्याकडून; ट्रान्सफर डेस्कवर व्हाउचर दाखवा.", "hotel_no": "दोन तासांपेक्षा जास्त उशीर झाल्यास जेवणाचे व्हाउचर मिळते; तुमचा सध्याचा उशीर {delay} मिनिटे आहे."},
}


def assistant(twin, pnr: str, text: str, lang: str | None = None) -> dict:
    v = view(twin, pnr)
    lang = lang or v["passenger"]["lang"]
    opts = options(twin, pnr)
    itin = " → ".join(f"{r['number']} {r['origin']}→{r['dest']} {hhmm(r['dep'])}" for r in v["current"]) or "refund requested"
    delay = max([r.get("delay", 0) or 0 for r in v["current"]] or [0])
    q = text.lower()
    intent = next((k for k, words in INTENT_WORDS.items() if any(wd in q for wd in words)), "unknown")
    idx = None
    for i, o in enumerate(opts):
        if o["numbers"] and any(n.lower() in q for n in o["numbers"]):
            intent, idx = "choose", i

    def fb():
        R = REPLIES.get(lang, REPLIES["en"])
        if intent == "choose":
            return {"reply": f"{opts[idx]['label']} {opts[idx]['dep_hhmm']} → {opts[idx]['arr_hhmm']} ✓", "intent": "choose", "option_index": idx}
        hotel = R["hotel_yes"] if v["state"] == "next_day" else R["hotel_no"].format(delay=delay)
        reply = R.get(intent, R["unknown"]).format(itin=itin, opts="; ".join(f"{o['label']} {o['dep_hhmm']}→{o['arr_hhmm']}" for o in opts[:3]) or "—",
                                                    hotel=hotel)
        return {"reply": reply, "intent": intent, "option_index": None}

    prompt = (
        "You are a multilingual airline & rail disruption assistant at a kiosk/phone line. Reply in the passenger's language "
        f"(ISO '{lang}', native script), max 45 words, warm and precise. Use ONLY these facts.\n"
        f"Passenger: {v['passenger']['name']} tier {v['passenger']['tier']}. "
        f"Special needs: {', '.join(v['passenger']['needs']).replace('_', ' ') or 'none'}. Current itinerary: {itin}. State: {v['state']}. "
        f"Max delay {delay} min. Hotel covered: {v['state'] == 'next_day'}. Meal voucher if delay>120.\n"
        f"Options: {json.dumps([{'index': o['index'], 'label': o['label'], 'dep': o['dep_hhmm'], 'arr': o['arr_hhmm']} for o in opts], ensure_ascii=False)}\n"
        f"Passenger said: \"{text}\"\n"
        "Return JSON {\"reply\": str, \"intent\": \"status|options|refund|hotel|accept|choose|unknown\", \"option_index\": int|null}"
    )
    data, src = llm.json(prompt, fb, validate=lambda d: isinstance(d, dict) and "reply" in d, cache_key=None)
    bus.trace(AGENT, f"[{lang}] PNR {v['pnr']}: “{text[:60]}” → intent {data.get('intent')}", source=src)
    return {**data, "lang": lang, "source": src, "options": opts}
