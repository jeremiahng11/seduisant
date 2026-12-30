import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { CalendarDays, Camera, CheckCircle2, Clock as ClockIcon, LayoutGrid, LogOut, Plane, QrCode, Receipt, XCircle } from "lucide-react";
import { api, fmtTime } from "../api";
import { useAuth } from "../auth";
import { ErrorText } from "../components/ui";
import { QrScanner } from "../components/QrScanner";
import { MyClockCode } from "./Mine";

/* Staff app (/staff): a phone-first home for staff — clock in / out, my day, leave, payslips. Installable on its own. */
export function StaffShell() {
  const { me, logout } = useAuth() as any;
  const tabs: [string, any, string][] = [["/staff", ClockIcon, "Clock"], ["/staff/day", CalendarDays, "My day"], ["/staff/leave", Plane, "Leave"],
    ["/staff/payslips", Receipt, "Payslips"], ["/", LayoutGrid, "Console"]];
  return (
    <div style={{ minHeight: "100vh", background: "var(--cream, #FAF7F4)", paddingBottom: 76 }}>
      <div className="row" style={{ background: "#2B3238", color: "#fff", padding: "12px 16px", position: "sticky", top: 0, zIndex: 5 }}>
        <img src="/logo-white.png" alt="Séduisant" style={{ height: 26 }} />
        <span className="grow small" style={{ textAlign: "right", color: "#D8B48A" }}>{me?.name}{me?.outlet_name ? ` · ${me.outlet_name}` : ""}</span>
        <button style={{ color: "#fff", background: "transparent", border: "1px solid rgba(255,255,255,.3)", borderRadius: 8, padding: "6px 8px", marginLeft: 10, cursor: "pointer" }} aria-label="Sign out" onClick={() => { logout?.(); location.href = "/staff/login"; }}><LogOut size={16} /></button>
      </div>
      <div style={{ maxWidth: 640, margin: "0 auto", padding: 14 }}><Outlet /></div>
      <nav style={{ position: "fixed", bottom: 0, left: 0, right: 0, background: "#fff", borderTop: "1px solid #E6DCD5", display: "flex", zIndex: 6 }}>
        {tabs.map(([to, Icon, label]) => (
          <NavLink key={to} to={to} end={to === "/staff"} style={({ isActive }) => ({ flex: 1, textAlign: "center", padding: "8px 0 10px", fontSize: 11,
            color: isActive && to !== "/" ? "#8D571F" : "#6B747A", textDecoration: "none", fontWeight: isActive && to !== "/" ? 700 : 500 })}>
            <Icon size={20} /><div>{label}</div></NavLink>))}
      </nav>
    </div>
  );
}

const KIND: Record<string, string> = { IN: "Clocked in", OUT: "Clocked out", BREAK_START: "Break started", BREAK_END: "Back from break" };

/* Clock in / out: scan the front-desk QR yourself (location, Wi-Fi, registered phone, selfie), or show your code. */
export function StaffClock() {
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
  const submit = async (kind = "AUTO") => {
    setErr(null); setResult(null); setBusy(true);
    const f = new FormData();
    f.append("kind", kind); f.append("qr", qr);
    if (pos) { f.append("lat", String(pos.coords.latitude)); f.append("lng", String(pos.coords.longitude)); f.append("accuracy", String(pos.coords.accuracy)); }
    if (selfie) f.append("selfie", selfie);
    try { setResult(await api("/attendance/clock", { form: f })); setQr(""); setSelfie(null); }
    catch (e: any) { if (e.data?.checks) setResult(e.data); else setErr(e); } finally { setBusy(false); }
  };
  return (
    <div className="col" style={{ gap: 12 }}>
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
          {!qr ? (scanning ? <><QrScanner onCode={(t) => { setQr(t); setScanning(false); }} />
              <button className="btn" onClick={() => setScanning(false)}>Cancel</button></>
            : <button className="btn p" style={{ justifyContent: "center", padding: 16, fontSize: 16 }} onClick={() => { setResult(null); setScanning(true); }}><QrCode size={20} /> Scan the front-desk QR</button>)
            : <div className="row"><CheckCircle2 size={18} color="#3E8E6A" /><span className="grow">Outlet QR scanned</span><button className="btn sm ghost" onClick={() => setQr("")}>Rescan</button></div>}
          <label className="btn" style={{ justifyContent: "center", padding: 14, cursor: "pointer" }}><Camera size={18} />{selfie ? "Selfie taken ✓ (tap to retake)" : "Take a selfie"}
            <input type="file" accept="image/*" capture="user" style={{ display: "none" }} onChange={(e) => setSelfie(e.target.files?.[0] || null)} /></label>
          <ErrorText error={err} />
          <button className="btn p" style={{ justifyContent: "center", padding: 16, fontSize: 17 }} disabled={!qr || !selfie || busy} onClick={() => submit()}>
            {busy ? "Recording…" : "Clock in / out"}</button>
          <span className="small muted">The first clock of the day clocks you in, the next clocks you out. Clocked out by mistake? Do it again to clock back in.
            Works inside the outlet, on the outlet Wi-Fi, with your registered phone.</span>
        </div>
      </>}
    </div>
  );
}
