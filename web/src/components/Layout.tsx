import { createContext, ReactNode, useContext, useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Boxes, ScanLine,
  BadgeCheck, Bell, Briefcase, CalendarDays, CalendarRange, ChartColumn, Clock, Fingerprint, History, KeyRound,
  ArrowLeftRight, CalendarClock, LayoutDashboard, LogOut, Percent, Upload, Plane, Receipt, ReceiptText, Settings2, ShieldCheck,
  Sparkles, Store, Tag, UserCog, Users, UsersRound, Wallet, FileCheck2, CreditCard, Menu as MenuIcon, Smartphone } from "lucide-react";
import { api, fmtDateTime, list } from "../api";
import { ROLE_LABEL, useAuth } from "../auth";
import { Avatar, ErrorText, Field, Modal, PinInput } from "./ui";
import { LangToggle } from "../i18n";

type Item = [to: string, icon: any, label: string, caps: string[] | null, count?: number];

function useNav(): { label: string; items: Item[] }[] {
  const { can, me } = useAuth();
  const { data: dash } = useQuery({ queryKey: ["dash"], queryFn: () => api("/dashboard"), refetchInterval: 30000, enabled: !!me && me.role !== "STAFF" });
  const mgmt: Item[] = [
    ["/", LayoutDashboard, me?.outlet ? "Outlet Dashboard" : "Dashboard", ["reports.group", "reports.outlet", "bookings.all", "bookings.outlet"]],
    ["/appointments", CalendarDays, "Appointments", ["bookings.all", "bookings.outlet"], dash?.awaiting_payment],
    ["/board", CalendarClock, "Today & Upcoming", ["bookings.all", "bookings.outlet", "bookings.own", "roster.view"]],
    ["/reviews", BadgeCheck, "Treatment Reviews", ["confirmations.review"], dash?.flagged_treatments],
    ["/pos", Receipt, can("bookings.all", "bookings.outlet", "reports.group") ? "Sales & Invoices" : "Invoices", ["sales.pos", "reports.group", "invoices.create"]],
    ["/transactions", ArrowLeftRight, "Transactions", ["bookings.all", "bookings.outlet", "reports.group"]],
    ["/einvoice", FileCheck2, "e-Invoice (LHDN)", ["einvoice.manage"]],
    ["/clients", UsersRound, "Clients", ["bookings.all", "bookings.outlet", "reports.group"]],
    ["/pricing", Tag, "Services & Pricing", ["catalog.manage", "pricing.approve"]],
    ["/payment-types", CreditCard, "Payment Types", ["payments.setup"]],
    ["/roster", CalendarRange, "Duty Roster", ["staff.manage", "staff.outlet", "roster.view"]],
    ["/attendance", Fingerprint, "Attendance", ["attendance.all", "attendance.outlet"]],
    ["/scan", ScanLine, "Scan Staff Clock-in", ["attendance.outlet", "attendance.all"]],
    ["/approvals", Plane, "Staff Leave & Hours", ["hr.approve_all", "hr.approve_outlet"]],
    ["/hr", Briefcase, "HR Settings", ["hr.manage"]],
    ["/commission", Percent, "Commission Rules", ["commission.rules"]],
    ["/payroll", Wallet, "Payroll & Salary", ["payroll.view"]],
    ["/pins", KeyRound, can("pins.hold") ? "Daily PIN Control" : "Request PIN", ["pins.hold", "pins.request"], dash?.pending_pin_requests || undefined],
    ["/outlets", Store, can("outlets.manage") ? "Outlets" : "My Outlet", ["outlets.manage", "outlet.settings"]],
    ["/users", UserCog, "Users & Roles", ["users.manage"]],
    ["/access", ShieldCheck, "Access Control", ["users.manage"]],
    ["/stock", Boxes, "Stock", ["stock.manage", "reports.outlet", "reports.group", "catalog.manage"]],
    ["/reports", ChartColumn, "Reports", ["reports.group", "reports.outlet", "stock.manage", "attendance.all", "attendance.outlet", "hr.approve_all", "hr.approve_outlet", "payroll.view", "audit.all", "audit.outlet", "einvoice.manage"]],
    ["/audit", History, "Audit Trail", ["audit.all", "audit.outlet"]],
    ["/import", Upload, "Import Data", ["settings.manage"]],
    ["/settings", Settings2, "Settings", ["settings.manage"]],
  ];
  const mine: Item[] = [
    ["/me/day", Sparkles, "My Day", null],
    ["/me/clock", Clock, "Clock In / Out", null],
    ["/me/clients", Users, "My Clients", null],
    ["/me/commission", Percent, "My Commission", null],
    ["/me/extra-hours", ShieldCheck, "Extra Hours", null],
    ["/me/leave", Plane, "My Leave", null],
    ["/me/payslips", ReceiptText, "My Payslips", null],
  ];
  const visible = (items: Item[]) => items.filter(([, , , caps]) => !caps || can(...caps));
  const groups = [{ label: me?.outlet ? "OUTLET CONSOLE" : "HQ CONSOLE", items: visible(mgmt) }];
  if (me?.staff_id) groups.push({ label: "MY WORK", items: (me.is_beautician ? mine : mine.filter(([to]) => !["/me/day", "/me/clients", "/me/commission"].includes(to)))
    .filter(([to]) => !(to === "/me/clients" && me.client_access === "NONE")) });
  return groups.filter((g) => g.items.length);
}

/* ---------- Protected actions: HQ acts directly, everyone else enters today's outlet PIN ---------- */
type Runner = <T>(label: string, fn: (pin?: string) => Promise<T>) => Promise<T | undefined>;
const PinCtx = createContext<Runner>(null as any);
export const useProtected = () => useContext(PinCtx);

function PinProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<{ label: string } | null>(null);
  const [pin, setPin] = useState("");
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef<{ fn: (pin?: string) => Promise<any>; resolve: (v: any) => void } | null>(null);
  const [requested, setRequested] = useState(false);

  const run: Runner = async (label, fn) => {
    // try without a PIN first (the server decides who needs one — e.g. back-dating needs it from everyone except
    // Owner / HQ admin accounts, even staff who can see all bookings): HQ may have switched the PIN off for this kind of action (e.g. same-day booking,
    // change of beautician). Only if the server asks for one does the PIN box open.
    try { return await fn(undefined); } catch (e: any) { if (!e?.data?.pin_required) throw e; }
    setPin(""); setErr(null); setRequested(false); setState({ label });
    return new Promise((resolve) => (pending.current = { fn, resolve }));
  };
  const submit = async () => {
    if (!pending.current) return;
    setBusy(true); setErr(null);
    try {
      const v = await pending.current.fn(pin);
      pending.current.resolve(v);
      setState(null);
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(false);
    }
  };
  const requestPin = async () => {
    try {
      await api("/pin-requests", { body: { reason: state?.label || "Protected change" } });
      setRequested(true);
    } catch (e) { setErr(e); }
  };
  return (
    <PinCtx.Provider value={run}>
      {children}
      {state && (
        <Modal title="Enter today's outlet PIN" onClose={() => { pending.current?.resolve(undefined); setState(null); }}>
          <p className="muted">{state.label} is a protected action. HQ gives out the daily PIN on request.</p>
          <PinInput onChange={setPin} />
          <ErrorText error={err} />
          <div className="row">
            <button className="btn grow" onClick={requestPin} disabled={requested} style={{ justifyContent: "center" }}>
              {requested ? "Requested — check notifications" : "Request PIN from HQ"}
            </button>
            <button className="btn p grow" disabled={pin.length !== 4 || busy} onClick={submit} style={{ justifyContent: "center" }}>Confirm</button>
          </div>
          <p className="small muted">Logged to the audit trail with your staff ID and device.</p>
        </Modal>
      )}
    </PinCtx.Provider>
  );
}

const BOOKING_KINDS = ["booking_new", "booking_by_staff", "standin_needed", "booking_paid", "booking_changed", "booking_cancelled", "booking_no_show", "booking_upcoming", "booking_digest", "standin"];

/** Bell + live pop-ups. Polls every 20 s; anything that arrived since the last check pops up bottom-right. */
function Notifications() {
  const [open, setOpen] = useState(false);
  const [toasts, setToasts] = useState<any[]>([]);
  const seen = useRef<number | null>(null);
  const nav = useNavigate();
  const qc = useQueryClient();
  const { can } = useAuth();
  const { data = [] } = useQuery({ queryKey: ["notes"], queryFn: () => list("/notifications?limit=30"), refetchInterval: 20000, refetchIntervalInBackground: true });
  const unread = data.filter((n: any) => !n.read_at).length;
  useEffect(() => {
    if (!data.length) return;
    const top = Math.max(...data.map((n: any) => n.id));
    if (seen.current === null) { seen.current = top; return; }   // first load: no pop-ups for old items
    const fresh = data.filter((n: any) => n.id > (seen.current as number) && !n.read_at);
    seen.current = top;
    if (!fresh.length) return;
    setToasts((t) => [...fresh.slice(0, 3), ...t].slice(0, 4));
    if (fresh.some((n: any) => BOOKING_KINDS.includes(n.kind))) {
      qc.invalidateQueries({ queryKey: ["upcoming"] }); qc.invalidateQueries({ queryKey: ["appts-today"] }); qc.invalidateQueries({ queryKey: ["dash"] });
    }
    fresh.slice(0, 3).forEach((n: any) => setTimeout(() => setToasts((t) => t.filter((x) => x.id !== n.id)), 9000));
  }, [data]);
  const go = (n: any) => {
    setOpen(false); setToasts((t) => t.filter((x) => x.id !== n.id));
    api(`/notifications/${n.id}/read`, { body: {} }).catch(() => {});
    const d = n.data || {};
    if (d.appointment) nav(can("bookings.all", "bookings.outlet") ? `/appointments?date=${d.date || ""}&open=${d.appointment}` : "/me/day");
    else if (n.kind === "booking_digest") nav("/me/day");
    else if (n.kind === "leave") nav("/approvals");
    else if (n.kind === "price_approval") nav("/pricing");
    else if (n.kind === "treatment_flag") nav("/reviews");
    else if (n.kind === "extra_hours") nav("/me/extra-hours");
  };
  return (
    <>
      <button className="btn sm" onClick={() => { setOpen(true); api("/notifications/read_all", { body: {} }).then(() => qc.invalidateQueries({ queryKey: ["notes"] })); }} aria-label="Notifications">
        <Bell size={16} />{unread > 0 && <span className="badge s-red">{unread}</span>}
      </button>
      {open && (
        <Modal title="Notifications" onClose={() => setOpen(false)}>
          <div className="col" style={{ maxHeight: 460, overflowY: "auto", gap: 2 }}>
            {data.length === 0 && <div className="empty">Nothing yet</div>}
            {data.map((n: any) => (
              <div key={n.id} className={`note-item ${n.read_at ? "" : "unread"}`} onClick={() => go(n)}>
                {!n.read_at ? <span className="dot" /> : <span style={{ width: 8 }} />}
                <div className="grow"><div className="b">{n.title}</div><div className="small muted">{n.body}</div>
                  <div className="small muted" style={{ marginTop: 2 }}>{fmtDateTime(n.created_at)}</div></div>
              </div>
            ))}
          </div>
        </Modal>
      )}
      <div className="toasts">
        {toasts.map((n) => (
          <div key={n.id} className="toast" onClick={() => go(n)}>
            <div className="ic">{BOOKING_KINDS.includes(n.kind) ? <CalendarClock size={16} /> : <Bell size={16} />}</div>
            <div className="grow"><div className="t1">{n.title}</div><div className="t2">{n.body}</div></div>
          </div>
        ))}
      </div>
    </>
  );
}

// pages outlet staff can still open when not clocked in (no client data, bookings or sales)
const DUTY_FREE = ["/attendance", "/scan", "/me/clock", "/me/commission", "/me/extra-hours", "/me/leave", "/me/payslips", "/staff"];

/** Outlet staff and managers: client details, bookings and sales only while clocked in. */
export function DutyLock() {
  return (
    <div className="card" style={{ maxWidth: 520, margin: "40px auto", textAlign: "center", padding: 28 }}>
      <h2 style={{ fontSize: 22 }}>Clock in to continue</h2>
      <p className="muted">Client details, bookings and sales are only available while you're clocked in. This keeps client data safe outside working hours.</p>
      <NavLink to="/staff" className="btn p" style={{ display: "inline-flex", marginTop: 8 }}>Go to clock in</NavLink>
      <p className="small muted" style={{ marginTop: 12 }}>You can still see your attendance, leave and payslips. If you need access without clocking in, ask HQ.</p>
    </div>
  );
}

export default function Layout() {
  const { me, logout, can } = useAuth();
  const groups = useNav();
  const [menu, setMenu] = useState(false);       // phones: the menu slides in from the left
  const loc = useLocation();
  useEffect(() => setMenu(false), [loc.pathname]);
  return (
    <PinProvider>
      <div className="shell">
        {menu && <div className="side-backdrop" onClick={() => setMenu(false)} />}
        <aside className={`side ${menu ? "open" : ""}`}>
          <img src="/logo-white.png" alt="Séduisant" className="logo" />
          <NavLink to="/staff" className="nav" style={{ background: "rgba(216,180,138,.14)", color: "#D8B48A", marginBottom: 10 }}><Smartphone size={17} />Staff app · Clock in</NavLink>
          {groups.map((g) => (
            <div key={g.label} style={{ marginBottom: 10 }}>
              <div className="label">{g.label}</div>
              {g.items.map(([to, Icon, label, , count]) => (
                <NavLink key={to} to={to} end={to === "/"} className={({ isActive }) => `nav ${isActive ? "active" : ""}`}>
                  <Icon size={17} />{label}{!!count && <span className="count">{count}</span>}
                </NavLink>
              ))}
            </div>
          ))}
          <div className="me">
            <Avatar name={me?.name || ""} size={34} />
            <div className="grow"><div className="n">{me?.name}</div><div className="r">{ROLE_LABEL[me?.role || ""]}{me?.outlet_name ? ` · ${me.outlet_name}` : ""}</div></div>
            <button className="btn sm" style={{ background: "transparent", border: "none", color: "#9aa4aa" }} onClick={logout} aria-label="Sign out"><LogOut size={16} /></button>
          </div>
        </aside>
        <div className="main">
          <div className="top">
            <button className="btn sm menu-btn" onClick={() => setMenu(true)} aria-label="Menu"><MenuIcon size={18} /></button>
            <span className="badge s-bronze"><Store size={13} />{me?.outlet_name || (can("bookings.all", "reports.group") ? "All outlets" : "No outlet set")}</span>
            <span className="grow" />
            <LangToggle />
            <Notifications />
          </div>
          <div className="content">{me?.duty_locked && !DUTY_FREE.some((p) => loc.pathname.startsWith(p)) ? <DutyLock /> : <Outlet />}</div>
        </div>
      </div>
    </PinProvider>
  );
}

export function SelectOutlet({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const { me, can } = useAuth();
  const { data = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  if (!can("bookings.all", "reports.group")) return <span className="badge s-bronze">{me?.outlet_name}</span>;
  return (
    <Field label="Outlet">
      <select className="input" value={value} onChange={(e) => onChange(e.target.value)} style={{ minWidth: 200 }}>
        {data.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}
      </select>
    </Field>
  );
}
