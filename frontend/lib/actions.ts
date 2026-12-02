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
