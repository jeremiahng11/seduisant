import { ComingUp } from "./Extra";
import { useEffect, useRef, useState } from "react";
import QRCode from "qrcode";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Camera, CheckCircle2, MapPin, QrCode, XCircle } from "lucide-react";
import { api, download, fmtDate, fmtDateTime, fmtTime, isoDate, list, rm } from "../api";
import { useAuth } from "../auth";
import { Avatar, Badge, ErrorText, Field, Kpi, matches, Page, SearchBox, Status } from "../components/ui";
import { ClaimTable } from "./People";

/* ---------------- My sales and service points (this month, live) ---------------- */
function MyPerformance({ c }: { c: any }) {
  if (!c) return null;
  const pct = c.achievement != null ? Number(c.achievement) : null;
  const hit = !!c.target_achieved;
  const tone = hit ? "#2F7D4F" : "#C8861C";
  const row = (label: string, value: any, b = false) => <div className="row" style={{ justifyContent: "space-between", padding: "3px 0" }}><span className="muted">{label}</span><span className={b ? "b" : ""}>{value}</span></div>;
  return (
    <div className="grid g2" style={{ marginBottom: 16 }}>
      <div className="card col" style={{ gap: 4 }}>
        <h3>Personal sales · this month</h3>
        {row("Monthly sales target", c.target ? rm(c.target) : "Not set")}
        {row("Actual personal sales", rm(c.monthly_sales), true)}
        {row("Target achievement", pct != null ? `${pct}%` : "—", true)}
        {pct != null && <div style={{ height: 8, borderRadius: 4, background: "var(--line, #EEE6DF)", overflow: "hidden", margin: "2px 0 4px" }}>
          <div style={{ width: `${Math.min(pct, 100)}%`, height: "100%", background: tone }} /></div>}
        {c.target && <div className="small" style={{ color: tone }}>{hit ? "Target achieved — full rates" : `${rm(c.to_target)} more to reach your target`}</div>}
        <div style={{ borderTop: "1px solid var(--line, #EEE6DF)", margin: "6px 0 2px" }} />
        {c.plan && c.commission_a != null ? <>
          {row("Commission · Rate A (basic)", rm(c.commission_a))}
          {Number(c.commission_b) > 0 && row("Extra sales bonus · Rate B", rm(c.commission_b))}
          {Number(c.independent_commission) > 0 && row("Own-rate items", rm(c.independent_commission))}
        </> : null}
        {row("Commission (live)", rm(c.commission), true)}
        <div className="small muted">Sales are customer payments received this month.</div>
      </div>
      <div className="card col" style={{ gap: 4 }}>
        <h3>Service points (SP) · this month</h3>
        {row("SP earned (confirmed treatments)", Number(c.normal_service_points).toFixed(2))}
        {row("Rate applied", `${Number(c.sp_rate)}% · ${hit ? "target achieved" : "below target"}`)}
        {row("My service points", Number(c.service_points).toFixed(2), true)}
        <div className="small muted">{hit ? "You get your full service points." : `Below your sales target you get ${Number(c.sp_rate)}% of your service points. Reach your target to get 100%.`}</div>
      </div>
    </div>
  );
}

/* ---------------- My day + beautician confirmation ---------------- */
export function MyDay() {
  const { me } = useAuth();
  const qc = useQueryClient();
  const today = isoDate(new Date());
  const { data = [] } = useQuery({ queryKey: ["my-appts", today], queryFn: () => list(`/appointments?start__date=${today}&limit=50`), refetchInterval: 20000 });
  const { data: c } = useQuery({ queryKey: ["my-comm"], queryFn: () => api(`/commission/statements/mine?year=${new Date().getFullYear()}&month=${new Date().getMonth() + 1}`) });
  const [err, setErr] = useState<any>(null);
  const confirm = async (id: number) => {
    setErr(null);
    try { await api(`/appointments/${id}/beautician-confirm`, { body: {} }); qc.invalidateQueries({ queryKey: ["my-appts"] }); } catch (e) { setErr(e); }
  };
  return (
    <Page title={`Hi ${me?.name.split(" ")[0]}, you have ${data.length} client${data.length === 1 ? "" : "s"} today`} sub={me?.outlet_name || ""}>
      <div style={{ marginBottom: 16 }}><ComingUp mine title="Your next appointments" /></div>
      <MyPerformance c={c} />
      <ErrorText error={err} />
      <div className="card flush"><div className="card-head"><h3>My appointments today</h3></div>
        <table className="t"><tbody>{data.map((a: any) => {
          const started = new Date(a.start) <= new Date();
          return (
            <tr key={a.id}><td className="b">{fmtTime(a.start)}</td><td><div className="row"><Avatar name={a.client_name} /><div><b>{a.client_name}</b><div className="small muted">{a.items.map((i: any) => i.service_name + (i.package_balance ? ` (package, ${i.sessions_left} left)` : "")).join(", ")}</div></div></div></td>
              <td><Status s={a.status} /></td>
              <td className="num">{["CHECKED_IN", "CONFIRMED"].includes(a.status) && started
                ? <button className="btn sm p" onClick={() => confirm(a.id)}><CheckCircle2 size={14} />Treatment done — confirm</button>
                : a.status === "AWAITING_CLIENT" ? <span className="small muted">Waiting for client to confirm</span> : null}</td></tr>
          );
        })}{!data.length && <tr><td className="empty">No appointments today</td></tr>}</tbody></table></div>
      <div className="note small" style={{ marginTop: 14 }}>After you confirm, the client confirms in her app. Your service points count only once both of you have confirmed.</div>
    </Page>
  );
}

/* ---------------- Clock in / out ---------------- */
/* Her own clock-in code: the outlet manager scans it. New code every 30 seconds, each works once. */
export function MyClockCode() {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [left, setLeft] = useState(30);
  const [info, setInfo] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  useEffect(() => {
    let timer: any, stop = false;
    const load = async () => {
      try {
        const r: any = await api("/attendance/my-qr");
        if (stop) return;
        setInfo(r); setErr(null); setLeft(r.valid_for);
        if (canvas.current) QRCode.toCanvas(canvas.current, r.token, { width: 260, margin: 1, color: { dark: "#2B3238" } });
        timer = setTimeout(load, Math.max(5, r.valid_for - 2) * 1000);
      } catch (e) { if (!stop) { setErr(e); timer = setTimeout(load, 15000); } }
    };
    load();
    const tick = setInterval(() => setLeft((l) => Math.max(0, l - 1)), 1000);
    const vis = () => { if (document.visibilityState === "visible") { clearTimeout(timer); load(); } };
    document.addEventListener("visibilitychange", vis);
    return () => { stop = true; clearTimeout(timer); clearInterval(tick); document.removeEventListener("visibilitychange", vis); };
  }, []);
  const next: Record<string, string> = { IN: "clock you in", OUT: "clock you out", BREAK_END: "end your break" };
  return (
    <div className="card col" style={{ alignItems: "center", textAlign: "center" }}>
      <h3 style={{ margin: 0 }}>My clock-in code</h3>
      <span className="small muted">Show this to your outlet manager to scan{info?.next ? ` — it will ${next[info.next] || "record your clock"}` : ""}.</span>
      {err ? <div className="error small">{err.message || "Couldn't load your code"}</div>
        : <div style={{ background: "#fff", padding: 12, borderRadius: 16, border: "1px solid #E6DCD5" }}><canvas ref={canvas} /></div>}
      {!err && <span className="small"><b>New code in {left}s</b> · each code works once, for 30 seconds. Screenshots stop working.</span>}
    </div>
  );
}

export function Clock() {
  const video = useRef<HTMLVideoElement>(null);
  const [qr, setQr] = useState("");
  const [pos, setPos] = useState<GeolocationPosition | null>(null);
  const [selfie, setSelfie] = useState<File | null>(null);
  const [result, setResult] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const [scanning, setScanning] = useState(false);
  useEffect(() => {
    navigator.geolocation?.getCurrentPosition(setPos, (e) => setErr(new Error("Location is needed to clock in: " + e.message)), { enableHighAccuracy: true, timeout: 15000 });
  }, []);
  const scan = async () => {
    setErr(null);
    const BD = (window as any).BarcodeDetector;
    if (!BD) { setErr(new Error("This browser can't scan QR codes — paste the code shown under the QR instead.")); return; }
    const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
    setScanning(true);
    if (video.current) { video.current.srcObject = stream; await video.current.play(); }
    const det = new BD({ formats: ["qr_code"] });
    const loop = async () => {
      if (!video.current) return;
      const codes = await det.detect(video.current).catch(() => []);
      if (codes.length) { setQr(codes[0].rawValue); stream.getTracks().forEach((t) => t.stop()); setScanning(false); return; }
      requestAnimationFrame(loop);
    };
    loop();
  };
  const submit = async (kind: string) => {
    setErr(null); setResult(null);
    const f = new FormData();
    f.append("kind", kind); f.append("qr", qr);
    if (pos) { f.append("lat", String(pos.coords.latitude)); f.append("lng", String(pos.coords.longitude)); f.append("accuracy", String(pos.coords.accuracy)); }
    if (selfie) f.append("selfie", selfie);
    try { setResult(await api("/attendance/clock", { form: f })); } catch (e: any) { if (e.data?.checks) setResult(e.data); else setErr(e); }
  };
  return (
    <Page title="Clock in / out" sub="Show your code to your outlet manager to scan — or scan the front-desk QR yourself (inside the outlet, on the outlet Wi-Fi, with your registered phone).">
      <MyClockCode />
      <h3 style={{ margin: "18px 0 8px" }}>Or scan the front-desk QR yourself</h3>
      <div className="grid g2">
        <div className="card col">
          <div className="row"><MapPin size={18} color="#8D571F" />{pos ? <span>Location ready (±{Math.round(pos.coords.accuracy)} m)</span> : <span className="muted">Getting your location…</span>}</div>
          <div className="row"><QrCode size={18} color="#8D571F" />{qr ? <span>Outlet QR scanned</span> : <button className="btn sm" onClick={scan}>Scan front-desk QR</button>}</div>
          {scanning && <video ref={video} style={{ width: "100%", borderRadius: 12 }} muted playsInline />}
          {!scanning && !qr && <Field label="…or paste the code"><input className="input" value={qr} onChange={(e) => setQr(e.target.value)} /></Field>}
          <label className="row" style={{ cursor: "pointer" }}><Camera size={18} color="#8D571F" />{selfie ? "Selfie taken" : "Take a selfie"}
            <input type="file" accept="image/*" capture="user" style={{ display: "none" }} onChange={(e) => setSelfie(e.target.files?.[0] || null)} /></label>
          <ErrorText error={err} />
          <div className="row"><button className="btn p grow" style={{ justifyContent: "center" }} disabled={!qr || !selfie} onClick={() => submit("IN")}>Clock in</button>
            <button className="btn d grow" style={{ justifyContent: "center" }} disabled={!qr || !selfie} onClick={() => submit("OUT")}>Clock out</button></div>
        </div>
        {result && (
          <div className="card col">
            <h3 style={{ color: result.result === "ACCEPTED" ? "var(--green)" : "var(--red)" }}>{result.result === "ACCEPTED" ? `Done at ${fmtTime(result.at)} (server time)` : "Blocked — your manager has been told"}</h3>
            {Object.entries(result.checks || {}).map(([k, v]: any) => (
              <div key={k} className="row">{v.ok ? <CheckCircle2 size={17} color="#3E8E6A" /> : <XCircle size={17} color="#C2514A" />}<b style={{ width: 90, textTransform: "capitalize" }}>{k}</b><span className="small">{v.detail}</span></div>
            ))}
            {result.result !== "ACCEPTED" && <CorrectionForm />}
          </div>
        )}
      </div>
    </Page>
  );
}

function CorrectionForm() {
  const [f, setF] = useState({ kind: "IN", at: "", reason: "" });
  const [done, setDone] = useState(false);
  const [err, setErr] = useState<any>(null);
  const send = async () => { try { await api("/attendance-corrections", { body: { ...f, at: new Date(f.at).toISOString() } }); setDone(true); } catch (e) { setErr(e); } };
  if (done) return <div className="note small">Correction sent to your manager.</div>;
  return (
    <div className="col"><b className="small">Ask your manager for a correction</b>
      <div className="row"><select className="input" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option>IN</option><option>OUT</option></select>
        <input type="datetime-local" className="input" value={f.at} onChange={(e) => setF({ ...f, at: e.target.value })} /></div>
      <input className="input" placeholder="Reason" value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} />
      <ErrorText error={err} /><button className="btn" disabled={!f.at || !f.reason} onClick={send}>Send</button></div>
  );
}

/* ---------------- My clients ---------------- */
export function MyClients() {
  const [rel, setRel] = useState("");
  const [find, setFind] = useState("");
  const { data = [] } = useQuery({ queryKey: ["my-clients", rel], queryFn: () => list(`/clients?limit=300${rel ? `&relationship=${rel}` : ""}`) });
  return (
    <Page title="My clients" sub="Clients assigned to you, and clients you have served on behalf of others or as a stand-in.">
      <div className="tabs" style={{ marginBottom: 14 }}>
        {[["", "All"], ["assigned", "Assigned to me"], ["serviced", "Serviced on behalf / stand-in"]].map(([k, l]) => <button key={k} className={rel === k ? "on" : ""} onClick={() => setRel(k)}>{l}</button>)}
      </div>
      <div style={{ marginBottom: 12 }}><SearchBox value={find} onChange={setFind} placeholder="Search name, code, mobile" width={280} /></div>
      <div className="card flush"><table className="t"><tbody>{data.filter((c: any) => matches({ n: c.name, c: c.code, p: c.phone, l: c.legacy_code }, find)).map((c: any) => (
        <tr key={c.id}><td><div className="row"><Avatar name={c.name} /><div><b>{c.name}</b><div className="small muted">{c.code}</div></div></div></td>
          <td><Badge tone={c.relationship === "serviced" ? "plum" : "bronze"}>{c.relationship === "assigned" ? "Assigned to me" : c.relationship === "serviced" ? "Serviced by me" : "Not yet mine"}</Badge></td><td className="small muted">{c.phone}</td><td><Badge>{c.tier}</Badge></td></tr>
      ))}{!data.length && <tr><td className="empty">No clients yet</td></tr>}</tbody></table></div>
    </Page>
  );
}

/* ---------------- My commission ---------------- */
export function MyCommission() {
  const [y, setY] = useState(new Date().getFullYear());
  const [m, setM] = useState(new Date().getMonth() + 1);
  const { data: c } = useQuery({ queryKey: ["my-comm", y, m], queryFn: () => api(`/commission/statements/mine?year=${y}&month=${m}`) });
  return (
    <Page title="My commission" sub="Your own figures only. Final amounts are approved by HQ at month end."
      actions={<><Field label="Month"><select className="input" value={m} onChange={(e) => setM(Number(e.target.value))}>{Array.from({ length: 12 }, (_, i) => <option key={i} value={i + 1}>{i + 1}</option>)}</select></Field>
        <Field label="Year"><input className="input" style={{ width: 90 }} value={y} onChange={(e) => setY(Number(e.target.value))} /></Field></>}>
      {c && <>
        <div className="grid g4">
          <Kpi label="Monthly sales" value={rm(c.monthly_sales)} hint={c.target ? `Target ${rm(c.target)}` : "No target set"} />
          <Kpi label="Rate applied" value={c.target_achieved ? "100%" : "50%"} hint={c.target_achieved ? "Target achieved" : "Target not achieved"} tone={c.target_achieved ? undefined : "#C8861C"} />
          <Kpi label="Calendar days counted" value={`${c.actual_days} / ${c.total_days}`} hint={Number(c.prorate_days) ? `${c.prorate_days} UL/MC day(s)` : "No UL/MC"} />
          <Kpi label="Commission" value={rm(c.commission)} hint={`Service points ${c.service_points}`} />
        </div>
        <div className="note" style={{ marginTop: 16 }}><div><b>How we got here</b><br />{c.breakdown?.formula} = <b>{rm(c.commission)}</b></div></div>
        {Number(c.tl_override) > 0 && <div className="note" style={{ marginTop: 10 }}>Team leader overriding: <b>{rm(c.tl_override)}</b></div>}
      </>}
    </Page>
  );
}

/* ---------------- Extra hours & time-off credit ---------------- */
export function ExtraHours() {
  const qc = useQueryClient();
  const { data: bal } = useQuery({ queryKey: ["eh-bal"], queryFn: () => api("/extra-hours/balance") });
  const { data: mine = [] } = useQuery({ queryKey: ["eh-mine"], queryFn: () => list("/extra-hours?mine=1&limit=100") });
  const { data: appts = [] } = useQuery({ queryKey: ["eh-appts"], queryFn: () => api("/extra-hours/eligible_appointments") });
  const { data: uses = [] } = useQuery({ queryKey: ["to-mine"], queryFn: () => list("/time-off?mine=1&limit=50") });
  const [appt, setAppt] = useState("");
  const [note, setNote] = useState("");
  const [use, setUse] = useState({ kind: "EARLY_DEPARTURE", date: isoDate(new Date()), hours: "0.5", note: "" });
  const [err, setErr] = useState<any>(null);
  const claim = async () => { setErr(null); try { await api("/extra-hours", { body: { appointment: Number(appt), note } }); setAppt(""); qc.invalidateQueries(); } catch (e) { setErr(e); } };
  const useCredit = async () => { setErr(null); try { await api("/time-off", { body: use }); qc.invalidateQueries(); } catch (e) { setErr(e); } };
  return (
    <Page title="Extra hours & time-off credit" sub="30 minutes or more beyond your shift, linked to a real appointment and your clock records, approved by your manager.">
      <div className="grid g3" style={{ marginBottom: 16 }}>
        <Kpi label="Credit balance" value={`${bal?.balance ?? 0} h`} />
        <Kpi label="Claims pending" value={mine.filter((c: any) => ["PENDING", "NEEDS_VERIFICATION"].includes(c.status)).length} />
        <Kpi label="Used this year" value={`${(bal?.history || []).filter((h: any) => h.kind === "USED").reduce((s: number, h: any) => s - Number(h.hours), 0)} h`} />
      </div>
      <ErrorText error={err} />
      <div className="grid g2">
        <div className="card col"><h3>Claim extra hours</h3>
          <Field label="Appointment (required)"><select className="input" value={appt} onChange={(e) => setAppt(e.target.value)}>
            <option value="">Choose one of your appointments…</option>{appts.map((a: any) => <option key={a.id} value={a.id}>{fmtDateTime(a.start)}–{fmtTime(a.end)} · {a.client} · {a.code}</option>)}</select></Field>
          <Field label="Note"><input className="input" value={note} onChange={(e) => setNote(e.target.value)} /></Field>
          <button className="btn p" disabled={!appt} onClick={claim}>Submit claim</button>
          <div className="small muted">The system checks the appointment, your scheduled hours and your actual clock-in/out. Under 30 minutes isn't credited.</div>
        </div>
        <div className="card col"><h3>Use credit</h3>
          <div className="row"><select className="input" value={use.kind} onChange={(e) => setUse({ ...use, kind: e.target.value })}><option value="EARLY_DEPARTURE">Early departure</option><option value="LATE_ARRIVAL">Late arrival</option><option value="PARTIAL_OFF">Partial time off</option></select>
            <input type="date" className="input" value={use.date} onChange={(e) => setUse({ ...use, date: e.target.value })} />
            <input className="input" style={{ width: 80 }} value={use.hours} onChange={(e) => setUse({ ...use, hours: e.target.value })} /></div>
          <button className="btn" onClick={useCredit}>Request (manager approves)</button>
          {uses.map((u: any) => <div key={u.id} className="small">{u.date} · {u.kind.replace("_", " ").toLowerCase()} · {u.hours} h · <Badge>{u.status.toLowerCase()}</Badge></div>)}
        </div>
      </div>
      <h3 style={{ margin: "18px 0 10px", fontFamily: "Inter" }}>My claims</h3>
      <ClaimTable rows={mine} />
    </Page>
  );
}

/* ---------------- My leave ---------------- */
export function MyLeave() {
  const qc = useQueryClient();
  const { data: bal = [] } = useQuery({ queryKey: ["leave-bal"], queryFn: () => api("/leave/balances") });
  const { data: types = [] } = useQuery({ queryKey: ["leave-types"], queryFn: () => list("/leave-types") });
  const { data: mine = [] } = useQuery({ queryKey: ["leave-mine"], queryFn: () => list("/leave?mine=1&limit=50") });
  const [f, setF] = useState<any>({ leave_type: "", starts: isoDate(new Date()), ends: isoDate(new Date()), half: "", reason: "" });
  const [doc, setDoc] = useState<File | null>(null);
  const [err, setErr] = useState<any>(null);
  const apply = async () => {
    setErr(null);
    const fd = new FormData();
    Object.entries(f).forEach(([k, v]) => fd.append(k, String(v)));
    if (doc) fd.append("document", doc);
    try { await api("/leave", { form: fd }); qc.invalidateQueries({ queryKey: ["leave-mine"] }); } catch (e) { setErr(e); }
  };
  const t = types.find((x: any) => String(x.id) === String(f.leave_type));
  const notice = Number(t?.notice_days || 0);
  const earliest = notice ? isoDate(new Date(Date.now() + notice * 86400000)) : "";
  const tooSoon = !!earliest && f.starts < earliest;
  return (
    <Page title="My leave" sub="Entitlements are set by HR. Approved leave updates the roster automatically.">
      <div className="grid g4" style={{ marginBottom: 16 }}>{bal.filter((b: any) => b.entitled === null ? Number(b.taken) > 0 : Number(b.entitled) > 0).map((b: any) => b.entitled === null
        ? <Kpi key={b.code} label={b.type} value={`${Number(b.taken)}`} hint="days taken this year" />
        : <Kpi key={b.code} label={b.type} value={`${Number(b.balance)}`} hint={`of ${Number(b.entitled)} days left`} />)}</div>
      <div className="grid g2">
        <div className="card col"><h3>Apply</h3>
          <Field label="Leave type"><select className="input" value={f.leave_type} onChange={(e) => setF({ ...f, leave_type: e.target.value })}><option value="">Choose…</option>{types.map((x: any) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
          {notice > 0 && <div className={`small ${tooSoon ? "error" : "muted"}`}>{t.name} must be applied for at least {notice % 7 === 0 && notice >= 14 ? `${notice / 7} weeks` : `${notice} days`} ahead: the earliest start is {fmtDate(earliest)}.{tooSoon && <> For sudden illness choose MC; for an emergency, Emergency leave.</>}</div>}
          <div className="row"><Field label="From"><input type="date" className="input" min={earliest || undefined} value={f.starts} onChange={(e) => setF({ ...f, starts: e.target.value, ends: e.target.value > f.ends ? e.target.value : f.ends })} /></Field>
            <Field label="To"><input type="date" className="input" value={f.ends} onChange={(e) => setF({ ...f, ends: e.target.value })} /></Field></div>
          <Field label="Day"><div className="tabs">{[["", "Full day"], ["AM", "Morning (AM)"], ["PM", "Afternoon (PM)"]].map(([k, l]) => (
            <button key={k} type="button" className={f.half === k ? "on" : ""} disabled={k !== "" && f.starts !== f.ends} onClick={() => setF({ ...f, half: k })}>{l}</button>))}</div></Field>
          {t?.needs_document && <Field label="Medical certificate / document"><input type="file" accept="image/*,application/pdf" capture="environment" onChange={(e) => setDoc(e.target.files?.[0] || null)} /></Field>}
          <Field label="Reason"><input className="input" value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
          <ErrorText error={err} /><button className="btn p" disabled={!f.leave_type || tooSoon} onClick={apply}>Submit to my manager</button>
        </div>
        <div className="card flush"><div className="card-head"><h3>My applications</h3></div>
          <table className="t"><tbody>{mine.map((l: any) => <tr key={l.id}><td className="b">{l.type_name}</td><td className="small">{l.starts} → {l.ends}</td><td>{l.days}d</td><td><Badge tone={l.status === "APPROVED" ? "green" : l.status === "PENDING" ? "amber" : "red"}>{l.status.toLowerCase()}</Badge></td></tr>)}</tbody></table></div>
      </div>
    </Page>
  );
}

/* ---------------- My payslips ---------------- */
export function MyPayslips() {
  const { data = [] } = useQuery({ queryKey: ["payslips"], queryFn: () => list("/payroll/payslips?mine=1") });
  return (
    <Page title="My payslips" sub="Published by HQ every month. Private to you.">
      <div className="card flush"><table className="t"><tbody>
        {data.map((p: any) => <tr key={p.id}><td className="b">{p.month}/{p.year}</td><td className="num">Gross {rm(p.gross)}</td>
          <td className="num small">EPF {rm(p.statutory?.epf_employee)} · SOCSO {rm(Number(p.statutory?.socso_employee || 0) + Number(p.statutory?.skbbk_employee || 0))} · EIS {rm(p.statutory?.eis_employee)} · PCB {rm(p.statutory?.pcb)}</td>
          <td className="num">Deductions {rm(p.deductions)}</td><td className="num b">Net {rm(p.net)}</td>
          <td className="small">{p.paid_on ? <span style={{ color: "#3B7A57" }}>Paid {p.paid_on}</span> : <span className="muted">Not paid yet</span>}</td>
          <td><button className="btn sm" onClick={() => download(`/payroll/payslips/${p.id}/pdf`, `Payslip_${p.year}-${p.month}.pdf`)}>PDF</button></td></tr>)}
        {!data.length && <tr><td className="empty">No payslips published yet</td></tr>}
      </tbody></table></div>
    </Page>
  );
}
