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
    try {
      const j = await r.json();
      msg = j.detail || msg;
    } catch {}
    if (r.status === 401 && token && typeof window !== "undefined") window.dispatchEvent(new Event(AUTH_EXPIRED));
    throw new Error(msg);
  }
  return r.json();
}

export const post = <T = any>(path: string, json: any = {}) => api<T>(path, { method: "POST", json });
