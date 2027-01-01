import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Download, ShieldCheck } from "lucide-react";
import { api, download, fmtDateTime, fmtTime, isoDate, list, rm, LOC } from "../api";
import { useAuth } from "../auth";
import { ChangePaymentMethod } from "../components/payments";

import { Badge, ErrorText, Field, Kpi, matches, Modal, Page, SearchBox, Status } from "../components/ui";

const qs = (o: Record<string, any>) => Object.entries(o).filter(([, v]) => v !== "" && v != null).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");

/* ---------------- Transactions history ---------------- */
const METHODS = ["", "FPX", "CARD", "EWALLET", "DUITNOW", "CASH", "WALLET"];
export function Transactions() {
  const { can, me } = useAuth();
  const monthStart = isoDate(new Date(new Date().getFullYear(), new Date().getMonth(), 1));
  const [f, setF] = useState({ from: monthStart, to: isoDate(new Date()), kind: "", method: "", channel: "", q: "", outlet: "" });
  const [page, setPage] = useState(0);
  const [editPay, setEditPay] = useState<any>(null);
  const set = (k: string, v: string) => { setF({ ...f, [k]: v }); setPage(0); };
  const query = qs({ ...f, limit: 50, offset: page * 50 });
  const { data, isFetching } = useQuery({ queryKey: ["tx", query], queryFn: () => api(`/transactions?${query}`), placeholderData: (p) => p });
  const [err, setErr] = useState<any>(null);
  const exportCsv = async () => {
    setErr(null);
    try { await download(`/transactions?${qs({ ...f, export: "csv" })}`, `transactions-${f.from}-to-${f.to}.csv`); } catch (e) { setErr(e); }
  };
  const rows = data?.results || [];
  return (
    <Page title="Transactions" sub={can("reports.group", "bookings.all") ? "Every payment and refund across all outlets" : `Payments and refunds at ${me?.outlet_name}`}
      actions={<button className="btn" onClick={exportCsv}><Download size={15} />Export CSV</button>}>
      <div className="kpi5" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: 12, marginBottom: 16 }}>
        <Kpi label="Total sales" value={rm(data?.totals?.total_sales)} hint="Invoices in the range, paid or not" />
        <Kpi label="Actual collection" value={rm(data?.totals?.collection)} hint={Number(data?.totals?.from_balances) ? `Excl. ${rm(data?.totals?.from_balances)} from wallet / deposit balances` : "Excl. wallet / deposit balances"} />
        <Kpi label="Refunded" value={rm(data?.totals?.refunds)} tone="#C2514A" />
        <Kpi label="Net collection" value={rm(data?.totals?.net_collection)} hint={`${data?.count ?? 0} transactions`} />
        <Kpi label="Outstanding balance" value={rm(data?.totals?.outstanding)} tone={Number(data?.totals?.outstanding) ? "#B7791F" : undefined} hint="Still unpaid on those invoices" />
      </div>
      <div className="card" style={{ marginBottom: 14 }}>
        <div className="row" style={{ flexWrap: "wrap", alignItems: "flex-end", gap: 10 }}>
          <Field label="From"><input className="input" type="date" value={f.from} onChange={(e) => set("from", e.target.value)} /></Field>
          <Field label="To"><input className="input" type="date" value={f.to} onChange={(e) => set("to", e.target.value)} /></Field>
          <Field label="Type"><select className="input" value={f.kind} onChange={(e) => set("kind", e.target.value)}><option value="">All</option><option value="PAYMENT">Payments</option><option value="REFUND">Refunds</option></select></Field>
          <Field label="Method"><select className="input" value={f.method} onChange={(e) => set("method", e.target.value)}>{METHODS.map((m) => <option key={m} value={m}>{m || "All"}</option>)}</select></Field>
          <Field label="Channel"><select className="input" value={f.channel} onChange={(e) => set("channel", e.target.value)}><option value="">All</option><option value="APP">App</option><option value="POS">Outlet</option><option value="ESHOP">e-Shop</option></select></Field>
          {can("reports.group", "bookings.all") && <SelectOutletAll value={f.outlet} onChange={(v) => set("outlet", v)} />}
          <Field label="Search"><input className="input" placeholder="Invoice, client or phone" value={f.q} onChange={(e) => set("q", e.target.value)} style={{ minWidth: 220 }} /></Field>
        </div>
      </div>
      <ErrorText error={err} />
      <div className="card flush" style={{ opacity: isFetching ? 0.7 : 1 }}>
        <table className="t">
          <thead><tr><th>Date</th><th>Type</th><th>Invoice</th><th>Client</th><th>Outlet</th><th>Method</th><th>By</th><th style={{ textAlign: "right" }}>Amount</th></tr></thead>
          <tbody>{rows.map((r: any) => (
            <tr key={r.kind + r.id}>
              <td className="small">{fmtDateTime(r.at)}</td>
              <td><Badge tone={r.kind === "REFUND" ? "red" : "green"}>{r.kind === "REFUND" ? "Refund" : "Payment"}</Badge></td>
              <td className="b">{r.invoice_code}<div className="small muted">{r.channel === "APP" ? "App" : r.channel === "POS" ? "Outlet" : r.channel}</div></td>
              <td>{r.client_name || "Walk-in"}<div className="small muted">{r.client_phone}</div></td>
              <td className="small">{r.outlet_name}</td>
              <td className="small">{r.method}{r.note && <div className="muted">{r.note}</div>}
                {r.kind === "PAYMENT" && can("payments.edit_method") && !["WALLET", "DEPOSIT", "FOC"].includes(r.method) && !String(r.note || "").startsWith("pi_") &&
                  <button className="btn ghost sm" style={{ padding: "0 4px" }} onClick={() => setEditPay(r)}>Edit method</button>}</td>
              <td className="small">{r.by_name || "—"}</td>
              <td className="num b" style={{ textAlign: "right", color: r.kind === "REFUND" ? "#C2514A" : undefined }}>{r.kind === "REFUND" ? "− " : ""}{rm(r.amount, r.currency)}</td>
            </tr>
          ))}{!rows.length && <tr><td className="empty" colSpan={8}>No transactions for these filters</td></tr>}</tbody>
        </table>
        <div className="row" style={{ justifyContent: "flex-end", padding: 12 }}>
          <span className="small muted">{data?.count ? `${page * 50 + 1}–${Math.min((page + 1) * 50, data.count)} of ${data.count}` : ""}</span>
          <button className="btn sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
          <button className="btn sm" disabled={!data || (page + 1) * 50 >= data.count} onClick={() => setPage(page + 1)}>Next</button>
        </div>
        {editPay && <ChangePaymentMethod invoiceId={editPay.invoice_id} paymentId={editPay.id} onClose={() => setEditPay(null)} />}
      </div>
    </Page>
  );
}

function SelectOutletAll({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const { data = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  return <Field label="Outlet"><select className="input" value={value} onChange={(e) => onChange(e.target.value)}><option value="">All outlets</option>{data.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>;
}

/* ---------------- System settings (currency) ---------------- */
export function Settings() {
  const { data, refetch } = useQuery({ queryKey: ["config"], queryFn: () => api("/config") });
  const [err, setErr] = useState<any>(null);
  const [saved, setSaved] = useState(false);
  const change = async (code: string) => {
    if (code === data?.code) return;
    if (!confirm(`Switch the platform currency to ${code}? New sales will be in ${code}. Past invoices keep their own currency.`)) return;
    setErr(null); setSaved(false);
    try { await api("/config", { method: "PUT", body: { currency: code } }); await refetch(); setSaved(true); setTimeout(() => location.reload(), 600); } catch (e) { setErr(e); }
  };
  return (
    <Page title="Settings" sub="Applies to every outlet, the staff console and the client app">
      <div className="card" style={{ maxWidth: 640 }}>
        <h3>Currency</h3>
        <p className="small muted" style={{ marginTop: 4 }}>Prices, payments, reports and receipts use this currency. Malaysian Ringgit is the default.</p>
        <div className="grid g2" style={{ marginTop: 14 }}>
          {(data?.currencies || []).map((c: any) => (
            <button key={c.code} className="card" onClick={() => change(c.code)}
              style={{ textAlign: "left", cursor: "pointer", borderColor: c.code === data?.code ? "#8D571F" : undefined, borderWidth: c.code === data?.code ? 2 : 1 }}>
              <div className="row"><b className="grow" style={{ fontSize: 22 }}>{c.symbol}</b>{c.code === data?.code && <Badge tone="bronze">In use</Badge>}</div>
              <div className="b" style={{ marginTop: 6 }}>{c.name}</div><div className="small muted">{c.code}</div>
            </button>
          ))}
        </div>
        <ErrorText error={err} />
        {saved && <div className="note" style={{ marginTop: 12 }}>Saved. Reloading…</div>}
        <p className="small muted" style={{ marginTop: 12 }}>Every change is recorded in the audit trail.</p>
      </div>
      <InvoiceBranding />
      <ClockDisplaySettings />
      <ReferralGift />
      <TrialCredit />
      <PrivacyContact />
      <MonitoringTest />
    </Page>
  );
}

/* Public clock-in display: one link for every outlet's tablet, unlocked with this password (no staff login on it). */
function ClockDisplaySettings() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["clock-display-settings"], queryFn: () => api("/settings/clock-display") });
  const [pw, setPw] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState<any>(null);
  const url = `${location.origin}/clock-display`;
  const save = async (password: string) => {
    setErr(null); setMsg("");
    try { await api("/settings/clock-display", { method: "PUT", body: { password } }); setPw(""); qc.invalidateQueries({ queryKey: ["clock-display-settings"] });
      setMsg(password ? "Password saved. Tablets already showing the code stay logged in; the new password is for unlocking a display from now on." : "Switched off. Tablets stop showing the code (they stay logged in and carry on when it's switched back on)."); }
    catch (e) { setErr(e); }
  };
  return (
    <div className="card col" style={{ maxWidth: 640, marginTop: 16, gap: 8 }}>
      <h3>Clock-in display</h3>
      <p className="small muted" style={{ margin: 0 }}>Open this link on the tablet at any outlet's front desk. No staff account is signed in on it: enter this password, choose the outlet, and it shows the rotating clock-in QR. The same link works for every outlet; each tablet remembers its outlet.</p>
      <div className="row" style={{ gap: 8 }}><code className="grow" style={{ background: "#F4F1EE", padding: "6px 10px", borderRadius: 8 }}>{url}</code>
        <button className="btn sm" onClick={() => { navigator.clipboard?.writeText(url); setMsg("Link copied."); }}>Copy link</button></div>
      <div className="small">{data?.enabled ? <Badge tone="green">On</Badge> : <Badge tone="grey">Off — set a password to turn it on</Badge>}</div>
      <div className="row" style={{ gap: 8, alignItems: "flex-end" }}>
        <Field label={data?.enabled ? "New password" : "Password"}><input className="input" type="password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} placeholder="At least 6 characters" /></Field>
        <button className="btn p" disabled={pw.length < 6} onClick={() => save(pw)}>{data?.enabled ? "Change password" : "Turn on"}</button>
        {data?.enabled && <button className="btn" onClick={() => confirm("Switch off the clock-in display? Every tablet stops showing the code until it's switched back on.") && save("")}>Switch off</button>}
        <button className="btn danger" onClick={async () => { if (!confirm("Log out every clock-in display? Each tablet will need the password again.")) return;
          setErr(null); try { await api("/settings/clock-display", { method: "PUT", body: { logout_all: true } }); setMsg("All displays logged out. Each tablet needs the password again."); } catch (e) { setErr(e); } }}>Log out all displays</button>
      </div>
      <ErrorText error={err} />{msg && <div className="note small">{msg}</div>}
      <p className="small muted" style={{ margin: 0 }}>A display stays logged in until someone logs it out: on the tablet (Log out / change outlet) or here with <b>Log out all displays</b> (e.g. if its address got out). Changing the password doesn't log anyone out. Unlocks, log-outs and wrong attempts are in the audit log.</p>
    </div>
  );
}

/* How long after paying for a first trial it can still be taken off a package. */
function TrialCredit() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["trial-credit-settings"], queryFn: () => api("/settings/trial-credit") });
  const [d, setD] = useState<string | null>(null);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState<any>(null);
  return (
    <div className="card col" style={{ maxWidth: 640, marginTop: 16, gap: 8 }}>
      <h3>First trial → package</h3>
      <p className="small muted" style={{ margin: 0 }}>When a client who paid for a first trial (a treatment marked "one per client") signs a package or a course of sessions, staff can take the trial price off it, once. This sets how long after the trial that's allowed.</p>
      <div className="row" style={{ gap: 8, alignItems: "flex-end" }}>
        <Field label="Days after the trial (0 = any time)"><input className="input" type="number" min={0} max={365} style={{ width: 100 }} value={d ?? data?.days ?? 30} onChange={(e) => setD(e.target.value)} /></Field>
        <button className="btn p" disabled={d === null} onClick={async () => { setErr(null); setMsg(""); try { await api("/settings/trial-credit", { method: "PUT", body: { days: Number(d) } }); setD(null); qc.invalidateQueries({ queryKey: ["trial-credit-settings"] }); setMsg("Saved."); } catch (e) { setErr(e); } }}>Save</button>
      </div>
      <ErrorText error={err} />{msg && <div className="note small">{msg}</div>}
    </div>
  );
}

/* The free treatment a referred client gets in her own account. */
function ReferralGift() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["referral-settings"], queryFn: () => api("/settings/referral") });
  const { data: services = [] } = useQuery({ queryKey: ["services-all"], queryFn: () => list("/services?limit=2000") });
  const [f, setF] = useState<any>(null);
  const [q, setQ] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState<any>(null);
  const v = f ?? { service: data?.service ?? null, days: data?.days ?? 90 };
  const name = (services as any[]).find((x: any) => x.id === v.service)?.name || (v.service === data?.service ? data?.service_name : "");
  const save = async () => {
    setErr(null); setMsg("");
    try { await api("/settings/referral", { method: "PUT", body: { service: v.service, days: Number(v.days) } }); setF(null); qc.invalidateQueries({ queryKey: ["referral-settings"] }); setMsg("Saved."); }
    catch (e) { setErr(e); }
  };
  const hits = q.trim().length >= 2 ? (services as any[]).filter((x: any) => `${x.name} ${x.sku}`.toLowerCase().includes(q.trim().toLowerCase())).slice(0, 8) : [];
  return (
    <div className="card col" style={{ maxWidth: 640, marginTop: 16, gap: 8 }}>
      <h3>Referral gift</h3>
      <p className="small muted" style={{ margin: 0 }}>When a new client is registered as <b>referred by</b> an existing client (on her profile, or when adding her with "How she found us: Referral"), she gets this treatment free, once, in her own account. It shows in her packages and she books it like any package session. Leave it empty to give nothing.</p>
      <div className="row" style={{ gap: 8 }}><span className="grow">Free treatment: <b>{name || "none"}</b></span>{v.service && <button className="btn sm" onClick={() => setF({ ...v, service: null })}>Remove</button>}</div>
      <input className="input" placeholder="Search the menu to choose a treatment…" value={q} onChange={(e) => setQ(e.target.value)} />
      {hits.map((x: any) => <button key={x.id} className="btn ghost sm" style={{ justifyContent: "flex-start" }} onClick={() => { setF({ ...v, service: x.id }); setQ(""); }}>{x.name} <span className="muted small">&nbsp;{x.sku}</span></button>)}
      <Field label="She has this many days to use it (0 = no expiry)"><input className="input" type="number" min={0} max={730} style={{ width: 100 }} value={v.days} onChange={(e) => setF({ ...v, days: e.target.value })} /></Field>
      <ErrorText error={err} />{msg && <div className="note small">{msg}</div>}
      <div><button className="btn p" disabled={!f} onClick={save}>Save</button></div>
    </div>
  );
}

/* Check that error monitoring (Sentry) is connected: sends one test error from the server and one from this page. */
function MonitoringTest() {
  const [msg, setMsg] = useState<string>("");
  const [err, setErr] = useState<any>(null);
  const test = async () => {
    setErr(null); setMsg("");
    setTimeout(() => { throw new Error("Séduisant test error from the console (sent on purpose from Settings)"); }, 0);
    try { await api("/settings/sentry-test", { body: {} }); }
    catch (e: any) { if (e?.code === "not_configured") setErr(e); else setMsg("Test errors sent. They should appear in Sentry within a minute (one from the server, one from this page if the console's DSN is set)."); }
  };
  return (
    <div className="card" style={{ marginTop: 16 }}>
      <h3 style={{ margin: 0 }}>Error monitoring</h3>
      <p className="small muted">Crashes on the live site are sent to Sentry, without client or staff details. Set SENTRY_DSN (API, worker, beat) and VITE_SENTRY_DSN (console, client app) on Render to turn it on.</p>
      <ErrorText error={err} />{msg && <div className="note small">{msg}</div>}
      <button className="btn" onClick={test}>Send a test error</button>
    </div>
  );
}

/* Company and contact details shown on the public Privacy Notice (/privacy, PDPA). */
function PrivacyContact() {
  const { data, refetch } = useQuery({ queryKey: ["privacy-contact"], queryFn: () => api("/privacy") });
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const [ok, setOk] = useState(false);
  const v = d || data?.values || {};
  const save = async () => { setErr(null); setOk(false); try { await api("/privacy", { method: "PUT", body: v }); setD(null); setOk(true); refetch(); } catch (e) { setErr(e); } };
  return (
    <div className="card" style={{ marginTop: 16 }}>
      <div className="row"><h3 className="grow" style={{ margin: 0 }}>Privacy notice (PDPA)</h3><a className="btn sm" href="/privacy" target="_blank" rel="noreferrer">Open the notice</a></div>
      <p className="small muted">Shown to clients and staff on the Privacy Notice page, in English and Bahasa Malaysia. Have your adviser check the wording before launch.</p>
      <div className="grid g2">{data && Object.entries(data.labels).map(([k, label]: any) => (
        <Field key={k} label={label}><input className="input" value={v[k] || ""} placeholder={k === "updated" ? "2027-01-01" : ""} onChange={(e) => setD({ ...v, [k]: e.target.value })} /></Field>))}</div>
      <ErrorText error={err} />{ok && <div className="note small">Saved.</div>}
      <button className="btn p" disabled={!d} onClick={save}>Save</button>
    </div>
  );
}

/* Logo and Terms & Conditions printed on every invoice PDF (all outlets, all staff). */
function InvoiceBranding() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["invoice-settings"], queryFn: () => api("/settings/invoice") });
  const [terms, setTerms] = useState<string | null>(null);
  const [err, setErr] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const send = async (f: FormData, done: string) => {
    setErr(null); setMsg("");
    try { await api("/settings/invoice", { form: f }); await qc.invalidateQueries({ queryKey: ["invoice-settings"] }); setMsg(done); } catch (e) { setErr(e); }
  };
  const upload = (file?: File | null) => { if (!file) return; const f = new FormData(); f.append("logo", file); send(f, "Logo saved — it's on every invoice from now on."); };
  const t = terms ?? data?.terms ?? "";
  return (
    <div className="card col" style={{ maxWidth: 640, marginTop: 16, gap: 12 }}>
      <h3>Invoices</h3>
      <span className="small muted">Printed on every invoice PDF, for all outlets and all staff.</span>
      <div className="row" style={{ gap: 14, alignItems: "center" }}>
        <div style={{ width: 220, height: 90, border: "1px dashed #D8C8BA", borderRadius: 12, display: "flex", alignItems: "center", justifyContent: "center", background: "#fff" }}>
          {data?.logo ? <img src={data.logo} alt="Invoice logo" style={{ maxWidth: 200, maxHeight: 76 }} /> : <span className="small muted">No logo — shows "SÉDUISANT"</span>}</div>
        <div className="col" style={{ gap: 6 }}>
          <label className="btn" style={{ cursor: "pointer" }}>{data?.logo ? "Change logo" : "Upload logo"}
            <input type="file" accept="image/png,image/jpeg,image/webp" style={{ display: "none" }} onChange={(e) => upload(e.target.files?.[0])} /></label>
          {data?.logo && <button className="btn ghost sm" onClick={() => { const f = new FormData(); f.append("remove_logo", "1"); send(f, "Logo removed."); }}>Remove</button>}
          <span className="small muted">PNG with a transparent background looks best.</span>
        </div>
      </div>
      <Field label="Terms & Conditions (printed at the bottom of every invoice)">
        <textarea className="input" rows={7} value={t} maxLength={4000} onChange={(e) => setTerms(e.target.value)}
          placeholder={"e.g.\n1. Packages are non-refundable and non-transferable.\n2. Packages are valid for 12 months from purchase.\n3. Please give 24 hours' notice to change an appointment."} /></Field>
      <div className="row" style={{ gap: 8 }}>
        <button className="btn p" disabled={terms === null || terms === (data?.terms ?? "")} onClick={() => { const f = new FormData(); f.append("terms", t); send(f, "Terms & Conditions saved."); setTerms(null); }}>Save Terms &amp; Conditions</button>
        <span className="small muted">{t.length}/4000</span></div>
      <ErrorText error={err} />
      {msg && <div className="note small">{msg}</div>}
    </div>
  );
}

/* ---------------- Coming up (dashboard card) ---------------- */
export function ComingUp({ mine = false, title = "Coming up" }: { mine?: boolean; title?: string }) {
  const { can } = useAuth();
  const calendar = can("bookings.all", "bookings.outlet");
  const { data = [] } = useQuery({ queryKey: ["upcoming", mine], queryFn: () => api(`/appointments/upcoming?hours=24${mine ? "&mine=1" : ""}`), refetchInterval: 30000 });
  const now = Date.now();
  return (
    <div className="card flush">
      <div className="card-head"><h3>{title}</h3>{calendar && <Link to="/appointments" className="small b">Calendar →</Link>}</div>
      {data.map((a: any) => {
        const mins = Math.round((new Date(a.start).getTime() - now) / 60000);
        const when = mins <= 0 ? "now" : mins < 60 ? `in ${mins} min` : mins < 24 * 60 ? `in ${Math.floor(mins / 60)} h ${mins % 60 ? `${mins % 60} min` : ""}` : "";
        const sameDay = new Date(a.start).toDateString() === new Date().toDateString();
        return (
          <Link key={a.id} to={calendar ? `/appointments?date=${a.start.slice(0, 10)}&open=${a.id}` : "/me/day"} className="up-row" style={{ color: "inherit", textDecoration: "none" }}>
            <div className="up-time">{fmtTime(a.start)}<div className="up-in">{sameDay ? when : new Date(a.start).toLocaleDateString(LOC, { weekday: "short" })}</div></div>
            <div className="grow"><b>{a.client_name}</b><div className="small muted">{a.items.map((i: any) => i.service_name).join(", ")} · {a.performer_name || a.therapist_name}</div></div>
            <Status s={a.status} />
          </Link>
        );
      })}
      {!data.length && <div className="empty" style={{ padding: 16 }}>Nothing in the next 24 hours</div>}
    </div>
  );
}

/* ---------------- Leave: record on behalf, cancel, team balances ---------------- */
export function RecordLeave({ onClose, init }: { onClose: () => void; init?: { staff?: string; date?: string } }) {
  const { can, me } = useAuth();
  const qc = useQueryClient();
  const { data: staff = [] } = useQuery({ queryKey: ["staff-all", me?.outlet], queryFn: () => list(`/staff?limit=300${can("hr.approve_all") ? "" : `&outlet=${me?.outlet}`}`) });
  const { data: types = [] } = useQuery({ queryKey: ["leave-types"], queryFn: () => list("/leave-types") });
  const [d, setD] = useState<any>({ staff: init?.staff || "", leave_type: "", starts: init?.date || isoDate(new Date()), ends: init?.date || isoDate(new Date()), half: "", reason: "", approve: true });
  const [err, setErr] = useState<any>(null);
  const save = async () => {
    setErr(null);
    try { await api("/leave", { body: d }); qc.invalidateQueries(); onClose(); } catch (e) { setErr(e); }
  };
  return (
    <Modal title="Record leave for a staff member" onClose={onClose}>
      <div className="col">
        <Field label="Staff"><select className="input" value={d.staff} onChange={(e) => setD({ ...d, staff: e.target.value })}>
          <option value="">Choose…</option>{staff.filter((s: any) => s.id !== me?.staff_id).map((s: any) => <option key={s.id} value={s.id}>{s.name}{s.outlet_name ? ` · ${s.outlet_name}` : ""}</option>)}</select></Field>
        <Field label="Leave type"><select className="input" value={d.leave_type} onChange={(e) => setD({ ...d, leave_type: e.target.value })}>
          <option value="">Choose…</option>{types.map((t: any) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></Field>
        <div className="grid g2">
          <Field label="From"><input className="input" type="date" value={d.starts} onChange={(e) => setD({ ...d, starts: e.target.value, ends: e.target.value > d.ends ? e.target.value : d.ends })} /></Field>
          <Field label="To"><input className="input" type="date" value={d.ends} onChange={(e) => setD({ ...d, ends: e.target.value })} /></Field>
        </div>
        <Field label="Reason / note"><input className="input" value={d.reason} onChange={(e) => setD({ ...d, reason: e.target.value })} placeholder="e.g. MC slip received at outlet" /></Field>
        <Field label="Day"><div className="tabs">{[["", "Full day"], ["AM", "Morning (AM)"], ["PM", "Afternoon (PM)"]].map(([k, l]) => (
          <button key={k} type="button" className={d.half === k ? "on" : ""} disabled={k !== "" && d.starts !== d.ends} onClick={() => setD({ ...d, half: k })}>{l}</button>))}</div></Field>
        {d.starts !== d.ends && d.half && <div className="small muted">A half day is a single date.</div>}
        <label className="row small"><input type="checkbox" checked={d.approve} onChange={(e) => setD({ ...d, approve: e.target.checked })} /> Approve now (the roster updates straight away)</label>
        <ErrorText error={err} />
        <button className="btn p" disabled={!d.staff || !d.leave_type} onClick={save} style={{ justifyContent: "center" }}>Save leave</button>
        <p className="small muted">The staff member is notified. Logged in the audit trail.</p>
      </div>
    </Modal>
  );
}

export function TeamLeave() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [outlet, setOutlet] = useState("");
  const [find, setFind] = useState("");
  const { data = [] } = useQuery({ queryKey: ["leave-team", outlet], queryFn: () => api(`/leave/team${outlet ? `?outlet=${outlet}` : ""}`) });
  // Only show leave types somebody is entitled to or has used (Unpaid leave is always shown)
  const editable = can("hr.manage", "hr.approve_all");
  // HQ sees every leave type (so entitlements can be filled in after a reset); managers only those in use
  const codes = useMemo(() => Array.from(new Set(data.flatMap((s: any) => s.balances
    .filter((b: any) => editable || b.code === "UL" || Number(b.entitled) > 0 || Number(b.taken) > 0 || Number(b.pending) > 0)
    .map((b: any) => b.code)))) as string[], [data, editable]);
  const [importing, setImporting] = useState(false);
  const [resetting, setResetting] = useState(false);
  const year = new Date().getFullYear();
  const setDays = async (staff: number, leave_type: number, days: string) => {
    if (days === "") return;
    await api("/leave/entitlement", { method: "PUT", body: { staff, leave_type, days } });
    qc.invalidateQueries({ queryKey: ["leave-team"] });
  };
  return (
    <div className="col">
      <div className="row" style={{ alignItems: "flex-end", gap: 10 }}>{can("hr.approve_all") && <SelectOutletAll value={outlet} onChange={setOutlet} />}
        <SearchBox value={find} onChange={setFind} placeholder="Search staff" width={220} />
        {editable && <div className="row" style={{ gap: 8, marginLeft: "auto" }}>
          <button className="btn" onClick={() => download(`/hr/leave-template?year=${year}`, `leave-entitlements-${year}.xlsx`)}><Download size={15} /> Template</button>
          <button className="btn" onClick={() => setImporting(true)}>Import…</button>
          {can("hr.manage", "users.manage") && <button className="btn" onClick={() => setResetting(true)}>Reset all to 0</button>}</div>}</div>
      {importing && <LeaveImport year={year} onClose={() => { setImporting(false); qc.invalidateQueries({ queryKey: ["leave-team"] }); }} />}
      {resetting && <LeaveResetAll year={year} onClose={() => { setResetting(false); qc.invalidateQueries({ queryKey: ["leave-team"] }); }} />}
      <div className="card flush"><table className="t">
        <thead><tr><th>Staff</th>{codes.map((c) => <th key={c} style={{ textAlign: "center" }}>{c}<div className="small muted">{c === "UL" ? "unpaid" : "left / entitled"}</div></th>)}</tr></thead>
        <tbody>{data.filter((s: any) => matches({ n: s.name, o: s.outlet }, find)).map((s: any) => (
          <tr key={s.staff}><td><b>{s.name}</b><div className="small muted">{s.outlet}</div></td>
            {codes.map((c) => {
              const b = s.balances.find((x: any) => x.code === c);
              if (!b) return <td key={c} style={{ textAlign: "center" }} className="muted">—</td>;
              if (b.entitled === null) return <td key={c} style={{ textAlign: "center" }}><b>{Number(b.taken)}</b> taken
                {Number(b.pending) > 0 && <div className="small" style={{ color: "#C8861C" }}>{Number(b.pending)} pending</div>}</td>;
              return <td key={c} style={{ textAlign: "center" }}>
                <b style={{ color: Number(b.balance) <= 0 ? "#C2514A" : undefined }}>{Number(b.balance)}</b> /{" "}
                {editable ? <input key={`${s.staff}-${c}-${b.entitled}`} className="input" style={{ width: 56, padding: "4px 6px", display: "inline-block" }} defaultValue={Number(b.entitled)} onBlur={(e) => e.target.value !== String(Number(b.entitled)) && setDays(s.staff, b.leave_type, e.target.value)} /> : Number(b.entitled)}
                {Number(b.pending) > 0 && <div className="small" style={{ color: "#C8861C" }}>{Number(b.pending)} pending</div>}
              </td>;
            })}</tr>
        ))}{!data.length && <tr><td className="empty">No staff</td></tr>}</tbody>
      </table></div>
      <p className="small muted">{editable ? "Change an entitlement by editing the number, or on the staff profile in Users & Roles. " : "Entitlements are set by HQ on each staff profile. "}Balances count approved leave this year. Unpaid leave has no limit.</p>
    </div>
  );
}

/* Set every staff member's leave entitlements from the Excel template (preview, then save). */
function LeaveImport({ year, onClose }: { year: number; onClose: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [rep, setRep] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const send = async (apply: boolean) => {
    if (!file) return;
    setBusy(true); setErr(null);
    const form = new FormData(); form.append("file", file); form.append("year", String(year)); form.append("apply", apply ? "1" : "0");
    try { setRep(await api("/hr/leave-import", { form })); } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Modal title={`Import leave entitlements · ${year}`} onClose={onClose}>
      <div className="col">
        <span className="small">1. Download the <a href="#" onClick={(e) => { e.preventDefault(); download(`/hr/leave-template?year=${year}`, `leave-entitlements-${year}.xlsx`); }}>template</a> (it lists every staff member with today's numbers).
          2. Fill in the days per leave type; leave a cell blank to keep it. 3. Upload it here and check the changes before saving.</span>
        <input type="file" accept=".xlsx" onChange={(e) => { setFile(e.target.files?.[0] || null); setRep(null); }} />
        <ErrorText error={err} />
        {rep && <div className="col" style={{ gap: 8 }}>
          <div className={rep.applied ? "note" : "small"}>{rep.applied ? `Saved: ${rep.cells_changed} entitlement(s) for ${rep.staff_changed} staff.` :
            `${rep.cells_changed} change(s) for ${rep.staff_changed} staff. Nothing saved yet.`}</div>
          {rep.changes.length > 0 && <div style={{ maxHeight: 260, overflow: "auto" }}><table className="t small"><thead><tr><th>Staff</th><th>Changes</th></tr></thead><tbody>
            {rep.changes.map((c: any) => <tr key={c.staff}><td>{c.name}<div className="muted">{c.outlet}</div></td>
              <td>{Object.entries(c.changes).map(([k, v]: any) => `${k}: ${v.from ?? "—"} → ${Number(v.to)}`).join(" · ")}</td></tr>)}</tbody></table></div>}
          {rep.unmatched.length > 0 && <div className="small" style={{ color: "#A4452C" }}>Not found (skipped): {rep.unmatched.map((u: any) => `row ${u.row} ${u.name}`).join(", ")}</div>}
          {rep.errors.length > 0 && <div className="small" style={{ color: "#A4452C" }}>{rep.errors.map((x: any) => `Row ${x.row} ${x.name}: ${x.error}`).join(" · ")}</div>}
        </div>}
        {rep?.applied ? <button className="btn p" onClick={onClose}>Done</button> : <div className="row" style={{ gap: 8 }}>
          <button className="btn" disabled={!file || busy} onClick={() => send(false)}>Check file</button>
          <button className="btn p" disabled={!rep || !rep.staff_changed || busy} onClick={() => send(true)}>Save {rep?.cells_changed || ""} change(s)</button></div>}
        <p className="small muted">Every change is kept in the audit trail.</p>
      </div>
    </Modal>
  );
}

function LeaveResetAll({ year, onClose }: { year: number; onClose: () => void }) {
  const [confirm, setConfirm] = useState("");
  const [err, setErr] = useState<any>(null);
  const [done, setDone] = useState("");
  const go = async () => {
    setErr(null);
    try { const r = await api("/hr/leave-reset", { body: { all: true, confirm, year } }); setDone(`Leave set to 0 for ${r.staff} staff (${r.year}).`); }
    catch (e) { setErr(e); }
  };
  return (
    <Modal title={`Reset everyone's leave to 0 · ${year}`} onClose={onClose}>
      <div className="col">{done ? <><div className="note">{done}</div><button className="btn p" onClick={onClose}>Close</button></> : <>
        <span className="small">Sets every staff member's {year} entitlements and days carried forward to 0. Leave already taken stays on record. Then fill in the new numbers here or with Import.</span>
        <Field label="Type RESET to confirm"><input className="input" value={confirm} onChange={(e) => setConfirm(e.target.value)} /></Field>
        <ErrorText error={err} />
        <button className="btn p" disabled={confirm.toUpperCase() !== "RESET"} onClick={go}>Reset everyone to 0</button></>}
      </div>
    </Modal>
  );
}

/* ---------------- Roster cell editor ---------------- */
export function ShiftEditor({ cell, outlet, onClose }: { cell: { staff: any; date: string; shift: any }; outlet: string; onClose: () => void }) {
  const qc = useQueryClient();
  const sh = cell.shift;
  const [d, setD] = useState({ kind: sh?.kind || "WORK", start: sh?.start?.slice(0, 5) || "10:00", end: sh?.end?.slice(0, 5) || "19:00" });
  const [err, setErr] = useState<any>(null);
  const done = () => { qc.invalidateQueries({ queryKey: ["shifts"] }); onClose(); };
  const save = async () => {
    const off = d.kind === "OFF";
    const body = { staff: cell.staff.id, outlet: Number(outlet), date: cell.date, kind: d.kind, start: off ? null : d.start, end: off ? null : d.end, published: true };
    try { if (sh) await api(`/shifts/${sh.id}`, { method: "PATCH", body }); else await api("/shifts", { body }); done(); } catch (e) { setErr(e); }
  };
  const remove = async () => { try { await api(`/shifts/${sh.id}`, { method: "DELETE" }); done(); } catch (e) { setErr(e); } };
  const [leave, setLeave] = useState(false);
  if (leave) return <RecordLeave init={{ staff: String(cell.staff.id), date: cell.date }} onClose={() => { qc.invalidateQueries({ queryKey: ["shifts"] }); onClose(); }} />;
  if (sh?.kind === "LEAVE") return (
    <Modal title={`${cell.staff.name} · ${cell.date}`} onClose={onClose}>
      <p><b>{sh.leave_type || "Leave"}</b>{sh.half ? ` · ${sh.half === "AM" ? "morning" : "afternoon"} only` : " · full day"}{sh.leave_status === "PENDING" ? " · waiting for approval" : ""}.</p>
      <p className="small muted">{sh.half ? `She works the ${sh.half === "AM" ? "afternoon" : "morning"} (bookable from ${sh.half === "AM" ? "1 pm" : "opening until 1 pm"}). ` : ""}
        To change it, approve, reject or cancel the leave in <Link to="/approvals" onClick={onClose}>Leave &amp; Extra Hours</Link>; the roster day goes back to the shift that was there.</p>
    </Modal>
  );
  return (
    <Modal title={`${cell.staff.name} · ${new Date(cell.date).toLocaleDateString(LOC, { weekday: "short", day: "numeric", month: "short", year: "numeric" })}`} onClose={onClose}>
      <div className="col">
        <div className="tabs">{[["WORK", "Working"], ["STAND_IN", "Stand-in"], ["OFF", "Off"]].map(([k, l]) => <button key={k} className={d.kind === k ? "on" : ""} onClick={() => setD({ ...d, kind: k })}>{l}</button>)}
          <button onClick={() => setLeave(true)}>Leave / MC…</button></div>
        {d.kind !== "OFF" && <div className="grid g2">
          <Field label="Start"><input className="input" type="time" value={d.start} onChange={(e) => setD({ ...d, start: e.target.value })} /></Field>
          <Field label="End"><input className="input" type="time" value={d.end} onChange={(e) => setD({ ...d, end: e.target.value })} /></Field>
        </div>}
        <ErrorText error={err} />
        <div className="row">
          {sh && <button className="btn" onClick={remove}>Clear day</button>}
          <button className="btn p grow" onClick={save} style={{ justifyContent: "center" }}>Save</button>
        </div>
      </div>
    </Modal>
  );
}

/* ---------------- Audit tools ---------------- */
export function AuditTools({ filters }: { filters: Record<string, any> }) {
  const { can } = useAuth();
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const verify = async () => { setErr(null); try { setRes(await api("/audit/verify")); } catch (e) { setErr(e); } };
  const exp = async () => {
    setErr(null);
    const calls = filters.kind === "calls";
    const { kind, ...rest } = filters;
    try {
      if (calls) await download(`/audit/requests?${qs({ ...rest, export: "csv" })}`, `api-calls-${isoDate(new Date())}.csv`);
      else await download(`/audit?${qs({ ...filters, export: "csv" })}`, `audit-trail-${isoDate(new Date())}.csv`);
    } catch (e) { setErr(e); }
  };
  return (
    <div className="row">
      {res && <Badge tone={res.ok ? "green" : "red"}>{res.ok ? `Chain intact · ${res.entries} entries` : `Broken at #${res.first_bad_id}`}</Badge>}
      <ErrorText error={err} />
      {can("audit.all") && <button className="btn" onClick={verify}><ShieldCheck size={15} />Verify integrity</button>}
      <button className="btn" onClick={exp}><Download size={15} />Export CSV</button>
    </div>
  );
}




/* ---------------- Data import (Owner / HQ) ---------------- */
const showValue = (v: any) => typeof v === "boolean" ? (v ? "Yes ✓" : "No ✗")
  : v && typeof v === "object" ? Object.entries(v).map(([a, b]) => `${a} ${b}`).join(" · ") : String(v);

export function DataImport() {
  const [files, setFiles] = useState<File[]>([]);
  const [result, setResult] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [stage, setStage] = useState("");
  const [err, setErr] = useState<any>(null);
  const send = async (dry: boolean) => {
    if (!files.length) return;
    if (!dry && !confirm(`Import ${files.length} file${files.length > 1 ? "s" : ""} for real? Everything in the preview will be saved.`)) return;
    setBusy(true); setErr(null);
    const form = new FormData();
    files.forEach((f) => form.append("file", f));
    form.append("dry_run", dry ? "1" : "0");
    try {
      setResult(null);
      let job: any = await api("/imports", { form });
      // the work runs on the background worker; check every 2 seconds until it's finished
      for (let i = 0; i < 1350 && (job.status === "QUEUED" || job.status === "RUNNING"); i++) {
        setStage(job.progress ? `${job.progress}…` : job.status === "QUEUED" ? "Starting…" : dry ? "Checking…" : "Importing…");
        await new Promise((r) => setTimeout(r, 2000));
        job = await api(`/imports/${job.id}`);
      }
      if (job.status === "DONE") setResult(job.result);
      else if (job.status === "FAILED") setErr(new Error(job.error));
      else setErr(new Error("This is taking unusually long. Check that seduisant-worker is running on Render, then refresh this page."));
    } catch (e) { setErr(e); setResult(null); } finally { setBusy(false); setStage(""); }
  };
  // Pending Redemption + Service Owed are read together as one step, so count files, not steps
  const nFiles = (result?.reports || []).reduce((n: number, r: any) => n + String(r.filename || "").split(" + ").length, 0);
  const problems = (result?.reports || []).reduce((n: number, r: any) => n + (r.problems?.length || 0), 0);
  return (
    <Page title="Import data" sub="Bring clients, treatments, packages and staff over from the previous system">
      <div className="card" style={{ maxWidth: 760 }}>
        <div className="small" style={{ lineHeight: 1.7 }}>
          Choose all your files at once (up to 20 files, 150 MB); they're put in the right order for you and imported together.
          Use the old system's reports exactly as exported, CSV or Excel:
          <ul style={{ margin: "6px 0" }}>
            <li><b>Clients and balances:</b> Customer Listing, Pending Service Redemption, Service Owed to Customer, Credit Voucher Balance, Cash Wallet Balance, Product Owed to Customer (or Customer Creation for one outlet)</li>
            <li><b>Menu and products:</b> Service Listing, Inventory Listing, Promo Listing, Inventory Listing Excel with MIN / NORMAL / MAXIMUM PRICE columns (updates product prices), Service Listing Excel with MIN PRICE / PRICE (show in system) / SERVICE POINTS (updates treatment prices and points)</li>
            <li><b>History</b> (shown on each client, read-only): Sales Detailed, Payment Detailed, Customer Redemption, Service Activity by Customer, Appointments Detailed, Customer Manual Transactions, Cross Outlet Service Redemption, Customer Cross Outlet Invoicing, Customer Statement Of Account</li>
            <li><b>Staff:</b> the staff template (<a href="#" onClick={(e) => { e.preventDefault(); download("/imports/staff-template", "Seduisant_Staff_Template.xlsx").catch(setErr); }}>download it here</a>)</li>
          </ul>
          Clients are matched by membership number, so you can import again later with newer reports: nothing is duplicated.
          <br /><b>Updating with newer reports:</b> history, Customer Creation, Credit Voucher and Cash Wallet reports can cover just a date range (for example the last two weeks); only those dates and clients are updated and everything older is kept.
          Treatment and product balances (Service Value Owed, Product Owed, Pending Redemption) must be exported <b>from beginning</b>, because a date range leaves out sessions used from older packages.
          A big import takes a few minutes; keep this page open.
        </div>
        <div className="row" style={{ gap: 8, marginTop: 12 }}>
          <input type="file" multiple accept=".csv,.xlsx" onChange={(e) => { setFiles(Array.from(e.target.files || [])); setResult(null); setErr(null); }} />
          <button className="btn" disabled={!files.length || busy} onClick={() => send(true)}>{busy ? stage || "Uploading…" : `Check ${files.length || ""} file${files.length === 1 ? "" : "s"}`}</button>
        </div>
        <ErrorText error={err} />
      </div>
      {result && (
        <div className="card" style={{ maxWidth: 760 }}>
          <div className="row"><b className="grow">{result.dry_run ? "Preview, nothing saved yet" : "Imported"}</b>
            <Badge tone={result.dry_run ? "bronze" : "green"}>{nFiles} file{nFiles > 1 ? "s" : ""}{nFiles !== result.reports.length && ` in ${result.reports.length} steps`}</Badge></div>
          {result.reports.map((r: any, i: number) => (
            <div key={i} style={{ borderTop: "1px solid #eee", marginTop: 12, paddingTop: 12 }}>
              <div className="row"><b className="grow">{i + 1}. {r.label}</b><span className="small muted">{String(r.filename || "").split(" + ").join(" and ")}{String(r.filename || "").includes(" + ") && " (read together)"}</span></div>
              <div className="row" style={{ gap: 24, margin: "8px 0", flexWrap: "wrap" }}>
                <div><div className="small muted">New</div><b>{r.created}</b></div>
                <div><div className="small muted">Updated</div><b>{r.updated}</b></div>
                <div><div className="small muted">Skipped</div><b>{r.skipped}</b></div>
                {Object.entries(r.summary || {}).map(([k, v]) => <div key={k}><div className="small muted">{k.replace(/_/g, " ")}</div><b>{showValue(v)}</b></div>)}
              </div>
              {r.problems?.length > 0 && <ul className="small" style={{ color: "#A4452C" }}>{r.problems.map((p: string, j: number) => <li key={j}>{p}</li>)}</ul>}
              {r.notes?.map((n: string, j: number) => <div key={j} className="note small">{n}</div>)}
              {r.passwords?.length > 0 && <><h3 className="b" style={{ fontFamily: "Inter" }}>Temporary passwords (shown once, give each person theirs privately)</h3>
                <table className="t"><tbody>{r.passwords.map((p: any) => <tr key={p.phone}><td>{p.name}</td><td>{p.phone}</td><td><code>{p.temporary_password}</code></td></tr>)}</tbody></table></>}
            </div>
          ))}
          {result.dry_run && <div style={{ marginTop: 12 }}>
            {problems > 0 && <div className="small" style={{ color: "#A4452C", marginBottom: 8 }}>{problems} row{problems > 1 ? "s" : ""} will be skipped. Fix them in the file and check again, or import without them.</div>}
            <button className="btn primary" disabled={busy} onClick={() => send(false)}>{busy ? stage || "Uploading…" : "Import all"}</button></div>}
        </div>
      )}
    </Page>
  );
}
