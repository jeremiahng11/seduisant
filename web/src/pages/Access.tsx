import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, Minus, Plus } from "lucide-react";
import { api, list } from "../api";
import { ROLE_LABEL } from "../auth";
import { Badge, ErrorText, Field, Modal, Page } from "../components/ui";

type Tab = "roles" | "groups" | "clients" | "person" | "who";

/** Access control: what each role can do (the default groups), extra user groups, and checks. */
export default function Access() {
  const [tab, setTab] = useState<Tab>("roles");
  const { data, refetch } = useQuery({ queryKey: ["access"], queryFn: () => api("/access/features") });
  return (
    <Page title="Access control" sub="Each role is a group with its own features. Change a role and everyone in it changes. Extra groups add features for chosen people. Every change is recorded in the audit trail.">
      <div className="tabs" style={{ marginBottom: 12 }}>
        {([["roles", "Roles & features"], ["groups", "Extra groups"], ["clients", "Client visibility"], ["person", "Check a person"], ["who", "Who has a feature"]] as [Tab, string][])
          .map(([k, l]) => <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}
      </div>
      {!data ? <div className="muted">Loading…</div>
        : tab === "roles" ? <Roles data={data} onSaved={refetch} />
        : tab === "groups" ? <Groups data={data} onSaved={refetch} />
        : tab === "clients" ? <ClientVisibility />
        : tab === "person" ? <Person />
        : <Who data={data} />}
    </Page>
  );
}

function Roles({ data, onSaved }: { data: any; onSaved: () => void }) {
  const [draft, setDraft] = useState<Record<string, string[]>>({});
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState("");
  const capsOf = (r: any) => draft[r.role] ?? r.caps;
  const toggle = (r: any, cap: string) => {
    const cur = new Set(capsOf(r));
    cur.has(cap) ? cur.delete(cap) : cur.add(cap);
    setDraft({ ...draft, [r.role]: [...cur] });
  };
  const save = async (r: any, caps = capsOf(r)) => {
    setErr(null); setBusy(r.role);
    try { await api(`/access/roles/${r.role}`, { method: "PUT", body: { caps } }); const d = { ...draft }; delete d[r.role]; setDraft(d); onSaved(); }
    catch (e) { setErr(e); } finally { setBusy(""); }
  };
  const dirty = (r: any) => draft[r.role] && [...draft[r.role]].sort().join() !== [...r.caps].sort().join();
  return (
    <>
      <div className="note small" style={{ marginBottom: 12 }}>
        Tick what each role may do, then <b>Save</b> under that role. A small dot means it differs from the standard setup.
        {!data.is_owner && <> Salary &amp; payroll, and what HQ Admins can do, can only be changed by the Owner.</>}
      </div>
      <ErrorText error={err} />
      <div className="card flush"><table className="t">
        <thead><tr><th style={{ minWidth: 260 }}>Feature</th>{data.roles.map((r: any) => (
          <th key={r.role} style={{ textAlign: "center", minWidth: 92 }}>{ROLE_LABEL[r.role] || r.label}<div className="small muted" style={{ fontWeight: 400 }}>{r.users} people</div></th>))}</tr></thead>
        <tbody>
          {data.areas.map((a: any) => [
            <tr key={a.area}><td colSpan={data.roles.length + 1} className="b" style={{ background: "var(--blush)" }}>{a.area}</td></tr>,
            ...a.features.map((f: any) => (
              <tr key={f.cap}><td className="small">{f.label}</td>
                {data.roles.map((r: any) => {
                  const on = capsOf(r).includes(f.cap);
                  const changed = on !== r.defaults.includes(f.cap);
                  const locked = !r.editable || (f.owner_only && !data.is_owner);
                  return <td key={r.role} style={{ textAlign: "center", position: "relative" }}>
                    <input type="checkbox" checked={on} disabled={locked} onChange={() => toggle(r, f.cap)} aria-label={`${f.label}: ${r.label}`} />
                    {changed && <span title="Changed from the standard setup" style={{ position: "absolute", top: 8, marginLeft: 3, width: 6, height: 6, borderRadius: 3, background: "var(--bronze, #A4452C)", display: "inline-block" }} />}
                  </td>;
                })}</tr>)),
          ])}
          <tr><td />{data.roles.map((r: any) => (
            <td key={r.role} style={{ textAlign: "center" }}>
              {r.editable ? <div className="col" style={{ gap: 4 }}>
                <button className="btn sm p" disabled={!dirty(r) || busy === r.role} onClick={() => save(r)}>Save</button>
                {(r.added.length > 0 || r.removed.length > 0) && <button className="btn sm" onClick={() => save(r, r.defaults)} title="Back to the standard setup">Reset</button>}
              </div> : <span className="small muted">{r.role === "OWNER" ? "Everything" : "Owner only"}</span>}
            </td>))}</tr>
        </tbody></table></div>
    </>
  );
}

function Groups({ data, onSaved }: { data: any; onSaved: () => void }) {
  const [form, setForm] = useState<any>(null);
  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <div className="small muted grow">Use a group to give a few people more than their role, e.g. "Senior beauticians" who can also approve prices, or "Sub admin" for an outlet manager who covers HQ work.</div>
        <button className="btn p" onClick={() => setForm({ name: "", description: "", caps: [], members: [] })}><Plus size={15} />New group</button>
      </div>
      <div className="grid g2">
        {data.groups.map((g: any) => (
          <div key={g.id} className="card col">
            <div className="row"><b className="grow" style={{ fontSize: 16 }}>{g.name}</b><button className="btn sm" onClick={() => setForm(g)}>Edit</button></div>
            {g.description && <div className="small muted">{g.description}</div>}
            <div className="small">{g.caps.length ? g.caps.map((c: any) => <Badge key={c} tone="bronze">{labelOf(data, c)}</Badge>) : <span className="muted">No features yet</span>}</div>
            <div className="small muted">{g.member_names.length} {g.member_names.length === 1 ? "person" : "people"}: {g.member_names.map((m: any) => m.name).join(", ") || "nobody yet"}</div>
          </div>))}
        {!data.groups.length && <div className="card muted small">No extra groups yet. The roles already cover most people.</div>}
      </div>
      {form && <GroupForm data={data} g={form} onClose={(saved) => { setForm(null); if (saved) onSaved(); }} />}
    </>
  );
}

const labelOf = (data: any, cap: string) => {
  for (const a of data.areas) for (const f of a.features) if (f.cap === cap) return f.label;
  return cap;
};

function GroupForm({ data, g, onClose }: { data: any; g: any; onClose: (saved: boolean) => void }) {
  const [d, setD] = useState<any>({ ...g, members: g.members || [] });
  const [q, setQ] = useState("");
  const [err, setErr] = useState<any>(null);
  const { data: users = [] } = useQuery({ queryKey: ["users-all"], queryFn: () => list("/users?limit=500") });
  const staff = users.filter((u: any) => u.role !== "OWNER" && u.is_active);
  const shown = staff.filter((u: any) => !q || `${u.name} ${u.phone} ${u.staff_code || ""}`.toLowerCase().includes(q.toLowerCase()));
  const flip = (k: "caps" | "members", v: any) => setD({ ...d, [k]: d[k].includes(v) ? d[k].filter((x: any) => x !== v) : [...d[k], v] });
  const save = async () => {
    setErr(null);
    const body = { name: d.name, description: d.description, caps: d.caps, members: d.members };
    try { if (g.id) await api(`/access/groups/${g.id}`, { method: "PATCH", body }); else await api("/access/groups", { body }); onClose(true); }
    catch (e) { setErr(e); }
  };
  const remove = async () => {
    if (!confirm(`Delete the group "${g.name}"? Its members keep their own role.`)) return;
    try { await api(`/access/groups/${g.id}`, { method: "DELETE" }); onClose(true); } catch (e) { setErr(e); }
  };
  return (
    <Modal title={g.id ? `Edit ${g.name}` : "New group"} onClose={() => onClose(false)}>
      <div className="col">
        <Field label="Name"><input className="input" value={d.name} onChange={(e) => setD({ ...d, name: e.target.value })} placeholder="e.g. Senior beauticians" /></Field>
        <Field label="What it's for (optional)"><input className="input" value={d.description} onChange={(e) => setD({ ...d, description: e.target.value })} /></Field>
        <b className="small">Features this group adds</b>
        <div className="card flush" style={{ maxHeight: 220, overflowY: "auto", padding: 8 }}>
          {data.areas.map((a: any) => <div key={a.area}><div className="small b" style={{ marginTop: 6 }}>{a.area}</div>
            {a.features.map((f: any) => (
              <label key={f.cap} className="row small" style={{ gap: 6, opacity: f.owner_only && !data.is_owner ? 0.5 : 1 }}>
                <input type="checkbox" checked={d.caps.includes(f.cap)} disabled={f.owner_only && !data.is_owner} onChange={() => flip("caps", f.cap)} />{f.label}
              </label>))}</div>)}
        </div>
        <b className="small">People in this group ({d.members.length})</b>
        <input className="input" placeholder="Search staff" value={q} onChange={(e) => setQ(e.target.value)} />
        <div className="card flush" style={{ maxHeight: 200, overflowY: "auto", padding: 8 }}>
          {shown.map((u: any) => (
            <label key={u.id} className="row small" style={{ gap: 6 }}>
              <input type="checkbox" checked={d.members.includes(u.id)} onChange={() => flip("members", u.id)} />
              <span className="grow">{u.name} <span className="muted">· {ROLE_LABEL[u.role]}{u.staff_code ? ` · ${u.staff_code}` : ""}</span></span>
            </label>))}
        </div>
        <ErrorText error={err} />
        <div className="row"><button className="btn p grow" onClick={save} style={{ justifyContent: "center" }}>Save group</button>
          {g.id && <button className="btn" onClick={remove}>Delete</button>}</div>
      </div>
    </Modal>
  );
}

function Person() {
  const [id, setId] = useState("");
  const [q, setQ] = useState("");
  const { data: users = [] } = useQuery({ queryKey: ["users-all"], queryFn: () => list("/users?limit=500") });
  const { data: info } = useQuery({ queryKey: ["access-user", id], enabled: !!id, queryFn: () => api(`/access/users/${id}`) });
  const shown = users.filter((u: any) => !q || `${u.name} ${u.phone} ${u.staff_code || ""}`.toLowerCase().includes(q.toLowerCase())).slice(0, 50);
  const areas = useMemo(() => {
    const m: Record<string, any[]> = {};
    (info?.features || []).forEach((f: any) => { (m[f.area] = m[f.area] || []).push(f); });
    return Object.entries(m);
  }, [info]);
  return (
    <div className="grid" style={{ gridTemplateColumns: "280px 1fr", gap: 16, alignItems: "start" }}>
      <div className="card col">
        <input className="input" placeholder="Search staff" value={q} onChange={(e) => setQ(e.target.value)} />
        <div className="col" style={{ gap: 2, maxHeight: 480, overflowY: "auto" }}>
          {shown.map((u: any) => <button key={u.id} className={`btn sm ${String(u.id) === id ? "p" : ""}`} style={{ justifyContent: "flex-start" }} onClick={() => setId(String(u.id))}>
            {u.name} <span className="muted small">· {ROLE_LABEL[u.role]}</span></button>)}
        </div>
      </div>
      {!info ? <div className="card muted">Choose someone to see exactly what they can do, and why.</div> : (
        <div className="card flush">
          <div className="card-head"><div><b>{info.name}</b> <span className="small muted">· {info.role_label}{info.outlet && ` · ${info.outlet}`}{info.groups.length ? ` · groups: ${info.groups.join(", ")}` : ""}</span></div>
            {!info.active && <Badge tone="grey">Disabled</Badge>}</div>
          <table className="t"><tbody>
            {areas.map(([area, fs]) => [
              <tr key={area}><td colSpan={3} className="b" style={{ background: "var(--blush)" }}>{area}</td></tr>,
              ...fs.map((f: any) => (
                <tr key={f.cap}><td style={{ width: 28 }}>{f.allowed ? <Check size={16} color="#2E7D4F" /> : <Minus size={16} color="#999" />}</td>
                  <td className="small" style={{ opacity: f.allowed ? 1 : 0.6 }}>{f.label}</td>
                  <td className="small muted">{f.why.join(" · ")}</td></tr>)),
            ])}
          </tbody></table>
        </div>)}
    </div>
  );
}

function Who({ data }: { data: any }) {
  const [cap, setCap] = useState("");
  const { data: res } = useQuery({ queryKey: ["access-who", cap], enabled: !!cap, queryFn: () => api(`/access/who?cap=${cap}`) });
  return (
    <div className="col">
      <Field label="Feature"><select className="input" value={cap} onChange={(e) => setCap(e.target.value)} style={{ maxWidth: 520 }}>
        <option value="">Choose a feature…</option>
        {data.areas.map((a: any) => <optgroup key={a.area} label={a.area}>{a.features.map((f: any) => <option key={f.cap} value={f.cap}>{f.label}</option>)}</optgroup>)}
      </select></Field>
      {res && <div className="card flush"><div className="card-head"><b>{res.people.length} {res.people.length === 1 ? "person has" : "people have"} this</b></div>
        <table className="t"><thead><tr><th>Name</th><th>Role</th><th>Outlet</th></tr></thead>
          <tbody>{res.people.map((p: any) => <tr key={p.id}><td className="b">{p.name}</td><td>{ROLE_LABEL[p.role]}</td><td className="small">{p.outlet || "HQ"}</td></tr>)}</tbody></table></div>}
    </div>
  );
}

const LEVELS: [string, string, string][] = [
  ["OWN", "Own clients only", "Clients they are the consultant of, and clients they have treated"],
  ["OUTLET", "Own outlet's clients", "Every client of their outlet"],
  ["ALL", "All clients", "Every client in every outlet"],
  ["NONE", "Can't view clients", "No client list or records. They can still pick a client on an invoice by exact mobile number or client code"],
];
const LEVEL_LABEL = Object.fromEntries(LEVELS.map(([k, l]) => [k, l]));

/* Which clients staff can see: company default + per-person override. Front desk, managers and HQ follow their role. */
function ClientVisibility() {
  const { data, refetch } = useQuery({ queryKey: ["client-visibility"], queryFn: () => api("/access/client-visibility") });
  const [err, setErr] = useState<any>(null);
  const [q, setQ] = useState("");
  if (!data) return <div className="muted">Loading…</div>;
  const put = async (body: any) => { setErr(null); try { await api("/access/client-visibility", { method: "PUT", body }); refetch(); } catch (e) { setErr(e); } };
  const people = data.people.filter((p: any) => !q || `${p.name} ${p.outlet}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <div className="col" style={{ gap: 14 }}>
      <div className="card">
        <h3>Company default for staff</h3>
        <div className="small muted" style={{ marginBottom: 10 }}>Applies to beauticians and other staff. Front desk and outlet managers always see their outlet's clients; HQ and Accounts see all. To give a client to someone, use Clients → Assign to staff.</div>
        <div className="col" style={{ gap: 8 }}>{LEVELS.map(([k, l, hint]) => (
          <label key={k} className="row" style={{ gap: 10, alignItems: "flex-start" }}>
            <input type="radio" name="cv" checked={data.default === k} onChange={() => { if (confirm(`Set "${l}" for all staff without their own setting?`)) put({ default: k }); }} />
            <div><b>{l}</b><div className="small muted">{hint}</div></div></label>))}</div>
      </div>
      <ErrorText error={err} />
      <div className="card flush">
        <div className="card-head"><h3>Per person</h3><input className="input" style={{ width: 220 }} placeholder="Search name or outlet" value={q} onChange={(e) => setQ(e.target.value)} /></div>
        <table className="t"><thead><tr><th>Person</th><th>Outlet</th><th>Setting</th><th>Sees</th></tr></thead>
          <tbody>{people.map((p: any) => (
            <tr key={p.staff_id}><td><b>{p.name}</b><div className="small muted">{ROLE_LABEL[p.role] || p.role}</div></td><td className="small">{p.outlet || "—"}</td>
              <td>{p.by_role ? <span className="small muted">Set by role</span> : <select className="input" value={p.override} onChange={(e) => put({ staff_id: p.staff_id, access: e.target.value })}>
                <option value="">Company default ({LEVEL_LABEL[data.default]})</option>{LEVELS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>}</td>
              <td><Badge tone={p.effective === "NONE" ? "red" : p.effective === "ALL" ? "amber" : "green"}>{p.by_role ? (p.effective === "ALL" ? "All clients" : "Outlet's clients") : LEVEL_LABEL[p.effective]}</Badge></td></tr>))}
          </tbody></table>
      </div>
    </div>
  );
}
