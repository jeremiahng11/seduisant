import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { CURRENCY, api, download, isoDate, list, rm, LOC } from "../api";
import { useAuth } from "../auth";
import { Badge, Drawer, ErrorText, Field, matches, Modal, Page, SearchBox } from "../components/ui";

const now = new Date();

/* ---------------- Commission rules, targets, calculator ---------------- */
export function Commission() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const { data: rules = [] } = useQuery({ queryKey: ["rules"], queryFn: () => list("/commission/rules?limit=500") });
  const { data: groups = [] } = useQuery({ queryKey: ["groups"], queryFn: () => list("/commission-groups") });
  const { data: staff = [] } = useQuery({ queryKey: ["staff-all"], queryFn: () => list("/staff?limit=500") });
  const { data: services = [] } = useQuery({ queryKey: ["svc-all"], queryFn: () => list("/services?limit=500") });
  const { data: targets = [] } = useQuery({ queryKey: ["targets"], queryFn: () => list(`/commission/targets?year=${now.getFullYear()}&month=${now.getMonth() + 1}&limit=500`) });
  const [rule, setRule] = useState<any>({ scope: "STANDARD", item_type: "ANY", rate_percent: "" });
  const [err, setErr] = useState<any>(null);
  const name = (r: any) => r.scope === "STANDARD" ? "Everyone" : r.scope === "GROUP" ? groups.find((g: any) => g.id === r.group)?.name : staff.find((s: any) => s.id === r.staff)?.name;
  const item = (r: any) => r.service ? services.find((s: any) => s.id === r.service)?.name : r.item_type === "ANY" ? "All items" : `All ${r.item_type.toLowerCase()}s`;
  const addRule = async () => {
    setErr(null);
    try { await api("/commission/rules", { body: { ...rule, group: rule.group || null, staff: rule.staff || null, service: rule.service || null } }); qc.invalidateQueries({ queryKey: ["rules"] }); }
    catch (e) { setErr(e); }
  };
  const setTarget = async (staffId: number, amount: string) => {
    const t = targets.find((x: any) => x.staff === staffId);
    const body = { staff: staffId, year: now.getFullYear(), month: now.getMonth() + 1, amount };
    if (t) await api(`/commission/targets/${t.id}`, { method: "PATCH", body }); else await api("/commission/targets", { body });
    qc.invalidateQueries({ queryKey: ["targets"] });
  };
  return (
    <Page title="Commission & service point rules" sub="Rates only — payout amounts are confidential and live under Payroll (Owner).">
      <div className="note" style={{ marginBottom: 16 }}>
        <div><b>How it's calculated each month</b> (on customer payments received in the month, not invoice totals)<br />
          <b>Total valid sales</b> (items that count towards the target, including own-rate items) decide which rates she qualifies for.<br />
          <b>Rate A – Basic commission:</b> Salon sales × below-target rate, or × achieved rate once total valid sales reach her target<br />
          <b>Rate B – Extra sales bonus:</b> Salon sales × the tier rate for her total valid sales (target reached)<br />
          <b>Own-rate items</b> (set per item under Services & Pricing → Commission): their sales × the item's own rate, paid separately. Salon sales exclude them.<br />
          <b>Service points</b> = Normal SP entitlement × 100% when the target is reached, otherwise × the below-target %. Not prorated by days.<br />
          <span className="small muted">Example: target RM18,000; salon RM17,000 + Yuan Wei Chicken RM3,000 (own 5%) = valid RM20,000 → Rate A 17,000 × 5% = RM850; Rate B 17,000 × tier %; chicken 3,000 × 5% = RM150. Service points count only for treatments confirmed by both beautician and client.</span></div>
      </div>
      <RatesExcel />
      <CommissionPlans staff={staff} />
      <ManagerCommissions staff={staff} />
      <div className="grid g2">
        <div className="card flush"><div className="card-head"><h3>Item rates (individual → group → standard)</h3><span className="small muted">Only used for staff with no active sales-target plan</span></div>
          <table className="t"><thead><tr><th>Applies to</th><th>Item</th><th className="num">Rate</th><th></th></tr></thead>
            <tbody>{rules.map((r: any) => <tr key={r.id}><td><Badge tone={r.scope === "INDIVIDUAL" ? "bronze" : r.scope === "GROUP" ? "plum" : "grey"}>{r.scope.toLowerCase()}</Badge> {name(r)}</td><td className="small">{item(r)}</td><td className="num b">{r.rate_percent}%</td><td className="num"><button className="btn sm" title="Remove this rate" onClick={async () => { if (confirm("Remove this rate?")) { await api(`/commission/rules/${r.id}`, { method: "DELETE" }); qc.invalidateQueries({ queryKey: ["rules"] }); qc.invalidateQueries({ queryKey: ["groups"] }); } }}>×</button></td></tr>)}</tbody></table>
          <div className="col" style={{ padding: 16, borderTop: "1px solid var(--line)" }}>
            <div className="row wrap">
              <select className="input" style={{ width: 140 }} value={rule.scope} onChange={(e) => setRule({ ...rule, scope: e.target.value })}><option>STANDARD</option><option>GROUP</option><option>INDIVIDUAL</option></select>
              {rule.scope === "GROUP" && <select className="input" style={{ width: 180 }} onChange={(e) => setRule({ ...rule, group: e.target.value })}><option value="">Group…</option>{groups.map((g: any) => <option key={g.id} value={g.id}>{g.name}</option>)}</select>}
              {rule.scope === "INDIVIDUAL" && <select className="input" style={{ width: 180 }} onChange={(e) => setRule({ ...rule, staff: e.target.value })}><option value="">Staff…</option>{staff.map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>}
              <select className="input" style={{ width: 140 }} value={rule.item_type} onChange={(e) => setRule({ ...rule, item_type: e.target.value })}><option>ANY</option><option>SERVICE</option><option>PACKAGE</option><option>PRODUCT</option></select>
              {rule.item_type === "SERVICE" && <select className="input" style={{ width: 200 }} onChange={(e) => setRule({ ...rule, service: e.target.value })}><option value="">All services</option>{services.map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>}
              <input className="input" style={{ width: 90 }} placeholder="%" value={rule.rate_percent} onChange={(e) => setRule({ ...rule, rate_percent: e.target.value })} />
              <button className="btn p" onClick={addRule}>Add rule</button>
            </div><ErrorText error={err} />
          </div>
        </div>
        <div className="col">
          <Groups groups={groups} staff={staff} />
          <PlanCalculator />
          <div className="card flush"><div className="card-head"><h3>Monthly targets · {now.toLocaleDateString(LOC, { month: "long", year: "numeric" })}</h3></div>
            <table className="t"><tbody>{staff.filter((s: any) => s.is_beautician).map((s: any) => (
              <tr key={s.id}><td className="b">{s.name}</td><td className="num"><input className="input" style={{ width: 130, textAlign: "right" }} defaultValue={targets.find((t: any) => t.staff === s.id)?.amount || ""} placeholder={CURRENCY.symbol}
                onBlur={(e) => e.target.value && setTarget(s.id, e.target.value)} /></td></tr>
            ))}</tbody></table></div>
          {can("payroll.view") && <div className="note small">Statements with payout amounts are under <b>Payroll & Salary</b>.</div>}
        </div>
      </div>
    </Page>
  );
}

function Groups({ groups, staff }: { groups: any[]; staff: any[] }) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [edit, setEdit] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const refresh = () => { qc.invalidateQueries({ queryKey: ["groups"] }); qc.invalidateQueries({ queryKey: ["staff-all"] }); };
  const add = async () => {
    setErr(null);
    try { await api("/commission-groups", { body: { name: name.trim() } }); setName(""); refresh(); } catch (e) { setErr(e); }
  };
  const remove = async (g: any) => {
    setErr(null);
    if (!confirm(`Delete the group "${g.name}"? Its members go back to the standard rate.`)) return;
    try { await api(`/commission-groups/${g.id}`, { method: "DELETE" }); refresh(); } catch (e) { setErr(e); }
  };
  return (
    <div className="card flush">
      <div className="card-head"><h3>Commission groups</h3></div>
      <table className="t"><thead><tr><th>Group</th><th>Members</th><th className="num">Rates</th><th></th></tr></thead>
        <tbody>
          {groups.length === 0 && <tr><td colSpan={4} className="muted small">No groups yet — add one below.</td></tr>}
          {groups.map((g: any) => <tr key={g.id}>
            <td className="b">{g.name}</td>
            <td className="small">{g.members?.length ? g.members.map((m: any) => m.name).join(", ") : <span className="muted">Nobody yet</span>}</td>
            <td className="num">{g.rules ?? 0}</td>
            <td className="num" style={{ whiteSpace: "nowrap" }}>
              <button className="btn sm" onClick={() => setEdit(g)}>Members…</button>{" "}
              <button className="btn sm" onClick={() => remove(g)}>Delete</button></td>
          </tr>)}
        </tbody></table>
      <div className="col" style={{ padding: 16, borderTop: "1px solid var(--line)" }}>
        <div className="row wrap">
          <input className="input" style={{ width: 220 }} placeholder="New group name, e.g. Senior beauticians" value={name} onChange={(e) => setName(e.target.value)} />
          <button className="btn p" disabled={!name.trim()} onClick={add}>Add group</button>
        </div>
        <span className="small muted">Then pick its members, and add a GROUP rate on the left. An individual rate still beats the group rate.</span>
        <ErrorText error={err} />
      </div>
      {edit && <GroupMembers group={edit} staff={staff} onClose={() => { setEdit(null); refresh(); }} />}
    </div>
  );
}

function GroupMembers({ group, staff, onClose }: { group: any; staff: any[]; onClose: () => void }) {
  const [pick, setPick] = useState<Set<number>>(new Set((group.members || []).map((m: any) => m.id)));
  const [q, setQ] = useState("");
  const [err, setErr] = useState<any>(null);
  const toggle = (id: number) => { const n = new Set(pick); n.has(id) ? n.delete(id) : n.add(id); setPick(n); };
  const save = async () => {
    setErr(null);
    try { await api(`/commission-groups/${group.id}/members`, { body: { staff_ids: [...pick] } }); onClose(); } catch (e) { setErr(e); }
  };
  const shown = staff.filter((s: any) => !q || s.name.toLowerCase().includes(q.toLowerCase()));
  return (
    <Modal title={`Members · ${group.name}`} onClose={onClose}>
      <div className="col">
        <input className="input" placeholder="Search staff" value={q} onChange={(e) => setQ(e.target.value)} />
        <div style={{ maxHeight: 360, overflow: "auto" }}>
          {shown.map((s: any) => {
            const other = s.commission_group && s.commission_group !== group.id;
            return <label key={s.id} className="row" style={{ padding: "4px 0", gap: 8 }}>
              <input type="checkbox" checked={pick.has(s.id)} onChange={() => toggle(s.id)} />
              <span>{s.name}</span>
              {other && <span className="small muted">(will move from another group)</span>}
            </label>;
          })}
        </div>
        <span className="small muted">{pick.size} selected. A person can be in one group only.</span>
        <ErrorText error={err} />
        <div className="row"><button className="btn p" onClick={save}>Save members</button><button className="btn" onClick={onClose}>Cancel</button></div>
      </div>
    </Modal>
  );
}

/** Rate A + Rate B: the standard plan for everyone, and a staff member's own plan where it differs. */
function CommissionPlans({ staff }: { staff: any[] }) {
  const qc = useQueryClient();
  const { data: plans = [] } = useQuery({ queryKey: ["plans"], queryFn: () => list("/commission/plans?limit=500") });
  const [edit, setEdit] = useState<any>(null);
  const [addFor, setAddFor] = useState("");
  const std = plans.find((p: any) => p.staff === null);
  const own = plans.filter((p: any) => p.staff !== null);
  const tierText = (p: any) => (p.tiers || []).map((t: any) => `${Number(t.from).toLocaleString()}${t.to ? `–<${Number(t.to).toLocaleString()}` : "+"}: ${Number(t.rate)}%`).join(" · ") || "none";
  const startOwn = () => {
    if (!addFor || !std) return;
    setEdit({ staff: Number(addFor), active: true, rate_below: std.rate_below, rate_achieved: std.rate_achieved, tiers: std.tiers, default_target: "", sp_below: std.sp_below });
  };
  return (
    <div className="card flush" style={{ marginBottom: 16 }}>
      <div className="card-head"><h3>Sales-target commission (Rate A + Rate B)</h3></div>
      <table className="t"><thead><tr><th>Applies to</th><th className="num">Rate A below target</th><th className="num">Rate A target reached</th><th>Rate B tiers (total sales)</th><th className="num">SP below target</th><th className="num">Default target</th><th /></tr></thead>
        <tbody>{[std, ...own].filter(Boolean).map((p: any) => (
          <tr key={p.id} style={{ opacity: p.active ? 1 : 0.5 }}><td>{p.staff === null ? <Badge tone="grey">standard</Badge> : <Badge tone="bronze">individual</Badge>} {p.staff === null ? "Everyone" : p.staff_name}{!p.active && " · off"}</td>
            <td className="num">{Number(p.rate_below)}%</td><td className="num">{Number(p.rate_achieved)}%</td><td className="small">{tierText(p)}</td>
            <td className="num">{Number(p.sp_below)}%</td><td className="num">{p.default_target ? rm(p.default_target) : "—"}</td>
            <td className="num"><button className="btn sm" onClick={() => setEdit({ ...p, default_target: p.default_target || "" })}>Edit</button></td></tr>))}</tbody></table>
      <div className="row wrap" style={{ padding: 12, borderTop: "1px solid var(--line)", gap: 8 }}>
        <select className="input" style={{ width: 220 }} value={addFor} onChange={(e) => setAddFor(e.target.value)}>
          <option value="">Give a staff member her own rates…</option>
          {staff.filter((s: any) => !own.some((p: any) => p.staff === s.id)).map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
        <button className="btn" disabled={!addFor} onClick={startOwn}>Set her rates</button>
        <span className="small muted">Her personal sales target for each month is set under Monthly targets (or a default target here).</span>
      </div>
      {edit && <PlanForm plan={edit} onClose={(saved) => { setEdit(null); setAddFor(""); if (saved) qc.invalidateQueries({ queryKey: ["plans"] }); }} />}
    </div>
  );
}

function RatesExcel() {
  const qc = useQueryClient();
  const now = new Date();
  const [ym, setYm] = useState(`${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`);
  const [file, setFile] = useState<File | null>(null);
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [y, m] = ym.split("-");
  const send = async (dry: boolean) => {
    if (!file) return;
    setErr(null); setBusy(true);
    const form = new FormData();
    form.append("file", file); form.append("year", y); form.append("month", String(Number(m))); form.append("dry_run", dry ? "1" : "0");
    try {
      const r = await api("/commission/rates-upload", { form });
      setRes(r);
      if (r.saved) ["plans", "mgr-comm", "targets", "catalog"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <div className="card col" style={{ marginBottom: 16 }}>
      <div className="row wrap" style={{ gap: 8 }}>
        <h3 className="grow">Upload rates by Excel</h3>
        <Field label="Month (for monthly targets)"><input className="input" type="month" value={ym} onChange={(e) => { setYm(e.target.value); setRes(null); }} /></Field>
        <button className="btn" onClick={async () => { setErr(null); try { await download(`/commission/rates-template?year=${y}&month=${Number(m)}`, `Commission_rates_${ym}.xlsx`); } catch (e) { setErr(e); } }}><Download size={15} />Download template</button>
      </div>
      <div className="small muted">The template is filled with today's settings: <b>Staff rates</b> (standard plan, each person's own Rate A / Rate B / service points and her monthly target), <b>Manager commission</b> and <b>Item rates</b>. Change the yellow cells and upload it. It's checked first and nothing is saved until you confirm.</div>
      <div className="row wrap" style={{ gap: 8 }}>
        <input type="file" accept=".xlsx" onChange={(e) => { setFile(e.target.files?.[0] || null); setRes(null); }} />
        <button className="btn" disabled={!file || busy} onClick={() => send(true)}>Check file</button>
        {res && !res.saved && res.error_count === 0 && res.change_count > 0 && <button className="btn p" disabled={busy} onClick={() => send(false)}>Save {res.change_count} change{res.change_count === 1 ? "" : "s"}</button>}
      </div>
      <ErrorText error={err} />
      {res && <div className="col" style={{ gap: 6 }}>
        {res.saved && <div className="note small">Saved {res.change_count} change{res.change_count === 1 ? "" : "s"}. They're in the audit trail.</div>}
        {res.error_count > 0 && <div className="note small" style={{ color: "#A4452C" }}><b>{res.error_count} problem{res.error_count === 1 ? "" : "s"} — nothing saved. Fix the file and check it again.</b>
          <ul style={{ margin: "4px 0 0 16px" }}>{res.errors.map((e: string, i: number) => <li key={i}>{e}</li>)}</ul></div>}
        {res.error_count === 0 && res.change_count === 0 && <div className="small muted">No changes found in the file.</div>}
        {res.change_count > 0 && <table className="t small"><thead><tr><th>Sheet</th><th>Who / item</th><th>Change</th></tr></thead>
          <tbody>{res.changes.map((c: any, i: number) => <tr key={i}><td>{c.sheet}</td><td>{c.who}</td><td>{c.what}</td></tr>)}</tbody></table>}
      </div>}
    </div>
  );
}

function ManagerCommissions({ staff }: { staff: any[] }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const { data: rows = [] } = useQuery({ queryKey: ["mgr-comm"], queryFn: () => list("/commission/managers?limit=500") });
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  const [edit, setEdit] = useState<any>(null);
  const [addFor, setAddFor] = useState("");
  const [pv, setPv] = useState<any>(null);
  const tierText = (m: any) => (m.tiers || []).map((t: any) => `${Number(t.from)}%${t.to ? `–<${Number(t.to)}%` : "+"}: ${Number(t.rate)}%`).join(" · ") || "—";
  const preview = async (m: any) => setPv({ name: m.staff_name, ...(await api(`/commission/managers/${m.id}/preview`)) });
  return (
    <div className="card flush" style={{ marginBottom: 16 }}>
      <div className="card-head"><h3>Manager commission (outlet sales)</h3><span className="small muted">Separate from her personal commission and service points</span></div>
      <div className="small muted" style={{ padding: "0 16px 8px" }}><b>Type A</b>: Total outlet sales × rate · <b>Type B</b>: (Total outlet sales − her personal sales) × rate.
        Sales = customer payments received at the outlet in the month, less refunds. Achievement uses valid sales (items counting towards targets); the rate is paid on salon sales (own-rate items excluded). The rate comes from the tier her outlet's achievement (% of the outlet target) falls in; with no tiers, the commission rate.</div>
      <table className="t"><thead><tr><th>Manager</th><th>Type</th><th>Outlet</th><th className="num">Outlet target</th><th className="num">Commission rate</th><th>Achievement tiers</th><th /></tr></thead>
        <tbody>{rows.length === 0 && <tr><td colSpan={7} className="muted small">No managers set up yet.</td></tr>}
          {rows.map((m: any) => <tr key={m.id} style={{ opacity: m.active ? 1 : 0.5 }}><td>{m.staff_name}{!m.active && " · off"}</td><td><Badge tone={m.kind === "A" ? "plum" : "bronze"}>Type {m.kind}</Badge></td><td>{m.outlet_name}</td>
            <td className="num">{m.target ? rm(m.target) : "—"}</td><td className="num">{Number(m.rate)}%</td><td className="small">{tierText(m)}</td>
            <td className="num row" style={{ gap: 4, justifyContent: "flex-end" }}>{can("payroll.view") && <button className="btn sm" onClick={() => preview(m)}>This month</button>}
              <button className="btn sm" onClick={() => setEdit({ ...m, target: m.target || "" })}>Edit</button></td></tr>)}</tbody></table>
      <div className="row wrap" style={{ padding: 12, borderTop: "1px solid var(--line)", gap: 8 }}>
        <select className="input" style={{ width: 220 }} value={addFor} onChange={(e) => setAddFor(e.target.value)}>
          <option value="">Add a manager…</option>
          {staff.filter((s: any) => !rows.some((m: any) => m.staff === s.id)).map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
        <button className="btn" disabled={!addFor} onClick={() => setEdit({ staff: Number(addFor), active: true, kind: "A", outlet: outlets[0]?.id || "", target: "", rate: "0",
          tiers: [{ from: "0", to: "80", rate: "0" }, { from: "80", to: "100", rate: "0.5" }, { from: "100", to: "", rate: "1" }] })}>Set up</button>
      </div>
      {pv && <Modal title={`${pv.name} · ${pv.month}/${pv.year} so far`} onClose={() => setPv(null)}>
        {pv.commission === undefined ? <div className="muted">Her manager commission is switched off.</div> : <table className="t small"><tbody>
          <tr><td>Outlet</td><td className="num">{pv.outlet} (Type {pv.kind})</td></tr>
          <tr><td>Outlet valid sales (sets achievement)</td><td className="num">{rm(pv.outlet_sales)}</td></tr>
          <tr><td>Outlet salon sales (excl. own-rate items)</td><td className="num">{rm(pv.salon_sales)}</td></tr>
          {pv.kind === "B" && <tr><td>Less her personal sales</td><td className="num">−{rm(pv.personal_sales)}</td></tr>}
          <tr><td>Commissionable sales</td><td className="num">{rm(pv.base)}</td></tr>
          <tr><td>Achievement</td><td className="num">{pv.achievement ? `${Number(pv.achievement)}% of ${rm(pv.target)}` : "no target"}</td></tr>
          <tr><td>Rate</td><td className="num">{Number(pv.rate)}%</td></tr>
          <tr><td><b>Manager commission</b></td><td className="num b">{rm(pv.commission)}</td></tr></tbody></table>}
      </Modal>}
      {edit && <ManagerForm m={edit} outlets={outlets} onClose={(saved) => { setEdit(null); setAddFor(""); if (saved) qc.invalidateQueries({ queryKey: ["mgr-comm"] }); }} />}
    </div>
  );
}

function ManagerForm({ m: init, outlets, onClose }: { m: any; outlets: any[]; onClose: (saved: boolean) => void }) {
  const [m, setM] = useState<any>({ ...init, tiers: (init.tiers || []).map((t: any) => ({ ...t })) });
  const [err, setErr] = useState<any>(null);
  const setTier = (i: number, k: string, v: string) => setM({ ...m, tiers: m.tiers.map((t: any, j: number) => (j === i ? { ...t, [k]: v } : t)) });
  const save = async () => {
    setErr(null);
    const body = { staff: m.staff, active: m.active, kind: m.kind, outlet: m.outlet, target: m.target || null, rate: m.rate || "0",
      tiers: m.tiers.filter((t: any) => t.from !== "" && t.rate !== "") };
    try {
      if (m.id) await api(`/commission/managers/${m.id}`, { method: "PATCH", body }); else await api("/commission/managers", { body });
      onClose(true);
    } catch (e) { setErr(e); }
  };
  const remove = async () => { if (confirm("Remove her manager commission?")) { try { await api(`/commission/managers/${m.id}`, { method: "DELETE" }); onClose(true); } catch (e) { setErr(e); } } };
  return (
    <Modal title={`Manager commission${m.staff_name ? ` · ${m.staff_name}` : ""}`} onClose={() => onClose(false)}>
      <label className="row small"><input type="checkbox" checked={!!m.active} onChange={(e) => setM({ ...m, active: e.target.checked })} /> On</label>
      <div className="grid g2">
        <Field label="Calculation type"><select className="input" value={m.kind} onChange={(e) => setM({ ...m, kind: e.target.value })}>
          <option value="A">Type A – all outlet sales</option><option value="B">Type B – minus her own sales</option></select></Field>
        <Field label="Assigned outlet"><select className="input" value={m.outlet} onChange={(e) => setM({ ...m, outlet: Number(e.target.value) })}>
          <option value="">Choose…</option>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
        <Field label="Outlet sales target (RM / month)"><input className="input" value={m.target} onChange={(e) => setM({ ...m, target: e.target.value })} /></Field>
        <Field label="Commission rate % (when no tier applies)"><input className="input" value={m.rate} onChange={(e) => setM({ ...m, rate: e.target.value })} /></Field>
      </div>
      <b className="small">Sales achievement tiers</b>
      <div className="small muted">Achievement = outlet sales ÷ outlet target. The tier it falls in sets the rate; above the last tier, the last tier's rate applies. Leave empty to always use the commission rate.</div>
      <table className="t small"><thead><tr><th>From (% of target)</th><th>Below (%)</th><th>Rate %</th><th /></tr></thead>
        <tbody>{m.tiers.map((t: any, i: number) => <tr key={i}>
          <td><input className="input" value={t.from} onChange={(e) => setTier(i, "from", e.target.value)} /></td>
          <td><input className="input" value={t.to} placeholder="no limit" onChange={(e) => setTier(i, "to", e.target.value)} /></td>
          <td><input className="input" value={t.rate} onChange={(e) => setTier(i, "rate", e.target.value)} /></td>
          <td><button className="btn sm" onClick={() => setM({ ...m, tiers: m.tiers.filter((_: any, j: number) => j !== i) })}>×</button></td></tr>)}</tbody></table>
      <button className="btn sm" onClick={() => setM({ ...m, tiers: [...m.tiers, { from: "", to: "", rate: "" }] })}>Add tier</button>
      <ErrorText error={err} />
      <div className="row" style={{ gap: 8 }}><button className="btn p" onClick={save}>Save</button>
        {m.id && <button className="btn ghost" onClick={remove}>Remove</button>}</div>
    </Modal>
  );
}

function PlanForm({ plan, onClose }: { plan: any; onClose: (saved: boolean) => void }) {
  const [p, setP] = useState<any>({ ...plan, tiers: (plan.tiers || []).map((t: any) => ({ ...t })) });
  const [err, setErr] = useState<any>(null);
  const setTier = (i: number, k: string, v: string) => setP({ ...p, tiers: p.tiers.map((t: any, j: number) => (j === i ? { ...t, [k]: v } : t)) });
  const save = async () => {
    setErr(null);
    const body = { staff: p.staff, active: p.active, rate_below: p.rate_below, rate_achieved: p.rate_achieved, sp_below: p.sp_below,
      default_target: p.default_target || null, tiers: p.tiers.filter((t: any) => t.from !== "" && t.rate !== "") };
    try {
      if (p.id) await api(`/commission/plans/${p.id}`, { method: "PATCH", body }); else await api("/commission/plans", { body });
      onClose(true);
    } catch (e) { setErr(e); }
  };
  const remove = async () => { if (confirm("Remove her own rates? She goes back to the standard plan.")) { try { await api(`/commission/plans/${p.id}`, { method: "DELETE" }); onClose(true); } catch (e) { setErr(e); } } };
  return (
    <Modal title={p.staff === null ? "Standard plan (everyone)" : `Her own rates · ${p.staff_name || ""}`} onClose={() => onClose(false)}>
      <label className="row small"><input type="checkbox" checked={!!p.active} onChange={(e) => setP({ ...p, active: e.target.checked })} /> On {p.staff === null ? "(off: staff without their own plan use the item rates)" : ""}</label>
      <div className="grid g2">
        <Field label="Rate A below target (% of sales)"><input className="input" value={p.rate_below} onChange={(e) => setP({ ...p, rate_below: e.target.value })} /></Field>
        <Field label="Rate A target reached (% of target)"><input className="input" value={p.rate_achieved} onChange={(e) => setP({ ...p, rate_achieved: e.target.value })} /></Field>
        <Field label="Service points below target (% of normal SP)"><input className="input" value={p.sp_below} onChange={(e) => setP({ ...p, sp_below: e.target.value })} /></Field>
        <Field label="Default personal target (optional)"><input className="input" value={p.default_target} placeholder="used when no monthly target is set" onChange={(e) => setP({ ...p, default_target: e.target.value })} /></Field>
      </div>
      <b className="small">Rate B – extra sales bonus tiers</b>
      <div className="small muted">Paid on (Sales − Target) at the rate of the tier her total sales fall in. Above the last tier, the last tier's rate applies; below the first tier, no bonus.</div>
      <table className="t small"><thead><tr><th>From (RM)</th><th>Below (RM)</th><th>Rate %</th><th /></tr></thead>
        <tbody>{p.tiers.map((t: any, i: number) => <tr key={i}>
          <td><input className="input" value={t.from} onChange={(e) => setTier(i, "from", e.target.value)} /></td>
          <td><input className="input" value={t.to} placeholder="no limit" onChange={(e) => setTier(i, "to", e.target.value)} /></td>
          <td><input className="input" value={t.rate} onChange={(e) => setTier(i, "rate", e.target.value)} /></td>
          <td><button className="btn sm" onClick={() => setP({ ...p, tiers: p.tiers.filter((_: any, j: number) => j !== i) })}>×</button></td></tr>)}</tbody></table>
      <button className="btn sm" onClick={() => setP({ ...p, tiers: [...p.tiers, { from: "", to: "", rate: "" }] })}>Add tier</button>
      <ErrorText error={err} />
      <div className="row" style={{ gap: 8 }}><button className="btn p" onClick={save}>Save</button>
        {p.id && p.staff !== null && <button className="btn ghost" onClick={remove}>Remove her own rates</button>}</div>
    </Modal>
  );
}

function PlanCalculator() {
  const [f, setF] = useState({ sales: "17000", own_sales: "3000", own_rate: "5", target: "18000", normal_sp: "100" });
  const { data } = useQuery({ queryKey: ["plan-calc", f], queryFn: () => api("/commission/plan-calculator", { body: f }) });
  return (
    <div className="card col">
      <h3>Calculator (standard plan)</h3>
      <div className="grid g3">
        {Object.entries({ sales: "Salon sales received (RM)", own_sales: "Own-rate item sales (RM)", own_rate: "Own rate %", target: "Personal target (RM)", normal_sp: "Normal SP" }).map(([k, l]) => (
          <Field key={k} label={l}><input className="input" value={(f as any)[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></Field>))}
      </div>
      {data && <div className="row wrap">
        <Badge tone={data.target_achieved ? "green" : "amber"}>{data.target_achieved ? "Target achieved" : "Below target"}</Badge>
        <span>Rate A <b>{rm(data.rate_a)}</b></span><span>Rate B <b>{rm(data.rate_b)}</b>{Number(data.tier_rate) ? <span className="small muted"> ({Number(data.tier_rate)}%)</span> : null}</span>
        {Number(data.own) ? <span>Own-rate items <b>{rm(data.own)}</b></span> : null}<span className="small muted">valid sales {rm(data.valid)}</span>
        <span>Total <b style={{ fontSize: 18 }}>{rm(data.total)}</b></span><span>Service points <b>{data.service_points}</b></span></div>}
    </div>
  );
}

export function Calculator() {
  const [f, setF] = useState({ monthly_sales: "18000", rate_percent: "5", target: "20000", total_days: "30", ul_mc_days: "2", normal_service_points: "100" });
  const { data } = useQuery({ queryKey: ["calc", f], queryFn: () => api("/commission/calculator", { body: f }) });
  return (
    <div className="card col">
      <h3>Calculator (policy example pre-filled)</h3>
      <div className="grid g3">
        {Object.entries({ monthly_sales: "Monthly sales", target: "Target", rate_percent: "Normal rate %", total_days: "Calendar days", ul_mc_days: "UL / MC days", normal_service_points: "Normal SP" }).map(([k, l]) => (
          <Field key={k} label={l}><input className="input" value={(f as any)[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></Field>
        ))}
      </div>
      {data && <div className="row wrap">
        <Badge tone={data.target_achieved ? "green" : "amber"}>{data.target_achieved ? "Target achieved — 100%" : "Target not achieved — 50%"}</Badge>
        <span>Commission <b style={{ fontSize: 18 }}>{rm(data.commission)}</b></span><span>Service points <b>{data.service_points}</b></span>
        <span className="small muted">({data.actual_days} of {f.total_days} days)</span></div>}
    </div>
  );
}

/* ---------------- Payroll & salary (Owner) ---------------- */
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const KINDS: [string, string][] = [["ALLOWANCE", "Allowance / incentive"], ["COMMISSION", "Commission"], ["BONUS", "Bonus"],
  ["OVERTIME", "Overtime / extra hours"], ["REIMBURSEMENT", "Claim / reimbursement"], ["UNPAID_LEAVE", "Unpaid leave"], ["DEDUCTION", "Other deduction"]];
const RESIDENCY: Record<string, string> = { MY: "Malaysian", PR: "Permanent resident", FOREIGN: "Foreign worker" };

export function Payroll() {
  const { can } = useAuth();
  const manage = can("payroll.manage");
  const qc = useQueryClient();
  const [y, setY] = useState(now.getFullYear());
  const [m, setM] = useState(now.getMonth() + 1);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState("");
  const [slip, setSlip] = useState<any>(null);
  const [editSal, setEditSal] = useState<any>(null);
  const [item, setItem] = useState<any>(null);
  const { data: summary } = useQuery({ queryKey: ["pay-summary", y, m], queryFn: () => api(`/payroll/summary?year=${y}&month=${m}`) });
  const { data: salaries = [] } = useQuery({ queryKey: ["salaries"], queryFn: () => list("/payroll/salaries?limit=500") });
  const { data: missing = [] } = useQuery({ queryKey: ["salaries-missing"], queryFn: () => api("/payroll/salaries/missing").catch(() => []) });
  const [slipFind, setSlipFind] = useState("");
  const { data: items = [] } = useQuery({ queryKey: ["pay-items", y, m], queryFn: () => list(`/payroll/items?year=${y}&month=${m}&limit=500`) });
  const { data: st = [] } = useQuery({ queryKey: ["statements", y, m], queryFn: () => list(`/commission/statements?year=${y}&month=${m}&limit=500`) });
  const refresh = () => ["pay-summary", "salaries", "salaries-missing", "pay-items", "statements", "payslip"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
  const go = async (label: string, fn: () => Promise<any>) => { setErr(null); setBusy(label); try { await fn(); refresh(); } catch (e) { setErr(e); } finally { setBusy(""); } };
  const rows = summary?.rows || [];
  const published = rows.length > 0 && rows.every((r: any) => r.published);
  const allPaid = published && rows.every((r: any) => r.paid);
  const [paying, setPaying] = useState(false);
  const openSlip = async (r: any) => { try { setSlip(await api(`/payroll/payslips/${r.id}`)); } catch (e) { setErr(e); } };
  const salName = (id: number) => salaries.find((s: any) => s.staff === id)?.staff_name || "";
  return (
    <Page title="Payroll & salary" sub="Confidential: the Owner and the Payroll group only. EPF, SOCSO, LINDUNG 24 Jam and EIS are worked out from the official KWSP and PERKESO tables."
      actions={<>
        <Field label="Month"><select className="input" value={m} onChange={(e) => setM(Number(e.target.value))}>{MONTHS.map((x, i) => <option key={i} value={i + 1}>{x}</option>)}</select></Field>
        <Field label="Year"><input className="input" style={{ width: 90 }} value={y} onChange={(e) => setY(Number(e.target.value))} /></Field>
      </>}>
      <ErrorText error={err} />
      {manage && <div className="card row" style={{ gap: 8, flexWrap: "wrap", marginBottom: 16 }}>
        <span className="small muted grow">Each month: 1. check commission (worked out on money received; running payroll refreshes it too), 2. add any bonus, overtime, claims or deductions, 3. run payroll and check, 4. publish the payslips to staff, 5. pay the salaries and mark them paid.</span>
        <button className="btn" disabled={!!busy || published} onClick={() => go("c", () => api("/commission/statements/compute", { body: { year: y, month: m } }))}>1. Compute commission</button>
        <button className="btn" disabled={published} onClick={() => setItem({ year: y, month: m, kind: "ALLOWANCE", label: "", amount: "", staff: "" })}>2. Add pay item</button>
        <button className="btn p" disabled={!!busy || published} onClick={() => go("r", () => api("/payroll/run", { body: { year: y, month: m } }))}>{busy === "r" ? "Working…" : rows.length ? "3. Run payroll again" : "3. Run payroll"}</button>
        <button className="btn p" disabled={!!busy || !rows.length || published}
          onClick={() => confirm(`Publish ${rows.length} payslips for ${MONTHS[m - 1]} ${y}? Staff will be notified, and the month and its commission are locked.`) && go("p", () => api("/payroll/publish", { body: { year: y, month: m } }))}>4. Publish payslips</button>
        <button className="btn p" disabled={!!busy || !published || allPaid} onClick={() => setPaying(true)}>{allPaid ? "5. All paid ✓" : "5. Mark salaries paid"}</button>
      </div>}
      {summary && rows.length > 0 && <>
        <div className="grid g3" style={{ marginBottom: 16 }}>
          {Object.entries(summary.to_pay).map(([k, v]: any) => <div key={k} className="card"><div className="small muted">{k}</div><b style={{ fontSize: 20 }}>{rm(v)}</b></div>)}
        </div>
        <div className="card flush">
          <div className="card-head"><h3>Payslips · {MONTHS[m - 1]} {y} {allPaid ? <Badge tone="green">Paid</Badge> : published ? <Badge tone="blue">Published{summary.paid_count ? ` · ${summary.paid_count} paid` : ""}</Badge> : <Badge tone="amber">Draft</Badge>}</h3>
            <SearchBox value={slipFind} onChange={setSlipFind} placeholder="Search staff" width={180} />
            <button className="btn sm" onClick={() => download(`/payroll/summary?year=${y}&month=${m}&export=csv`, `Payroll_${y}-${String(m).padStart(2, "0")}.csv`).catch(setErr)}><Download size={14} />Download CSV</button>
            <button className="btn sm" onClick={() => download(`/payroll/summary?year=${y}&month=${m}&export=csv&list=payment`, `Salary_payments_${y}-${String(m).padStart(2, "0")}.csv`).catch(setErr)}><Download size={14} />Payment list</button></div>
          <table className="t"><thead><tr><th>Staff</th><th className="num">Gross</th><th className="num">EPF<div className="small muted">staff / employer</div></th>
            <th className="num">SOCSO<div className="small muted">staff / employer</div></th><th className="num">LINDUNG 24J</th><th className="num">EIS<div className="small muted">staff / employer</div></th>
            <th className="num">PCB</th><th className="num">Net pay</th><th>Status</th><th /></tr></thead>
            <tbody>{rows.filter((r: any) => matches({ n: r.name, c: r.staff_code }, slipFind)).map((r: any) => (
              <tr key={r.id} onClick={() => openSlip(r)} style={{ cursor: "pointer" }}>
                <td className="b">{r.name}<div className="small muted">{r.staff_code}{r.notes?.length > 0 && <span style={{ color: "#A4452C" }}> · {r.notes.join(" ")}</span>}</div></td>
                <td className="num">{rm(r.gross)}</td><td className="num">{rm(r.epf_employee)}<div className="small muted">{rm(r.epf_employer)}</div></td>
                <td className="num">{rm(r.socso_employee)}<div className="small muted">{rm(r.socso_employer)}</div></td><td className="num">{rm(r.skbbk_employee)}</td>
                <td className="num">{rm(r.eis_employee)}<div className="small muted">{rm(r.eis_employer)}</div></td><td className="num">{rm(r.pcb)}</td>
                <td className="num b">{rm(r.net)}</td>
                <td className="small">{r.paid ? <><Badge tone="green">Paid</Badge><div className="muted">{r.paid_on}{r.paid_ref && ` · ${r.paid_ref}`}</div></> : r.published ? <Badge tone="blue">To pay</Badge> : <Badge tone="amber">Draft</Badge>}</td>
                <td><button className="btn sm">View</button></td></tr>))}
              <tr style={{ background: "var(--blush)" }}><td className="b">Total</td><td className="num b">{rm(summary.totals.gross)}</td>
                <td className="num">{rm(summary.totals.epf_employee)}<div className="small muted">{rm(summary.totals.epf_employer)}</div></td>
                <td className="num">{rm(summary.totals.socso_employee)}<div className="small muted">{rm(summary.totals.socso_employer)}</div></td>
                <td className="num">{rm(summary.totals.skbbk_employee)}</td><td className="num">{rm(summary.totals.eis_employee)}<div className="small muted">{rm(summary.totals.eis_employer)}</div></td>
                <td className="num">{rm(summary.totals.pcb)}</td><td className="num b">{rm(summary.totals.net)}</td><td className="small">{published && !allPaid && <>Still to pay <b>{rm(summary.unpaid_net)}</b></>}</td><td /></tr>
            </tbody></table></div>
      </>}
      {paying && <MarkPaid y={y} m={m} rows={rows} onClose={(done) => { setPaying(false); if (done) refresh(); }} />}
      {manage && published && <StatutoryFiles y={y} m={m} />}
      {summary && !rows.length && <div className="card muted">No payroll for {MONTHS[m - 1]} {y} yet.{manage && " Set up each person's salary below, then run payroll."}</div>}

      <div className="card flush" style={{ marginTop: 16 }}><div className="card-head"><h3>Pay items · {MONTHS[m - 1]} {y}</h3><span className="small muted">Bonus, overtime, claims, unpaid leave and deductions for this month</span></div>
        <table className="t"><thead><tr><th>Staff</th><th>Type</th><th>Description</th><th className="num">Amount</th><th /></tr></thead>
          <tbody>{items.map((it: any) => (
            <tr key={it.id}><td className="b">{salName(it.staff) || it.staff}</td><td className="small">{KINDS.find(([k]) => k === it.kind)?.[1]}</td><td className="small">{it.label}</td>
              <td className="num">{rm(it.amount)}</td><td>{manage && !published && <button className="btn sm" onClick={() => go("d", () => api(`/payroll/items/${it.id}`, { method: "DELETE" }))}>Remove</button>}</td></tr>))}
            {!items.length && <tr><td className="empty" colSpan={5}>None this month</td></tr>}</tbody></table></div>

      <div className="card flush" style={{ marginTop: 16 }}><div className="card-head"><h3>Staff pay settings</h3><span className="small muted">Salary, residency and age decide the EPF / SOCSO / EIS rates</span></div>
        <table className="t"><thead><tr><th>Staff</th><th className="num">Basic</th><th className="num">Allowance</th><th>Residency</th><th>Date of birth</th><th className="num">PCB / month</th><th>EPF no.</th><th /></tr></thead>
          <tbody>{salaries.map((s: any) => (
            <tr key={s.id}><td className="b">{s.staff_name}<div className="small muted">{s.staff_code} {s.outlet && `· ${s.outlet}`}</div></td>
              <td className="num">{rm(s.basic_salary)}</td><td className="num">{rm(s.fixed_allowance)}</td><td className="small">{RESIDENCY[s.residency]}</td>
              <td className="small">{s.date_of_birth || <span style={{ color: "#A4452C" }}>missing</span>}</td><td className="num">{rm(s.pcb_monthly)}</td><td className="small">{s.epf_no || "—"}</td>
              <td>{manage && <button className="btn sm" onClick={() => setEditSal(s)}>Edit</button>}</td></tr>))}
            {missing.map((p: any) => (
              <tr key={`m${p.id}`}><td className="b">{p.name}<div className="small muted">{p.staff_code} {p.outlet && `· ${p.outlet}`}</div></td>
                <td colSpan={6} className="small muted">No salary set up yet: not included in payroll</td>
                <td>{manage && <button className="btn sm p" onClick={() => setEditSal({ staff: p.id, staff_name: p.name, basic_salary: "", fixed_allowance: "0", residency: "MY", pcb_monthly: "0", effective_from: `${y}-${String(m).padStart(2, "0")}-01` })}>Set up</button>}</td></tr>))}
          </tbody></table></div>

      <div className="card flush" style={{ marginTop: 16 }}><div className="card-head"><h3>Commission & service points · {MONTHS[m - 1]} {y}</h3></div>
        <table className="t"><thead><tr><th>Staff</th><th className="num">Sales</th><th className="num">Target</th><th>Rate</th><th className="num">Days</th><th className="num">Normal</th><th className="num">Commission</th><th className="num">SP</th><th className="num">TL override</th></tr></thead>
          <tbody>{st.map((s: any) => (
            <tr key={s.id}><td className="b">{s.staff_name}</td><td className="num">{rm(s.monthly_sales)}</td><td className="num">{s.target ? rm(s.target) : "—"}</td>
              <td><Badge tone={s.target_achieved ? "green" : "amber"}>{s.target_achieved ? "100%" : "50%"}</Badge></td>
              <td className="num">{s.actual_days}/{s.total_days}</td><td className="num">{rm(s.normal_commission)}</td><td className="num b">{rm(s.commission)}</td>
              <td className="num">{s.service_points} <span className="muted small">/ {s.normal_service_points}</span></td><td className="num">{rm(s.tl_override)}</td></tr>
          ))}{!st.length && <tr><td className="empty" colSpan={9}>Not computed yet for this month</td></tr>}</tbody></table></div>

      {slip && <PayslipDrawer slip={slip} onClose={() => setSlip(null)} />}
      {editSal && <SalaryForm s={editSal} onClose={(saved) => { setEditSal(null); if (saved) refresh(); }} />}
      {item && <PayItemForm it={item} salaries={salaries} onClose={(saved) => { setItem(null); if (saved) refresh(); }} />}
    </Page>
  );
}

/* EPF Form A, PERKESO (SOCSO + EIS + LINDUNG 24 Jam) and LHDN PCB text files for the portals. */
function StatutoryFiles({ y, m }: { y: number; m: number }) {
  const [err, setErr] = useState<any>(null);
  const [edit, setEdit] = useState(false);
  const { data: ready, refetch } = useQuery({ queryKey: ["stat-files", y, m], queryFn: () => api(`/payroll/files?year=${y}&month=${m}`) });
  const cm = m === 12 ? 1 : m + 1, cy = m === 12 ? y + 1 : y;
  const files: [string, string, string][] = [
    ["epf", "EPF Form A", `KWSP i-Akaun (Employer) → Contribution → choose ${MONTHS[cm - 1]} ${cy} (the month after the wages) → Upload file (TXT).`],
    ["perkeso", "PERKESO: SOCSO + EIS + LINDUNG 24 Jam", `ASSIST portal → Contribution → upload the text file for ${MONTHS[m - 1]} ${y}.`],
    ["pcb", "LHDN PCB (CP39)", `e-PCB Plus / e-Data PCB → upload the text file for ${MONTHS[m - 1]} ${y}.`]];
  return (
    <div className="card" style={{ marginTop: 16 }}>
      <div className="row"><h3 className="grow" style={{ margin: 0 }}>Files for EPF, PERKESO and LHDN</h3>
        <button className="btn sm" onClick={() => setEdit(true)}>Company details</button></div>
      <div className="small muted" style={{ margin: "6px 0 10px" }}>Made from the published payslips. They hold MyKad numbers and wages: keep them off shared folders, and delete them after uploading. Check your first upload to each portal carefully.</div>
      <ErrorText error={err} />
      {files.map(([k, label, how]) => {
        const r = ready?.[k];
        return (
          <div key={k} className="card" style={{ marginBottom: 8 }}>
            <div className="row"><div className="grow"><b>{label}</b>{r?.ok && <span className="small muted"> · {r.count} staff · {rm(r.total)}</span>}<div className="small muted">{how}</div></div>
              <button className="btn sm p" disabled={!r?.ok} onClick={() => download(`/payroll/files/${k}?year=${y}&month=${m}`, r.name).catch(setErr)}><Download size={14} />{r?.name || "Download"}</button></div>
            {r && !r.ok && <ul className="small" style={{ color: "#A4452C", margin: "6px 0 0", paddingLeft: 18 }}>{r.problems.slice(0, 10).map((p: string) => <li key={p}>{p}</li>)}
              {r.problems.length > 10 && <li>…and {r.problems.length - 10} more</li>}</ul>}
          </div>);
      })}
      {edit && <EmployerForm onClose={() => { setEdit(false); refetch(); }} />}
    </div>
  );
}

function EmployerForm({ onClose }: { onClose: () => void }) {
  const { data } = useQuery({ queryKey: ["pay-employer"], queryFn: () => api("/payroll/employer") });
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const v = d || data?.values || {};
  const save = async () => { setErr(null); try { await api("/payroll/employer", { method: "PUT", body: v }); onClose(); } catch (e) { setErr(e); } };
  return (
    <Drawer title="Company details for EPF, PERKESO and LHDN" onClose={onClose}>
      {data && Object.entries(data.labels).map(([k, label]: any) => (
        <Field key={k} label={label}><input className="input" value={v[k] || ""} onChange={(e) => setD({ ...v, [k]: e.target.value })} /></Field>))}
      <ErrorText error={err} />
      <button className="btn p" onClick={save}>Save</button>
    </Drawer>
  );
}

function PayslipDrawer({ slip, onClose }: { slip: any; onClose: () => void }) {
  const [err, setErr] = useState<any>(null);
  const part = (t: string) => (slip.lines || []).filter((l: any) => l.type === t);
  return (
    <Drawer title={`${slip.staff_name} · ${MONTHS[slip.month - 1]} ${slip.year}`} onClose={onClose}>
      {(slip.statutory?.notes || []).map((n: string) => <div key={n} className="note warn small">{n}</div>)}
      {[["Earnings", "earning"], ["Deductions", "deduction"], ["Paid by the employer", "employer"]].map(([t, k]) => part(k).length > 0 && (
        <div key={k} className="card flush"><div className="card-head"><b>{t}</b></div>
          <table className="t"><tbody>{part(k).map((l: any, i: number) => <tr key={i}><td className="small">{l.label}</td><td className="num">{rm(l.amount)}</td></tr>)}</tbody></table></div>))}
      <div className="row"><span className="grow">Gross {rm(slip.gross)} · Deductions {rm(slip.deductions)}</span><b style={{ fontSize: 18 }}>Net {rm(slip.net)}</b></div>
      <div className="small muted">SOCSO category {slip.statutory?.socso_category}{slip.statutory?.age != null && ` · age ${slip.statutory.age}`} · {RESIDENCY[slip.statutory?.residency] || ""}</div>
      <ErrorText error={err} />
      <button className="btn" onClick={() => download(`/payroll/payslips/${slip.id}/pdf`, `Payslip_${slip.year}-${slip.month}_${slip.staff_code || slip.id}.pdf`).catch(setErr)}><Download size={15} />Download PDF</button>
    </Drawer>
  );
}

function SalaryForm({ s, onClose }: { s: any; onClose: (saved: boolean) => void }) {
  const [d, setD] = useState<any>({ ...s });
  const [err, setErr] = useState<any>(null);
  const f = (k: string) => (e: any) => setD({ ...d, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  const save = async () => {
    setErr(null);
    const body = { staff: d.staff, basic_salary: d.basic_salary, fixed_allowance: d.fixed_allowance || 0, residency: d.residency,
      date_of_birth: d.date_of_birth || null, pcb_monthly: d.pcb_monthly || 0, epf_no: d.epf_no || "", socso_no: d.socso_no || "", tax_no: d.tax_no || "",
      bank_name: d.bank_name || "", bank_account_last4: d.bank_account_last4 || "", socso_first_insured_55_plus: !!d.socso_first_insured_55_plus,
      skbbk_opted_out: !!d.skbbk_opted_out, eis_exempt: !!d.eis_exempt, effective_from: d.effective_from || isoDate(new Date()),
      id_type: d.id_type || "NRIC", id_country: d.id_country || "", ...(d.id_number ? { id_number: d.id_number } : {}) };
    try { if (s.id) await api(`/payroll/salaries/${s.id}`, { method: "PATCH", body }); else await api("/payroll/salaries", { body }); onClose(true); }
    catch (e) { setErr(e); }
  };
  return (
    <Drawer title={`Pay settings · ${s.staff_name}`} onClose={() => onClose(false)}>
      <div className="grid g2"><Field label={`Basic salary (${CURRENCY.symbol})`}><input className="input" type="number" step="0.01" value={d.basic_salary} onChange={f("basic_salary")} /></Field>
        <Field label={`Fixed allowance (${CURRENCY.symbol})`}><input className="input" type="number" step="0.01" value={d.fixed_allowance} onChange={f("fixed_allowance")} /></Field></div>
      <div className="grid g2"><Field label="Residency"><select className="input" value={d.residency} onChange={f("residency")}>{Object.entries(RESIDENCY).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
        <Field label="Date of birth"><input className="input" type="date" value={d.date_of_birth || ""} onChange={f("date_of_birth")} /></Field></div>
      <Field label={`PCB / MTD per month (${CURRENCY.symbol})`}><input className="input" type="number" step="0.01" value={d.pcb_monthly} onChange={f("pcb_monthly")} /></Field>
      <div className="small muted" style={{ marginTop: -8 }}>Use LHDN's PCB calculator (e-PCB Plus) for each person, then enter the monthly amount here.</div>
      <div className="grid g3"><Field label="EPF no."><input className="input" value={d.epf_no || ""} onChange={f("epf_no")} /></Field>
        <Field label="SOCSO no."><input className="input" value={d.socso_no || ""} onChange={f("socso_no")} /></Field>
        <Field label="Tax no."><input className="input" value={d.tax_no || ""} onChange={f("tax_no")} /></Field></div>
      <div className="grid g3"><Field label="ID for EPF / SOCSO / LHDN"><select className="input" value={d.id_type || "NRIC"} onChange={f("id_type")}>
          <option value="NRIC">MyKad</option><option value="PASSPORT">Passport</option></select></Field>
        <Field label={d.id_type === "PASSPORT" ? "Passport no." : "MyKad no."}><input className="input" autoComplete="off" value={d.id_number || ""}
          placeholder={s.id_number_last4 ? `${s.id_number_last4} (type to change)` : d.id_type === "PASSPORT" ? "A1234567" : "900615-10-5521"} onChange={f("id_number")} /></Field>
        {d.id_type === "PASSPORT" ? <Field label="Passport country"><input className="input" maxLength={2} placeholder="ID, BD, NP…" value={d.id_country || ""} onChange={f("id_country")} /></Field> : <div />}</div>
      <div className="small muted" style={{ marginTop: -8 }}>Only used in the EPF, PERKESO and LHDN upload files. Stored encrypted; screens show the last 4 digits only.{d.id_type === "PASSPORT" && " Foreign workers: put the SOCSO foreign worker no. (SF…) in SOCSO no."}</div>
      <div className="grid g2"><Field label="Bank"><input className="input" value={d.bank_name || ""} onChange={f("bank_name")} /></Field>
        <Field label="Account (last 4 digits)"><input className="input" maxLength={4} value={d.bank_account_last4 || ""} onChange={f("bank_account_last4")} /></Field></div>
      <label className="row small"><input type="checkbox" checked={!!d.socso_first_insured_55_plus} onChange={f("socso_first_insured_55_plus")} />First insured with SOCSO at 55 or older (Second Category)</label>
      <label className="row small"><input type="checkbox" checked={!!d.skbbk_opted_out} onChange={f("skbbk_opted_out")} />Opted out of LINDUNG 24 Jam (Malaysians only)</label>
      <label className="row small"><input type="checkbox" checked={!!d.eis_exempt} onChange={f("eis_exempt")} />Not covered by EIS (e.g. 57+ and never contributed)</label>
      <div className="small muted">From age 60 the EPF and SOCSO rates change and EIS stops, using the date of birth. Foreign workers pay EPF at 2% + 2% and no EIS.</div>
      <ErrorText error={err} />
      <button className="btn p" onClick={save} disabled={!d.basic_salary}>Save</button>
    </Drawer>
  );
}

function PayItemForm({ it, salaries, onClose }: { it: any; salaries: any[]; onClose: (saved: boolean) => void }) {
  const [d, setD] = useState<any>({ ...it });
  const [err, setErr] = useState<any>(null);
  const save = async () => { setErr(null); try { await api("/payroll/items", { body: d }); onClose(true); } catch (e) { setErr(e); } };
  return (
    <Modal title={`Pay item · ${MONTHS[it.month - 1]} ${it.year}`} onClose={() => onClose(false)}>
      <div className="col">
        <Field label="Staff"><select className="input" value={d.staff} onChange={(e) => setD({ ...d, staff: Number(e.target.value) })}>
          <option value="">Choose…</option>{salaries.map((s: any) => <option key={s.staff} value={s.staff}>{s.staff_name}</option>)}</select></Field>
        <Field label="Type"><select className="input" value={d.kind} onChange={(e) => setD({ ...d, kind: e.target.value })}>{KINDS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
        <div className="small muted">{({ BONUS: "EPF applies; no SOCSO or EIS.", OVERTIME: "SOCSO and EIS apply; no EPF.", REIMBURSEMENT: "Paid back as it is; no contributions.",
          UNPAID_LEAVE: "Enter the amount to take off; it lowers EPF, SOCSO and EIS too.", DEDUCTION: "Taken from net pay, e.g. a salary advance." } as any)[d.kind] || "EPF, SOCSO and EIS apply."}</div>
        <Field label="Description"><input className="input" value={d.label} onChange={(e) => setD({ ...d, label: e.target.value })} placeholder="e.g. Year-end bonus" /></Field>
        <Field label={`Amount (${CURRENCY.symbol})`}><input className="input" type="number" step="0.01" value={d.amount} onChange={(e) => setD({ ...d, amount: e.target.value })} /></Field>
        <ErrorText error={err} />
        <button className="btn p" disabled={!d.staff || !d.label || !(Number(d.amount) > 0)} onClick={save}>Add</button>
      </div>
    </Modal>
  );
}

/* Step 5: record that salaries have been paid (all, or chosen staff), with the bank batch reference. */
function MarkPaid({ y, m, rows, onClose }: { y: number; m: number; rows: any[]; onClose: (done: boolean) => void }) {
  const todo = rows.filter((r: any) => r.published && !r.paid);
  const paid = rows.filter((r: any) => r.paid);
  const [pick, setPick] = useState<number[]>(todo.map((r: any) => r.id));
  const [method, setMethod] = useState("BANK");
  const [ref, setRef] = useState("");
  const [day, setDay] = useState(new Date().toISOString().slice(0, 10));
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const total = todo.filter((r: any) => pick.includes(r.id)).reduce((a: number, r: any) => a + Number(r.net), 0);
  const go = async (body: any) => {
    setErr(null); setBusy(true);
    try { await api("/payroll/mark-paid", { body: { year: y, month: m, ...body } }); onClose(true); } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Modal title={`Salaries paid · ${MONTHS[m - 1]} ${y}`} onClose={() => onClose(false)}>
      <div className="col">
        {todo.length > 0 ? <>
          <span className="small">Tick who has been paid. Each staff member is notified and their payslip shows the payment date.</span>
          <div style={{ maxHeight: 240, overflow: "auto" }}>
            <label className="row small b" style={{ padding: "3px 0" }}><input type="checkbox" checked={pick.length === todo.length} onChange={(e) => setPick(e.target.checked ? todo.map((r: any) => r.id) : [])} />Everyone ({todo.length})</label>
            {todo.map((r: any) => <label key={r.id} className="row small" style={{ padding: "3px 0" }}>
              <input type="checkbox" checked={pick.includes(r.id)} onChange={(e) => setPick(e.target.checked ? [...pick, r.id] : pick.filter((x) => x !== r.id))} />
              <span className="grow">{r.name}<span className="muted">{r.bank ? ` · ${r.bank}${r.account_last4 ? ` ••${r.account_last4}` : ""}` : ""}</span></span><b>{rm(r.net)}</b></label>)}
          </div>
          <Field label="Paid by"><div className="tabs">{[["BANK", "Bank transfer"], ["CASH", "Cash"], ["CHEQUE", "Cheque"]].map(([k, l]) => <button key={k} type="button" className={method === k ? "on" : ""} onClick={() => setMethod(k)}>{l}</button>)}</div></Field>
          <div className="grid g2">
            <Field label="Paid on"><input className="input" type="date" value={day} onChange={(e) => setDay(e.target.value)} /></Field>
            <Field label="Bank batch / reference"><input className="input" value={ref} onChange={(e) => setRef(e.target.value)} placeholder="e.g. Maybank2E batch no." /></Field>
          </div>
          <ErrorText error={err} />
          <button className="btn p" disabled={busy || !pick.length} onClick={() => go({ ids: pick, method, ref, paid_on: day })}>Mark {pick.length} paid · {rm(total)}</button>
        </> : <div className="note">Everyone's salary for this month is marked paid.</div>}
        {paid.length > 0 && <div className="small muted">Marked paid by mistake? <a href="#" onClick={(e) => { e.preventDefault(); confirm(`Undo "paid" for all ${paid.length} payslips this month?`) && go({ undo: true }); }}>Undo paid for this month</a></div>}
        <p className="small muted">Logged in the audit trail.</p>
      </div>
    </Modal>
  );
}
