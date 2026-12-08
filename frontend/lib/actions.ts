import { post } from "./api";

/** Send a controller decision (approve | modify | reject) for a disruption. */
export const decide = (did: string, body: Record<string, any>) => post(`/api/disruptions/${did}/decision`, body);

/** The plan AEGIS recommends for a disruption, if plans exist. */
export function recommendedPlan(live: any, did: string | null): any | null {
  const plans: any[] = (did && live.plans?.[did]?.plans) || [];
  return plans.find((p) => p.recommended) || plans[0] || null;
}

/** m:ss (or h:mm:ss) since an epoch-seconds timestamp. */
export function elapsed(sinceEpochSecs?: number | null, nowMs = Date.now()): string {
  if (!sinceEpochSecs) return "0:00";
  const s = Math.max(0, Math.floor(nowMs / 1000 - sinceEpochSecs));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

/** Manual line-clear working runs only on a written authority: ask for its number. null = the controller cancelled. */
export function withAuthority(strategy: string, body: Record<string, any>): Record<string, any> | null {
  if (strategy !== "rail_manual") return body;
  const ref = window.prompt("Manual line-clear working needs the T/369(3b) authority number issued by the station master:");
  return ref && ref.trim() ? { ...body, authority_ref: ref.trim() } : null;
}
