"""Comms Agent — proactive, personalised, multilingual traveller notifications.

Priority order: special-assistance → premium/business → connecting → everyone else.
Gemini writes one empathetic opener per (language, category); each passenger's
message is then filled deterministically from their own itinerary, so facts
(times, flight numbers, vouchers) are never hallucinated.
"""
from __future__ import annotations

import time
from collections import Counter

from .. import delivery, engine
from ..bus import bus
from ..config import settings
from ..db import get_db
from ..llm import llm
from ..util import hhmm, new_id

AGENT = "Comms"
LANG_NAMES = {"en": "English", "hi": "Hindi", "ta": "Tamil", "te": "Telugu", "bn": "Bengali", "mr": "Marathi"}

T = {
    "en": {
        "pet": "Your pet's place is confirmed on this trip.",
        "delayed": "Dear {name}, {trip} ({route}) is delayed due to {reason}. New departure {time}.",
        "rebooked": "Dear {name}, {trip} is affected by {reason}. We have rebooked you on {new} ({mode}) departing {time}, arriving {arr}.",
        "next_day": "Dear {name}, due to {reason} no same-day option is available. You are confirmed on {new} tomorrow at {time}. Hotel and meals are covered — voucher {voucher}.",
        "meal": "Meal voucher {voucher} added.",
        "link": "Accept, change or refund: {link}",
        "thunderstorm": "a severe thunderstorm at {city}", "signal": "a signal failure near {city}", "technical": "a technical fault at {city}", "flooding": "runway flooding at {city}", "congestion": "heavy congestion at {city}", "weather": "poor visibility and wind limits at {city}",
        "flight": "flight", "train": "train",
    },
    "hi": {
        "pet": "इस यात्रा में आपके पालतू जानवर की जगह पक्की है।",
        "delayed": "प्रिय {name}, {reason} के कारण {trip} ({route}) में देरी है। नया प्रस्थान समय {time}।",
        "rebooked": "प्रिय {name}, {reason} के कारण {trip} प्रभावित है। आपको {new} ({mode}) पर रीबुक किया गया है — प्रस्थान {time}, आगमन {arr}।",
        "next_day": "प्रिय {name}, {reason} के कारण आज कोई विकल्प उपलब्ध नहीं है। आपकी सीट कल {time} बजे {new} पर पक्की है। होटल और भोजन की व्यवस्था हमारी ओर से है — वाउचर {voucher}।",
        "meal": "भोजन वाउचर {voucher} जोड़ा गया।",
        "link": "स्वीकार करें, बदलें या रिफ़ंड लें: {link}",
        "thunderstorm": "{city} में तेज़ आंधी-तूफ़ान", "signal": "{city} के पास सिग्नल खराबी", "technical": "{city} में तकनीकी खराबी", "flooding": "{city} में रनवे पर जलभराव", "congestion": "{city} में भारी यातायात जाम", "weather": "{city} में घना कोहरा और ख़राब मौसम",
        "flight": "उड़ान", "train": "ट्रेन",
    },
    "ta": {
        "pet": "இந்தப் பயணத்தில் உங்கள் செல்லப்பிராணிக்கான இடம் உறுதி செய்யப்பட்டுள்ளது.",
        "delayed": "அன்புள்ள {name}, {reason} காரணமாக {trip} ({route}) தாமதமாகிறது. புதிய புறப்பாடு நேரம் {time}.",
        "rebooked": "அன்புள்ள {name}, {reason} காரணமாக {trip} பாதிக்கப்பட்டுள்ளது. உங்களுக்கு {new} ({mode}) இல் மாற்று பயணம் உறுதி செய்யப்பட்டுள்ளது — புறப்பாடு {time}, வருகை {arr}.",
        "next_day": "அன்புள்ள {name}, {reason} காரணமாக இன்று மாற்று வழி இல்லை. நாளை {time} மணிக்கு {new} இல் உங்கள் இருக்கை உறுதி. ஹோட்டல் மற்றும் உணவு எங்கள் பொறுப்பு — வவுச்சர் {voucher}.",
        "meal": "உணவு வவுச்சர் {voucher} சேர்க்கப்பட்டது.",
        "link": "ஏற்க, மாற்ற அல்லது பணம் திரும்பப் பெற: {link}",
        "thunderstorm": "{city} இல் கடும் இடியுடன் கூடிய புயல்", "signal": "{city} அருகே சிக்னல் கோளாறு", "technical": "{city} இல் தொழில்நுட்பக் கோளாறு", "flooding": "{city} இல் ஓடுபாதையில் வெள்ளம்", "congestion": "{city} இல் கடும் போக்குவரத்து நெரிசல்", "weather": "{city} இல் அடர்ந்த மூடுபனி மற்றும் மோசமான வானிலை",
        "flight": "விமானம்", "train": "ரயில்",
    },
    "te": {
        "pet": "ఈ ప్రయాణంలో మీ పెంపుడు జంతువుకు స్థలం ఖరారైంది.",
        "delayed": "ప్రియమైన {name}, {reason} కారణంగా {trip} ({route}) ఆలస్యమవుతోంది. కొత్త బయలుదేరే సమయం {time}.",
        "rebooked": "ప్రియమైన {name}, {reason} కారణంగా {trip} ప్రభావితమైంది. మిమ్మల్ని {new} ({mode}) లో రీబుక్ చేశాము — బయలుదేరడం {time}, చేరుకోవడం {arr}.",
        "next_day": "ప్రియమైన {name}, {reason} కారణంగా ఈరోజు ప్రత్యామ్నాయం లేదు. రేపు {time} కి {new} లో మీ సీటు ఖరారైంది. హోటల్ మరియు భోజనం మా బాధ్యత — వోచర్ {voucher}.",
        "meal": "భోజన వోచర్ {voucher} జోడించబడింది.",
        "link": "అంగీకరించండి, మార్చండి లేదా రీఫండ్ పొందండి: {link}",
        "thunderstorm": "{city} లో తీవ్ర ఉరుములతో కూడిన తుఫాను", "signal": "{city} సమీపంలో సిగ్నల్ లోపం", "technical": "{city} లో సాంకేతిక లోపం", "flooding": "{city} లో రన్‌వేపై వరద నీరు", "congestion": "{city} లో తీవ్ర రద్దీ", "weather": "{city} లో దట్టమైన పొగమంచు మరియు ప్రతికూల వాతావరణం",
        "flight": "విమానం", "train": "రైలు",
    },
    "bn": {
        "pet": "এই যাত্রায় আপনার পোষা প্রাণীর জায়গা নিশ্চিত।",
        "delayed": "প্রিয় {name}, {reason} কারণে {trip} ({route}) দেরিতে ছাড়বে। নতুন ছাড়ার সময় {time}।",
        "rebooked": "প্রিয় {name}, {reason} কারণে {trip} প্রভাবিত হয়েছে। আপনাকে {new} ({mode})-এ রিবুক করা হয়েছে — ছাড়বে {time}, পৌঁছাবে {arr}।",
        "next_day": "প্রিয় {name}, {reason} কারণে আজ কোনো বিকল্প নেই। আগামীকাল {time}-এ {new}-এ আপনার আসন নিশ্চিত। হোটেল ও খাবারের ব্যবস্থা আমাদের — ভাউচার {voucher}।",
        "meal": "খাবারের ভাউচার {voucher} যোগ করা হয়েছে।",
        "link": "গ্রহণ, পরিবর্তন বা রিফান্ড: {link}",
        "thunderstorm": "{city}-তে প্রবল বজ্রঝড়ের", "signal": "{city}-র কাছে সিগন্যাল ত্রুটির", "technical": "{city}-তে যান্ত্রিক ত্রুটির", "flooding": "{city}-তে রানওয়ে জলমগ্ন হওয়ার", "congestion": "{city}-তে প্রবল যানজটের", "weather": "{city}-তে ঘন কুয়াশা ও খারাপ আবহাওয়ার",
        "flight": "ফ্লাইট", "train": "ট্রেন",
    },
    "mr": {
        "pet": "या प्रवासात तुमच्या पाळीव प्राण्याची जागा निश्चित आहे.",
        "delayed": "प्रिय {name}, {reason} मुळे {trip} ({route}) ला उशीर होत आहे. नवीन सुटण्याची वेळ {time}.",
        "rebooked": "प्रिय {name}, {reason} मुळे {trip} प्रभावित झाली आहे. आम्ही तुम्हाला {new} ({mode}) वर रीबुक केले आहे — सुटणे {time}, पोहोचणे {arr}.",
        "next_day": "प्रिय {name}, {reason} मुळे आज पर्याय उपलब्ध नाही. उद्या {time} वाजता {new} वर तुमची जागा निश्चित आहे. हॉटेल व जेवणाची व्यवस्था आमच्याकडून — व्हाउचर {voucher}.",
        "meal": "जेवण व्हाउचर {voucher} जोडले.",
        "link": "स्वीकारा, बदला किंवा परतावा घ्या: {link}",
        "thunderstorm": "{city} येथे तीव्र वादळ", "signal": "{city} जवळ सिग्नल बिघाड", "technical": "{city} येथे तांत्रिक बिघाड", "flooding": "{city} येथे धावपट्टीवरील पूर", "congestion": "{city} येथे मोठी वाहतूक कोंडी", "weather": "{city} येथे दाट धुके व खराब हवामान",
        "flight": "विमान", "train": "रेल्वे",
    },
}


def _openers(event: dict, langs: set, cats: set) -> tuple[dict, str]:
    """One empathetic opening line per (lang, category) from Gemini; empty on fallback."""
    if not llm.enabled:
        return {}, "rules"
    prompt = (
        "Write one short, warm, empathetic opening sentence (max 14 words) for a passenger disruption notification "
        "for each language and category below. No facts, no times, no flight numbers — just empathy and reassurance.\n"
        f"Cause: {event['title']}. Languages: {sorted(langs)} (ISO codes). Categories: {sorted(cats)} "
        "(delayed = flight/train delayed, rebooked = moved to another service, next_day = overnight with hotel).\n"
        "Return JSON {\"<lang>\": {\"<category>\": \"sentence\"}} in the native script of each language."
    )
    data, src = llm.json(prompt, lambda: {}, validate=lambda d: isinstance(d, dict))
    return data or {}, src


def compose(pax: dict, booking: dict, trips: dict, event: dict, a: dict | None, delay: float | None,
            new_dep: float | None, opener: str | None, voucher: str) -> tuple[str, str]:
    lang = pax["lang"] if pax["lang"] in T else "en"
    t = T[lang]
    city = event.get("city") or event.get("station")
    reason = t.get(event.get("reason_key", "technical"), t["technical"]).format(city=city)
    first = trips[booking["legs"][0]]
    route = f"{first['origin']}→{trips[booking['legs'][-1]]['dest']}"
    link = f"{settings.portal_base}/passenger/{booking['pnr']}"
    hit = booking["legs"][0] if a is None else next((lg for lg in booking["legs"] if lg not in a["legs"]), booking["legs"][0])
    trip_label = trips[hit]["number"]
    if a is None:
        cat = "delayed"
        body = t["delayed"].format(name=pax["name"].split()[0], trip=trip_label, route=route, reason=reason, time=hhmm(new_dep))
        if delay and delay > 120:
            body += " " + t["meal"].format(voucher=voucher)
    elif a["kind"] == "next_day":
        cat = "next_day"
        body = t["next_day"].format(name=pax["name"].split()[0], reason=reason, new=a["new_legs"][0],
                                    time=hhmm(a["new_dep"] % 1440), voucher=voucher)
    else:
        cat = "rebooked"
        new = " + ".join(trips[x]["number"] if x in trips else f"{x} (partner)" for x in a["new_legs"])
        mode = t["train"] if a["kind"] == "rail" else t["flight"]
        body = t["rebooked"].format(name=pax["name"].split()[0], trip=trip_label, reason=reason, new=new, mode=mode,
                                    time=hhmm(a["new_dep"]), arr=hhmm(a["new_arr"]))
    if a is not None and a.get("pet"):  # only when this plan reserved the place
        body += " " + t["pet"]
    msg = (opener + " " if opener else "") + body + " " + t["link"].format(link=link)
    return cat, msg


def notify(twin, event: dict, plan: dict) -> dict:
    world = twin.world
    trips, bookings, pax_all = world["trips"], world["bookings"], world["passengers"]
    est = plan["est"]
    assignments = {a["booking"]: a for a in plan["assignments"]}
    # delayed (not rebooked) bookings under this plan
    delayed = {}
    for tid, e in est.items():
        if e.get("status") == "delayed":
            for bid in twin.booking_idx.get(tid, []):
                if bid not in assignments and bid not in twin.locked:
                    legs = bookings[bid]["legs"]
                    if legs[0] == tid or legs[-1] == tid:
                        delayed[bid] = (e["delay"], est.get(legs[0], {}).get("dep", trips[legs[0]]["sched_dep"]))
    targets = list(assignments.keys()) + [b for b in delayed if b not in assignments]
    targets.sort(key=lambda bid: -engine.priority_score(pax_all[bookings[bid]["pax_id"]], bookings[bid]))
    langs = set(T)  # every language, so the traveller page can switch language for any passenger
    cats = {"delayed", "rebooked", "next_day"}
    openers, osrc = _openers(event, langs, cats)
    rows, preview = [], []
    by_lang, by_chan, by_cat = Counter(), Counter(), Counter()
    ts = time.time()
    # replace previous notifications for this disruption (re-plan) — keep history in DB
    for i, bid in enumerate(targets):
        b = bookings[bid]
        p = pax_all[b["pax_id"]]
        a = assignments.get(bid)
        d, nd = delayed.get(bid, (None, None))
        voucher = f"V{b['pnr'][:3]}{(i * 7919) % 9000 + 1000}"
        ckey = "next_day" if a and a["kind"] == "next_day" else "rebooked" if a else "delayed"
        op = (openers.get(p["lang"]) or {}).get(ckey)
        cat, msg = compose(p, b, trips, event, a, d, nd, op, voucher)
        # the same message in every supported language (traveller page language switch + read aloud)
        i18n = {L: msg if L == p["lang"] else
                compose({**p, "lang": L}, b, trips, event, a, d, nd, (openers.get(L) or {}).get(ckey), voucher)[1]
                for L in T}
        prio = engine.priority_score(p, b)
        n = {"id": new_id("NTF", 12), "disruption_id": event["id"], "pax_id": p["id"], "pnr": b["pnr"], "name": p["name"],
             "channel": p["channel"], "to": p["email"] if p["channel"] == "email" else p["phone"],
             "lang": p["lang"], "category": cat, "content": msg, "content_i18n": i18n, "status": "delivered",
             "priority": prio, "ts": ts + i * 0.001, "revision": plan["revision"], "tier": p["tier"], "needs": p["needs"]}
        rows.append(n)
        twin.notifications.append(n)
        twin.notif_by_pnr[b["pnr"]].append(n)
        by_lang[p["lang"]] += 1
        by_chan[p["channel"]] += 1
        by_cat[cat] += 1
        if len(preview) < 60:
            preview.append(n)
    try:
        get_db().bulk_insert("notifications", [{k: r[k] for k in ("id", "disruption_id", "pax_id", "pnr", "channel", "lang",
                                                                   "category", "content", "status", "priority", "ts")} for r in rows])
    except Exception:
        pass
    twin.kpi["notified"] += len(rows)
    stats = {"disruption_id": event["id"], "total": len(rows), "by_lang": dict(by_lang), "by_channel": dict(by_chan),
             "by_category": dict(by_cat), "priority_first": sum(1 for r in rows if r["priority"] >= 30),
             "preview": preview, "opener_source": osrc, "revision": plan["revision"]}
    bus.emit("notifications", stats)
    bus.trace(AGENT, f"Sent {len(rows):,} personalised notifications in {len(by_lang)} languages "
                     f"({', '.join(f'{LANG_NAMES.get(k, k)} {v}' for k, v in by_lang.most_common())}); "
                     f"{stats['priority_first']} priority passengers first. Channels: "
                     + ", ".join(f"{k} {v}" for k, v in by_chan.most_common()), source=osrc, disruption_id=event["id"])
    twin.log("agent:comms", "notifications_sent", {k: v for k, v in stats.items() if k != "preview"}, event["id"])
    delivery.auto_deliver(rows, event["id"])  # one real SMS/WhatsApp to the demo phone, when configured
    return stats
