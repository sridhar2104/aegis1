export const API = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");
export const WS_URL = API.replace(/^http/, "ws") + "/ws";

const TOKEN_KEY = "aegis-token";
export const getToken = () => (typeof window === "undefined" ? null : window.localStorage.getItem(TOKEN_KEY));
export const setToken = (t: string | null) => {
  if (t) window.localStorage.setItem(TOKEN_KEY, t);
  else window.localStorage.removeItem(TOKEN_KEY);
};
/** Fired when the server says the session is missing or expired, so the app can show the sign-in screen. */
export const AUTH_EXPIRED = "aegis-auth-expired";

/** status and code let a page explain the problem in its own words; a network failure has neither. */
export class ApiError extends Error {
  constructor(message: string, public status: number, public code?: string) {
    super(message);
  }
}

export async function api<T = any>(path: string, init?: RequestInit & { json?: any }): Promise<T> {
  const opts: RequestInit = { ...init };
  const headers: Record<string, string> = { ...((init?.headers as Record<string, string>) || {}) };
  if (init?.json !== undefined) {
    opts.method = opts.method || "POST";
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(init.json);
  }
  const token = getToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  opts.headers = headers;
  const r = await fetch(API + path, { cache: "no-store", ...opts });
  if (!r.ok) {
    let msg = r.statusText;
    let code: string | undefined;
    try {
      const j = await r.json();
      msg = j.detail?.message || j.detail || msg;
      code = j.detail?.code || undefined;
    } catch {}
    if (r.status === 401 && token && typeof window !== "undefined") window.dispatchEvent(new Event(AUTH_EXPIRED));
    throw new ApiError(msg, r.status, code);
  }
  return r.json();
}

export const post = <T = any>(path: string, json: any = {}) => api<T>(path, { method: "POST", json });

/** Save a staff-only file (CSV, report): a plain link can't send the sign-in token, so fetch it and hand over a blob. */
export async function download(path: string, filename: string) {
  const token = getToken();
  const r = await fetch(API + path, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!r.ok) throw new Error(r.status === 401 ? "Sign in again to download." : `Download failed (${r.status})`);
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
