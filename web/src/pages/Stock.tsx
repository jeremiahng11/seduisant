import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, fmtDateTime, list } from "../api";
import { useAuth } from "../auth";
import { Badge, ErrorText, Field, Modal, Page } from "../components/ui";

const KINDS: [string, string, string][] = [
  ["IN", "Stock in", "Received from supplier or HQ"],
  ["TRANSFER", "Transfer", "Send to another outlet"],
  ["CONSUME", "Used in treatments", "Cabin / back-bar use"],
  ["OUT", "Stock out", "Returned, expired or damaged"],
  ["ADJUST", "Stock count", "Set the counted figure"],
];

export function Stock() {
  const { me, can } = useAuth();
  const all = can("reports.group", "bookings.all", "catalog.manage");
  const qc = useQueryClient();
  const [tab, setTab] = useState<"balance" | "moves">("balance");
  const [outlet, setOutlet] = useState<any>(all ? "" : me?.outlet || "");
  const [q, setQ] = useState("");
  const [low, setLow] = useState(false);
  const [rec, setRec] = useState<any>(null);
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  const qs = new URLSearchParams({ ...(outlet ? { outlet: String(outlet) } : {}), ...(q.trim() ? { q: q.trim() } : {}), ...(low ? { low: "1" } : {}) });
  const { data: rows = [], isLoading } = useQuery({ queryKey: ["stock", outlet, q, low], queryFn: () => api(`/stock?${qs}`) });
  const { data: moves = [] } = useQuery({ queryKey: ["stock-moves", outlet], enabled: tab === "moves", queryFn: () => api(`/stock/movements${outlet ? `?outlet=${outlet}` : ""}`) });
  const canMove = can("stock.manage");
  const setLevel = async (r: any) => {
    const v = prompt(`Reorder level for ${r.name} at ${r.outlet_name}`, String(r.reorder_level));
    if (v == null) return;
    try { await api(`/stock/${r.id}`, { method: "PATCH", body: { reorder_level: Number(v) } }); qc.invalidateQueries({ queryKey: ["stock"] }); } catch (e: any) { alert(e.message || e); }
  };
  return (
    <Page title="Stock" sub="What each outlet holds. Sales over the counter and products clients collect leave stock automatically."
      actions={canMove ? <button className="btn p" onClick={() => setRec({ kind: "IN" })}>Record stock change</button> : undefined}>
      <div className="row wrap" style={{ marginBottom: 12 }}>
        <div className="tabs"><button className={tab === "balance" ? "on" : ""} onClick={() => setTab("balance")}>Balances</button>
          <button className={tab === "moves" ? "on" : ""} onClick={() => setTab("moves")}>Movements</button></div>
        {all && <select className="input" style={{ width: 220 }} value={outlet} onChange={(e) => setOutlet(e.target.value)}>
          <option value="">All outlets</option>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>}
        {tab === "balance" && <><input className="input" style={{ width: 220 }} placeholder="Search product" value={q} onChange={(e) => setQ(e.target.value)} />
          <label className="row small"><input type="checkbox" checked={low} onChange={(e) => setLow(e.target.checked)} /> Low stock only</label></>}
      </div>
      {tab === "balance" ? <div className="card flush"><table className="t">
        <thead><tr><th>Product</th><th>Outlet</th><th className="num">In stock</th><th className="num">Reorder at</th><th></th></tr></thead>
        <tbody>
          {isLoading && <tr><td className="empty" colSpan={5}>Loading…</td></tr>}
          {!isLoading && !rows.length && <tr><td className="empty" colSpan={5}>No stock recorded yet. Use “Record stock change” → Stock in.</td></tr>}
          {rows.map((r: any) => <tr key={r.id}>
            <td><b>{r.name}</b> <span className="muted small">{r.sku}{r.cabin ? " · cabin" : ""}</span></td><td>{r.outlet_name}</td>
            <td className="num b">{r.quantity} {r.low && <Badge tone="red">Low</Badge>}</td>
            <td className="num">{canMove ? <button className="btn sm" onClick={() => setLevel(r)}>{r.reorder_level}</button> : r.reorder_level}</td>
            <td className="num">{canMove && <button className="btn sm" onClick={() => setRec({ kind: "IN", product: { id: r.product, name: r.name }, outlet: r.outlet })}>Record…</button>}</td>
          </tr>)}
        </tbody></table></div>
        : <div className="card flush"><table className="t">
          <thead><tr><th>When</th><th>Product</th><th>Outlet</th><th>What</th><th className="num">Qty</th><th className="num">Balance</th><th>Ref / note</th><th>By</th></tr></thead>
          <tbody>
            {!moves.length && <tr><td className="empty" colSpan={8}>No stock movements yet.</td></tr>}
            {moves.map((m: any) => <tr key={m.id}>
              <td className="small">{fmtDateTime(m.at)}</td><td>{m.name}</td><td>{m.outlet_name}</td>
              <td>{m.kind_label}{m.other_outlet ? ` (${m.kind === "TRANSFER_OUT" ? "to" : "from"} ${m.other_outlet})` : ""}</td>
              <td className="num b" style={{ color: m.quantity < 0 ? "#A4452C" : undefined }}>{m.quantity > 0 ? `+${m.quantity}` : m.quantity}</td>
              <td className="num">{m.balance}</td><td className="small">{[m.reference, m.note].filter(Boolean).join(" · ")}</td><td className="small">{m.by}</td>
            </tr>)}
          </tbody></table></div>}
      {rec && <Record init={rec} outlets={outlets} all={all} defOutlet={outlet || me?.outlet} onClose={() => { setRec(null); qc.invalidateQueries({ queryKey: ["stock"] }); qc.invalidateQueries({ queryKey: ["stock-moves"] }); }} />}
    </Page>
  );
}

function Record({ init, outlets, all, defOutlet, onClose }: any) {
  const [f, setF] = useState<any>({ qty: 1, count: "", reference: "", note: "", unit_cost: "", to_outlet: "", outlet: init.outlet || defOutlet || "", ...init });
  const [pq, setPq] = useState("");
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const { data: found = [] } = useQuery({ queryKey: ["stock-pick", pq], enabled: pq.trim().length >= 2,
    queryFn: () => list(`/products?limit=10&q=${encodeURIComponent(pq.trim())}`) });
  const save = async () => {
    setErr(null); setBusy(true);
    try {
      await api("/stock/record", { body: { product: f.product.id, outlet: f.outlet, kind: f.kind, qty: f.qty, count: f.count === "" ? undefined : f.count,
        to_outlet: f.to_outlet || undefined, reference: f.reference, note: f.note, unit_cost: f.unit_cost || undefined } });
      onClose();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Modal title="Record stock change" onClose={onClose}>
      <div className="col">
        <div className="tabs wrap">{KINDS.map(([k, label]) => <button key={k} className={f.kind === k ? "on" : ""} onClick={() => setF({ ...f, kind: k })}>{label}</button>)}</div>
        <span className="small muted">{KINDS.find((k) => k[0] === f.kind)?.[2]}</span>
        {!f.product ? <>
          <input className="input" placeholder="Search product" value={pq} onChange={(e) => setPq(e.target.value)} autoFocus />
          {found.map((p: any) => <button key={p.id} className="btn" style={{ justifyContent: "space-between" }} onClick={() => setF({ ...f, product: p })}><span>{p.name}</span><span className="muted small">{p.sku}</span></button>)}
        </> : <div className="row"><b className="grow">{f.product.name}</b><button className="btn sm" onClick={() => setF({ ...f, product: null })}>Change</button></div>}
        <div className="row wrap">
          <Field label={f.kind === "TRANSFER" ? "From outlet" : "Outlet"}><select className="input" value={f.outlet} disabled={!all} onChange={(e) => setF({ ...f, outlet: e.target.value })}>
            <option value="">Choose…</option>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
          {f.kind === "TRANSFER" && <Field label="To outlet"><select className="input" value={f.to_outlet} onChange={(e) => setF({ ...f, to_outlet: e.target.value })}>
            <option value="">Choose…</option>{outlets.filter((o: any) => String(o.id) !== String(f.outlet)).map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>}
          {f.kind === "ADJUST" ? <Field label="Counted"><input className="input" type="number" min={0} style={{ width: 100 }} value={f.count} onChange={(e) => setF({ ...f, count: e.target.value })} /></Field>
            : <Field label="Quantity"><input className="input" type="number" min={1} style={{ width: 100 }} value={f.qty} onChange={(e) => setF({ ...f, qty: e.target.value })} /></Field>}
          {f.kind === "IN" && <Field label="Unit cost (optional)"><input className="input" type="number" step="0.01" style={{ width: 120 }} value={f.unit_cost} onChange={(e) => setF({ ...f, unit_cost: e.target.value })} /></Field>}
        </div>
        <Field label={f.kind === "IN" ? "Supplier DO / invoice no." : "Reference (optional)"}><input className="input" value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} /></Field>
        <Field label={["OUT", "ADJUST"].includes(f.kind) ? "Reason (required)" : "Note (optional)"}><input className="input" value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></Field>
        <ErrorText error={err} />
        <div className="row"><button className="btn p" disabled={busy || !f.product || !f.outlet} onClick={save}>Save</button><button className="btn" onClick={onClose}>Cancel</button></div>
      </div>
    </Modal>
  );
}
