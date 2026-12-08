"use client";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { API, api, post } from "@/lib/api";
import { LANG, SPEECH_LANG, hhmm } from "@/lib/format";
import { CHIPS, TEXT, type Text, duration, errorText, fill } from "@/lib/travellerText";
import { useAutoClear } from "@/lib/useAutoClear";
import ThemeToggle from "@/components/ThemeToggle";
import Waking from "@/components/Waking";
import { ModeIcon } from "@/components/icons";
import { BedDouble, Headset, Mic, PawPrint, Square, Users, Volume2 } from "lucide-react";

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

// server status -> text key (on_time, delayed and cancelled are keys themselves)
const STATUS: Record<string, string> = { "confirmed (next day)": "nextDayConf", "partner carrier (interline)": "partnerConf", "recovery flight": "recovery" };
const NEEDS = ["wheelchair", "medical", "pet_in_cabin", "pet_in_hold"];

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

function TripRow({ r, t }: { r: any; t: Text }) {
  return (
    <div className="flex items-center gap-3 py-2">
      <ModeIcon mode={r.mode} size={22} strokeWidth={1.7} className="text-fg2 shrink-0" />
      <div className="flex-1">
        <div className="font-semibold num">{r.number} <span className="text-dim font-normal">{r.origin} → {r.dest}</span></div>
        <div className="text-[12px] text-dim num">{hhmm(r.dep)} → {hhmm(r.arr)} {r.delay > 0 && <span className="text-caution">(+{duration(t, r.delay)})</span>}</div>
      </div>
      <span className={`chip border ${r.status === "cancelled" ? "border-warn/50 text-warnfg" : r.status === "delayed" ? "border-caution/50 text-cautionfg" : "border-ok/40 text-okfg"}`}>{t[STATUS[r.status] || r.status] || r.status}</span>
    </div>
  );
}

/** The next leg as a boarding pass: what a traveller checks at a glance on a phone. */
function BoardingPass({ r, pnr, t }: { r: any; pnr: string; t: Text }) {
  const tone = r.status === "cancelled" ? "text-warn" : r.status === "delayed" ? "text-caution" : "text-ok";
  return (
    <div className="panel overflow-hidden">
      <div className="flex items-center justify-between px-4 pt-3 text-[13px] text-dim">
        <span className="flex items-center gap-1.5"><ModeIcon mode={r.mode} size={16} strokeWidth={1.8} /> <b className="num text-fg">{r.number}</b></span>
        <span className={`chip border border-current ${tone}`}>{t[STATUS[r.status] || r.status] || r.status}</span>
      </div>
      <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2 px-4 py-3">
        <div>
          <div className="num text-[34px] leading-none font-bold">{r.origin}</div>
          <div className={`num text-[20px] mt-1 ${r.delay > 0 ? tone : ""}`}>{hhmm(r.dep)}</div>
        </div>
        <ModeIcon mode={r.mode} size={26} strokeWidth={1.5} className="text-dim rotate-90" />
        <div className="text-right">
          <div className="num text-[34px] leading-none font-bold">{r.dest}</div>
          <div className={`num text-[20px] mt-1 ${r.delay > 0 ? tone : ""}`}>{hhmm(r.arr)}</div>
        </div>
      </div>
      <div className="relative border-t-2 border-dashed border-line mx-3" aria-hidden="true">
        <span className="absolute -left-6 -top-3 h-6 w-6 rounded-full bg-ink" />
        <span className="absolute -right-6 -top-3 h-6 w-6 rounded-full bg-ink" />
      </div>
      <div className="flex items-center justify-between px-4 py-2.5 text-[13px]">
        <span className="text-dim">PNR <b className="num text-fg tracking-widest">{pnr}</b></span>
        {r.delay > 0 && <span className={`num ${tone}`}>+{duration(t, r.delay)}</span>}
      </div>
    </div>
  );
}

/** What was booked next to what it is now; only what changed is highlighted. */
function BeforeAfter({ v, t }: { v: any; t: Text }) {
  const was = new Set(v.original.map((r: any) => r.id));
  const is = new Set(v.current.map((r: any) => r.id));
  const last = v.current[v.current.length - 1];
  const diff = last ? Math.round(last.arr - v.original[v.original.length - 1].sched_arr) : 0;
  const late = diff >= 1;
  return (
    <div className="mt-2">
      <div className="grid grid-cols-2 gap-2">
        <div className="rounded-lg border border-line p-2.5">
          <div className="text-[12px] font-bold text-dim">{t.before}</div>
          {v.original.map((r: any) => (
            <div key={r.id} className="mt-1.5">
              <div className={`num font-semibold text-[14px] ${is.has(r.id) ? "" : "line-through text-dim"}`}>{r.number}</div>
              <div className="num text-[12px] text-dim">{r.origin} → {r.dest}</div>
              <div className="num text-[13px] text-fg2">{hhmm(r.sched_dep)} → {hhmm(r.sched_arr)}</div>
            </div>
          ))}
        </div>
        <div className="rounded-lg border border-act/50 bg-act/5 p-2.5">
          <div className="text-[12px] font-bold text-actfg">{t.after}</div>
          {v.current.map((r: any) => {
            const isNew = !was.has(r.id);
            const moved = isNew || r.delay > 0;
            return (
              <div key={r.id} className="mt-1.5">
                <div className={`num font-semibold text-[14px] ${isNew ? "text-okfg" : ""}`}>{r.number}</div>
                <div className="num text-[12px] text-dim">{r.origin} → {r.dest}</div>
                <div className={`num text-[13px] ${moved ? "font-bold text-cautionfg" : "text-fg2"}`}>{hhmm(r.dep)} → {hhmm(r.arr)}</div>
              </div>
            );
          })}
          {!last && <div className="mt-1.5 text-[13px] text-cautionfg">{t.refundReq}</div>}
        </div>
      </div>
      {last && <p className={`text-[13px] mt-2 ${late ? "text-cautionfg" : "text-okfg"}`}>{late ? fill(t.laterArr, { d: duration(t, diff) }) : diff <= -1 ? fill(t.earlierArr, { d: duration(t, -diff) }) : t.sameArr}</p>}
    </div>
  );
}

export default function PassengerPortal() {
  const params = useParams();
  const pnr = String(params?.pnr || "").toUpperCase();
  const [v, setV] = useState<any>(null);
  const [opts, setOpts] = useState<any[]>([]);
  const [err, setErr] = useState<string | null>(null); // transient, disappears after 5 s
  const [notFound, setNotFound] = useState(false); // the booking doesn't exist: full page, stays
  const loadingRef = useRef(false);
  const openedRef = useRef(false);
  const lostRef = useRef(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [lang, setLang] = useState("en");
  const [chat, setChat] = useState<{ who: "me" | "bot" | "staff" | "note"; text: string; src?: string; by?: string }[]>([]);
  const [together, setTogether] = useState(true); // choose for everyone travelling together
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
  // talking to a person instead of the assistant
  const [human, setHuman] = useState(false);
  const desk = useRef({ id: "", seen: -1, open: false, ready: false });
  const [waiting, setWaiting] = useState(false);
  const waitingRef = useRef(false);
  const chatRef = useRef<HTMLDivElement | null>(null);
  // keep the newest message (or the typing dots) in view
  useEffect(() => {
    if (chatRef.current) chatRef.current.scrollTop = chatRef.current.scrollHeight;
  }, [chat, waiting]);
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

  const t = TEXT[lang] || TEXT.en;
  const tRef = useRef(t);
  tRef.current = t;

  // bring in what the help desk wrote since last time
  const syncDesk = useCallback((h: any) => {
    const d = desk.current;
    const first = !d.ready;
    d.ready = true;
    if (!h) {
      if (d.open) setHuman((d.open = false)); // the day was reset
      return;
    }
    if (h.id !== d.id) Object.assign(d, { id: h.id, seen: -1 });
    const open = h.status === "open";
    const fresh = h.messages.filter((m: any) => m.n > d.seen);
    if (fresh.length) d.seen = fresh[fresh.length - 1].n;
    // after a page reload an open chat is shown in full; otherwise only staff messages are news
    const show = first ? (open ? fresh : []) : fresh.filter((m: any) => m.who === "staff");
    const rows: any[] = show.map((m: any) => ({ who: m.who === "traveller" ? "me" : m.who === "staff" ? "staff" : "bot", text: m.text, by: m.by }));
    if (d.open && !open && h.closed_by === "staff") rows.push({ who: "note", text: tRef.current.talkClosed });
    if (rows.length) setChat((c) => [...c, ...rows]);
    d.open = open;
    setHuman(open);
  }, []);

  const load = useCallback(async () => {
    if (loadingRef.current) return; // a sleeping server answers slowly: don't queue up requests
    loadingRef.current = true;
    try {
      const view = await api(`/api/passengers/${pnr}`);
      const o = await api(`/api/passengers/${pnr}/options`);
      setV(view);
      setOpts(o);
      syncDesk(view.handoff);
      openedRef.current = true;
      lostRef.current = false;
    } catch (e: any) {
      if (e.status === 404 && !openedRef.current) setNotFound(true);
      // this runs every 10 s: report an outage once, not on every retry
      else if (openedRef.current && !lostRef.current) setErr(errorText(tRef.current, e));
      lostRef.current = true;
      if (!openedRef.current) setTimeout(() => load(), 3000);
    } finally {
      loadingRef.current = false;
    }
  }, [pnr, syncDesk]);

  useEffect(() => {
    load(); // the page always opens in English; the traveller can switch language with the selector
    const iv = setInterval(load, 10000);
    return () => clearInterval(iv);
  }, [load]);

  useEffect(() => {
    if (!human) return;
    const iv = setInterval(() => api(`/api/passengers/${pnr}/handoff`).then(syncDesk).catch(() => {}), 3000);
    return () => clearInterval(iv);
  }, [human, pnr, syncDesk]);

  const act = async (body: any, key: string) => {
    setBusy(key);
    try {
      setV(await post(`/api/passengers/${pnr}/choice`, { ...body, scope: together && v?.party_size > 1 ? "group" : "me" }));
      setOpts(await api(`/api/passengers/${pnr}/options`));
      return true;
    } catch (e: any) {
      setErr(errorText(t, e));
      return false;
    } finally {
      setBusy(null);
    }
  };

  const toggleNeed = async (need: string, on: boolean) => {
    setBusy(need);
    try {
      setV(await post(`/api/passengers/${pnr}/needs`, { need, on }));
      setOpts(await api(`/api/passengers/${pnr}/options`));
    } catch (e: any) {
      setErr(errorText(t, e));
    } finally {
      setBusy(null);
    }
  };

  const talkToPerson = async () => {
    stopSpeech();
    setBusy("talk");
    try {
      const h = await post(`/api/passengers/${pnr}/handoff`, { lang, chat: chat.filter((c) => c.who === "me" || c.who === "bot").map(({ who, text }) => ({ who, text })) });
      // everything handed over is already on screen
      Object.assign(desk.current, { id: h.id, seen: h.messages.length ? h.messages[h.messages.length - 1].n : -1, open: true, ready: true });
      setHuman(true);
    } catch (e: any) {
      setErr(errorText(t, e));
    } finally {
      setBusy(null);
    }
  };
  const backToAssistant = async () => {
    try {
      syncDesk(await post(`/api/passengers/${pnr}/handoff/close`));
    } catch (e: any) {
      setErr(errorText(t, e));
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
        setVoiceNote(tRef.current.voiceFail);
        done();
      });
  };

  const send = async (msg: string) => {
    if (!msg.trim()) return;
    if (waitingRef.current) return setText(msg); // one question at a time: keep it in the box
    waitingRef.current = true;
    setWaiting(true);
    const answered = () => {
      waitingRef.current = false;
      setWaiting(false);
    };
    stopSpeech();
    const mine = { who: "me" as const, text: msg };
    setChat((c) => [...c, mine]);
    setText("");
    if (desk.current.open) {
      try {
        syncDesk(await post(`/api/passengers/${pnr}/handoff/message`, { text: msg }));
      } catch (e: any) {
        setErr(errorText(t, e));
        setChat((c) => c.filter((x) => x !== mine)); // not delivered: back into the box
        setText(msg);
      }
      return answered();
    }
    try {
      const r = await post("/api/assistant", { pnr, text: msg, lang });
      setChat((c) => [...c, { who: "bot", text: r.reply, src: r.source }]);
      answered();
      speak(r.reply, "chat");
      // voice rebooking: the assistant's decision is executed like a tap (refund still needs the Refund button)
      const opt = r.option_index !== null && r.option_index !== undefined ? r.options?.[r.option_index] : null;
      if (r.intent === "choose" && opt && !v?.locked) {
        if (await act({ action: "option", index: opt.index }, `o${opt.index}`)) setChat((c) => [...c, { who: "bot", text: `✓ ${t.confirmed}: ${opt.label} ${opt.dep_hhmm} → ${opt.arr_hhmm}` }]);
      } else if (r.intent === "accept" && !v?.locked) {
        if (await act({ action: "accept" }, "accept")) setChat((c) => [...c, { who: "bot", text: `✓ ${t.confirmed}` }]);
      }
    } catch (e: any) {
      answered();
      setErr(errorText(t, e));
    }
  };

  // AEGIS speech fallback: record a short clip and let Gemini transcribe it (any browser, all six languages)
  const startRecording = (stream: MediaStream) => {
    let rec: MediaRecorder;
    try {
      rec = new MediaRecorder(stream);
    } catch {
      stream.getTracks().forEach((t) => t.stop());
      setMic({ state: "idle", note: t.micUnavail });
      return;
    }
    const chunks: Blob[] = [];
    rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    rec.onstop = async () => {
      clearTimeout(timer);
      stream.getTracks().forEach((t) => t.stop());
      setMic({ state: "thinking", note: t.micThinking });
      try {
        const wav = await toWavBase64(new Blob(chunks, { type: rec.mimeType }));
        const r = await post("/api/transcribe", { audio_base64: wav, mime: "audio/wav", lang });
        if (r.text) {
          setMic({ state: "idle" });
          send(r.text);
        } else setMic({ state: "idle", note: t.micMissed });
      } catch (e: any) {
        setMic({ state: "idle", note: t.micFail });
      }
    };
    mediaRef.current = rec;
    rec.start();
    const timer = setTimeout(() => rec.state === "recording" && rec.stop(), 12000);
    setMic({ state: "recording", note: t.micRecording });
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
        note: name === "NotAllowedError" || name === "SecurityError" ? t.micBlocked
          : name === "NotFoundError" ? t.micNone
          : name === "NotReadableError" ? t.micBusy
          : t.micUnavail,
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
          startRecording(await navigator.mediaDevices.getUserMedia({ audio: true }));
        } catch {
          setMic({ state: "idle", note: t.micBlocked });
        }
        return;
      }
      const note = code === "no-speech" ? t.micSilent
        : code === "audio-capture" ? t.micNone
        : code === "not-allowed" ? t.micBlocked
        : code === "aborted" ? undefined : t.micMissed;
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
    setMic({ state: "listening", note: t.micListening });
    try {
      rec.start();
    } catch {
      startRecording(await navigator.mediaDevices.getUserMedia({ audio: true }));
    }
  };

  if (notFound) return <div className="min-h-screen grid place-content-center gap-3 text-center p-6"><p className="text-warnfg">{t.notFound}</p><a className="btn" href="/passenger">{t.tryOther}</a></div>;
  if (!v) return <div className="min-h-screen grid place-items-center p-6"><Waking loading={t.loading} text={t.waking} seconds={(n) => fill(t.seconds, { n })} /></div>;

  const awaitingStaff = [...chat].reverse().find((c) => c.who !== "me")?.who !== "staff";
  // the trip is no longer what was booked: another trip, another time, or a refund
  const changed = v.current.length !== v.original.length || v.current.some((r: any, i: number) => r.id !== v.original[i].id || r.delay > 0);
  const choice = v.choice_kind === "refund" ? t.refundReq : v.choice_kind === "option" ? v.choice_label : t.accepted;
  const latest = v.notifications?.[v.notifications.length - 1];
  const message: string = latest ? latest.content_i18n?.[lang] || latest.content : "";

  return (
    <div className="min-h-screen px-3 sm:px-4 py-5 sm:py-6 flex justify-center" lang={lang}
      style={{ paddingBottom: "max(1.5rem, env(safe-area-inset-bottom))", paddingLeft: "max(0.75rem, env(safe-area-inset-left))", paddingRight: "max(0.75rem, env(safe-area-inset-right))" }}>
      <div className="w-full max-w-md space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="text-dim text-sm">{t.hello},</div>
            <div className="text-xl font-bold">{v.passenger.name}</div>
            <div className="text-[12px] text-dim num">PNR {v.pnr} · {v.origin} → {v.dest} · {v.cls === "J" ? t.business : v.cls === "CC" ? t.chair : t.economy}
              {v.passenger.tier !== "none" && <span className="chip ml-1 border border-caution/40 text-cautionfg">{t[v.passenger.tier] || v.passenger.tier}</span>}
              {v.passenger.needs.map((x: string) => <span key={x} className="chip ml-1 border border-act/40 text-actfg">{x.startsWith("pet_") && <PawPrint size={12} aria-hidden="true" />} {t[x] || x}</span>)}</div>
          </div>
          <div className="flex items-center gap-1.5">
          <ThemeToggle light={t.light} dark={t.dark} />
          <select value={lang} onChange={(e) => setLang(e.target.value)} className="btn !px-2" aria-label="Language / भाषा">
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

        {v.current[0] && <BoardingPass r={v.current[0]} pnr={v.pnr} t={t} />}

        <div className="panel p-4">
          <div className="panel-h">{t.now}</div>
          {v.current.length ? v.current.map((r: any) => <TripRow key={r.id} r={r} t={t} />) : <div className="py-2 text-cautionfg">{t.refundReq}</div>}
          {v.pet_confirmed && <div className="flex items-center gap-1.5 text-[13px] text-okfg mt-1"><PawPrint size={14} aria-hidden="true" /> {t.petSet}</div>}
          {v.locked && <div className="text-[12px] text-ok mt-1">✓ {t.confirmed}: {choice}</div>}
          {changed && <BeforeAfter v={v} t={t} />}
          {v.companions.length > 0 && (
            <div className="mt-3 border-t border-line/60 pt-3 text-[13px]">
              <div className="flex items-start gap-1.5"><Users size={15} aria-hidden="true" className="mt-0.5 shrink-0 text-dim" /><span><span className="text-dim">{t.withYou}:</span> {v.companions.join(", ")}</span></div>
              {!v.locked && v.party_size > 1 && (
                <>
                  <label className="flex items-center gap-2 mt-2 font-bold cursor-pointer">
                    <input type="checkbox" className="h-4 w-4" checked={together} onChange={(e) => setTogether(e.target.checked)} /> {fill(t.together, { n: v.party_size })}
                  </label>
                  <p className="text-[12px] text-dim mt-1">{t.togetherHint}</p>
                </>
              )}
            </div>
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
                  <div className="font-semibold num">{o.numbers.join(" + ")}{o.mode === "train" && ` (${t.trainWord})`}</div>
                  {o.mode === "next_day" && <div className="text-[12px] text-cautionfg">{t.tomorrow}</div>}
                  <div className="text-[12px] text-dim num">{o.dep_hhmm} → {o.arr_hhmm}{o.via.length ? ` · ${t.via} ${o.via.join(", ")}` : ""}{o.mode !== "next_day" ? ` · ${o.seats} ${t.seats}` : ""}</div>
                  {v.pet && <div className="flex items-center gap-1 text-[12px] text-okfg"><PawPrint size={12} aria-hidden="true" /> {t.petOk}</div>}
                </div>
                <button className="btn btn-primary !py-1.5" disabled={!!busy} onClick={() => act({ action: "option", index: o.index }, `o${o.index}`)}>{busy === `o${o.index}` ? "…" : t.choose}</button>
              </div>
            ))}
          </div>
        )}

        <div className="panel p-4">
          <div className="panel-h">{t.needsTitle}</div>
          <p className="text-[12.5px] text-dim mt-1">{t.needsHint}</p>
          <div className="flex flex-wrap gap-2 mt-3">
            {NEEDS.map((x) => {
              const on = v.passenger.needs.includes(x);
              const otherPet = x.startsWith("pet_") && !on && v.pet;
              return (
                <button key={x} type="button" aria-pressed={on} disabled={!!busy || !!otherPet || v.choice_kind === "refund"} onClick={() => toggleNeed(x, !on)}
                  className={`btn !py-1.5 text-[13px] ${on ? "!border-act/70 !bg-act/15 text-actfg" : ""}`}>
                  {on && "✓ "}{t[x]}{v.declared.includes(x) && <span className="font-normal text-[12px]">({t.added})</span>}
                </button>
              );
            })}
          </div>
        </div>

        <div className="panel p-4">
          <div className="flex items-center justify-between min-h-9 mb-2">
            <div className="panel-h">{human ? t.staff : t.ask}</div>
            <div className="flex items-center gap-1.5 shrink-0">
              {speaking === "chat" && (
                <button type="button" className="btn btn-danger !py-1.5" onClick={stopSpeech}>
                  <Square size={14} aria-hidden="true" /> {t.stop}
                </button>
              )}
            </div>
          </div>
          <div ref={chatRef} className="space-y-2 max-h-64 overflow-auto scroll-thin mb-3">
            {chat.map((c, i) => c.who === "note" ? <p key={i} className="text-[12.5px] text-dim text-center">{c.text}</p> : (
              <div key={i} className={`text-[13.5px] rounded-xl px-3 py-2 max-w-[85%] break-words ${c.who === "me" ? "ml-auto bg-act/15 text-actfg" : c.who === "staff" ? "bg-ok/10 border border-ok/30" : "bg-ai/10 border border-ai/20"}`}>
                {c.who === "staff" && <div className="text-[11px] font-bold text-okfg">{c.by || t.staff}</div>}
                {c.text}{c.src && c.src !== "rules" && <span className="text-[10px] text-ai"> ✦</span>}
              </div>
            ))}
            {waiting && !human && (
              <div role="status" className="flex items-center gap-2 w-fit text-[13.5px] text-dim rounded-xl px-3 py-2 bg-ai/10 border border-ai/20">
                <span className="flex gap-1" aria-hidden="true">
                  {[0, 1, 2].map((i) => <span key={i} className="blink h-1.5 w-1.5 rounded-full bg-ai" style={{ animationDelay: `${i * 0.2}s` }} />)}
                </span>
                {t.typing}
              </div>
            )}
          </div>
          {human && awaitingStaff && <p role="status" className="flex items-start gap-1.5 text-[13px] text-okfg mb-2"><Headset size={15} aria-hidden="true" className="mt-0.5 shrink-0" /> {t.talkWait}</p>}
          {!human && <div className="flex flex-wrap gap-1.5 mb-2">
            {(CHIPS[lang] || CHIPS.en).map((s) => (
              <button key={s} className="chip border border-line text-dim hover:text-fg disabled:opacity-50" disabled={waiting} onClick={() => send(s)}>{s}</button>
            ))}
          </div>}
          <form onSubmit={(e) => { e.preventDefault(); send(text); }} className="flex gap-2">
            <button type="button" onClick={listen} className={`btn ${listening ? "btn-danger" : "btn-ai"}`} title={t.speak}
              aria-label={listening ? t.micStop : t.speak} aria-pressed={listening}>
              <span aria-hidden="true" className={mic.state === "listening" || mic.state === "recording" ? "blink" : ""}>{mic.state === "thinking" ? "…" : <Mic size={17} />}</span>
            </button>
            <input value={text} onChange={(e) => setText(e.target.value)} placeholder={t.placeholder} aria-label={t.placeholder} maxLength={500} className="min-w-0 flex-1 rounded-lg bg-ink border border-line px-3 py-2 text-sm" />
            <button className="btn" disabled={waiting} aria-label={t.ask}>→</button>
          </form>
          <button type="button" className="btn w-full mt-2" disabled={busy === "talk" || waiting} onClick={human ? backToAssistant : talkToPerson}>
            {!human && <Headset size={16} aria-hidden="true" />} {human ? t.talkEnd : t.talk}
          </button>
          {mic.note && <p role="status" aria-live="polite" className={`text-[13px] mt-2 ${mic.state === "idle" ? "text-cautionfg" : "text-actfg"}`}>{mic.note}</p>}
        </div>
        {err && <div role="alert" className="fixed bottom-5 left-1/2 -translate-x-1/2 z-50 w-[min(92vw,28rem)] rounded-xl border border-warn/60 bg-panel px-4 py-2.5 text-[14px] text-warnfg shadow-2xl slide-in">{err}</div>}
      </div>
    </div>
  );
}
