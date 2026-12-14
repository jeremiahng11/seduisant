const BASE = (import.meta.env.VITE_API_URL || "") + "/api";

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

function deviceId() {
  let id = localStorage.getItem("device_id");
  if (!id) {
    id = crypto.randomUUID();
    localStorage.setItem("device_id", id);
  }
  return id;
}

let refreshing: Promise<boolean> | null = null;
async function refresh(): Promise<boolean> {
  const r = localStorage.getItem("refresh");
  if (!r) return false;
  const res = await fetch(`${BASE}/auth/refresh`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ refresh: r }) });
  if (!res.ok) return false;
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
  const res = await fetch(`${BASE}${path}`, {
    method: opts.method || (opts.body !== undefined || opts.form ? "POST" : "GET"),
    headers,
    body: opts.form || (opts.body !== undefined ? JSON.stringify(opts.body) : undefined),
  });
  if (res.status === 401 && retry && token) {
    refreshing = refreshing || refresh().finally(() => (refreshing = null));
    if (await refreshing) return api(path, opts, false);
    localStorage.removeItem("access");
    location.href = "/login";
  }
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (!res.ok) throw new ApiError(res.status, data);
  return data as T;
}

export const list = <T = any>(path: string) => api<{ results: T[]; count: number }>(path).then((r: any) => (r && r.results ? r.results : r) as T[]);

export const rm = (n: number | string | null | undefined) =>
  "RM " + Number(n || 0).toLocaleString("en-MY", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const initials = (name = "") => name.split(" ").filter(Boolean).map((x) => x[0]).join("").slice(0, 2).toUpperCase();

export const fmtTime = (iso: string) => new Date(iso).toLocaleTimeString("en-MY", { hour: "2-digit", minute: "2-digit", hour12: false });
export const fmtDate = (iso: string) => new Date(iso).toLocaleDateString("en-MY", { weekday: "short", day: "numeric", month: "short" });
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
