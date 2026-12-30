import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { api } from "../api";
import { useAuth } from "../auth";
import { ErrorText, Field, matches, Modal, Page, SearchBox } from "../components/ui";

const KINDS: [string, string][] = [["CASH", "Cash"], ["CARD", "Credit / debit card"], ["INSTALMENT", "Card instalment plan"],
  ["EWALLET", "E-wallet / QR"], ["BANK", "Bank transfer / online"], ["BNPL", "Buy now pay later"], ["CHEQUE", "Cheque"], ["OTHER", "Other (voucher, points…)"]];
const ASKS: Record<string, string> = { CASH: "Remarks", CARD: "Card type, bank, trace no., approval code", INSTALMENT: "Card type, bank, trace no., approval code",
  EWALLET: "Reference", BANK: "Reference", BNPL: "Reference", CHEQUE: "Bank, cheque no.", OTHER: "Remarks" };

function Switch({ on, onChange, disabled }: { on: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return <button type="button" role="switch" aria-checked={on} disabled={disabled} onClick={() => onChange(!on)}
    style={{ width: 42, height: 24, borderRadius: 12, border: "none", cursor: disabled ? "default" : "pointer", position: "relative",
      background: on ? "#3B7A57" : "#cfc8c0", transition: "background .15s" }}>
    <span style={{ position: "absolute", top: 3, left: on ? 21 : 3, width: 18, height: 18, borderRadius: 9, background: "#fff", transition: "left .15s" }} /></button>;
}

export function PaymentSetup() {
  const { can } = useAuth();
  const edit = can("payments.setup");
  const qc = useQueryClient();
  const [find, setFind] = useState("");
  const [err, setErr] = useState<any>(null);
  const [form, setForm] = useState<any>(null);
  const [bankName, setBankName] = useState("");
  const { data: types = [] } = useQuery({ queryKey: ["payment-types", "all"], queryFn: () => api("/payment-types?all=1") });
  const { data: banks = [] } = useQuery({ queryKey: ["banks", "all"], queryFn: () => api("/banks?all=1") });
  const refresh = () => { qc.invalidateQueries({ queryKey: ["payment-types"] }); qc.invalidateQueries({ queryKey: ["banks"] }); };
  const run = async (fn: () => Promise<any>) => { setErr(null); try { await fn(); refresh(); return true; } catch (e) { setErr(e); return false; } };
  const save = async () => {
    const body = { ...form, months: form.months || null, bank: form.bank || null };
    if (await run(() => form.id ? api(`/payment-types/${form.id}`, { method: "PATCH", body }) : api("/payment-types", { body }))) setForm(null);
  };
  return (
    <Page title="Payment types & banks" sub="What staff can choose when a client pays. Switch an option off to hide it from the payment form; payments already taken keep their type.">
      <ErrorText error={err} />
      <div className="row" style={{ gap: 8, marginBottom: 10 }}>
        <SearchBox value={find} onChange={setFind} placeholder="Search payment types" width={240} />
        {edit && <button className="btn p" style={{ marginLeft: "auto" }} onClick={() => setForm({ name: "", kind: "CARD", months: "", bank: "", active: true })}><Plus size={15} /> Add payment type</button>}
      </div>
      <div className="card flush"><table className="t">
        <thead><tr><th>Name</th><th>Kind</th><th>Staff fill in</th><th>Bank</th><th style={{ textAlign: "right" }}>On</th><th /></tr></thead>
        <tbody>{types.filter((t: any) => matches({ n: t.name, k: t.kind_label }, find)).map((t: any) => (
          <tr key={t.id} style={{ opacity: t.active ? 1 : 0.55 }}>
            <td className="b">{t.name}{t.months && <div className="small muted">{t.months} months</div>}</td>
            <td className="small">{t.kind_label}</td><td className="small muted">{ASKS[t.kind]}</td><td className="small">{t.bank_name || "—"}</td>
            <td style={{ textAlign: "right" }}><Switch on={t.active} disabled={!edit} onChange={(v) => run(() => api(`/payment-types/${t.id}`, { method: "PATCH", body: { active: v } }))} /></td>
            <td>{edit && <button className="btn sm ghost" onClick={() => setForm({ ...t, months: t.months || "", bank: t.bank || "" })}>Edit</button>}</td></tr>))}
        </tbody></table></div>

      <h3 className="b" style={{ fontFamily: "Inter", marginTop: 24 }}>Banks</h3>
      <p className="small muted">Listed when a client pays by card or cheque. Staff can also type a bank that isn't listed.</p>
      {edit && <div className="row" style={{ gap: 8, marginBottom: 10 }}>
        <input className="input" value={bankName} onChange={(e) => setBankName(e.target.value)} placeholder="Add a bank, e.g. Bank of China" style={{ width: 280 }} />
        <button className="btn" disabled={!bankName.trim()} onClick={async () => { if (await run(() => api("/banks", { body: { name: bankName.trim() } }))) setBankName(""); }}><Plus size={15} /> Add bank</button></div>}
      <div className="card flush"><table className="t"><tbody>{banks.map((b: any) => (
        <tr key={b.id} style={{ opacity: b.active ? 1 : 0.55 }}><td>{b.name}</td>
          <td style={{ textAlign: "right" }}><Switch on={b.active} disabled={!edit} onChange={(v) => run(() => api(`/banks/${b.id}`, { method: "PATCH", body: { active: v } }))} /></td></tr>))}
      </tbody></table></div>

      {form && <Modal title={form.id ? `Edit ${form.name}` : "Add payment type"} onClose={() => setForm(null)}>
        <div className="col">
          <Field label="Name (as staff see it)"><input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="e.g. HLB 12MTH" /></Field>
          <Field label="Kind"><select className="input" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>{KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
          <span className="small muted">Staff will fill in: {ASKS[form.kind]}.</span>
          {form.kind === "INSTALMENT" || form.kind === "BNPL" ? <Field label="Months"><input className="input" type="number" min={1} value={form.months} onChange={(e) => setForm({ ...form, months: e.target.value })} style={{ width: 100 }} /></Field> : null}
          <Field label="Bank (optional — filled in for staff)"><select className="input" value={form.bank} onChange={(e) => setForm({ ...form, bank: e.target.value })}>
            <option value="">None</option>{banks.map((b: any) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></Field>
          <label className="row small"><input type="checkbox" checked={form.active} onChange={(e) => setForm({ ...form, active: e.target.checked })} /> On (staff can choose it)</label>
          <ErrorText error={err} />
          <div className="row" style={{ gap: 8 }}>
            <button className="btn p" disabled={!form.name.trim()} onClick={save}>Save</button>
            {form.id && !form.used && <button className="btn ghost" onClick={async () => { if (confirm(`Delete ${form.name}?`) && await run(() => api(`/payment-types/${form.id}`, { method: "DELETE" }))) setForm(null); }}>Delete</button>}
          </div>
          <p className="small muted">Changes are kept in the audit trail.</p>
        </div>
      </Modal>}
    </Page>
  );
}
