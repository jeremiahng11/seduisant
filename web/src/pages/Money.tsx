import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CURRENCY, api, list, rm } from "../api";
import { useAuth } from "../auth";
import { Badge, ErrorText, Field, Page } from "../components/ui";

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
        <div><b>How it's calculated each month</b><br />
          Commission = Monthly Sales × Applicable Rate × (Actual Calendar Days ÷ Total Calendar Days)<br />
          Service Point = Normal SP Entitlement × Applicable % × (Actual Calendar Days ÷ Total Calendar Days)<br />
          <span className="small muted">Target achieved → normal rates. Not achieved → 50%. UL / MC days reduce actual days. Service points count only for treatments confirmed by both beautician and client.</span></div>
      </div>
      <div className="grid g2">
        <div className="card flush"><div className="card-head"><h3>Rate rules (individual → group → standard)</h3></div>
          <table className="t"><thead><tr><th>Applies to</th><th>Item</th><th className="num">Rate</th></tr></thead>
            <tbody>{rules.map((r: any) => <tr key={r.id}><td><Badge tone={r.scope === "INDIVIDUAL" ? "bronze" : r.scope === "GROUP" ? "plum" : "grey"}>{r.scope.toLowerCase()}</Badge> {name(r)}</td><td className="small">{item(r)}</td><td className="num b">{r.rate_percent}%</td></tr>)}</tbody></table>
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
          <Calculator />
          <div className="card flush"><div className="card-head"><h3>Monthly targets · {now.toLocaleDateString("en-MY", { month: "long", year: "numeric" })}</h3></div>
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

function Calculator() {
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
export function Payroll() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [y, setY] = useState(now.getFullYear());
  const [m, setM] = useState(now.getMonth() + 1);
  const { data: salaries = [] } = useQuery({ queryKey: ["salaries"], queryFn: () => list("/payroll/salaries?limit=500") });
  const { data: st = [] } = useQuery({ queryKey: ["statements", y, m], queryFn: () => list(`/commission/statements?year=${y}&month=${m}&limit=500`) });
  const [err, setErr] = useState<any>(null);
  const compute = async () => { setErr(null); try { await api("/commission/statements/compute", { body: { year: y, month: m } }); qc.invalidateQueries({ queryKey: ["statements"] }); } catch (e) { setErr(e); } };
  const saveSalary = async (s: any, v: string) => { await api(`/payroll/salaries/${s.id}`, { method: "PATCH", body: { basic_salary: v } }); qc.invalidateQueries({ queryKey: ["salaries"] }); };
  return (
    <Page title="Payroll & salary" sub="Confidential. Visible only to the Owner (never to Accounts or outlet managers)."
      actions={<>
        <Field label="Month"><select className="input" value={m} onChange={(e) => setM(Number(e.target.value))}>{Array.from({ length: 12 }, (_, i) => <option key={i} value={i + 1}>{i + 1}</option>)}</select></Field>
        <Field label="Year"><input className="input" style={{ width: 90 }} value={y} onChange={(e) => setY(Number(e.target.value))} /></Field>
        {can("payroll.manage") && <button className="btn p" onClick={compute}>Compute commission</button>}
      </>}>
      <ErrorText error={err} />
      <div className="card flush"><div className="card-head"><h3>Commission & service point statements</h3></div>
        <table className="t"><thead><tr><th>Staff</th><th className="num">Sales</th><th className="num">Target</th><th>Rate</th><th className="num">Days</th><th className="num">Normal</th><th className="num">Commission</th><th className="num">SP</th><th className="num">TL override</th></tr></thead>
          <tbody>{st.map((s: any) => (
            <tr key={s.id}><td className="b">{s.staff_name}</td><td className="num">{rm(s.monthly_sales)}</td><td className="num">{s.target ? rm(s.target) : "—"}</td>
              <td><Badge tone={s.target_achieved ? "green" : "amber"}>{s.target_achieved ? "100%" : "50%"}</Badge></td>
              <td className="num">{s.actual_days}/{s.total_days}</td><td className="num">{rm(s.normal_commission)}</td><td className="num b">{rm(s.commission)}</td>
              <td className="num">{s.service_points} <span className="muted small">/ {s.normal_service_points}</span></td><td className="num">{rm(s.tl_override)}</td></tr>
          ))}{!st.length && <tr><td className="empty">Not computed yet for this month</td></tr>}</tbody></table></div>
      <div className="card flush" style={{ marginTop: 16 }}><div className="card-head"><h3>Basic salary</h3></div>
        <table className="t"><thead><tr><th>Staff</th><th className="num">Basic</th><th className="num">Allowance</th><th>Bank</th></tr></thead>
          <tbody>{salaries.map((s: any) => (
            <tr key={s.id}><td className="b">{s.staff_name}</td><td className="num">{can("payroll.manage") ? <input className="input" style={{ width: 120, textAlign: "right" }} defaultValue={s.basic_salary} onBlur={(e) => e.target.value !== s.basic_salary && saveSalary(s, e.target.value)} /> : rm(s.basic_salary)}</td>
              <td className="num">{rm(s.fixed_allowance)}</td><td className="small">{s.bank_name} {s.bank_account_last4 && `••${s.bank_account_last4}`}</td></tr>
          ))}</tbody></table></div>
    </Page>
  );
}
