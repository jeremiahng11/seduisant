import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmtDateTime, list, rm } from "../api";
import { Badge, ErrorText, Field, Modal } from "./ui";

/** Manual balance adjustment on a client (HQ / admin or staff given the feature). No invoice: sales,
 *  collections and commission are not affected. Every change keeps a history line. */
export function BalanceAdjustments({ clientId, name }: { clientId: number; name: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button className="btn" onClick={() => setOpen(true)}>Manual adjustment…</button>
      {open && <AdjustModal clientId={clientId} name={name} onClose={() => setOpen(false)} />}
    </>
  );
}

const KINDS: Record<string, string> = { SESSIONS: "Sessions left", VALUE: "Treatment balance value", NEW: "Add missing treatment / package",
  VOUCHER: "Credit voucher balance", WALLET: "Wallet balance" };

function AdjustModal({ clientId, name, onClose }: { clientId: number; name: string; onClose: () => void }) {
  const qc = useQueryClient();
  const key = ["adjust", clientId];
  const { data } = useQuery({ queryKey: key, queryFn: () => api(`/clients/${clientId}/adjustments`) });
  const [f, setF] = useState<any>({ kind: "SESSIONS", balance: "", value: "", reason: "", service: "", package: "", sessions: "", expires: "" });
  const [q, setQ] = useState("");
  const [pick, setPick] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const { data: found = [] } = useQuery({ queryKey: ["adj-find", q], enabled: f.kind === "NEW" && q.trim().length >= 2,
    queryFn: async () => [...(await list(`/packages?q=${encodeURIComponent(q)}&limit=10`)).map((p: any) => ({ ...p, t: "package" })),
      ...(await list(`/services?q=${encodeURIComponent(q)}&limit=10`)).map((s: any) => ({ ...s, t: "service" }))] });
  const bals: any[] = data?.balances || [];
  const bal = bals.find((b) => String(b.id) === String(f.balance));
  const current = f.kind === "WALLET" ? rm(data?.wallet) : f.kind === "VOUCHER" ? rm(data?.voucher)
    : bal ? (f.kind === "SESSIONS" ? `${bal.sessions_left} sessions` : rm(bal.value)) : "—";
  const set = (k: string, v: any) => setF({ ...f, [k]: v });
  const submit = async () => {
    setErr(null);
    const body: any = { kind: f.kind, reason: f.reason };
    if (f.kind === "NEW") Object.assign(body, pick?.t === "package" ? { package: pick.id } : { service: pick?.id }, { sessions: f.sessions, value: f.value || 0, expires: f.expires || null });
    else Object.assign(body, { value: f.value, balance: f.balance || undefined });
    if (!confirm(`${KINDS[f.kind]}${f.kind === "NEW" ? `: ${pick?.name || ""}` : `: ${current} → ${f.value}`}\nReason: ${f.reason}\n\nSave this adjustment? No invoice is made.`)) return;
    setBusy(true);
    try {
      qc.setQueryData(key, await api(`/clients/${clientId}/adjustments`, { body }));
      qc.invalidateQueries({ queryKey: ["pkgs", clientId] }); qc.invalidateQueries({ queryKey: ["client", clientId] }); qc.invalidateQueries({ queryKey: ["clients"] });
      setF({ ...f, value: "", reason: "", sessions: "", expires: "" }); setPick(null); setQ("");
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const label = (b: any) => `${b.package_name || b.service_name} — ${b.sessions_left}/${b.sessions_total} left${Number(b.value) ? `, ${rm(b.value)}` : ""}${b.reference ? ` · ${b.reference}` : ""}`;
  return (
    <Modal wide title={`Manual adjustment · ${name}`} onClose={onClose}>
      <div className="note small">For records missing or wrong after the migration. <b>No invoice is made</b>, so sales, collections and staff commission don't change. Every adjustment is kept in the history below and the audit trail.</div>
      <div className="row wrap" style={{ gap: 16 }}>
        <span>Wallet <b>{rm(data?.wallet)}</b></span><span>Credit voucher <b>{rm(data?.voucher)}</b> <span className="small muted">(part of the wallet)</span></span>
        <span>Treatments / packages <b>{bals.length}</b></span>
      </div>
      <div className="grid g2">
        <Field label="What to adjust"><select className="input" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value, value: "", balance: "" })}>
          {Object.entries(KINDS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
        {(f.kind === "SESSIONS" || f.kind === "VALUE") && <Field label="Treatment / package"><select className="input" value={f.balance} onChange={(e) => set("balance", e.target.value)}>
          <option value="">Choose…</option>{bals.map((b) => <option key={b.id} value={b.id}>{label(b)}</option>)}</select></Field>}
        {f.kind === "NEW" && <div className="field"><span>Treatment or package</span>
          {pick ? <div className="row" style={{ gap: 6 }}><Badge tone={pick.t === "package" ? "plum" : "bronze"}>{pick.t}</Badge><b className="grow">{pick.name}</b><button className="btn sm" onClick={() => setPick(null)}>Change</button></div>
            : <><input className="input" placeholder="Type a name or code" value={q} onChange={(e) => setQ(e.target.value)} />
              {found.length > 0 && <div className="card flush" style={{ maxHeight: 200, overflow: "auto" }}>{found.map((x: any) => (
                <div key={x.t + x.id} className="row small" style={{ padding: "6px 10px", cursor: "pointer", gap: 6 }} onClick={() => { setPick(x); if (x.t === "package" && x.sessions) set("sessions", String(x.sessions)); }}>
                  <Badge tone={x.t === "package" ? "plum" : "bronze"}>{x.t}</Badge><span className="grow">{x.name}</span><span className="muted">{x.sku}</span></div>))}</div>}</>}
        </div>}
      </div>
      {f.kind !== "NEW" ? <div className="grid g2">
        <Field label="Current">{<div className="input" style={{ background: "var(--bg2, #F7F3F0)" }}>{current}</div>}</Field>
        <Field label={f.kind === "SESSIONS" ? "Adjust to (sessions left)" : "Adjust to (RM)"}><input className="input" inputMode="decimal" value={f.value} onChange={(e) => set("value", e.target.value)} /></Field>
      </div> : <div className="grid g3">
        <Field label="Sessions"><input className="input" inputMode="numeric" value={f.sessions} onChange={(e) => set("sessions", e.target.value)} /></Field>
        <Field label="Balance value (RM, optional)"><input className="input" inputMode="decimal" value={f.value} onChange={(e) => set("value", e.target.value)} /></Field>
        <Field label="Expires (optional)"><input className="input" type="date" value={f.expires} onChange={(e) => set("expires", e.target.value)} /></Field>
      </div>}
      <Field label="Reason (required)"><input className="input" placeholder="e.g. Missing from old-system migration, per SO#1234" value={f.reason} onChange={(e) => set("reason", e.target.value)} /></Field>
      <ErrorText error={err} />
      <div><button className="btn p" disabled={busy || f.reason.trim().length < 3 || (f.kind === "NEW" ? !pick || !f.sessions : f.value === "" || ((f.kind === "SESSIONS" || f.kind === "VALUE") && !f.balance))} onClick={submit}>Save adjustment</button></div>
      <h3 className="b" style={{ fontFamily: "Inter", marginTop: 8 }}>Adjustment history</h3>
      <table className="t small"><thead><tr><th>Date</th><th>What</th><th>Item</th><th className="num">Original</th><th className="num">Adjusted</th><th>Reason</th><th>By</th></tr></thead>
        <tbody>{(data?.history || []).length === 0 && <tr><td colSpan={7} className="muted">No adjustments yet.</td></tr>}
          {(data?.history || []).map((h: any) => {
            const v = (x: string) => (h.kind === "SESSIONS" || h.kind === "NEW" ? String(Number(x)) : rm(x));
            return <tr key={h.id}><td>{fmtDateTime(h.at)}</td><td>{h.kind_label}</td><td>{h.item}</td><td className="num">{v(h.before)}</td><td className="num b">{v(h.after)}</td><td>{h.reason}</td><td>{h.by_name || "—"}</td></tr>;
          })}</tbody></table>
    </Modal>
  );
}
