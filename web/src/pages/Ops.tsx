import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, RefreshCw, Send } from "lucide-react";
import { api, fmtDateTime, isoDate, list, rm } from "../api";
import { ROLE_LABEL, useAuth } from "../auth";
import { Avatar, Badge, Drawer, ErrorText, Field, Page, Status, Toggle } from "../components/ui";

/* ---------------- Treatment reviews (dual confirmation exceptions) ---------------- */
export function Reviews() {
  const qc = useQueryClient();
  const { data = [] } = useQuery({ queryKey: ["flagged"], queryFn: () => api("/appointments/flagged") });
  const [note, setNote] = useState<Record<number, string>>({});
  const [err, setErr] = useState<any>(null);
  const resolve = async (id: number, verified: boolean) => {
    setErr(null);
    try { await api(`/appointments/${id}/resolve`, { body: { verified, note: note[id] || "" } }); qc.invalidateQueries({ queryKey: ["flagged"] }); }
    catch (e) { setErr(e); }
  };
  return (
    <Page title="Treatment reviews" sub="Treatments the client disputed or did not confirm. Service points stay on hold until resolved.">
      <ErrorText error={err} />
      <div className="col">
        {data.map((a: any) => (
          <div key={a.id} className="card">
            <div className="row wrap"><b>{a.code}</b><Status s={a.status} /><Badge tone={a.confirmation?.status === "DISPUTED" ? "red" : "amber"}>{a.confirmation?.status === "DISPUTED" ? "Client disputed" : "No client response"}</Badge><span className="grow" /><span className="small muted">{a.outlet_name}</span></div>
            <div className="grid g3" style={{ marginTop: 12 }}>
              <div><div className="small muted">Client</div><b>{a.client_name}</b></div>
              <div><div className="small muted">Beautician (confirmed {a.confirmation && fmtDateTime(a.confirmation.beautician_confirmed_at)})</div><b>{a.performer_name || a.therapist_name}</b></div>
              <div><div className="small muted">Treatment</div>{a.items.map((i: any) => <div key={i.id}>{i.service_name}{i.package_balance && <span className="small muted"> · package, {i.sessions_left} left</span>}</div>)}</div>
            </div>
            {a.confirmation?.dispute_reason && <div className="note small" style={{ marginTop: 10 }}>Client says: “{a.confirmation.dispute_reason}”</div>}
            <div className="row" style={{ marginTop: 12 }}>
              <input className="input grow" placeholder="Review note (required)" value={note[a.id] || ""} onChange={(e) => setNote({ ...note, [a.id]: e.target.value })} />
              <button className="btn danger" onClick={() => resolve(a.id, false)}>Not performed — return session</button>
              <button className="btn p" onClick={() => resolve(a.id, true)}>Verified — release service points</button>
            </div>
          </div>
        ))}
        {!data.length && <div className="card empty">Nothing to review 🎉</div>}
      </div>
    </Page>
  );
}

/* ---------------- Daily PIN ---------------- */
export function Pins() {
  const { can } = useAuth();
  return can("pins.hold") ? <PinControl /> : <PinRequestPage />;
}

function PinControl() {
  const qc = useQueryClient();
  const [shown, setShown] = useState<Record<number, string>>({});
  const { data: outlets = [] } = useQuery({ queryKey: ["pins"], queryFn: () => api("/pins/today") });
  const { data: reqs = [] } = useQuery({ queryKey: ["pinreqs"], queryFn: () => list("/pin-requests?limit=30"), refetchInterval: 15000 });
  const reveal = async (id: number) => {
    if (shown[id]) return setShown({ ...shown, [id]: "" });
    const r = await api(`/pins/${id}/reveal`, { body: {} });
    setShown({ ...shown, [id]: r.pin });
  };
  const regen = async (id: number) => { await api(`/pins/${id}/regenerate`, { body: {} }); setShown({ ...shown, [id]: "" }); qc.invalidateQueries({ queryKey: ["pins"] }); };
  const decide = async (id: number, approve: boolean) => { await api(`/pin-requests/${id}/decide`, { body: { approve } }); qc.invalidateQueries({ queryKey: ["pinreqs"] }); };
  return (
    <Page title="Daily PIN Control" sub="One 4-digit PIN per outlet, new every midnight. Outlets don't hold it — they request it and you send it.">
      <div className="grid g2">
        <div className="col">
          {outlets.map((o: any) => (
            <div key={o.outlet} className="card row">
              <div className="grow"><b>{o.outlet_name}</b><div className="small muted">Used {o.uses}× today</div></div>
              <div style={{ background: shown[o.outlet] ? "var(--ink)" : "#f4efeb", color: shown[o.outlet] ? "#fff" : "#8a9399", borderRadius: 12, padding: "8px 14px", fontSize: 22, fontWeight: 700, letterSpacing: ".2em", minWidth: 120, textAlign: "center" }}>
                {shown[o.outlet] || "••••"}
              </div>
              <button className="btn sm" onClick={() => reveal(o.outlet)}><Eye size={14} />{shown[o.outlet] ? "Hide" : "Reveal"}</button>
              <button className="btn sm" onClick={() => regen(o.outlet)}><RefreshCw size={14} />New</button>
            </div>
          ))}
          <div className="note small">Revealing or regenerating a PIN is itself logged. Three wrong entries lock that user for 15 minutes.</div>
        </div>
        <div className="card flush">
          <div className="card-head"><h3>PIN requests from outlets</h3></div>
          <table className="t"><tbody>
            {reqs.map((r: any) => (
              <tr key={r.id}><td><Avatar name={r.requested_by_name} /></td><td><b>{r.requested_by_name}</b><div className="small muted">{r.outlet_name} · {fmtDateTime(r.created_at)}</div><div className="small">{r.reason}</div></td>
                <td className="num">{r.status === "PENDING" ? <div className="row"><button className="btn sm" onClick={() => decide(r.id, false)}>Decline</button><button className="btn sm p" onClick={() => decide(r.id, true)}><Send size={13} />Approve & send</button></div> : <Badge tone={r.status === "APPROVED" ? "green" : "red"}>{r.status.toLowerCase()}</Badge>}</td></tr>
            ))}
            {!reqs.length && <tr><td className="empty">No requests</td></tr>}
          </tbody></table>
        </div>
      </div>
    </Page>
  );
}

function PinRequestPage() {
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<any>(null);
  const qc = useQueryClient();
  const { data: reqs = [] } = useQuery({ queryKey: ["pinreqs"], queryFn: () => list("/pin-requests?limit=20"), refetchInterval: 15000 });
  const send = async () => {
    setErr(null);
    try { await api("/pin-requests", { body: { reason } }); setReason(""); qc.invalidateQueries({ queryKey: ["pinreqs"] }); } catch (e) { setErr(e); }
  };
  return (
    <Page title="Request today's PIN" sub="HQ holds the daily outlet PIN. Ask for it before any change, cancellation, refund or same-day booking.">
      <div className="grid g2">
        <div className="card col">
          <Field label="What do you need it for?"><input className="input" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. Same-day booking for a walk-in client" /></Field>
          <ErrorText error={err} />
          <button className="btn p" disabled={!reason} onClick={send}><Send size={14} />Send request to HQ</button>
          <div className="note small">When HQ approves, the PIN arrives in your notifications (bell, top right).</div>
        </div>
        <div className="card flush"><div className="card-head"><h3>My requests</h3></div>
          <table className="t"><tbody>{reqs.map((r: any) => <tr key={r.id}><td>{r.reason}<div className="small muted">{fmtDateTime(r.created_at)}</div></td><td className="num"><Badge tone={r.status === "APPROVED" ? "green" : r.status === "PENDING" ? "amber" : "red"}>{r.status.toLowerCase()}</Badge></td></tr>)}</tbody></table>
        </div>
      </div>
    </Page>
  );
}

/* ---------------- Audit ---------------- */
export function Audit() {
  const [pinOnly, setPinOnly] = useState(false);
  const { data = [] } = useQuery({ queryKey: ["audit", pinOnly], queryFn: () => list(`/audit?limit=200${pinOnly ? "&pin_used=true" : ""}`) });
  return (
    <Page title="Audit trail" sub="Every sign-in, booking change, price, commission rule, PIN use and stock edit. Entries cannot be edited or deleted."
      actions={<label className="row small b"><Toggle on={pinOnly} onChange={setPinOnly} />PIN actions only</label>}>
      <div className="card flush">
        <table className="t">
          <thead><tr><th>Time</th><th>User</th><th>Outlet</th><th>Action</th><th>Details</th><th>PIN</th><th>Device / IP</th></tr></thead>
          <tbody>{data.map((e: any) => (
            <tr key={e.id}><td className="small">{fmtDateTime(e.at)}</td><td><b>{e.actor_name || "System"}</b><div className="small muted">{ROLE_LABEL[e.actor_role] || ""}</div></td>
              <td className="small">{e.outlet_name || "—"}</td><td><Badge tone={e.action.includes("fail") || e.action.includes("block") ? "red" : e.action.startsWith("pin") ? "bronze" : "grey"}>{e.action}</Badge></td>
              <td className="small" style={{ maxWidth: 380, wordBreak: "break-word" }}>{e.entity} {e.entity_id}{e.before && <span className="muted"> · before {JSON.stringify(e.before)}</span>}{e.after && <span> → {JSON.stringify(e.after)}</span>}</td>
              <td>{e.pin_used ? "✓" : ""}</td><td className="small muted">{e.device?.slice(0, 8)}<br />{e.ip}</td></tr>
          ))}</tbody>
        </table>
      </div>
    </Page>
  );
}

/* ---------------- Outlets ---------------- */
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
export function Outlets() {
  const qc = useQueryClient();
  const { data = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  const [edit, setEdit] = useState<any>(null);
  return (
    <Page title="Outlets" sub="Each outlet has its own address, operating hours, rooms, staff, service menu, stock and daily PIN.">
      <div className="grid g2">
        {data.map((o: any) => (
          <div key={o.id} className="card col">
            <div className="row"><b className="grow" style={{ fontSize: 16 }}>{o.name}</b><Badge tone={o.is_active ? "green" : "grey"}>{o.is_active ? "Open" : "Inactive"}</Badge></div>
            <div className="small muted">{o.address}</div>
            <div className="small">{o.rooms.length} rooms · clock-in radius {o.geofence_m} m · {o.network_ips.length ? `${o.network_ips.length} outlet Wi-Fi IPs` : "Wi-Fi IP not set"}</div>
            <button className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => setEdit(o)}>Operating hours</button>
          </div>
        ))}
      </div>
      {edit && <HoursEditor o={edit} onClose={() => { setEdit(null); qc.invalidateQueries({ queryKey: ["outlets"] }); }} />}
    </Page>
  );
}

function HoursEditor({ o, onClose }: { o: any; onClose: () => void }) {
  const [rows, setRows] = useState(() => DAYS.map((_, wd) => {
    const h = o.hours.find((x: any) => x.weekday === wd) || {};
    return { weekday: wd, is_open: h.is_open ?? true, opens: h.opens?.slice(0, 5) || "10:00", closes: h.closes?.slice(0, 5) || "20:00", break_start: h.break_start?.slice(0, 5) || "", break_end: h.break_end?.slice(0, 5) || "" };
  }));
  const [err, setErr] = useState<any>(null);
  const set = (i: number, k: string, v: any) => setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  const save = async () => {
    try { await api(`/outlets/${o.id}/hours`, { method: "PUT", body: rows.map((r) => ({ ...r, break_start: r.break_start || null, break_end: r.break_end || null })) }); onClose(); }
    catch (e) { setErr(e); }
  };
  return (
    <Drawer title={`${o.name} · hours`} onClose={onClose}>
      <table className="t"><thead><tr><th>Day</th><th>Open</th><th>From</th><th>To</th><th>Break</th></tr></thead>
        <tbody>{rows.map((r, i) => (
          <tr key={i}><td className="b">{DAYS[i]}</td><td><Toggle on={r.is_open} onChange={(v) => set(i, "is_open", v)} /></td>
            <td><input type="time" className="input" value={r.opens} onChange={(e) => set(i, "opens", e.target.value)} disabled={!r.is_open} /></td>
            <td><input type="time" className="input" value={r.closes} onChange={(e) => set(i, "closes", e.target.value)} disabled={!r.is_open} /></td>
            <td className="row" style={{ gap: 4 }}><input type="time" className="input" value={r.break_start} onChange={(e) => set(i, "break_start", e.target.value)} /><input type="time" className="input" value={r.break_end} onChange={(e) => set(i, "break_end", e.target.value)} /></td></tr>
        ))}</tbody></table>
      <ErrorText error={err} />
      <button className="btn p" onClick={save}>Save hours</button>
    </Drawer>
  );
}

/* ---------------- Users & roles ---------------- */
export function Users() {
  const { me } = useAuth();
  const qc = useQueryClient();
  const { data = [] } = useQuery({ queryKey: ["users"], queryFn: () => list("/users?limit=500") });
  const { data: meta } = useQuery({ queryKey: ["roles"], queryFn: () => api("/users/roles") });
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  const [form, setForm] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const save = async () => {
    setErr(null);
    try {
      const body = { ...form, outlet: form.outlet || null, staff_profile: undefined, is_beautician: form.is_beautician };
      if (form.id) await api(`/users/${form.id}`, { method: "PATCH", body }); else await api("/users", { body });
      setForm(null); qc.invalidateQueries({ queryKey: ["users"] });
    } catch (e) { setErr(e); }
  };
  return (
    <Page title="Users & roles" sub="HQ adds internal users and sets what each can see. Salary data is Owner-only and can never be given to Accounts."
      actions={<button className="btn p" onClick={() => setForm({ name: "", phone: "", role: "STAFF", outlet: "", is_beautician: true, extra_caps: [] })}>Add user</button>}>
      <div className="card flush"><table className="t">
        <thead><tr><th>User</th><th>Type</th><th>Outlet</th><th>Beautician</th><th>Pay data</th><th>Status</th><th /></tr></thead>
        <tbody>{data.map((u: any) => (
          <tr key={u.id}><td><div className="row"><Avatar name={u.name} /><div><b>{u.name}</b><div className="small muted">{u.phone}</div></div></div></td>
            <td><Badge tone="bronze">{ROLE_LABEL[u.role]}</Badge></td><td className="small">{outlets.find((o: any) => o.id === u.outlet)?.name || "All / HQ"}</td>
            <td>{u.is_beautician ? "✓" : ""}</td><td className="small">{u.caps.includes("payroll.view") ? <b>All staff</b> : <span className="muted">Own only</span>}</td>
            <td><Badge tone={u.is_active ? "green" : "grey"}>{u.is_active ? "Active" : "Disabled"}</Badge></td>
            <td><button className="btn sm" onClick={() => setForm({ ...u, outlet: u.outlet || "" })}>Edit</button></td></tr>
        ))}</tbody></table></div>
      {form && (
        <Drawer title={form.id ? "Edit user" : "Add internal user"} onClose={() => setForm(null)}>
          <Field label="Full name"><input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Mobile (login + OTP)"><input className="input" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} disabled={!!form.id} /></Field>
          {!form.id && <Field label="Initial password"><input className="input" type="password" onChange={(e) => setForm({ ...form, password: e.target.value })} /></Field>}
          <Field label="User type">
            <select className="input" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
              {meta?.roles.filter((r: any) => r.value !== "OWNER" || me?.role === "OWNER").map((r: any) => <option key={r.value} value={r.value}>{r.label}</option>)}
            </select>
          </Field>
          <Field label="Outlet"><select className="input" value={form.outlet} onChange={(e) => setForm({ ...form, outlet: e.target.value })}>
            <option value="">HQ / all outlets</option>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
          <label className="row note"><Toggle on={!!form.is_beautician} onChange={(v) => setForm({ ...form, is_beautician: v })} /><span><b>Also performs treatments</b><br /><span className="small muted">Gets her own schedule, clients and commission — sees only her own figures.</span></span></label>
          {form.id && <label className="row"><Toggle on={form.is_active} onChange={(v) => setForm({ ...form, is_active: v })} />Account active</label>}
          <div className="small muted">Permissions for this type: {meta?.roles.find((r: any) => r.value === form.role)?.caps.join(", ")}</div>
          <ErrorText error={err} />
          <button className="btn p" onClick={save}>{form.id ? "Save" : "Create user"}</button>
        </Drawer>
      )}
    </Page>
  );
}

/* ---------------- Reports ---------------- */
export function Reports() {
  const today = new Date();
  const [from, setFrom] = useState(isoDate(new Date(today.getFullYear(), today.getMonth(), 1)));
  const [to, setTo] = useState(isoDate(today));
  const { data } = useQuery({ queryKey: ["report", from, to], queryFn: () => api(`/reports/sales?from=${from}&to=${to}`) });
  return (
    <Page title="Sales reports" sub="Sales only — no salary or commission amounts."
      actions={<><Field label="From"><input type="date" className="input" value={from} onChange={(e) => setFrom(e.target.value)} /></Field><Field label="To"><input type="date" className="input" value={to} onChange={(e) => setTo(e.target.value)} /></Field></>}>
      <div className="grid g4">
        <div className="card kpi"><div className="l">Gross sales</div><div className="v">{rm(data?.gross)}</div></div>
        <div className="card kpi"><div className="l">Refunds</div><div className="v">{rm(data?.refunded)}</div></div>
        <div className="card kpi"><div className="l">Net sales</div><div className="v">{rm(data?.net)}</div></div>
        <div className="card kpi"><div className="l">Paid via app</div><div className="v">{data?.app_share ?? 0}%</div></div>
      </div>
      <div className="grid g2" style={{ marginTop: 16 }}>
        {[["By outlet", "by_outlet"], ["Top items", "by_item"]].map(([t, k]) => (
          <div key={k} className="card flush"><div className="card-head"><h3>{t}</h3></div>
            <table className="t"><tbody>{(data?.[k] || []).map((r: any) => <tr key={r.name}><td>{r.name}</td><td className="num">{r.qty ?? ""}</td><td className="num b">{rm(r.amount)}</td></tr>)}</tbody></table></div>
        ))}
      </div>
    </Page>
  );
}
