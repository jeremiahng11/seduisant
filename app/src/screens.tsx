import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Bell, BellOff, Check, Fingerprint, Share, Trash2, ChevronLeft, Clock, Download, FileText, Gift, Info, MapPin, Repeat, ShieldCheck, Sparkles, Store } from "lucide-react";
import { api, download, fmtDate, fmtTime, initials, isoDate, list, PAYMENTS, rm, LOC } from "./api";
import { useMe } from "./main";
import { disablePush, enablePush, pushState, type PushState } from "./push";
import { addPasskey, passkeySupported, platformAuthenticator, signInWithPasskey } from "./passkey";
import { LangToggle, syncLang } from "./i18n";

/* Online payment: the gateway (Stripe) answers with a page to send the client to; the demo gateway pays at once. */
async function startPayment(path: string, body: any = {}) {
  const r: any = await api(path, { body: { method: "FPX", ...body } });
  if (r && r.redirect_url) { window.location.href = r.redirect_url; return { redirected: true }; }
  return r;
}

/* Back from Stripe: apply the payment straight away (the webhook does it too) and tidy the address bar. */
function useStripeReturn(onDone: (r: any) => void) {
  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    const sid = q.get("session_id");
    if (q.get("cancelled")) { onDone({ status: "CANCELLED" }); window.history.replaceState(null, "", window.location.pathname); return; }
    if (!sid) return;
    window.history.replaceState(null, "", window.location.pathname + "?done=1");
    api("/payments/stripe/return", { body: { session_id: sid } }).then(onDone).catch(() => onDone({ status: "CHECKING" }));
  }, []); // eslint-disable-line
}

const Back = ({ title }: { title: string }) => {
  const nav = useNavigate();
  return <div className="top"><button className="back" onClick={() => nav(-1)} aria-label="Back"><ChevronLeft size={20} /></button><div className="h2">{title}</div></div>;
};
const Err = ({ e }: { e: any }) => (e ? <div className="err">{e.message}</div> : null);
const STATUS: Record<string, [string, string]> = {
  AWAITING_PAYMENT: ["Payment needed", "a"], CONFIRMED: ["Confirmed", "g"], CHECKED_IN: ["Checked in", "g"],
  AWAITING_CLIENT: ["Please confirm", "p"], COMPLETED: ["Completed", "n"], FLAGGED: ["Under review", "r"],
  CANCELLED: ["Cancelled", "r"], RELEASED: ["Released", "n"],
};
const Badge = ({ s }: { s: string }) => <span className={`badge ${STATUS[s]?.[1] || "n"}`}>{STATUS[s]?.[0] || s}</span>;

/* ---------------- Login ---------------- */
export function Login() {
  const { setMe } = useMe();
  const [step, setStep] = useState<"intro" | "signin" | "join">("intro");
  const [phone, setPhone] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const pkOn = (() => { try { return localStorage.getItem("pk") === "1"; } catch { return false; } })();
  const bio = async () => {
    setErr(null); setBusy(true);
    try {
      const r = await signInWithPasskey();
      try { localStorage.setItem("pk", "1"); } catch { /* ignore */ }
      localStorage.setItem("access", r.access); localStorage.setItem("refresh", r.refresh); setMe(r.user); syncLang(r.user);
    } catch (e: any) { if (e?.name !== "NotAllowedError") { setErr(e); setStep("signin"); } } finally { setBusy(false); }
  };
  if (step === "intro") return (
    <div className="app"><div className="hero">
      <div style={{ display: "flex", alignItems: "flex-start" }}><img src="/logo-white.png" alt="Séduisant" style={{ height: 60 }} /><span style={{ flex: 1 }} /><LangToggle dark /></div>
      <div style={{ marginTop: "auto" }}>
        <div className="h1" style={{ fontSize: 34, fontWeight: 500 }}>Beauty that fits your schedule.</div>
        <p style={{ marginTop: 12, color: "#EAD9C4", lineHeight: 1.55 }}>Book facials, body and wellness treatments at any Séduisant outlet. Pay securely and you're confirmed.</p>
        {pkOn && passkeySupported() && <button className="cta" style={{ marginTop: 24, background: "#fff", color: "#2B3238" }} disabled={busy} onClick={bio}><Fingerprint size={20} />Sign in with Face ID / fingerprint</button>}
        <button className={pkOn && passkeySupported() ? "cta2" : "cta"} style={pkOn && passkeySupported() ? { marginTop: 10, color: "#fff", borderColor: "#fff", background: "transparent" } : { marginTop: 24, background: "#fff", color: "#2B3238" }} onClick={() => setStep("signin")}>Sign in with password <ArrowRight size={18} /></button>
        <button className="cta2" style={{ marginTop: 10, color: "#fff", borderColor: "#fff", background: "transparent" }} onClick={() => setStep("join")}>I'm new, join as a member</button>
      </div>
    </div></div>
  );
  const go = async () => {
    setErr(null); setBusy(true);
    try {
      const r = step === "signin"
        ? await api("/auth/member/login", { body: { phone, password } })
        : await api("/auth/member/register", { body: { phone, name, password } });
      localStorage.setItem("access", r.access); localStorage.setItem("refresh", r.refresh); setMe(r.user); syncLang(r.user);
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const join = step === "join";
  return (
    <div className="app"><div className="screen col">
      <div className="h1" style={{ marginTop: 20 }}>{join ? "Join as a member" : "Welcome back"}</div>
      <p className="muted">{join ? "Use your mobile number; it's your username." : "Sign in with your mobile number and password."}</p>
      {join && <input className="input" placeholder="Your name" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />}
      <input className="input" placeholder="Mobile number, e.g. 012-345 6789" value={phone} onChange={(e) => setPhone(e.target.value)} inputMode="tel" autoComplete="username" />
      <div className="row" style={{ gap: 8 }}>
        <input className="input grow" type={show ? "text" : "password"} placeholder={join ? "Choose a password (8+ characters)" : "Password"} value={password}
          onChange={(e) => setPassword(e.target.value)} autoComplete={join ? "new-password" : "current-password"} onKeyDown={(e) => e.key === "Enter" && go()} />
        <button className="pill" onClick={() => setShow(!show)}>{show ? "Hide" : "Show"}</button>
      </div>
      <Err e={err} />
      <button className="cta" onClick={go} disabled={busy || !phone || !password || (join && !name)}>{busy ? "Please wait…" : join ? "Create account" : "Sign in"}</button>
      {!join && passkeySupported() && <button className="cta2" disabled={busy} onClick={bio}><Fingerprint size={18} style={{ verticalAlign: "middle" }} /> Use Face ID / fingerprint</button>}
      {!join && <p className="small muted" style={{ textAlign: "center" }}>Existing client without a password, or forgot it? Ask the front desk at your next visit and they'll set one up for you.</p>}
      <button className="pill" style={{ alignSelf: "center" }} onClick={() => { setErr(null); setStep(join ? "signin" : "join"); }}>{join ? "Already a member? Sign in" : "New here? Join as a member"}</button>
      <p className="small muted" style={{ textAlign: "center" }}>By continuing you agree to how we use your data in our <a href="/privacy">Privacy Notice</a> (PDPA).</p>
    </div></div>
  );
}

/* ---------------- Change password (first sign-in with a temporary password, or from Me) ---------------- */
export function ChangePassword({ forced = false, onDone }: { forced?: boolean; onDone?: () => void }) {
  const { setMe } = useMe();
  const [oldPw, setOldPw] = useState("");
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [err, setErr] = useState<any>(null);
  const [ok, setOk] = useState(false);
  const save = async () => {
    setErr(null);
    if (pw !== pw2) { setErr(new Error("The two passwords don't match.")); return; }
    try { const u = await api("/auth/password", { body: { old_password: oldPw, new_password: pw } }); setMe(u); setOk(true); onDone?.(); }
    catch (e) { setErr(e); }
  };
  const body = (
    <div className="col">
      <div className="h1" style={{ marginTop: forced ? 20 : 0 }}>{forced ? "Choose your own password" : "Change password"}</div>
      {forced && <p className="muted">You signed in with a temporary password from the front desk. Pick a new one only you know.</p>}
      {!forced && <input className="input" type="password" placeholder="Current password" value={oldPw} onChange={(e) => setOldPw(e.target.value)} autoComplete="current-password" />}
      <input className="input" type="password" placeholder="New password (8+ characters)" value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="new-password" />
      <input className="input" type="password" placeholder="New password again" value={pw2} onChange={(e) => setPw2(e.target.value)} autoComplete="new-password" />
      <Err e={err} />
      {ok && !forced && <div className="note">Password changed.</div>}
      <button className="cta" onClick={save} disabled={!pw || !pw2 || (!forced && !oldPw)}>Save password</button>
    </div>
  );
  return forced ? <div className="app"><div className="screen">{body}</div></div> : body;
}

/* ---------------- Home ---------------- */
export function Home() {
  const { me } = useMe();
  const { data: appts = [] } = useQuery({ queryKey: ["my-appts"], queryFn: () => list("/appointments?limit=50"), refetchInterval: 30000 });
  const { data: prof } = useQuery({ queryKey: ["my-profile"], queryFn: () => api("/me/client") });
  const toPay = appts.filter((a: any) => a.status === "AWAITING_PAYMENT");
  const { data: invs = [] } = useQuery({ queryKey: ["my-invoices"], queryFn: () => list("/invoices?status=UNPAID&limit=20"), refetchInterval: 60000 });
  const toConfirm = appts.filter((a: any) => a.status === "AWAITING_CLIENT");
  const upcoming = appts.filter((a: any) => ["CONFIRMED", "CHECKED_IN"].includes(a.status)).sort((a: any, b: any) => a.start.localeCompare(b.start));
  const unpaidAppts = appts.filter((a: any) => !a.paid_at && Number(a.amount_due) > 0 && ["CONFIRMED", "CHECKED_IN", "AWAITING_PAYMENT"].includes(a.status));
  const owed = invs.reduce((s: number, i: any) => s + Number(i.balance ?? i.total), 0) + unpaidAppts.reduce((s: number, a: any) => s + Number(a.amount_due), 0) + Number(prof?.outstanding || 0);
  const [push, setPush] = useState<PushState | null>(null);
  const [nudgeOff, setNudgeOff] = useState(() => { try { return localStorage.getItem("push-nudge") === "no"; } catch { return false; } });
  useEffect(() => { pushState().then(setPush); }, []);
  return (
    <div className="col">
      <div className="row"><div className="grow"><div className="muted small">Hello</div><div className="h2">{me?.name}</div></div><Link to="/me" className="av" style={{ textDecoration: "none" }}>{initials(me?.name)}</Link></div>
      {!nudgeOff && (push === "off" || push === "ios-install") && <div className="card row" style={{ gap: 10 }}>
        <Bell color="#8D571F" /><div className="grow small"><b>Get booking and payment alerts</b><div className="muted">
          {push === "ios-install" ? "On iPhone, add Séduisant to your Home Screen first (Share → Add to Home Screen), then open it from there." : "We'll tell you when a booking is confirmed or an invoice is ready."}</div></div>
        {push === "off" ? <button className="pill on" onClick={async () => setPush(await enablePush().catch(() => "off" as PushState))}>Turn on</button>
          : <button className="pill" onClick={() => { setNudgeOff(true); try { localStorage.setItem("push-nudge", "no"); } catch { /* */ } }}>Later</button>}
      </div>}
      {toConfirm.map((a: any) => (
        <Link key={a.id} to={`/confirm/${a.id}`} className="card" style={{ textDecoration: "none", color: "inherit", border: "2px solid #C9B6E3" }}>
          <div className="row"><ShieldCheck color="#7A5C9E" /><div className="grow"><b>Please confirm your treatment</b><div className="small muted">{a.items.map((i: any) => i.service_name).join(", ")} with {a.performer_name || a.therapist_name}</div></div><ArrowRight size={18} /></div>
        </Link>
      ))}
      {owed > 0 && (
        <Link to="/invoices" className="card row" style={{ textDecoration: "none", color: "inherit", border: "2px solid #D8B48A" }}>
          <FileText color="#8D571F" /><div className="grow"><b>Outstanding: {rm(owed)}</b>
            <div className="small muted">{PAYMENTS.online ? "Tap to see what's due and pay" : "Pay at the outlet on your next visit · tap for details"}</div></div><ArrowRight size={18} />
        </Link>
      )}
      {PAYMENTS.online && toPay.map((a: any) => (
        <div key={a.id} className="card dark">
          <div className="row"><span className="badge a">Payment needed</span><span className="grow" /><span className="small" style={{ color: "#B9C1C6" }}>{a.source === "STAFF" ? "Booked for you by the outlet" : "Hold expires soon"}</span></div>
          <div className="b" style={{ marginTop: 10, fontSize: 17 }}>{a.items.map((i: any) => i.service_name).join(" + ") || "Treatment to be decided at the outlet"}</div>
          <div className="small" style={{ color: "#C9CFD3" }}>{fmtDate(a.start)} · {fmtTime(a.start)} · {a.therapist_name} · {a.outlet_name}</div>
          <div className="row" style={{ marginTop: 12 }}><div className="small grow" style={{ color: "#E9C99F" }}>{a.payment_due_at && `Pay by ${fmtDate(a.payment_due_at)} to keep this slot`}</div>
            <Link to={`/bookings/${a.id}`} className="pill" style={{ background: "#D8B48A", borderColor: "#D8B48A", color: "#2B3238", textDecoration: "none" }}>Pay {rm(a.amount_due)}</Link></div>
        </div>
      ))}
      <div className="row" style={{ justifyContent: "space-around", margin: "4px 0" }}>
        {[["/book", Sparkles, "Book"], ["/packages", Gift, "Packages"], ["/bookings", Clock, "Bookings"], ["/me", Bell, "Alerts"]].map(([to, Icon, l]: any) => (
          <Link key={to} to={to} className="col" style={{ alignItems: "center", gap: 6, textDecoration: "none", color: "inherit" }}>
            <span className="card" style={{ padding: 15, borderRadius: 18 }}><Icon size={22} color="#8D571F" /></span><span className="small b">{l}</span></Link>
        ))}
      </div>
      <div className="h2" style={{ fontSize: 18 }}>Upcoming</div>
      {upcoming.slice(0, 3).map((a: any) => (
        <Link key={a.id} to={`/bookings/${a.id}`} className="card row" style={{ textDecoration: "none", color: "inherit" }}>
          <div className="tile" style={{ width: 54, height: 54 }}><Sparkles color="#8D571F" /></div>
          <div className="grow"><b>{a.items.map((i: any) => i.service_name).join(", ") || "Treatment to be decided"}</b><div className="small muted">{fmtDate(a.start)} · {fmtTime(a.start)}–{fmtTime(a.end)} · {a.performer_name || a.therapist_name} · {a.outlet_name}</div>
            {!a.paid_at && Number(a.amount_due) > 0 && <div className="small" style={{ color: "#A4452C" }}>Pay {rm(a.amount_due)} at the outlet</div>}</div><Badge s={a.status} />
        </Link>
      ))}
      {!upcoming.length && <div className="card muted small">No upcoming treatments. <Link to="/book">Book one →</Link></div>}
      {prof?.packages?.filter((p: any) => p.sessions_left > 0).slice(0, 2).map((p: any) => (
        <div key={p.id} className="card row"><Gift color="#8D571F" /><div className="grow"><b>{p.service_name}</b><div className="small muted">{p.sessions_left} of {p.sessions_total} sessions left</div></div>
          <Link to={`/book?service=${p.service}`} className="pill on" style={{ textDecoration: "none" }}>Book</Link></div>
      ))}
    </div>
  );
}

/* ---------------- Book ---------------- */
export function Book() {
  const nav = useNavigate();
  const qc = useQueryClient();
  const params = new URLSearchParams(location.search);
  const [step, setStep] = useState(1);
  const [outlet, setOutlet] = useState<any>(null);
  const [service, setService] = useState<any>(null);
  const [day, setDay] = useState("");
  const [slot, setSlot] = useState<any>(null);
  const [staff, setStaff] = useState<number | null>(null);
  const [preferred, setPreferred] = useState<number | null>(null);
  const usePkg = true;
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  const { data: services = [] } = useQuery({ queryKey: ["services", outlet?.id], enabled: !!outlet, queryFn: () => list(`/services?outlet=${outlet.id}&limit=200`) });
  const { data: prof } = useQuery({ queryKey: ["my-profile"], queryFn: () => api("/me/client") });
  const { data: av } = useQuery({ queryKey: ["avail", outlet?.id, service?.id, day], enabled: !!(outlet && service && day), queryFn: () => api(`/availability?outlet=${outlet.id}&service=${service.id}&date=${day}`) });
  const days = useMemo(() => Array.from({ length: 21 }, (_, i) => { const d = new Date(); d.setDate(d.getDate() + i + 1); return d; }), []);
  useEffect(() => { if (outlets.length === 1 && !outlet) setOutlet(outlets[0]); }, [outlets, outlet]);
  useEffect(() => { const sid = params.get("service"); if (sid && services.length && !service) setService(services.find((s: any) => String(s.id) === sid) || null); }, [services]); // eslint-disable-line
  const pkg = prof?.packages?.find((p: any) => p.service === service?.id && p.sessions_left > 0);
  const staffNames: Record<string, string> = av?.staff || {};
  const allStaff = Object.entries(staffNames);
  const prefFree = !preferred || (slot && slot.staff.includes(preferred));

  const book = async () => {
    setErr(null); setBusy(true);
    try {
      const a = await api("/appointments", { body: { outlet: outlet.id, therapist: staff, start: slot.start,
        items: [{ service_id: service.id, ...(pkg && usePkg ? { package_balance_id: pkg.id } : {}) }] } });
      if (a.status === "AWAITING_PAYMENT") {
        const r = await startPayment(`/appointments/${a.id}/pay`);
        if (r?.redirected) return;
      }
      qc.invalidateQueries();
      nav(`/bookings/${a.id}?done=1`);
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };

  return (
    <div className="col">
      <div className="top">{step > 1 && <button className="back" onClick={() => setStep(step - 1)} aria-label="Back"><ChevronLeft size={20} /></button>}<div className="h2">{["", "Choose outlet", "Choose treatment", "Date & time", "Review & confirm"][step]}</div></div>
      <div className="steps">{[1, 2, 3, 4].map((k) => <div key={k} className={k <= step ? "on" : ""} />)}</div>
      {step === 1 && <>
        {!outlets.length && <div className="card small muted">No outlets are open for booking in the app yet. Please call your outlet to book.</div>}
        {outlets.map((o: any) => (
          <button key={o.id} className={`card row ${outlet?.id === o.id ? "sel" : ""}`} style={{ textAlign: "left" }} onClick={() => { setOutlet(o); setStep(2); }}>
            <Store color="#8D571F" /><div className="grow"><b>{o.name}</b><div className="small muted">{o.address}</div></div></button>
        ))}
      </>}
      {step === 2 && <>
        {!services.length && <div className="card small"><b>No treatments to book here yet.</b><div className="muted" style={{ marginTop: 6 }}>
          You can book the treatments and packages your outlet has added for you. Ask the front desk or your beautician, and they'll appear under My packages.</div></div>}
        <div className="grid2">
        {services.map((s: any) => {
          const left = (prof?.packages || []).filter((p: any) => p.service === s.id && p.sessions_left > 0).reduce((a: number, p: any) => a + p.sessions_left, 0);
          return (
            <button key={s.id} className="card" style={{ textAlign: "left", padding: 8 }} onClick={() => { setService(s); setSlot(null); setStep(3); }}>
              <div className="tile"><Sparkles color="#8D571F" size={28} /></div>
              <div className="b small" style={{ marginTop: 8 }}>{s.name}</div>
              <div className="row small" style={{ justifyContent: "space-between" }}><span className="muted">{s.duration_min} min</span><b>{left} left</b></div>
            </button>
          );
        })}
        </div></>}
      {step === 3 && <>
        <div className="days">{days.map((d) => (
          <button key={d.toISOString()} className={`day ${day === isoDate(d) ? "on" : ""}`} onClick={() => { setDay(isoDate(d)); setSlot(null); }}>
            <div className="small">{d.toLocaleDateString(LOC, { weekday: "short" })}</div><div className="b">{d.getDate()}</div></button>
        ))}</div>
        <div className="note"><Info size={16} color="#8D571F" /><span>Same-day bookings aren't available in the app. Please call or WhatsApp the outlet.</span></div>
        {day && allStaff.length > 0 && <>
          <div className="label">Preferred beautician</div>
          <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>
            <button className={`pill ${!preferred ? "on" : ""}`} onClick={() => setPreferred(null)}>No preference</button>
            {allStaff.map(([id, n]) => <button key={id} className={`pill ${preferred === Number(id) ? "on" : ""}`} onClick={() => setPreferred(Number(id))}>{n}</button>)}
          </div>
        </>}
        {day && <div className="slots">{(av?.slots || []).map((s: any) => (
          <button key={s.start} className={`slot ${slot?.start === s.start ? "on" : ""}`} onClick={() => { setSlot(s); setStaff(preferred && s.staff.includes(preferred) ? preferred : s.staff[0]); }}>{s.time}</button>
        ))}</div>}
        {day && av && !av.slots.length && <div className="card muted small">No free times that day — try another date.</div>}
        {slot && !prefFree && (
          <div className="card" style={{ border: "1.5px solid #D9CCEA", background: "#F7F3FB" }}>
            <div className="row"><Repeat color="#7A5C9E" /><div className="grow"><b>{staffNames[String(preferred)]} isn't free at {slot.time}</b><div className="small muted">Request a stand-in: a qualified beautician will take care of you. Same treatment, same price.</div></div></div>
            <div className="row" style={{ marginTop: 10, flexWrap: "wrap", gap: 6 }}>{slot.staff.map((id: number) => <button key={id} className={`pill ${staff === id ? "on" : ""}`} onClick={() => setStaff(id)}>{staffNames[String(id)]}</button>)}</div>
          </div>
        )}
        <button className="cta" disabled={!slot || !staff} onClick={() => setStep(4)}>Continue</button>
      </>}
      {step === 4 && <>
        <div className="card"><b>{service.name}</b><div className="small muted">{fmtDate(slot.start)} · {slot.time} · {staffNames[String(staff)]} · {outlet.name}</div></div>
        {pkg ? <div className="card row"><Gift color="#8D571F" /><div className="grow"><b>Uses 1 session from My packages</b><div className="small muted">{pkg.sessions_left} of {pkg.sessions_total} sessions left · nothing to pay</div></div></div>
          : <div className="card small">You have no sessions left for this treatment. Ask the outlet to add more.</div>}
        <div className="note"><ShieldCheck size={16} color="#8D571F" /><span>Your slot is confirmed straight away.</span></div>
        <Err e={err} />
        <button className="cta" disabled={busy || !pkg} onClick={book}>Confirm booking</button>
      </>}
    </div>
  );
}

/* ---------------- Bookings ---------------- */
export function Bookings() {
  const [tab, setTab] = useState("upcoming");
  const { data = [] } = useQuery({ queryKey: ["my-appts"], queryFn: () => list("/appointments?limit=100") });
  const groups: Record<string, string[]> = { pay: ["AWAITING_PAYMENT"], upcoming: ["CONFIRMED", "CHECKED_IN", "AWAITING_CLIENT"], past: ["COMPLETED", "FLAGGED", "CANCELLED", "RELEASED", "NO_SHOW"] };
  const unpaid = (a: any) => !a.paid_at && Number(a.amount_due) > 0 && !["CANCELLED", "RELEASED", "NO_SHOW"].includes(a.status);
  const [q, setQ] = useState("");
  const rows = data.filter((a: any) => tab === "pay" ? (a.status === "AWAITING_PAYMENT" || unpaid(a)) : groups[tab].includes(a.status))
    .filter((a: any) => has(q, a.code, a.outlet_name, a.therapist_name, a.performer_name, fmtDate(a.start), ...a.items.map((i: any) => i.service_name)))
    .sort((a: any, b: any) => tab === "past" ? b.start.localeCompare(a.start) : a.start.localeCompare(b.start));
  return (
    <div className="col">
      <div className="h1">My bookings</div>
      <div className="row" style={{ background: "#F1E9E4", borderRadius: 14, padding: 4, gap: 4 }}>
        {[["upcoming", "Upcoming"], ["pay", `To pay (${data.filter((a: any) => a.status === "AWAITING_PAYMENT" || unpaid(a)).length})`], ["past", "Past"]].map(([k, l]) => (
          <button key={k} className="grow b small" style={{ padding: 9, borderRadius: 11, border: "none", background: tab === k ? "#fff" : "transparent" }} onClick={() => setTab(k)}>{l}</button>
        ))}
      </div>
      <Find value={q} onChange={setQ} placeholder="Search treatment, beautician, outlet or date" />
      {rows.map((a: any) => (
        <Link key={a.id} to={a.status === "AWAITING_CLIENT" ? `/confirm/${a.id}` : `/bookings/${a.id}`} className="card" style={{ textDecoration: "none", color: "inherit" }}>
          <div className="row"><Badge s={a.status} /><span className="grow" /><span className="small muted">{a.source === "STAFF" ? "Booked by outlet" : a.code}</span></div>
          <div className="b" style={{ marginTop: 8 }}>{a.items.map((i: any) => i.service_name).join(" + ") || "Treatment to be decided at the outlet"}</div>
          <div className="small muted">{fmtDate(a.start)} · {fmtTime(a.start)}–{fmtTime(a.end)} · {a.performer_name || a.therapist_name} · {a.outlet_name}</div>
          {unpaid(a) && <div className="small" style={{ color: "#A4452C" }}>{rm(a.amount_due)} to pay at the outlet</div>}
        </Link>
      ))}
      {!rows.length && <div className="card muted small">Nothing here.</div>}
    </div>
  );
}

export function BookingDetail() {
  const { id } = useParams();
  const qc = useQueryClient();
  const [err, setErr] = useState<any>(null);
  const done = new URLSearchParams(location.search).get("done");
  const { data: a, refetch } = useQuery({ queryKey: ["appt", id], queryFn: () => api(`/appointments/${id}`) });
  const [payMsg, setPayMsg] = useState("");
  useStripeReturn((r) => {
    if (r.status === "CANCELLED") setPayMsg("Payment not completed. Your slot is held a little longer — tap Pay to try again.");
    else if (r.status === "REFUNDED") setPayMsg(r.note || "We couldn't apply your payment, so it has been refunded.");
    else if (r.status === "OPEN" || r.status === "CHECKING") setPayMsg("We're confirming your payment with the bank. This page updates in a moment.");
    qc.invalidateQueries(); refetch();
    if (r.status === "OPEN" || r.status === "CHECKING") setTimeout(() => refetch(), 5000);
  });
  const pay = async () => { setErr(null); try { const r = await startPayment(`/appointments/${id}/pay`); if (!r?.redirected) { qc.invalidateQueries(); refetch(); } } catch (e) { setErr(e); } };
  if (!a) return null;
  const act = async (path: string, body: any = {}) => { setErr(null); try { await api(`/appointments/${id}/${path}`, { body }); qc.invalidateQueries(); refetch(); } catch (e) { setErr(e); } };
  const hoursAway = (new Date(a.start).getTime() - Date.now()) / 3600000;
  return (
    <div className="col">
      <Back title="Booking" />
      {payMsg && a.status !== "CONFIRMED" && <div className="note"><Info size={16} color="#8D571F" /><span>{payMsg}</span></div>}
      {done && a.status === "CONFIRMED" && <div className="card" style={{ textAlign: "center" }}><div style={{ width: 70, height: 70, borderRadius: "50%", background: "#E3F2EA", margin: "0 auto", display: "flex", alignItems: "center", justifyContent: "center" }}><Check size={38} color="#3E8E6A" /></div><div className="h2" style={{ marginTop: 10 }}>You're confirmed!</div></div>}
      <div className="card"><div className="row"><Badge s={a.status} /><span className="grow" /><span className="small muted">{a.code}</span></div>
        <div className="b" style={{ marginTop: 8, fontSize: 17 }}>{a.items.map((i: any) => i.service_name).join(" + ") || "Treatment to be decided at the outlet"}</div>
        <div className="small muted">{fmtDate(a.start)} · {fmtTime(a.start)}–{fmtTime(a.end)}</div>
        <div className="row" style={{ marginTop: 10 }}><span className="av" style={{ width: 30, height: 30, fontSize: 11 }}>{initials(a.performer_name || a.therapist_name)}</span><span className="small">{a.performer_name || a.therapist_name}</span><MapPin size={15} color="#8A9399" /><span className="small">{a.outlet_name}</span></div>
      </div>
      {!a.paid_at && Number(a.amount_due) > 0 && !PAYMENTS.online && !["CANCELLED", "RELEASED", "NO_SHOW"].includes(a.status) &&
        <div className="note"><Info size={16} color="#8D571F" /><span>Please pay {rm(a.amount_due)} at the outlet. Your booking is confirmed.</span></div>}
      {a.status === "AWAITING_PAYMENT" && PAYMENTS.online && <>
        <div className="note"><Clock size={16} color="#C8861C" /><span>Pay {rm(a.amount_due)}{a.payment_due_at ? ` by ${fmtDate(a.payment_due_at)} ${fmtTime(a.payment_due_at)}` : ""} to keep this slot. It's confirmed only once paid.</span></div>
        <button className="cta" onClick={pay}>Pay {rm(a.amount_due)}</button>
      </>}
      {["AWAITING_PAYMENT", "CONFIRMED"].includes(a.status) && <>
        {!a.standin_requested ? <button className="cta2" onClick={() => act("standin")}>My beautician can't make it — request a stand-in</button> : <div className="note">Stand-in requested — the outlet will confirm who takes care of you.</div>}
        {hoursAway > 48 ? <button className="cta2" style={{ color: "var(--red)" }} onClick={() => act("cancel", { reason: "Cancelled by client in app" })}>Cancel booking (refund to wallet)</button>
          : <div className="note small">Changes within 48 hours are handled by the outlet. Please call or WhatsApp them.</div>}
      </>}
      <Err e={err} />
    </div>
  );
}

/* ---------------- Dual confirmation (client side) ---------------- */
export function ConfirmTreatment() {
  const { id } = useParams();
  const nav = useNavigate();
  const qc = useQueryClient();
  const [dispute, setDispute] = useState(false);
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<any>(null);
  const { data: a } = useQuery({ queryKey: ["appt", id], queryFn: () => api(`/appointments/${id}`) });
  if (!a) return null;
  const c = a.confirmation;
  const go = async (path: string, body: any = {}) => { setErr(null); try { await api(`/appointments/${id}/${path}`, { body }); qc.invalidateQueries(); nav("/"); } catch (e) { setErr(e); } };
  return (
    <div className="col">
      <Back title="Confirm your treatment" />
      <p className="muted">Your beautician marked this treatment as done. Please check it's correct.</p>
      <div className="card col" style={{ gap: 8 }}>
        <div className="row"><span className="av">{initials(c?.summary?.beautician)}</span><div><b>{c?.summary?.beautician}</b><div className="small muted">{fmtDate(a.start)} · {a.outlet_name}</div></div></div>
        {(c?.summary?.items || []).map((i: any, k: number) => (
          <div key={k} className="card" style={{ background: "var(--blush)", border: "none" }}>
            <b>{i.treatment}</b>
            {i.from_package ? <><div className="small" style={{ marginTop: 4 }}>1 session deducted from your package</div>
              <div className="prog" style={{ marginTop: 8 }}><div style={{ width: `${i.sessions_total ? (i.sessions_left / i.sessions_total) * 100 : 0}%` }} /></div>
              <div className="small b" style={{ marginTop: 6 }}>{i.sessions_left} of {i.sessions_total} sessions left</div></> : <div className="small muted">Paid treatment</div>}
          </div>
        ))}
      </div>
      {!dispute ? <>
        <button className="cta" onClick={() => go("client-confirm")}><Check size={18} />Yes, this is correct</button>
        <button className="cta2" onClick={() => setDispute(true)}>Something's not right</button>
      </> : <>
        <textarea className="input" rows={3} placeholder="Tell us what was different" value={reason} onChange={(e) => setReason(e.target.value)} />
        <button className="cta" style={{ background: "var(--red)" }} disabled={!reason} onClick={() => go("client-dispute", { reason })}>Report to the outlet manager</button>
      </>}
      <Err e={err} />
      <p className="small muted" style={{ textAlign: "center" }}>Both confirmations are recorded with date and time. If you don't respond within 48 hours, the outlet will review it.</p>
    </div>
  );
}

/* ---------------- Packages & profile ---------------- */
export function Packages() {
  const { data: prof } = useQuery({ queryKey: ["my-profile"], queryFn: () => api("/me/client") });
  const [q, setQ] = useState("");
  return (
    <div className="col">
      <div className="row"><div className="h1 grow">My packages</div><Link className="pill on" style={{ textDecoration: "none" }} to="/shop">Buy more</Link></div>
      {(prof?.packages || []).length > 3 && <Find value={q} onChange={setQ} placeholder="Search your packages" />}
      {(prof?.packages || []).filter((p: any) => has(q, p.service_name, p.package_name, p.note)).map((p: any) => (
        <div key={p.id} className="card col" style={{ gap: 8 }}>
          <div className="row"><b className="grow">{p.service_name}</b><b style={{ fontSize: 20 }}>{p.sessions_left}</b><span className="small muted">of {p.sessions_total}</span></div>
          <div className="prog"><div style={{ width: `${p.sessions_total ? (p.sessions_left / p.sessions_total) * 100 : 0}%` }} /></div>
          <div className="row"><span className="small muted grow">{p.expires ? `Expires ${p.expires}` : "No expiry"}</span>{p.sessions_left > 0 && <Link className="pill on" style={{ textDecoration: "none" }} to={`/book?service=${p.service}`}>Book session</Link>}</div>
        </div>
      ))}
      {(prof?.products_owed || []).length > 0 && <>
        <div className="h2" style={{ fontSize: 18 }}>Products waiting for you</div>
        <div className="card col" style={{ gap: 10 }}>
          {prof.products_owed.map((o: any) => (
            <div key={o.id} className="row"><b className="grow small">{o.product}</b><span className="small"><b>{o.quantity}</b> to collect</span></div>
          ))}
          <div className="small muted">Already paid for. Collect them at {prof.products_owed[0].outlet} on your next visit.</div>
        </div>
      </>}
      <div className="card dark row"><Gift color="#E9C99F" /><div><b>Wallet {rm(prof?.wallet_balance)}</b><div className="small" style={{ color: "#B9C1C6" }}>Refunds & credits · {prof?.points ?? 0} points</div></div></div>
    </div>
  );
}

export function Me() {
  const { me, setMe } = useMe();
  const { data: notes = [] } = useQuery({ queryKey: ["notes"], queryFn: () => list("/notifications?limit=30") });
  const { data: prof } = useQuery({ queryKey: ["my-profile"], queryFn: () => api("/me/client") });
  return (
    <div className="col">
      <div className="row"><span className="av" style={{ width: 56, height: 56, fontSize: 18 }}>{initials(me?.name)}</span><div><div className="h2">{me?.name}</div><div className="small muted">{prof?.code} · {prof?.tier}</div></div></div>
      <Notifications />
      <Biometric />
      <Link to="/packages" className="card row" style={{ textDecoration: "none", color: "inherit" }}>
        <div className="grow"><b>My packages</b><div className="small muted">Sessions you've bought, products waiting, wallet</div></div><ArrowRight size={18} />
      </Link>
      <Link to="/invoices" className="card row" style={{ textDecoration: "none", color: "inherit" }}>
        <div className="grow"><b>Bills & purchases</b><div className="small muted">What you owe, what you've paid for, invoices to download</div></div><ArrowRight size={18} />
      </Link>
      <Link to="/payments" className="card row" style={{ textDecoration: "none", color: "inherit" }}>
        <div className="grow"><b>Payment history</b><div className="small muted">Payments and refunds, with receipt numbers</div></div><ArrowRight size={18} />
      </Link>
      <div className="h2" style={{ fontSize: 18 }}>Notifications</div>
      {notes.map((n: any) => <div key={n.id} className="card"><b className="small">{n.title}</b><div className="small muted">{n.body}</div></div>)}
      {!notes.length && <div className="card small muted">No notifications yet</div>}
      <details className="card"><summary className="b small" style={{ cursor: "pointer" }}>Change password</summary><div style={{ marginTop: 12 }}><ChangePassword /></div></details>
      <div className="card" style={{ display: "flex", alignItems: "center" }}><b style={{ flex: 1 }}>Language</b><LangToggle /></div>
      <a className="small muted" style={{ textAlign: "center", display: "block" }} href="/privacy">Privacy Notice · Notis Privasi</a>
      <button className="cta2" onClick={() => { localStorage.clear(); setMe(null); }}>Sign out</button>
    </div>
  );
}

export function Payments() {
  const { data } = useQuery({ queryKey: ["my-tx"], queryFn: () => api("/me/transactions?limit=100") });
  const [q, setQ] = useState("");
  const rows = (data?.results || []).filter((r: any) => has(q, r.invoice_code, r.outlet_name, r.method, r.note, r.amount, fmtDate(r.at)));
  return (
    <div className="col">
      <Back title="Payment history" />
      <Find value={q} onChange={setQ} placeholder="Search bill no., outlet, method or date" />
      <div className="card row"><div className="grow small muted">Paid in total</div><b>{rm(data?.totals?.payments)}</b></div>
      {rows.map((r: any) => (
        <div key={r.kind + r.id} className="card">
          <div className="row"><b className="grow">{r.kind === "REFUND" ? "Refund" : "Payment"} · {r.invoice_code}</b>
            <b style={{ color: r.kind === "REFUND" ? "#3E8E6A" : undefined }}>{r.kind === "REFUND" ? "+ " : ""}{rm(r.amount, r.currency)}</b></div>
          <div className="small muted">{fmtDate(r.at)} {fmtTime(r.at)} · {r.outlet_name} · {r.kind === "REFUND" ? (r.method === "WALLET" ? "to your wallet" : "to your original payment") : r.method}</div>
          {r.kind === "REFUND" && r.note && <div className="small muted">{r.note}</div>}
        </div>
      ))}
      {!rows.length && <div className="card small muted">No payments yet</div>}
    </div>
  );
}


/* ---------------- Invoices ---------------- */
export function Invoices() {
  const qc = useQueryClient();
  const { data = [], isLoading } = useQuery({ queryKey: ["my-invoices-all"], queryFn: () => list("/invoices?limit=100") });
  const [busy, setBusy] = useState<number | null>(null);
  const [err, setErr] = useState<any>(null);
  const [done, setDone] = useState<string>(() => new URLSearchParams(location.search).get("ordered")
    ? "Order placed. Pay at the outlet when you collect it — we'll keep it ready for you." : "");
  const pay = async (i: any) => {
    setErr(null); setBusy(i.id);
    try {
      const r: any = await startPayment(`/invoices/${i.id}/checkout`);
      if (r?.redirected) return;
      setDone(`Paid ${rm(r.total)} for ${r.code}. Thank you!`);
      qc.invalidateQueries({ queryKey: ["my-invoices"] }); qc.invalidateQueries({ queryKey: ["my-invoices-all"] }); qc.invalidateQueries({ queryKey: ["my-profile"] });
    } catch (e) { setErr(e); } finally { setBusy(null); }
  };
  useStripeReturn((r) => {
    const msgs: Record<string, string> = { PAID: `Paid ${rm(r.amount)} for ${r.code}. Thank you!`, CANCELLED: "Payment not completed. You can try again any time.",
      REFUNDED: r.note || "We couldn't apply your payment, so it has been refunded.", OPEN: "We're confirming your payment with the bank. This page updates in a moment.",
      CHECKING: "We're confirming your payment with the bank. This page updates in a moment." };
    setDone(msgs[r.status] || "");
    qc.invalidateQueries({ queryKey: ["my-invoices"] }); qc.invalidateQueries({ queryKey: ["my-invoices-all"] });
    if (r.status === "OPEN" || r.status === "CHECKING") setTimeout(() => qc.invalidateQueries({ queryKey: ["my-invoices-all"] }), 5000);
  });
  const { data: prof } = useQuery({ queryKey: ["my-profile"], queryFn: () => api("/me/client") });
  const [tab, setTab] = useState("due");
  const isRefunded = (i: any) => !!i.refund_status;
  const due = data.filter((i: any) => i.status === "UNPAID");
  const tabs: [string, string, any[]][] = [
    ["due", `To pay (${due.length})`, due],
    ["paid", "Paid", data.filter((i: any) => i.status === "PAID" && !isRefunded(i))],
    ["refunded", "Refunded", data.filter(isRefunded)],
    ["all", "All", data],
  ];
  const [find, setFind] = useState("");
  const needle = find.trim().toLowerCase();
  const rows = (tabs.find((t) => t[0] === tab)?.[2] || []).filter((i: any) => !needle || i.code.toLowerCase().includes(needle)
    || i.outlet_name?.toLowerCase().includes(needle) || i.lines.some((l: any) => l.name.toLowerCase().includes(needle)));
  const owed = due.reduce((s: number, i: any) => s + Number(i.balance ?? i.total), 0) + Number(prof?.outstanding || 0);
  const label = (i: any): [string, string] => i.refund_status === "REFUNDED" ? ["Refunded", "r"] : i.refund_status === "PARTLY_REFUNDED" ? ["Partly refunded", "a"]
    : i.status === "UNPAID" && Number(i.paid_amount) > 0 ? ["Partly paid", "a"] : ({ UNPAID: ["To pay", "a"], PAID: ["Paid", "g"], VOID: ["Cancelled", "r"] } as any)[i.status] || [i.status, "n"];
  return (
    <div className="col">
      <Back title="Bills & purchases" />
      {done && <div className="note">{done}</div>}
      <div className="card row"><div className="grow"><div className="small muted">Outstanding</div><b style={{ fontSize: 22 }}>{rm(owed)}</b></div>
        {!PAYMENTS.online && owed > 0 && <span className="small muted" style={{ maxWidth: 160, textAlign: "right" }}>Pay at the outlet on your next visit</span>}</div>
      {Number(prof?.outstanding || 0) > 0 && <div className="card small">Balance from before the app: <b>{rm(prof.outstanding)}</b></div>}
      <div className="row" style={{ background: "#F1E9E4", borderRadius: 14, padding: 4, gap: 4 }}>
        {tabs.map(([k, l]) => <button key={k} className="grow b small" style={{ padding: 9, borderRadius: 11, border: "none", background: tab === k ? "#fff" : "transparent" }} onClick={() => setTab(k)}>{l}</button>)}
      </div>
      <input className="input" placeholder="Search bill no., treatment or product" value={find} onChange={(e) => setFind(e.target.value)}
        style={{ padding: 12, borderRadius: 12, border: "1px solid #E6DCD5", fontSize: 15 }} />
      <Err e={err} />
      {isLoading && <div className="small muted">Loading…</div>}
      {!isLoading && !rows.length && <div className="card small muted">{needle ? "No bills match your search." : "Nothing here."}</div>}
      {rows.map((i: any) => (
        <div key={i.id} className="card col" style={{ gap: 8 }}>
          <div className="row"><b className="grow">{i.code}</b><span className={`badge ${label(i)[1]}`}>{label(i)[0]}</span></div>
          <div className="small muted">{i.outlet_name} · {fmtDate(i.created_at)}{i.status === "UNPAID" && i.due_date ? ` · due ${fmtDate(i.due_date)}` : ""}{i.status === "PAID" && i.paid_at ? ` · paid ${fmtDate(i.paid_at)}` : ""}</div>
          {i.lines.map((l: any) => <div key={l.id} className="row small"><span className="grow">{l.qty}× {l.name}{l.description && (l.combo || l.product_set) ? ` (${l.description})` : ""}</span><span>{rm(Number(l.unit_price) * l.qty)}</span></div>)}
          {i.notes && <div className="small muted">{i.notes}</div>}
          <div className="row"><b className="grow">Total</b><b>{rm(i.total)}</b></div>
          {i.status === "UNPAID" && Number(i.paid_amount) > 0 && <div className="row small"><span className="grow">Paid so far</span><span>{rm(i.paid_amount)}</span></div>}
          {i.status === "UNPAID" && <div className="row small b"><span className="grow">Balance to pay</span><span>{rm(i.balance ?? i.total)}</span></div>}
          {Number(i.refunded) > 0 && <div className="row small" style={{ color: "#3E8E6A" }}><span className="grow">Refunded</span><span>{rm(i.refunded)}</span></div>}
          {i.payments?.length > 0 && <details><summary className="small b" style={{ cursor: "pointer" }}>Payments ({i.payments.length})</summary>
            {i.payments.map((p: any) => <div key={p.id} className="row small" style={{ marginTop: 6 }}>
              <span className="grow">{fmtDate(p.at)} · {p.method}</span><span>{rm(p.amount)}</span>
              <span className="muted" style={{ marginLeft: 8 }}>bal. {rm(p.balance_after)}</span></div>)}</details>}
          <div className="row" style={{ gap: 8 }}>
            <button className="pill" onClick={() => download(`/invoices/${i.id}/pdf`, `Seduisant_${i.code}.pdf`).catch(setErr)}><Download size={14} />PDF</button>
            {i.status === "UNPAID" && (PAYMENTS.online
              ? <button className="cta" style={{ flex: 1, padding: 12 }} disabled={busy === i.id} onClick={() => pay(i)}>{busy === i.id ? "Processing…" : `Pay ${rm(i.balance ?? i.total)}`}</button>
              : <span className="small muted grow" style={{ textAlign: "right" }}>Pay at the outlet{i.instalments_allowed ? " (instalments OK)" : ""}</span>)}
          </div>
        </div>
      ))}
      <Link to="/payments" className="card row" style={{ textDecoration: "none", color: "inherit" }}><div className="grow"><b>Payment history</b><div className="small muted">Every payment and refund</div></div><ArrowRight size={18} /></Link>
    </div>
  );
}

/* Search box used on the list screens. */
function Find({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder: string }) {
  return <input type="search" placeholder={placeholder} value={value} onChange={(e) => onChange(e.target.value)}
    style={{ padding: 12, borderRadius: 12, border: "1px solid #E6DCD5", fontSize: 15, width: "100%", boxSizing: "border-box" }} />;
}
const has = (q: string, ...xs: any[]) => !q.trim() || xs.some((x) => String(x ?? "").toLowerCase().includes(q.trim().toLowerCase()));

/* ---------------- Shop: buy treatments, packages and products ---------------- */
type CartItem = { item_type: "SERVICE" | "PACKAGE" | "PRODUCT" | "SET"; item_id: number; name: string; price: number; qty: number; sub?: string; combo_id?: number };
const CART_KEY = "sed-cart";
const loadCart = (): { outlet: number | null; items: CartItem[] } => {
  try { return JSON.parse(sessionStorage.getItem(CART_KEY) || "") || { outlet: null, items: [] }; } catch { return { outlet: null, items: [] }; }
};
const saveCart = (c: any) => { try { sessionStorage.setItem(CART_KEY, JSON.stringify(c)); } catch { /* private mode */ } };

export function Shop() {
  const nav = useNavigate();
  const [cart, setCart] = useState(loadCart);
  const [find, setFind] = useState("");
  const tab: "SERVICE" | "PACKAGE" | "PRODUCT" = "PRODUCT" as any;   // treatments and packages are added by staff, not sold in the app
  const [checkout, setCheckout] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const { data: prof } = useQuery({ queryKey: ["my-profile"], queryFn: () => api("/me/client") });
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  const outlet = cart.outlet || prof?.home_outlet || (outlets.length === 1 ? outlets[0].id : null);
  const path = { SERVICE: "/services", PACKAGE: "/packages", PRODUCT: "/products" }[tab];
  const { data: rows = [], isLoading } = useQuery({ queryKey: ["shop", tab, outlet], enabled: !!outlet, queryFn: () => list(`${path}?outlet=${outlet}&limit=300`) });
  const { data: sets = [] } = useQuery({ queryKey: ["shop-sets", outlet], enabled: !!outlet, queryFn: () => api(`/shop/sets?outlet=${outlet}`).catch(() => []) });
  const update = (c: any) => { setCart(c); saveCart(c); };
  const setOutlet = (id: number) => update({ outlet: id, items: id === outlet ? cart.items : [] });
  const same = (i: CartItem, t: string, id: number, combo?: any) => i.item_type === t && i.item_id === id && (i.combo_id || 0) === (combo?.id || 0);
  const qtyOf = (t: string, id: number, combo?: any) => cart.items.find((i) => same(i, t, id, combo))?.qty || 0;
  const change = (t: CartItem["item_type"], r: any, d: number, combo?: any) => {
    const items = [...cart.items];
    const k = items.findIndex((i) => same(i, t, r.id, combo));
    if (k < 0 && d > 0) items.push(t === "SET"
      ? { item_type: t, item_id: r.id, name: r.name, price: Number(r.price), qty: 1, sub: r.products.map((p: any) => `${p.qty > 1 ? `${p.qty}× ` : ""}${p.name}`).join(" + ") }
      : combo
      ? { item_type: t, item_id: r.id, name: r.name, price: Number(combo.price), qty: 1, combo_id: combo.id, sub: `${combo.title} · ${combo.units} pcs` }
      : { item_type: t, item_id: r.id, name: r.name, price: Number(r.normal_price), qty: 1,
      sub: t === "PACKAGE" ? `${r.sessions} sessions` : t === "SERVICE" ? `${r.duration_min} min` : r.brand });
    else if (k >= 0) { const q = Math.min(10, items[k].qty + d); if (q <= 0) items.splice(k, 1); else items[k] = { ...items[k], qty: q }; }
    update({ outlet, items });
  };
  const count = cart.items.reduce((a, i) => a + i.qty, 0);
  const total = cart.items.reduce((a, i) => a + i.qty * i.price, 0);
  const pay = async () => {
    setErr(null); setBusy(true);
    try {
      const r: any = await startPayment("/shop/checkout", { outlet, items: cart.items.map(({ item_type, item_id, qty, combo_id }) => ({ item_type, item_id, qty, combo_id })) });
      if (r?.redirected) { update({ outlet, items: [] }); return; }
      update({ outlet, items: [] }); qc.invalidateQueries();
      nav(r?.pay_at_outlet ? `/invoices?ordered=1` : `/invoices?done=1`);
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const outletName = outlets.find((o: any) => o.id === outlet)?.name;

  if (checkout) return (
    <div className="col">
      <div className="top"><button className="back" onClick={() => setCheckout(false)} aria-label="Back"><ChevronLeft size={20} /></button><div className="h2">Checkout</div></div>
      <div className="card col" style={{ gap: 10 }}>
        {cart.items.map((i) => <div key={i.item_type + i.item_id + "-" + (i.combo_id || 0)} className="row small"><span className="grow">{i.qty}× {i.name}{i.sub && <span className="muted"> · {i.sub}</span>}</span><b>{rm(i.qty * i.price)}</b></div>)}
        <div className="row"><b className="grow">Total</b><b style={{ fontSize: 20 }}>{rm(total)}</b></div>
      </div>
      <div className="card small"><MapPin size={15} color="#8D571F" /> <b>{outletName}</b><div className="muted" style={{ marginTop: 6 }}>
        Your products wait at this outlet for you to collect on your next visit.</div></div>
      <div className="card small muted">{PAYMENTS.online ? "You'll pay in ringgit on Stripe's secure page: card, FPX online banking or e-wallet."
        : "You pay at the outlet when you collect your order (card, cash or DuitNow QR)."}</div>
      <Err e={err} />
      <button className="cta" disabled={busy || !count} onClick={pay}>{busy ? (PAYMENTS.online ? "Opening payment…" : "Placing order…") : PAYMENTS.online ? `Pay ${rm(total)}` : `Place order · pay ${rm(total)} at the outlet`}</button>
    </div>
  );

  return (
    <div className="col" style={{ paddingBottom: count ? 70 : 0 }}>
      <div className="row"><div className="h1 grow">Shop</div><Link className="pill" style={{ textDecoration: "none", color: "inherit" }} to="/packages">My packages</Link></div>
      <div className="card row" style={{ gap: 8 }}><Store size={18} color="#8D571F" />
        <select className="grow" style={{ border: "none", background: "transparent", fontWeight: 600, fontSize: 15 }} value={outlet || ""} onChange={(e) => setOutlet(Number(e.target.value))}>
          <option value="" disabled>Choose your outlet</option>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></div>
      {!outlet && <div className="card small muted">{outlets.length ? "Choose your outlet to see what's available there." : "The shop isn't open in the app yet. Please check back soon or ask your outlet."}</div>}
      {isLoading && outlet && <div className="small muted">Loading…</div>}
      {outlet && !isLoading && !rows.length && <div className="card small muted">No products for sale at this outlet yet.</div>}
      <div className="small muted">{PAYMENTS.shopPrices ? "Treatments and packages are arranged with your beautician at the outlet."
        : "Browse our products here. To buy, ask our staff at the outlet on your next visit."}</div>
      {rows.length > 4 && <Find value={find} onChange={setFind} placeholder="Search products" />}
      {sets.filter((st: any) => has(find, st.name, ...st.products.map((p: any) => p.name))).map((st: any) => {
        const q = qtyOf("SET", st.id);
        return (
          <div key={`set${st.id}`} className="card col" style={{ gap: 6, border: "1px solid #E8D6C2" }}>
            {st.products.find((p: any) => p.images?.[0]) && <img src={st.products.find((p: any) => p.images?.[0]).images[0].url} alt={st.name} loading="lazy" style={{ width: "100%", aspectRatio: "4 / 3", objectFit: "cover", borderRadius: 12, background: "#F3ECE6" }} />}
            <div className="row"><Gift size={16} color="#8D571F" /><b className="grow">{st.name}</b><b>{rm(st.price)}</b></div>
            <div className="small">{st.products.map((p: any) => `${p.qty > 1 ? `${p.qty}× ` : ""}${p.name}`).join(" + ")}</div>
            {Number(st.worth) > Number(st.price) && <div className="small muted">Worth {rm(st.worth)} · save {rm(Number(st.worth) - Number(st.price))}</div>}
            <div className="row" style={{ justifyContent: "flex-end", gap: 8 }}>
              {q > 0 ? <><button className="pill" onClick={() => change("SET", st, -1)}>−</button><b>{q}</b><button className="pill" onClick={() => change("SET", st, 1)}>+</button></>
                : <button className="pill on" onClick={() => change("SET", st, 1)}>Add</button>}
            </div>
          </div>);
      })}
      {rows.filter((r: any) => has(find, r.name, r.brand, r.description)).map((r: any) => {
        const q = qtyOf(tab, r.id);
        return (
          <div key={r.id} className="card col" style={{ gap: 6 }}>
            {r.images?.[0] && <img src={r.images[0].url} alt={r.name} loading="lazy" style={{ width: "100%", aspectRatio: "4 / 3", objectFit: "cover", borderRadius: 12, background: "#F3ECE6" }} />}
            <div className="row"><b className="grow">{r.name}</b>{PAYMENTS.shopPrices && <b>{rm(r.normal_price)}</b>}</div>
            <div className="small muted">{tab === "SERVICE" ? `${r.duration_min} min${r.category_name ? ` · ${r.category_name}` : ""}` : tab === "PACKAGE" ? `${r.sessions} × ${r.service_name}${r.validity_days ? ` · valid ${r.validity_days} days` : ""}` : r.brand}</div>
            {tab === "PACKAGE" && r.includes?.length > 0 && <div className="small"><Gift size={13} color="#8D571F" /> Comes with {r.includes.join(", ")}</div>}
            {r.description && <div className="small muted">{r.description}</div>}
            {PAYMENTS.shopPrices && <div className="row" style={{ justifyContent: "flex-end", gap: 8 }}>
              {q > 0 ? <><button className="pill" onClick={() => change(tab, r, -1)}>−</button><b>{q}</b><button className="pill" onClick={() => change(tab, r, 1)}>+</button></>
                : <button className="pill on" onClick={() => change(tab, r, 1)}>Add</button>}
            </div>}
            {(r.combos || []).filter((c: any) => !c.outlets?.length || c.outlets.includes(Number(outlet))).map((c: any) => {
              const cq = qtyOf(tab, r.id, c);
              return <div key={c.id} className="row" style={{ gap: 8, borderTop: "1px solid #EFE6DE", paddingTop: 8 }}>
                <Gift size={15} color="#8D571F" /><span className="grow small"><b>{c.title}</b> · {c.units} pcs for <b>{rm(c.price)}</b></span>
                {cq > 0 ? <><button className="pill" onClick={() => change(tab, r, -1, c)}>−</button><b>{cq}</b><button className="pill" onClick={() => change(tab, r, 1, c)}>+</button></>
                  : <button className="pill on" onClick={() => change(tab, r, 1, c)}>Add</button>}
              </div>;
            })}
          </div>
        );
      })}
      {PAYMENTS.shopPrices && count > 0 && <div style={{ position: "fixed", left: 0, right: 0, bottom: 74, padding: "0 16px", maxWidth: 520, margin: "0 auto", zIndex: 5 }}>
        <button className="cta" onClick={() => setCheckout(true)}>{count} item{count === 1 ? "" : "s"} · {rm(total)} · Checkout <ArrowRight size={18} /></button></div>}
    </div>
  );
}

/* Me → Face ID / fingerprint sign-in: turn it on for this phone, see and remove devices. */
function Biometric() {
  const qc = useQueryClient();
  const [avail, setAvail] = useState(false);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { platformAuthenticator().then(setAvail); }, []);
  const { data: keys = [] } = useQuery({ queryKey: ["passkeys"], queryFn: () => api("/me/passkeys") });
  if (!avail && !keys.length) return null;
  const on = async () => {
    setErr(null); setBusy(true);
    try { await addPasskey(); try { localStorage.setItem("pk", "1"); } catch { /* ignore */ } qc.invalidateQueries({ queryKey: ["passkeys"] }); }
    catch (e: any) { if (e?.name !== "NotAllowedError") setErr(e); } finally { setBusy(false); }
  };
  const remove = async (k: any) => {
    if (!confirm(`Stop Face ID / fingerprint sign-in on ${k.name}?`)) return;
    try { await api(`/me/passkeys/${k.id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["passkeys"] }); } catch (e) { setErr(e); }
  };
  return (
    <div className="card col" style={{ gap: 8 }}>
      <div className="row"><Fingerprint color="#8D571F" /><div className="grow"><b>Face ID / fingerprint sign-in</b>
        <div className="small muted">{keys.length ? "Sign in with a glance or a touch. Your password still works too." : "Skip the password next time: your phone checks it's you."}</div></div></div>
      {keys.map((k: any) => <div key={k.id} className="row small"><span className="grow">{k.name}<span className="muted"> · {k.last_used_at ? `last used ${fmtDate(k.last_used_at)}` : `added ${fmtDate(k.created_at)}`}</span></span>
        <button className="pill" onClick={() => remove(k)} aria-label="Remove"><Trash2 size={14} /></button></div>)}
      {avail && <button className="pill on" style={{ alignSelf: "flex-start" }} disabled={busy} onClick={on}>{busy ? "Waiting for your phone…" : keys.length ? "Add this phone" : "Turn on for this phone"}</button>}
      <Err e={err} />
    </div>
  );
}

/* Me → Notifications: on / off / blocked, and how to get them on iPhone. */
function Notifications() {
  const [st, setSt] = useState<PushState | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const [msg, setMsg] = useState("");
  useEffect(() => { pushState().then(setSt); }, []);
  if (!st) return null;
  const on = async () => { setErr(null); setBusy(true); try { setSt(await enablePush()); } catch (e) { setErr(e); } finally { setBusy(false); } };
  const off = async () => { setBusy(true); try { await disablePush(); setSt("off"); } finally { setBusy(false); } };
  const test = async () => { setErr(null); setMsg(""); try { await api("/me/push/test", { body: {} }); setMsg("Sent — it should pop up in a moment."); } catch (e) { setErr(e); } };
  return (
    <div className="card col" style={{ gap: 8 }}>
      <div className="row">{st === "on" ? <Bell color="#8D571F" /> : <BellOff color="#8D571F" />}<div className="grow"><b>Notifications</b>
        <div className="small muted">{{
          on: "On for this phone: bookings, payments, invoices and reminders.",
          off: "Off. Turn on to hear about bookings, payments and invoices.",
          blocked: "Blocked in your phone settings. Allow notifications for this site / app, then come back.",
          unsupported: "This browser can't show notifications. Try Chrome on Android, or Safari on iPhone added to the Home Screen.",
          "ios-install": "",
        }[st]}</div></div></div>
      {st === "ios-install" && <div className="small" style={{ lineHeight: 1.6 }}>On iPhone and iPad, notifications work when Séduisant is on your Home Screen:<br />
        1. Tap <Share size={13} style={{ verticalAlign: "middle" }} /> <b>Share</b> in Safari · 2. <b>Add to Home Screen</b> · 3. Open Séduisant from the Home Screen and turn notifications on here.</div>}
      <div className="row" style={{ gap: 8 }}>
        {st === "off" && <button className="pill on" disabled={busy} onClick={on}>Turn on</button>}
        {st === "on" && <><button className="pill" onClick={test}>Send a test</button><button className="pill" disabled={busy} onClick={off}>Turn off</button></>}
      </div>
      {msg && <div className="small">{msg}</div>}
      <Err e={err} />
    </div>
  );
}
