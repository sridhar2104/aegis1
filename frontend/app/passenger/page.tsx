"use client";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import Waking from "@/components/Waking";
import { LANG } from "@/lib/format";

export default function PassengerHome() {
  const [pnr, setPnr] = useState("");
  const [samples, setSamples] = useState<any[] | null>(null);
  useEffect(() => {
    let retry: any;
    const load = () => api("/api/sample-pnrs").then(setSamples).catch(() => { retry = setTimeout(load, 3000); });
    load();
    return () => clearTimeout(retry);
  }, []);
  return (
    <div className="min-h-screen grid place-items-center px-5 py-10">
      <div className="w-full max-w-md space-y-6">
        <div className="text-center">
          <div className="mx-auto h-12 w-12 rounded-2xl bg-gradient-to-br from-act to-ai grid place-items-center font-black text-ink text-xl">Æ</div>
          <h1 className="text-2xl font-bold mt-3">Manage my trip</h1>
          <p className="text-dim text-sm mt-1">Kiosk · web · phone — check status, rebook or refund in seconds.</p>
        </div>
        <form onSubmit={(e) => { e.preventDefault(); if (pnr.trim()) location.href = `/passenger/${pnr.trim().toUpperCase()}`; }} className="panel p-5 space-y-3">
          <label className="text-sm text-dim">Booking reference (PNR)</label>
          <input value={pnr} onChange={(e) => setPnr(e.target.value)} placeholder="e.g. K7Q2MD" className="w-full rounded-xl bg-ink border border-line px-4 py-3 text-lg num tracking-widest uppercase" />
          <button className="btn btn-primary w-full !py-3">Continue</button>
        </form>
        {!samples && <Waking loading="Loading demo travellers…" />}
        {samples && samples.length > 0 && (
          <div className="panel p-4">
            <div className="panel-h mb-2">Demo travellers</div>
            <div className="grid grid-cols-2 gap-2">
              {samples.map((s) => (
                <a key={s.pnr} href={`/passenger/${s.pnr}`} className="rounded-lg border border-line px-3 py-2 hover:border-act/50">
                  <div className="num font-semibold">{s.pnr}</div>
                  <div className="text-[11px] text-dim truncate">{s.name} · {LANG[s.lang] || s.lang} · {String(s.category).replace("_", " ")}</div>
                </a>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
