// Typed API client. The bearer token is kept in sessionStorage (cleared when the tab closes).
// In production, prefer HttpOnly secure cookies + CSRF protection (see docs/SECURITY.md).
const KEY = "cellguard.token";

export function getToken(): string | null {
  return sessionStorage.getItem(KEY);
}
export function setToken(t: string | null) {
  if (t) sessionStorage.setItem(KEY, t);
  else sessionStorage.removeItem(KEY);
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(method: string, path: string, body?: unknown, form?: FormData, poll = false): Promise<T> {
  const headers: Record<string, string> = {};
  // Automatic refreshes are marked so the activity log records what a person did, not timer ticks.
  if (poll) headers["X-CG-Poll"] = "1";
  const t = getToken();
  if (t) headers.Authorization = `Bearer ${t}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const r = await fetch(path, { method, headers, body: form ?? (body !== undefined ? JSON.stringify(body) : undefined) });
  if (r.status === 401 && path !== "/api/auth/login") {
    setToken(null);
    window.dispatchEvent(new Event("cellguard:logout"));
  }
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const j = await r.json();
      msg = typeof j.detail === "string" ? j.detail : Array.isArray(j.detail) ? validationMessage(j.detail) : JSON.stringify(j.detail);
    } catch {
      /* non-JSON */
    }
    throw new ApiError(r.status, msg);
  }
  const ct = r.headers.get("content-type") ?? "";
  return (ct.includes("application/json") ? r.json() : r.blob()) as Promise<T>;
}

export const api = {
  get: <T,>(p: string) => request<T>("GET", p),
  poll: <T,>(p: string) => request<T>("GET", p, undefined, undefined, true),
  post: <T,>(p: string, b?: unknown) => request<T>("POST", p, b ?? {}),
  patch: <T,>(p: string, b: unknown) => request<T>("PATCH", p, b),
  put: <T,>(p: string, b: unknown) => request<T>("PUT", p, b),
  upload: <T,>(p: string, f: FormData) => request<T>("POST", p, undefined, f),
  del: <T,>(p: string) => request<T>("DELETE", p),
};

export async function download(path: string, filename: string) {
  const blob = await request<Blob>("GET", path);
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export const fmt = {
  num: (v: number | null | undefined, d = 2) => (v === null || v === undefined || Number.isNaN(v) ? "—" : v.toFixed(d)),
  utc: (s: string | null | undefined) => (s ? s.replace("T", " ").replace(/\.\d+Z$/, "Z") : "—"),
  local: (s: string | null | undefined) => (s ? new Date(s).toLocaleString() : "—"),
  hz: (v: number) => (Math.abs(v) >= 1e9 ? `${(v / 1e9).toFixed(6)} GHz` : Math.abs(v) >= 1e6 ? `${(v / 1e6).toFixed(4)} MHz` : Math.abs(v) >= 1e3 ? `${(v / 1e3).toFixed(3)} kHz` : `${v.toFixed(2)} Hz`),
};

/** Page-view beacon for the administrator's activity review (fire-and-forget). */
export function pageView(page: string) {
  if (!getToken()) return;
  request("POST", "/api/activity/view", { page: page.slice(0, 255) }).catch(() => undefined);
}

/** FastAPI/Pydantic 422 details → "name: must match …; …" (readable, no JSON). */
export function validationMessage(detail: { loc?: (string | number)[]; msg?: string; ctx?: { pattern?: string } }[]): string {
  return detail.map((d) => {
    const field = (d.loc ?? []).filter((x) => x !== "body" && x !== "query").join(".") || "request";
    const msg = d.ctx?.pattern ? `use only the allowed characters (${d.ctx.pattern})` : (d.msg ?? "invalid value");
    return `${field}: ${msg}`;
  }).join("; ");
}
