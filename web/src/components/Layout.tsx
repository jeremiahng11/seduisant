import { createContext, ReactNode, useContext, useRef, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  BadgeCheck, Bell, Briefcase, CalendarDays, CalendarRange, ChartColumn, Clock, Fingerprint, History, KeyRound,
  LayoutDashboard, LogOut, Percent, Plane, Receipt, ReceiptText, ShieldCheck, Sparkles, Store, Tag, UserCog, Users,
  UsersRound, Wallet,
} from "lucide-react";
import { api, list } from "../api";
import { ROLE_LABEL, useAuth } from "../auth";
import { Avatar, ErrorText, Field, Modal, PinInput } from "./ui";

type Item = [to: string, icon: any, label: string, caps: string[] | null, count?: number];

function useNav(): { label: string; items: Item[] }[] {
  const { can, me } = useAuth();
  const { data: dash } = useQuery({ queryKey: ["dash"], queryFn: () => api("/dashboard"), refetchInterval: 30000, enabled: !!me && me.role !== "STAFF" });
  const mgmt: Item[] = [
    ["/", LayoutDashboard, me?.role === "OUTLET_MANAGER" ? "Outlet Dashboard" : "Dashboard", ["reports.group", "reports.outlet", "bookings.all", "bookings.outlet"]],
    ["/appointments", CalendarDays, "Appointments", ["bookings.all", "bookings.outlet"], dash?.awaiting_payment],
    ["/reviews", BadgeCheck, "Treatment Reviews", ["confirmations.review"], dash?.flagged_treatments],
    ["/pos", Receipt, "Sales & Refunds", ["sales.pos", "reports.group"]],
    ["/clients", UsersRound, "Clients", ["bookings.all", "bookings.outlet", "reports.group"]],
    ["/pricing", Tag, "Services & Pricing", ["catalog.manage", "pricing.approve"]],
    ["/roster", CalendarRange, "Duty Roster", ["staff.manage", "staff.outlet"]],
    ["/attendance", Fingerprint, "Attendance", ["attendance.all", "attendance.outlet"]],
    ["/approvals", Plane, "Leave & Extra Hours", ["hr.approve_all", "hr.approve_outlet"]],
    ["/hr", Briefcase, "HR Settings", ["hr.manage"]],
    ["/commission", Percent, "Commission Rules", ["commission.rules"]],
    ["/payroll", Wallet, "Payroll & Salary", ["payroll.view"]],
    ["/pins", KeyRound, can("pins.hold") ? "Daily PIN Control" : "Request PIN", ["pins.hold", "pins.request"], dash?.pending_pin_requests || undefined],
    ["/outlets", Store, "Outlets", ["outlets.manage"]],
    ["/users", UserCog, "Users & Roles", ["users.manage"]],
    ["/reports", ChartColumn, "Reports", ["reports.group", "reports.outlet"]],
    ["/audit", History, "Audit Trail", ["audit.all", "audit.outlet"]],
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
  const groups = [{ label: me?.role === "OUTLET_MANAGER" ? "OUTLET CONSOLE" : "HQ CONSOLE", items: visible(mgmt) }];
  if (me?.staff_id) groups.push({ label: "MY WORK", items: me.is_beautician ? mine : mine.filter(([to]) => !["/me/day", "/me/clients", "/me/commission"].includes(to)) });
  return groups.filter((g) => g.items.length);
}

/* ---------- Protected actions: HQ acts directly, everyone else enters today's outlet PIN ---------- */
type Runner = <T>(label: string, fn: (pin?: string) => Promise<T>) => Promise<T | undefined>;
const PinCtx = createContext<Runner>(null as any);
export const useProtected = () => useContext(PinCtx);

function PinProvider({ children }: { children: ReactNode }) {
  const { can } = useAuth();
  const [state, setState] = useState<{ label: string } | null>(null);
  const [pin, setPin] = useState("");
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef<{ fn: (pin?: string) => Promise<any>; resolve: (v: any) => void } | null>(null);
  const [requested, setRequested] = useState(false);

  const run: Runner = async (label, fn) => {
    if (can("bookings.all", "refund.direct")) return fn(undefined);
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

function Notifications() {
  const [open, setOpen] = useState(false);
  const { data = [] } = useQuery({ queryKey: ["notes"], queryFn: () => list("/notifications?limit=20"), refetchInterval: 30000 });
  const unread = data.filter((n: any) => !n.read_at).length;
  return (
    <>
      <button className="btn sm" onClick={() => { setOpen(true); api("/notifications/read_all", { body: {} }); }} aria-label="Notifications">
        <Bell size={16} />{unread > 0 && <span className="badge s-red">{unread}</span>}
      </button>
      {open && (
        <Modal title="Notifications" onClose={() => setOpen(false)}>
          <div className="col" style={{ maxHeight: 420, overflowY: "auto" }}>
            {data.length === 0 && <div className="empty">Nothing yet</div>}
            {data.map((n: any) => (
              <div key={n.id} className="card" style={{ padding: 12 }}>
                <div className="b">{n.title}</div>
                <div className="small muted">{n.body}</div>
              </div>
            ))}
          </div>
        </Modal>
      )}
    </>
  );
}

export default function Layout() {
  const { me, logout } = useAuth();
  const groups = useNav();
  return (
    <PinProvider>
      <div className="shell">
        <aside className="side">
          <img src="/logo-white.png" alt="Séduisant" className="logo" />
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
            <span className="badge s-bronze"><Store size={13} />{me?.outlet_name || "All outlets"}</span>
            <span className="grow" />
            <Notifications />
          </div>
          <div className="content"><Outlet /></div>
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
