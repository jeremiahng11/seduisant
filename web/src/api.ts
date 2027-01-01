/** API address from VITE_API_URL; tolerates a trailing slash, "/api" or a missing https://. */
const RAW = String(import.meta.env.VITE_API_URL || "").trim().replace(/\/+$/, "").replace(/\/api$/, "");
const BASE = (RAW && !/^https?:\/\//.test(RAW) ? "https://" + RAW : RAW) + "/api";

export class ApiError extends Error {
  code: string;
  status: number;
  data: any;
  constructor(status: number, data: any) {
    const d = data?.detail;
    super(Array.isArray(d) ? d.join(" ") : d || (typeof data === "object" ? Object.values(data || {}).flat().join(" ") : "") || `Error ${status}`);
    this.status = status;
    this.code = data?.code || "error";
    this.data = data;
  }
}

// This phone's id for staff clock-in (one registered phone per staff member). Kept in storage and in a cookie, so
// a browser clearing one of them doesn't make her own phone look like a new one.
function deviceId() {
  let id = "";
  try { id = localStorage.getItem("device_id") || ""; } catch { /* */ }
  if (!id) id = (document.cookie.match(/(?:^|; )sdid=([^;]+)/) || [])[1] || "";
  if (!id) id = crypto.randomUUID();
  try { localStorage.setItem("device_id", id); } catch { /* */ }
  document.cookie = `sdid=${id}; max-age=${400 * 86400}; path=/; SameSite=Lax${location.protocol === "https:" ? "; Secure" : ""}`;
  return id;
}

let refreshing: Promise<boolean> | null = null;
async function refresh(): Promise<boolean> {
  const r = localStorage.getItem("refresh");
  if (!r) return false;
  const res = await fetch(`${BASE}/auth/refresh`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ refresh: r }) });
  if (!res.ok) {
    // disabled by an admin, or signed out of all devices: say so on the sign-in page
    try {
      const j = await res.json();
      const code = j?.code || j?.detail?.code;
      if (code === "account_disabled" || code === "signed_out") sessionStorage.setItem("signout_reason", code);
    } catch { /* not JSON */ }
    return false;
  }
  const j = await res.json();
  localStorage.setItem("access", j.access);
  if (j.refresh) localStorage.setItem("refresh", j.refresh);
  return true;
}

export async function api<T = any>(path: string, opts: { method?: string; body?: any; form?: FormData } = {}, retry = true): Promise<T> {
  const headers: Record<string, string> = { "X-Device-Id": deviceId() };
  const token = localStorage.getItem("access");
  if (token) headers.Authorization = `Bearer ${token}`;
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      method: opts.method || (opts.body !== undefined || opts.form ? "POST" : "GET"),
      headers,
      body: opts.form || (opts.body !== undefined ? JSON.stringify(opts.body) : undefined),
    });
  } catch {
    throw new ApiError(0, { code: "offline", detail: "Can't reach the Séduisant server. Check your connection and try again in a minute." });
  }
  if (res.status === 401 && retry && token) {
    refreshing = refreshing || refresh().finally(() => (refreshing = null));
    if (await refreshing) return api(path, opts, false);
    localStorage.removeItem("access");
    localStorage.removeItem("refresh");
    location.href = location.pathname.startsWith("/staff") ? "/staff" : "/login";
  }
  const text = await res.text();
  if (res.status === 403 && text.includes('"off_duty"')) window.dispatchEvent(new Event("duty-changed"));
  let data: any = null;
  try { data = text ? JSON.parse(text) : null; }
  catch {
    // A web page came back instead of data: wrong server address, or the server is mid-deploy / out of date.
    throw new ApiError(res.status, { code: "not_api", detail: res.status === 404
      ? "The server doesn't have this feature yet. It may still be updating; wait a few minutes and try again. If it keeps happening, the backend needs redeploying on Render."
      : `The server replied with a web page instead of data (status ${res.status}). Check that it has finished deploying, then try again.` });
  }
  if (!res.ok) throw new ApiError(res.status, data);
  return data as T;
}

/* Calls that don't use a signed-in account (e.g. the clock-in display, unlocked with its own password). */
export async function publicApi<T = any>(path: string, opts: { body?: any; headers?: Record<string, string> } = {}): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, { method: opts.body !== undefined ? "POST" : "GET",
      headers: { ...(opts.body !== undefined ? { "Content-Type": "application/json" } : {}), ...(opts.headers || {}) },
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined });
  } catch {
    throw new ApiError(0, { code: "offline", detail: "Can't reach the Séduisant server. Check the connection; trying again shortly." });
  }
  const text = await res.text();
  let data: any = null;
  try { data = text ? JSON.parse(text) : null; } catch { throw new ApiError(res.status, { code: "not_api", detail: `Server not ready (status ${res.status}). Trying again shortly.` }); }
  if (!res.ok) throw new ApiError(res.status, data);
  return data as T;
}

export const list = <T = any>(path: string) => api<{ results: T[]; count: number }>(path).then((r: any) => (r && r.results ? r.results : r) as T[]);

const SYMBOLS: Record<string, string> = { MYR: "RM", SGD: "S$" };
/** Platform currency, loaded from /api/config before the app renders (MYR unless HQ chose SGD). */
/* Date / number locale for the chosen language (EN | 中文). */
export const LOC = (() => { try { return localStorage.getItem("lang") === "zh" ? "zh-CN" : "en-MY"; } catch { return "en-MY"; } })();
export const CURRENCY = { code: "MYR", symbol: "RM", locale: "en-MY" };
export const loadConfig = () =>
  fetch(BASE + "/config").then((r) => r.json()).then((c) => { if (c?.code) Object.assign(CURRENCY, { code: c.code, symbol: c.symbol, locale: c.locale }); }).catch(() => {});

/** Format money. Pass the record's own currency (e.g. invoice.currency) when it has one. */
export const rm = (n: number | string | null | undefined, code?: string) =>
  (code ? SYMBOLS[code] || code : CURRENCY.symbol) + " " + Number(n || 0).toLocaleString(CURRENCY.locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const initials = (name = "") => name.split(" ").filter(Boolean).map((x) => x[0]).join("").slice(0, 2).toUpperCase();

export const fmtTime = (iso: string) => new Date(iso).toLocaleTimeString(LOC, { hour: "2-digit", minute: "2-digit", hour12: false });
export const fmtDate = (iso: string) => new Date(iso).toLocaleDateString(LOC, { weekday: "short", day: "numeric", month: "short" });
export const fmtDateTime = (iso: string) => `${fmtDate(iso)} ${fmtTime(iso)}`;
export const isoDate = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

export const STATUS: Record<string, [string, string]> = {
  AWAITING_PAYMENT: ["Awaiting payment", "s-amber"],
  CONFIRMED: ["Confirmed · paid", "s-green"],
  CHECKED_IN: ["Checked in", "s-blue"],
  AWAITING_CLIENT: ["Awaiting client confirmation", "s-plum"],
  COMPLETED: ["Completed & verified", "s-grey"],
  FLAGGED: ["Flagged for review", "s-red"],
  CANCELLED: ["Cancelled", "s-red"],
  RELEASED: ["Released (unpaid)", "s-grey"],
  NO_SHOW: ["No-show", "s-red"],
};

/** Download a CSV (or any file) from an authenticated endpoint. */
export async function download(path: string, filename: string) {
  const go = () => fetch(`${BASE}${path}`, { headers: { Authorization: `Bearer ${localStorage.getItem("access") || ""}`, "X-Device-Id": deviceId() } });
  let res = await go();
  if (res.status === 401 && (await refresh())) res = await go();
  if (!res.ok) throw new ApiError(res.status, await res.json().catch(() => null));
  const url = URL.createObjectURL(await res.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: filename });
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

/** 380 → "6h 20m", 45 → "45 min", 120 → "2h". */
export function fmtMins(m: number | string | null | undefined) {
  const n = Math.round(Number(m) || 0);
  if (n < 60) return `${n} min`;
  const h = Math.floor(n / 60), r = n % 60;
  return r ? `${h}h ${r}m` : `${h}h`;
}
