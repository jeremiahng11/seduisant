import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, RefreshCw, Send } from "lucide-react";
import { api, fmtDateTime, isoDate, list, rm, LOC } from "../api";
import { Badge, ErrorText, Field, Kpi, matches, Modal, Page, SearchBox } from "../components/ui";

const STATUS: Record<string, [string, string]> = {
  SUBMITTED: ["amber", "LHDN checking"], VALID: ["green", "validated"], INVALID: ["red", "invalid"],
  REJECTED: ["red", "not accepted"], CANCELLED: ["grey", "cancelled"], FAILED: ["red", "couldn't send"],
};
export const EStatus = ({ s }: { s: string }) => <Badge tone={(STATUS[s] || ["grey"])[0]}>{(STATUS[s] || ["", s])[1]}</Badge>;

/* ---------------- e-Invoice (LHDN MyInvois) ---------------- */
export function EInvoices() {
  const qc = useQueryClient();
  const { data: st } = useQuery({ queryKey: ["einv-status"], queryFn: () => api("/einvoice/status") });
  const [docFind, setDocFind] = useState("");
  const { data: docs = [] } = useQuery({ queryKey: ["einv-docs"], queryFn: () => list("/einvoices?limit=200") });
  const [err, setErr] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const [company, setCompany] = useState(false);
  const [cancel, setCancel] = useState<any>(null);
  const [open, setOpen] = useState<any>(null);
  const refresh = () => { qc.invalidateQueries({ queryKey: ["einv-docs"] }); qc.invalidateQueries({ queryKey: ["einv-status"] }); };
  const act = async (fn: () => Promise<any>, ok = "") => { setErr(null); setMsg(""); try { await fn(); if (ok) setMsg(ok); refresh(); } catch (e) { setErr(e); } };
  if (!st) return null;
  const ready = st.connected && !st.supplier_missing.length;
  return (
    <Page title="e-Invoice (LHDN)" sub="Paid sales are reported to LHDN MyInvois: an e-Invoice when a client asks for one, and every other sale in the weekly or monthly consolidated e-Invoice.">
      <ErrorText error={err} />{msg && <div className="note" style={{ marginBottom: 12 }}>{msg}</div>}
      <div className="grid g3" style={{ marginBottom: 16 }}>
        <Kpi label="Environment" value={st.env === "production" ? "Production" : "Sandbox (testing)"} hint={st.portal.replace("https://", "")} tone={st.env === "production" ? "green" : "amber"} />
        <Kpi label="Connection" value={st.connected ? "Client ID set" : "Not connected"} hint={st.connected ? "Use Test connection to check it" : "Add the Client ID and Secret on the server"} tone={st.connected ? "green" : "red"} />
        <Kpi label="Document version" value={st.version} hint={st.signing ? "Signed with your digital certificate" : "Unsigned — add a certificate for 1.1"} />
      </div>
      <div className="grid g2" style={{ marginBottom: 16, alignItems: "start" }}>
        <div className="card">
          <div className="card-head"><h3>Company details on e-Invoices</h3><button className="btn sm" onClick={() => setCompany(true)}>Edit</button></div>
          {st.supplier_missing.length ? <div className="error">Still needed: {st.supplier_missing.join(", ")}</div> : null}
          <div className="small" style={{ lineHeight: 1.7 }}>
            <b>{st.supplier.name || "—"}</b><br />TIN {st.supplier.tin || "—"} · BRN {st.supplier.brn || "—"} · SST {st.supplier.sst || "NA"}<br />
            MSIC {st.supplier.msic} {st.supplier.activity}<br />
            {[st.supplier.address?.line1, st.supplier.address?.city, st.states[st.supplier.address?.state]].filter(Boolean).join(", ") || "No address"}<br />
            {st.supplier.phone} {st.supplier.email}
          </div>
          <div className="row" style={{ marginTop: 10 }}>
            <button className="btn sm" disabled={!st.connected} onClick={() => act(() => api("/einvoice/test", { body: {} }), "Connected to MyInvois — the Client ID and Secret work.")}>Test connection</button>
          </div>
        </div>
        <Consolidate ready={ready} onDone={(t) => { setMsg(t); refresh(); }} onError={setErr} />
      </div>
      <div className="card flush"><div className="card-head"><h3>Documents sent to LHDN</h3>
        <SearchBox value={docFind} onChange={setDocFind} placeholder="Search document, invoice, buyer, UUID, status" width={300} /></div>
        <table className="t">
          <thead><tr><th>Document</th><th>Type</th><th>Buyer / period</th><th className="num">Total</th><th>Status</th><th /></tr></thead>
          <tbody>{docs.filter((d: any) => matches(d, docFind)).map((d: any) => (
            <tr key={d.id}><td className="b">{d.code}<div className="small muted">{fmtDateTime(d.submitted_at || d.created_at)}{d.env === "sandbox" && " · sandbox"}</div></td>
              <td className="small">{d.kind === "CONSOLIDATED" ? `Consolidated · ${d.line_count} receipts` : `For a client · ${d.invoice_codes.join(", ")}`}</td>
              <td className="small">{d.kind === "CONSOLIDATED" ? `${d.period_start} to ${d.period_end}` : <>{d.buyer?.name}<div className="muted">TIN {d.buyer?.tin}</div></>}</td>
              <td className="num">{rm(d.total)}</td>
              <td><EStatus s={d.status} />{d.errors?.length > 0 && <div className="small" style={{ color: "var(--red, #a4452c)" }}>{d.errors[0]}</div>}</td>
              <td><div className="row" style={{ gap: 4, justifyContent: "flex-end", flexWrap: "wrap" }}>
                {d.link && <a className="btn sm" href={d.link} target="_blank" rel="noreferrer"><ExternalLink size={14} />MyInvois</a>}
                {d.status === "SUBMITTED" && <button className="btn sm" onClick={() => act(() => api(`/einvoices/${d.id}/refresh`, { body: {} }))}><RefreshCw size={14} />Check</button>}
                {d.status === "FAILED" && <button className="btn sm" onClick={() => act(() => api(`/einvoices/${d.id}/resend`, { body: {} }))}><Send size={14} />Send again</button>}
                {d.errors?.length > 1 && <button className="btn sm" onClick={() => setOpen(d)}>Why</button>}
                {d.can_cancel && <button className="btn sm" onClick={() => setCancel(d)}>Cancel</button>}
              </div></td></tr>))}
            {!docs.length && <tr><td className="empty" colSpan={6}>Nothing sent yet</td></tr>}</tbody></table></div>
      <div className="small muted" style={{ marginTop: 10 }}>A validated e-Invoice can be cancelled within 72 hours. After that, refunds need a credit or refund note.</div>
      {company && <CompanyForm st={st} onClose={() => { setCompany(false); refresh(); }} />}
      {cancel && <CancelModal doc={cancel} onClose={() => { setCancel(null); refresh(); }} />}
      {open && <Modal title={`What LHDN said · ${open.code}`} onClose={() => setOpen(null)}><ul className="small">{open.errors.map((e: string, k: number) => <li key={k}>{e}</li>)}</ul></Modal>}
    </Page>
  );
}

function Consolidate({ ready, onDone, onError }: { ready: boolean; onDone: (t: string) => void; onError: (e: any) => void }) {
  const d = new Date(); d.setDate(1); d.setMonth(d.getMonth() - 1);
  const lastWeek = new Date(); lastWeek.setDate(lastWeek.getDate() - 7);
  const [mode, setMode] = useState<"month" | "week">("month");
  const [y, setY] = useState(d.getFullYear());
  const [m, setM] = useState(d.getMonth() + 1);
  const [wk, setWk] = useState(isoDate(lastWeek));
  const [busy, setBusy] = useState(false);
  const q = mode === "week" ? `week=${wk}` : `year=${y}&month=${m}`;
  const { data: p, refetch } = useQuery({ queryKey: ["einv-cons", q], queryFn: () => api(`/einvoice/consolidate?${q}`) });
  const period = p ? (p.weekly ? `${p.start} – ${p.end}` : new Date(p.start + "T00:00:00").toLocaleDateString(LOC, { month: "long", year: "numeric" })) : "";
  const send = async () => {
    if (!confirm(`Send the consolidated e-Invoice for ${period}: ${p.count} sales (${rm(p.total)}) to LHDN?`)) return;
    setBusy(true); onError(null);
    try { const r = await api("/einvoice/consolidate", { body: mode === "week" ? { week: wk } : { year: y, month: m } }); onDone(`Sent ${r.documents.length} consolidated e-Invoice(s) for ${period}.`); refetch(); }
    catch (e) { onError(e); } finally { setBusy(false); }
  };
  return (
    <div className="card">
      <div className="card-head"><h3>Consolidated e-Invoice</h3>
        <div className="row" style={{ gap: 6 }}>
          <div className="tabs"><button className={mode === "week" ? "on" : ""} onClick={() => setMode("week")}>Weekly</button><button className={mode === "month" ? "on" : ""} onClick={() => setMode("month")}>Monthly</button></div>
          {mode === "week" ? <input className="input" type="date" value={wk} onChange={(e) => setWk(e.target.value)} title="Any day in the week" />
            : <><select className="input" value={m} onChange={(e) => setM(Number(e.target.value))}>{Array.from({ length: 12 }, (_, i) => <option key={i} value={i + 1}>{new Date(2000, i, 1).toLocaleString(LOC, { month: "short" })}</option>)}</select>
              <input className="input" style={{ width: 80 }} type="number" value={y} onChange={(e) => setY(Number(e.target.value))} /></>}
        </div></div>
      {p && <>
        <div className="small" style={{ lineHeight: 1.7 }}>
          <b>{period}</b>{p.weekly && " (Monday–Sunday, kept within the month)"}<br />
          <b>{p.count}</b> paid sales not yet reported · <b>{rm(p.total)}</b><br />
          {p.individual} sale(s) already have their own e-Invoice · {p.already_sent} consolidated document(s) already sent for this period<br />
          Send by <b>{p.deadline}</b> (7 days after the period ends). Sending weekly is fine; the month then only picks up what's left.
        </div>
        {p.over_limit?.length > 0 && <div className="error" style={{ marginTop: 8 }}>
          {p.over_limit.length} sale(s) above RM10,000 can't go in the consolidated e-Invoice. Send each its own e-Invoice from Sales &amp; Invoices: {p.over_limit.map((x: any) => `${x.code} (${x.client}, ${rm(x.total)})`).join(", ")}</div>}
        <button className="btn p" style={{ marginTop: 10 }} disabled={!ready || busy || !p.count || !p.period_over} onClick={send}>
          {busy ? "Sending…" : !p.period_over ? `Available after the ${p.weekly ? "week" : "month"} ends` : `Send to LHDN (${p.document_count} document${p.document_count === 1 ? "" : "s"})`}</button>
      </>}
    </div>
  );
}

function CompanyForm({ st, onClose }: { st: any; onClose: () => void }) {
  const [f, setF] = useState<any>({ ...st.supplier, address: { ...(st.supplier.address || {}) } });
  const [err, setErr] = useState<any>(null);
  const set = (k: string, v: string) => setF({ ...f, [k]: v });
  const setA = (k: string, v: string) => setF({ ...f, address: { ...f.address, [k]: v } });
  const save = async () => { setErr(null); try { await api("/einvoice/company", { method: "PUT", body: f }); onClose(); } catch (e) { setErr(e); } };
  const inp = (k: string, label: string, ph = "") => <Field label={label}><input className="input" value={f[k] || ""} placeholder={ph} onChange={(e) => set(k, e.target.value)} /></Field>;
  return (
    <Modal title="Company details on e-Invoices" onClose={onClose}>
      <div className="small muted">These appear as the supplier on every e-Invoice. Use the details registered with LHDN and SSM.</div>
      {inp("name", "Registered company name")}
      <div className="grid g2">{inp("tin", "Tax number (TIN)", "C12345678090")}{inp("brn", "Business registration no. (SSM)", "202001234567")}</div>
      <div className="grid g2">{inp("sst", "SST registration no.", "Leave blank if not registered")}{inp("msic", "MSIC code", "96020")}</div>
      {inp("activity", "Business activity")}
      {inp("phone", "Phone", "+60312345678")}{inp("email", "Email")}
      <Field label="Address"><input className="input" value={f.address.line1 || ""} onChange={(e) => setA("line1", e.target.value)} /></Field>
      <input className="input" value={f.address.line2 || ""} placeholder="Address line 2" onChange={(e) => setA("line2", e.target.value)} />
      <div className="grid g3">
        <Field label="City"><input className="input" value={f.address.city || ""} onChange={(e) => setA("city", e.target.value)} /></Field>
        <Field label="Postcode"><input className="input" value={f.address.postcode || ""} onChange={(e) => setA("postcode", e.target.value)} /></Field>
        <Field label="State"><select className="input" value={f.address.state || ""} onChange={(e) => setA("state", e.target.value)}><option value="">Choose…</option>{Object.entries(st.states).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></Field>
      </div>
      <ErrorText error={err} />
      <button className="btn p" onClick={save}>Save</button>
    </Modal>
  );
}

function CancelModal({ doc, onClose }: { doc: any; onClose: () => void }) {
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<any>(null);
  const go = async () => { setErr(null); try { await api(`/einvoices/${doc.id}/cancel`, { body: { reason } }); onClose(); } catch (e) { setErr(e); } };
  return (
    <Modal title={`Cancel e-Invoice ${doc.code}`} onClose={onClose}>
      <div className="small">LHDN will mark it cancelled. The buyer is told by LHDN. Only possible within 72 hours of validation.</div>
      <Field label="Reason"><input className="input" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. Wrong buyer details" /></Field>
      <ErrorText error={err} />
      <button className="btn p" onClick={go}>Cancel e-Invoice</button>
    </Modal>
  );
}

/* The client asked for an e-Invoice for this paid sale. */
export function IssueEInvoice({ inv, onClose }: { inv: any; onClose: () => void }) {
  const { data: st } = useQuery({ queryKey: ["einv-status"], queryFn: () => api("/einvoice/status") });
  const [b, setB] = useState<any>({ name: inv.client_name || "", id_type: "NRIC", id_value: "", tin: "", phone: "", email: "", address: { line1: "", city: "", postcode: "", state: "" } });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const [done, setDone] = useState<any>(null);
  const set = (k: string, v: string) => setB({ ...b, [k]: v });
  const setA = (k: string, v: string) => setB({ ...b, address: { ...b.address, [k]: v } });
  const go = async () => { setErr(null); setBusy(true); try { setDone(await api(`/invoices/${inv.id}/einvoice`, { body: { buyer: b } })); } catch (e) { setErr(e); } finally { setBusy(false); } };
  if (done) return (
    <Modal title={`e-Invoice · ${inv.code}`} onClose={onClose}>
      <div><EStatus s={done.status} /></div>
      {done.status === "VALID" && <div className="small">LHDN validated it. The invoice PDF now carries the LHDN QR code. {done.link && <a href={done.link} target="_blank" rel="noreferrer">Open on MyInvois</a>}</div>}
      {done.status === "SUBMITTED" && <div className="small">Sent. LHDN is still checking it; the status updates by itself within a few minutes.</div>}
      {done.errors?.length > 0 && <ul className="small">{done.errors.map((e: string, k: number) => <li key={k}>{e}</li>)}</ul>}
      <button className="btn p" onClick={onClose}>Done</button>
    </Modal>
  );
  return (
    <Modal title={`e-Invoice for ${inv.code} · ${rm(inv.total)}`} onClose={onClose}>
      <div className="small muted">Only when the client asks for one. Fill in her details exactly as registered with LHDN. Without a request, the sale goes into the monthly consolidated e-Invoice.</div>
      <Field label="Name (as on MyKad, passport or company registration)"><input className="input" value={b.name} onChange={(e) => set("name", e.target.value)} /></Field>
      <div className="grid g2">
        <Field label="ID type"><select className="input" value={b.id_type} onChange={(e) => set("id_type", e.target.value)}>
          <option value="NRIC">MyKad (NRIC)</option><option value="PASSPORT">Passport</option><option value="BRN">Company (BRN)</option><option value="ARMY">Army no.</option></select></Field>
        <Field label="ID number"><input className="input" value={b.id_value} onChange={(e) => set("id_value", e.target.value)} /></Field>
      </div>
      <Field label="Tax number (TIN) — leave blank if she doesn't have one"><input className="input" value={b.tin} placeholder="IG12345678090" onChange={(e) => set("tin", e.target.value)} /></Field>
      <div className="grid g2">
        <Field label="Phone"><input className="input" value={b.phone} onChange={(e) => set("phone", e.target.value)} /></Field>
        <Field label="Email (LHDN sends her the e-Invoice)"><input className="input" value={b.email} onChange={(e) => set("email", e.target.value)} /></Field>
      </div>
      <Field label="Address"><input className="input" value={b.address.line1} onChange={(e) => setA("line1", e.target.value)} /></Field>
      <div className="grid g3">
        <Field label="City"><input className="input" value={b.address.city} onChange={(e) => setA("city", e.target.value)} /></Field>
        <Field label="Postcode"><input className="input" value={b.address.postcode} onChange={(e) => setA("postcode", e.target.value)} /></Field>
        <Field label="State"><select className="input" value={b.address.state} onChange={(e) => setA("state", e.target.value)}><option value="">Choose…</option>{st && Object.entries(st.states).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></Field>
      </div>
      <ErrorText error={err} />
      <button className="btn p" disabled={busy} onClick={go}>{busy ? "Sending to LHDN…" : "Send e-Invoice to LHDN"}</button>
    </Modal>
  );
}
