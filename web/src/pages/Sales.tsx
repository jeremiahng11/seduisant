import { Fragment, useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileText, ImagePlus, Plus, Send, Trash2 } from "lucide-react";
import { CURRENCY, api, download, fmtDateTime, isoDate, list, rm, LOC } from "../api";
import { useAuth } from "../auth";
import { useProtected } from "../components/Layout";
import { DeleteAccount } from "../components/AccountRemoval";
import { BalanceAdjustments } from "../components/BalanceAdjustments";
import { Avatar, Badge, Drawer, ErrorText, Field, matches, Modal, Page, SearchBox } from "../components/ui";
import { EStatus, IssueEInvoice } from "./EInvoice";
import { ChangePaymentMethod, lineProblem, newLine, PaymentLines, toBody, usePaymentSetup, type PayLine } from "../components/payments";

/* ---------------- Sales, POS & refunds ---------------- */
export function Pos() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [sale, setSale] = useState<"" | "sale" | "invoice">("");
  const [refund, setRefund] = useState<any>(null);
  const [sharing, setSharing] = useState<any>(null);
  const [filter, setFilter] = useState("");
  const [err, setErr] = useState<any>(null);
  const [q, setQ] = useState("");
  const [qLive, setQLive] = useState("");
  useEffect(() => { const t = setTimeout(() => setQLive(q.trim()), 350); return () => clearTimeout(t); }, [q]);
  const old = filter === "OLD";
  const { data: invData = [], isFetching: invBusy } = useQuery({ queryKey: ["invoices", filter, qLive], enabled: !old,
    queryFn: () => list(`/invoices?limit=200${filter ? `&status=${filter}` : ""}${qLive ? `&q=${encodeURIComponent(qLive)}` : ""}`) });
  const { data: owing, isFetching: owBusy } = useQuery({ queryKey: ["owing", qLive], enabled: can("sales.pos", "reports.group"),
    queryFn: () => api(`/clients/owing${qLive ? `?q=${encodeURIComponent(qLive)}` : ""}`).catch(() => null) });
  const data = old ? [] : invData;
  const isFetching = old ? owBusy : invBusy;
  const [balPay, setBalPay] = useState<any>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["invoices"] });
  const act = async (fn: () => Promise<any>) => { setErr(null); try { await fn(); refresh(); } catch (e) { setErr(e); } };
  const send = (i: any) => act(async () => { await api(`/invoices/${i.id}/send`, { body: {} }); alert(`Sent to ${i.client_name}'s app. She'll get a notification and can view, download and pay it under Me → Invoices.`); });
  const [paying, setPaying] = useState<any>(null);
  const [einv, setEinv] = useState<any>(null);
  const takePay = (i: any) => setPaying(i);
  const voidInv = (i: any) => { const r = prompt(`Cancel ${i.code}? Give a reason (kept in the audit trail):`); if (r) act(() => api(`/invoices/${i.id}/void`, { body: { reason: r } })); };
  const tone = (st: string) => (st === "PAID" ? "green" : st === "NEEDS_APPROVAL" ? "amber" : st === "VOID" ? "red" : "bronze");
  return (
    <Page title={can("bookings.all", "bookings.outlet", "reports.group") ? "Sales, invoices & refunds" : "Invoices"}
      sub="Add any treatment, product or package. Prices are in RM and checked against each item's approved range. Download the PDF or send it to the client's app to pay."
      actions={<>{can("invoices.create", "sales.pos") && <button className="btn" onClick={() => setSale("invoice")}><FileText size={15} />New invoice</button>}
        {can("sales.pos") && <button className="btn p" onClick={() => setSale("sale")}><Plus size={15} />New sale</button>}</>}>
      <div className="tabs" style={{ marginBottom: 12 }}>{[["", "All"], ["UNPAID", "Awaiting payment"], ["OLD", `Owed from old system${owing?.count ? ` (${owing.count})` : ""}`], ["PAID", "Paid"], ["NEEDS_APPROVAL", "Needs approval"], ["VOID", "Cancelled"]].filter(([k]) => k !== "OLD" || owing).map(([k, l]) =>
        <button key={k} className={filter === k ? "on" : ""} onClick={() => setFilter(k)}>{l}</button>)}</div>
      <div className="row" style={{ marginBottom: 12, gap: 8 }}>
        <input className="input" style={{ maxWidth: 420 }} placeholder="Search invoice no., client name, code, mobile or payment ref" value={q} onChange={(e) => setQ(e.target.value)} />
        {q && <button className="btn sm" onClick={() => setQ("")}>Clear</button>}
        <span className="small muted">{isFetching ? "Searching…" : qLive ? `${old ? owing?.count ?? 0 : data.length} found` : ""}</span>
      </div>
      <ErrorText error={err} />
      {!old && filter !== "PAID" && filter !== "VOID" && owing?.count > 0 && <div className="note small row" style={{ marginBottom: 12, gap: 8 }}>
        <span className="grow">{owing.count} client{owing.count === 1 ? "" : "s"} still owe from the previous system: {rm(owing.general)} balance{Number(owing.packages) > 0 ? ` + ${rm(owing.packages)} on packages` : ""}.</span>
        <button className="btn sm" onClick={() => setFilter("OLD")}>Show them</button></div>}
      {old && <div className="card flush" style={{ marginBottom: 12 }}><table className="t">
        <thead><tr><th>Client</th><th>Outlet</th><th>Consultant</th><th className="num">Old balance</th><th>Packages not fully paid</th></tr></thead>
        <tbody>{(owing?.rows || []).map((c: any) => (
          <tr key={c.id}><td><b>{c.name}</b><div className="small muted">{c.code}{c.phone && ` · ${c.phone}`}</div></td>
            <td className="small">{c.outlet}</td><td className="small">{c.consultant_name || "—"}</td>
            <td className="num">{Number(c.outstanding) > 0 ? <><b style={{ color: "#A4452C" }}>{rm(c.outstanding)}</b>
              {can("sales.pos") && <div><button className="btn sm p" style={{ marginTop: 4 }} onClick={() => setBalPay({ client: c, balance: null })}>Record payment</button></div>}</> : "—"}</td>
            <td>{c.packages.length ? c.packages.map((b: any) => (
              <div key={b.id} className="row small" style={{ gap: 8, marginBottom: 4 }}>
                <span className="grow">{b.package_name || b.service_name}{b.package_name && b.package_name !== b.service_name ? ` · ${b.service_name}` : ""} — owes <b style={{ color: "#A4452C" }}>{rm(b.client_owing)}</b>{b.money?.total_price != null && <span className="muted"> of {rm(b.money.total_price)} (paid {rm(b.money.paid)})</span>}{b.sessions_locked > 0 && <span className="muted"> · {b.sessions_locked} locked</span>}</span>
                {can("sales.pos") && <button className="btn sm" onClick={() => setBalPay({ client: c, balance: b })}>Record payment</button>}</div>))
              : <span className="small muted">—</span>}</td></tr>
        ))}{!(owing?.rows || []).length && <tr><td className="empty" colSpan={5}>{qLive ? `Nobody matches "${qLive}"` : "Nobody owes anything from the previous system"}</td></tr>}</tbody></table></div>}
      {balPay && <BalancePayment client={balPay.client} balance={balPay.balance} onClose={(done) => { setBalPay(null); if (done) { qc.invalidateQueries({ queryKey: ["owing"] }); refresh(); } }} />}
      {!old && <div className="card flush"><table className="t">
        <thead><tr><th>Invoice</th><th>Client</th><th>Outlet</th><th>Items</th><th className="num">Total</th><th>Status</th><th /></tr></thead>
        <tbody>{data.map((i: any) => (
          <tr key={i.id}><td className="b">{i.code}<div className="small muted">{fmtDateTime(i.created_at)}{i.due_date && ` · due ${i.due_date}`}</div></td>
            <td>{i.client_name || "Walk-in"}{i.sent_at && <div className="small muted">sent {fmtDateTime(i.sent_at)}</div>}</td><td className="small">{i.outlet_name}</td>
            <td className="small">{i.lines.map((l: any) => <div key={l.id}>{l.qty}× {l.name} @ {rm(l.unit_price)}{Number(l.discount_percent) > 0 && <span className="muted"> ({Number(l.discount_percent)}% off {rm(l.list_price)})</span>}{l.marked_up_from && <span className="muted"> (marked up from {rm(l.marked_up_from)})</span>}{Number(l.trial_credit) > 0 && <span className="muted"> (less first trial {rm(l.trial_credit)})</span>} {l.price_status !== "OK" && <Badge tone={l.price_status === "NEEDS_APPROVAL" ? "amber" : "plum"}>{l.price_status.replace("_", " ").toLowerCase()}</Badge>}</div>)}</td>
            <td className="num b">{rm(i.total)}{Number(i.refunded) > 0 && <div className="small muted">refunded {rm(i.refunded)}</div>}</td>
            <td>{i.refund_status === "REFUNDED" ? <Badge tone="red">refunded</Badge> : i.refund_status === "PARTLY_REFUNDED" ? <Badge tone="amber">partly refunded</Badge>
              : i.status === "UNPAID" && Number(i.paid_amount) > 0 ? <Badge tone="amber">partly paid</Badge>
              : <Badge tone={tone(i.status)}>{i.status === "UNPAID" ? "awaiting payment" : i.status === "VOID" ? "cancelled" : i.status.replace("_", " ").toLowerCase()}</Badge>}
              {i.status === "UNPAID" && Number(i.paid_amount) > 0 && <div className="small muted">paid {rm(i.paid_amount)} · balance {rm(i.balance)}</div>}
              {i.einvoice && <div className="small" style={{ marginTop: 4 }}>e-Invoice{i.einvoice.kind === "CONSOLIDATED" ? " (consolidated)" : ""} <EStatus s={i.einvoice.status} /></div>}</td>
            <td><div className="row" style={{ gap: 4, flexWrap: "wrap", justifyContent: "flex-end" }}>
              <button className="btn sm" title="Download PDF" onClick={() => download(`/invoices/${i.id}/pdf`, `Seduisant_${i.code}.pdf`).catch(setErr)}><Download size={14} />PDF</button>
              {i.client && ["UNPAID", "PAID"].includes(i.status) && can("invoices.create", "sales.pos") && <button className="btn sm" onClick={() => send(i)}><Send size={14} />{i.sent_at ? "Resend" : "Send"}</button>}
              {i.status === "UNPAID" && can("sales.pos") && <button className="btn sm" onClick={() => takePay(i)}>Take payment</button>}
              {i.status === "PAID" && can("einvoice.issue") && (!i.einvoice || !["SUBMITTED", "VALID"].includes(i.einvoice.status)) && <button className="btn sm" onClick={() => setEinv(i)}>e-Invoice</button>}
              {["UNPAID", "NEEDS_APPROVAL", "DRAFT"].includes(i.status) && can("pricing.approve", "refund.direct") && <button className="btn sm" onClick={() => voidInv(i)}>Cancel</button>}
              {Number(i.paid_amount ?? (i.status === "PAID" ? i.total : 0)) > Number(i.refunded) && i.status !== "VOID" && can("refund.direct", "refund.with_pin") && <button className="btn sm" onClick={() => setRefund(i)}>Refund</button>}
              {i.status !== "VOID" && can("bookings.all", "staff.outlet") && i.lines.some((l: any) => l.item_type !== "CUSTOM") && <button className="btn sm" onClick={() => setSharing(i)}>Staff sharing</button>}
            </div></td></tr>
        ))}{!data.length && <tr><td className="empty" colSpan={7}>{qLive ? `Nothing matches "${qLive}"` : "Nothing here yet"}</td></tr>}</tbody></table></div>}
      {sale && <NewSale mode={sale} onClose={() => { setSale(""); refresh(); }} />}
      {einv && <IssueEInvoice inv={einv} onClose={() => { setEinv(null); refresh(); }} />}
      {paying && <PayModal inv={paying} onClose={() => { setPaying(null); refresh(); }} />}
      {refund && <RefundDrawer inv={refund} onClose={() => { setRefund(null); refresh(); }} />}
      {sharing && <EditSharing inv={sharing} onClose={(done) => { setSharing(null); if (done) refresh(); }} />}
    </Page>
  );
}

const HOURS = Array.from({ length: 16 }, (_, i) => String(i + 7).padStart(2, "0"));
const MINS = Array.from({ length: 12 }, (_, i) => String(i * 5).padStart(2, "0"));

/* Sharing a line's sales credit (commission) between up to 3 staff, e.g. beautician 60% + consultant 40%. */
const creditsBody = (l: any) => (l.credits || []).filter((c: any) => c.staff).map((c: any) => ({ staff_id: Number(c.staff), share: Number(c.share) }));
const creditProblem = (l: any) => {
  const cs = (l.credits || []).filter((c: any) => c.staff);
  if (!cs.length) return "";
  if (new Set(cs.map((c: any) => c.staff)).size !== cs.length) return "The same staff member is listed twice";
  if (cs.some((c: any) => !(Number(c.share) > 0))) return "Each staff member needs a share above 0%";
  const sum = Math.round(cs.reduce((a: number, c: any) => a + Number(c.share), 0) * 100) / 100;
  return sum === 100 ? "" : `Shares add up to ${sum}% — they must make 100%`;
};
const equalShares = (n: number) => { const each = Math.floor(10000 / n) / 100; const first = Math.round((100 - each * (n - 1)) * 100) / 100; return Array.from({ length: n }, (_, i) => String(i === 0 ? first : each)); };

function CreditSplit({ l, staff, amount, client, onChange, title = "SALES CREDIT (COMMISSION)" }: { l: any; staff: any[]; amount: number; client: any; onChange: (c: any[]) => void; title?: string }) {
  const cs: any[] = l.credits || [];
  const resplit = (list: any[]) => { const sh = equalShares(list.length || 1); return list.map((c, i) => ({ ...c, share: sh[i] })); };
  const herId = client ? String(client.consultant || client.consultant_match?.id || "") : "";
  const herName = client ? (client.consultant ? client.consultant_name : client.consultant_match?.name) : "";
  const posOf = (id: string) => staff.find((x: any) => String(x.id) === String(id))?.position || "";
  const problem = creditProblem(l);
  return (
    <div className="col" style={{ gap: 6 }}>
      <span className="small b muted" style={{ letterSpacing: ".04em" }}>{title}</span>
      {cs.map((c, i) => (
        <div key={i} className="row" style={{ gap: 6, alignItems: "center" }}>
          <select className="input" value={c.staff} onChange={(e) => onChange(cs.map((x, j) => (j === i ? { ...x, staff: e.target.value } : x)))} style={{ flex: 1, minWidth: 160 }}>
            <option value="">Choose staff…</option>{staff.map((s: any) => <option key={s.id} value={s.id}>{s.name}{s.position ? ` · ${s.position}` : ""}</option>)}</select>
          <input className="input" type="number" min={0.01} max={100} step="0.01" value={c.share} onChange={(e) => onChange(cs.map((x, j) => (j === i ? { ...x, share: e.target.value } : x)))} style={{ width: 80 }} aria-label="Share %" />
          <span className="small">%</span>
          <span className="small muted" style={{ width: 92, textAlign: "right" }}>{rm(amount * (Number(c.share) || 0) / 100)}</span>
          <button type="button" className="btn ghost sm" aria-label="Remove" onClick={() => onChange(resplit(cs.filter((_, j) => j !== i)))}><Trash2 size={13} /></button>
        </div>))}
      <div className="row wrap" style={{ gap: 6 }}>
        {cs.length < 3 && <button type="button" className="btn ghost sm" onClick={() => onChange(resplit([...cs, { staff: "", share: "0" }]))}><Plus size={13} /> {cs.length ? "Share with another staff" : "Credit a staff member"}</button>}
        {cs.length < 3 && herId && !cs.some((c) => String(c.staff) === herId) && <button type="button" className="btn ghost sm" onClick={() => onChange(resplit([...cs, { staff: herId, share: "0" }]))}><Plus size={13} /> Her consultant ({herName})</button>}
        {cs.length > 1 && <button type="button" className="btn ghost sm" onClick={() => onChange(resplit(cs))}>Split equally</button>}
        {cs.filter((c) => c.staff).length > 1 && !problem && <span className="small muted">{cs.filter((c) => c.staff).map((c) => `${staff.find((x: any) => String(x.id) === String(c.staff))?.name?.split(" ")[0] || ""}${posOf(c.staff) ? ` (${posOf(c.staff)})` : ""} ${Number(c.share)}%`).join(" · ")} — each earns commission at her own rate on her share</span>}
      </div>
      {problem && <span className="small" style={{ color: "#A4452C" }}>{problem}</span>}
    </div>
  );
}

/* Admin / outlet manager change who gets the sales credit on an invoice already made. */
function EditSharing({ inv, onClose }: { inv: any; onClose: (done: boolean) => void }) {
  const { data: staff = [] } = useQuery({ queryKey: ["staff", inv.outlet], queryFn: () => list(`/staff?limit=300&outlet=${inv.outlet}`) });
  const items = inv.lines.filter((l: any) => l.item_type !== "CUSTOM");
  const [lines, setLines] = useState<any[]>(items.map((l: any) => ({ id: l.id, name: l.name, amount: Number(l.unit_price) * l.qty,
    credits: l.credits.map((c: any) => ({ staff: String(c.staff), share: String(Number(c.share)) })) })));
  const [all, setAll] = useState<any[]>([]);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const total = lines.reduce((a, l) => a + l.amount, 0);
  const applyAll = (c: any[]) => { setAll(c); setLines(lines.map((l) => ({ ...l, credits: c }))); };
  const bad = lines.some((l) => creditProblem(l));
  const save = async () => {
    setErr(null); setBusy(true);
    try { await api(`/invoices/${inv.id}/credits`, { body: { lines: lines.map((l) => ({ line: l.id, credits: creditsBody(l) })) } }); onClose(true); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Modal title={`Staff sharing · ${inv.code}`} onClose={() => onClose(false)}>
      <div className="col" style={{ maxHeight: "72vh", overflowY: "auto" }}>
        <span className="small muted">{inv.client_name || "Walk-in"} · {rm(inv.total)}. Commission is worked out from this split on the money received.</span>
        {lines.length > 1 && <div className="card" style={{ background: "#FBF6F3", padding: 12 }}>
          <CreditSplit l={{ credits: all }} staff={staff} amount={total} client={null} onChange={applyAll} title="SAME SPLIT FOR EVERY ITEM" /></div>}
        {lines.map((l, i) => (
          <div key={l.id} className="card col" style={{ gap: 6, padding: 12 }}>
            <b>{l.name} <span className="small muted">{rm(l.amount)}</span></b>
            <CreditSplit l={l} staff={staff} amount={l.amount} client={null} onChange={(c) => setLines(lines.map((x, j) => (j === i ? { ...x, credits: c } : x)))} />
          </div>))}
        <ErrorText error={err} />
        <button className="btn p" disabled={busy || bad} onClick={save}>Save staff sharing</button>
        <p className="small muted">Kept in the audit trail. Once a month's commission is approved with payroll, its invoices can't be changed here.</p>
      </div>
    </Modal>
  );
}

export function NewSale({ onClose, mode = "sale", forBooking }: { onClose: () => void; mode?: "sale" | "invoice";
  forBooking?: { id: number; code: string; outlet: number; client: any } }) {
  const isInv = mode === "invoice";
  const { can } = useAuth();
  const [due, setDue] = useState(() => { const d = new Date(); d.setDate(d.getDate() + 7); return isoDate(d); });
  const [notes, setNotes] = useState("");
  const [sent, setSent] = useState(false);
  const { me } = useAuth();
  const [lines, setLines] = useState<any[]>([]);
  // staff sharing for the whole sale (like the old system's top bar): applies to every item; an item can differ
  const [saleCredits, setSaleCredits] = useState<any[]>([]);
  const setShareAll = (c: any[]) => { setSaleCredits(c); setLines((ls) => ls.map((l) => ({ ...l, credits: c }))); };
  const [err, setErr] = useState<any>(null);
  const [inv, setInv] = useState<any>(null);
  const [client, setClient] = useState<any>(forBooking?.client || null);
  const [q, setQ] = useState("");
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets"), enabled: !me?.outlet });
  const [pickOutlet, setPickOutlet] = useState<any>("");
  const outlet = forBooking?.outlet || me?.outlet || pickOutlet || outlets[0]?.id;
  const { data: found = [] } = useQuery({ queryKey: ["clients", q], enabled: q.length > 1, queryFn: () => list(`/clients?q=${encodeURIComponent(q)}&limit=6`) });
  // every treatment, product and package (searched as you type; not limited to a first page)
  const [iq, setIq] = useState("");
  const [kind, setKind] = useState<"" | "SERVICE" | "PRODUCT" | "PACKAGE" | "SET">("");
  const enc = encodeURIComponent(iq.trim());
  const search = (path: string, t: string) => ({ queryKey: ["pick", t, enc], enabled: iq.trim().length >= 2 && (!kind || kind === t),
    // a product's listed price is its normal price (treatments and packages: the maximum price)
    queryFn: () => list(`/${path}?is_active=true&limit=25&q=${enc}`).then((r: any[]) => r.map((x) => ({ ...x, t,
      ...(t === "PRODUCT" && me?.pricing_rule !== "RANGE" && Number(x.normal_price) > 0 ? { max_price: x.normal_price } : {}) }))) });
  const { data: services = [] } = useQuery(search("services", "SERVICE"));
  const { data: products = [] } = useQuery(search("products", "PRODUCT"));
  const { data: packages = [] } = useQuery(search("packages", "PACKAGE"));
  const { data: promos = [] } = useQuery({ queryKey: ["promos"], queryFn: () => list("/promos").catch(() => []) });
  const { data: vouchers = [] } = useQuery({ queryKey: ["vouchers", "live"], queryFn: () => api("/vouchers?live=1").catch(() => []) });
  const { data: staff = [] } = useQuery({ queryKey: ["staff", outlet], queryFn: () => list(`/staff?limit=200${outlet ? `&outlet=${outlet}` : ""}`) });
  const { data: sets = [] } = useQuery({ queryKey: ["live-sets", outlet], enabled: !!outlet,
    queryFn: () => api(`/product-sets?live=1&outlet=${outlet}`).catch(() => []) });
  const setHits = (!kind || kind === "SET") && iq.trim().length >= 2 ? sets.filter((x: any) => matches({ n: x.name, p: x.products.map((p: any) => `${p.name} ${p.sku}`).join(" ") }, iq.trim()))
    .map((x: any) => ({ ...x, t: "SET", sku: `${x.products.length} products`, max_price: x.price, normal_price: x.price, min_price: x.price })) : [];
  const items = [...setHits, ...services, ...packages, ...products];
  const KIND_LABEL: Record<string, string> = { SERVICE: "Treatment", PRODUCT: "Product", PACKAGE: "Package", SET: "Combo" };
  const needsClient = (isInv || lines.some((l) => l.it.t === "PACKAGE")) && !client;
  const addCustom = () => setLines([...lines, { it: { t: "CUSTOM", name: "Other charge", min_price: 0, max_price: 1e9, normal_price: 0 }, price: "", qty: 1, promo: "", staff: "", reason: "", description: "" }]);
  const discMode = me?.pricing_rule !== "RANGE";
  const canExceed = can("pricing.approve");
  const comboOf = (l: any) => (l.combo ? (l.it.combos || []).find((c: any) => String(c.id) === String(l.combo)) : null);
  const combosFor = (it: any) => (it.combos || []).filter((c: any) => !c.outlets?.length || c.outlets.includes(Number(outlet)));
  const isDep = (l: any) => l.it.t === "SERVICE" && !!l.it.is_deposit;
  // free-of-charge items (SKU ending -F or "FOC" in the name) at RM 0: on the invoice at RM 0, nothing to pay for them
  const isFoc = (l: any) => ["SERVICE", "PACKAGE", "PRODUCT"].includes(l.it.t) && !isDep(l) && !(Number(l.it.max_price) > 0)
    && (String(l.it.sku || "").toUpperCase().endsWith("-F") || String(l.it.name || "").toUpperCase().includes("FOC"));
  const canMark = (l: any) => ["SERVICE", "PACKAGE", "PRODUCT"].includes(l.it.t) && !l.promo && !l.combo && !isDep(l) && !isFoc(l);
  const isMark = (l: any) => canMark(l) && !!l.mark;
  const isDisc = (l: any) => discMode && l.it.t !== "CUSTOM" && l.it.t !== "SET" && !l.promo && !l.combo && !isDep(l) && !isFoc(l);
  const base = (l: any) => (isMark(l) ? Number(l.markPrice || 0) : Number(l.it.max_price));   // discounts come off this
  const badMark = (l: any) => isMark(l) && !(Number(l.markPrice) >= Number(l.it.max_price));
  const capOf = (l: any) => Number(l.it.discount_cap ?? 0);
  // a discount is entered as a %, as ringgit off (RM), as the price the client pays, or with a voucher
  const hasAmt = (l: any) => l.discAmt !== undefined && l.discAmt !== "" && l.discAmt !== null;
  const pctOf = (l: any) => hasAmt(l) ? (base(l) > 0 ? (Number(l.discAmt) / base(l)) * 100 : 0) : Number(l.disc || 0);
  const linePrice = (l: any) => isFoc(l) ? 0 : isDep(l) ? Number(l.depAmt || 0) : l.it.t === "SET" ? Number(l.it.price) : l.combo ? Number(comboOf(l)?.price || 0) : isMark(l) && !isDisc(l) ? Number(l.markPrice || 0)
    : isDisc(l) ? (hasAmt(l) ? Math.round((base(l) - Number(l.discAmt)) * 100) / 100 : Math.round(base(l) * (100 - Number(l.disc || 0))) / 100) : Number(l.price || 0);
  const overCap = (l: any) => isDisc(l) && pctOf(l) > capOf(l) + 0.0001;
  // her first trial (paid) can come off a package / course she signs now
  const { data: trials = [] } = useQuery({ queryKey: ["trial-credits", client?.id], enabled: !!client?.id, queryFn: () => api(`/clients/${client.id}/trial-credits`) });
  const trialOf = (l: any) => (l.trial ? (trials as any[]).find((t: any) => t.line_id === l.trial) : null);
  const trialEach = (l: any) => { const t = trialOf(l); return t ? Math.floor((Number(t.amount) / (l.qty || 1)) * 100) / 100 : 0; };
  const trialOk = (l: any) => ["PACKAGE", "SERVICE"].includes(l.it.t) && !l.combo && !l.promo && !isDep(l);
  const voucherOf = (l: any) => (vouchers as any[]).find((v: any) => String(v.id) === String(l.voucher));
  const badDisc = (l: any) => isDisc(l) && (pctOf(l) < 0 || pctOf(l) >= 100 || (overCap(l) && !canExceed)
    || (!!voucherOf(l) && (Number(l.discAmt) > Number(voucherOf(l).amount) || l.qty !== 1)));
  const add = (it: any) => {
    setLines([...lines, { it: it.t === "PACKAGE" ? { ...it, name: `${it.name} (package)` } : it, price: discMode ? it.max_price : it.normal_price, disc: "0", qty: 1, promo: "", credits: saleCredits.length ? saleCredits : me?.staff_id ? [{ staff: String(me.staff_id), share: "100" }] : [], reason: "" }]);
    setIq("");
  };
  const upd = (i: number, k: string, v: any) => setLines(lines.map((l, j) => (j === i ? { ...l, [k]: v } : l)));
  const total = lines.reduce((s, l) => s + (linePrice(l) - trialEach(l)) * l.qty, 0);
  const submit = async () => {
    setErr(null);
    try {
      const booking = bk.on && client ? { therapist: bk.therapist === "pending" ? null : Number(bk.therapist), start: isoAt(bk.date, bk.sh, bk.sm), end: isoAt(bk.date, bk.eh, bk.em),
        sessions: Object.fromEntries(bookable.filter((l) => l.it.t === "SERVICE" && l.qty > 1).map((l) => [l.it.id, nowSessions(l)])) } : undefined;
      const pastBooking = !!booking && new Date(booking.start) < new Date();
      const go = (pin?: string) => api("/invoices", { body: { outlet, client: client?.id, due_date: isInv ? due : undefined, notes,
        appointment: forBooking?.id, ...(backdated ? { sale_date: saleDate, pin } : {}),
        booking: booking ? { ...booking, pin, backdate: pastBooking || undefined } : undefined, lines: lines.map((l) => (l.it.t === "SET" ? { item_type: "SET", item_id: l.it.id, qty: l.qty, credits: creditsBody(l) } : l.it.t === "CUSTOM"
        ? { item_type: "CUSTOM", description: l.description, unit_price: l.price, qty: l.qty }
        : l.combo ? { item_type: l.it.t, item_id: l.it.id, qty: l.qty, combo_id: Number(l.combo),
          credits: creditsBody(l) }
        : isDep(l) ? { item_type: "SERVICE", item_id: l.it.id, qty: 1, deposit_amount: l.depAmt }
        : { item_type: l.it.t, item_id: l.it.id, qty: l.qty, ...(isMark(l) ? { markup_price: l.markPrice } : {}), ...(isDisc(l) ? (l.voucher ? { voucher_id: Number(l.voucher), discount_amount: l.discAmt } : hasAmt(l) ? { discount_amount: l.discAmt } : { discount_percent: l.disc || "0" }) : { unit_price: l.promo && discMode && !l.priceTouched ? l.it.max_price : l.price }),
          promo_campaign_id: l.promo || undefined, reason: l.reason, trial_credit_line_id: l.trial || undefined,
          credits: creditsBody(l) })) } });
      const r = backdated || (booking && new Date(booking.start) < new Date()) ? await runPin("Back-dated sale / booking", go)
        : booking && bk.date === isoDate(new Date()) ? await runPin("Same-day booking", go) : await go();
      if (r) setInv(r);
    } catch (e) { setErr(e); }
  };
  const [payNow, setPayNow] = useState(false);
  const runPin = useProtected();
  // back-dated sale: staff need the outlet's daily PIN, admin accounts don't
  const [saleDate, setSaleDate] = useState(isoDate(new Date()));
  const backdated = !forBooking && saleDate < isoDate(new Date());
  const [bk, setBk] = useState<any>({ on: false, date: isoDate(new Date()), sh: "10", sm: "00", eh: "11", em: "00", therapist: "", sessions: {} });
  const bookable = lines.filter((l) => (l.it.t === "SERVICE" && !isDep(l)) || l.it.t === "PACKAGE");
  // A treatment bought several times: book only this visit's sessions (1 by default); the rest stay in her balance.
  const nowSessions = (l: any) => l.it.t !== "SERVICE" ? 1 : l.qty > 1 ? Math.min(Number(bk.sessions?.[l.it.id] || 1), l.qty) : l.qty;
  const durMin = bookable.reduce((s, l) => s + Number(l.it.duration_min || l.it.service_duration || 60) * nowSessions(l), 0);
  const setStart = (sh: string, sm: string) => {
    const t = Number(sh) * 60 + Number(sm) + (durMin || 60);
    const eh = Math.min(Math.floor(t / 60), 23), em = eh === 23 && t >= 24 * 60 ? 55 : t % 60;
    setBk({ ...bk, sh, sm, eh: String(eh).padStart(2, "0"), em: String(em - (em % 5)).padStart(2, "0") });
  };
  const beauticians = staff.filter((x: any) => x.is_beautician !== false);
  const isoAt = (d: string, h: string, m: string) => new Date(`${d}T${h}:${m}:00`).toISOString();
  return (
    <Drawer title={isInv ? "New invoice" : "New sale"} onClose={onClose}>
      {!inv ? (
        <>
          {!me?.outlet && <Field label="Outlet"><select className="input" value={outlet || ""} onChange={(e) => setPickOutlet(e.target.value)}>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>}
          {client ? (
            <div className="card row" style={{ background: "var(--blush)", border: "none" }}><b className="grow">{client.name} <span className="small muted">{client.code}</span></b>{!forBooking && <button className="btn sm" onClick={() => setClient(null)}>Change</button>}</div>
          ) : (
            <Field label={isInv ? "Client (required for an invoice)" : "Client (leave empty for walk-in)"}>
              <input className="input" placeholder="Name, phone or client code" value={q} onChange={(e) => setQ(e.target.value)} />
              <div className="col" style={{ gap: 4 }}>{found.map((c: any) => <button key={c.id} className="btn" style={{ justifyContent: "flex-start" }} onClick={() => { setClient(c); setQ(""); }}>{c.name} <span className="muted small">{c.code} · {c.phone}</span></button>)}</div>
            </Field>
          )}
          <div className="card" style={{ background: "#FBF6F3", padding: 12 }}>
            <CreditSplit l={{ credits: saleCredits }} staff={staff} amount={total} client={client} onChange={setShareAll} title="STAFF SHARING FOR THIS SALE" />
            <span className="small muted">Who gets the sales credit and in what %, e.g. beautician 60% + consultant 40%. It applies to every item below; change an item's own split if it differs.</span>
          </div>
          <Field label="Add a treatment, product or package">
            <div className="row" style={{ gap: 6 }}>
              <input className="input grow" placeholder="Type a name or code, e.g. facial, FC-034" value={iq} onChange={(e) => setIq(e.target.value)} />
              <select className="input" style={{ width: 130 }} value={kind} onChange={(e) => setKind(e.target.value as any)}>
                <option value="">Everything</option><option value="SERVICE">Treatments</option><option value="PRODUCT">Products</option><option value="PACKAGE">Packages</option><option value="SET">Combos</option></select>
            </div>
            {iq.trim().length >= 2 && (
              <div className="card flush" style={{ maxHeight: 260, overflowY: "auto", marginTop: 6 }}>
                {items.map((x) => (
                  <button key={`${x.t}:${x.id}`} type="button" className="btn" style={{ width: "100%", justifyContent: "space-between", border: "none", borderRadius: 0, borderBottom: "1px solid var(--line)" }} onClick={() => add(x)}>
                    <span style={{ textAlign: "left" }}><b>{x.name}</b> <span className="small muted">{KIND_LABEL[x.t]} · {x.sku}{x.t === "PACKAGE" && x.sessions ? ` · ${x.sessions} sessions` : ""}</span></span>
                    {discMode ? <span className="small">{rm(x.max_price)} <span className="muted">· {Number(x.discount_cap ?? 0) > 0 ? `up to ${x.discount_cap ?? 0}% off` : "no discount"}</span></span>
                      : <span className="small">{rm(x.normal_price)}{Number(x.min_price) !== Number(x.max_price) && <span className="muted"> ({rm(x.min_price)}–{rm(x.max_price)})</span>}</span>}
                  </button>))}
                {!items.length && <div className="small muted" style={{ padding: 10 }}>Nothing matches “{iq}”.</div>}
              </div>)}
          </Field>
          {isInv && can("pricing.approve") && <button className="btn sm" style={{ alignSelf: "flex-start" }} onClick={addCustom}><Plus size={14} />Other charge</button>}
          {client && !lines.length && !forBooking && <div className="small muted">First trial and she hasn't decided the treatment? Book her visit in <b>Appointments → New booking</b> and leave the treatment as "Decide later". Choose it on the booking when she arrives.</div>}
          {(trials as any[]).map((t: any) => {
            const on = lines.findIndex((l) => l.trial === t.line_id);
            const can2 = lines.map((l, i) => [l, i] as [any, number]).filter(([l]) => trialOk(l));
            return (
              <div key={t.line_id} className="note small col" style={{ gap: 6 }}>
                <span><b>First trial paid:</b> {t.service} · {rm(t.amount)} on {fmtDateTime(t.paid_at)} ({t.invoice}){t.use_by && <> · can be used until {t.use_by}</>}. If she signs a package or course now, take it off:</span>
                {can2.length ? <select className="input" value={on >= 0 ? String(on) : ""} onChange={(e) => {
                  const idx = e.target.value === "" ? -1 : Number(e.target.value);
                  setLines(lines.map((l, j) => (j === idx ? { ...l, trial: t.line_id } : l.trial === t.line_id ? { ...l, trial: undefined } : l)));
                }}><option value="">Don't take it off</option>{can2.map(([l, i]) => <option key={i} value={i}>{l.it.name}{l.qty > 1 ? ` × ${l.qty}` : ""}</option>)}</select>
                  : <span className="muted">Add the package or treatment sessions she's signing to take it off.</span>}
              </div>);
          })}
          {lines.map((l, i) => {
            if (isDep(l)) return (
              <div key={i} className="card col" style={{ gap: 8 }}>
                <div className="row"><b className="grow">{l.it.name} <span className="badge s-bronze">Deposit</span></b><button className="btn sm" onClick={() => setLines(lines.filter((_, j) => j !== i))} aria-label="Remove"><Trash2 size={14} /></button></div>
                <Field label={`Deposit amount (${CURRENCY.symbol})`}><input className="input" type="number" step="0.01" min={0.01} autoFocus value={l.depAmt || ""} placeholder="e.g. 100"
                  onChange={(e) => upd(i, "depAmt", e.target.value)} style={{ width: 140 }} /></Field>
                <div className="small muted">Once paid, it goes into her deposit balance{client ? ` (now ${rm(client.deposit_balance || 0)})` : ""}. On her next invoice, use it on the Take payment screen: it's taken off what she pays. Commission is earned when the deposit is used on the treatment, not now.</div>
                {!client && <div className="error small">Choose the client first: a deposit has to be in her name.</div>}
              </div>);
            if (l.it.t === "SET") return (
              <div key={i} className="card col" style={{ gap: 8 }}>
                <div className="row"><b className="grow">{l.it.name} <span className="badge s-bronze">Combo</span></b><button className="btn sm" onClick={() => setLines(lines.filter((_, j) => j !== i))} aria-label="Remove"><Trash2 size={14} /></button></div>
                <div className="small muted">{l.it.products.map((p: any) => `${p.qty > 1 ? `${p.qty}× ` : ""}${p.name}`).join(" + ")} · combo price {rm(l.it.price)} (worth {rm(l.it.worth)}) — fixed, no extra discount.</div>
                <div className="row"><Field label="How many combos"><input className="input" type="number" min={1} value={l.qty} onChange={(e) => upd(i, "qty", Number(e.target.value))} style={{ width: 90 }} /></Field>
                  <Field label={`Client pays (${CURRENCY.symbol})`}><input className="input" readOnly value={(Number(l.it.price) * l.qty).toFixed(2)} style={{ width: 110 }} /></Field></div>
                <CreditSplit l={l} staff={staff} amount={Number(l.it.price) * l.qty} client={client} onChange={(c) => upd(i, "credits", c)} />
              </div>);
            if (l.it.t === "CUSTOM") return (
              <div key={i} className="card col" style={{ gap: 8 }}>
                <div className="row"><b className="grow">Other charge</b><button className="btn sm" onClick={() => setLines(lines.filter((_, j) => j !== i))} aria-label="Remove"><Trash2 size={14} /></button></div>
                <input className="input" placeholder="Description, e.g. Balance from previous system" value={l.description} onChange={(e) => upd(i, "description", e.target.value)} />
                <div className="row"><Field label={`Amount (${CURRENCY.symbol})`}><input className="input" type="number" step="0.01" value={l.price} onChange={(e) => upd(i, "price", e.target.value)} /></Field>
                  <Field label="Qty"><input className="input" type="number" min={1} value={l.qty} onChange={(e) => upd(i, "qty", Number(e.target.value))} style={{ width: 70 }} /></Field></div>
                <div className="small muted">No commission is paid on other charges.</div>
              </div>);
            const below = !discMode && Number(l.price) < Number(l.it.min_price) && !l.promo;
            const above = Number(l.price) > Number(l.it.max_price) && !isDisc(l);
            return (
              <div key={i} className="card col" style={{ gap: 8 }}>
                <div className="row"><b className="grow">{l.it.name}</b><button className="btn sm" onClick={() => setLines(lines.filter((_, j) => j !== i))} aria-label="Remove"><Trash2 size={14} /></button></div>
                {combosFor(l.it).length > 0 && <Field label="Sell as"><select className="input" value={l.combo || ""} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, combo: e.target.value, promo: "" } : x)))}>
                  <option value="">Single item</option>{combosFor(l.it).map((c: any) => <option key={c.id} value={c.id}>{c.title} — {rm(c.price)} for {c.units}</option>)}</select></Field>}
                {l.combo ? <>
                  <div className="small muted">Combo price {rm(comboOf(l)?.price)} for {comboOf(l)?.units} units — fixed, no extra discount.</div>
                  <div className="row">
                    <Field label="How many combos"><input className="input" type="number" min={1} value={l.qty} onChange={(e) => upd(i, "qty", Number(e.target.value))} style={{ width: 90 }} /></Field>
                    <Field label={`Client pays (${CURRENCY.symbol})`}><input className="input" readOnly value={(linePrice(l) * l.qty).toFixed(2)} style={{ width: 110 }} /></Field>
                  </div>
                  <div className="small muted">{l.qty * (comboOf(l)?.units || 0)} units to hand over.</div>
                  <CreditSplit l={l} staff={staff} amount={(linePrice(l) - trialEach(l)) * l.qty} client={client} onChange={(c) => upd(i, "credits", c)} /></> : <>
                {isFoc(l) ? <div className="small" style={{ color: "#4E7A51" }}>Free of charge (FOC) · {rm(0)} — it goes on the invoice, nothing to pay for it.</div>
                  : discMode ? <div className="small muted">Price {rm(l.it.max_price)} · {capOf(l) > 0 ? `you can give up to ${capOf(l)}% off` : "no discount allowed on this item"}{canExceed ? " (you may go beyond it)" : ""}</div>
                  : <div className="small muted">Allowed: {rm(l.it.min_price)} – {rm(l.it.max_price)} · normal {rm(l.it.normal_price)}</div>}
                {canMark(l) && <div className="row" style={{ gap: 6 }}>
                  <button className={`btn sm${!l.mark ? " p" : ""}`} onClick={() => setLines(lines.map((x, j) => (j === i ? { ...x, mark: false } : x)))}>{discMode ? `Listed price ${rm(l.it.max_price)}` : "Price in range"}</button>
                  <button className={`btn sm${l.mark ? " p" : ""}`} onClick={() => setLines(lines.map((x, j) => (j === i ? { ...x, mark: true, markPrice: x.markPrice || String(x.it.max_price) } : x)))}>Mark up</button>
                </div>}
                <div className="row" style={{ flexWrap: "wrap" }}>
                  {isMark(l) && <Field label={`Marked-up price (${CURRENCY.symbol})`}><input className="input" type="number" step="0.01" min={Number(l.it.max_price)} value={l.markPrice}
                    onChange={(e) => upd(i, "markPrice", e.target.value)} style={{ width: 120 }} /></Field>}
                  {isDisc(l) ? <>
                    <Field label="Discount %"><input className="input" type="number" min={0} max={canExceed ? 99 : capOf(l)} step="0.5" disabled={!!l.voucher}
                      value={hasAmt(l) ? String(Math.round(pctOf(l) * 100) / 100) : l.disc} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, disc: e.target.value, discAmt: "" } : x)))} style={{ width: 84 }} /></Field>
                    <Field label={`Discount ${CURRENCY.symbol}`}><input className="input" type="number" min={0} step="0.01" disabled={!!voucherOf(l) && !voucherOf(l).up_to}
                      value={hasAmt(l) ? l.discAmt : (Math.round(base(l) * Number(l.disc || 0)) / 100).toFixed(2)} onChange={(e) => upd(i, "discAmt", e.target.value)} style={{ width: 96 }} /></Field>
                    <Field label={`Client pays (${CURRENCY.symbol})`}><input className="input" type="number" step="0.01" disabled={!!voucherOf(l) && !voucherOf(l).up_to} value={linePrice(l).toFixed(2)}
                      onChange={(e) => upd(i, "discAmt", String(Math.round((base(l) - Number(e.target.value || 0)) * 100) / 100))} style={{ width: 110 }} /></Field></>
                    : isFoc(l) ? <Field label={`Client pays (${CURRENCY.symbol})`}><input className="input" readOnly value="0.00" style={{ width: 110 }} /></Field>
                    : !isMark(l) && <Field label={`Price (${CURRENCY.symbol})`}><input className="input" type="number" step="0.01" value={l.price} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, price: e.target.value, priceTouched: true } : x)))} /></Field>}
                  <Field label="Qty"><input className="input" type="number" min={1} value={l.qty} onChange={(e) => upd(i, "qty", Number(e.target.value))} style={{ width: 70 }} /></Field>
                </div>
                <CreditSplit l={l} staff={staff} amount={(linePrice(l) - trialEach(l)) * l.qty} client={client} onChange={(c) => upd(i, "credits", c)} />
                {isDisc(l) && vouchers.filter((v: any) => v.scope === "ANY" || v.scope === l.it.t).length > 0 && <Field label="Voucher">
                  <select className="input" value={l.voucher || ""} onChange={(e) => {
                    const v = (vouchers as any[]).find((x: any) => String(x.id) === e.target.value);
                    setLines(lines.map((x, j) => (j === i ? { ...x, voucher: e.target.value, discAmt: v ? String(canExceed ? Math.min(Number(v.amount), base(l) - 0.01) : Math.floor(Math.min(Number(v.amount), base(l) * capOf(l) / 100) * 100) / 100) : "", disc: v ? x.disc : "0" } : x)));
                  }}>
                    <option value="">None</option>{vouchers.filter((v: any) => v.scope === "ANY" || v.scope === l.it.t).map((v: any) => <option key={v.id} value={v.id}>{v.name} · {v.up_to ? "up to " : ""}{rm(v.amount)} off</option>)}</select></Field>}
                {voucherOf(l) && !voucherOf(l).up_to && Number(voucherOf(l).amount) > Number(l.discAmt || 0) && <div className="small muted">{voucherOf(l).name} is {rm(voucherOf(l).amount)}, limited to {capOf(l)}% ({rm(l.discAmt)}) on this item.</div>}
                {voucherOf(l) && l.qty !== 1 && <div className="error">A voucher is for one item: set the quantity to 1 and add the others as a separate line.</div>}
                {voucherOf(l) && Number(l.discAmt) > Number(voucherOf(l).amount) && <div className="error">{voucherOf(l).name} is up to {rm(voucherOf(l).amount)}.</div>}
                <Field label="Promotion"><select className="input" value={l.promo} onChange={(e) => {
                  const pr = promos.find((p: any) => String(p.id) === e.target.value);
                  const f = ({ SERVICE: "service", PACKAGE: "package", PRODUCT: "product" } as any)[l.it.t];
                  const hit = pr?.items.find((x: any) => x[f] === l.it.id);
                  setLines(lines.map((x, j) => (j === i ? { ...x, promo: e.target.value, ...(hit ? { price: hit.promo_price, priceTouched: true } : {}) } : x)));
                }}>
                  <option value="">None</option>{promos.filter((p: any) => p.live && p.items.some((x: any) => x[({ SERVICE: "service", PACKAGE: "package", PRODUCT: "product" } as any)[l.it.t]] === l.it.id)).map((p: any) => <option key={p.id} value={p.id}>{p.name} · {rm(p.items.find((x: any) => x[({ SERVICE: "service", PACKAGE: "package", PRODUCT: "product" } as any)[l.it.t]] === l.it.id)?.promo_price)}</option>)}</select></Field>
                {trialOf(l) && <div className="small" style={{ color: "#4E7A51" }}>Less first trial {rm(trialEach(l) * l.qty)}{l.qty > 1 && ` (${rm(trialEach(l))} off each)`}: she pays {rm((linePrice(l) - trialEach(l)) * l.qty)} for this line.</div>}
                {above && !isMark(l) && <div className="error">Above the maximum price. Use Mark up to sell above it.</div>}
                {badMark(l) && <div className="error">A mark-up can only raise the price: enter {rm(l.it.max_price)} or more. To give a lower price, switch back to the listed price and give a discount.</div>}
                {isMark(l) && !badMark(l) && Number(l.markPrice) > Number(l.it.max_price) && <div className="small muted">Marked up {rm(Number(l.markPrice) - Number(l.it.max_price))} ({Math.round((Number(l.markPrice) / Number(l.it.max_price) - 1) * 1000) / 10}%) above {rm(l.it.max_price)}.{isDisc(l) && <> Any discount is taken off {rm(l.markPrice)}.</>}</div>}</>}
                {overCap(l) && (canExceed ? <div className="note warn small">More than the {capOf(l)}% limit — allowed for management and recorded.</div>
                  : <div className="error">{capOf(l) > 0 ? <>The most you can give on this item is {capOf(l)}% off ({rm(Math.round(base(l) * (100 - capOf(l))) / 100)}).</> : <>No discount is allowed on this item — it sells at {rm(l.it.max_price)}.</>}</div>)}
                {below && <><div className="note warn small">Below the minimum — this sale needs management approval before payment.</div>
                  <input className="input" placeholder="Reason for management" value={l.reason} onChange={(e) => upd(i, "reason", e.target.value)} /></>}
              </div>
            );
          })}
          {isInv && <div className="row"><Field label="Due date"><input className="input" type="date" value={due} onChange={(e) => setDue(e.target.value)} /></Field></div>}
          {!forBooking && <div className="row" style={{ alignItems: "flex-end" }}>
            <Field label="Sale date"><input className="input" type="date" max={isoDate(new Date())} value={saleDate} onChange={(e) => setSaleDate(e.target.value || isoDate(new Date()))} /></Field>
            {backdated && <div className="small" style={{ color: "#9A5B13", paddingBottom: 10 }}>Back-dated sale — needs today's outlet PIN (admins don't). Logged in the audit trail.</div>}
          </div>}
          {forBooking && <div className="note small">For booking <b>{forBooking.code}</b>: the treatments on this invoice become the booking's treatments.</div>}
          {!forBooking && client && bookable.length > 0 && <div className="card col" style={{ gap: 8, background: "#FBF6F3" }}>
            <label className="row b"><input type="checkbox" checked={bk.on} onChange={(e) => setBk({ ...bk, on: e.target.checked })} /> Book a slot for these treatments</label>
            {bk.on && <>
              <div className="row wrap" style={{ alignItems: "flex-end" }}>
                <Field label="Date"><input className="input" type="date" value={bk.date} onChange={(e) => setBk({ ...bk, date: e.target.value })} /></Field>
                <Field label="From"><div className="row" style={{ gap: 4 }}>
                  <select className="input" style={{ width: 72 }} value={bk.sh} onChange={(e) => setStart(e.target.value, bk.sm)}>{HOURS.map((h) => <option key={h}>{h}</option>)}</select>
                  <select className="input" style={{ width: 72 }} value={bk.sm} onChange={(e) => setStart(bk.sh, e.target.value)}>{MINS.map((m) => <option key={m}>{m}</option>)}</select></div></Field>
                <Field label="To"><div className="row" style={{ gap: 4 }}>
                  <select className="input" style={{ width: 72 }} value={bk.eh} onChange={(e) => setBk({ ...bk, eh: e.target.value })}>{HOURS.map((h) => <option key={h}>{h}</option>)}</select>
                  <select className="input" style={{ width: 72 }} value={bk.em} onChange={(e) => setBk({ ...bk, em: e.target.value })}>{MINS.map((m) => <option key={m}>{m}</option>)}</select></div></Field>
                <Field label="Beautician"><select className="input" value={bk.therapist} onChange={(e) => setBk({ ...bk, therapist: e.target.value })}>
                  <option value="">Choose…</option><option value="pending">Pending — assign later</option>{beauticians.map((x: any) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
              </div>
              {bookable.filter((l) => l.it.t === "SERVICE" && l.qty > 1).map((l) => (
                <div key={l.it.id} className="row small" style={{ gap: 8 }}>
                  <span className="grow"><b>{l.it.name}</b>: {l.qty} bought. Sessions to book for this visit</span>
                  <select className="input" style={{ width: 72 }} value={nowSessions(l)} onChange={(e) => {
                    const sessions = { ...bk.sessions, [l.it.id]: Number(e.target.value) };
                    const t = Number(bk.sh) * 60 + Number(bk.sm)
                      + bookable.reduce((s2, x) => s2 + Number(x.it.duration_min || x.it.service_duration || 60) * (x === l ? sessions[l.it.id] : nowSessions(x)), 0);
                    const eh = Math.min(Math.floor(t / 60), 23), em = t % 60;
                    setBk({ ...bk, sessions, eh: String(eh).padStart(2, "0"), em: String(em - (em % 5)).padStart(2, "0") });
                  }}>{Array.from({ length: l.qty }, (_, i) => i + 1).map((n) => <option key={n} value={n}>{n}</option>)}</select>
                  <span className="muted">{l.qty - nowSessions(l)} kept for later</span>
                </div>))}
              <span className="small muted">{bookable.map((l) => l.it.t === "PACKAGE" ? `${l.it.name.replace(" (package)", "")} — first session` : nowSessions(l) > 1 ? `${l.it.name} × ${nowSessions(l)}` : l.it.name).join(" + ")}{durMin ? ` · about ${durMin} min` : ""}.
                {bookable.some((l) => l.it.t === "SERVICE" && l.qty > 1) && " The other sessions go into her balance (My packages) for later bookings; a session is only used up when the treatment is done and confirmed."}
                The booking is confirmed straight away and shows in the client's app; she pays the invoice at the outlet.</span>
            </>}
          </div>}
          <Field label="Notes on the invoice (optional)"><input className="input" value={notes} onChange={(e) => setNotes(e.target.value)} maxLength={500} /></Field>
          <div className="row"><b className="grow">Total</b><b style={{ fontSize: 18 }}>{rm(total)}</b></div>
          <ErrorText error={err} />
          {needsClient && <div className="note warn small">{isInv ? "Choose the client this invoice is for." : "Choose the client buying the package — the sessions go into her account."}</div>}
          <button className="btn p" disabled={!lines.length || needsClient || (bk.on && client && (!bk.therapist || `${bk.eh}${bk.em}` <= `${bk.sh}${bk.sm}`)) || lines.some((l) => (isDep(l) ? !(Number(l.depAmt) > 0) || !client : badDisc(l) || badMark(l) || creditProblem(l)) || (l.it.t === "CUSTOM" && (!l.description || !(Number(l.price) > 0))))} onClick={submit}>{bk.on && client ? "Create invoice & book" : "Create invoice"}</button>
        </>
      ) : (
        <>
          <div className="card"><b>{inv.code}</b> · {rm(inv.total)}</div>
          {inv.status === "PAID" && Number(inv.total) === 0 ? <>
              <div className="note">Free of charge (RM 0.00): nothing to pay, so it's complete — treatments and packages are in her account and products are taken out of stock.</div>
              <button className="btn" onClick={() => download(`/invoices/${inv.id}/pdf`, `Seduisant_${inv.code}.pdf`).catch(setErr)}><Download size={15} />Download PDF</button>
              <button className="btn p" onClick={onClose}>Done</button></>
            : inv.status === "NEEDS_APPROVAL" ? <div className="note warn">A price is below the minimum. Payment unlocks once HQ approves it (Services & Pricing → Approvals).</div>
            : <>
              {inv.client && <button className="btn" disabled={sent} onClick={async () => { setErr(null); try { await api(`/invoices/${inv.id}/send`, { body: {} }); setSent(true); } catch (e) { setErr(e); } }}>
                <Send size={15} />{sent ? "Sent to the client's app" : "Send to client's app"}</button>}
              <button className="btn" onClick={() => download(`/invoices/${inv.id}/pdf`, `Seduisant_${inv.code}.pdf`).catch(setErr)}><Download size={15} />Download PDF</button>
              {can("sales.pos") && <button className={isInv ? "btn" : "btn p"} onClick={() => setPayNow(true)}>Take payment at the outlet terminal</button>}
              {isInv && <button className="btn p" onClick={onClose}>Done</button>}
            </>}
          <ErrorText error={err} />
          {payNow && <PayModal inv={inv} onClose={() => { setPayNow(false); onClose(); }} />}
        </>
      )}
    </Drawer>
  );
}

function RefundDrawer({ inv, onClose }: { inv: any; onClose: () => void }) {
  const run = useProtected();
  const [full, setFull] = useState(false);
  const [amounts, setAmounts] = useState<Record<number, string>>({});
  const [sessions, setSessions] = useState<Record<number, string>>({});
  const [units, setUnits] = useState<Record<number, string>>({});
  const [backInStock, setBackInStock] = useState(true);
  const [method, setMethod] = useState("WALLET");
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<any>(null);
  const received = Number(inv.paid_amount ?? inv.total) - Number(inv.refunded);
  const total = full ? received : Object.values(amounts).reduce((s, v) => s + Number(v || 0), 0);
  const pkgs = inv.lines.filter((l: any) => Number(l.sessions_unused) > 0);
  const prods = inv.lines.filter((l: any) => l.item_type === "PRODUCT" && l.units - (l.units_returned || 0) > 0);
  const submit = async () => {
    setErr(null);
    const body: any = { method, reason, full, back_in_stock: backInStock };
    if (!full) body.lines = Object.entries(amounts).filter(([, v]) => Number(v) > 0).map(([id, v]) => ({
      line_id: Number(id), amount: v, return_sessions: Number(sessions[Number(id)] || 0), return_units: Number(units[Number(id)] || 0) }));
    try { const r = await run(`Refund of ${rm(total)}`, (pin) => api(`/invoices/${inv.id}/refund`, { body: { ...body, pin } })); if (r) onClose(); }
    catch (e) { setErr(e); }
  };
  return (
    <Drawer title={`Refund ${inv.code}`} onClose={onClose}>
      <div className="tabs"><button className={!full ? "on" : ""} onClick={() => setFull(false)}>Partial refund</button><button className={full ? "on" : ""} onClick={() => setFull(true)}>Full refund</button></div>
      <div className="small muted" style={{ marginBottom: 8 }}>Received {rm(Number(inv.paid_amount ?? inv.total))}{Number(inv.refunded) > 0 && <> · already refunded {rm(inv.refunded)}</>}</div>
      {!full && inv.lines.map((l: any) => {
        const left = Number(l.amount ?? Number(l.unit_price) * l.qty) - Number(l.refunded);
        return (
          <div key={l.id} className="card" style={{ marginBottom: 8 }}>
            <div className="row"><div className="grow"><b>{l.name}</b><div className="small muted">Paid {rm(l.amount ?? Number(l.unit_price) * l.qty)} · already refunded {rm(l.refunded)}</div></div>
              <input className="input" style={{ width: 120 }} type="number" step="0.01" max={left} placeholder={CURRENCY.symbol} disabled={left <= 0}
                value={amounts[l.id] || ""} onChange={(e) => setAmounts({ ...amounts, [l.id]: e.target.value })} /></div>
            {Number(amounts[l.id]) > 0 && Number(l.sessions_unused) > 0 &&
              <div className="row small" style={{ marginTop: 6 }}><span className="grow">Sessions to take off her package ({l.sessions_unused} unused)</span>
                <input className="input" style={{ width: 80 }} type="number" min={0} max={l.sessions_unused} value={sessions[l.id] || ""}
                  onChange={(e) => setSessions({ ...sessions, [l.id]: e.target.value })} /></div>}
            {Number(amounts[l.id]) > 0 && l.item_type === "PRODUCT" && l.units - (l.units_returned || 0) > 0 &&
              <div className="row small" style={{ marginTop: 6 }}><span className="grow">Units returned (back in stock, or no longer to collect)</span>
                <input className="input" style={{ width: 80 }} type="number" min={0} max={l.units - (l.units_returned || 0)} value={units[l.id] || ""}
                  onChange={(e) => setUnits({ ...units, [l.id]: e.target.value })} /></div>}
          </div>
        );
      })}
      {full && <div className="note small">
        {pkgs.length > 0 && <div>Unused sessions are taken off her package: {pkgs.map((l: any) => `${l.name} (${l.sessions_unused})`).join(", ")}.</div>}
        {prods.length > 0 && <label className="row" style={{ marginTop: 6 }}><input type="checkbox" checked={backInStock} onChange={(e) => setBackInStock(e.target.checked)} />
          Products come back (into stock, or no longer to collect)</label>}
        {!pkgs.length && !prods.length && <div>The whole amount received is refunded.</div>}
      </div>}
      <Field label="Refund to"><select className="input" value={method} onChange={(e) => setMethod(e.target.value)}><option value="WALLET">Client wallet (instant)</option><option value="ORIGINAL">Original payment method</option></select></Field>
      {method === "ORIGINAL" && <div className="small muted">{inv.paid_online ? "Paid online: the money goes back to her card, bank or e-wallet through Stripe automatically (usually 5–10 working days)." : "Paid at the outlet: hand the money back the same way it was paid (cash, card terminal or transfer)."}</div>}
      <Field label="Reason (required)"><input className="input" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      <div className="note small">Commission on refunded amounts is reversed automatically in the commission statement.</div>
      <ErrorText error={err} />
      <button className="btn p" disabled={!reason || total <= 0 || total > received + 0.001} onClick={submit}>Refund {rm(total)}</button>
    </Drawer>
  );
}

/* ---------------- Services & pricing ---------------- */
export function Pricing() {
  const { can } = useAuth();
  const [tab, setTab] = useState(can("catalog.manage") ? "services" : "approvals");
  return (
    <Page title="Services & pricing" sub="Staff see the maximum price only and can give a discount on invoices up to the limit below. Promo prices only inside an authorised campaign.">
      {can("catalog.manage") && <DiscountLimits />}
      <div className="tabs" style={{ marginBottom: 14 }}>
        {can("catalog.manage") && <><button className={tab === "services" ? "on" : ""} onClick={() => setTab("services")}>Services</button>
          <button className={tab === "products" ? "on" : ""} onClick={() => setTab("products")}>Products</button>
          <button className={tab === "packages" ? "on" : ""} onClick={() => setTab("packages")}>Packages</button>
          <button className={tab === "combos" ? "on" : ""} onClick={() => setTab("combos")}>Combos</button></>}
        {can("catalog.manage", "promo.manage") && <button className={tab === "vouchers" ? "on" : ""} onClick={() => setTab("vouchers")}>Vouchers</button>}
        {can("promo.manage") && <button className={tab === "promos" ? "on" : ""} onClick={() => setTab("promos")}>Promo prices</button>}
        {can("pricing.approve") && <button className={tab === "approvals" ? "on" : ""} onClick={() => setTab("approvals")}>Below-minimum approvals</button>}
      </div>
      {["services", "products", "packages"].includes(tab) && <PriceTable kind={tab} />}
      {["combos", "promos", "vouchers"].includes(tab) && <OffersGuide />}
      {tab === "combos" && <><ProductSets /><Combos /></>}
      {tab === "vouchers" && <Vouchers />}
      {tab === "approvals" && <Approvals />}
      {tab === "promos" && <Promos />}
    </Page>
  );
}

function Combos() {
  const qc = useQueryClient();
  const [comboFind, setComboFind] = useState("");
  const { data: combos = [] } = useQuery({ queryKey: ["combos"], queryFn: () => list("/product-combos?limit=500") });
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  const blank = { product: null as any, buy_qty: 3, free_qty: 2, price: "", label: "", show_in_app: false, starts: "", ends: "", outlets: [] as number[] };
  const [f, setF] = useState<any>(blank);
  const [pq, setPq] = useState("");
  const { data: found = [] } = useQuery({ queryKey: ["combo-pick", pq], enabled: pq.trim().length >= 2,
    queryFn: () => list(`/products?is_active=true&limit=10&q=${encodeURIComponent(pq.trim())}`) });
  const [err, setErr] = useState<any>(null);
  const refresh = () => { qc.invalidateQueries({ queryKey: ["combos"] }); qc.invalidateQueries({ queryKey: ["pick"] }); };
  const save = async () => {
    setErr(null);
    try {
      await api("/product-combos", { body: { ...f, product: f.product.id, starts: f.starts || null, ends: f.ends || null } });
      setF(blank); setPq(""); refresh();
    } catch (e) { setErr(e); }
  };
  const patch = async (c: any, body: any) => { setErr(null); try { await api(`/product-combos/${c.id}`, { method: "PATCH", body }); refresh(); } catch (e) { setErr(e); } };
  const remove = async (c: any) => { if (!confirm(`Remove ${c.title} for ${c.product_name}?`)) return; await api(`/product-combos/${c.id}`, { method: "DELETE" }); refresh(); };
  const each = f.product && f.price ? Number(f.price) / (Number(f.buy_qty) + Number(f.free_qty || 0)) : null;
  if (!combos.length) return null;
  return (
    <div className="col" style={{ marginTop: 18 }}>
      <h3 className="b" style={{ fontFamily: "Inter" }}>Earlier buy-X-free-Y combos</h3>
      <span className="small muted">Made before combos could hold several products. They still sell (staff pick them under "Sell as" on the product); add new ones above.</span>
      <div className="card col" style={{ display: "none" }}>
        <h3>New combo price</h3>
        {!f.product ? <>
          <input className="input" placeholder="Search a product, e.g. DH mask" value={pq} onChange={(e) => setPq(e.target.value)} />
          {found.map((p: any) => <button key={p.id} className="btn" style={{ justifyContent: "space-between" }} onClick={() => setF({ ...f, product: p })}>
            <span>{p.name} <span className="muted small">{p.sku}</span></span><span className="small">{rm(p.max_price)}</span></button>)}
        </> : <div className="row"><b className="grow">{f.product.name}</b><span className="small muted">{rm(f.product.max_price)} each</span><button className="btn sm" onClick={() => setF({ ...f, product: null })}>Change</button></div>}
        <div className="row wrap">
          <Field label="Buy (paid)"><input className="input" type="number" min={1} style={{ width: 80 }} value={f.buy_qty} onChange={(e) => setF({ ...f, buy_qty: e.target.value })} /></Field>
          <Field label="Free"><input className="input" type="number" min={0} style={{ width: 80 }} value={f.free_qty} onChange={(e) => setF({ ...f, free_qty: e.target.value })} /></Field>
          <Field label={`Combo price (${CURRENCY.symbol})`}><input className="input" type="number" step="0.01" style={{ width: 120 }} value={f.price} onChange={(e) => setF({ ...f, price: e.target.value })} /></Field>
          <Field label="Name (optional)"><input className="input" placeholder={`Buy ${f.buy_qty} free ${f.free_qty}`} value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} /></Field>
        </div>
        <div className="row wrap">
          <Field label="Starts (optional)"><input className="input" type="date" value={f.starts} onChange={(e) => setF({ ...f, starts: e.target.value })} /></Field>
          <Field label="Ends (optional)"><input className="input" type="date" value={f.ends} onChange={(e) => setF({ ...f, ends: e.target.value })} /></Field>
          <Field label="Outlets"><select className="input" multiple size={4} value={f.outlets.map(String)} onChange={(e) => setF({ ...f, outlets: [...e.target.selectedOptions].map((o) => Number(o.value)) })}>
            {outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
          <label className="row small"><input type="checkbox" checked={f.show_in_app} onChange={(e) => setF({ ...f, show_in_app: e.target.checked })} /> Show in the client app</label>
        </div>
        <span className="small muted">No outlet chosen = every outlet. {each ? `Works out at ${rm(each)} per unit (${Number(f.buy_qty) + Number(f.free_qty || 0)} units).` : ""}</span>
        <ErrorText error={err} />
        <div><button className="btn p" disabled={!f.product || !(Number(f.price) > 0) || !(Number(f.buy_qty) >= 1)} onClick={save}>Add combo</button></div>
      </div>
      <SearchBox value={comboFind} onChange={setComboFind} placeholder="Search combos by product or name" width={300} />
      <div className="card flush">
        <table className="t"><thead><tr><th>Product</th><th>Combo</th><th className="num">Units</th><th className="num">Price</th><th>Dates</th><th>App</th><th>On</th><th></th></tr></thead>
          <tbody>
            {combos.length === 0 && <tr><td className="empty" colSpan={8}>No combos yet.</td></tr>}
            {combos.filter((c: any) => matches({ p: c.product_name, t: c.title }, comboFind)).map((c: any) => <tr key={c.id}>
              <td className="b">{c.product_name}</td><td>{c.title}</td><td className="num">{c.units}</td><td className="num b">{rm(c.price)}</td>
              <td className="small">{c.starts || c.ends ? `${c.starts || "…"} → ${c.ends || "…"}` : "Always"}{c.is_active && !c.live && <span className="badge"> not running today</span>}</td>
              <td><input type="checkbox" checked={c.show_in_app} onChange={(e) => patch(c, { show_in_app: e.target.checked })} /></td>
              <td><input type="checkbox" checked={c.is_active} onChange={(e) => patch(c, { is_active: e.target.checked })} /></td>
              <td className="num"><button className="btn sm" onClick={() => remove(c)}>Remove</button></td>
            </tr>)}
          </tbody></table>
      </div>
    </div>
  );
}

function DiscountLimits() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["discount-limits"], queryFn: () => api("/pricing/discounts") });
  const [f, setF] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState<any>(null);
  const v = f ?? data ?? {};
  const save = async () => {
    setErr(null); setMsg("");
    try { const r = await api("/pricing/discounts", { method: "PUT", body: { SERVICE: v.SERVICE, PACKAGE: v.PACKAGE, PRODUCT: v.PRODUCT } });
      qc.setQueryData(["discount-limits"], r); setF(null); setMsg("Saved"); qc.invalidateQueries({ queryKey: ["catalog"] }); } catch (e) { setErr(e); }
  };
  return (
    <div className="card col" style={{ marginBottom: 14 }}>
      <h3>Most discount staff can give on an invoice</h3>
      <span className="small muted">Off the maximum price. 0 = no discount. An item's own limit (the “Max off” column) beats these. HQ and the Owner can go beyond the limit; it's recorded.</span>
      <div className="row wrap">
        {[["SERVICE", "Treatments"], ["PACKAGE", "Packages"], ["PRODUCT", "Products"]].map(([k, label]) => (
          <Field key={k} label={`${label} (%)`}><input className="input" type="number" min={0} max={100} step="0.5" style={{ width: 110 }} value={v[k] ?? ""}
            onChange={(e) => setF({ ...v, [k]: e.target.value })} /></Field>))}
        <button className="btn p" disabled={!f} onClick={save}>Save limits</button>
        {msg && <span className="small muted">{msg}</span>}
      </div>
      <ErrorText error={err} />
    </div>
  );
}

async function listAll(path: string) {
  // the catalogue can be larger than one page (586 treatments), so fetch every page
  const out: any[] = [];
  for (let offset = 0; ; offset += 500) {
    const r: any = await api(`${path}${path.includes("?") ? "&" : "?"}limit=500&offset=${offset}`);
    const rows = r?.results ?? r ?? [];
    out.push(...rows);
    if (!r?.next || !rows.length) return out;
  }
}

const NOUN: Record<string, string> = { services: "service", products: "product", packages: "package" };

function PriceTable({ kind }: { kind: string }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const comRules = can("commission.rules");
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("");
  const [showOff, setShowOff] = useState(false);
  const [adding, setAdding] = useState(false);
  const [photos, setPhotos] = useState<any>(null);
  const { data = [], isLoading } = useQuery({ queryKey: ["catalog", kind], queryFn: () => listAll(`/${kind}`) });
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  const { data: cats = [] } = useQuery({ queryKey: ["categories"], queryFn: () => list("/categories?limit=500"), enabled: kind === "services" });
  const [edit, setEdit] = useState<Record<number, any>>({});
  const [err, setErr] = useState<any>(null);
  const patch = async (row: any, body: any) => {
    setErr(null);
    try { await api(`/${kind}/${row.id}`, { method: "PATCH", body }); qc.invalidateQueries({ queryKey: ["catalog", kind] }); return true; }
    catch (e) { setErr(e); return false; }
  };
  const save = async (row: any) => { if (await patch(row, edit[row.id])) setEdit({ ...edit, [row.id]: undefined }); };
  const toggleOutlet = (row: any, id: number) => {
    const cur: number[] = edit[row.id]?.outlets ?? row.outlets;
    const next = cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id];
    setEdit({ ...edit, [row.id]: { ...(edit[row.id] || {}), outlets: next } });
  };
  const needle = q.trim().toLowerCase();
  const rows = data.filter((r: any) => (showOff || r.is_active) && (!cat || String(r.category) === cat)
    && (!needle || r.name.toLowerCase().includes(needle) || (r.sku || "").toLowerCase().includes(needle)));
  const off = data.filter((r: any) => !r.is_active).length;
  return (
    <div className="card flush">
      <div className="row" style={{ gap: 8, padding: 12, flexWrap: "wrap" }}>
        <input className="input" style={{ width: 260 }} placeholder="Search name or SKU" value={q} onChange={(e) => setQ(e.target.value)} />
        {kind === "services" && <select className="input" style={{ width: 200 }} value={cat} onChange={(e) => setCat(e.target.value)}>
          <option value="">All categories</option>{cats.map((c: any) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>}
        <label className="small row" style={{ gap: 6 }}><input type="checkbox" checked={showOff} onChange={(e) => setShowOff(e.target.checked)} />Show switched-off ({off})</label>
        <span className="grow small muted">{isLoading ? "Loading…" : `${rows.length} of ${data.length}`}</span>
        {kind === "products" && <button className="btn" onClick={async () => {
          const n = data.filter((r: any) => r.is_active && !r.is_backbar && !r.sold_in_eshop && Number(r.normal_price) > 0).length;
          if (!n) { alert("Every active retail product is already in the app shop."); return; }
          if (!confirm(`Show ${n} retail products in the client app shop? Cabin (back-bar) products and free gifts stay hidden.`)) return;
          setErr(null);
          try { await api("/products/app-shop", { body: { on: true, all: true } }); qc.invalidateQueries({ queryKey: ["catalog", kind] }); } catch (e) { setErr(e); }
        }}>Show all retail in app</button>}
        <button className="btn p" onClick={() => setAdding(true)}><Plus size={15} />Add {NOUN[kind]}</button>
      </div>
      {kind === "products" && <div className="small muted" style={{ padding: "0 12px 8px" }}>Tick <b>In app</b> to sell a product in the client app shop. Products also need the client's outlet ticked.</div>}
      <ErrorText error={err} />
      {!isLoading && !showOff && off > 0 && !data.some((r: any) => r.is_active) && <div className="note" style={{ margin: "0 12px 12px" }}>
        All {off} {kind} are switched off, so the list is empty and nothing can be sold.
        <button className="btn sm p" style={{ marginLeft: 8 }} onClick={async () => {
          if (!confirm(`Switch on all ${off} ${kind}? You can switch single ones off again afterwards.`)) return;
          setErr(null);
          try { await api(`/${kind}/switch`, { body: { on: true, all_off: true } }); qc.invalidateQueries({ queryKey: ["catalog", kind] }); } catch (e) { setErr(e); }
        }}>Switch them all on</button>
        <button className="btn sm" style={{ marginLeft: 6 }} onClick={() => setShowOff(true)}>Show them</button></div>}
      <table className="t">
        <thead><tr><th>Item</th><th className="num">Minimum</th><th className="num">Normal</th><th className="num">Maximum</th><th className="num" title="Most % off the maximum price staff may give. Empty = company limit">Max off</th>{kind === "services" && <th className="num">Service pts</th>}<th title="Whether it counts towards sales targets (Rate A / B qualification) and how commission is paid on it">Commission</th><th>Outlets</th>{kind === "products" && <th>In app</th>}<th>On</th><th /></tr></thead>
        <tbody>{rows.map((r: any) => {
          const e = edit[r.id];
          const cell = (k: string) => e ? <input className="input" style={{ width: 100, textAlign: "right" }} value={e[k] ?? r[k]} onChange={(ev) => setEdit({ ...edit, [r.id]: { ...e, [k]: ev.target.value } })} /> : (k === "service_points" ? r[k] : rm(r[k]));
          const sel: number[] = e?.outlets ?? r.outlets;
          return (
            <tr key={r.id} style={{ opacity: r.is_active ? 1 : 0.55 }}>
              <td><div className="row" style={{ gap: 10 }}>{kind === "products" && <button title="Photos" onClick={() => setPhotos(r)} style={{ border: "1px solid #E6DCD5", borderRadius: 8, width: 44, height: 44, padding: 0, background: "#FBF6F3", overflow: "hidden", flex: "none", cursor: "pointer" }}>
                {r.images?.[0] ? <img src={r.images[0].url} alt="" style={{ width: "100%", height: "100%", objectFit: "cover" }} /> : <ImagePlus size={18} color="#8D571F" />}</button>}
                <div><b>{r.name}</b><div className="small muted">{r.sku} {r.category_name || r.service_name || r.brand || ""}{kind === "services" && ` · ${r.duration_min} min`}{kind === "products" && r.is_backbar && " · cabin / back-bar"}{kind === "services" && !r.bookable_in_app && " · not in app"}</div></div></div></td>
              <td className="num">{cell("min_price")}</td><td className="num">{cell("normal_price")}</td><td className="num">{cell("max_price")}</td>
              <td className="num">{e ? <input className="input" style={{ width: 70, textAlign: "right" }} placeholder={`${r.discount_cap}`} value={"max_discount" in e ? (e.max_discount ?? "") : (r.max_discount ?? "")}
                onChange={(ev) => setEdit({ ...edit, [r.id]: { ...e, max_discount: ev.target.value === "" ? null : ev.target.value } })} />
                : <span className={r.max_discount == null ? "muted" : ""} title={r.max_discount == null ? "Company limit" : "This item's own limit"}>{r.discount_cap}%</span>}</td>
              {kind === "services" && <td className="num" style={{ whiteSpace: "nowrap" }}>{e ? <div className="row" style={{ gap: 4, justifyContent: "flex-end" }}>
                <input className="input" style={{ width: 70, textAlign: "right" }} value={e.service_points ?? r.service_points} onChange={(ev) => setEdit({ ...edit, [r.id]: { ...e, service_points: ev.target.value } })} />
                <select className="input" style={{ width: 70 }} value={e.service_points_mode ?? r.service_points_mode} onChange={(ev) => setEdit({ ...edit, [r.id]: { ...e, service_points_mode: ev.target.value } })}>
                  <option value="RM">RM</option><option value="PCT">%</option></select></div>
                : Number(r.service_points) ? (r.service_points_mode === "PCT" ? `${Number(r.service_points)}%` : rm(r.service_points)) : <span className="muted">—</span>}</td>}
              <td style={{ whiteSpace: "nowrap" }}>{e && comRules ? <div className="col" style={{ gap: 4 }}>
                <select className="input" style={{ width: 150 }} value={e.commission_mode ?? r.commission_mode} onChange={(ev) => setEdit({ ...edit, [r.id]: { ...e, commission_mode: ev.target.value } })}>
                  <option value="NORMAL">Normal (Rate A + B)</option><option value="OWN">Own rate</option><option value="NONE">No commission</option></select>
                {(e.commission_mode ?? r.commission_mode) === "OWN" && <input className="input" style={{ width: 150 }} placeholder="Own rate %" value={e.own_commission_rate ?? r.own_commission_rate ?? ""}
                  onChange={(ev) => setEdit({ ...edit, [r.id]: { ...e, own_commission_rate: ev.target.value } })} />}
                <label className="small row" style={{ gap: 4 }}><input type="checkbox" checked={e.counts_to_target ?? r.counts_to_target}
                  onChange={(ev) => setEdit({ ...edit, [r.id]: { ...e, counts_to_target: ev.target.checked } })} />Counts to target</label></div>
                : <div className="small">{r.commission_mode === "OWN" ? <Badge tone="plum">Own {Number(r.own_commission_rate)}%</Badge> : r.commission_mode === "NONE" ? <Badge tone="grey">None</Badge> : <span className="muted">Normal</span>}
                  {!r.counts_to_target && <div className="muted">not in target</div>}</div>}</td>
              <td><div className="row" style={{ gap: 4 }}>{outlets.map((o: any) => (
                <span key={o.id} onClick={e ? () => toggleOutlet(r, o.id) : undefined} style={{ cursor: e ? "pointer" : "default" }}
                  title={e ? (sel.includes(o.id) ? `Click to stop selling at ${o.code}` : `Click to sell at ${o.code}`) : sel.includes(o.id) ? `Sold at ${o.code}` : `Not sold at ${o.code}`}>
                  <Badge tone={sel.includes(o.id) ? "bronze" : "grey"}>{o.code}</Badge></span>))}</div>
                {e && <div className="small muted" style={{ marginTop: 4 }}>Click an outlet to switch it</div>}</td>
              {kind === "products" && <td>{r.is_backbar ? <span className="small muted">cabin</span> : Number(r.normal_price) <= 0 ? <span className="small muted" title="Set a price to sell it in the app">no price</span>
                : <input type="checkbox" checked={!!r.sold_in_eshop} title={r.sold_in_eshop ? "Shown in the client app shop" : "Not in the app shop"}
                  onChange={(ev) => patch(r, { sold_in_eshop: ev.target.checked })} />}</td>}
              <td><input type="checkbox" checked={r.is_active} title={r.is_active ? "On: can be sold and booked" : "Off: hidden and can't be sold"}
                onChange={(ev) => { if (ev.target.checked || confirm(`Switch off ${r.name}? It won't be sold or bookable until switched on again.`)) patch(r, { is_active: ev.target.checked }); }} /></td>
              <td>{e ? <div className="row" style={{ gap: 4 }}><button className="btn sm" onClick={() => setEdit({ ...edit, [r.id]: undefined })}>Cancel</button><button className="btn sm p" onClick={() => save(r)}>Save</button></div>
                : <button className="btn sm" onClick={() => setEdit({ ...edit, [r.id]: {} })}>Edit</button>}</td></tr>
          );
        })}{!isLoading && !rows.length && <tr><td className="empty" colSpan={11}>Nothing matches</td></tr>}</tbody>
      </table>
      {photos && <ProductPhotos product={data.find((x: any) => x.id === photos.id) || photos} onClose={() => setPhotos(null)} onChanged={() => qc.invalidateQueries({ queryKey: ["catalog", kind] })} />}
      {adding && <AddItem kind={kind} outlets={outlets} cats={cats} onClose={() => setAdding(false)} onSaved={() => { setAdding(false); qc.invalidateQueries({ queryKey: ["catalog", kind] }); qc.invalidateQueries({ queryKey: ["categories"] }); }} />}
    </div>
  );
}

function AddItem({ kind, outlets, cats, onClose, onSaved }: { kind: string; outlets: any[]; cats: any[]; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState<any>({ sku: "", name: "", min_price: "", normal_price: "", max_price: "", duration_min: 60, service_points: 0, service_points_mode: "RM",
    category: "", new_category: "", brand: "", service: "", sessions: 10, validity_days: "", bookable_in_app: true, outlets: outlets.map((o) => o.id) });
  const [err, setErr] = useState<any>(null);
  const { data: services = [] } = useQuery({ queryKey: ["catalog", "services"], queryFn: () => listAll("/services"), enabled: kind === "packages" });
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  const submit = async () => {
    setErr(null);
    try {
      const body: any = { sku: f.sku.trim(), name: f.name.trim(), normal_price: f.normal_price || f.min_price, min_price: f.min_price || f.normal_price,
        max_price: f.max_price || f.normal_price || f.min_price, outlets: f.outlets };
      if (kind === "services") {
        let category = f.category;
        if (category === "new") category = (await api("/categories", { body: { name: f.new_category.trim() } })).id;
        Object.assign(body, { category, duration_min: f.duration_min, service_points: f.service_points || 0, service_points_mode: f.service_points_mode, bookable_in_app: f.bookable_in_app });
      }
      if (kind === "products") body.brand = f.brand;
      if (kind === "packages") Object.assign(body, { service: f.service, sessions: f.sessions, validity_days: f.validity_days || null });
      await api(`/${kind}`, { body });
      onSaved();
    } catch (e) { setErr(e); }
  };
  return (
    <Modal title={`Add ${NOUN[kind]}`} onClose={onClose}>
      <div className="grid g2">
        <Field label="SKU / code"><input className="input" value={f.sku} onChange={set("sku")} placeholder="e.g. FC-045" /></Field>
        <Field label="Name"><input className="input" value={f.name} onChange={set("name")} /></Field>
        {kind === "services" && <>
          <Field label="Category"><select className="input" value={f.category} onChange={set("category")}><option value="">Choose…</option>
            {cats.map((c: any) => <option key={c.id} value={c.id}>{c.name}</option>)}<option value="new">+ New category…</option></select></Field>
          {f.category === "new" ? <Field label="New category name"><input className="input" value={f.new_category} onChange={set("new_category")} /></Field>
            : <Field label="Duration (minutes)"><input className="input" type="number" value={f.duration_min} onChange={set("duration_min")} /></Field>}
          {f.category === "new" && <Field label="Duration (minutes)"><input className="input" type="number" value={f.duration_min} onChange={set("duration_min")} /></Field>}
          <Field label="Service points per treatment"><div className="row" style={{ gap: 6 }}><input className="input" type="number" value={f.service_points} onChange={set("service_points")} style={{ width: 100 }} />
            <select className="input" value={f.service_points_mode} onChange={set("service_points_mode")} style={{ width: 160 }}><option value="RM">RM per treatment</option><option value="PCT">% of the price</option></select></div></Field>
        </>}
        {kind === "products" && <Field label="Brand"><input className="input" value={f.brand} onChange={set("brand")} /></Field>}
        {kind === "packages" && <>
          <Field label="Treatment"><select className="input" value={f.service} onChange={set("service")}><option value="">Choose…</option>
            {services.filter((s: any) => s.is_active).map((s: any) => <option key={s.id} value={s.id}>{s.name} ({s.sku})</option>)}</select></Field>
          <Field label="Sessions"><input className="input" type="number" value={f.sessions} onChange={set("sessions")} /></Field>
          <Field label="Valid for (days, empty = no expiry)"><input className="input" type="number" value={f.validity_days} onChange={set("validity_days")} /></Field>
        </>}
        <Field label="Minimum price (RM)"><input className="input" type="number" value={f.min_price} onChange={set("min_price")} /></Field>
        <Field label="Normal price (RM)"><input className="input" type="number" value={f.normal_price} onChange={set("normal_price")} /></Field>
        <Field label="Maximum price (RM)"><input className="input" type="number" value={f.max_price} onChange={set("max_price")} /></Field>
      </div>
      <Field label="Sold at">
        <div className="row" style={{ gap: 12, flexWrap: "wrap" }}>{outlets.map((o: any) => (
          <label key={o.id} className="row small" style={{ gap: 6 }}><input type="checkbox" checked={f.outlets.includes(o.id)}
            onChange={(e) => setF({ ...f, outlets: e.target.checked ? [...f.outlets, o.id] : f.outlets.filter((x: number) => x !== o.id) })} />{o.code} · {o.name}</label>))}</div>
      </Field>
      {kind === "services" && <label className="row small" style={{ gap: 6 }}><input type="checkbox" checked={f.bookable_in_app} onChange={set("bookable_in_app")} />Clients can book it in the app</label>}
      <ErrorText error={err} />
      <div className="row" style={{ justifyContent: "flex-end", gap: 8, marginTop: 12 }}>
        <button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn p" disabled={!f.sku || !f.name || !(f.normal_price || f.min_price) || (kind === "services" && !f.category) || (kind === "packages" && !f.service)} onClick={submit}>Add</button>
      </div>
    </Modal>
  );
}

function Approvals() {
  const qc = useQueryClient();
  const { data = [] } = useQuery({ queryKey: ["overrides"], queryFn: () => list("/price-overrides?status=PENDING") });
  const decide = async (id: number, approve: boolean) => { await api(`/price-overrides/${id}/decide`, { body: { approve } }); qc.invalidateQueries({ queryKey: ["overrides"] }); };
  const [find, setFind] = useState("");
  return (
    <div className="col">{data.length > 5 && <SearchBox value={find} onChange={setFind} placeholder="Search item, invoice, outlet, staff" />}
    <div className="card flush"><table className="t">
      <thead><tr><th>Item</th><th>Invoice</th><th className="num">Minimum</th><th className="num">Requested</th><th>Reason</th><th>By</th><th /></tr></thead>
      <tbody>{data.filter((r: any) => matches(r, find)).map((r: any) => (
        <tr key={r.id}><td className="b">{r.item}</td><td className="small">{r.invoice}<br />{r.outlet}</td><td className="num">{rm(r.min_price)}</td><td className="num b" style={{ color: "var(--red)" }}>{rm(r.requested_price)}</td>
          <td className="small">{r.reason}</td><td className="small">{r.requested_by_name}</td>
          <td><div className="row"><button className="btn sm" onClick={() => decide(r.id, false)}>Decline</button><button className="btn sm p" onClick={() => decide(r.id, true)}>Approve</button></div></td></tr>
      ))}{!data.length && <tr><td className="empty">No prices waiting for approval</td></tr>}</tbody></table></div></div>
  );
}

/* Search treatments, packages and products by name or code (shared by the promotion and set editors). */
function ItemPicker({ kinds, onPick, placeholder }: { kinds: ("SERVICE" | "PACKAGE" | "PRODUCT")[]; onPick: (it: any) => void; placeholder?: string }) {
  const [q, setQ] = useState("");
  const enc = encodeURIComponent(q.trim());
  const on = q.trim().length >= 2;
  const path: Record<string, string> = { SERVICE: "services", PACKAGE: "packages", PRODUCT: "products" };
  const res = kinds.map((k) => useQuery({ queryKey: ["ipick", k, enc], enabled: on, // eslint-disable-line react-hooks/rules-of-hooks
    queryFn: () => list(`/${path[k]}?is_active=true&limit=15&q=${enc}`).then((r: any[]) => r.map((x) => ({ ...x, t: k,
      ...(k === "PRODUCT" && Number(x.normal_price) > 0 ? { max_price: x.normal_price } : {}) }))) }).data || []).flat();
  return (
    <div className="col" style={{ gap: 4 }}>
      <input className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder={placeholder || "Type a name or code"} />
      {on && <div className="col" style={{ gap: 2, maxHeight: 200, overflow: "auto" }}>{res.map((it: any) => (
        <button key={it.t + it.id} type="button" className="btn ghost sm" style={{ justifyContent: "flex-start" }} onClick={() => { onPick(it); setQ(""); }}>
          <span className="muted small" style={{ width: 70 }}>{({ SERVICE: "Treatment", PACKAGE: "Package", PRODUCT: "Product" } as any)[it.t]}</span>{it.name} <span className="muted small">{it.sku} · {rm(it.max_price)}</span></button>))}
        {!res.length && <span className="small muted">Nothing found</span>}</div>}
    </div>
  );
}

function OutletPick({ value, onChange }: { value: number[]; onChange: (v: number[]) => void }) {
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  return (
    <div className="row wrap" style={{ gap: 6 }}>{outlets.map((o: any) => (
      <label key={o.id} className="row small" style={{ gap: 4 }}><input type="checkbox" checked={value.includes(o.id)} onChange={(e) => onChange(e.target.checked ? [...value, o.id] : value.filter((x) => x !== o.id))} />{o.name}</label>))}
      <span className="small muted">{value.length ? "" : "None ticked = every outlet"}</span></div>
  );
}

function Promos() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const { data = [] } = useQuery({ queryKey: ["promos"], queryFn: () => list("/promos") });
  const [err, setErr] = useState<any>(null);
  const run = async (fn: () => Promise<any>) => { setErr(null); try { await fn(); qc.invalidateQueries({ queryKey: ["promos"] }); return true; } catch (e) { setErr(e); return false; } };
  const [find, setFind] = useState("");
  const today = isoDate(new Date());
  const blank = { name: "", starts: today, ends: today, outlets: [] as number[], items: [] as any[] };
  const [form, setForm] = useState<any>(null);
  const field: Record<string, string> = { SERVICE: "service", PACKAGE: "package", PRODUCT: "product" };
  const save = async () => {
    const body = { name: form.name, starts: form.starts, ends: form.ends, outlets: form.outlets,
      items: form.items.map((i: any) => ({ [field[i.kind]]: i.id, promo_price: i.promo_price })) };
    if (await run(() => form.id ? api(`/promos/${form.id}`, { method: "PATCH", body }) : api("/promos", { body }))) setForm(null);
  };
  const edit = (p: any) => setForm({ id: p.id, name: p.name, starts: p.starts, ends: p.ends, outlets: p.outlets,
    items: p.items.map((i: any) => ({ kind: i.kind, id: i.service || i.package || i.product, name: i.name, max_price: i.max_price, promo_price: i.promo_price })) });
  return (
    <div className="col">
      <ErrorText error={err} />
      {can("promo.manage") && !form && <button className="btn p" style={{ alignSelf: "flex-start" }} onClick={() => setForm(blank)}><Plus size={15} /> New promo price</button>}
      {form && <div className="card col" style={{ gap: 10 }}>
        <b>{form.id ? "Edit promo price" : "New promo price"}</b>
        <div className="row wrap" style={{ gap: 10, alignItems: "flex-end" }}>
          <Field label="Name"><input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="e.g. CNY special" style={{ width: 260 }} /></Field>
          <Field label="Starts"><input className="input" type="date" value={form.starts} onChange={(e) => setForm({ ...form, starts: e.target.value })} /></Field>
          <Field label="Ends"><input className="input" type="date" value={form.ends} min={form.starts} onChange={(e) => setForm({ ...form, ends: e.target.value })} /></Field>
        </div>
        <Field label="Outlets"><OutletPick value={form.outlets} onChange={(v) => setForm({ ...form, outlets: v })} /></Field>
        <Field label="Items and their promotional price">
          <div className="col" style={{ gap: 6 }}>
            {form.items.map((i: any, k: number) => (
              <div key={k} className="row" style={{ gap: 8 }}><span className="grow">{i.name} <span className="small muted">normally {rm(i.max_price)}</span></span>
                <input className="input" type="number" step="0.01" min={0.01} value={i.promo_price} placeholder="Promo price" style={{ width: 120 }}
                  onChange={(e) => setForm({ ...form, items: form.items.map((x: any, j: number) => (j === k ? { ...x, promo_price: e.target.value } : x)) })} />
                <button type="button" className="btn ghost sm" onClick={() => setForm({ ...form, items: form.items.filter((_: any, j: number) => j !== k) })}><Trash2 size={13} /></button></div>))}
            <ItemPicker kinds={["SERVICE", "PACKAGE", "PRODUCT"]} placeholder="Add a treatment, package or product…"
              onPick={(it) => !form.items.some((x: any) => x.kind === it.t && x.id === it.id) && setForm({ ...form, items: [...form.items, { kind: it.t, id: it.id, name: it.name, max_price: it.max_price, promo_price: "" }] })} />
          </div></Field>
        <div className="row" style={{ gap: 8 }}>
          <button className="btn p" disabled={!form.name.trim() || !form.items.length || form.items.some((i: any) => !(Number(i.promo_price) > 0))} onClick={save}>Save promo price</button>
          <button className="btn ghost" onClick={() => setForm(null)}>Cancel</button></div>
        <span className="small muted">After saving, it must be authorised before staff can use it (editing it later needs authorising again). On an invoice staff pick the promotion on the item and the promo price is filled in.</span>
      </div>}
      {data.length > 4 && <SearchBox value={find} onChange={setFind} placeholder="Search promotions" />}
      {!data.length && !form && <div className="card muted">No promotions yet.</div>}
      <div className="grid g2">{data.filter((p: any) => matches(p, find)).map((p: any) => (
        <div key={p.id} className="card col" style={{ opacity: p.is_active ? 1 : 0.55 }}><div className="row"><b className="grow">{p.name}</b><Badge tone={p.live ? "green" : !p.is_active ? "grey" : "amber"}>{p.live ? "Live" : !p.is_active ? "Switched off" : p.authorised_by ? "Scheduled" : "Not authorised"}</Badge></div>
          <div className="small muted">{p.starts} → {p.ends}</div>
          <div className="small">{p.items.map((i: any) => `${i.name} ${rm(i.promo_price)}`).join(" · ")}</div>
          {can("promo.manage") && <div className="row" style={{ gap: 6 }}>
            {!p.authorised_by && p.is_active && <button className="btn sm p" onClick={() => run(() => api(`/promos/${p.id}/authorise`, { body: {} }))}>Authorise campaign</button>}
            <button className="btn sm" onClick={() => edit(p)}>Edit</button>
            {p.is_active ? <button className="btn sm ghost" onClick={() => confirm(`Remove ${p.name}? (Switched off if it was already used on invoices.)`) && run(() => api(`/promos/${p.id}`, { method: "DELETE" }))}>Remove</button>
              : <button className="btn sm ghost" onClick={() => run(() => api(`/promos/${p.id}`, { method: "PATCH", body: { is_active: true } }))}>Switch on</button>}</div>}
        </div>
      ))}</div></div>
  );
}

/* What each kind of offer is for, shown above Combos, Promo prices and Vouchers. */
function OffersGuide() {
  return (
    <div className="grid g3" style={{ marginBottom: 14 }}>
      <div className="card small"><b>Combos</b><div className="muted">A fixed price for a bundle of products, sold as one item. One product (DH Mask: buy 3 free 2 = 5 boxes for RM 444) or several (A + B = RM 298, A + B + C + D = RM 488).</div></div>
      <div className="card small"><b>Promo prices</b><div className="muted">A special price on single treatments, packages or products for a period, e.g. CNY: Facial RM 88 from 1–15 Feb. Needs authorising before staff can use it.</div></div>
      <div className="card small"><b>Vouchers</b><div className="muted">Ringgit off one item when the client has a voucher, e.g. Birthday voucher RM 80, Treatment voucher up to RM 200. Never more than the discount limit.</div></div>
    </div>
  );
}

/* Vouchers staff apply on an invoice item: Birthday voucher RM 80, Treatment voucher up to RM 200… */
function Vouchers() {
  const qc = useQueryClient();
  const { data = [] } = useQuery({ queryKey: ["vouchers", "all"], queryFn: () => api("/vouchers") });
  const [err, setErr] = useState<any>(null);
  const [form, setForm] = useState<any>(null);
  const run = async (fn: () => Promise<any>) => { setErr(null); try { await fn(); qc.invalidateQueries({ queryKey: ["vouchers"] }); return true; } catch (e) { setErr(e); return false; } };
  const save = async () => {
    const body = { name: form.name, amount: form.amount, up_to: form.up_to, scope: form.scope, starts: form.starts || null, ends: form.ends || null, is_active: form.is_active };
    if (await run(() => form.id ? api(`/vouchers/${form.id}`, { method: "PATCH", body }) : api("/vouchers", { body }))) setForm(null);
  };
  return (
    <div className="col">
      <ErrorText error={err} />
      <span className="small muted">A voucher takes ringgit off one item on the invoice. It never takes more than the item's discount limit (e.g. 35%): a fixed voucher is reduced to the limit, and an "up to" amount above it is refused. HQ and the Owner may go beyond.</span>
      {!form && <button className="btn p" style={{ alignSelf: "flex-start" }} onClick={() => setForm({ name: "", amount: "", up_to: false, scope: "ANY", starts: "", ends: "", is_active: true })}><Plus size={15} /> New voucher</button>}
      {form && <div className="card col" style={{ gap: 10 }}>
        <div className="row wrap" style={{ gap: 10, alignItems: "flex-end" }}>
          <Field label="Name"><input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="e.g. Birthday voucher" style={{ width: 240 }} /></Field>
          <Field label="Amount off (RM)"><input className="input" type="number" step="0.01" min={0.01} value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} style={{ width: 120 }} /></Field>
          <Field label="Staff give"><div className="tabs"><button type="button" className={!form.up_to ? "on" : ""} onClick={() => setForm({ ...form, up_to: false })}>Exactly this</button>
            <button type="button" className={form.up_to ? "on" : ""} onClick={() => setForm({ ...form, up_to: true })}>Up to this</button></div></Field>
          <Field label="For"><select className="input" value={form.scope} onChange={(e) => setForm({ ...form, scope: e.target.value })}>
            <option value="ANY">Any item</option><option value="SERVICE">Treatments</option><option value="PACKAGE">Packages</option><option value="PRODUCT">Products</option></select></Field>
          <Field label="Starts (optional)"><input className="input" type="date" value={form.starts || ""} onChange={(e) => setForm({ ...form, starts: e.target.value })} /></Field>
          <Field label="Ends (optional)"><input className="input" type="date" value={form.ends || ""} onChange={(e) => setForm({ ...form, ends: e.target.value })} /></Field>
        </div>
        <div className="row" style={{ gap: 8 }}>
          <button className="btn p" disabled={!form.name.trim() || !(Number(form.amount) > 0)} onClick={save}>Save voucher</button>
          <button className="btn ghost" onClick={() => setForm(null)}>Cancel</button></div>
      </div>}
      <div className="card flush"><table className="t"><thead><tr><th>Voucher</th><th className="num">Off</th><th>For</th><th>Dates</th><th>Status</th><th /></tr></thead><tbody>
        {data.map((v: any) => <tr key={v.id} style={{ opacity: v.is_active ? 1 : 0.55 }}><td className="b">{v.name}</td><td className="num">{v.up_to ? "up to " : ""}{rm(v.amount)}</td>
          <td className="small">{v.scope_label}</td><td className="small">{v.starts || v.ends ? `${v.starts || "…"} → ${v.ends || "…"}` : "Always"}</td>
          <td><Badge tone={v.live ? "green" : "grey"}>{v.live ? "Live" : v.is_active ? "Not running now" : "Off"}</Badge></td>
          <td><div className="row" style={{ gap: 6 }}><button className="btn sm" onClick={() => setForm({ ...v, starts: v.starts || "", ends: v.ends || "" })}>Edit</button>
            {v.is_active ? <button className="btn sm ghost" onClick={() => confirm(`Remove ${v.name}? (Switched off if it was already used.)`) && run(() => api(`/vouchers/${v.id}`, { method: "DELETE" }))}>Remove</button>
              : <button className="btn sm ghost" onClick={() => run(() => api(`/vouchers/${v.id}`, { method: "PATCH", body: { is_active: true } }))}>Switch on</button>}</div></td></tr>)}
        {!data.length && <tr><td className="empty" colSpan={6}>No vouchers yet</td></tr>}</tbody></table></div>
    </div>
  );
}

/* Combos: one or more products at one price, e.g. DH Mask ×5 = RM 444, A + B = RM 298, A + B + C + D = RM 488. */
function ProductSets() {
  const qc = useQueryClient();
  const { data = [] } = useQuery({ queryKey: ["product-sets"], queryFn: () => api("/product-sets") });
  const [err, setErr] = useState<any>(null);
  const [form, setForm] = useState<any>(null);
  const [find, setFind] = useState("");
  const run = async (fn: () => Promise<any>) => { setErr(null); try { await fn(); qc.invalidateQueries({ queryKey: ["product-sets"] }); return true; } catch (e) { setErr(e); return false; } };
  const worth = form ? form.items.reduce((a: number, i: any) => a + Number(i.max_price) * (Number(i.qty) || 1), 0) : 0;
  const save = async () => {
    const body = { name: form.name.trim() || form.items.map((i: any) => i.name).join(" + ").slice(0, 120), price: form.price, starts: form.starts || null, ends: form.ends || null, outlets: form.outlets,
      show_in_app: form.show_in_app, items: form.items.map((i: any) => ({ product: i.product, qty: Number(i.qty) || 1 })) };
    if (await run(() => form.id ? api(`/product-sets/${form.id}`, { method: "PATCH", body }) : api("/product-sets", { body }))) setForm(null);
  };
  return (
    <div className="col">
      <ErrorText error={err} />
      {!form && <button className="btn p" style={{ alignSelf: "flex-start" }} onClick={() => setForm({ name: "", price: "", starts: "", ends: "", outlets: [], show_in_app: false, items: [] })}><Plus size={15} /> New combo</button>}
      {form && <div className="card col" style={{ gap: 10 }}>
        <b>{form.id ? "Edit combo" : "New combo"}</b>
        <Field label="Products in the combo (one product with a quantity, e.g. 5 × DH Mask, or several products)">
          <div className="col" style={{ gap: 6 }}>
            {form.items.map((i: any, k: number) => (
              <div key={k} className="row" style={{ gap: 8 }}><span className="grow">{i.name} <span className="small muted">{rm(i.max_price)} each</span></span>
                <span className="small">Qty</span><input className="input" type="number" min={1} value={i.qty} style={{ width: 70 }}
                  onChange={(e) => setForm({ ...form, items: form.items.map((x: any, j: number) => (j === k ? { ...x, qty: e.target.value } : x)) })} />
                <button type="button" className="btn ghost sm" onClick={() => setForm({ ...form, items: form.items.filter((_: any, j: number) => j !== k) })}><Trash2 size={13} /></button></div>))}
            <ItemPicker kinds={["PRODUCT"]} placeholder="Add a product…" onPick={(it) => !form.items.some((x: any) => x.product === it.id) && setForm({ ...form, items: [...form.items, { product: it.id, name: it.name, max_price: it.max_price, qty: 1 }] })} />
          </div></Field>
        <div className="row wrap" style={{ gap: 10, alignItems: "flex-end" }}>
          <Field label="Combo price (RM)"><input className="input" type="number" step="0.01" min={0.01} value={form.price} onChange={(e) => setForm({ ...form, price: e.target.value })} style={{ width: 130 }} /></Field>
          <Field label="Name"><input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder={form.items.map((i: any) => i.name).join(" + ").slice(0, 60) || "e.g. Buy 3 free 2, Glow set"} style={{ width: 280 }} /></Field>
          <Field label="Starts (optional)"><input className="input" type="date" value={form.starts || ""} onChange={(e) => setForm({ ...form, starts: e.target.value })} /></Field>
          <Field label="Ends (optional)"><input className="input" type="date" value={form.ends || ""} onChange={(e) => setForm({ ...form, ends: e.target.value })} /></Field>
        </div>
        {form.items.length > 0 && <span className="small muted">Bought separately: {rm(worth)}{Number(form.price) > 0 && worth > Number(form.price) ? ` · client saves ${rm(worth - Number(form.price))}` : ""}</span>}
        <Field label="Outlets"><OutletPick value={form.outlets} onChange={(v) => setForm({ ...form, outlets: v })} /></Field>
        <label className="row small"><input type="checkbox" checked={form.show_in_app} onChange={(e) => setForm({ ...form, show_in_app: e.target.checked })} /> Show in the client app</label>
        <div className="row" style={{ gap: 8 }}>
          <button className="btn p" disabled={form.items.reduce((a: number, i: any) => a + (Number(i.qty) || 1), 0) < 2 || !(Number(form.price) > 0)} onClick={() => save()}>Save combo</button>
          <button className="btn ghost" onClick={() => setForm(null)}>Cancel</button></div>
        <span className="small muted">On the invoice the combo shows as one item at the combo price; each product is still taken out of stock and counted in product reports.</span>
      </div>}
      {data.length > 4 && <SearchBox value={find} onChange={setFind} placeholder="Search combos by name or product" />}
      {!data.length && !form && <div className="card muted">No combos yet.</div>}
      <div className="grid g2">{data.filter((s: any) => matches({ n: s.name, p: s.products.map((x: any) => x.name).join(" ") }, find)).map((st: any) => (
        <div key={st.id} className="card col" style={{ opacity: st.is_active ? 1 : 0.55 }}>
          <div className="row"><b className="grow">{st.name}</b><b>{rm(st.price)}</b></div>
          <div className="small">{st.products.map((x: any) => `${x.qty > 1 ? `${x.qty}× ` : ""}${x.name}`).join(" + ")}</div>
          <div className="small muted">Worth {rm(st.worth)} · {st.live ? "Live" : st.is_active ? "Not running now" : "Switched off"}{st.show_in_app ? " · in the app" : ""}{st.starts || st.ends ? ` · ${st.starts || "…"} → ${st.ends || "…"}` : ""}</div>
          <div className="row" style={{ gap: 6 }}>
            <button className="btn sm" onClick={() => setForm({ id: st.id, name: st.name, price: st.price, starts: st.starts || "", ends: st.ends || "", outlets: st.outlets, show_in_app: st.show_in_app,
              items: st.products.map((x: any) => ({ product: x.product, name: x.name, max_price: x.max_price, qty: x.qty })) })}>Edit</button>
            {st.is_active ? <button className="btn sm ghost" onClick={() => confirm(`Remove ${st.name}? (Switched off if it was already sold.)`) && run(() => api(`/product-sets/${st.id}`, { method: "DELETE" }))}>Remove</button>
              : <button className="btn sm ghost" onClick={() => run(() => api(`/product-sets/${st.id}`, { method: "PATCH", body: { is_active: true } }))}>Switch on</button>}</div>
        </div>))}</div>
    </div>
  );
}

/* A package's total price, what she has paid and what she still owes, with each payment taken here. */
const METHOD_NAME: Record<string, string> = { CARD: "Card", CASH: "Cash", DUITNOW: "DuitNow", EWALLET: "E-wallet", WALLET: "Wallet", STRIPE: "Online" };
function PackageMoney({ bal, clientId, onChanged, compact }: { bal: any; clientId?: number; onChanged?: () => void; compact?: boolean }) {
  const { can } = useAuth();
  const m = bal.money;
  if (!m) return null;
  const owing = Number(bal.client_owing), total = m.total_price != null ? Number(m.total_price) : null;
  const setPrice = async () => {
    const v = prompt(`Total price of this package (what she agreed to pay in full).\nShe still owes ${rm(owing)}, so the total can't be less than that.`,
      m.total_price ?? m.old_order?.total ?? "");
    if (v === null) return;
    try { await api(`/clients/${clientId}/packages/${bal.id}/price`, { body: { price: v.trim() } }); onChanged?.(); }
    catch (e: any) { alert(e?.message || "Couldn't save the total"); }
  };
  const edit = clientId && can("sales.pos") && m.price_source !== "invoice";
  return (
    <div className="small" style={{ marginTop: 4 }}>
      {total != null ? <>
        <div className="row wrap" style={{ gap: 12 }}>
          <span>Total <b>{rm(total)}</b></span><span>Paid <b style={{ color: "#3B7A57" }}>{rm(m.paid)}</b></span>
          {owing > 0 ? <span>Owes <b style={{ color: "#A4452C" }}>{rm(owing)}</b></span> : <span style={{ color: "#3B7A57" }}>Fully paid</span>}
          {edit && <button className="btn ghost sm" onClick={setPrice}>Edit total</button>}</div>
        {!compact && <div className="bar" style={{ height: 6, marginTop: 4 }}><div style={{ width: `${total ? Math.min(100, (Number(m.paid) / total) * 100) : 0}%`, background: "#3B7A57" }} /></div>}
      </> : <div className="row wrap" style={{ gap: 8 }}>
        <span className="muted">Total price not recorded{Number(m.paid_here) > 0 ? ` · ${rm(m.paid_here)} paid in this system so far` : ""}</span>
        {edit && <button className="btn ghost sm" onClick={setPrice}>Set total price</button>}</div>}
      {m.old_order && m.price_source !== "old_order" && <div className="muted">Previous-system order {m.old_order.reference}: {rm(m.old_order.total)}{m.old_order.paid != null ? `, ${rm(m.old_order.paid)} paid` : ""} (may include other items)</div>}
      {!compact && m.payments.length > 0 && <div className="muted" style={{ marginTop: 2 }}>Paid here: {m.payments.map((x: any) =>
        `${x.at ? new Date(x.at).toLocaleDateString(LOC, { day: "numeric", month: "short", year: "numeric" }) : ""} ${rm(x.amount)}${x.method ? ` (${METHOD_NAME[x.method] || x.method})` : ""} · ${x.invoice}`).join("  ·  ")}</div>}
    </div>
  );
}

/* Money towards what she owes from the previous system: the general balance or one package. */
function BalancePayment({ client, balance, onClose }: { client: any; balance: any; onClose: (done: boolean) => void }) {
  const { me } = useAuth();
  const owed = Number(balance ? balance.client_owing : client.outstanding);
  const [typed, setAmount] = useState("");
  const [split, setSplit] = useState(false);
  const { types } = usePaymentSetup();
  const [payLines, setPayLines] = useState<PayLine[]>([]);
  useEffect(() => { if (types.length && !payLines.length) setPayLines([newLine(types)]); }, [types.length]); // eslint-disable-line react-hooks/exhaustive-deps
  const amount = split ? String(Math.round(payLines.reduce((a, l) => a + (Number(l.amount) || 0), 0) * 100) / 100) : typed;
  const payProblem = !payLines.length ? "Choose the payment type"
    : split ? (payLines.map((l) => lineProblem(l, types)).find(Boolean) || "") : lineProblem({ ...payLines[0], amount: amount || "0" }, types);
  const [also, setAlso] = useState(!!balance && Number(client.outstanding) > 0);
  const herId = client.consultant || client.consultant_match?.id || "";
  const herName = client.consultant ? client.consultant_name : client.consultant_match?.name;
  // sales credit: her consultant by default; can be split between up to 3 staff (e.g. 60% / 40%)
  const [credits, setCredits] = useState<any[]>(herId ? [{ staff: String(herId), share: "100" }] : []);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<any>(null);
  const { data: staff = [] } = useQuery({ queryKey: ["staff", me?.outlet], queryFn: () => list(`/staff?limit=300${me?.outlet ? `&outlet=${me.outlet}` : ""}`) });
  // her consultant is credited by default — even one from another outlet, or one named only in the old system
  const consultantName = client.consultant_name || client.legacy_consultant || "";
  useEffect(() => {
    if (credits.length || herId || !consultantName || !staff.length) return;
    const n = consultantName.trim().toLowerCase();
    const hit = staff.find((x: any) => (x.name || "").trim().toLowerCase() === n);
    if (hit) setCredits([{ staff: String(hit.id), share: "100" }]);
  }, [staff.length]); // eslint-disable-line react-hooks/exhaustive-deps
  const go = async () => {
    setErr(null); setBusy(true);
    try {
      setDone(await api(`/clients/${client.id}/balance-payment`, { body: { ...(split ? { payments: toBody(payLines) } : toBody([{ ...payLines[0], amount }])[0]), balance: balance?.id || undefined,
        also_general: also, credits: credits.filter((c) => c.staff).map((c) => ({ staff_id: Number(c.staff), share: Number(c.share) })) } }));
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Modal title={balance ? `Payment · ${balance.service_name}` : "Payment towards previous-system balance"} onClose={() => onClose(!!done)}>
      {done ? <div className="col">
        <div className="note">Recorded. Receipt <b>{done.invoice}</b>.{done.unlocked ? ` ${done.unlocked} session(s) unlocked.` : ""}
          {done.package_owing != null ? ` Still owed on this package: ${rm(done.package_owing)}.` : ""} Previous-system balance now {rm(done.outstanding)}.</div>
        <button className="btn p" onClick={() => onClose(true)}>Done</button></div> : <div className="col">
        <div className="muted small">{client.name} owes {balance ? "on this package" : "from the previous system"}</div>
        <div style={{ fontSize: 26, fontWeight: 600 }}>{rm(owed)}</div>
        {balance && <PackageMoney bal={balance} compact />}
        {balance?.sessions_locked > 0 && <span className="small">{balance.sessions_locked} locked session(s) unlock in proportion to what she pays.</span>}
        {split ? <div className="small">Paying now in total: <b>{rm(amount)}</b>{Number(amount) > owed && <span style={{ color: "#A4452C" }}> — more than she owes</span>}</div> :
        <Field label="Amount she is paying now"><div className="row" style={{ gap: 8 }}><input className="input" type="number" step="0.01" min={0.01} max={owed} placeholder="e.g. 500" autoFocus value={typed} onChange={(e) => setAmount(e.target.value)} style={{ width: 160 }} />
          <button type="button" className="btn ghost sm" onClick={() => setAmount(owed.toFixed(2))}>Pays all {rm(owed)}</button></div></Field>}
        <PaymentLines lines={payLines} onChange={(l) => { setPayLines(l); if (split && l.length === 1) { setSplit(false); setAmount(l[0].amount); } }} balance={owed} split={split} hideAmount={!split} />
        {!split && <button type="button" className="btn ghost sm" style={{ alignSelf: "flex-start" }} onClick={() => {
          setPayLines([{ ...payLines[0], amount: typed }, newLine(types)]); setSplit(true); }}>+ Split into several payments (e.g. part cash, part card)</button>}
        <CreditSplit l={{ credits }} client={client} amount={Number(amount) || 0} onChange={setCredits} title="SALES CREDIT (COMMISSION) · OPTIONAL"
          staff={herId && !staff.some((x: any) => String(x.id) === String(herId)) ? [...staff, { id: herId, name: `${herName || "Her consultant"} — her consultant` }] : staff} />
        {balance && Number(client.outstanding) > 0 && <label className="row small"><input type="checkbox" checked={also} onChange={(e) => setAlso(e.target.checked)} />
          Also take it off her previous-system balance ({rm(client.outstanding)}) — tick if that balance includes this package</label>}
        <ErrorText error={err} />
        {Number(amount) > 0 && payProblem && !payProblem.endsWith("enter the amount") && <span className="small" style={{ color: "#A4452C" }}>{payProblem}</span>}
        <button className="btn p" disabled={busy || !(Number(amount) > 0) || Number(amount) > owed || (!!payProblem && !payProblem.endsWith("enter the amount")) || (credits.length > 0 && !!creditProblem({ credits }))} onClick={go}>
          {!(Number(amount) > 0) ? "Enter the amount she is paying" : Number(amount) > owed ? `More than she owes (${rm(owed)})` : Number(amount) < owed ? `Record ${rm(amount)} (balance ${rm(owed - Number(amount))})` : `Record ${rm(amount)} — paid in full`}</button>
      </div>}
    </Modal>
  );
}

/* Client profile: her bills, what she has paid (every instalment) and the balance; take the next payment. */
function ClientBills({ clientId }: { clientId: number }) {
  const { can } = useAuth();
  const qc = useQueryClient();
  const { data = [] } = useQuery({ queryKey: ["client-bills", clientId], queryFn: () => list(`/invoices?client=${clientId}&limit=100`) });
  const [open, setOpen] = useState<number | null>(null);
  const [paying, setPaying] = useState<any>(null);
  const [editPay, setEditPay] = useState<any>(null);
  const live = data.filter((i: any) => i.status !== "VOID");
  const owed = live.filter((i: any) => i.status === "UNPAID").reduce((a: number, i: any) => a + Number(i.balance), 0);
  const paid = live.reduce((a: number, i: any) => a + Number(i.paid_amount || 0), 0);
  if (!live.length) return null;
  return (
    <div className="col" style={{ marginBottom: 14 }}>
      <h3 className="b" style={{ fontFamily: "Inter", margin: "14px 0 0" }}>Bills & payments</h3>
      <div className="row small" style={{ gap: 18 }}><span>Paid <b>{rm(paid)}</b></span><span style={{ color: owed > 0 ? "#A4452C" : undefined }}>Balance <b>{rm(owed)}</b></span></div>
      <table className="t"><thead><tr><th>Invoice</th><th className="num">Total</th><th className="num">Paid</th><th className="num">Balance</th><th /></tr></thead>
        <tbody>{live.map((i: any) => (<Fragment key={i.id}>
          <tr style={{ cursor: "pointer" }} onClick={() => setOpen(open === i.id ? null : i.id)}>
            <td><b>{i.code}</b><div className="small muted">{new Date(i.created_at).toLocaleDateString(LOC)} · {i.lines.map((l: any) => l.name).join(", ").slice(0, 60)}</div>
              {i.refund_status && <Badge tone="red">{i.refund_status === "REFUNDED" ? "refunded" : "partly refunded"}</Badge>}</td>
            <td className="num">{rm(i.total)}</td><td className="num">{rm(i.paid_amount)}</td>
            <td className="num b" style={{ color: Number(i.balance) > 0 ? "#A4452C" : undefined }}>{i.status === "PAID" ? "—" : rm(i.balance)}</td>
            <td className="num">{i.status === "UNPAID" && can("sales.pos") && <button className="btn sm p" onClick={(e) => { e.stopPropagation(); setPaying(i); }}>
              {Number(i.paid_amount) > 0 ? "Record payment" : "Take payment"}</button>}</td></tr>
          {open === i.id && <tr key={`${i.id}-p`}><td colSpan={5} style={{ background: "#FBF6F3" }}>
            {i.payments?.length ? <table className="t"><tbody>{i.payments.map((p: any) => (
              <tr key={p.id}><td className="small">{fmtDateTime(p.at)}</td><td className="small">{p.method}{p.ref && ` · ${p.ref}`}
                {p.editable && can("payments.edit_method") && <button className="btn ghost sm" style={{ padding: "0 4px" }} onClick={() => setEditPay({ inv: i.id, pay: p.id })}>Edit method</button>}</td>
                <td className="num small">{rm(p.amount)}</td><td className="num small muted">balance {rm(p.balance_after)}</td></tr>))}</tbody></table>
              : <span className="small muted">No payments yet.</span>}
          </td></tr>}
        </Fragment>))}</tbody></table>
      {editPay && <ChangePaymentMethod invoiceId={editPay.inv} paymentId={editPay.pay} onClose={() => setEditPay(null)} />}
      {paying && <PayModal inv={paying} onClose={() => { setPaying(null); qc.invalidateQueries({ queryKey: ["client-bills", clientId] }); qc.invalidateQueries({ queryKey: ["invoices"] }); qc.invalidateQueries({ queryKey: ["client", clientId] }); }} />}
    </div>
  );
}

/* ---------------- History carried over from the previous system ---------------- */
function ClientHistory({ clientId, full }: { clientId: number; full?: boolean }) {
  const [kind, setKind] = useState("");
  const [page, setPage] = useState(1);
  const [find, setFind] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const { data } = useQuery({ queryKey: ["client-history", clientId, kind, page, find],
    queryFn: () => api(`/clients/${clientId}/history?page=${page}${kind ? `&kind=${kind}` : ""}${find ? `&find=${encodeURIComponent(find)}` : ""}`) });
  if (!data) return null;
  const counts: Record<string, number> = data.counts || {};
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  if (!total) return full ? <div className="small muted">Nothing from the previous system for this client.</div> : null;
  const pick = (k: string) => { setKind(k); setPage(1); };
  return (
    <>
      <div className="row" style={{ justifyContent: "space-between", alignItems: "center" }}>
        <h3 className="b" style={{ fontFamily: "Inter" }}>History from the previous system</h3>
        {!full && <a className="btn sm ghost" href={`/clients/${clientId}/history`} target="_blank" rel="noreferrer">Open full view</a>}</div>
      <div className="row" style={{ gap: 6, flexWrap: "wrap", marginBottom: 8 }}>
        <button className={`btn sm ${kind === "" ? "primary" : "ghost"}`} onClick={() => pick("")}>All ({total})</button>
        {Object.entries(counts).map(([k, n]) => (
          <button key={k} className={`btn sm ${kind === k ? "primary" : "ghost"}`} onClick={() => pick(k)}>{data.labels[k] || k} ({n})</button>))}
      </div>
      <div style={{ marginBottom: 8 }}><SearchBox value={find} onChange={(v: string) => { setFind(v); setPage(1); }} placeholder="Find by order no., treatment, staff, outlet…" /></div>
      <div className="card flush"><table className="t">
        <thead><tr><th>Date</th>{!kind && <th>Type</th>}<th>Details</th>{full && <th>Staff</th>}<th className="num">Qty</th><th className="num">Amount</th></tr></thead>
        <tbody>{data.results.map((r: any) => (
          <tr key={r.id} style={{ cursor: "pointer" }} onClick={() => setOpen(r.id)} title="Click for full details and linked records">
            <td className="small" style={{ whiteSpace: "nowrap" }}>{r.at ? fmtDateTime(r.at) : "—"}</td>
            {!kind && <td className="small">{data.labels[r.kind] || r.kind}</td>}
            <td className="small"><div>{r.description}</div><div className="muted">{[r.reference, r.outlet, !full && r.staff, r.status].filter(Boolean).join(" · ")}</div></td>
            {full && <td className="small">{r.staff}</td>}
            <td className="num">{r.qty != null && Number(r.qty) !== 0 ? Number(r.qty) : ""}</td>
            <td className="num">{r.amount != null ? rm(r.amount) : ""}</td></tr>))}
          {!data.results.length && <tr><td className="empty" colSpan={6}>Nothing matches "{find}"</td></tr>}
        </tbody></table></div>
      <div className="row" style={{ gap: 8, marginTop: 8 }}>
        {page > 1 && <button className="btn sm ghost" onClick={() => setPage(page - 1)}>Newer</button>}
        {data.has_more && <button className="btn sm ghost" onClick={() => setPage(page + 1)}>Older</button>}
        <span className="small muted">Read-only. Click a row for every detail and the records linked to it.</span>
      </div>
      {open && <HistoryDetail clientId={clientId} recId={open} onOpen={setOpen} onClose={() => setOpen(null)} />}
    </>
  );
}

/* One previous-system record in full, with the sale / payments / redemptions on the same order and the package it became. */
function HistoryDetail({ clientId, recId, onOpen, onClose }: { clientId: number; recId: number; onOpen: (id: number) => void; onClose: () => void }) {
  const { data, error } = useQuery({ queryKey: ["client-history-item", clientId, recId], queryFn: () => api(`/clients/${clientId}/history/${recId}`) });
  const r = data?.record;
  const label = (k: string) => data?.labels?.[k] || k;
  return (
    <Modal title={r ? `${label(r.kind)}${r.reference ? ` · ${r.reference}` : ""}` : "Previous-system record"} onClose={onClose}>
      <ErrorText error={error} />
      {!r ? <div className="small muted">Loading…</div> : <div className="col" style={{ gap: 12, maxHeight: "70vh", overflowY: "auto" }}>
        <div className="small muted">{data.client.name} · {data.client.code}</div>
        <table className="t small"><tbody>
          {([["Date", r.at ? fmtDateTime(r.at) : ""], ["Type", label(r.kind)], ["Reference", r.reference], ["Outlet", r.outlet], ["Details", r.description],
            ["Staff", r.staff], ["Status", r.status], ["Quantity", r.qty != null && Number(r.qty) !== 0 ? String(Number(r.qty)) : ""],
            ["Amount", r.amount != null ? rm(r.amount) : ""]] as [string, string][]).filter(([, v]) => v)
            .concat(Object.entries(r.data || {}).map(([k, v]) => [k, String(v)] as [string, string]))
            .map(([k, v]) => <tr key={k}><td className="muted" style={{ width: "40%" }}>{k}</td><td>{v}</td></tr>)}
        </tbody></table>
        {data.packages.length > 0 && <div>
          <h3 className="b" style={{ fontFamily: "Inter", fontSize: 15 }}>In this system now</h3>
          {data.packages.map((p: any) => (
            <div key={p.id} className="card" style={{ padding: 10, marginTop: 6 }}>
              <div className="row"><b className="grow">{p.service_name}</b><span><b>{p.sessions_left}</b> of {p.sessions_total} left{p.sessions_locked > 0 && <span style={{ color: "#A4452C" }}> · {p.sessions_locked} locked</span>}</span></div>
              <div className="small muted">{p.expires ? `Expires ${p.expires}` : "No expiry"}{p.note && ` · ${p.note}`}</div>
              <PackageMoney bal={p} compact /></div>))}
        </div>}
        <div>
          <h3 className="b" style={{ fontFamily: "Inter", fontSize: 15 }}>Linked records{data.references.length ? ` (${data.references.join(", ")})` : ""}</h3>
          {!data.related.length ? <div className="small muted">No other records on this order.</div> :
            <table className="t small"><tbody>{data.related.map((x: any) => (
              <tr key={x.id} style={{ cursor: "pointer" }} onClick={() => onOpen(x.id)}>
                <td style={{ whiteSpace: "nowrap" }}>{x.at ? fmtDateTime(x.at) : "—"}</td><td>{label(x.kind)}</td>
                <td><div>{x.description}</div><div className="muted">{[x.reference, x.outlet, x.staff, x.status].filter(Boolean).join(" · ")}</div></td>
                <td className="num">{x.amount != null ? rm(x.amount) : x.qty != null && Number(x.qty) ? `× ${Number(x.qty)}` : ""}</td></tr>))}
            </tbody></table>}
        </div>
      </div>}
    </Modal>
  );
}

/* Full-page view of a client's previous-system history. */
export function ClientHistoryPage() {
  const id = Number(window.location.pathname.split("/")[2]);
  const { data: c } = useQuery({ queryKey: ["client", id], queryFn: () => api(`/clients/${id}`) });
  return (
    <Page title={c ? `${c.name} — previous-system history` : "Previous-system history"} sub={c ? `${c.code}${c.phone ? ` · ${c.phone}` : ""}` : ""}>
      <ClientHistory clientId={id} full />
    </Page>
  );
}

/* Consultant names from the previous system → staff here, so every client gets her consultant in one go. */
function LinkConsultants({ onClose }: { onClose: () => void }) {
  const { data: rows } = useQuery({ queryKey: ["legacy-consultants"], queryFn: () => api("/clients/legacy-consultants") });
  const { data: staff = [] } = useQuery({ queryKey: ["staff", "all"], queryFn: () => list("/staff?limit=500") });
  const [pick, setPick] = useState<Record<string, string>>({});
  const [err, setErr] = useState<any>(null);
  const [done, setDone] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (rows) setPick(Object.fromEntries(rows.filter((r: any) => r.suggested).map((r: any) => [r.name, String(r.suggested.id)]))); }, [rows]);
  const chosen = (rows || []).filter((r: any) => pick[r.name]);
  const count = chosen.reduce((a: number, r: any) => a + r.clients, 0);
  const save = async () => {
    setErr(null); setBusy(true);
    try { setDone(await api("/clients/legacy-consultants", { body: { links: chosen.map((r: any) => ({ name: r.name, staff_id: Number(pick[r.name]) })) } })); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Modal title="Link old-system consultants" onClose={onClose}>
      {done ? <div className="col"><div className="note">{done.linked} clients now have their consultant.</div><button className="btn p" onClick={onClose}>Done</button></div> :
      <div className="col">
        <span className="small">Each name is how the previous system recorded the consultant. Choose the staff member it is (best guesses are filled in), then link: those clients get her as their consultant, and her commission is credited by default when they pay.</span>
        {!rows ? <div className="small muted">Loading…</div> : !rows.length ? <div className="note small">Every client with an old-system consultant is already linked.</div> :
        <div style={{ maxHeight: 380, overflow: "auto" }}><table className="t small"><thead><tr><th>Old system</th><th className="num">Clients</th><th>Staff here</th></tr></thead><tbody>
          {rows.map((r: any) => <tr key={r.name}><td className="b">{r.name}</td><td className="num">{r.clients}</td>
            <td><select className="input" value={pick[r.name] || ""} onChange={(e) => setPick({ ...pick, [r.name]: e.target.value })}>
              <option value="">Leave for now</option>{staff.map((x: any) => <option key={x.id} value={x.id}>{x.name}{x.outlet_name ? ` · ${x.outlet_name}` : ""}</option>)}</select></td></tr>)}
        </tbody></table></div>}
        <ErrorText error={err} />
        <button className="btn p" disabled={busy || !count} onClick={save}>Link {count} client{count === 1 ? "" : "s"}</button>
        <p className="small muted">Clients who already have a consultant aren't changed. Logged in the audit trail.</p>
      </div>}
    </Modal>
  );
}

/* ---------------- Clients ---------------- */
export function Clients() {
  const { can, me } = useAuth() as any;
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [has, setHas] = useState("");
  const [selId, setSelId] = useState<number | null>(null);
  const [err, setErr] = useState<any>(null);
  const { data = [] } = useQuery({ queryKey: ["clients", q, has], queryFn: () => list(`/clients?limit=100&q=${encodeURIComponent(q)}${has ? `&has=${has}` : ""}`) });
  const { data: sel } = useQuery({ queryKey: ["client", selId], enabled: !!selId, queryFn: () => api(`/clients/${selId}`) });
  const { data: pkgs = [] } = useQuery({ queryKey: ["pkgs", selId], enabled: !!selId, queryFn: () => api(`/clients/${selId}/packages`) });
  const [balPay, setBalPay] = useState<any>(null);
  const collect = async (o: any) => {
    const n = o.quantity === 1 ? 1 : Number(prompt(`How many ${o.product_name} is ${sel.name} taking now? (${o.quantity} waiting)`, "1"));
    if (!n) return;
    if (o.quantity === 1 && !confirm(`Hand over 1 × ${o.product_name} to ${sel.name}?`)) return;
    setErr(null);
    try { await api(`/products-owed/${o.id}/collect`, { body: { quantity: n } }); qc.invalidateQueries({ queryKey: ["client", selId] }); qc.invalidateQueries({ queryKey: ["clients"] }); }
    catch (e) { setErr(e); }
  };
  const adjust = async (p: any) => {
    const n = Number(prompt(p.sessions_locked > 0
      ? `${p.sessions_locked} sessions of ${p.service_name} are locked until the client pays. How many to release (add)? Use a negative number to remove.`
      : `Sessions to add to ${p.service_name} (use a negative number to remove):`, p.sessions_locked > 0 ? String(p.sessions_locked) : "1"));
    if (!n) return;
    const reason = prompt("Reason (kept in the audit trail):", Number(p.client_owing) > 0 ? "Client paid the balance" : "");
    if (!reason) return;
    setErr(null);
    try { await api(`/clients/${selId}/packages/${p.id}/adjust`, { body: { sessions: n, reason } }); qc.invalidateQueries({ queryKey: ["pkgs", selId] }); }
    catch (e) { setErr(e); }
  };
  const [tempPw, setTempPw] = useState<any>(null);
  const setPw = async (c: any) => {
    if (!confirm(`${c.has_password ? "Reset" : "Set"} the app password for ${c.name}? You'll see a temporary password to give her.`)) return;
    setErr(null);
    try { setTempPw(await api(`/clients/${c.id}/set-password`, { body: {} })); qc.invalidateQueries({ queryKey: ["client", c.id] }); }
    catch (e) { setErr(e); }
  };
  const changePhone = async (c: any) => {
    const p = prompt(`New mobile number for ${c.name}. She'll sign in with it from now on (same password). Her old number stays on record.`, "");
    if (!p) return;
    setErr(null);
    try { await api(`/clients/${c.id}/change-phone`, { body: { phone: p } }); qc.invalidateQueries({ queryKey: ["client", c.id] }); qc.invalidateQueries({ queryKey: ["clients"] }); }
    catch (e) { setErr(e); }
  };
  const [adding, setAdding] = useState(false);
  const [picked, setPicked] = useState<number[]>([]);
  const [assignFor, setAssignFor] = useState<number[] | null>(null);
  const canAssign = can("clients.assign");
  const [linking, setLinking] = useState(false);
  const tabs: [string, string][] = [["", "All clients"], ["owed", "Products waiting"], ["outstanding", "Owes money"]];
  return (
    <Page title="Clients" actions={<><input className="input" style={{ width: 260 }} placeholder="Search name, phone, code, membership" value={q} onChange={(e) => setQ(e.target.value)} />
      {canAssign && <button className="btn" onClick={() => setLinking(true)}>Link old-system consultants</button>}
      {can("bookings.outlet", "bookings.all") && <button className="btn p" onClick={() => setAdding(true)}><Plus size={15} />Add client</button>}</>}>
      {linking && <LinkConsultants onClose={() => { setLinking(false); qc.invalidateQueries({ queryKey: ["clients"] }); if (selId) qc.invalidateQueries({ queryKey: ["client", selId] }); }} />}
      <div className="row" style={{ gap: 8, marginBottom: 12 }}>{tabs.map(([k, l]) => (
        <button key={k} className={`btn ${has === k ? "primary" : "ghost"}`} onClick={() => setHas(k)}>{l}</button>))}
        {canAssign && picked.length > 0 && <><span className="grow" /><span className="small b">{picked.length} selected</span>
          <button className="btn p" onClick={() => setAssignFor(picked)}>Assign consultant…</button><button className="btn ghost" onClick={() => setPicked([])}>Clear</button></>}</div>
      <div className="card flush"><table className="t">
        <thead><tr>{canAssign && <th style={{ width: 30 }}><input type="checkbox" aria-label="Select all" checked={data.length > 0 && data.every((c: any) => picked.includes(c.id))}
          onChange={(e) => setPicked(e.target.checked ? Array.from(new Set([...picked, ...data.map((c: any) => c.id)])) : picked.filter((i) => !data.some((c: any) => c.id === i)))} /></th>}
          <th>Client</th><th>Tier</th><th>Consultant</th><th className="num">Products waiting</th><th className="num">Owes</th><th className="num">Wallet</th></tr></thead>
        <tbody>{data.map((c: any) => (
          <tr key={c.id} onClick={() => { setErr(null); setTempPw(null); setSelId(c.id); }} style={{ cursor: "pointer" }}>
            {canAssign && <td onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label={`Select ${c.name}`} checked={picked.includes(c.id)} onChange={(e) => setPicked(e.target.checked ? [...picked, c.id] : picked.filter((i) => i !== c.id))} /></td>}
            <td><div className="row"><Avatar name={c.name} /><div><b>{c.name}</b><div className="small muted">{c.code}{c.legacy_code && ` · ${c.legacy_code}`} · {c.phone || "no number"}{!c.has_app_login && " · no app login"}</div></div></div></td>
            <td><Badge tone="bronze">{c.tier}</Badge></td><td className="small">{c.consultant_name || (c.legacy_consultant ? <span className="muted">{c.legacy_consultant} (old system)</span> : "—")}</td>
            <td className="num">{c.products_owed || "—"}</td><td className="num">{Number(c.outstanding) > 0 ? rm(c.outstanding) : "—"}</td><td className="num">{rm(c.wallet_balance)}</td></tr>
        ))}</tbody></table></div>
      {selId && sel && (
        <Drawer title={sel.name} onClose={() => { setSelId(null); setTempPw(null); }}>
          <div className="small muted">{sel.code}{sel.membership_no && sel.membership_no !== sel.code && ` · ${sel.membership_no}`}{sel.legacy_code && ` · ${sel.legacy_code}`} · {sel.phone || "no number"} · {sel.tier}{sel.gender && ` · ${sel.gender}`}</div>
          {(Number(sel.legacy_total_sales) > 0 || sel.legacy_last_visit) && <div className="small muted">Previous system: spent {rm(sel.legacy_total_sales)}, paid {rm(sel.legacy_total_paid)}{sel.legacy_last_visit && ` · last visit ${fmtDateTime(sel.legacy_last_visit)}`}</div>}
          {!sel.has_app_login && <div className="note small">This client shares a phone number with another client, so she can't sign in to the app until she has her own number.
            {can("bookings.outlet", "bookings.all") && <> Use <b>Change mobile</b> to give her own number.</>}</div>}
          {can("bookings.outlet", "bookings.all") && <div className="card row" style={{ marginTop: 8 }}>
            <div className="grow small"><b>App login</b> · username {sel.has_app_login ? sel.phone : "none yet"}<div className="muted">{sel.has_app_login ? (sel.has_password ? "Has a password" : "No password yet") : "Needs her own mobile number"}</div></div>
            <button className="btn sm" onClick={() => changePhone(sel)}>Change mobile</button>
            {sel.has_app_login && <button className="btn sm" onClick={() => setPw(sel)}>{sel.has_password ? "Reset password" : "Set password"}</button>}</div>}
          {sel.previous_phones?.length > 0 && <div className="small muted"><b>Numbers used before:</b> {sel.previous_phones.map((p: any) => `${p.phone} (until ${fmtDateTime(p.used_until)}${p.changed_by ? `, changed by ${p.changed_by}` : ""})`).join("; ")}</div>}
          {tempPw && <div className="note small">Temporary password for {tempPw.phone}: <b style={{ fontSize: 16, letterSpacing: 1 }}>{tempPw.temporary_password}</b><br />
            Give it to the client now; it isn't shown again. She'll choose her own password when she signs in.</div>}
          {Number(sel.outstanding) > 0 && <div className="note small row" style={{ gap: 8 }}><span className="grow"><b>Owes {rm(sel.outstanding)}</b> from the previous system.</span>
            {can("sales.pos") && <button className="btn sm p" onClick={() => setBalPay({ balance: null })}>Record payment</button>}</div>}
          <div className="small" style={{ marginTop: 8 }}>
            {sel.consultant_name ? <>Consultant: <b>{sel.consultant_name}</b></> : sel.legacy_consultant ? <>Consultant in old system: {sel.legacy_consultant}{sel.consultant_match && <> (= <b>{sel.consultant_match.name}</b>)</>}</> : <>No consultant yet</>}
            {canAssign && !sel.consultant_name && sel.consultant_match && <> <button className="btn sm p" onClick={async () => {
              try { await api("/clients/assign", { body: { client_ids: [sel.id], staff_id: sel.consultant_match.id } }); qc.invalidateQueries({ queryKey: ["client", selId] }); qc.invalidateQueries({ queryKey: ["clients"] }); }
              catch (e) { setErr(e); } }}>Make {sel.consultant_match.name.split(" ")[0]} her consultant</button></>}
            {canAssign && <> <button className="btn sm" onClick={() => setAssignFor([sel.id])}>{sel.consultant_name ? "Change" : "Assign"} consultant…</button></>}
            {sel.first_visit && <> · First visit {sel.first_visit}</>}{sel.source && <> · Found us via {sel.source}</>}
          </div>
          <IdAndReferral c={sel} onChanged={() => { qc.invalidateQueries({ queryKey: ["client", sel.id] }); qc.invalidateQueries({ queryKey: ["pkgs", sel.id] }); }} />
          <ClientBills clientId={sel.id} />
          {balPay && <BalancePayment client={sel} balance={balPay.balance} onClose={(done) => { setBalPay(null); if (done) {
            qc.invalidateQueries({ queryKey: ["client", sel.id] }); qc.invalidateQueries({ queryKey: ["pkgs", sel.id] });
            qc.invalidateQueries({ queryKey: ["client-bills", sel.id] }); qc.invalidateQueries({ queryKey: ["clients"] }); } }} />}
          <h3 className="b" style={{ fontFamily: "Inter" }}>Products waiting for collection</h3>
          <ErrorText error={err} />
          {sel.products_owed.length === 0 && <div className="small muted">Nothing waiting.</div>}
          {sel.products_owed.map((o: any) => (
            <div key={o.id} className="card"><div className="row"><div className="grow"><b>{o.product_name}</b><div className="small muted">{o.sku} · {o.reference} · {o.sold_at ? fmtDateTime(o.sold_at) : ""} · {o.outlet_name}</div>
              {Number(o.client_owing) > 0 && <div className="small" style={{ color: "#A4452C" }}>Client still owes {rm(o.client_owing)} on this sale</div>}</div>
              <span><b>{o.quantity}</b> waiting</span>
              {can("sales.pos") && <button className="btn" onClick={() => collect(o)}>Collect</button>}</div></div>
          ))}
          <div className="row"><h3 className="b grow" style={{ fontFamily: "Inter" }}>Packages</h3>
            {can("clients.adjust_balance") && <BalanceAdjustments clientId={sel.id} name={sel.name} />}</div>
          {pkgs.length === 0 && <div className="small muted">No packages.</div>}
          {pkgs.map((p: any) => (
            <div key={p.id} className="card"><div className="row"><b className="grow">{p.service_name}</b><span><b>{p.sessions_left}</b> of {p.sessions_total} left{p.sessions_locked > 0 && <> · <span style={{ color: "#A4452C" }}>{p.sessions_locked} locked until paid</span></>}</span>
              {can("pricing.approve") && <button className="btn ghost" onClick={() => adjust(p)}>Adjust</button>}</div>
              <div className="bar" style={{ height: 8, marginTop: 8 }}><div style={{ width: `${p.sessions_total ? (p.sessions_left / p.sessions_total) * 100 : 0}%` }} /></div>
              <div className="small muted" style={{ marginTop: 6 }}>{p.expires ? `Expires ${p.expires}` : "No expiry"}{p.reference && ` · ${p.reference}`}{p.note && ` · ${p.note}`}{Number(p.value) > 0 && ` · worth ${rm(p.value)}`}</div>
              {Number(p.client_owing) > 0 && <div className="row small" style={{ color: "#A4452C", gap: 8, marginTop: 4 }}><span className="grow">Client still owes {rm(p.client_owing)} on this package{p.sessions_locked > 0 ? " — locked sessions unlock as she pays." : "."}</span>
                {can("sales.pos") && <button className="btn sm p" onClick={() => setBalPay({ balance: p })}>Record payment</button>}</div>}
              <PackageMoney bal={p} clientId={selId!} onChanged={() => qc.invalidateQueries({ queryKey: ["pkgs", selId] })} /></div>
          ))}
          {sel.skin_notes && <div className="note small">{sel.skin_notes}</div>}
          <ClientHistory clientId={selId} />
          {["OWNER", "HQ_ADMIN"].includes(me?.role || "") && <DeleteAccount key={sel.id} userId={sel.user} name={sel.name} kind="client" onDone={() => setSelId(null)} />}
        </Drawer>
      )}
      {assignFor && <AssignClients ids={assignFor} onClose={(done) => { setAssignFor(null); if (done) { setPicked([]); qc.invalidateQueries({ queryKey: ["clients"] }); if (selId) qc.invalidateQueries({ queryKey: ["client", selId] }); } }} />}
      {adding && <AddClient onClose={() => setAdding(false)} onOpen={(id) => { setAdding(false); setSelId(id); qc.invalidateQueries({ queryKey: ["clients"] }); }} />}
    </Page>
  );
}

/* Record a payment at the counter: pick how the client paid. */
export function PayModal({ inv, onClose, path }: { inv: any; onClose: () => void; path?: string }) {
  const due = Number(inv.balance ?? inv.total);
  const [rounding, setRounding] = useState("");
  const canRound = !Number(inv.rounding);
  const r = canRound ? Math.round(Number(rounding || 0) * 100) / 100 : 0;
  const balance = Math.round((due + r) * 100) / 100;
  const to5 = Math.round((Math.round(due * 20) / 20 - due) * 100) / 100;      // nearest 5 sen (cash)
  const setRound = (v: string) => { setRounding(v); const b = Math.round((due + (Number(v) || 0)) * 100) / 100; setLines((ls) => ls.length === 1 ? [{ ...ls[0], amount: b.toFixed(2) }] : ls); };
  const { types } = usePaymentSetup();
  const [lines, setLines] = useState<PayLine[]>([]);
  useEffect(() => { if (types.length && !lines.length) setLines([newLine(types, balance.toFixed(2))]); }, [types.length]); // eslint-disable-line react-hooks/exhaustive-deps
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  // her wallet (credit vouchers, cash wallet, refunds): part or all of the bill
  const wallet = Number(inv.client_wallet || 0);
  const [useW, setUseW] = useState("");
  const w = Math.max(0, Math.min(Math.round((Number(useW) || 0) * 100) / 100, wallet, balance));
  // her deposit (paid earlier with the Deposit item): taken off what she pays now
  const deposit = inv.has_deposit_lines ? 0 : Number(inv.client_deposit || 0);
  const [useD, setUseD] = useState("");
  const d = Math.max(0, Math.min(Math.round((Number(useD) || 0) * 100) / 100, deposit, Math.max(0, balance - w)));
  const rest = Math.round((balance - w - d) * 100) / 100;
  const fitLines = (nw: number, nd: number) => setLines((ls) => ls.length === 1 ? [{ ...ls[0], amount: Math.max(0, balance - nw - nd).toFixed(2) }] : ls);
  const setWallet = (v: string) => { setUseW(v); fitLines(Math.max(0, Math.min(Number(v) || 0, wallet, balance)), d); };
  const setDeposit = (v: string) => { setUseD(v); fitLines(w, Math.max(0, Math.min(Number(v) || 0, deposit, balance - w))); };
  const others = rest > 0 ? lines : [];
  const amount = Math.round((w + d + others.reduce((a, l) => a + (Number(l.amount) || 0), 0)) * 100) / 100;
  const partial = amount < balance;
  const overWallet = (Number(useW) || 0) > wallet + 0.001;
  const overDeposit = (Number(useD) || 0) > deposit + 0.001;
  const problem = (overWallet ? `Her wallet has ${rm(wallet)}` : "") || (overDeposit ? `Her deposit is ${rm(deposit)}` : "") || others.map((l) => lineProblem(l, types)).find(Boolean)
    || (amount > balance ? `That's more than the ${rm(balance)} due` : partial && !inv.instalments_allowed ? `Payments must add up to ${rm(balance)} (choose the client on the invoice to pay in instalments)` : "");
  // a back-dated invoice: the money may have been received on an earlier day (not before the invoice date)
  const invDay = inv.created_at ? isoDate(new Date(inv.created_at)) : isoDate(new Date());
  const [paidOn, setPaidOn] = useState(inv.backdated && !path ? invDay : isoDate(new Date()));
  const pastPay = !path && paidOn < isoDate(new Date());
  const runPin = useProtected();
  const pay = async () => {
    setErr(null); setBusy(true);
    const go = (pin?: string) => api(path || `/invoices/${inv.id}/pay`, { body: { payments: [...(d > 0 ? [{ method: "DEPOSIT", amount: d.toFixed(2) }] : []), ...(w > 0 ? [{ method: "WALLET", amount: w.toFixed(2) }] : []), ...toBody(others)], rounding: r || undefined,
      ...(pastPay ? { paid_on: paidOn, pin } : {}) } });
    try { const res = pastPay ? await runPin("Back-dated payment", go) : await go(); if (res) onClose(); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Modal title={`Take payment · ${inv.code}`} onClose={onClose}>
      <div className="muted small">{inv.client_name || "Walk-in"} · {Number(inv.paid_amount) > 0 ? `paid ${rm(inv.paid_amount)} so far · balance` : "amount due"}</div>
      <div style={{ fontSize: 28, fontWeight: 600 }}>{rm(balance)}</div>
      {(inv.lines || []).length > 0 && <PriceBreakdown lines={inv.lines} />}
      {canRound && <div className="row" style={{ gap: 8, alignItems: "flex-end" }}>
        <Field label="Rounding (RM)"><input className="input" type="number" step="0.01" min={-0.5} max={0.5} value={rounding} placeholder="0.00" onChange={(e) => setRound(e.target.value)} style={{ width: 100 }} /></Field>
        {to5 !== 0 && <button type="button" className="btn ghost sm" onClick={() => setRound(to5.toFixed(2))}>Round to nearest 5 sen ({to5 > 0 ? "+" : ""}{to5.toFixed(2)})</button>}
        {r !== 0 && <span className="small muted">{rm(due)} {r > 0 ? "+" : "−"} {rm(Math.abs(r))} rounding</span>}</div>}
      {inv.backdated && !path && <div className="row" style={{ gap: 8, alignItems: "flex-end" }}>
        <Field label="Payment date"><input className="input" type="date" min={invDay} max={isoDate(new Date())} value={paidOn} onChange={(e) => setPaidOn(e.target.value || isoDate(new Date()))} /></Field>
        <span className="small muted" style={{ paddingBottom: 10 }}>Back-dated invoice ({invDay}). {pastPay ? "A payment dated before today needs today's outlet PIN (admins don't)." : "Received today."}</span></div>}
      {inv.instalments_allowed && <span className="small muted">This invoice can be paid in instalments: enter what she pays today.</span>}
      {deposit > 0 && <div className="card row" style={{ gap: 8, alignItems: "flex-end", background: "#F3F7F1" }}>
        <div className="grow small"><b>Deposit paid earlier</b> · {rm(deposit)} available</div>
        <Field label="Use deposit (RM)"><input className="input" type="number" step="0.01" min={0} max={Math.min(deposit, balance)} value={useD} placeholder="0.00" onChange={(e) => setDeposit(e.target.value)} style={{ width: 110 }} /></Field>
        <button type="button" className="btn sm p" onClick={() => setDeposit(Math.min(deposit, balance - w).toFixed(2))}>Use {rm(Math.min(deposit, Math.max(0, balance - w)))}</button></div>}
      {wallet > 0 && <div className="card row" style={{ gap: 8, alignItems: "flex-end" }}>
        <div className="grow small"><b>Wallet</b> · {rm(wallet)} available</div>
        <Field label="Use from wallet (RM)"><input className="input" type="number" step="0.01" min={0} max={Math.min(wallet, balance)} value={useW} placeholder="0.00" onChange={(e) => setWallet(e.target.value)} style={{ width: 110 }} /></Field>
        <button type="button" className="btn sm" onClick={() => setWallet(Math.min(wallet, balance).toFixed(2))}>Use {rm(Math.min(wallet, balance))}</button></div>}
      {(d > 0 || w > 0) && <div className="small"><b>{d > 0 && `Deposit −${rm(d)}`}{d > 0 && w > 0 && " · "}{w > 0 && `Wallet −${rm(w)}`}</b> · remaining to pay <b>{rm(rest)}</b></div>}
      {rest > 0 ? <><PaymentLines lines={lines} onChange={setLines} balance={rest} /></>
        : <div className="note small">Paid in full{d > 0 ? ` (deposit${w > 0 ? " and wallet" : ""})` : " from her wallet"}.{d > 0 && ` ${rm(deposit - d)} deposit left.`}{w > 0 && ` ${rm(wallet - w)} left in her wallet.`}</div>}
      {partial && inv.instalments_allowed && !problem && <div className="note small">Instalment: sessions unlock in proportion to what's paid; free gifts are given once it's fully paid.</div>}
      {problem && lines.length > 0 && <span className="small" style={{ color: "#A4452C" }}>{problem}</span>}
      <ErrorText error={err} />
      <button className="btn p" style={{ justifyContent: "center" }} disabled={busy || !!problem} onClick={pay}>
        {partial ? `Record instalment of ${rm(amount)}` : `Record ${rm(amount)} paid`}</button>
    </Modal>
  );
}

/* Each item's usual price (the marked-up price, if marked up), the discount, and what she pays. */
function PriceBreakdown({ lines }: { lines: any[] }) {
  const disc = lines.reduce((a, l) => a + Number(l.discount_total || 0), 0);
  const sub = lines.reduce((a, l) => a + Number(l.usual_price || l.unit_price) * l.qty, 0);
  return (
    <table className="t small" style={{ marginTop: 4 }}>
      <thead><tr><th>Item</th><th style={{ textAlign: "right" }}>Usual price</th><th style={{ textAlign: "right" }}>Discount</th><th style={{ textAlign: "right" }}>Pays</th></tr></thead>
      <tbody>
        {lines.map((l: any) => <tr key={l.id}><td>{l.qty > 1 && `${l.qty}× `}{l.name}{Number(l.discount_percent) > 0 && <span className="muted"> · {Number(l.discount_percent)}% off</span>}</td>
          <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{rm(Number(l.usual_price || l.unit_price) * l.qty)}</td>
          <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{Number(l.discount_total) > 0 ? `−${rm(l.discount_total)}` : "–"}</td>
          <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{rm(l.amount)}</td></tr>)}
        {disc > 0 && <tr><td className="muted">Subtotal {rm(sub)} · discount</td><td /><td style={{ textAlign: "right" }} className="b">−{rm(disc)}</td><td /></tr>}
      </tbody>
    </table>
  );
}

/* Find an existing client by name, phone or code (e.g. who referred her). */
function ClientFinder({ value, onPick, exclude }: { value: any; onPick: (c: any) => void; exclude?: number }) {
  const [q, setQ] = useState("");
  const { data: found = [] } = useQuery({ queryKey: ["client-find", q], enabled: q.trim().length >= 2, queryFn: () => list(`/clients?limit=8&q=${encodeURIComponent(q.trim())}`) });
  if (value) return <div className="row" style={{ gap: 8 }}><b className="grow">{value.name} <span className="muted small">{value.code}</span></b><button type="button" className="btn sm" onClick={() => onPick(null)}>Change</button></div>;
  return (<div className="col" style={{ gap: 4 }}>
    <input className="input" value={q} placeholder="Name, phone or client code" onChange={(e) => setQ(e.target.value)} />
    {found.filter((c: any) => c.id !== exclude).map((c: any) => <button type="button" key={c.id} className="btn ghost sm" style={{ justifyContent: "flex-start" }} onClick={() => { onPick(c); setQ(""); }}>{c.name} <span className="muted small">&nbsp;{c.code} · {c.phone}</span></button>)}
  </div>);
}

/* IC number (masked; full only on request, logged) and who referred her / her referral gift. */
function IdAndReferral({ c, onChanged }: { c: any; onChanged: () => void }) {
  const { can } = useAuth();
  const staffDesk = can("bookings.outlet", "bookings.all");
  const [full, setFull] = useState("");
  const [editIc, setEditIc] = useState<string | null>(null);
  const [editRef, setEditRef] = useState(false);
  const [editCode, setEditCode] = useState<string | null>(null);
  const [err, setErr] = useState<any>(null);
  const save = async (body: any) => { setErr(null); try { await api(`/clients/${c.id}`, { method: "PATCH", body }); setEditIc(null); setEditRef(false); setEditCode(null); setFull(""); onChanged(); } catch (e) { setErr(e); } };
  const [depOpen, setDepOpen] = useState(false);
  const { data: dep } = useQuery({ queryKey: ["deposits", c.id], enabled: depOpen, queryFn: () => api(`/clients/${c.id}/deposits`) });
  return (
    <div className="card col" style={{ gap: 6, marginTop: 8 }}>
      <div className="row small" style={{ gap: 8 }}><span className="grow"><b>Deposit balance:</b> {rm(c.deposit_balance || 0)}<span className="muted"> · paid with the Deposit item, used on her next invoice</span></span>
        <button className="btn sm ghost" onClick={() => setDepOpen(!depOpen)}>{depOpen ? "Hide" : "History"}</button></div>
      {depOpen && <table className="t small"><thead><tr><th>When</th><th>What</th><th>Invoice</th><th style={{ textAlign: "right" }}>Amount</th><th style={{ textAlign: "right" }}>Balance</th></tr></thead>
        <tbody>{(dep?.entries || []).map((e: any, i: number) => <tr key={i}><td>{fmtDateTime(e.at)}</td><td>{e.kind}{e.by && <span className="muted"> · {e.by}</span>}</td><td>{e.invoice || "—"}</td>
          <td style={{ textAlign: "right", color: Number(e.amount) < 0 ? "#A14A3B" : undefined }}>{Number(e.amount) > 0 ? "+" : ""}{rm(e.amount)}</td><td style={{ textAlign: "right" }}>{rm(e.balance_after)}</td></tr>)}
          {dep && !dep.entries.length && <tr><td colSpan={5} className="muted">No deposits yet.</td></tr>}</tbody></table>}
      <div className="row small" style={{ gap: 8 }}><span className="grow"><b>Customer code:</b> {c.legacy_code || <span className="muted">none</span>}</span>
        {staffDesk && editCode === null && <button className="btn sm" onClick={() => setEditCode(c.legacy_code || "")}>{c.legacy_code ? "Change" : "Add"}</button>}</div>
      {editCode !== null && <div className="row" style={{ gap: 6 }}><input className="input grow" autoFocus value={editCode} placeholder="e.g. MPJ227" onChange={(e) => setEditCode(e.target.value.toUpperCase())} />
        <button className="btn sm ghost" onClick={async () => { try { setEditCode((await api(`/clients/suggest-code?outlet=${c.home_outlet || ""}&name=${encodeURIComponent(c.name)}`)).code || editCode); } catch (e) { setErr(e); } }}>Suggest</button>
        <button className="btn sm p" onClick={() => save({ legacy_code: editCode })}>Save</button><button className="btn sm" onClick={() => setEditCode(null)}>Cancel</button></div>}
      <div className="row small" style={{ gap: 8 }}><span className="grow"><b>IC / NRIC:</b> {full || c.ic_masked || <span className="muted">not given</span>}</span>
        {staffDesk && c.ic_masked && !full && <button className="btn sm ghost" onClick={async () => { try { setFull((await api(`/clients/${c.id}/ic`)).ic_number); } catch (e) { setErr(e); } }}>Show</button>}
        {staffDesk && editIc === null && <button className="btn sm" onClick={() => setEditIc("")}>{c.ic_masked ? "Change" : "Add"}</button>}</div>
      {editIc !== null && <div className="row" style={{ gap: 6 }}><input className="input grow" autoFocus value={editIc} placeholder="900101-01-1234 or passport no." onChange={(e) => setEditIc(e.target.value)} />
        <button className="btn sm p" onClick={() => save({ ic_number: editIc })}>Save</button><button className="btn sm" onClick={() => setEditIc(null)}>Cancel</button></div>}
      <div className="row small" style={{ gap: 8 }}><span className="grow"><b>Referred by:</b> {c.referred_by_name || <span className="muted">nobody</span>}</span>
        {staffDesk && !editRef && <button className="btn sm" onClick={() => setEditRef(true)}>{c.referred_by ? "Change" : "Set"}</button>}</div>
      {editRef && <ClientFinder value={null} exclude={c.id} onPick={(r) => r && save({ referred_by: r.id })} />}
      {c.referral_gift && <div className="note small">Referral gift: <b>{c.referral_gift.service}</b> · {c.referral_gift.sessions_left ? "not used yet" : "used"}{c.referral_gift.expires && ` · use by ${c.referral_gift.expires}`}. It's in her packages: book it from there.</div>}
      <ErrorText error={err} />
    </div>
  );
}

/* Staff add a new client: walk-in, phone enquiry, someone who isn't on the app yet. */
function AddClient({ onClose, onOpen }: { onClose: () => void; onOpen: (id: number) => void }) {
  const { me, can } = useAuth() as any;
  const [f, setF] = useState<any>({ name: "", phone: "", gender: "Female", date_of_birth: "", email: "", source: "Walk-in",
    home_outlet: me?.outlet || "", consultant: "", marketing_consent: false, app_password: true, skin_notes: "", ic_number: "", referred_by: null as any, customer_code: "" });
  const [codeTouched, setCodeTouched] = useState(false);
  useEffect(() => {   // suggest the next customer code in her outlet's pattern (e.g. MPJ228) until staff type their own
    if (codeTouched || !f.name.trim() || !f.home_outlet) return;
    const t = setTimeout(() => api(`/clients/suggest-code?outlet=${f.home_outlet}&name=${encodeURIComponent(f.name.trim())}`)
      .then((r: any) => !codeTouched && setF((x: any) => ({ ...x, customer_code: r.code || "" }))).catch(() => {}), 400);
    return () => clearTimeout(t);
  }, [f.name, f.home_outlet, codeTouched]); // eslint-disable-line react-hooks/exhaustive-deps
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<any>(null);
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets"), enabled: can("bookings.all") });
  const { data: staff = [] } = useQuery({ queryKey: ["staff", f.home_outlet], enabled: !!f.home_outlet, queryFn: () => list(`/staff?limit=200&outlet=${f.home_outlet}`) });
  const set = (k: string, v: any) => setF({ ...f, [k]: v });
  const save = async () => {
    setErr(null); setBusy(true);
    try { setDone(await api("/clients", { body: { ...f, consultant: f.consultant || null, home_outlet: f.home_outlet || null, referred_by: f.referred_by?.id || null } })); }
    catch (e: any) { setErr(e); } finally { setBusy(false); }
  };
  if (done) return (
    <Modal title="Client added" onClose={() => onOpen(done.id)}>
      <div><b>{done.name}</b> · {done.code} · {done.phone}</div>
      {done.temporary_password ? <div className="note small">App sign-in: username <b>{done.phone}</b>, temporary password <b style={{ fontSize: 16, letterSpacing: 1 }}>{done.temporary_password}</b><br />
        Give it to her now; it isn't shown again. She chooses her own password when she first signs in at the Séduisant app.</div>
        : <div className="small muted">No app password yet. Use <b>Set password</b> on her record when she wants the app.</div>}
      <button className="btn p" onClick={() => onOpen(done.id)}>Open her record</button>
    </Modal>
  );
  return (
    <Modal title="Add client" onClose={onClose}>
      <Field label="Name"><input className="input" value={f.name} onChange={(e) => set("name", e.target.value)} autoFocus /></Field>
      <Field label="Mobile number (her app username)"><input className="input" value={f.phone} placeholder="012-345 6789" onChange={(e) => set("phone", e.target.value)} /></Field>
      <div className="grid g2">
        <Field label="Gender"><select className="input" value={f.gender} onChange={(e) => set("gender", e.target.value)}><option>Female</option><option>Male</option><option value="">Not given</option></select></Field>
        <Field label="Date of birth (optional)"><input className="input" type="date" value={f.date_of_birth} onChange={(e) => set("date_of_birth", e.target.value)} /></Field>
      </div>
      <Field label="Customer code"><input className="input" value={f.customer_code} placeholder="e.g. MPJ227"
        onChange={(e) => { setCodeTouched(true); set("customer_code", e.target.value.toUpperCase()); }} />
        <span className="small muted" style={{ textTransform: "none", letterSpacing: 0, fontWeight: 400 }}>{codeTouched ? "Your own code." : f.customer_code ? "Suggested from her outlet's codes — change it if needed." : "Fills in a suggestion once the name and home outlet are chosen."}</span></Field>
      <div className="grid g2">
        <Field label="Email (optional)"><input className="input" value={f.email} onChange={(e) => set("email", e.target.value)} /></Field>
        <Field label="IC / NRIC or passport (optional)"><input className="input" value={f.ic_number} placeholder="900101-01-1234" onChange={(e) => set("ic_number", e.target.value)} /></Field>
      </div>
      <div className="grid g2">
        {can("bookings.all") && <Field label="Home outlet"><select className="input" value={f.home_outlet} onChange={(e) => setF({ ...f, home_outlet: e.target.value, consultant: "" })}>
          <option value="">Choose…</option>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>}
        <Field label="Consultant (optional)"><select className="input" value={f.consultant} onChange={(e) => set("consultant", e.target.value)}>
          <option value="">None yet</option>{staff.map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
        <Field label="How she found us"><select className="input" value={f.source} onChange={(e) => set("source", e.target.value)}>
          {["Walk-in", "Referral", "Facebook", "Instagram", "TikTok", "Google", "Roadshow", "Other"].map((x) => <option key={x}>{x}</option>)}</select></Field>
      </div>
      {f.source === "Referral" && <Field label="Referred by (existing client)"><ClientFinder value={f.referred_by} onPick={(c) => set("referred_by", c)} /></Field>}
      <Field label="Skin notes (optional)"><textarea className="input" rows={2} value={f.skin_notes} onChange={(e) => set("skin_notes", e.target.value)} /></Field>
      <label className="row small"><input type="checkbox" checked={f.app_password} onChange={(e) => set("app_password", e.target.checked)} /> Give her an app password now</label>
      <label className="row small"><input type="checkbox" checked={f.marketing_consent} onChange={(e) => set("marketing_consent", e.target.checked)} /> She agrees to receive promotions (PDPA)</label>
      <ErrorText error={err} />
      <button className="btn p" disabled={busy} onClick={save}>{busy ? "Adding…" : "Add client"}</button>
    </Modal>
  );
}

/* Product photos: shown in the client app shop. Kept in the database, so deploys never lose them. */
function ProductPhotos({ product, onClose, onChanged }: { product: any; onClose: () => void; onChanged: () => void }) {
  const [imgs, setImgs] = useState<any[]>(product.images || []);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<any>(null);
  const run = async (fn: () => Promise<any>) => { setErr(null); setBusy(true); try { const r = await fn(); setImgs(r.images); onChanged(); } catch (e) { setErr(e); } finally { setBusy(false); } };
  const upload = (files: FileList | null) => {
    if (!files?.length) return;
    const fd = new FormData();
    Array.from(files).forEach((f) => fd.append("image", f));
    run(() => api(`/products/${product.id}/images`, { method: "POST", form: fd }));
  };
  return (
    <Modal title={`Photos · ${product.name}`} onClose={onClose}>
      <div className="small muted">Up to 6 photos. The first one is the main photo in the client app. Phone photos are resized automatically.</div>
      <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
        {imgs.map((im: any, k: number) => (
          <div key={im.id} style={{ width: 120 }}>
            <img src={im.url} alt="" style={{ width: 120, height: 120, objectFit: "cover", borderRadius: 10, border: k === 0 ? "2px solid #8D571F" : "1px solid #E6DCD5" }} />
            <div className="row" style={{ gap: 4, marginTop: 4 }}>
              {k === 0 ? <span className="small b">Main</span> : <button className="btn sm" disabled={busy} onClick={() => run(() => api(`/products/${product.id}/images/first`, { body: { image: im.id } }))}>Make main</button>}
              <button className="btn sm" disabled={busy} aria-label="Remove" onClick={() => { if (confirm("Remove this photo?")) run(() => api(`/products/${product.id}/images/${im.id}`, { method: "DELETE" })); }}><Trash2 size={13} /></button>
            </div>
          </div>
        ))}
        {imgs.length < 6 && <label style={{ width: 120, height: 120, border: "2px dashed #D8C3B0", borderRadius: 10, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", cursor: "pointer", color: "#8D571F" }}>
          <ImagePlus size={24} /><span className="small">{busy ? "Uploading…" : "Add photos"}</span>
          <input type="file" accept="image/*" multiple hidden disabled={busy} onChange={(e) => { upload(e.target.files); e.target.value = ""; }} /></label>}
      </div>
      <ErrorText error={err} />
      <button className="btn p" onClick={onClose}>Done</button>
    </Modal>
  );
}

/* Assign a consultant to one or many clients, or remove their consultant. */
function AssignClients({ ids, onClose }: { ids: number[]; onClose: (done: boolean) => void }) {
  const { me, can } = useAuth() as any;
  const [staff, setStaff] = useState("");
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const { data: people = [] } = useQuery({ queryKey: ["staff-all", can("bookings.all") ? "" : me?.outlet],
    queryFn: () => list(`/staff?limit=500${can("bookings.all") ? "" : `&outlet=${me?.outlet}`}`) });
  const go = async (remove = false) => {
    setErr(null); setBusy(true);
    try { await api("/clients/assign", { body: remove ? { client_ids: ids, remove: true } : { client_ids: ids, staff_id: Number(staff) } }); onClose(true); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Modal title={`Consultant for ${ids.length} client${ids.length === 1 ? "" : "s"}`} onClose={() => onClose(false)}>
      <Field label="Consultant"><select className="input" value={staff} onChange={(e) => setStaff(e.target.value)}>
        <option value="">Choose…</option>{people.map((p: any) => <option key={p.id} value={p.id}>{p.name}{p.outlet_name ? ` · ${p.outlet_name}` : ""}</option>)}</select></Field>
      <span className="small muted">The consultant sees these clients as her own clients and gets them in My Clients.</span>
      <ErrorText error={err} />
      <div className="row"><button className="btn p" disabled={!staff || busy} onClick={() => go()}>{busy ? "Saving…" : "Assign"}</button>
        <button className="btn" disabled={busy} onClick={() => { if (confirm("Remove the consultant from these clients?")) go(true); }}>Remove consultant</button></div>
    </Modal>
  );
}
