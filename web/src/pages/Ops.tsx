import { DeleteAccount, Resignation, SignOutEverywhere } from "../components/AccountRemoval";
import { AuditTools } from "./Extra";
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, RefreshCw, Send } from "lucide-react";
import { api, fmtDateTime, list } from "../api";
import { ROLE_LABEL, useAuth } from "../auth";
import { Avatar, Badge, Drawer, ErrorText, Field, matches, Modal, Page, SearchBox, Status, Toggle } from "../components/ui";

/* ---------------- Treatment reviews (dual confirmation exceptions) ---------------- */
export function Reviews() {
  const qc = useQueryClient();
  const { data = [] } = useQuery({ queryKey: ["flagged"], queryFn: () => api("/appointments/flagged") });
  const [note, setNote] = useState<Record<number, string>>({});
  const [find, setFind] = useState("");
  const [err, setErr] = useState<any>(null);
  const resolve = async (id: number, verified: boolean) => {
    setErr(null);
    try { await api(`/appointments/${id}/resolve`, { body: { verified, note: note[id] || "" } }); qc.invalidateQueries({ queryKey: ["flagged"] }); }
    catch (e) { setErr(e); }
  };
  return (
    <Page title="Treatment reviews" sub="Treatments the client disputed or did not confirm. Service points stay on hold until resolved.">
      <ErrorText error={err} />
      {data.length > 0 && <div style={{ marginBottom: 12 }}><SearchBox value={find} onChange={setFind} placeholder="Search client, beautician, treatment, code" width={320} /></div>}
      <div className="col">
        {data.filter((a: any) => matches(a, find)).map((a: any) => (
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
/* Which booking actions need the daily PIN at the outlets (HQ never needs it). */
function PinRules() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["pin-rules"], queryFn: () => api("/settings/pin-rules") });
  const [err, setErr] = useState<any>(null);
  const set = async (k: string, v: boolean) => { setErr(null); try { await api("/settings/pin-rules", { method: "PUT", body: { [k]: v } }); qc.invalidateQueries({ queryKey: ["pin-rules"] }); } catch (e) { setErr(e); } };
  const rows: [string, string][] = [["same_day_booking", "Booking an appointment for today"], ["change_beautician", "Changing the beautician (or assigning a stand-in)"],
    ["cancel_or_move", "Cancelling or moving a booking"]];
  if (!data) return null;
  return (
    <div className="card col" style={{ gap: 6, marginBottom: 16 }}>
      <b>When outlets need the PIN for bookings</b>
      {rows.map(([k, label]) => <label key={k} className="row small" style={{ gap: 8 }}><input type="checkbox" checked={!!data[k]} onChange={(e) => set(k, e.target.checked)} />{label}<span className="muted">— {data[k] ? "PIN needed" : "no PIN"}</span></label>)}
      <span className="small muted">Only staff allowed to book at the outlet can do these either way, and every change is in the audit log. Refunds, voids and other protected actions always need the PIN.</span>
      <ErrorText error={err} />
    </div>
  );
}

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
      <PinRules />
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
const KIND_TABS = [["", "Everything"], ["business", "Business events"], ["security", "Sign-ins & security"], ["requests", "Changes & sensitive views"], ["calls", "Every API call"]];
/* Every API call: who, what, when, from where, result and time taken. */
function ApiCalls({ rows }: { rows: any[] }) {
  const tone = (st: number) => st >= 500 ? "red" : [401, 403, 429].includes(st) ? "red" : st >= 400 ? "amber" : "green";
  return (
    <div className="card flush">
      <table className="t">
        <thead><tr><th>Time</th><th>User</th><th>Call</th><th>Result</th><th className="num">ms</th><th>Device / IP</th></tr></thead>
        <tbody>{rows.map((e: any) => (
          <tr key={e.id}><td className="small">{fmtDateTime(e.at)}</td>
            <td><b>{e.user_name || (e.method === "JOB" ? "System job" : "Not signed in")}</b><div className="small muted">{ROLE_LABEL[e.role] || ""}</div></td>
            <td className="small" style={{ maxWidth: 460, wordBreak: "break-word" }}><b>{e.method}</b> {e.path}{e.query && <span className="muted"> {JSON.stringify(e.query)}</span>}</td>
            <td><Badge tone={tone(e.status)}>{e.status}</Badge></td><td className="num small">{e.ms}</td>
            <td className="small muted" style={{ maxWidth: 220 }}>{e.ip}<br />{(e.device || "").slice(0, 60)}</td></tr>
        ))}{!rows.length && <tr><td className="empty" colSpan={6}>No calls</td></tr>}</tbody>
      </table>
    </div>
  );
}

export function Audit() {
  const [f, setF] = useState<any>({ kind: "", q: "", from: "", to: "", pin_used: "", status: "" });
  const [page, setPage] = useState(0);
  const query = Object.entries({ ...f, limit: 100, offset: page * 100 }).filter(([, v]) => v !== "").map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join("&");
  const calls = f.kind === "calls";
  const { data } = useQuery({ queryKey: ["audit", query], queryFn: () => api(calls ? `/audit/requests?${query.replace(/(^|&)kind=calls/, "")}` : `/audit?${query}`), placeholderData: (p) => p });
  const rows = data?.results || [];
  const set = (k: string, v: string) => { setF({ ...f, [k]: v }); setPage(0); };
  const tone = (a: string) => a.includes("denied") || a.includes("fail") || a.includes("block") ? "red" : a.startsWith("pin") ? "bronze" : a.startsWith("auth") ? "blue" : a.startsWith("request.") ? "grey" : "green";
  return (
    <Page title="Audit trail" sub="Every action by every user: sign-ins, changes, refused attempts and views of sensitive data. Entries cannot be edited or deleted."
      actions={<AuditTools filters={f} />}>
      <div className="card" style={{ marginBottom: 14 }}>
        <div className="row" style={{ flexWrap: "wrap", alignItems: "flex-end", gap: 10 }}>
          <div className="tabs">{KIND_TABS.map(([k, l]) => <button key={k} className={f.kind === k ? "on" : ""} onClick={() => set("kind", k)}>{l}</button>)}</div>
          <Field label="From"><input className="input" type="date" value={f.from} onChange={(e) => set("from", e.target.value)} /></Field>
          <Field label="To"><input className="input" type="date" value={f.to} onChange={(e) => set("to", e.target.value)} /></Field>
          <Field label="Search"><input className="input" placeholder="User, action, record or ID" value={f.q} onChange={(e) => set("q", e.target.value)} style={{ minWidth: 220 }} /></Field>
          {!calls && <label className="row small b"><Toggle on={f.pin_used === "true"} onChange={(v) => set("pin_used", v ? "true" : "")} />PIN used</label>}
          {calls && <Field label="Result"><select className="input" value={(f as any).status || ""} onChange={(e) => set("status", e.target.value)}>
            <option value="">All</option><option value="ok">Succeeded</option><option value="denied">Refused (no access)</option><option value="error">Failed</option></select></Field>}
        </div>
      </div>
      {calls ? <ApiCalls rows={rows} /> : <div className="card flush">
        <table className="t">
          <thead><tr><th>Time</th><th>User</th><th>Outlet</th><th>Action</th><th>Details</th><th>PIN</th><th>Device / IP</th></tr></thead>
          <tbody>{rows.map((e: any) => (
            <tr key={e.id}><td className="small">{fmtDateTime(e.at)}</td><td><b>{e.actor_name || "System"}</b><div className="small muted">{ROLE_LABEL[e.actor_role] || ""}</div></td>
              <td className="small">{e.outlet_name || "—"}</td><td><Badge tone={tone(e.action)}>{e.action}</Badge></td>
              <td className="small" style={{ maxWidth: 420, wordBreak: "break-word" }}><b>{e.entity} {e.entity_id}</b>{e.before && <span className="muted"> · before {JSON.stringify(e.before)}</span>}{e.after && <span> → {JSON.stringify(e.after)}</span>}</td>
              <td>{e.pin_used ? "✓" : ""}</td><td className="small muted">{e.device?.slice(0, 8)}<br />{e.ip}</td></tr>
          ))}{!rows.length && <tr><td className="empty" colSpan={7}>No entries</td></tr>}</tbody>
        </table></div>}
      <div className="card flush" style={{ marginTop: -1 }}>
        <div className="row" style={{ justifyContent: "flex-end", padding: 12 }}>
          <span className="small muted">{data?.count ? `${page * 100 + 1}–${Math.min((page + 1) * 100, data.count)} of ${data.count}` : ""}</span>
          <button className="btn sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Newer</button>
          <button className="btn sm" disabled={!data || (page + 1) * 100 >= data.count} onClick={() => setPage(page + 1)}>Older</button>
        </div>
      </div>
    </Page>
  );
}

/* ---------------- Outlets ---------------- */
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
export const REGIONS: Record<string, string> = { JB: "Johor Bahru", KL: "Kuala Lumpur / Klang Valley", PENANG: "Penang", SG: "Singapore", OTHER: "Other" };

export function Outlets() {
  const qc = useQueryClient();
  const { can } = useAuth();
  const hq = can("outlets.manage");
  const { data = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  const [edit, setEdit] = useState<any>(null);
  const [form, setForm] = useState<any>(null);
  const [find, setFind] = useState("");
  return (
    <Page title={hq ? "Outlets" : "My outlet"} sub={hq ? "Each outlet has its own address, hours, rooms, staff, menu, stock and daily PIN."
      : "Update your outlet's contact details and opening hours. HQ handles the outlet's name, clock-in settings and app listing."}
      actions={hq && <>
        {data.some((o: any) => o.is_active && !o.visible_in_app) && <button className="btn" onClick={async () => {
          const hidden = data.filter((o: any) => o.is_active && !o.visible_in_app);
          if (!confirm(`Show these ${hidden.length} outlets to clients in the app?\n\n${hidden.map((o: any) => `${o.code} · ${o.name}`).join("\n")}\n\nYou can hide any of them again with its switch (e.g. the HQ office).`)) return;
          try { for (const o of hidden) await api(`/outlets/${o.id}`, { method: "PATCH", body: { visible_in_app: true } }); }
          catch (e: any) { alert(e.message || e); }
          qc.invalidateQueries({ queryKey: ["outlets"] });
        }}>Show all outlets in the client app</button>}
        <button className="btn p" onClick={() => setForm({})}>Add outlet</button></>}>
      {data.length > 4 && <div style={{ marginBottom: 12 }}><SearchBox value={find} onChange={setFind} placeholder="Search outlet name, code, region, address" width={320} /></div>}
      <div className="grid g2">
        {data.filter((o: any) => matches({ ...o, region_name: REGIONS[o.region] }, find)).map((o: any) => (
          <div key={o.id} className="card col">
            <div className="row"><b className="grow" style={{ fontSize: 16 }}>{o.name}</b><Badge tone={o.is_active ? "green" : "grey"}>{o.is_active ? "Open" : "Inactive"}</Badge></div>
            {hq && <label className="row small" style={{ gap: 8 }}><Toggle on={!!o.visible_in_app} onChange={async (v) => {
              try { await api(`/outlets/${o.id}`, { method: "PATCH", body: { visible_in_app: v } }); qc.invalidateQueries({ queryKey: ["outlets"] }); } catch (e: any) { alert(e.message || e); }
            }} />{o.visible_in_app ? "Shown in the client app" : <b style={{ color: "#A4452C" }}>Hidden from the client app</b>}</label>}
            <div className="small muted">{o.address}</div>
            <div className="small">{o.region ? REGIONS[o.region] || o.region : <span style={{ color: "#A4452C" }}>Region not set</span>} · {o.rooms.length} rooms · clock-in radius {o.geofence_m} m · {o.network_ips.length ? `${o.network_ips.length} outlet Wi-Fi IPs` : "Wi-Fi IP not set"}</div>
            <div className="row"><button className="btn sm" onClick={() => setForm(o)}>Edit details</button><button className="btn sm" onClick={() => setEdit(o)}>Operating hours</button></div>
          </div>
        ))}
      </div>
      {edit && <HoursEditor o={edit} onClose={() => { setEdit(null); qc.invalidateQueries({ queryKey: ["outlets"] }); }} />}
      {form && <OutletForm o={form} hq={hq} onClose={() => { setForm(null); qc.invalidateQueries({ queryKey: ["outlets"] }); }} />}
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

/* ---------------- One starting password for staff who haven't signed in yet ---------------- */
function StartingPassword({ onClose }: { onClose: () => void }) {
  const { data: people = [], isLoading } = useQuery({ queryKey: ["starting-password"], queryFn: () => api("/users/starting-password") });
  const [skip, setSkip] = useState<Set<number>>(new Set());
  const [pw, setPw] = useState("");
  const [show, setShow] = useState(false);
  const [done, setDone] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const chosen = people.filter((p: any) => !skip.has(p.id));
  const generate = () => {
    const words = ["Rose", "Lotus", "Jade", "Pearl", "Silk", "Orchid", "Amber", "Coral"];
    const w = words[crypto.getRandomValues(new Uint32Array(1))[0] % words.length];
    setPw(`${w}${1000 + (crypto.getRandomValues(new Uint32Array(1))[0] % 9000)}!`); setShow(true);
  };
  const go = async () => {
    setErr(null); setBusy(true);
    try { setDone(await api("/users/starting-password", { body: { password: pw, user_ids: chosen.map((p: any) => p.id) } })); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const toggle = (id: number) => { const n = new Set(skip); n.has(id) ? n.delete(id) : n.add(id); setSkip(n); };
  return (
    <Modal title="Starting password for new staff" onClose={onClose}>
      {done ? (<>
        <div className="note small">Done: <b>{done.updated}</b> staff can now sign in with <b style={{ fontFamily: "monospace" }}>{pw}</b> until <b>{fmtDateTime(done.expires_at)}</b>.
          At first sign-in each person chooses their own password, then sets up an authenticator app on her phone.</div>
        <div className="note warn small">Share it privately (in person or a direct message), not in a group chat or poster: until each person signs in, anyone with the password and her mobile number could take over her account.</div>
        <button className="btn p" onClick={onClose}>Close</button>
      </>) : (<>
        <div className="small muted">Only staff who have <b>never signed in</b> are listed. Anyone already using the console, and the Owner, are never changed.</div>
        {isLoading ? <div className="muted small">Loading…</div> : !people.length ? <div className="note small">Everyone has already signed in. Nothing to do.</div> : (
          <div className="card flush" style={{ maxHeight: 280, overflowY: "auto" }}><table className="t">
            <thead><tr><th style={{ width: 28 }}><input type="checkbox" checked={!skip.size} onChange={() => setSkip(skip.size ? new Set() : new Set(people.map((p: any) => p.id)))} /></th><th>Staff</th><th>Outlet</th><th>Now</th></tr></thead>
            <tbody>{people.map((p: any) => (
              <tr key={p.id} onClick={() => toggle(p.id)} style={{ cursor: "pointer" }}>
                <td><input type="checkbox" checked={!skip.has(p.id)} readOnly /></td>
                <td><b>{p.name}</b><div className="small muted">{p.staff_code} · {p.phone}</div></td>
                <td className="small">{p.outlet || "HQ"}</td>
                <td className="small">{p.expired ? <span style={{ color: "#A4452C" }}>Expired</span> : p.starting_password ? "Temporary password" : "—"}</td></tr>))}
            </tbody></table></div>)}
        <Field label="Starting password (at least 8 characters)">
          <div className="row" style={{ gap: 8 }}>
            <input className="input grow" type={show ? "text" : "password"} value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="new-password" />
            <button type="button" className="btn sm" onClick={() => setShow(!show)}>{show ? "Hide" : "Show"}</button>
            <button type="button" className="btn sm" onClick={generate}>Suggest one</button>
          </div>
        </Field>
        <div className="small muted">It must be changed at first sign-in, and stops working after 7 days if unused.</div>
        <ErrorText error={err} />
        <button className="btn p" disabled={busy || !chosen.length || pw.length < 8} onClick={go}>Give {chosen.length} staff this starting password</button>
      </>)}
    </Modal>
  );
}

/* ---------------- Users & roles ---------------- */
function ResetLeave({ users, onClose }: { users: any[]; onClose: () => void }) {
  const staff = users.filter((u: any) => u.staff_id && u.is_active !== false);
  const [all, setAll] = useState(true);
  const [pick, setPick] = useState<number[]>([]);
  const [confirm, setConfirm] = useState("");
  const [err, setErr] = useState<any>(null);
  const [done, setDone] = useState("");
  const go = async () => {
    setErr(null);
    try { const r = await api("/hr/leave-reset", { body: all ? { all: true, confirm } : { staff_ids: pick, confirm } }); setDone(`Leave set to 0 for ${r.staff} staff (${r.year}).`); }
    catch (e) { setErr(e); }
  };
  return (
    <Modal title="Reset leave to 0" onClose={onClose}>
      <div className="col">
        {done ? <><div className="note">{done}</div><button className="btn p" onClick={onClose}>Close</button></> : <>
          <span className="small">Sets this year's leave entitlements and days carried forward to 0. Leave already taken stays on record. Set new entitlements on each user afterwards.</span>
          <div className="tabs"><button className={all ? "on" : ""} onClick={() => setAll(true)}>All staff</button><button className={!all ? "on" : ""} onClick={() => setAll(false)}>Choose staff</button></div>
          {!all && <div style={{ maxHeight: 260, overflow: "auto" }}>{staff.map((u: any) => <label key={u.staff_id} className="row small" style={{ padding: "3px 0" }}>
            <input type="checkbox" checked={pick.includes(u.staff_id)} onChange={(e) => setPick(e.target.checked ? [...pick, u.staff_id] : pick.filter((x) => x !== u.staff_id))} />{u.name}</label>)}</div>}
          <Field label="Type RESET to confirm"><input className="input" value={confirm} onChange={(e) => setConfirm(e.target.value)} /></Field>
          <ErrorText error={err} />
          <button className="btn p" disabled={confirm.toUpperCase() !== "RESET" || (!all && !pick.length)} onClick={go}>Reset {all ? "everyone's" : `${pick.length} staff`} leave to 0</button>
        </>}
      </div>
    </Modal>
  );
}

export function Users() {
  const { me, can } = useAuth();
  const [resetLeave, setResetLeave] = useState(false);
  const [find, setFind] = useState("");
  const qc = useQueryClient();
  const { data = [] } = useQuery({ queryKey: ["users"], queryFn: () => list("/users?limit=500") });
  const { data: meta } = useQuery({ queryKey: ["roles"], queryFn: () => api("/users/roles") });
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  const [form, setForm] = useState<any>(null);
  const [starting, setStarting] = useState(false);
  const shownUsers = data.filter((u: any) => matches({ ...u, role_label: ROLE_LABEL[u.role], outlet_label: outlets.find((o: any) => o.id === u.outlet)?.name }, find));
  const { data: groups = [] } = useQuery({ queryKey: ["access-groups"], queryFn: () => api("/access/groups").catch(() => []) });
  const [err, setErr] = useState<any>(null);
  const save = async () => {
    setErr(null);
    try {
      const ents = Object.entries(form.ents || {}).map(([leave_type, days]) => ({ leave_type: Number(leave_type), days }));
      const body = { ...form, outlet: form.outlet || null, staff_profile: undefined, is_beautician: form.is_beautician,
        ents: undefined, leave_entitlements: ents.length ? ents : undefined };
      if (form.id) await api(`/users/${form.id}`, { method: "PATCH", body });
      else { const u: any = await api("/users", { body }); if (u?.phone_note) alert(`${u.name} added. ${u.phone_note}`); }
      setForm(null); qc.invalidateQueries({ queryKey: ["users"] }); qc.invalidateQueries({ queryKey: ["leave-team"] });
    } catch (e) { setErr(e); }
  };
  return (
    <Page title="Users & roles" sub="HQ adds internal users and sets what each can see. Salary data is Owner-only and can never be given to Accounts."
      actions={<>
        {(me?.role === "OWNER" || me?.role === "HQ_ADMIN") && <button className="btn" onClick={() => setStarting(true)}>Starting password</button>}
        {can("hr.manage", "users.manage") && <button className="btn" onClick={() => setResetLeave(true)}>Reset leave to 0</button>}
        <button className="btn p" onClick={() => setForm({ name: "", phone: "", role: "STAFF", outlet: "", is_beautician: true, extra_caps: [] })}>Add user</button></>}>
      {starting && <StartingPassword onClose={() => { setStarting(false); qc.invalidateQueries({ queryKey: ["users"] }); }} />}
      {resetLeave && <ResetLeave users={data} onClose={() => { setResetLeave(false); qc.invalidateQueries({ queryKey: ["leave-team"] }); qc.invalidateQueries({ queryKey: ["users"] }); }} />}
      <div className="row" style={{ marginBottom: 12, gap: 10 }}><SearchBox value={find} onChange={setFind} placeholder="Search name, mobile, staff code, role, outlet" width={340} />
        <span className="small muted">{find ? `${shownUsers.length} of ${data.length}` : `${data.length} users`}</span></div>
      <div className="card flush"><table className="t">
        <thead><tr><th>User</th><th>Type</th><th>Outlet</th><th>Beautician</th><th>Pay data</th><th>Status</th><th /></tr></thead>
        <tbody>{shownUsers.map((u: any) => (
          <tr key={u.id}><td><div className="row"><Avatar name={u.name} /><div><b>{u.name}</b><div className="small muted">{u.phone}</div></div></div></td>
            <td><Badge tone="bronze">{ROLE_LABEL[u.role]}</Badge></td><td className="small">{outlets.find((o: any) => o.id === u.outlet)?.name || "All / HQ"}</td>
            <td>{u.is_beautician ? "✓" : ""}</td><td className="small">{u.caps.includes("payroll.view") ? <b>All staff</b> : <span className="muted">Own only</span>}</td>
            <td>{!u.is_active ? <Badge tone="grey">{u.last_day ? `Left ${u.last_day}` : "Disabled"}</Badge> : u.last_day ? <Badge tone="amber">Leaving {u.last_day}</Badge> : u.mfa_enabled ? <Badge tone="green">Active</Badge>
              : <Badge tone="bronze">Not signed in yet</Badge>}</td>
            <td><button className="btn sm" onClick={() => setForm({ ...u, outlet: u.outlet || "" })}>Edit</button></td></tr>
        ))}</tbody></table></div>
      {form && (
        <Drawer title={form.id ? "Edit user" : "Add internal user"} onClose={() => setForm(null)}>
          <Field label="Full name"><input className="input" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Mobile number (used to sign in)"><input className="input" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })}
            disabled={form.role === "OWNER" && me?.role !== "OWNER"} /></Field>
          {form.id && <div className="small muted" style={{ marginTop: -8 }}>Changing it changes the number they sign in with. Their password and authenticator stay the same, and they get a notice in the app.</div>}
          {form.previous_phones?.length > 0 && <div className="note small"><b>Numbers used before</b>{form.previous_phones.map((p: any, i: number) => (
            <div key={i}>{p.phone} <span className="muted">· until {fmtDateTime(p.used_until)}{p.changed_by && ` · changed by ${p.changed_by}`}</span></div>))}</div>}
          <Field label={form.id ? "Set a new temporary password (optional)" : "Starting password"}>
            <input className="input" type="password" autoComplete="new-password" value={form.password || ""} onChange={(e) => setForm({ ...form, password: e.target.value || undefined })} /></Field>
          <div className="small muted" style={{ marginTop: -8 }}>They must choose their own at the next sign-in. It stops working after 7 days if unused.</div>
          <Field label="User type">
            <select className="input" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
              {meta?.roles.filter((r: any) => r.value !== "OWNER" || me?.role === "OWNER").map((r: any) => <option key={r.value} value={r.value}>{r.label}</option>)}
            </select>
          </Field>
          {groups.length > 0 && form.role !== "OWNER" && <Field label="Extra groups (optional)">
            <div className="col" style={{ gap: 2 }}>{groups.map((g: any) => (
              <label key={g.id} className="row small" style={{ gap: 6 }}>
                <input type="checkbox" checked={(form.access_groups || []).includes(g.id)}
                  onChange={() => setForm({ ...form, access_groups: (form.access_groups || []).includes(g.id) ? form.access_groups.filter((x: number) => x !== g.id) : [...(form.access_groups || []), g.id] })} />
                {g.name}{g.description && <span className="muted"> · {g.description}</span>}</label>))}</div></Field>}
          <Field label="Outlet"><select className="input" value={form.outlet} onChange={(e) => setForm({ ...form, outlet: e.target.value })}>
            <option value="">HQ / all outlets</option>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
          {form.outlet && form.role !== "CLIENT" && <Field label="Also works at (optional)">
            <div className="row wrap" style={{ gap: 10 }}>{outlets.filter((o: any) => String(o.id) !== String(form.outlet)).map((o: any) => (
              <label key={o.id} className="row small" style={{ gap: 6 }}>
                <input type="checkbox" checked={(form.other_outlets || []).includes(o.id)}
                  onChange={() => setForm({ ...form, other_outlets: (form.other_outlets || []).includes(o.id) ? form.other_outlets.filter((x: number) => x !== o.id) : [...(form.other_outlets || []), o.id] })} />
                {o.name}</label>))}</div>
            <span className="small muted">Her main outlet stays the one above (pay, leave approval, her manager). She appears in the calendar, roster and clock-in of these outlets too. Anyone rostered at another outlet also shows there for that week, even without ticking it.</span>
          </Field>}
          <label className="row note"><Toggle on={!!form.is_beautician} onChange={(v) => setForm({ ...form, is_beautician: v })} /><span><b>Also performs treatments</b><br /><span className="small muted">Gets her own schedule, clients and commission — sees only her own figures.</span></span></label>
          {form.id && <label className="row"><Toggle on={form.is_active} onChange={(v) => setForm({ ...form, is_active: v })} /><span>Account active{!form.is_active && <span className="small" style={{ color: "#9A5B13" }}> · when you save, she's signed out of every device and can't sign in</span>}</span></label>}
          {form.id && form.is_active && form.id !== me?.id && (form.role !== "OWNER" || me?.role === "OWNER") && <SignOutEverywhere userId={form.id} name={form.name} />}
          {form.id && form.role !== "CLIENT" && <MfaRow user={form} />}
          {form.id && form.staff_id && form.role !== "OWNER" && form.id !== me?.id && (can("hr.manage") || ["OWNER", "HQ_ADMIN"].includes(me?.role || "")) && <Resignation user={form} />}
          {form.id && form.role !== "OWNER" && form.id !== me?.id && ["OWNER", "HQ_ADMIN"].includes(me?.role || "") && <DeleteAccount userId={form.id} name={form.name} kind="staff" onDone={() => setForm(null)} />}
          {form.role !== "CLIENT" && <LeaveEntitlementEditor staffId={form.staff_id} value={form.ents || {}} onChange={(ents) => setForm({ ...form, ents })} />}
          <div className="small muted">Permissions for this type: {meta?.roles.find((r: any) => r.value === form.role)?.caps.join(", ")}</div>
          <ErrorText error={err} />
          <button className="btn p" onClick={save}>{form.id ? "Save" : "Create user"}</button>
        </Drawer>
      )}
    </Page>
  );
}

function MfaRow({ user }: { user: any }) {
  const [on, setOn] = useState<boolean>(user.mfa_enabled);
  const [err, setErr] = useState<any>(null);
  const reset = async () => {
    if (!confirm(`Reset ${user.name}'s authenticator? They will scan a new QR code at their next sign-in.`)) return;
    try { await api(`/users/${user.id}/reset-mfa`, { body: {} }); setOn(false); } catch (e) { setErr(e); }
  };
  return (
    <div className="card row" style={{ padding: 12 }}>
      <div className="grow"><b>Authenticator app</b><div className="small muted">{on ? "Set up · required at every sign-in" : "Not set up yet · set up at next sign-in"}</div></div>
      {on && <button type="button" className="btn sm" onClick={reset}>Reset (lost phone)</button>}
      <ErrorText error={err} />
    </div>
  );
}

/** Leave days per type for this staff member (this year). Each person can have different numbers. */
function LeaveEntitlementEditor({ staffId, value, onChange }: { staffId?: number; value: Record<string, string>; onChange: (v: Record<string, string>) => void }) {
  const year = new Date().getFullYear();
  const { data: types = [] } = useQuery({ queryKey: ["leave-types"], queryFn: () => list("/leave-types") });
  const { data: cur = [] } = useQuery({ queryKey: ["ent", staffId], enabled: !!staffId, queryFn: () => api(`/leave/entitlement?staff=${staffId}`) });
  const rows = types.map((t: any) => {
    const c = cur.find((b: any) => b.leave_type === t.id);
    return { ...t, days: c ? c.days : staffId ? 0 : t.default_days, taken: c?.taken ?? 0, pending: c?.pending ?? 0 };
  });
  return (
    <div className="card" style={{ padding: 14 }}>
      <div className="row"><b className="grow">Leave entitlement · {year}</b><span className="small muted">days per year</span></div>
      <table className="t" style={{ marginTop: 8 }}>
        <thead><tr><th>Type</th><th style={{ width: 90 }}>Days</th><th>Used</th></tr></thead>
        <tbody>{rows.map((t: any) => (
          <tr key={t.id}><td>{t.name}{t.needs_document && <div className="small muted">Needs document</div>}</td>
            <td>{t.paid
              ? <input className="input" type="number" min={0} step={0.5} style={{ padding: "4px 8px" }}
                  value={value[t.id] ?? Number(t.days)} onChange={(e) => onChange({ ...value, [t.id]: e.target.value })} />
              : <span className="small muted">No limit</span>}</td>
            <td className="small">{Number(t.taken)}{Number(t.pending) > 0 && <span style={{ color: "#C8861C" }}> + {Number(t.pending)} pending</span>}</td></tr>
        ))}</tbody>
      </table>
      <p className="small muted" style={{ marginTop: 8 }}>Unpaid leave has no limit and reduces commission for the days off. Changes are logged.</p>
    </div>
  );
}


function OutletForm({ o, onClose, hq = true }: { o: any; onClose: () => void; hq?: boolean }) {
  const [d, setD] = useState<any>({ code: "", name: "", address: "", phone: "", latitude: "", longitude: "", geofence_m: 60, is_active: true, visible_in_app: true, ...o, network_ips: (o.network_ips || []).join(", ") });
  const [err, setErr] = useState<any>(null);
  const f = (k: string) => (e: any) => setD({ ...d, [k]: e.target.value });
  const save = async () => {
    setErr(null);
    const body = hq ? { code: d.code, name: d.name, address: d.address, phone: d.phone, latitude: d.latitude || null, longitude: d.longitude || null,
      geofence_m: Number(d.geofence_m) || 60, network_ips: String(d.network_ips).split(",").map((x) => x.trim()).filter(Boolean), is_active: d.is_active, visible_in_app: d.visible_in_app, region: d.region || "" }
      : { address: d.address, phone: d.phone, latitude: d.latitude || null, longitude: d.longitude || null };
    try { if (o.id) await api(`/outlets/${o.id}`, { method: "PATCH", body }); else await api("/outlets", { body }); onClose(); } catch (e) { setErr(e); }
  };
  return (
    <Modal title={o.id ? `Edit ${o.name}` : "Add outlet"} onClose={onClose}>
      <div className="col">
        <div className="grid g2"><Field label="Code"><input className="input" value={d.code} onChange={f("code")} placeholder="JB" disabled={!hq} /></Field><Field label="Phone"><input className="input" value={d.phone} onChange={f("phone")} /></Field></div>
        <Field label="Name"><input className="input" value={d.name} onChange={f("name")} disabled={!hq} /></Field>
        {hq && <Field label="Region (for regional reports)"><select className="input" value={d.region || ""} onChange={f("region")}>
          <option value="">Not set</option>{Object.entries(REGIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>}
        <Field label="Address"><textarea className="input" rows={2} value={d.address} onChange={f("address")} /></Field>
        <div className="grid g3"><Field label="Latitude"><input className="input" value={d.latitude ?? ""} onChange={f("latitude")} /></Field><Field label="Longitude"><input className="input" value={d.longitude ?? ""} onChange={f("longitude")} /></Field>
          {hq && <Field label="Clock-in radius (m)"><input className="input" type="number" value={d.geofence_m} onChange={f("geofence_m")} /></Field>}</div>
        {hq && <><Field label="Outlet Wi-Fi public IPs (comma separated)"><input className="input" value={d.network_ips} onChange={f("network_ips")} /></Field>
          <label className="row small b"><Toggle on={d.is_active} onChange={(v) => setD({ ...d, is_active: v })} />Open (inactive outlets take no bookings)</label>
          <label className="row small b"><Toggle on={d.visible_in_app} onChange={(v) => setD({ ...d, visible_in_app: v })} />Shown in the client app</label></>}
        <ErrorText error={err} />
        <button className="btn p" onClick={save} style={{ justifyContent: "center" }}>Save outlet</button>
        <p className="small muted">Changes are recorded in the audit trail.</p>
      </div>
    </Modal>
  );
}
