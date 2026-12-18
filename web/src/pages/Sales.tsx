import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { CURRENCY, api, fmtDateTime, list, rm } from "../api";
import { useAuth } from "../auth";
import { useProtected } from "../components/Layout";
import { Avatar, Badge, Drawer, ErrorText, Field, Page } from "../components/ui";

/* ---------------- Sales, POS & refunds ---------------- */
export function Pos() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [sale, setSale] = useState(false);
  const [refund, setRefund] = useState<any>(null);
  const { data = [] } = useQuery({ queryKey: ["invoices"], queryFn: () => list("/invoices?limit=100") });
  return (
    <Page title="Sales & refunds" sub="Prices are checked against each item's approved range. Refunds need today's outlet PIN, or an HQ admin."
      actions={can("sales.pos") && <button className="btn p" onClick={() => setSale(true)}><Plus size={15} />New sale</button>}>
      <div className="card flush"><table className="t">
        <thead><tr><th>Invoice</th><th>Client</th><th>Outlet</th><th>Items</th><th className="num">Total</th><th className="num">Refunded</th><th>Status</th><th /></tr></thead>
        <tbody>{data.map((i: any) => (
          <tr key={i.id}><td className="b">{i.code}<div className="small muted">{fmtDateTime(i.created_at)} · {i.channel}</div></td><td>{i.client_name || "Walk-in"}</td><td className="small">{i.outlet_name}</td>
            <td className="small">{i.lines.map((l: any) => <div key={l.id}>{l.qty}× {l.name} @ {rm(l.unit_price)} {l.price_status !== "OK" && <Badge tone={l.price_status === "NEEDS_APPROVAL" ? "amber" : "plum"}>{l.price_status.replace("_", " ").toLowerCase()}</Badge>}</div>)}</td>
            <td className="num b">{rm(i.total)}</td><td className="num">{Number(i.refunded) ? rm(i.refunded) : "—"}</td>
            <td><Badge tone={i.status === "PAID" ? "green" : i.status === "NEEDS_APPROVAL" ? "amber" : "grey"}>{i.status.replace("_", " ").toLowerCase()}</Badge></td>
            <td>{i.status === "PAID" && Number(i.refunded) < Number(i.total) && can("refund.direct", "refund.with_pin") && <button className="btn sm" onClick={() => setRefund(i)}>Refund</button>}</td></tr>
        ))}</tbody></table></div>
      {sale && <NewSale onClose={() => { setSale(false); qc.invalidateQueries({ queryKey: ["invoices"] }); }} />}
      {refund && <RefundDrawer inv={refund} onClose={() => { setRefund(null); qc.invalidateQueries({ queryKey: ["invoices"] }); }} />}
    </Page>
  );
}

function NewSale({ onClose }: { onClose: () => void }) {
  const { me } = useAuth();
  const [lines, setLines] = useState<any[]>([]);
  const [err, setErr] = useState<any>(null);
  const [inv, setInv] = useState<any>(null);
  const [client, setClient] = useState<any>(null);
  const [q, setQ] = useState("");
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets"), enabled: !me?.outlet });
  const [pickOutlet, setPickOutlet] = useState<any>("");
  const outlet = me?.outlet || pickOutlet || outlets[0]?.id;
  const { data: found = [] } = useQuery({ queryKey: ["clients", q], enabled: q.length > 1, queryFn: () => list(`/clients?q=${encodeURIComponent(q)}&limit=6`) });
  const { data: packages = [] } = useQuery({ queryKey: ["pkg-all", outlet], queryFn: () => list(`/packages?limit=300${outlet ? `&outlet=${outlet}` : ""}`) });
  const { data: services = [] } = useQuery({ queryKey: ["svc-all", outlet], queryFn: () => list(`/services?limit=300${outlet ? `&outlet=${outlet}` : ""}`) });
  const { data: products = [] } = useQuery({ queryKey: ["prd-all", outlet], queryFn: () => list(`/products?limit=300${outlet ? `&outlet=${outlet}` : ""}`) });
  const { data: promos = [] } = useQuery({ queryKey: ["promos"], queryFn: () => list("/promos") });
  const { data: staff = [] } = useQuery({ queryKey: ["staff", outlet], queryFn: () => list(`/staff?limit=200${outlet ? `&outlet=${outlet}` : ""}`) });
  const items = [...services.map((s: any) => ({ ...s, t: "SERVICE" })), ...packages.map((p: any) => ({ ...p, t: "PACKAGE", name: `${p.name} (package)` })),
    ...products.map((p: any) => ({ ...p, t: "PRODUCT" }))];
  const needsClient = lines.some((l) => l.it.t === "PACKAGE") && !client;
  const add = (key: string) => {
    const it = items.find((x) => `${x.t}:${x.id}` === key);
    if (it) setLines([...lines, { it, price: it.normal_price, qty: 1, promo: "", staff: me?.staff_id || "", reason: "" }]);
  };
  const upd = (i: number, k: string, v: any) => setLines(lines.map((l, j) => (j === i ? { ...l, [k]: v } : l)));
  const total = lines.reduce((s, l) => s + Number(l.price || 0) * l.qty, 0);
  const submit = async () => {
    setErr(null);
    try {
      const r = await api("/invoices", { body: { outlet, client: client?.id, lines: lines.map((l) => ({
        item_type: l.it.t, item_id: l.it.id, qty: l.qty, unit_price: l.price, promo_campaign_id: l.promo || undefined, reason: l.reason,
        credits: l.staff ? [{ staff_id: Number(l.staff), share: 100 }] : [] })) } });
      setInv(r);
    } catch (e) { setErr(e); }
  };
  const pay = async () => { try { await api(`/invoices/${inv.id}/pay`, { body: { method: "CARD", amount: inv.total } }); onClose(); } catch (e) { setErr(e); } };
  return (
    <Drawer title="New sale" onClose={onClose}>
      {!inv ? (
        <>
          {!me?.outlet && <Field label="Outlet"><select className="input" value={outlet || ""} onChange={(e) => setPickOutlet(e.target.value)}>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>}
          {client ? (
            <div className="card row" style={{ background: "var(--blush)", border: "none" }}><b className="grow">{client.name} <span className="small muted">{client.code}</span></b><button className="btn sm" onClick={() => setClient(null)}>Change</button></div>
          ) : (
            <Field label="Client (leave empty for walk-in)">
              <input className="input" placeholder="Name, phone or client code" value={q} onChange={(e) => setQ(e.target.value)} />
              <div className="col" style={{ gap: 4 }}>{found.map((c: any) => <button key={c.id} className="btn" style={{ justifyContent: "flex-start" }} onClick={() => { setClient(c); setQ(""); }}>{c.name} <span className="muted small">{c.code} · {c.phone}</span></button>)}</div>
            </Field>
          )}
          <Field label="Add item"><select className="input" value="" onChange={(e) => add(e.target.value)}>
            <option value="">Choose service or product…</option>{items.map((x) => <option key={`${x.t}:${x.id}`} value={`${x.t}:${x.id}`}>{x.name} · {rm(x.min_price)}–{rm(x.max_price)}</option>)}</select></Field>
          {lines.map((l, i) => {
            const below = Number(l.price) < Number(l.it.min_price) && !l.promo;
            const above = Number(l.price) > Number(l.it.max_price);
            return (
              <div key={i} className="card col" style={{ gap: 8 }}>
                <div className="row"><b className="grow">{l.it.name}</b><button className="btn sm" onClick={() => setLines(lines.filter((_, j) => j !== i))} aria-label="Remove"><Trash2 size={14} /></button></div>
                <div className="small muted">Allowed: {rm(l.it.min_price)} – {rm(l.it.max_price)} · normal {rm(l.it.normal_price)}</div>
                <div className="row">
                  <Field label={`Price (${CURRENCY.symbol})`}><input className="input" type="number" step="0.01" value={l.price} onChange={(e) => upd(i, "price", e.target.value)} /></Field>
                  <Field label="Qty"><input className="input" type="number" min={1} value={l.qty} onChange={(e) => upd(i, "qty", Number(e.target.value))} style={{ width: 70 }} /></Field>
                  <Field label="Credit to"><select className="input" value={l.staff} onChange={(e) => upd(i, "staff", e.target.value)}><option value="">—</option>{staff.map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
                </div>
                <Field label="Promotion"><select className="input" value={l.promo} onChange={(e) => upd(i, "promo", e.target.value)}>
                  <option value="">None</option>{promos.filter((p: any) => p.live).map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
                {above && <div className="error">Above the maximum price.</div>}
                {below && <><div className="note warn small">Below the minimum — this sale needs management approval before payment.</div>
                  <input className="input" placeholder="Reason for management" value={l.reason} onChange={(e) => upd(i, "reason", e.target.value)} /></>}
              </div>
            );
          })}
          <div className="row"><b className="grow">Total</b><b style={{ fontSize: 18 }}>{rm(total)}</b></div>
          <ErrorText error={err} />
          {needsClient && <div className="note warn small">Choose the client buying the package — the sessions go into her account.</div>}
          <button className="btn p" disabled={!lines.length || needsClient} onClick={submit}>Create invoice</button>
        </>
      ) : (
        <>
          <div className="card"><b>{inv.code}</b> · {rm(inv.total)}</div>
          {inv.status === "NEEDS_APPROVAL" ? <div className="note warn">A price is below the minimum. Payment unlocks once HQ approves it (Services & Pricing → Approvals).</div>
            : <button className="btn p" onClick={pay}>Take payment {rm(inv.total)}</button>}
          <ErrorText error={err} />
        </>
      )}
    </Drawer>
  );
}

function RefundDrawer({ inv, onClose }: { inv: any; onClose: () => void }) {
  const run = useProtected();
  const [full, setFull] = useState(false);
  const [amounts, setAmounts] = useState<Record<number, string>>({});
  const [method, setMethod] = useState("WALLET");
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<any>(null);
  const total = full ? Number(inv.total) - Number(inv.refunded) : Object.values(amounts).reduce((s, v) => s + Number(v || 0), 0);
  const submit = async () => {
    setErr(null);
    const body: any = { method, reason, full };
    if (!full) body.lines = Object.entries(amounts).filter(([, v]) => Number(v) > 0).map(([id, v]) => ({ line_id: Number(id), amount: v }));
    try { const r = await run(`Refund of ${rm(total)}`, (pin) => api(`/invoices/${inv.id}/refund`, { body: { ...body, pin } })); if (r) onClose(); }
    catch (e) { setErr(e); }
  };
  return (
    <Drawer title={`Refund ${inv.code}`} onClose={onClose}>
      <div className="tabs"><button className={!full ? "on" : ""} onClick={() => setFull(false)}>Partial refund</button><button className={full ? "on" : ""} onClick={() => setFull(true)}>Full refund</button></div>
      {!full && inv.lines.map((l: any) => (
        <div key={l.id} className="row card"><div className="grow"><b>{l.name}</b><div className="small muted">Paid {rm(Number(l.unit_price) * l.qty)} · already refunded {rm(l.refunded)}</div></div>
          <input className="input" style={{ width: 120 }} type="number" step="0.01" placeholder={CURRENCY.symbol} value={amounts[l.id] || ""} onChange={(e) => setAmounts({ ...amounts, [l.id]: e.target.value })} /></div>
      ))}
      <Field label="Refund to"><select className="input" value={method} onChange={(e) => setMethod(e.target.value)}><option value="WALLET">Client wallet (instant)</option><option value="ORIGINAL">Original payment method</option></select></Field>
      <Field label="Reason (required)"><input className="input" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      <div className="note small">Commission on refunded amounts is reversed automatically in the commission statement.</div>
      <ErrorText error={err} />
      <button className="btn p" disabled={!reason || total <= 0} onClick={submit}>Refund {rm(total)}</button>
    </Drawer>
  );
}

/* ---------------- Services & pricing ---------------- */
export function Pricing() {
  const { can } = useAuth();
  const [tab, setTab] = useState(can("catalog.manage") ? "services" : "approvals");
  return (
    <Page title="Services & pricing" sub="Beauticians can sell anywhere inside the approved range. Below minimum needs management approval; promo prices only inside an authorised campaign.">
      <div className="tabs" style={{ marginBottom: 14 }}>
        {can("catalog.manage") && <><button className={tab === "services" ? "on" : ""} onClick={() => setTab("services")}>Services</button>
          <button className={tab === "products" ? "on" : ""} onClick={() => setTab("products")}>Products</button>
          <button className={tab === "packages" ? "on" : ""} onClick={() => setTab("packages")}>Packages</button></>}
        {can("pricing.approve") && <button className={tab === "approvals" ? "on" : ""} onClick={() => setTab("approvals")}>Below-minimum approvals</button>}
        {can("promo.manage") && <button className={tab === "promos" ? "on" : ""} onClick={() => setTab("promos")}>Promotions</button>}
      </div>
      {["services", "products", "packages"].includes(tab) && <PriceTable kind={tab} />}
      {tab === "approvals" && <Approvals />}
      {tab === "promos" && <Promos />}
    </Page>
  );
}

function PriceTable({ kind }: { kind: string }) {
  const qc = useQueryClient();
  const { data = [] } = useQuery({ queryKey: ["catalog", kind], queryFn: () => list(`/${kind}?limit=500`) });
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  const [edit, setEdit] = useState<Record<number, any>>({});
  const [err, setErr] = useState<any>(null);
  const save = async (row: any) => {
    setErr(null);
    try { await api(`/${kind}/${row.id}`, { method: "PATCH", body: edit[row.id] }); setEdit({ ...edit, [row.id]: undefined }); qc.invalidateQueries({ queryKey: ["catalog", kind] }); }
    catch (e) { setErr(e); }
  };
  return (
    <div className="card flush">
      <ErrorText error={err} />
      <table className="t">
        <thead><tr><th>Item</th><th className="num">Minimum</th><th className="num">Normal</th><th className="num">Maximum</th>{kind === "services" && <th className="num">Service pts</th>}<th>Outlets</th><th /></tr></thead>
        <tbody>{data.map((r: any) => {
          const e = edit[r.id];
          const cell = (k: string) => e ? <input className="input" style={{ width: 100, textAlign: "right" }} value={e[k] ?? r[k]} onChange={(ev) => setEdit({ ...edit, [r.id]: { ...e, [k]: ev.target.value } })} /> : (k === "service_points" ? r[k] : rm(r[k]));
          return (
            <tr key={r.id}><td><b>{r.name}</b><div className="small muted">{r.sku} {r.category_name || r.service_name || r.brand || ""}</div></td>
              <td className="num">{cell("min_price")}</td><td className="num">{cell("normal_price")}</td><td className="num">{cell("max_price")}</td>
              {kind === "services" && <td className="num">{cell("service_points")}</td>}
              <td><div className="row" style={{ gap: 4 }}>{outlets.map((o: any) => <Badge key={o.id} tone={r.outlets.includes(o.id) ? "bronze" : "grey"}>{o.code}</Badge>)}</div></td>
              <td>{e ? <button className="btn sm p" onClick={() => save(r)}>Save</button> : <button className="btn sm" onClick={() => setEdit({ ...edit, [r.id]: {} })}>Edit</button>}</td></tr>
          );
        })}</tbody>
      </table>
    </div>
  );
}

function Approvals() {
  const qc = useQueryClient();
  const { data = [] } = useQuery({ queryKey: ["overrides"], queryFn: () => list("/price-overrides?status=PENDING") });
  const decide = async (id: number, approve: boolean) => { await api(`/price-overrides/${id}/decide`, { body: { approve } }); qc.invalidateQueries({ queryKey: ["overrides"] }); };
  return (
    <div className="card flush"><table className="t">
      <thead><tr><th>Item</th><th>Invoice</th><th className="num">Minimum</th><th className="num">Requested</th><th>Reason</th><th>By</th><th /></tr></thead>
      <tbody>{data.map((r: any) => (
        <tr key={r.id}><td className="b">{r.item}</td><td className="small">{r.invoice}<br />{r.outlet}</td><td className="num">{rm(r.min_price)}</td><td className="num b" style={{ color: "var(--red)" }}>{rm(r.requested_price)}</td>
          <td className="small">{r.reason}</td><td className="small">{r.requested_by_name}</td>
          <td><div className="row"><button className="btn sm" onClick={() => decide(r.id, false)}>Decline</button><button className="btn sm p" onClick={() => decide(r.id, true)}>Approve</button></div></td></tr>
      ))}{!data.length && <tr><td className="empty">No prices waiting for approval</td></tr>}</tbody></table></div>
  );
}

function Promos() {
  const qc = useQueryClient();
  const { data = [] } = useQuery({ queryKey: ["promos"], queryFn: () => list("/promos") });
  const auth = async (id: number) => { await api(`/promos/${id}/authorise`, { body: {} }); qc.invalidateQueries({ queryKey: ["promos"] }); };
  return (
    <div className="grid g2">{data.map((p: any) => (
      <div key={p.id} className="card col"><div className="row"><b className="grow">{p.name}</b><Badge tone={p.live ? "green" : "amber"}>{p.live ? "Live" : p.authorised_by ? "Scheduled" : "Not authorised"}</Badge></div>
        <div className="small muted">{p.starts} → {p.ends} · {p.items.length} item(s) · promo price {p.items.map((i: any) => rm(i.promo_price)).join(", ")}</div>
        {!p.authorised_by && <button className="btn sm p" style={{ alignSelf: "flex-start" }} onClick={() => auth(p.id)}>Authorise campaign</button>}</div>
    ))}</div>
  );
}

/* ---------------- Clients ---------------- */
export function Clients() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [has, setHas] = useState("");
  const [selId, setSelId] = useState<number | null>(null);
  const [err, setErr] = useState<any>(null);
  const { data = [] } = useQuery({ queryKey: ["clients", q, has], queryFn: () => list(`/clients?limit=100&q=${encodeURIComponent(q)}${has ? `&has=${has}` : ""}`) });
  const { data: sel } = useQuery({ queryKey: ["client", selId], enabled: !!selId, queryFn: () => api(`/clients/${selId}`) });
  const { data: pkgs = [] } = useQuery({ queryKey: ["pkgs", selId], enabled: !!selId, queryFn: () => api(`/clients/${selId}/packages`) });
  const collect = async (o: any) => {
    const n = o.quantity === 1 ? 1 : Number(prompt(`How many ${o.product_name} is ${sel.name} taking now? (${o.quantity} waiting)`, "1"));
    if (!n) return;
    if (o.quantity === 1 && !confirm(`Hand over 1 × ${o.product_name} to ${sel.name}?`)) return;
    setErr(null);
    try { await api(`/products-owed/${o.id}/collect`, { body: { quantity: n } }); qc.invalidateQueries({ queryKey: ["client", selId] }); qc.invalidateQueries({ queryKey: ["clients"] }); }
    catch (e) { setErr(e); }
  };
  const adjust = async (p: any) => {
    const n = Number(prompt(`Sessions to add to ${p.service_name} (use a negative number to remove):`, "1"));
    if (!n) return;
    const reason = prompt("Reason (kept in the audit trail):", Number(p.client_owing) > 0 ? "Client paid the balance" : "");
    if (!reason) return;
    setErr(null);
    try { await api(`/clients/${selId}/packages/${p.id}/adjust`, { body: { sessions: n, reason } }); qc.invalidateQueries({ queryKey: ["pkgs", selId] }); }
    catch (e) { setErr(e); }
  };
  const tabs: [string, string][] = [["", "All clients"], ["owed", "Products waiting"], ["outstanding", "Owes money"]];
  return (
    <Page title="Clients" actions={<input className="input" style={{ width: 260 }} placeholder="Search name, phone, code, membership" value={q} onChange={(e) => setQ(e.target.value)} />}>
      <div className="row" style={{ gap: 8, marginBottom: 12 }}>{tabs.map(([k, l]) => (
        <button key={k} className={`btn ${has === k ? "primary" : "ghost"}`} onClick={() => setHas(k)}>{l}</button>))}</div>
      <div className="card flush"><table className="t">
        <thead><tr><th>Client</th><th>Tier</th><th>Consultant</th><th className="num">Products waiting</th><th className="num">Owes</th><th className="num">Wallet</th></tr></thead>
        <tbody>{data.map((c: any) => (
          <tr key={c.id} onClick={() => { setErr(null); setSelId(c.id); }} style={{ cursor: "pointer" }}><td><div className="row"><Avatar name={c.name} /><div><b>{c.name}</b><div className="small muted">{c.code} · {c.phone || "no number"}{!c.has_app_login && " · no app login"}</div></div></div></td>
            <td><Badge tone="bronze">{c.tier}</Badge></td><td className="small">{c.consultant_name || (c.legacy_consultant ? <span className="muted">{c.legacy_consultant} (old system)</span> : "—")}</td>
            <td className="num">{c.products_owed || "—"}</td><td className="num">{Number(c.outstanding) > 0 ? rm(c.outstanding) : "—"}</td><td className="num">{rm(c.wallet_balance)}</td></tr>
        ))}</tbody></table></div>
      {selId && sel && (
        <Drawer title={sel.name} onClose={() => setSelId(null)}>
          <div className="small muted">{sel.code}{sel.membership_no && ` · ${sel.membership_no}`} · {sel.phone || "no number"} · {sel.tier}</div>
          {!sel.has_app_login && <div className="note small">This client shares a phone number with another client, so she can't sign in to the app until she has her own number. Update it in Users &amp; roles.</div>}
          {Number(sel.outstanding) > 0 && <div className="note small"><b>Owes {rm(sel.outstanding)}</b> from the previous system.</div>}
          <div className="small" style={{ marginTop: 8 }}>
            {sel.consultant_name ? <>Consultant: <b>{sel.consultant_name}</b></> : sel.legacy_consultant ? <>Consultant in old system: {sel.legacy_consultant}</> : null}
            {sel.first_visit && <> · First visit {sel.first_visit}</>}{sel.source && <> · Found us via {sel.source}</>}
          </div>
          <h3 className="b" style={{ fontFamily: "Inter" }}>Products waiting for collection</h3>
          <ErrorText error={err} />
          {sel.products_owed.length === 0 && <div className="small muted">Nothing waiting.</div>}
          {sel.products_owed.map((o: any) => (
            <div key={o.id} className="card"><div className="row"><div className="grow"><b>{o.product_name}</b><div className="small muted">{o.sku} · {o.reference} · {o.sold_at ? fmtDateTime(o.sold_at) : ""} · {o.outlet_name}</div>
              {Number(o.client_owing) > 0 && <div className="small" style={{ color: "#A4452C" }}>Client still owes {rm(o.client_owing)} on this sale</div>}</div>
              <span><b>{o.quantity}</b> waiting</span>
              {can("sales.pos") && <button className="btn" onClick={() => collect(o)}>Collect</button>}</div></div>
          ))}
          <h3 className="b" style={{ fontFamily: "Inter" }}>Packages</h3>
          {pkgs.length === 0 && <div className="small muted">No packages.</div>}
          {pkgs.map((p: any) => (
            <div key={p.id} className="card"><div className="row"><b className="grow">{p.service_name}</b><span><b>{p.sessions_left}</b> of {p.sessions_total} left</span>
              {can("pricing.approve") && <button className="btn ghost" onClick={() => adjust(p)}>Adjust</button>}</div>
              <div className="bar" style={{ height: 8, marginTop: 8 }}><div style={{ width: `${p.sessions_total ? (p.sessions_left / p.sessions_total) * 100 : 0}%` }} /></div>
              <div className="small muted" style={{ marginTop: 6 }}>{p.expires ? `Expires ${p.expires}` : "No expiry"}{p.reference && ` · ${p.reference}`}{p.note && ` · ${p.note}`}{Number(p.value) > 0 && ` · worth ${rm(p.value)}`}</div>
              {Number(p.client_owing) > 0 && <div className="small" style={{ color: "#A4452C" }}>Client still owes {rm(p.client_owing)} on this package{p.sessions_left === 0 && ". Add sessions once she pays."}</div>}</div>
          ))}
          {sel.skin_notes && <div className="note small">{sel.skin_notes}</div>}
        </Drawer>
      )}
    </Page>
  );
}
