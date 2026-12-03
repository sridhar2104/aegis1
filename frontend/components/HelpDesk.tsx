"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { Send } from "lucide-react";
import { api, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { LANG, needLabel } from "@/lib/format";

const WHO: Record<string, string> = { traveller: "Traveller", assistant: "AEGIS assistant", staff: "Staff" };

/** Travellers who asked to talk to a person: the queue on the left, the open chat on the right. */
export function HelpDesk({ live, onError }: { live: any; onError: (e: string) => void }) {
  const auth = useAuth();
  const canReply = auth.can("controller");
  const [rows, setRows] = useState<any[] | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const endRef = useRef<HTMLDivElement | null>(null);

  const load = useCallback(() => {
    api("/api/handoffs").then(setRows).catch((e) => onError(e.message));
  }, [onError]);
  // live.handoffs changes on every new message, reply, close and reset
  useEffect(load, [live.handoffs, load]);

  const h = rows?.find((x) => x.id === sel) || rows?.[0];
  useEffect(() => {
    if (endRef.current) endRef.current.scrollTop = endRef.current.scrollHeight;
  }, [h?.id, h?.messages.length]);
  // stay on this chat when the queue is re-ordered, so a half-written reply never goes to someone else
  useEffect(() => {
    if (h && h.id !== sel) setSel(h.id);
  }, [h, sel]);
  useEffect(() => setText(""), [h?.id]);

  const act = async (action: "reply" | "close", body: any = {}) => {
    if (!h) return;
    setBusy(true);
    try {
      setRows(await post(`/api/handoffs/${h.id}/${action}`, body));
      if (action === "reply") setText("");
    } catch (e: any) {
      onError(e.message);
    } finally {
      setBusy(false);
    }
  };

  if (!rows) return <div className="text-sm text-dim p-6 text-center">Loading chats…</div>;
  if (!h) return <div className="text-sm text-dim p-6 text-center">No chats yet. When a traveller taps “Talk to a person”, their conversation appears here.</div>;

  return (
    <div className="grid lg:grid-cols-[320px_minmax(0,1fr)] gap-4">
      <ul className="rounded-xl border border-line divide-y divide-line/60 max-h-[30rem] overflow-auto scroll-thin" aria-label="Chats">
        {rows.map((x) => (
          <li key={x.id}>
            <button type="button" aria-current={x.id === h.id} onClick={() => setSel(x.id)}
              className={`w-full text-left px-3 py-2.5 hover:bg-hover ${x.id === h.id ? "bg-hover" : ""} ${x.status === "closed" ? "opacity-60" : ""}`}>
              <div className="flex items-center gap-2">
                <b className="text-[14px] truncate">{x.name}</b>
                <span className={`chip ml-auto border ${x.waiting ? "border-caution/60 text-cautionfg" : "border-line text-dim"}`}>
                  {x.status === "closed" ? "Closed" : x.waiting ? "Needs a reply" : "Answered"}
                </span>
              </div>
              <div className="text-[12px] text-dim num">{x.pnr} · {x.route} · {LANG[x.lang] || x.lang}</div>
              {(x.priority >= 30 || x.needs.length > 0) && (
                <div className="text-[12px] text-actfg">{[x.priority >= 30 ? `Priority ${x.priority}` : "", ...x.needs.map(needLabel)].filter(Boolean).join(" · ")}</div>
              )}
            </button>
          </li>
        ))}
      </ul>

      <section className="rounded-xl border border-line flex flex-col min-h-[22rem] max-h-[30rem]" aria-label={`Chat with ${h.name}`}>
        <header className="flex flex-wrap items-center gap-2 px-3 py-2 border-b border-line">
          <b>{h.name}</b>
          <a className="text-[13px] text-actfg underline num" href={`/passenger/${h.pnr}`} target="_blank" rel="noopener noreferrer">{h.pnr} ↗</a>
          <span className="text-[13px] text-dim">Reading in {LANG[h.lang] || h.lang}</span>
          {h.status === "open" && <button type="button" className="btn !py-1 ml-auto" disabled={busy || !canReply} title={canReply ? undefined : "Needs a controller"} onClick={() => act("close")}>End chat</button>}
        </header>
        <div ref={endRef} className="flex-1 overflow-auto scroll-thin p-3 space-y-2" aria-live="polite">
          {h.messages.length === 0 && <p className="text-[13px] text-dim">The traveller asked for a person without writing anything yet.</p>}
          {h.messages.map((m: any) => (
            <div key={m.n} className={`w-fit max-w-[80%] rounded-xl px-3 py-2 text-[14px] ${m.who === "staff" ? "ml-auto bg-act/15 text-actfg" : m.who === "assistant" ? "bg-ai/10 border border-ai/20" : "bg-hover border border-line"}`}>
              <div className="text-[11px] text-dim">{m.by || WHO[m.who]} · {new Date(m.ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</div>
              <div className="whitespace-pre-wrap break-words">{m.text}</div>
            </div>
          ))}
        </div>
        {h.status === "open" ? (
          <form className="flex gap-2 p-3 border-t border-line" onSubmit={(e) => { e.preventDefault(); if (text.trim() && !busy) act("reply", { text }); }}>
            <input value={text} onChange={(e) => setText(e.target.value)} maxLength={500} disabled={!canReply} aria-label="Your reply"
              placeholder={canReply ? `Reply to ${h.name.split(" ")[0]}…` : "Only a controller or supervisor can reply"}
              className="flex-1 rounded-lg bg-ink border border-line px-3 py-2 text-sm" />
            <button className="btn btn-primary" disabled={busy || !canReply || !text.trim()}><Send size={15} aria-hidden="true" /> Send</button>
          </form>
        ) : <p className="p-3 border-t border-line text-[13px] text-dim">{h.closed_by === "traveller" ? "The traveller went back to the assistant." : "This chat was ended by staff."}</p>}
      </section>
    </div>
  );
}
