import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { api, rm } from "../api";
import { useAuth } from "../auth";
import { useState } from "react";
import { ErrorText, Field, Modal } from "./ui";

/* The payment part of the invoice: pick the payment type (Cash, Credit card, MBB 12MTH, TNGO…), the amount, and
   the details that type needs — card type, bank, trace no. and approval code for cards. "+" splits the payment. */

export type PayLine = { payment_type: string; amount: string; card_type?: string; bank?: string; bank_name?: string;
  ref?: string; approval_code?: string; remarks?: string };

export const CARD_TYPES: [string, string][] = [["VISA", "Visa"], ["MASTER", "Mastercard"], ["AMEX", "American Express"],
  ["UNIONPAY", "UnionPay"], ["JCB", "JCB"], ["MYDEBIT", "MyDebit"], ["OTHER", "Other"]];
const KIND_ORDER = ["CASH", "CARD", "INSTALMENT", "EWALLET", "BANK", "BNPL", "CHEQUE", "OTHER"];
const KIND_GROUP: Record<string, string> = { CASH: "Cash", CARD: "Cards", INSTALMENT: "Card instalment plans", EWALLET: "E-wallets & QR",
  BANK: "Bank transfer / online", BNPL: "Pay later", CHEQUE: "Cheque", OTHER: "Vouchers, points & other" };

export function usePaymentSetup() {
  const { data: types = [] } = useQuery({ queryKey: ["payment-types"], queryFn: () => api("/payment-types"), staleTime: 60_000 });
  const { data: banks = [] } = useQuery({ queryKey: ["banks"], queryFn: () => api("/banks"), staleTime: 60_000 });
  return { types: types as any[], banks: banks as any[] };
}

export const newLine = (types: any[], amount = ""): PayLine => {
  const cash = types.find((t) => t.kind === "CASH");
  return { payment_type: cash ? String(cash.id) : "", amount };
};

/* What's still missing on a line, or "" when it can be submitted. */
export function lineProblem(l: PayLine, types: any[]) {
  const t = types.find((x) => String(x.id) === String(l.payment_type));
  if (!t) return "Choose the payment type";
  if (!(Number(l.amount) > 0)) return `${t.name}: enter the amount`;
  if (t.card_details && !l.card_type) return `${t.name}: choose the card type`;
  if ((t.card_details || t.kind === "CHEQUE") && !l.bank && !(l.bank_name || "").trim() && !t.bank) return `${t.name}: choose the bank`;
  return "";
}

export const toBody = (lines: PayLine[]) => lines.map((l) => ({ ...l, bank: l.bank && l.bank !== "other" ? Number(l.bank) : undefined,
  bank_name: l.bank === "other" ? (l.bank_name || "").trim() : undefined, payment_type: Number(l.payment_type) }));

export function PaymentLines({ lines, onChange, balance, split = true, hideAmount = false }: {
  lines: PayLine[]; onChange: (l: PayLine[]) => void; balance: number; split?: boolean; hideAmount?: boolean }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const { types, banks } = usePaymentSetup();
  const set = (i: number, patch: Partial<PayLine>) => onChange(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const used = lines.reduce((a, l) => a + (Number(l.amount) || 0), 0);
  const left = Math.round((balance - used) * 100) / 100;
  const groups = KIND_ORDER.map((k) => [k, types.filter((t) => t.kind === k)] as [string, any[]]).filter(([, ts]) => ts.length);
  const saveBank = async (i: number, name: string) => {
    try { const b = await api("/banks", { body: { name } }); await qc.invalidateQueries({ queryKey: ["banks"] }); set(i, { bank: String(b.id), bank_name: "" }); }
    catch (e: any) { alert(e?.message || "Couldn't add the bank"); }
  };
  return (
    <div className="col" style={{ gap: 10 }}>
      {lines.map((l, i) => {
        const t = types.find((x) => String(x.id) === String(l.payment_type));
        const card = t?.card_details, cheque = t?.kind === "CHEQUE", refKind = t && ["EWALLET", "BANK", "BNPL"].includes(t.kind);
        return (
          <div key={i} className="card" style={{ padding: 12, background: "var(--blush, #faf6f2)" }}>
            <div className="row" style={{ gap: 8, alignItems: "flex-end" }}>
              <Field label={lines.length > 1 ? `Payment ${i + 1}` : "Payment type"}>
                <select className="input" value={l.payment_type} onChange={(e) => set(i, { payment_type: e.target.value, card_type: "", bank: "", bank_name: "" })} style={{ minWidth: 200 }}>
                  <option value="">Choose…</option>
                  {groups.map(([k, ts]) => <optgroup key={k} label={KIND_GROUP[k]}>{ts.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</optgroup>)}
                </select></Field>
              {!hideAmount && <Field label="Amount"><input className="input" type="number" step="0.01" min={0.01} value={l.amount} placeholder="0.00"
                onChange={(e) => set(i, { amount: e.target.value })} style={{ width: 130 }} /></Field>}
              {lines.length > 1 && <button type="button" className="btn ghost sm" aria-label="Remove" onClick={() => onChange(lines.filter((_, j) => j !== i))}><Trash2 size={14} /></button>}
            </div>
            {t?.months && <div className="small muted" style={{ marginTop: 4 }}>{t.months}-month instalment{t.bank_name ? ` · ${t.bank_name}` : ""}</div>}
            {(card || cheque) && <div className="grid g2" style={{ marginTop: 8 }}>
              {card && <Field label="Card type"><select className="input" value={l.card_type || ""} onChange={(e) => set(i, { card_type: e.target.value })}>
                <option value="">Please choose…</option>{CARD_TYPES.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>}
              <Field label="Bank"><select className="input" value={l.bank || (t?.bank && !l.bank_name ? String(t.bank) : "")} onChange={(e) => set(i, { bank: e.target.value })}>
                <option value="">Please choose…</option>{banks.map((b: any) => <option key={b.id} value={b.id}>{b.name}</option>)}
                <option value="other">Other bank (type it)…</option></select></Field>
              {l.bank === "other" && <Field label="Bank name"><div className="row" style={{ gap: 6 }}>
                <input className="input" value={l.bank_name || ""} onChange={(e) => set(i, { bank_name: e.target.value })} placeholder="e.g. Bank of China" />
                {can("payments.setup") && (l.bank_name || "").trim() && <button type="button" className="btn sm" onClick={() => saveBank(i, (l.bank_name || "").trim())}>Add to list</button>}</div></Field>}
              <Field label={cheque ? "Cheque no." : "Trace no."}><input className="input" value={l.ref || ""} onChange={(e) => set(i, { ref: e.target.value })} placeholder="e.g. 888888" /></Field>
              {card && <Field label="Approval code"><input className="input" value={l.approval_code || ""} onChange={(e) => set(i, { approval_code: e.target.value })} placeholder="e.g. 888888" /></Field>}
            </div>}
            {refKind && <div style={{ marginTop: 8 }}><Field label="Reference (optional)"><input className="input" value={l.ref || ""} onChange={(e) => set(i, { ref: e.target.value })} placeholder="Transaction / approval no." /></Field></div>}
            {t && !card && !cheque && !refKind && <div style={{ marginTop: 8 }}><Field label="Remarks (optional)"><input className="input" value={l.remarks || ""} onChange={(e) => set(i, { remarks: e.target.value })} placeholder={t.kind === "OTHER" ? "e.g. voucher no." : "Add remarks"} /></Field></div>}
          </div>);
      })}
      {split && <div className="row" style={{ gap: 8 }}>
        <button type="button" className="btn ghost sm" onClick={() => onChange([...lines, newLine(types, left > 0 ? left.toFixed(2) : "")])}><Plus size={14} /> Add another payment (split)</button>
        {lines.length > 1 && <span className="small muted">Total {rm(used)}{left > 0 ? ` · ${rm(left)} left` : left < 0 ? ` · ${rm(-left)} too much` : ""}</span>}</div>}
    </div>
  );
}

/* Correct how a completed payment was made (e.g. keyed as Cash, was Visa). Amount, invoice number and commission
   stay; a reason is required and every change is kept (original → new, who, when). */
export function ChangePaymentMethod({ invoiceId, paymentId, onClose }: { invoiceId: number; paymentId: number; onClose: (changed: boolean) => void }) {
  const qc = useQueryClient();
  const { types } = usePaymentSetup();
  const { data: inv } = useQuery({ queryKey: ["invoice", invoiceId], queryFn: () => api(`/invoices/${invoiceId}`) });
  const { data: hist = [] } = useQuery({ queryKey: ["payment-changes", invoiceId], queryFn: () => api(`/invoices/${invoiceId}/payment-changes`) });
  const p = inv?.payments?.find((x: any) => x.id === paymentId);
  const [lines, setLines] = useState<PayLine[] | null>(null);
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  if (p && lines === null && types.length) setLines([{ payment_type: p.payment_type ? String(p.payment_type) : String(types.find((t) => t.kind === p.method_code)?.id || ""), amount: p.amount,
    card_type: p.card_type || "", bank: p.bank ? String(p.bank) : "", bank_name: "", ref: p.trace || "", approval_code: p.approval_code || "", remarks: p.remarks || "" }]);
  const problem = lines ? lineProblem(lines[0], types) : "";
  const save = async () => {
    if (!lines) return;
    setErr(null); setBusy(true);
    try {
      const { amount: _a, ...body } = toBody(lines)[0] as any;
      await api(`/invoices/${invoiceId}/payments/${paymentId}/method`, { body: { ...body, reason } });
      ["transactions", "invoices", "invoice", "payment-changes", "client-bills"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
      onClose(true);
    } catch (e: any) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Modal title="Edit payment method" onClose={() => onClose(false)}>
        {!p ? <div className="muted small">Loading…</div> : !p.editable ? <div className="note small">This {p.method} payment used her balance or was paid online, so its method can't be changed here. Refund it and take the payment again.</div> : <>
          <div className="small"><b>{inv.code}</b> · {rm(p.amount)} · now <b>{p.details}</b></div>
          <div className="small muted">The invoice number, amount and staff commission stay the same. Reports update straight away.</div>
          {lines && <PaymentLines lines={lines} onChange={setLines} balance={Number(p.amount)} split={false} hideAmount />}
          <Field label="Reason (required)"><input className="input" value={reason} placeholder="e.g. Keyed as cash; card slip shows Visa" onChange={(e) => setReason(e.target.value)} /></Field>
          {problem && <div className="small muted">{problem}</div>}
          <ErrorText error={err} />
          <div><button className="btn p" disabled={busy || !!problem || reason.trim().length < 3} onClick={save}>Save change</button></div>
        </>}
        {hist.length > 0 && <><h4 style={{ margin: "12px 0 4px" }}>Changes on this invoice</h4>
          <table className="t small"><thead><tr><th>When</th><th>Original</th><th>Changed to</th><th>Reason</th><th>By</th></tr></thead>
            <tbody>{hist.map((h: any) => <tr key={h.id}><td>{new Date(h.at).toLocaleString()}</td><td>{h.before}</td><td>{h.after}</td><td>{h.reason}</td><td>{h.by}</td></tr>)}</tbody></table></>}
    </Modal>
  );
}
