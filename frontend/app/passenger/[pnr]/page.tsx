"use client";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { API, api, post } from "@/lib/api";
import { LANG, SPEECH_LANG, hhmm, isPet, needLabel } from "@/lib/format";
import { useAutoClear } from "@/lib/useAutoClear";
import ThemeToggle from "@/components/ThemeToggle";
import { ModeIcon } from "@/components/icons";
import { BedDouble, Mic, PawPrint, Square, Volume2 } from "lucide-react";

const UI: Record<string, Record<string, string>> = {
  en: { hello: "Hello", trip: "Your trip", original: "Originally booked", now: "Current itinerary", options: "Other options", accept: "Accept this plan", refund: "Full refund", choose: "Choose", ask: "Ask our assistant", speak: "Tap to speak", seats: "seats", via: "via", msgs: "Messages", confirmed: "Confirmed",
        listen: "Listen", stop: "Stop", delayed: "delayed", on_time: "on time", cancelled: "cancelled", refundReq: "Refund requested", placeholder: "Type your question…", tomorrow: "Tomorrow · hotel & meals included", noChange: "Your trip is on time. No change needed." },
  hi: { hello: "नमस्ते", trip: "आपकी यात्रा", original: "मूल बुकिंग", now: "वर्तमान यात्रा", options: "अन्य विकल्प", accept: "यह योजना स्वीकार करें", refund: "पूरा रिफ़ंड", choose: "चुनें", ask: "सहायक से पूछें", speak: "बोलने के लिए दबाएँ", seats: "सीटें", via: "होकर", msgs: "संदेश", confirmed: "पक्का",
        listen: "सुनें", stop: "रोकें", delayed: "विलंबित", on_time: "समय पर", cancelled: "रद्द", refundReq: "रिफ़ंड का अनुरोध किया गया", placeholder: "अपना सवाल लिखें…", tomorrow: "कल · होटल और भोजन शामिल", noChange: "आपकी यात्रा समय पर है। कोई बदलाव ज़रूरी नहीं।" },
  ta: { hello: "வணக்கம்", trip: "உங்கள் பயணம்", original: "முதல் முன்பதிவு", now: "தற்போதைய பயணம்", options: "மற்ற விருப்பங்கள்", accept: "இந்தத் திட்டத்தை ஏற்கவும்", refund: "முழுப் பணம் திருப்பு", choose: "தேர்வு", ask: "உதவியாளரிடம் கேளுங்கள்", speak: "பேச அழுத்தவும்", seats: "இருக்கைகள்", via: "வழியாக", msgs: "செய்திகள்", confirmed: "உறுதி",
        listen: "கேளுங்கள்", stop: "நிறுத்து", delayed: "தாமதம்", on_time: "சரியான நேரம்", cancelled: "ரத்து", refundReq: "பணம் திருப்பக் கோரப்பட்டது", placeholder: "உங்கள் கேள்வியை எழுதுங்கள்…", tomorrow: "நாளை · ஹோட்டல் மற்றும் உணவு உட்பட", noChange: "உங்கள் பயணம் சரியான நேரத்தில் உள்ளது. மாற்றம் தேவையில்லை." },
  te: { hello: "నమస్కారం", trip: "మీ ప్రయాణం", original: "అసలు బుకింగ్", now: "ప్రస్తుత ప్రయాణం", options: "ఇతర ఎంపికలు", accept: "ఈ ప్రణాళికను అంగీకరించండి", refund: "పూర్తి రీఫండ్", choose: "ఎంచుకోండి", ask: "సహాయకుడిని అడగండి", speak: "మాట్లాడటానికి నొక్కండి", seats: "సీట్లు", via: "మీదుగా", msgs: "సందేశాలు", confirmed: "ఖరారైంది",
        listen: "వినండి", stop: "ఆపు", delayed: "ఆలస్యం", on_time: "సమయానికి", cancelled: "రద్దు", refundReq: "రీఫండ్ అభ్యర్థించారు", placeholder: "మీ ప్రశ్న రాయండి…", tomorrow: "రేపు · హోటల్ మరియు భోజనం సహా", noChange: "మీ ప్రయాణం సమయానికి ఉంది. ఎలాంటి మార్పు అవసరం లేదు." },
  bn: { hello: "নমস্কার", trip: "আপনার যাত্রা", original: "মূল বুকিং", now: "বর্তমান যাত্রা", options: "অন্যান্য বিকল্প", accept: "এই পরিকল্পনা গ্রহণ করুন", refund: "সম্পূর্ণ রিফান্ড", choose: "বেছে নিন", ask: "সহায়কের কাছে জানতে চান", speak: "বলতে চাপুন", seats: "আসন", via: "হয়ে", msgs: "বার্তা", confirmed: "নিশ্চিত",
        listen: "শুনুন", stop: "থামান", delayed: "বিলম্বিত", on_time: "সময়মতো", cancelled: "বাতিল", refundReq: "রিফান্ডের অনুরোধ করা হয়েছে", placeholder: "আপনার প্রশ্ন লিখুন…", tomorrow: "আগামীকাল · হোটেল ও খাবার সহ", noChange: "আপনার যাত্রা সময়মতো আছে। কোনো পরিবর্তনের দরকার নেই।" },
  mr: { hello: "नमस्कार", trip: "तुमचा प्रवास", original: "मूळ बुकिंग", now: "सध्याचा प्रवास", options: "इतर पर्याय", accept: "ही योजना स्वीकारा", refund: "पूर्ण परतावा", choose: "निवडा", ask: "सहाय्यकाला विचारा", speak: "बोलण्यासाठी दाबा", seats: "जागा", via: "मार्गे", msgs: "संदेश", confirmed: "निश्चित",
        listen: "ऐका", stop: "थांबवा", delayed: "उशीर", on_time: "वेळेवर", cancelled: "रद्द", refundReq: "परताव्याची विनंती केली", placeholder: "तुमचा प्रश्न लिहा…", tomorrow: "उद्या · हॉटेल व जेवण समाविष्ट", noChange: "तुमचा प्रवास वेळेवर आहे. कोणताही बदल आवश्यक नाही." },
};
// quick questions per language (their keywords are understood by the assistant even without Gemini)
const CHIPS: Record<string, string[]> = {
  en: ["When do I leave?", "Any train option?", "I want a refund", "Do I get a hotel?"],
  hi: ["मेरी फ्लाइट कब है?", "कोई ट्रेन विकल्प?", "मुझे रिफंड चाहिए", "होटल मिलेगा?"],
  ta: ["நான் எப்போது புறப்படுவேன்?", "ரயில் விருப்பம் உண்டா?", "பணம் திரும்ப வேண்டும்", "ஹோட்டல் கிடைக்குமா?"],
  te: ["నేను ఎప్పుడు బయలుదేరుతాను?", "రైలు ఎంపిక ఉందా?", "నాకు రీఫండ్ కావాలి", "హోటల్ లభిస్తుందా?"],
  bn: ["আমি কখন রওনা দেব?", "কোনো ট্রেনের বিকল্প আছে?", "আমি রিফান্ড চাই", "হোটেল পাব?"],
  mr: ["मी कधी निघणार?", "ट्रेनचा पर्याय आहे का?", "मला परतावा हवा आहे", "हॉटेल मिळेल का?"],
};

// the page already is the self service link, so hide "…refund: http://…" and end the sentence instead
const stripLink = (s: string) => s.replace(/:?\s*https?:\/\/\S+/g, ".").replace(/\.\s*\./g, ".").replace(/\s+/g, " ").trim();

// recorded audio (webm/ogg) -> 16 kHz mono 16-bit WAV, base64; used by the AEGIS speech fallback
async function toWavBase64(blob: Blob): Promise<string> {
  const Ctx = (window as any).AudioContext || (window as any).webkitAudioContext;
  const ctx = new Ctx();
  const audio: AudioBuffer = await ctx.decodeAudioData(await blob.arrayBuffer());
  ctx.close();
  const rate = 16000;
  const off = new OfflineAudioContext(1, Math.max(1, Math.ceil(audio.duration * rate)), rate);
  const src = off.createBufferSource();
  src.buffer = audio;
  src.connect(off.destination);
  src.start();
  const pcm = (await off.startRendering()).getChannelData(0);
  const view = new DataView(new ArrayBuffer(44 + pcm.length * 2));
  const str = (o: number, t: string) => [...t].forEach((c, i) => view.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF"); view.setUint32(4, 36 + pcm.length * 2, true); str(8, "WAVE"); str(12, "fmt ");
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  str(36, "data"); view.setUint32(40, pcm.length * 2, true);
  for (let i = 0; i < pcm.length; i++) view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, pcm[i])) * 0x7fff, true);
  const bytes = new Uint8Array(view.buffer);
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}
const MIC_BLOCKED = "Microphone is blocked. Click the icon at the left of the address bar, allow Microphone for this site, then tap the microphone button again.";

// pick the best installed voice for a language; Marathi can fall back to a Hindi voice (same Devanagari script)
function pickVoice(lang: string): { voice: SpeechSynthesisVoice | null; fallback: boolean } {
  if (typeof window === "undefined" || !window.speechSynthesis) return { voice: null, fallback: false };
  const voices = window.speechSynthesis.getVoices();
  const want = (SPEECH_LANG[lang] || "en-IN").toLowerCase();
  const base = want.split("-")[0];
  const score = (v: SpeechSynthesisVoice) => (/natural|online|google/i.test(v.name) ? 1 : 0);
  const best = (list: SpeechSynthesisVoice[]) => list.sort((x, y) => score(y) - score(x))[0] || null;
  const exact = best(voices.filter((v) => v.lang.toLowerCase().replace("_", "-") === want));
  if (exact) return { voice: exact, fallback: false };
  const sameLang = best(voices.filter((v) => v.lang.toLowerCase().startsWith(base)));
  if (sameLang) return { voice: sameLang, fallback: false };
  if (base === "mr") {
    const hi = best(voices.filter((v) => v.lang.toLowerCase().startsWith("hi")));
    if (hi) return { voice: hi, fallback: true };
  }
  return { voice: null, fallback: true };
}

export default function PassengerPortal() {
  const params = useParams();
  const pnr = String(params?.pnr || "").toUpperCase();
  const [v, setV] = useState<any>(null);
  const [opts, setOpts] = useState<any[]>([]);
  const [err, setErr] = useState<string | null>(null); // transient, disappears after 5 s
  const [loadErr, setLoadErr] = useState<string | null>(null); // the booking can't be opened at all: full-page, stays
  const lostRef = useRef(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [lang, setLang] = useState("en");
  const [chat, setChat] = useState<{ who: "me" | "bot"; text: string; src?: string }[]>([]);
  const [text, setText] = useState("");
  const [mic, setMic] = useState<{ state: "idle" | "listening" | "recording" | "thinking"; note?: string }>({ state: "idle" });
  const listening = mic.state !== "idle";
  const mediaRef = useRef<MediaRecorder | null>(null);
  const [speaking, setSpeaking] = useState<"message" | "chat" | null>(null); // what is being read aloud
  const [voiceNote, setVoiceNote] = useState<string | null>(null);
  const [, setVoicesReady] = useState(0);
  const recRef = useRef<any>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const utterRef = useRef<SpeechSynthesisUtterance | null>(null); // Chrome drops onend if the utterance is garbage collected
  const speechId = useRef(0); // bumped on every start/stop, so late events from older speech are ignored
  useAutoClear(err, () => setErr(null));
  useAutoClear(voiceNote, () => setVoiceNote(null));
  useAutoClear(mic.state === "idle" && mic.note ? mic : null, () => setMic({ state: "idle" }));
  const stopSpeech = () => {
    speechId.current++;
    utterRef.current = null;
    setSpeaking(null);
    if (typeof window !== "undefined") window.speechSynthesis?.cancel();
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current = null;
    }
  };

  // voices load asynchronously in Chrome / Edge
  useEffect(() => {
    if (typeof window === "undefined" || !window.speechSynthesis) return;
    const upd = () => setVoicesReady((n) => n + 1);
    upd();
    window.speechSynthesis.addEventListener("voiceschanged", upd);
    return () => {
      window.speechSynthesis.removeEventListener("voiceschanged", upd);
      stopSpeech();
    };
  }, []);
  // switching language stops any reading in the old language
  useEffect(() => {
    stopSpeech();
    setVoiceNote(null);
  }, [lang]);

  const load = useCallback(async () => {
    try {
      const view = await api(`/api/passengers/${pnr}`);
      setV(view);
      setOpts(await api(`/api/passengers/${pnr}/options`));
      setLoadErr(null);
      lostRef.current = false;
      return view;
    } catch (e: any) {
      setLoadErr(e.message);
      // this runs every 10 s: report an outage once, not on every retry
      if (!lostRef.current) setErr(e.message);
      lostRef.current = true;
    }
  }, [pnr]);

  useEffect(() => {
    load(); // the page always opens in English; the traveller can switch language with the selector
    const iv = setInterval(load, 10000);
    return () => clearInterval(iv);
  }, [load]);

  const t = UI[lang] || UI.en;
  const act = async (body: any, key: string) => {
    setBusy(key);
    try {
      const view = await post(`/api/passengers/${pnr}/choice`, body);
      setV(view);
      setOpts(await api(`/api/passengers/${pnr}/options`));
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(null);
    }
  };

  // Read aloud in the selected language: the browser's own voice when it has one for that language,
  // otherwise a natural voice generated by the AEGIS server (never a voice of another language, which
  // would skip the native script and read only the English words and numbers).
  const speak = (s: string, source: "message" | "chat") => {
    const clean = stripLink(s);
    stopSpeech();
    setVoiceNote(null);
    setSpeaking(source);
    const id = speechId.current;
    const done = () => {
      if (id === speechId.current) setSpeaking(null);
    };
    const { voice, fallback } = pickVoice(lang);
    const synth = typeof window !== "undefined" ? window.speechSynthesis : undefined;
    if (synth && voice && !fallback) {
      const u = new SpeechSynthesisUtterance(clean);
      u.lang = SPEECH_LANG[lang] || "en-IN";
      u.voice = voice;
      u.onend = done;
      u.onerror = done;
      utterRef.current = u;
      synth.speak(u);
      return;
    }
    fetch(`${API}/api/tts`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: clean, lang }) })
      .then((r) => {
        if (!r.ok) throw new Error(String(r.status));
        return r.blob();
      })
      .then((blob) => {
        if (id !== speechId.current) return; // stopped while the voice was being generated
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        audioRef.current = audio;
        audio.onended = () => {
          URL.revokeObjectURL(url);
          done();
        };
        audio.onerror = done;
        return audio.play();
      })
      .catch(() => {
        if (id !== speechId.current) return;
        setVoiceNote(`Could not read aloud in ${LANG[lang] || lang}: this browser has no ${LANG[lang] || lang} voice and the speech service is unreachable (check the internet). Microsoft Edge has natural voices for all Indian languages.`);
        done();
      });
  };

  const send = async (msg: string) => {
    if (!msg.trim()) return;
    stopSpeech();
    setChat((c) => [...c, { who: "me", text: msg }]);
    setText("");
    try {
      const r = await post("/api/assistant", { pnr, text: msg, lang });
      setChat((c) => [...c, { who: "bot", text: r.reply, src: r.source }]);
      speak(r.reply, "chat");
      // voice rebooking: the assistant's decision is executed like a tap (refund still needs the Refund button)
      const opt = r.option_index !== null && r.option_index !== undefined ? r.options?.[r.option_index] : null;
      if (r.intent === "choose" && opt && !v?.locked) {
        await act({ action: "option", index: opt.index }, `o${opt.index}`);
        setChat((c) => [...c, { who: "bot", text: `✓ ${t.confirmed}: ${opt.label} ${opt.dep_hhmm} → ${opt.arr_hhmm}` }]);
      } else if (r.intent === "accept" && !v?.locked) {
        await act({ action: "accept" }, "accept");
        setChat((c) => [...c, { who: "bot", text: `✓ ${t.confirmed}` }]);
      }
    } catch (e: any) {
      setErr(e.message);
    }
  };

  // AEGIS speech fallback: record a short clip and let Gemini transcribe it (any browser, all six languages)
  const startRecording = (stream: MediaStream, note?: string) => {
    let rec: MediaRecorder;
    try {
      rec = new MediaRecorder(stream);
    } catch {
      stream.getTracks().forEach((t) => t.stop());
      setMic({ state: "idle", note: "This browser can't record audio. Please type your question." });
      return;
    }
    const chunks: Blob[] = [];
    rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    rec.onstop = async () => {
      clearTimeout(timer);
      stream.getTracks().forEach((t) => t.stop());
      setMic({ state: "thinking", note: "Understanding what you said…" });
      try {
        const wav = await toWavBase64(new Blob(chunks, { type: rec.mimeType }));
        const r = await post("/api/transcribe", { audio_base64: wav, mime: "audio/wav", lang });
        if (r.text) {
          setMic({ state: "idle" });
          send(r.text);
        } else setMic({ state: "idle", note: "I didn't catch that. Tap the microphone and try again, a little closer to the microphone." });
      } catch (e: any) {
        setMic({ state: "idle", note: e.message || "Speech recognition failed. Please type your question." });
      }
    };
    mediaRef.current = rec;
    rec.start();
    const timer = setTimeout(() => rec.state === "recording" && rec.stop(), 12000);
    setMic({ state: "recording", note: note || `Recording in ${LANG[lang]}. Tap the microphone again when you finish (12 s max).` });
  };

  const listen = async () => {
    if (mic.state === "listening") return recRef.current?.stop();
    if (mic.state === "recording") return mediaRef.current?.stop();
    if (mic.state === "thinking") return;
    stopSpeech(); // don't let the microphone hear the assistant
    // 1. ask for the microphone first, so a blocked or missing mic gets a clear message
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e: any) {
      const name = e?.name || "";
      setMic({
        state: "idle",
        note: name === "NotAllowedError" || name === "SecurityError" ? MIC_BLOCKED
          : name === "NotFoundError" ? "No microphone found. Connect one, or type your question."
          : name === "NotReadableError" ? "The microphone is being used by another app. Close it and try again."
          : `Microphone unavailable (${name || e}). You can type your question.`,
      });
      return;
    }
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) return startRecording(stream);
    stream.getTracks().forEach((t) => t.stop());
    // 2. the browser's own recogniser: live words in the box, sends when you stop talking
    const rec = new SR();
    rec.lang = SPEECH_LANG[lang] || "en-IN";
    rec.interimResults = true;
    rec.continuous = false;
    let finalText = "";
    let lastInterim = "";
    let switched = false;
    rec.onresult = (e: any) => {
      let interim = "";
      for (let i = e.resultIndex; i < e.results.length; i++) {
        if (e.results[i].isFinal) finalText += e.results[i][0].transcript;
        else interim += e.results[i][0].transcript;
      }
      lastInterim = interim;
      setText(finalText + interim);
    };
    rec.onerror = async (e: any) => {
      const code = e.error;
      // the browser's speech service is unreachable or doesn't know this language: switch to AEGIS speech
      if (["network", "language-not-supported", "service-not-allowed"].includes(code)) {
        switched = true;
        try {
          startRecording(await navigator.mediaDevices.getUserMedia({ audio: true }),
            `The browser's speech service isn't available (${code}), so AEGIS is listening instead. Speak now, then tap the microphone.`);
        } catch {
          setMic({ state: "idle", note: MIC_BLOCKED });
        }
        return;
      }
      const note = code === "no-speech" ? "I didn't hear anything. Tap the microphone and start speaking straight away."
        : code === "audio-capture" ? "No microphone found. Connect one, or type your question."
        : code === "not-allowed" ? MIC_BLOCKED
        : code === "aborted" ? undefined : `Voice input stopped (${code}). Tap the microphone to try again.`;
      setMic({ state: "idle", note });
    };
    rec.onend = () => {
      if (switched) return;
      setMic((m) => (m.state === "listening" ? { state: "idle" } : m));
      // Chrome often ends short phrases without marking them final: use what was heard
      const heard = (finalText + lastInterim).trim();
      if (heard) send(heard);
    };
    recRef.current = rec;
    setMic({ state: "listening", note: `Listening in ${LANG[lang]}… speak now. Tap the microphone to stop.` });
    try {
      rec.start();
    } catch {
      startRecording(await navigator.mediaDevices.getUserMedia({ audio: true }));
    }
  };

  if (loadErr && !v) return <div className="min-h-screen grid place-items-center text-warn p-6">{loadErr} — <a className="underline ml-1" href="/passenger">try another PNR</a></div>;
  if (!v) return <div className="min-h-screen grid place-items-center text-dim">Loading…</div>;

  const Row = ({ r }: { r: any }) => (
    <div className="flex items-center gap-3 py-2">
      <ModeIcon mode={r.mode} size={22} strokeWidth={1.7} className="text-fg2 shrink-0" />
      <div className="flex-1">
        <div className="font-semibold num">{r.number} <span className="text-dim font-normal">{r.origin} → {r.dest}</span></div>
        <div className="text-[12px] text-dim num">{hhmm(r.dep)} → {hhmm(r.arr)} {r.delay > 0 && <span className="text-caution">(+{r.delay} min)</span>}</div>
      </div>
      <span className={`chip border ${r.status === "cancelled" ? "border-warn/50 text-warnfg" : r.status === "delayed" ? "border-caution/50 text-cautionfg" : "border-ok/40 text-okfg"}`}>{t[r.status] || String(r.status).replace("_", " ")}</span>
    </div>
  );
  const latest = v.notifications?.[v.notifications.length - 1];
  const message: string = latest ? latest.content_i18n?.[lang] || latest.content : "";

  return (
    <div className="min-h-screen px-4 py-6 flex justify-center">
      <div className="w-full max-w-md space-y-4">
        <div className="flex items-center justify-between">
          <div>
            <div className="text-dim text-sm">{t.hello},</div>
            <div className="text-xl font-bold">{v.passenger.name}</div>
            <div className="text-[12px] text-dim num">PNR {v.pnr} · {v.origin} → {v.dest} · {v.cls === "J" ? "Business" : "Economy"}
              {v.passenger.tier !== "none" && <span className="chip ml-1 border border-caution/40 text-cautionfg">{v.passenger.tier}</span>}
              {v.passenger.needs?.filter(isPet).map((x: string) => <span key={x} className="chip ml-1 border border-act/40 text-actfg"><PawPrint size={12} aria-hidden="true" /> {needLabel(x)}</span>)}</div>
          </div>
          <div className="flex items-center gap-1.5">
          <ThemeToggle />
          <select value={lang} onChange={(e) => setLang(e.target.value)} className="btn !px-2" aria-label="Language">
            {Object.entries(LANG).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
          </div>
        </div>

        {latest && (
          <div className="panel p-4 border-ai/40 slide-in">
            <div className="panel-h mb-1">{t.msgs} · {latest.channel}</div>
            <div className="text-[14px] leading-relaxed" lang={lang}>{stripLink(message)}</div>
            <div className="flex items-center gap-2 mt-3">
              <button type="button" className={`btn ${speaking === "message" ? "btn-danger" : "btn-ai"} !py-1.5`}
                onClick={() => (speaking === "message" ? stopSpeech() : speak(message, "message"))}>
                {speaking === "message" ? <Square size={14} aria-hidden="true" /> : <Volume2 size={15} aria-hidden="true" />} {speaking === "message" ? t.stop : t.listen}
              </button>
              <span className="text-[11px] text-dim">{LANG[lang]}</span>
            </div>
            {voiceNote && <div className="text-[11px] text-caution mt-2">{voiceNote}</div>}
          </div>
        )}

        <div className="panel p-4">
          <div className="panel-h">{t.now}</div>
          {v.current.length ? v.current.map((r: any, i: number) => <Row key={i} r={r} />) : <div className="py-2 text-cautionfg">{t.refundReq}</div>}
          {v.locked && <div className="text-[12px] text-ok mt-1">✓ {t.confirmed}: {v.choice}</div>}
          {v.state !== "original" && (
            <details className="mt-2 text-[12px] text-dim">
              <summary className="cursor-pointer">{t.original}</summary>
              {v.original.map((r: any, i: number) => <Row key={i} r={r} />)}
            </details>
          )}
          {!v.locked && (
            <div className="grid grid-cols-2 gap-2 mt-3">
              <button className="btn btn-ok" disabled={!!busy} onClick={() => act({ action: "accept" }, "accept")}>{busy === "accept" ? "…" : `✓ ${t.accept}`}</button>
              <button className="btn" disabled={!!busy} onClick={() => act({ action: "refund" }, "refund")}>{t.refund}</button>
            </div>
          )}
        </div>

        {!v.locked && (
          <div className="panel p-4">
            <div className="panel-h mb-1">{t.options}</div>
            {opts.length === 0 && <div className="text-[13px] text-ok py-2">{t.noChange}</div>}
            {opts.map((o) => (
              <div key={o.index} className="flex items-center gap-3 py-2 border-t border-line/60 first:border-0">
                {o.mode === "next_day" ? <BedDouble size={22} strokeWidth={1.7} aria-hidden="true" className="text-fg2 shrink-0" /> : <ModeIcon mode={o.mode} size={22} strokeWidth={1.7} className="text-fg2 shrink-0" />}
                <div className="flex-1">
                  <div className="font-semibold num">{o.mode === "next_day" ? o.numbers[0] : o.label}</div>
                  {o.mode === "next_day" && <div className="text-[12px] text-cautionfg">{t.tomorrow}</div>}
                  <div className="text-[12px] text-dim num">{o.dep_hhmm} → {o.arr_hhmm}{o.via.length ? ` · ${t.via} ${o.via.join(", ")}` : ""}{o.mode !== "next_day" ? ` · ${o.seats} ${t.seats}` : ""}</div>
                </div>
                <button className="btn btn-primary !py-1.5" disabled={!!busy} onClick={() => act({ action: "option", index: o.index }, `o${o.index}`)}>{busy === `o${o.index}` ? "…" : t.choose}</button>
              </div>
            ))}
          </div>
        )}

        <div className="panel p-4">
          <div className="flex items-center justify-between min-h-9 mb-2">
            <div className="panel-h">{t.ask}</div>
            {speaking === "chat" && (
              <button type="button" className="btn btn-danger !py-1.5" onClick={stopSpeech}>
                <Square size={14} aria-hidden="true" /> {t.stop}
              </button>
            )}
          </div>
          <div className="space-y-2 max-h-64 overflow-auto scroll-thin mb-3">
            {chat.map((c, i) => (
              <div key={i} className={`text-[13.5px] rounded-xl px-3 py-2 max-w-[85%] ${c.who === "me" ? "ml-auto bg-act/15 text-actfg" : "bg-ai/10 border border-ai/20"}`}>
                {c.text}{c.src && c.src !== "rules" && <span className="text-[10px] text-ai"> ✦</span>}
              </div>
            ))}
          </div>
          <div className="flex flex-wrap gap-1.5 mb-2">
            {(CHIPS[lang] || CHIPS.en).map((s) => (
              <button key={s} className="chip border border-line text-dim hover:text-fg" onClick={() => send(s)}>{s}</button>
            ))}
          </div>
          <form onSubmit={(e) => { e.preventDefault(); send(text); }} className="flex gap-2">
            <button type="button" onClick={listen} className={`btn ${listening ? "btn-danger" : "btn-ai"}`} title={t.speak}
              aria-label={listening ? "Stop listening" : "Speak your question"} aria-pressed={listening}>
              <span aria-hidden="true" className={mic.state === "listening" || mic.state === "recording" ? "blink" : ""}>{mic.state === "thinking" ? "…" : <Mic size={17} />}</span>
            </button>
            <input value={text} onChange={(e) => setText(e.target.value)} placeholder={t.placeholder} className="flex-1 rounded-lg bg-ink border border-line px-3 py-2 text-sm" />
            <button className="btn">→</button>
          </form>
          {mic.note && <p role="status" aria-live="polite" className={`text-[13px] mt-2 ${mic.state === "idle" ? "text-cautionfg" : "text-actfg"}`}>{mic.note}</p>}
        </div>
        {err && <div role="alert" className="text-warn text-sm">{err}</div>}
      </div>
    </div>
  );
}
