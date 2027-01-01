import { useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { DutyLock } from "../components/Layout";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, Download, Users, CalendarDays, CalendarPlus, Camera, CheckCircle2, ChevronRight, Clock as ClockIcon, FileText, LayoutGrid, LogOut, Menu, Plane, QrCode, Receipt, ScanLine, ShoppingBag, XCircle } from "lucide-react";
import { api, fmtMins, fmtTime, list, LOC } from "../api";
import { NewBooking } from "./Appointments";
import { NewSale } from "./Sales";
import { disablePush, enablePush, isAndroid, isIOS, pushState, resyncPush, standalone, type PushState } from "../push";
import { useAuth } from "../auth";
import { ErrorText } from "../components/ui";
import { QrScanner } from "../components/QrScanner";
import { MyClockCode } from "./Mine";
import { LangToggle } from "../i18n";

/* Staff app (/staff): a phone-first home for staff — clock in / out, my day, leave, payslips. Installable on its own. */
export function StaffShell() {
  const { me, logout, can } = useAuth() as any;
  useEffect(() => { resyncPush(); }, []);
  const locked = !!me?.duty_locked;          // not clocked in: only clock-in and her own things
  const tabs: [string, any, string][] = [["/staff", ClockIcon, "Clock"], ...(!locked ? [["/staff/today", CalendarDays, "Today"]] as [string, any, string][] : []),
    ...(!locked && can("bookings.all", "bookings.outlet", "bookings.own") ? [["/staff/book", CalendarPlus, "Book"]] as [string, any, string][] : []),
    ...(!locked && can("sales.pos", "invoices.create") ? [["/staff/sell", ShoppingBag, "Sell"]] as [string, any, string][] : []),
    ["/staff/more", Menu, "More"]];
  const loc = useLocation();
  const lockedHere = locked && ["/staff/today", "/staff/book", "/staff/sell", "/staff/day"].some((p) => loc.pathname.startsWith(p));
  return (
    <div style={{ minHeight: "100vh", background: "var(--cream, #FAF7F4)", paddingBottom: 76 }}>
      <div className="row" style={{ background: "#2B3238", color: "#fff", padding: "12px 16px", position: "sticky", top: 0, zIndex: 5 }}>
        <img src="/logo-white.png" alt="Séduisant" style={{ height: 26 }} />
        <span className="grow small" style={{ textAlign: "right", color: "#D8B48A", marginRight: 8 }}>{me?.name}{me?.outlet_name ? ` · ${me.outlet_name}` : ""}</span>
        <LangToggle dark />
        <button style={{ color: "#fff", background: "transparent", border: "1px solid rgba(255,255,255,.3)", borderRadius: 8, padding: "6px 8px", marginLeft: 10, cursor: "pointer" }} aria-label="Sign out" onClick={() => { logout?.(); location.href = "/staff/login"; }}><LogOut size={16} /></button>
      </div>
      {locked && <div className="small" style={{ background: "#FFF4E0", color: "#7A4B12", padding: "8px 16px", textAlign: "center" }}>Clock in to use bookings, sales and client details.</div>}
      <div style={{ maxWidth: 640, margin: "0 auto", padding: 14 }}>{lockedHere ? <DutyLock /> : <Outlet />}</div>
      <nav style={{ position: "fixed", bottom: 0, left: 0, right: 0, background: "#fff", borderTop: "1px solid #E6DCD5", display: "flex", zIndex: 6 }}>
        {tabs.map(([to, Icon, label]) => (
          <NavLink key={to} to={to} end={to === "/staff"} style={({ isActive }) => ({ flex: 1, textAlign: "center", padding: "8px 0 10px", fontSize: 11,
            color: isActive && to !== "/" ? "#8D571F" : "#6B747A", textDecoration: "none", fontWeight: isActive && to !== "/" ? 700 : 500 })}>
            <Icon size={20} /><div>{label}</div></NavLink>))}
      </nav>
    </div>
  );
}

/* Book an appointment from the phone (any time range, treatment can be decided later). */
export function StaffBook() {
  const { me, can } = useAuth();
  const nav = useNavigate();
  const [k, setK] = useState(0);
  const { data: staff = [] } = useQuery({ queryKey: ["staff", me?.outlet, "beauticians"], enabled: !!me?.outlet,
    queryFn: () => list(`/staff?outlet=${me?.outlet}&is_beautician=true&limit=100`) });
  if (!me?.outlet) return <div className="card muted">Your account isn't attached to an outlet. Ask HQ to set it in Users &amp; Roles, or book in the console.</div>;
  return (
    <div className="col">
      <div className="card col"><b>Book an appointment</b><span className="small muted">Choose the client, time and beautician. The treatment can be left to decide later.</span>
        <button className="btn p" style={{ justifyContent: "center" }} onClick={() => setK(k + 1)}><CalendarPlus size={16} /> New booking</button>
        {can("bookings.all", "bookings.outlet") && <Link className="btn" style={{ justifyContent: "center" }} to="/appointments">Open the full calendar</Link>}</div>
      {k > 0 && <NewBooking key={k} outlet={String(me.outlet)} staff={staff} onClose={() => { setK(0); nav("/staff/today"); }} />}
    </div>
  );
}

/* New sale (pay now) or new invoice (pay later) from the phone. */
export function StaffSell() {
  const [mode, setMode] = useState<"" | "sale" | "invoice">("");
  return (
    <div className="col">
      <button className="card row" style={{ cursor: "pointer", textAlign: "left", border: "1px solid #E6DCD5" }} onClick={() => setMode("sale")}>
        <ShoppingBag color="#8D571F" /><div className="grow"><b>New sale</b><div className="small muted">Client pays now — walk-in allowed</div></div><ChevronRight size={18} /></button>
      <button className="card row" style={{ cursor: "pointer", textAlign: "left", border: "1px solid #E6DCD5" }} onClick={() => setMode("invoice")}>
        <FileText color="#8D571F" /><div className="grow"><b>New invoice</b><div className="small muted">For a client, with a due date — send to her app, pay later</div></div><ChevronRight size={18} /></button>
      <Link className="card row" style={{ textDecoration: "none", color: "inherit" }} to="/pos"><Receipt color="#8D571F" /><div className="grow"><b>Sales &amp; invoices</b><div className="small muted">Find a bill, take payment, refunds</div></div><ChevronRight size={18} /></Link>
      {mode && <NewSale mode={mode} onClose={() => setMode("")} />}
    </div>
  );
}

/* Who's in: everyone at my outlet (HQ: any outlet) — clocked in, on a break, clocked out, or not in yet. */
export function StaffTeam() {
  const { can } = useAuth();
  const hq = can("attendance.all", "bookings.all");
  const [outlet, setOutlet] = useState("");
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets"), enabled: hq });
  const { data } = useQuery({ queryKey: ["whos-in", outlet], refetchInterval: 30000, queryFn: () => api(`/attendance/whos-in${outlet ? `?outlet=${outlet}` : ""}`) });
  const dot: Record<string, string> = { IN: "#3E8E6A", BREAK: "#C8861C", OUT: "#8A9399", NOT_IN: "#D5D9DC" };
  const word: Record<string, string> = { IN: "In since", BREAK: "On break since", OUT: "Clocked out at", NOT_IN: "Not in yet" };
  return (
    <div className="col" style={{ gap: 10 }}>
      <div className="row"><b className="grow" style={{ fontSize: 18 }}>Who's in{data ? ` · ${data.in} now` : ""}</b>
        {hq && <select className="input" style={{ width: 170 }} value={outlet} onChange={(e) => setOutlet(e.target.value)}>
          <option value="">All outlets</option>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>}</div>
      {(data?.rows || []).map((r: any) => (
        <div key={r.staff} className="card row" style={{ gap: 10, padding: 12 }}>
          <div style={{ width: 12, height: 12, borderRadius: 6, background: dot[r.state] }} />
          <div className="grow"><b>{r.name}</b><div className="small muted">{[r.position, hq ? r.outlet : "", r.shift && `shift ${r.shift}`].filter(Boolean).join(" · ")}</div></div>
          <div className="small" style={{ textAlign: "right" }}>{r.leave ? <span className="badge s-blue">{r.leave}</span> : <>{word[r.state]}{r.since ? ` ${fmtTime(r.since)}` : ""}</>}
            {r.late_min > 0 && <div style={{ color: "#A4452C" }}>late {fmtMins(r.late_min)}</div>}</div>
        </div>))}
      {data && !data.rows.length && <div className="card muted">No staff</div>}
    </div>
  );
}

/* Turn on notifications and install the app (steps for iPhone and Android). */
let installEvt: any = null;
if (typeof window !== "undefined") window.addEventListener("beforeinstallprompt", (e: any) => { e.preventDefault(); installEvt = e; });

function AppSetup() {
  const [st, setSt] = useState<PushState | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [canInstall, setCanInstall] = useState(!!installEvt);
  useEffect(() => { pushState().then(setSt); const t = setInterval(() => setCanInstall(!!installEvt), 1000); return () => clearInterval(t); }, []);
  const on = async () => { setBusy(true); setMsg(""); try { const r = await enablePush(); setSt(r); if (r === "on") { await api("/me/push/test", { body: {} }).catch(() => {}); setMsg("Done — a test notification is on its way."); } } catch (e: any) { setMsg(e?.message || "Couldn't turn on notifications"); } finally { setBusy(false); } };
  const off = async () => { setBusy(true); await disablePush(); setSt("off"); setBusy(false); setMsg("Notifications are off on this phone."); };
  const installed = standalone();
  const ios = isIOS(), android = isAndroid();
  return (
    <div className="col" style={{ gap: 10 }}>
      <div className="card col" style={{ gap: 8 }}>
        <div className="row"><Bell size={18} color="#8D571F" /><b className="grow">Notifications</b>
          {st === "on" && <span className="badge s-green">On</span>}</div>
        <span className="small muted">Get new bookings, clock-ins, leave answers and payslips on this phone, even when the app is closed.</span>
        {st === "on" && <div className="row" style={{ gap: 8 }}><button className="btn" disabled={busy} onClick={() => api("/me/push/test", { body: {} }).then(() => setMsg("Test sent.")).catch((e: any) => setMsg(e?.message))}>Send a test</button>
          <button className="btn ghost" disabled={busy} onClick={off}>Turn off</button></div>}
        {st === "off" && <button className="btn p" disabled={busy} onClick={on}>{busy ? "Turning on…" : "Turn on notifications"}</button>}
        {st === "ios-install" && <div className="note small">On iPhone, notifications work once the app is on your Home Screen (iOS 16.4 or newer). Follow the steps below, open <b>Séduisant Staff</b> from the Home Screen, then come back here.</div>}
        {st === "blocked" && <div className="note small">Notifications are blocked for this app. {ios ? "iPhone: Settings → Notifications → Séduisant Staff → Allow Notifications." : "Android: tap the lock icon next to the address (or long-press the app icon → App info) → Notifications → Allow."} Then come back and tap Turn on.</div>}
        {st === "unsupported" && <div className="note small">This browser can't show notifications. On Android use Chrome; on iPhone add the app to the Home Screen first.</div>}
        {msg && <span className="small">{msg}</span>}
      </div>
      <div className="card col" style={{ gap: 8 }}>
        <div className="row"><Download size={18} color="#8D571F" /><b className="grow">Install the staff app</b>{installed && <span className="badge s-green">Installed</span>}</div>
        {installed ? <span className="small muted">You're using the installed app. It opens straight on Clock.</span> : <>
          {canInstall && <button className="btn p" onClick={async () => { installEvt?.prompt(); await installEvt?.userChoice; installEvt = null; setCanInstall(false); }}>Install Séduisant Staff</button>}
          {(ios || !android) && <div className="small"><b>iPhone / iPad (Safari)</b><ol style={{ margin: "4px 0 0 18px", padding: 0, lineHeight: 1.6 }}>
            <li>Open <b>seduisant-admin.onrender.com/staff</b> in <b>Safari</b>.</li>
            <li>Tap the <b>Share</b> button (square with an arrow up) at the bottom.</li>
            <li>Scroll down and tap <b>Add to Home Screen</b>, then <b>Add</b>.</li>
            <li>Open <b>Séduisant Staff</b> from your Home Screen and sign in.</li>
            <li>Go to <b>More → Turn on notifications</b> and tap <b>Allow</b>.</li></ol></div>}
          {(android || !ios) && <div className="small"><b>Android (Chrome)</b><ol style={{ margin: "4px 0 0 18px", padding: 0, lineHeight: 1.6 }}>
            <li>Open <b>seduisant-admin.onrender.com/staff</b> in <b>Chrome</b>.</li>
            <li>Tap <b>Install</b> above, or the <b>⋮</b> menu → <b>Install app</b> (or <b>Add to Home screen</b>).</li>
            <li>Open <b>Séduisant Staff</b> from your home screen or app drawer.</li>
            <li>Go to <b>More → Turn on notifications</b> and tap <b>Allow</b>.</li></ol></div>}
        </>}
      </div>
    </div>
  );
}

/* More: leave, payslips, scanning staff (managers), the full console. */
export function StaffMore() {
  const { can, me } = useAuth();
  const rows: [string, any, string, string, boolean][] = [
    ["/staff/team", Users, "Who's in", "Who has clocked in or out today", true],
    ["/staff/day", CalendarDays, "My day", "My appointments, sales and commission", !me?.duty_locked],
    ["/staff/leave", Plane, "Leave", "Apply for leave or MC, see your balance", true],
    ["/staff/payslips", Receipt, "Payslips", "Your published payslips", true],
    ["/scan", ScanLine, "Scan staff clock-in", "Scan a staff member's code to clock her in / out", can("attendance.outlet", "attendance.all")],
    ["/attendance", ClockIcon, "Attendance", "Who's in, late or left early; remarks", can("attendance.outlet", "attendance.all")],
    ["/", LayoutGrid, "Full console", "Everything else (calendar, clients, reports…)", !me?.duty_locked],
  ];
  return (
    <div className="col" style={{ gap: 8 }}>
      <AppSetup />
      {rows.filter((r) => r[4]).map(([to, Icon, label, sub]) => (
        <Link key={to} to={to} className="card row" style={{ textDecoration: "none", color: "inherit" }}>
          <Icon color="#8D571F" size={20} /><div className="grow"><b>{label}</b><div className="small muted">{sub}</div></div><ChevronRight size={18} /></Link>))}
      <a href="/privacy" className="small muted" style={{ textAlign: "center", marginTop: 6 }}>Privacy Notice · Notis Privasi</a>
    </div>
  );
}

const KIND: Record<string, string> = { IN: "Clocked in", OUT: "Clocked out", BREAK_START: "Break started", BREAK_END: "Back from break" };

/* Clock in / out: scan the front-desk QR yourself (location, Wi-Fi, registered phone, selfie), or show your code. */
export function StaffClock() {
  const qc = useQueryClient();
  const { data: mine } = useQuery({ queryKey: ["my-attendance"], queryFn: () => api("/attendance/mine?days=14"), refetchInterval: 30000 });
  const [mode, setMode] = useState<"scan" | "code">("scan");
  const [qr, setQr] = useState("");
  const [scanning, setScanning] = useState(false);
  const [pos, setPos] = useState<GeolocationPosition | null>(null);
  const [selfie, setSelfie] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  useEffect(() => {
    navigator.geolocation?.getCurrentPosition(setPos, (e) => setErr(new Error("Turn on location to clock in: " + e.message)), { enableHighAccuracy: true, timeout: 15000 });
  }, []);
  const needSelfie = !!mine?.rules?.selfie_required;
  const submit = async (kind = "AUTO", code = qr) => {
    setErr(null); setResult(null); setBusy(true);
    const f = new FormData();
    f.append("kind", kind); f.append("qr", code);
    if (pos) { f.append("lat", String(pos.coords.latitude)); f.append("lng", String(pos.coords.longitude)); f.append("accuracy", String(pos.coords.accuracy)); }
    if (selfie) f.append("selfie", selfie);
    try { setResult(await api("/attendance/clock", { form: f })); setQr(""); setSelfie(null); qc.invalidateQueries({ queryKey: ["my-attendance"] }); window.dispatchEvent(new Event("duty-changed")); }
    catch (e: any) { if (e.data?.checks) setResult(e.data); else setErr(e); } finally { setBusy(false); }
  };
  const next = mine?.next;
  return (
    <div className="col" style={{ gap: 12 }}>
      {mine && <div className="card row" style={{ gap: 12, background: mine.in_now ? "#E3F2EA" : "#fff", border: "1px solid #E6DCD5" }}>
        <div style={{ width: 12, height: 12, borderRadius: 6, background: mine.on_break ? "#C8861C" : mine.in_now ? "#3E8E6A" : "#B9C1C6" }} />
        <div className="grow">
          <div className="b" style={{ fontSize: 17 }}>{mine.on_break ? "On a break" : mine.in_now ? "You're clocked in" : mine.last ? "You're clocked out" : "Not clocked in today"}</div>
          <div className="small muted">{mine.last ? `${KIND[mine.last.kind] || mine.last.kind} at ${fmtTime(mine.last.at)} · ${mine.last.outlet}` : "Scan the front-desk QR or show your code to start your day."}</div>
          {mine.today_summary?.late_min > 0 && <div className="small" style={{ color: "#A4452C" }}>Late {fmtMins(mine.today_summary.late_min)} (shift {mine.today_summary.planned}){mine.today_summary.late_excused ? " — excused" : ""}</div>}
        </div>
      </div>}
      <Link to="/staff/team" className="card row" style={{ textDecoration: "none", color: "inherit" }}><Users size={18} color="#8D571F" />
        <span className="grow"><b>Who's in now</b><span className="small muted"> · see who has clocked in or out today</span></span><ChevronRight size={18} /></Link>
      {mine?.today?.length > 0 && <div className="card col" style={{ gap: 4 }}>
        <b className="small">Today</b>
        {mine.today.map((e: any, i: number) => <div key={i} className="row small"><span style={{ width: 52 }} className="b">{fmtTime(e.at)}</span>
          <span className="grow">{KIND[e.kind] || e.kind}{e.result === "BLOCKED" ? " — not recorded" : ""}</span><span className="muted">{e.outlet}</span></div>)}
      </div>}
      <div className="tabs"><button className={mode === "scan" ? "on" : ""} onClick={() => setMode("scan")}>Scan front-desk QR</button>
        <button className={mode === "code" ? "on" : ""} onClick={() => setMode("code")}>Show my code</button></div>
      {mode === "code" ? <MyClockCode /> : <>
        {result && <div className="card col" style={{ background: result.result === "ACCEPTED" ? "#E3F2EA" : "#F8E1DF" }}>
          <div className="row b" style={{ color: result.result === "ACCEPTED" ? "#1F5E43" : "#8E2C25", fontSize: 18 }}>
            {result.result === "ACCEPTED" ? <CheckCircle2 /> : <XCircle />}
            {result.result === "ACCEPTED" ? `${KIND[result.kind] || "Done"} · ${fmtTime(result.at)}${result.outlet ? ` · ${result.outlet}` : ""}` : "Not recorded — your manager has been told"}</div>
          {result.result !== "ACCEPTED" && Object.entries(result.checks || {}).filter(([, v]: any) => !v.ok).map(([k, v]: any) =>
            <div key={k} className="small">✗ <b style={{ textTransform: "capitalize" }}>{k}</b>: {v.detail}</div>)}
        </div>}
        <div className="card col" style={{ gap: 12 }}>
          <div className="row small">{pos ? <span>📍 Location ready (±{Math.round(pos.coords.accuracy)} m)</span> : <span className="muted">📍 Getting your location…</span>}</div>
          {!qr ? (scanning ? <><QrScanner onCode={(t) => { setScanning(false); if (needSelfie && !selfie) setQr(t); else submit("AUTO", t); }} />
              <button className="btn" onClick={() => setScanning(false)}>Cancel</button></>
            : <button className="btn p" style={{ justifyContent: "center", padding: 16, fontSize: 16 }} disabled={busy} onClick={() => { setResult(null); setScanning(true); }}>
                <QrCode size={20} /> {busy ? "Recording…" : `Scan the front-desk QR to ${next === "OUT" ? "clock out" : next === "BREAK_END" ? "end your break" : "clock in"}`}</button>)
            : <div className="row"><CheckCircle2 size={18} color="#3E8E6A" /><span className="grow">Outlet QR scanned</span><button className="btn sm ghost" onClick={() => setQr("")}>Rescan</button></div>}
          {needSelfie && <label className="btn" style={{ justifyContent: "center", padding: 14, cursor: "pointer" }}><Camera size={18} />{selfie ? "Selfie taken ✓ (tap to retake)" : "Take a selfie first"}
            <input type="file" accept="image/*" capture="user" style={{ display: "none" }} onChange={(e) => setSelfie(e.target.files?.[0] || null)} /></label>}
          <ErrorText error={err} />
          {qr && <button className="btn p" style={{ justifyContent: "center", padding: 16, fontSize: 17 }} disabled={(needSelfie && !selfie) || busy} onClick={() => submit()}>
            {busy ? "Recording…" : next === "OUT" ? "Clock out" : next === "BREAK_END" ? "End break" : "Clock in"}</button>}
          <span className="small muted">Scanning records it straight away. The first scan of the day clocks you in, the next clocks you out — scanned out by mistake? Scan again to clock back in.</span>
        </div>
      </>}
      {mine?.history?.length > 0 && <div className="card flush">
        <div className="card-head"><h3>My last 14 days</h3></div>
        <table className="t"><thead><tr><th>Day</th><th>In</th><th>Out</th><th className="num">Hours</th><th /></tr></thead><tbody>
          {mine.history.map((h: any) => <tr key={h.date}>
            <td className="small b">{new Date(h.date + "T00:00:00").toLocaleDateString(LOC, { weekday: "short", day: "numeric", month: "short" })}</td>
            <td>{h.first_in || "—"}</td><td>{h.last_out || (h.first_in ? (h.date < new Date().toLocaleDateString("en-CA") ? <span className="small" style={{ color: "#A4452C" }}>no clock-out</span> : <span className="small muted">still in</span>) : "—")}</td>
            <td className="num">{h.hours ?? ""}</td>
            <td className="small">{h.leave ? <span className="badge s-blue">{h.leave}</span> : h.flags.length ? h.flags.map((f: string) => <div key={f} style={{ color: f.includes("excused") ? "#6B747A" : "#A4452C" }}>{f.startsWith("Late") ? f.replace("Late", `Late ${fmtMins(h.late_min)}`) : f.replace("Left early", `Left ${fmtMins(h.early_min)} early`)}</div>) : h.first_in ? <span style={{ color: "#3E8E6A" }}>On time</span> : h.rostered ? <span style={{ color: "#A4452C" }}>Absent</span> : ""}
              {h.remark && <div className="muted">“{h.remark.text}”</div>}</td></tr>)}
        </tbody></table></div>}
    </div>
  );
}
