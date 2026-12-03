export function hhmm(m?: number | null): string {
  if (m === null || m === undefined || isNaN(m)) return "--:--";
  const mm = Math.round(m);
  const day = Math.floor(mm / 1440);
  const r = ((mm % 1440) + 1440) % 1440;
  const s = `${String(Math.floor(r / 60)).padStart(2, "0")}:${String(r % 60).padStart(2, "0")}`;
  return day >= 1 ? `${s}+${day}` : s;
}

export function inr(x?: number | null): string {
  if (x === null || x === undefined) return "—";
  const sign = x < 0 ? "-" : "";
  const v = Math.abs(x);
  if (v >= 1e7) return `${sign}₹${(v / 1e7).toFixed(2)} Cr`;
  if (v >= 1e5) return `${sign}₹${(v / 1e5).toFixed(2)} L`;
  return `${sign}₹${Math.round(v).toLocaleString("en-IN")}`;
}

export const n = (x?: number | null) => (x === null || x === undefined ? "—" : Math.round(x).toLocaleString("en-IN"));
export const pct = (x?: number | null) => (x === null || x === undefined ? "—" : `${Math.round(x * 100)}%`);

export const LANG: Record<string, string> = { en: "English", hi: "हिन्दी", ta: "தமிழ்", te: "తెలుగు", bn: "বাংলা", mr: "मराठी" };
export const SPEECH_LANG: Record<string, string> = { en: "en-IN", hi: "hi-IN", ta: "ta-IN", te: "te-IN", bn: "bn-IN", mr: "mr-IN" };

// special needs on a booking: "pet_in_cabin" -> "pet in cabin"
export const needLabel = (x: string) => x.replace(/_/g, " ");
export const isPet = (x: string) => x.startsWith("pet_");
