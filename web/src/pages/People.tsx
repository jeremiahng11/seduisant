import { RecordLeave, ShiftEditor, TeamLeave } from "./Extra";
import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import QRCode from "qrcode";
import { ChevronLeft, ChevronRight, Download, MonitorSmartphone, Upload } from "lucide-react";
import { CURRENCY, api, download, fmtDateTime, fmtMins, fmtTime, isoDate, list, LOC, publicApi } from "../api";
import { useAuth } from "../auth";
import { SelectOutlet } from "../components/Layout";
import { Avatar, Badge, ErrorText, Field, matches, Modal, Page, SearchBox } from "../components/ui";

/* ---------------- Duty roster: day / week / month ---------------- */
const KINDS: Record<string, [string, string]> = { WORK: ["Work", "green"], OFF: ["Off", "grey"], LEAVE: ["Leave", "amber"], STAND_IN: ["Stand-in", "plum"] };

function monday(d: Date) { const x = new Date(d); x.setHours(0, 0, 0, 0); x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); return x; }
const addDays = (d: Date, n: number) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
async function listAll(path: string) {
  const out: any[] = [];
  for (let offset = 0; ; offset += 500) {
    const r: any = await api(`${path}&limit=500&offset=${offset}`);
    const rows = r?.results ?? r ?? [];
    out.push(...rows);
    if (!r?.next || !rows.length) return out;
  }
}
const hhmm = (t?: string) => (t ? t.slice(0, 5) : "");

/* Who is on leave / MC in the period shown: names, type and dates only. */
function WhoIsAway({ outlet, from, to }: { outlet: string; from: string; to: string }) {
  const { data = [] } = useQuery({ queryKey: ["team-leave", outlet, from, to],
    queryFn: () => api(`/team-leave?from=${from}&to=${to}${outlet ? `&outlet=${outlet}` : ""}`).catch(() => []) });
  return (
    <div className="card flush" style={{ marginTop: 16 }}>
      <div className="card-head"><b>On leave / MC</b><span className="small muted">{data.length ? `${data.length} in this period` : "Nobody in this period"}</span></div>
      {data.length > 0 && <table className="t"><thead><tr><th>Staff</th><th>Type</th><th>From</th><th>To</th></tr></thead>
        <tbody>{data.map((r: any) => (
          <tr key={r.id}><td><b>{r.name}</b>{r.outlet && <span className="small muted"> · {r.outlet}</span>}</td>
            <td><Badge tone={r.code === "MC" ? "plum" : "bronze"}>{r.type}{r.half ? ` (${r.half})` : r.half_day ? " (½ day)" : ""}</Badge></td>
            <td className="small">{r.starts}</td><td className="small">{r.ends}</td></tr>))}</tbody></table>}
    </div>
  );
}

export function Roster() {
  const { me, can } = useAuth();
  const qc = useQueryClient();
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  const [outletPick, setOutlet] = useState<string>("");
  const outlet = outletPick || String(me?.outlet || outlets[0]?.id || "");
  const [view, setView] = useState<"day" | "week" | "month">("week");
  const [anchor, setAnchor] = useState(() => { const d = new Date(); d.setHours(0, 0, 0, 0); return d; });
  const range = (() => {
    if (view === "day") return [anchor, anchor];
    if (view === "week") { const m = monday(anchor); return [m, addDays(m, 6)]; }
    const f = new Date(anchor.getFullYear(), anchor.getMonth(), 1);
    return [f, new Date(anchor.getFullYear(), anchor.getMonth() + 1, 0)];
  })();
  const days = Array.from({ length: Math.round((range[1].getTime() - range[0].getTime()) / 86400000) + 1 }, (_, i) => addDays(range[0], i));
  const { data: staff = [] } = useQuery({ queryKey: ["staff", outlet], enabled: !!outlet, queryFn: () => listAll(`/staff?outlet=${outlet}`) });
  const { data: shifts = [], isLoading } = useQuery({
    queryKey: ["shifts", outlet, isoDate(range[0]), isoDate(range[1])], enabled: !!outlet,
    queryFn: () => listAll(`/shifts?at=${outlet}&date__gte=${isoDate(range[0])}&date__lte=${isoDate(range[1])}`),
  });
  // staff from other outlets rostered here (stand-ins) also appear
  const [find, setFind] = useState("");
  const everyone = [...staff];
  shifts.forEach((sh: any) => { if (String(sh.outlet) === String(outlet) && !everyone.find((p) => p.id === sh.staff)) everyone.push({ id: sh.staff, name: sh.staff_name, visiting: true }); });
  const people = everyone.filter((p: any) => matches({ n: p.name, c: p.staff_code, pos: p.position }, find));
  const [err, setErr] = useState<any>(null);
  const [cell, setCell] = useState<any>(null);
  const [upload, setUpload] = useState(false);
  const [hoursOpen, setHoursOpen] = useState(false);
  const step = (n: number) => setAnchor(view === "day" ? addDays(anchor, n) : view === "week" ? addDays(anchor, 7 * n)
    : new Date(anchor.getFullYear(), anchor.getMonth() + n, 1));
  const copyLast = async () => {
    const m = monday(anchor);
    setErr(null);
    try {
      const r: any = await api("/shifts/copy-week", { body: { outlet: Number(outlet), from: isoDate(addDays(m, -7)), to: isoDate(m) } });
      qc.invalidateQueries({ queryKey: ["shifts"] });
      alert(`${r.created} shift${r.created === 1 ? "" : "s"} copied from last week. Days already filled and leave were kept.`);
    } catch (e) { setErr(e); }
  };
  const repeatWeek = async () => {
    const m = monday(anchor);
    if (!confirm("Repeat this week every week?\n\nEach person's shifts this week (Mon–Sun) become her usual week. The roster is then kept filled 4 weeks ahead automatically, every night. Days you change by hand (OFF, leave, a different shift) stay as you set them. To stop a day repeating, set it OFF.")) return;
    setErr(null);
    try {
      const r: any = await api("/shifts/repeat-week", { body: { outlet: Number(outlet), from: isoDate(m) } });
      qc.invalidateQueries({ queryKey: ["shifts"] }); qc.invalidateQueries({ queryKey: ["work-hours"] });
      alert(`Done: ${r.staff} staff now repeat this week${r.weeks ? `, filled ${r.weeks} weeks ahead and kept up to date every night` : ""}.`);
    } catch (e) { setErr(e); }
  };
  const tmpl = () => download(`/shifts/template?outlet=${outlet}&from=${isoDate(range[0])}&to=${isoDate(range[1])}`,
    `Roster_${outlets.find((o: any) => String(o.id) === outlet)?.code || outlet}_${isoDate(range[0])}.csv`).catch(setErr);
  const title = view === "day" ? range[0].toLocaleDateString(LOC, { weekday: "long", day: "numeric", month: "long", year: "numeric" })
    : view === "week" ? `${range[0].toLocaleDateString(LOC, { day: "numeric", month: "short" })} – ${range[1].toLocaleDateString(LOC, { day: "numeric", month: "short", year: "numeric" })}`
    : range[0].toLocaleDateString(LOC, { month: "long", year: "numeric" });
  // her shift here that day; otherwise where she works that day (another outlet), shown greyed
  const shiftOf = (p: any, d: Date) => shifts.find((x: any) => x.staff === p.id && x.date === isoDate(d) && String(x.outlet) === String(outlet))
    || shifts.find((x: any) => x.staff === p.id && x.date === isoDate(d));
  const label = (sh: any, short = false) => {
    if (!sh) return "—";
    if (sh.kind === "LEAVE") {
      const code = sh.leave_code || "Leave";
      return short ? `${code}${sh.half ? " " + sh.half : ""}` : `${sh.leave_type || "Leave"}${sh.half ? ` (${sh.half})` : ""}${sh.leave_status === "PENDING" ? " · pending" : ""}`;
    }
    if (sh.kind === "OFF") return short ? KINDS[sh.kind][0][0] : KINDS[sh.kind][0];
    const t = `${hhmm(sh.start)}–${hhmm(sh.end)}`;
    return short ? `${hhmm(sh.start).replace(":00", "")}–${hhmm(sh.end).replace(":00", "")}` : `${sh.kind === "STAND_IN" ? "Stand-in " : ""}${t}`;
  };
  const isToday = (d: Date) => isoDate(d) === isoDate(new Date());
  const canEdit = can("staff.manage", "staff.outlet");
  const open = (c: any) => { if (canEdit) setCell(c); };
  return (
    <Page title="Duty roster" sub={canEdit ? "Click any day to set working hours, a stand-in or a day off. Approved leave fills in automatically."
      : "Who is working when at your outlet, and who is on leave or MC. Your manager plans the roster."}
      actions={<>
        {can("staff.manage", "staff.outlet") && <><button className="btn" onClick={tmpl}><Download size={15} />Download template</button>
          <button className="btn" onClick={() => setUpload(true)}><Upload size={15} />Upload roster</button>
          <button className="btn" onClick={() => setHoursOpen(true)}>Working hours</button></>}
        {canEdit && view === "week" && <button className="btn" onClick={copyLast}>Copy last week</button>}
        {canEdit && view === "week" && <button className="btn" onClick={repeatWeek}>Repeat this week every week</button>}
        <SelectOutlet value={outlet} onChange={setOutlet} /></>}>
      <ErrorText error={err} />
      <div className="card flush">
        <div className="card-head" style={{ flexWrap: "wrap", gap: 8 }}>
          <div className="row">
            <button className="btn sm" onClick={() => step(-1)} aria-label="Previous"><ChevronLeft size={15} /></button>
            <b style={{ minWidth: 200, textAlign: "center" }}>{title}</b>
            <button className="btn sm" onClick={() => step(1)} aria-label="Next"><ChevronRight size={15} /></button>
            <button className="btn sm" onClick={() => { const d = new Date(); d.setHours(0, 0, 0, 0); setAnchor(d); }}>Today</button>
          </div>
          <SearchBox value={find} onChange={setFind} placeholder="Find staff" width={170} />
          <div className="tabs">{(["day", "week", "month"] as const).map((v) => <button key={v} className={view === v ? "on" : ""} onClick={() => setView(v)}>{v[0].toUpperCase() + v.slice(1)}</button>)}</div>
        </div>
        {!people.length && !isLoading && <div className="empty" style={{ padding: 24 }}>No staff at this outlet yet. Add them in Users &amp; roles or with the staff template on Import Data.</div>}
        {view === "day" ? (
          <table className="t"><tbody>{people.map((p: any) => {
            const sh = shiftOf(p, range[0]);
            const startH = sh?.start ? Number(sh.start.slice(0, 2)) + Number(sh.start.slice(3, 5)) / 60 : 0;
            const endH = sh?.end ? Number(sh.end.slice(0, 2)) + Number(sh.end.slice(3, 5)) / 60 : 0;
            return <tr key={p.id} style={{ cursor: "pointer" }} onClick={() => open({ staff: p, date: isoDate(range[0]), shift: sh })}>
              <td style={{ width: 220 }}><div className="row"><Avatar name={p.name} size={26} /><b>{p.name}</b>{p.visiting && <span className="small muted">visiting</span>}</div></td>
              <td style={{ width: 160 }}><Badge tone={sh ? KINDS[sh.kind][1] : "grey"}>{label(sh)}</Badge></td>
              <td><div style={{ position: "relative", height: 14, background: "var(--line, #eee)", borderRadius: 7 }}>
                {sh?.start && <div style={{ position: "absolute", left: `${((startH - 8) / 14) * 100}%`, width: `${((endH - startH) / 14) * 100}%`, top: 0, bottom: 0, borderRadius: 7, background: sh.kind === "STAND_IN" ? "#8E6C8A" : "#8D571F" }} />}
              </div><div className="row small muted" style={{ justifyContent: "space-between" }}><span>8am</span><span>3pm</span><span>10pm</span></div></td></tr>;
          })}</tbody></table>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table className="t" style={{ minWidth: view === "month" ? 1200 : undefined }}>
              <thead><tr><th style={{ position: "sticky", left: 0, background: "#fff", zIndex: 1 }}>Staff</th>{days.map((d) => (
                <th key={d.toISOString()} style={{ textAlign: "center", padding: view === "month" ? "6px 2px" : undefined, background: isToday(d) ? "#F6EDE8" : undefined }}>
                  {view === "month" ? <><div className="small muted">{d.toLocaleDateString(LOC, { weekday: "narrow" })}</div>{d.getDate()}</> : d.toLocaleDateString(LOC, { weekday: "short", day: "numeric" })}</th>))}</tr></thead>
              <tbody>{people.map((p: any) => (
                <tr key={p.id}><td style={{ position: "sticky", left: 0, background: "#fff", zIndex: 1, whiteSpace: "nowrap" }}><div className="row"><Avatar name={p.name} size={26} /><b>{p.name}</b></div></td>
                  {days.map((d) => {
                    const sh = shiftOf(p, d);
                    const away = sh && String(sh.outlet) !== String(outlet) && sh.kind !== "LEAVE" && sh.kind !== "OFF";
                    if (away) return <td key={d.toISOString()} style={{ textAlign: "center", padding: view === "month" ? 2 : 6 }}>
                      <span className="badge s-grey" title={`Working at ${sh.outlet_name} that day`} style={{ fontSize: view === "month" ? 10 : 11, whiteSpace: "nowrap" }}>@ {view === "month" ? (sh.outlet_name || "").split(" ").pop() : sh.outlet_name}</span></td>;
                    const tone = sh ? (sh.kind === "LEAVE" ? (sh.leave_status === "PENDING" ? "amber" : sh.leave_code === "MC" ? "plum" : "red") : KINDS[sh.kind][1]) : "grey";
                    return <td key={d.toISOString()} style={{ textAlign: "center", padding: view === "month" ? 2 : 6, background: isToday(d) ? "#FBF6F2" : undefined }}>
                      <button className={`badge s-${tone}`} title={sh ? label(sh) : "Not rostered"} style={{ border: "none", cursor: "pointer", padding: view === "month" ? "5px 3px" : "7px 10px", fontSize: view === "month" ? 11 : undefined, whiteSpace: "nowrap" }}
                        onClick={() => open({ staff: p, date: isoDate(d), shift: sh })}>{label(sh, view === "month")}</button></td>;
                  })}</tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </div>
      <div className="row small muted" style={{ gap: 14, marginTop: 8 }}>{Object.entries(KINDS).map(([k, [l, t]]) => <span key={k} className="row" style={{ gap: 4 }}><span className={`badge s-${t}`}>{l}</span></span>)}<span>Every change is recorded in the audit trail.</span></div>
      {cell && <ShiftEditor cell={cell} outlet={outlet} onClose={() => setCell(null)} />}
      <WhoIsAway outlet={outlet} from={isoDate(range[0])} to={isoDate(range[1])} />
      {upload && <RosterUpload outlet={outlet} onClose={() => setUpload(false)} />}
      {hoursOpen && <WorkHours outlet={outlet} outletCode={outlets.find((o: any) => String(o.id) === outlet)?.code || outlet}
        from={isoDate(range[0])} to={isoDate(range[1])} onClose={() => setHoursOpen(false)} />}
    </Page>
  );
}

const WD = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const WD_LABEL = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** Each staff member's usual clock-in / clock-out times (Mon–Sun): edit here or by template, then fill the roster. */
function WorkHours({ outlet, outletCode, from, to, onClose }: { outlet: string; outletCode: string; from: string; to: string; onClose: () => void }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["work-hours", outlet], queryFn: () => api(`/shifts/work-hours?outlet=${outlet}`) });
  const [edit, setEdit] = useState<Record<number, Record<string, string>>>({});
  const [err, setErr] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [rep, setRep] = useState<any>(null);
  const val = (p: any, d: string) => edit[p.id]?.[d] ?? p.hours?.[d] ?? "";
  const set = (p: any, d: string, v: string) => setEdit({ ...edit, [p.id]: { ...(edit[p.id] || p.hours || {}), [d]: v } });
  const copyMon = (p: any) => { const m = val(p, "mon"); setEdit({ ...edit, [p.id]: Object.fromEntries(WD.map((d) => [d, d === "sun" ? (val(p, "sun") || "OFF") : m])) }); };
  const dirty = Object.keys(edit).length;
  const save = async () => {
    setBusy(true); setErr(null); setMsg("");
    try {
      await api("/shifts/work-hours", { method: "PUT", body: { outlet: Number(outlet), staff: Object.entries(edit).map(([id, hours]) => ({ id: Number(id), hours })) } });
      setEdit({}); setMsg("Working hours saved."); qc.invalidateQueries({ queryKey: ["work-hours"] });
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const fill = async () => {
    setBusy(true); setErr(null); setMsg("");
    try {
      const r: any = await api("/shifts/fill-from-hours", { body: { outlet: Number(outlet), from, to } });
      qc.invalidateQueries({ queryKey: ["shifts"] });
      setMsg(`${r.created} day${r.created === 1 ? "" : "s"} added to the roster (${from} to ${to}). ${r.kept ? `${r.kept} day${r.kept === 1 ? "" : "s"} already planned were kept. ` : ""}${r.no_hours.length ? `No working hours set for: ${r.no_hours.join(", ")}.` : ""}`);
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const send = async (dry: boolean) => {
    if (!file) return;
    setBusy(true); setErr(null);
    const form = new FormData(); form.append("file", file); form.append("outlet", outlet); form.append("dry_run", dry ? "1" : "0");
    try { const r = await api("/shifts/work-hours-upload", { form }); setRep(r); if (!dry) { qc.invalidateQueries({ queryKey: ["work-hours"] }); setFile(null); } }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Modal title="Working hours" onClose={onClose} wide>
      <div className="col">
        <p className="small muted">Each person's usual clock-in and clock-out time for each day, e.g. <code>10:00-19:00</code>, <code>OFF</code> for her usual day off, or empty if it varies. Saved hours <b>repeat automatically</b>: the roster is kept filled 4 weeks ahead, every night, where nothing is planned yet. Days changed by hand (OFF, leave, another shift) are kept; to stop a day repeating, set it OFF. <b>Fill roster</b> does it now for the days you're viewing. Clock-in and lateness follow the roster.</p>
        {!data ? <div className="small muted">Loading…</div> : !data.staff.length ? <div className="note small">No staff at this outlet.</div> :
        <div style={{ maxHeight: 420, overflow: "auto" }}><table className="t small"><thead><tr><th>Staff</th>{WD_LABEL.map((d) => <th key={d}>{d}</th>)}<th /></tr></thead><tbody>
          {data.staff.map((p: any) => <tr key={p.id}>
            <td style={{ minWidth: 170 }}><b>{p.name}</b><div className="muted">{[p.code, p.position, !p.main_outlet && "also works here"].filter(Boolean).join(" · ")}</div></td>
            {WD.map((d) => <td key={d}><input className="input" style={{ width: 92, padding: "6px 6px", fontSize: 12 }} placeholder="—" value={val(p, d)} onChange={(e) => set(p, d, e.target.value)} /></td>)}
            <td><button className="btn sm ghost" title="Use Monday's hours Mon–Sat" onClick={() => copyMon(p)}>Copy Mon</button></td>
          </tr>)}
        </tbody></table></div>}
        <ErrorText error={err} />
        {msg && <div className="note small">{msg}</div>}
        <div className="row wrap" style={{ gap: 8 }}>
          <button className="btn p" disabled={busy || !dirty} onClick={save}>Save{dirty ? ` (${dirty})` : ""}</button>
          <button className="btn" disabled={busy || !!dirty} onClick={fill} title={dirty ? "Save first" : ""}>Fill roster {from} to {to}</button>
          <button className="btn" onClick={() => download(`/shifts/work-hours-template?outlet=${outlet}`, `Working_hours_${outletCode}.csv`).catch(setErr)}><Download size={15} />Download template</button>
        </div>
        <div className="card" style={{ padding: 10 }}>
          <b className="small">Upload working hours</b>
          <div className="small muted">Fill in the template in Excel (save as CSV), then check and apply it.</div>
          <div className="row" style={{ gap: 8, marginTop: 6 }}>
            <input type="file" accept=".csv" onChange={(e) => { setFile(e.target.files?.[0] || null); setRep(null); }} />
            <button className="btn" disabled={!file || busy} onClick={() => send(true)}>Check file</button></div>
          {rep && <div style={{ marginTop: 8 }}>
            <div className="small"><b>{rep.dry_run ? "Preview, nothing saved yet" : "Working hours updated"}</b> · {rep.changed} to change, {rep.unchanged} unchanged</div>
            {rep.problems.length > 0 && <ul className="small" style={{ color: "#A4452C" }}>{rep.problems.map((p: string, i: number) => <li key={i}>{p}</li>)}</ul>}
            {rep.dry_run && <button className="btn p sm" disabled={busy || !rep.changed} onClick={() => send(false)}>Apply {rep.changed}</button>}
          </div>}
        </div>
      </div>
    </Modal>
  );
}

function RosterUpload({ outlet, onClose }: { outlet: string; onClose: () => void }) {
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [rep, setRep] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const send = async (dry: boolean) => {
    if (!file) return;
    setBusy(true); setErr(null);
    const form = new FormData(); form.append("file", file); form.append("outlet", outlet); form.append("dry_run", dry ? "1" : "0");
    try { const r = await api("/shifts/upload", { form }); setRep(r); if (!dry) qc.invalidateQueries({ queryKey: ["shifts"] }); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <Modal title="Upload roster" onClose={onClose}>
      <div className="col">
        <p className="small muted">Use <b>Download template</b> for the week or month you're planning, fill it in (Excel is fine, save as CSV), then upload it here. Each cell: <code>10:00-19:00</code>, <code>SI 10:00-19:00</code> for a stand-in, <code>OFF</code>, <code>CLEAR</code> to remove, or empty to leave as it is.</p>
        <input type="file" accept=".csv" onChange={(e) => { setFile(e.target.files?.[0] || null); setRep(null); }} />
        <button className="btn" disabled={!file || busy} onClick={() => send(true)}>{busy ? "Checking…" : "Check file"}</button>
        <ErrorText error={err} />
        {rep && <div className="card">
          <b>{rep.dry_run ? "Preview, nothing saved yet" : "Roster updated"}</b>
          <div className="row" style={{ gap: 18, margin: "8px 0" }}>{["created", "changed", "removed", "unchanged"].map((k) => <div key={k}><div className="small muted">{k}</div><b>{rep[k]}</b></div>)}</div>
          {rep.problems.length > 0 && <ul className="small" style={{ color: "#A4452C" }}>{rep.problems.map((p: string, i: number) => <li key={i}>{p}</li>)}</ul>}
          {rep.notes.map((n: string, i: number) => <div key={i} className="note small">{n}</div>)}
          {rep.dry_run ? <button className="btn p" disabled={busy || !(rep.created + rep.changed + rep.removed)} onClick={() => send(false)}>Apply roster</button>
            : <button className="btn" onClick={onClose}>Done</button>}
        </div>}
      </div>
    </Modal>
  );
}

/* ---------------- Attendance ---------------- */
export function Attendance() {
  const qc = useQueryClient();
  const today = isoDate(new Date());
  const { data: events = [] } = useQuery({ queryKey: ["clock", today], queryFn: () => list(`/attendance?at__date=${today}&limit=500`), refetchInterval: 20000 });
  const { data: corr = [] } = useQuery({ queryKey: ["corr"], queryFn: () => list("/attendance-corrections?limit=50") });
  const { data: devices = [] } = useQuery({ queryKey: ["devices"], queryFn: () => list("/devices?waiting=1&limit=200"), refetchInterval: 20000 });
  const blocked = events.filter((e: any) => e.result === "BLOCKED");
  const [find, setFind] = useState("");
  const decide = async (id: number, approve: boolean) => { await api(`/attendance-corrections/${id}/decide`, { body: { approve } }); qc.invalidateQueries({ queryKey: ["corr"] }); };
  const [devMsg, setDevMsg] = useState<any>(null);
  const approveDev = async (d: any) => {
    setDevMsg(null);
    try { await api(`/devices/${d.id}/approve`, { body: {} }); setDevMsg({ ok: true, text: `Approved — ${d.user_name} can clock in from this phone now.` }); qc.invalidateQueries({ queryKey: ["devices"] }); }
    catch (e: any) { setDevMsg({ ok: false, text: e?.message || "Couldn't approve the phone" }); }
  };
  return (
    <Page title="Attendance" sub="Staff clock in by scanning the front-desk QR in the staff app, or by showing their code to the manager. The live QR, their registered phone, and (when set for the outlet) its location and Wi-Fi are checked."
      actions={<a className="btn" href="/kiosk" target="_blank"><MonitorSmartphone size={15} />Open front-desk QR kiosk</a>}>
      <AttendanceDay />
      <div className="grid g2">
        <div className="card flush"><div className="card-head"><h3>Clock events today</h3><SearchBox value={find} onChange={setFind} placeholder="Search staff" width={180} /></div>
          <table className="t"><tbody>{events.filter((e: any) => matches({ n: e.staff_name, k: e.kind, r: e.result }, find)).map((e: any) => (
            <tr key={e.id}><td><b>{e.staff_name}</b></td><td>{e.kind}</td><td>{fmtTime(e.at)}</td>
              <td><Badge tone={e.result === "BLOCKED" ? "red" : e.result === "CORRECTED" ? "amber" : "green"}>{e.result.toLowerCase()}</Badge></td>
              <td className="small muted">{Object.entries(e.checks || {}).filter(([, v]: any) => v && v.ok === false).map(([k]) => k).join(", ")}</td></tr>
          ))}{!events.length && <tr><td className="empty">No clock events yet today</td></tr>}</tbody></table></div>
        <div className="col">
          <div className="card"><h3>Blocked attempts today: {blocked.length}</h3>
            {blocked.slice(0, 6).map((e: any) => <div key={e.id} className="small" style={{ marginTop: 6 }}><b>{e.staff_name}</b> {fmtTime(e.at)} — {Object.values(e.checks).filter((v: any) => !v.ok).map((v: any) => v.detail).join("; ")}</div>)}</div>
          <div className="card flush"><div className="card-head"><h3>Correction requests</h3></div>
            <table className="t"><tbody>{corr.filter((c: any) => c.status === "PENDING").map((c: any) => (
              <tr key={c.id}><td><b>{c.staff_name}</b><div className="small">{c.kind} at {fmtDateTime(c.at)}</div><div className="small muted">{c.reason}</div></td>
                <td className="num"><div className="row"><button className="btn sm" onClick={() => decide(c.id, false)}>Reject</button><button className="btn sm p" onClick={() => decide(c.id, true)}>Approve</button></div></td></tr>
            ))}</tbody></table></div>
          <div className="card flush"><div className="card-head"><h3>Phones waiting for approval</h3></div>
            <div className="small muted" style={{ padding: "0 16px 8px" }}>Each staff member clocks in from one registered phone, so nobody can clock in for a friend. Her first phone is registered automatically the first time she clocks in; a different phone (new or borrowed) waits here. Approve it only if it's really her new phone — her old phone stops working.</div>
            {devMsg && <div className={devMsg.ok ? "note small" : "error small"} style={{ margin: "0 16px 8px" }}>{devMsg.text}</div>}
            <table className="t"><tbody>{devices.filter((d: any) => !d.approved && !d.approved_by).map((d: any) => (
              <tr key={d.id}><td><b>{d.user_name}</b><div className="small muted">{d.label} · {fmtDateTime(d.created_at)}</div></td><td className="num"><button type="button" className="btn sm" style={{ marginRight: 6 }} onClick={async () => { try { await api(`/devices/${d.id}/reject`, { body: {} }); setDevMsg({ ok: true, text: "Request removed." }); qc.invalidateQueries({ queryKey: ["devices"] }); } catch (e: any) { setDevMsg({ ok: false, text: e?.message || "Couldn't remove it" }); } }}>Reject</button>
                <button type="button" className="btn sm p" onClick={() => approveDev(d)}>Approve (replaces old phone)</button></td></tr>
            ))}</tbody></table></div>
        </div>
      </div>
    </Page>
  );
}

/* Each staff member's day: in / out against her shift, late and leaving early, leave / MC, and the manager's remark. */
function AttendanceDay() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const all = can("attendance.all");
  const [day, setDay] = useState(isoDate(new Date()));
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets"), enabled: all });
  const [outlet, setOutlet] = useState("");
  const { data } = useQuery({ queryKey: ["att-day", day, outlet], refetchInterval: 30000,
    queryFn: () => api(`/attendance/day?date=${day}${outlet ? `&outlet=${outlet}` : ""}`) });
  const [find, setFind] = useState("");
  const [note, setNote] = useState<any>(null);
  const [rules, setRules] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const saveNote = async () => {
    setErr(null);
    try { await api("/attendance/remark", { body: { staff: note.staff, date: day, remark: note.text, excuse_late: note.excuse_late, excuse_early: note.excuse_early } });
      setNote(null); qc.invalidateQueries({ queryKey: ["att-day"] }); } catch (e) { setErr(e); }
  };
  const saveRules = async () => {
    setErr(null);
    const { penalty, ...base } = rules;
    const body: any = can("hr.manage", "attendance.all") ? base : {};
    if (can("payroll.manage") && penalty) Object.assign(body, { penalty_mode: penalty.mode, count_early: penalty.count_early, hours_per_day: penalty.hours_per_day,
      fixed_amount: penalty.fixed_amount, allowance_amount: penalty.allowance_amount, allowance_max_lates: penalty.allowance_max_lates });
    try { await api("/hr/attendance-rules", { method: "PUT", body }); setRules(null); qc.invalidateQueries({ queryKey: ["att-day"] }); } catch (e) { setErr(e); }
  };
  const r = data?.rules;
  const rows = (data?.rows || []).filter((x: any) => matches({ n: x.name }, find));
  const issues = rows.filter((x: any) => (x.late_min && !x.late_excused) || (x.early_min && !x.early_excused)).length;
  return (
    <div className="card flush" style={{ marginBottom: 16 }}>
      <div className="card-head" style={{ flexWrap: "wrap", gap: 8 }}>
        <h3>Day record{issues ? <span className="badge s-red" style={{ marginLeft: 8 }}>{issues} late / left early</span> : null}</h3>
        <input type="date" className="input" style={{ width: 160 }} value={day} max={isoDate(new Date())} onChange={(e) => setDay(e.target.value)} />
        {all && <select className="input" style={{ width: 200 }} value={outlet} onChange={(e) => setOutlet(e.target.value)}>
          <option value="">All outlets</option>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>}
        <SearchBox value={find} onChange={setFind} placeholder="Search staff" width={180} />
      </div>
      {r && <div className="small muted" style={{ padding: "0 16px 8px" }}>
        Late = clocking in more than <b>{r.late_grace} min</b> after the shift starts · Leaving early = clocking out more than <b>{r.early_grace} min</b> before it ends ·
        no shift that day: {r.default_start}–{r.default_end}. Approved leave / MC, or a remark marked excused, clears it.
        {r.penalty && <> Payroll: <b>{r.penalty.modes[r.penalty.mode]}</b>.</>}
        {can("hr.manage", "attendance.all", "payroll.manage") && <> <a href="#" onClick={(e) => { e.preventDefault(); setRules({ ...r, penalty: r.penalty && { ...r.penalty } }); }}>Change</a></>}</div>}
      <ErrorText error={err} />
      <table className="t"><thead><tr><th>Staff</th><th>Shift</th><th>In</th><th>Out</th><th>All clocks</th><th className="num">Hours</th><th>Status</th><th>Remark</th><th /></tr></thead>
        <tbody>{rows.map((x: any) => (
          <tr key={x.staff}><td className="b">{x.name}<div className="small muted">{x.outlet}</div></td>
            <td className="small">{x.leave || (x.rostered ? x.planned : x.worked_off ? <span className="muted">Day off</span> : <span className="muted">{x.planned} (no shift)</span>)}</td>
            <td>{x.first_in || "—"}</td><td>{x.last_out || (x.clocked_in_now ? <span className="small muted">still in</span> : "—")}</td>
            <td className="small">{x.clocks.length ? <div className="row wrap" style={{ gap: 4 }}>{x.clocks.map((c: any, i: number) => <span key={i} className={`badge ${c.kind === "OUT" ? "s-grey" : c.kind === "IN" ? "s-green" : "s-amber"}`}>{c.at} {c.label}</span>)}</div> : ""}
              {x.clocks.length > 2 && <div className="muted" style={{ marginTop: 2 }}>{x.clocks.length} clocks — hours count only the time clocked in</div>}</td>
            <td className="num">{x.hours ?? ""}</td>
            <td className="small">
              {x.late_min > 0 && <div><Badge tone={x.late_excused ? "grey" : "red"}>Late {fmtMins(x.late_min)}{x.late_excused ? " · excused" : ""}</Badge></div>}
              {x.early_min > 0 && <div style={{ marginTop: 2 }}><Badge tone={x.early_excused ? "grey" : "red"}>Left {fmtMins(x.early_min)} early{x.early_excused ? " · excused" : ""}</Badge></div>}
              {x.worked_off && <div style={{ marginBottom: 2 }}><Badge tone="amber">Worked on day off</Badge></div>}
              {!x.late_min && !x.early_min && !x.worked_off && (x.first_in ? <Badge tone="green">On time</Badge> : x.leave ? <Badge tone="blue">{x.leave}</Badge>
                : x.rostered ? (day < isoDate(new Date()) ? <Badge tone={x.remark ? "grey" : "red"}>Absent{x.remark ? " · noted" : " · no leave"}</Badge> : <span className="muted">Not clocked in yet</span>)
                : <span className="muted">No shift</span>)}</td>
            <td className="small">{x.remark ? <>{x.remark.text}<div className="muted">— {x.remark.by}</div></> : ""}</td>
            <td><button className="btn sm" onClick={() => setNote({ staff: x.staff, name: x.name, text: x.remark?.text || "", excuse_late: x.remark?.excuse_late ?? x.late_min > 0, excuse_early: x.remark?.excuse_early ?? x.early_min > 0, late: x.late_min, early: x.early_min })}>{x.remark ? "Edit remark" : "Remark"}</button></td></tr>))}
          {!rows.length && <tr><td className="empty" colSpan={9}>No staff</td></tr>}</tbody></table>
      {note && <Modal title={`Remark · ${note.name} · ${day}`} onClose={() => setNote(null)}>
        <div className="col">
          <Field label="Remark"><input className="input" value={note.text} onChange={(e) => setNote({ ...note, text: e.target.value })} placeholder="e.g. Traffic jam, informed manager at 9:50" autoFocus /></Field>
          <label className="row small"><input type="checkbox" checked={note.excuse_late} onChange={(e) => setNote({ ...note, excuse_late: e.target.checked })} /> Excuse coming in late{note.late ? ` (${fmtMins(note.late)})` : ""}</label>
          <label className="row small"><input type="checkbox" checked={note.excuse_early} onChange={(e) => setNote({ ...note, excuse_early: e.target.checked })} /> Excuse leaving early{note.early ? ` (${fmtMins(note.early)})` : ""}</label>
          <ErrorText error={err} />
          <button className="btn p" disabled={!note.text.trim()} onClick={saveNote}>Save remark</button>
          <p className="small muted">Kept in the audit trail. Not excused = counted as late / leaving early without leave.</p>
        </div></Modal>}
      {rules && <Modal title="Late and leaving early" onClose={() => setRules(null)}>
        <div className="col">
          <div className="grid g2">
            <Field label="Late after (minutes past shift start)"><input className="input" type="number" min={0} value={rules.late_grace} onChange={(e) => setRules({ ...rules, late_grace: e.target.value })} /></Field>
            <Field label="Early if before (minutes before shift end)"><input className="input" type="number" min={0} value={rules.early_grace} onChange={(e) => setRules({ ...rules, early_grace: e.target.value })} /></Field>
            <Field label="No shift: work starts"><input className="input" type="time" value={rules.default_start} onChange={(e) => setRules({ ...rules, default_start: e.target.value })} /></Field>
            <Field label="No shift: work ends"><input className="input" type="time" value={rules.default_end} onChange={(e) => setRules({ ...rules, default_end: e.target.value })} /></Field>
          </div>
          <label className="row small"><input type="checkbox" checked={!!rules.selfie_required} onChange={(e) => setRules({ ...rules, selfie_required: e.target.checked })} /> Staff must take a selfie when they scan the front-desk QR</label>
          <span className="small muted">E.g. shift 10:00–19:00, late after 5 min: clocking in at 10:06 is late; leaving at 18:59 with 0 min is early.</span>
          {rules.penalty && <PenaltyRules p={rules.penalty} edit={can("payroll.manage")} onChange={(penalty) => setRules({ ...rules, penalty })} />}
          <ErrorText error={err} />
          <button className="btn p" onClick={saveRules}>Save</button>
        </div></Modal>}
    </div>
  );
}

/** Full-screen front-desk tablet page showing the rotating clock-in QR. */
/* The big clock + rotating QR, shared by the signed-in kiosk page and the public clock-in display. */
function KioskFace({ load, title, side, footer }: { load: (() => Promise<any>) | null; title?: string; side?: any; footer?: any }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [left, setLeft] = useState(30);
  const [now, setNow] = useState(new Date());
  const [err, setErr] = useState("");
  const [name, setName] = useState("");
  useEffect(() => {
    const tick = setInterval(() => { setNow(new Date()); setLeft((l) => Math.max(0, l - 1)); }, 1000);
    if (!load) return () => clearInterval(tick);
    let timer: any, alive = true;
    const go = async () => {
      try {
        const r = await load();
        if (!alive) return;
        setErr(""); setName(r.outlet_name || "");
        if (canvas.current) await QRCode.toCanvas(canvas.current, r.token, { width: 380, margin: 1, color: { dark: "#2B3238" } });
        setLeft(r.refresh_in);
        timer = setTimeout(go, Math.max(1, r.refresh_in) * 1000);
      } catch (e: any) {
        if (!alive) return;
        setErr(e?.message || "Couldn't load the clock-in code"); timer = setTimeout(go, 10000);
      }
    };
    go();
    return () => { alive = false; clearTimeout(timer); clearInterval(tick); };
  }, [load]);
  return (
    <div style={{ height: "100%", minHeight: "100vh", background: "linear-gradient(150deg,#2B3238,#3E4850 60%,#5B4A3E)", color: "#fff", display: "flex", alignItems: "center", justifyContent: "center", gap: 64, padding: 40, flexWrap: "wrap", boxSizing: "border-box" }}>
      <div>
        <img src="/logo-white.png" alt="" style={{ height: 54 }} />
        <div style={{ marginTop: 40, color: "#D8B48A", letterSpacing: ".12em", fontWeight: 600 }}>STAFF CLOCK-IN{name ? ` · ${name.toUpperCase()}` : ""}</div>
        <div style={{ fontSize: 110, fontWeight: 300, lineHeight: 1 }}>{now.toLocaleTimeString(LOC, { hour: "2-digit", minute: "2-digit", hour12: false })}</div>
        <div style={{ color: "#C9CFD3", fontSize: 18 }}>{now.toLocaleDateString(LOC, { weekday: "long", day: "numeric", month: "long", year: "numeric" })}</div>
        {side}
      </div>
      <div style={{ textAlign: "center", maxWidth: 440 }}>
        {!load ? (title ? <div style={{ background: "rgba(255,255,255,.08)", borderRadius: 28, padding: 40, fontSize: 18 }}>{title}</div> : null) : <>
          <div style={{ background: "#fff", borderRadius: 28, padding: 26, display: err ? "none" : "block" }}><canvas ref={canvas} /></div>
          {err && <div style={{ background: "rgba(255,255,255,.08)", borderRadius: 28, padding: 40, fontSize: 18 }}>{err}</div>}
          <div style={{ marginTop: 18, fontSize: 17 }}>Staff scan this in the staff app · <b>{location.host}/staff → Clock</b></div>
          <div style={{ marginTop: 8, color: "#B9C1C6" }}>Code refreshes in {left}s — photos of it stop working</div></>}
        {footer}
      </div>
    </div>
  );
}

const CD_TOKEN = "clock_display_token", CD_OUTLET = "clock_display_outlet";
const ls = { get: (k: string) => { try { return localStorage.getItem(k) || ""; } catch { return ""; } },
  set: (k: string, v: string) => { try { v ? localStorage.setItem(k, v) : localStorage.removeItem(k); } catch { /* */ } } };

/* Public clock-in display (/clock-display): no account signed in. Unlocked with the password HQ sets in Settings,
   then the outlet is chosen once; the tablet remembers both until HQ changes the password. */
// A copy of the unlock is also kept in the page address (#…), so the display stays unlocked even if the tablet's
// browser clears its saved data (iPad Safari does this for sites nobody taps for 7 days) and can be bookmarked.
const hashGet = (k: string) => new URLSearchParams(location.hash.slice(1)).get(k) || "";
const hashSave = (t: string, o: string) => {
  const h = new URLSearchParams();
  if (t) h.set("k", t);
  if (t && o) h.set("o", o);
  try { history.replaceState(null, "", location.pathname + (t ? `#${h}` : "")); } catch { /* */ }
};

export function ClockDisplay() {
  const [token, setTokenState] = useState(() => ls.get(CD_TOKEN) || hashGet("k"));
  const [outlet, setOutletState] = useState(() => ls.get(CD_OUTLET) || hashGet("o"));
  const setToken = (t: string) => { ls.set(CD_TOKEN, t); setTokenState(t); };
  const setOutlet = (o: string) => { ls.set(CD_OUTLET, o); setOutletState(o); };
  useEffect(() => { hashSave(token, outlet); if (token) ls.set(CD_TOKEN, token); if (outlet) ls.set(CD_OUTLET, outlet); }, [token, outlet]);
  // a tablet left on for weeks: reload quietly once a day at 4am (stays unlocked) to pick up updates and stay snappy
  useEffect(() => {
    const opened = Date.now();
    const t = setInterval(() => { if (new Date().getHours() === 4 && Date.now() - opened > 20 * 3600 * 1000 && navigator.onLine) location.reload(); }, 10 * 60 * 1000);
    return () => clearInterval(t);
  }, []);
  // keep the screen on while the code is showing (where the browser allows it)
  useEffect(() => {
    let lock: any = null;
    const grab = async () => { try { if (document.visibilityState === "visible" && (navigator as any).wakeLock) lock = await (navigator as any).wakeLock.request("screen"); } catch { /* */ } };
    grab();
    document.addEventListener("visibilitychange", grab);
    return () => { document.removeEventListener("visibilitychange", grab); try { lock?.release(); } catch { /* */ } };
  }, []);
  const [outlets, setOutlets] = useState<any[]>([]);
  const [pw, setPw] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const lock = (msg = "") => { setToken(""); setErr(msg); };
  useEffect(() => {
    if (!token || outlet) return;
    publicApi("/clock-display/outlets", { headers: { "X-Clock-Display": token } }).then(setOutlets).catch((e: any) => e?.code === "display_locked" ? lock(e.message) : setErr(e?.message || ""));
  }, [token, outlet]); // eslint-disable-line react-hooks/exhaustive-deps
  const load = useMemo(() => (token && outlet ? async () => {
    try {
      const r = await publicApi(`/clock-display/qr?outlet=${outlet}`, { headers: { "X-Clock-Display": token } });
      if (r.display_token) { ls.set(CD_TOKEN, r.display_token); hashSave(r.display_token, outlet); }   // renews itself; no re-render needed
      return r;
    }
    // only HQ changing / switching off the password locks it; a lost connection or a server update just retries
    // only a log-out (on this tablet or "Log out all displays" in Settings) locks it; switched off, offline or a
    // server update just waits and retries, still logged in
    catch (e: any) { if (e?.code === "display_locked") lock(e.message); if (e?.code === "outlet_required") setOutlet(""); throw e; }
  } : null), [token, outlet]); // eslint-disable-line react-hooks/exhaustive-deps
  const unlock = async () => {
    setBusy(true); setErr("");
    try { const r = await publicApi("/clock-display/unlock", { body: { password: pw } }); setToken(r.token); setOutlets(r.outlets); setPw(""); }
    catch (e: any) { setErr(e?.message || "Couldn't unlock"); } finally { setBusy(false); }
  };
  const pick = (id: string) => setOutlet(id);
  const card: any = { background: "rgba(255,255,255,.08)", borderRadius: 28, padding: 32, textAlign: "left", display: "flex", flexDirection: "column", gap: 12, minWidth: 320 };
  if (!token) return <KioskFace load={null} side={null} footer={
    <div style={card}><b style={{ fontSize: 20 }}>Clock-in display</b><span style={{ color: "#C9CFD3" }}>Enter the display password (set by HQ in Settings).</span>
      <input type="password" autoFocus value={pw} onChange={(e) => setPw(e.target.value)} onKeyDown={(e) => e.key === "Enter" && pw && unlock()} placeholder="Password"
        style={{ padding: "12px 14px", borderRadius: 12, border: "none", fontSize: 18 }} />
      {err && <span style={{ color: "#F2B8A8" }}>{err}</span>}
      <button disabled={!pw || busy} onClick={unlock} style={{ padding: "12px 14px", borderRadius: 12, border: "none", fontSize: 17, fontWeight: 600, background: "#D8B48A", color: "#2B3238", cursor: "pointer" }}>{busy ? "Checking…" : "Unlock"}</button></div>} />;
  if (!outlet) return <KioskFace load={null} side={null} footer={
    <div style={card}><b style={{ fontSize: 20 }}>Which outlet is this display at?</b>
      {outlets.map((o: any) => <button key={o.id} onClick={() => pick(String(o.id))} style={{ padding: "12px 14px", borderRadius: 12, border: "none", fontSize: 17, textAlign: "left", background: "#fff", color: "#2B3238", cursor: "pointer" }}>{o.name}</button>)}
      {!outlets.length && <span style={{ color: "#C9CFD3" }}>{err || "Loading outlets…"}</span>}
      <button onClick={() => { setOutlet(""); lock(); }} style={{ marginTop: 6, background: "none", border: "1px solid rgba(255,255,255,.35)", borderRadius: 12, padding: "10px 14px", color: "#fff", fontSize: 15, cursor: "pointer" }}>Log out</button></div>} />;
  return <KioskFace load={load} footer={<button onClick={() => { if (confirm("Log out this display? The password is needed to open it again (then choose the outlet).")) { setOutlet(""); lock(); } }}
    style={{ marginTop: 28, background: "none", border: "none", color: "#8E979D", fontSize: 13, cursor: "pointer", textDecoration: "underline" }}>Log out / change outlet</button>} />;
}

export function Kiosk() {
  const { me, can } = useAuth();
  const hq = can("bookings.all");
  // HQ / admin (no outlet of their own) choose which outlet this tablet is at; remembered on this tablet
  const [outlet, setOutlet] = useState<string>(() => new URLSearchParams(location.search).get("outlet") || (() => { try { return localStorage.getItem("kiosk_outlet") || ""; } catch { return ""; } })());
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets"), enabled: hq });
  const use = me?.outlet ? String(me.outlet) : outlet;
  const load = useMemo(() => (use ? () => api(`/attendance/kiosk?outlet=${use}`) : null), [use]);
  const pick = (v: string) => { setOutlet(v); try { localStorage.setItem("kiosk_outlet", v); } catch { /* */ } };
  return <KioskFace load={load}
    title={hq ? "Choose the outlet this tablet is at (on the left) to show its clock-in code." : "Your account isn't attached to an outlet. Ask HQ to set your outlet in Users & Roles."}
    side={hq && !me?.outlet && <select value={outlet} onChange={(e) => pick(e.target.value)}
      style={{ marginTop: 24, padding: "8px 12px", borderRadius: 10, border: "none", fontSize: 15, color: "#2B3238", background: "#fff" }}>
      <option value="">Which outlet is this tablet at?</option>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>} />;
}

/* ---------------- Approvals (leave, extra hours, time-off) ---------------- */
export function Approvals() {
  const [tab, setTab] = useState("leave");
  const qc = useQueryClient();
  const { data: leave = [] } = useQuery({ queryKey: ["leave-all"], queryFn: () => list("/leave?status=PENDING&limit=100") });
  const { data: upcomingLeave = [] } = useQuery({ queryKey: ["leave-upcoming"], queryFn: () => list(`/leave?status=APPROVED&ends__gte=${isoDate(new Date())}&limit=200`) });
  const [record, setRecord] = useState(false);
  const { data: claims = [] } = useQuery({ queryKey: ["eh-all"], queryFn: () => list("/extra-hours?limit=100") });
  const { data: uses = [] } = useQuery({ queryKey: ["to-all"], queryFn: () => list("/time-off?limit=100") });
  const [mins, setMins] = useState<Record<number, string>>({});
  const [err, setErr] = useState<any>(null);
  const go = async (url: string, body: any) => {
    setErr(null);
    try { await api(url, { body }); qc.invalidateQueries(); } catch (e) { setErr(e); }
  };
  const [find, setFind] = useState("");
  const f = (xs: any[]) => xs.filter((x: any) => matches(x, find));
  const open = claims.filter((c: any) => ["PENDING", "NEEDS_VERIFICATION"].includes(c.status));
  return (
    <Page title="Staff leave & hours" sub="HQ manages every outlet; outlet managers manage their own staff. Nobody approves their own request."
      actions={<button className="btn p" onClick={() => setRecord(true)}>Record leave</button>}>
      <div className="tabs" style={{ marginBottom: 14 }}>
        <button className={tab === "leave" ? "on" : ""} onClick={() => setTab("leave")}>Leave / MC ({leave.length})</button>
        <button className={tab === "approved" ? "on" : ""} onClick={() => setTab("approved")}>Upcoming leave ({upcomingLeave.length})</button>
        <button className={tab === "team" ? "on" : ""} onClick={() => setTab("team")}>Balances</button>
        <button className={tab === "eh" ? "on" : ""} onClick={() => setTab("eh")}>Extra hours ({open.length})</button>
        <button className={tab === "to" ? "on" : ""} onClick={() => setTab("to")}>Time-off use ({uses.filter((u: any) => u.status === "PENDING").length})</button>
        <button className={tab === "hist" ? "on" : ""} onClick={() => setTab("hist")}>Extra hours history</button>
      </div>
      {tab !== "team" && <div style={{ marginBottom: 12 }}><SearchBox value={find} onChange={setFind} placeholder="Search staff, leave type, reason, date" width={320} /></div>}
      <ErrorText error={err} />
      {tab === "leave" && <div className="card flush"><table className="t">
        <thead><tr><th>Staff</th><th>Type</th><th>Dates</th><th>Days</th><th>Reason</th><th /></tr></thead>
        <tbody>{f(leave).map((l: any) => (
          <tr key={l.id}><td className="b">{l.staff_name}</td><td><Badge tone={l.type_name.startsWith("Medical") ? "red" : "blue"}>{l.type_name}</Badge></td><td>{l.starts} → {l.ends}</td><td>{l.days}</td>
            <td className="small">{l.reason}{l.document && <> · <a href={l.document} target="_blank">document</a></>}
              {l.clashes?.length > 0 && <div style={{ color: "#C8861C", marginTop: 4 }}><b>{l.clashes.length} booking{l.clashes.length > 1 ? "s" : ""} on these days</b> — approving flags {l.clashes.length > 1 ? "them" : "it"} for a stand-in: {l.clashes.map((c: any) => `${c.client} ${new Date(c.start).toLocaleString(LOC, { weekday: "short", hour: "2-digit", minute: "2-digit" })}`).join(", ")}</div>}</td>
            <td><div className="row"><button className="btn sm" onClick={() => go(`/leave/${l.id}/decide`, { approve: false })}>Reject</button><button className="btn sm" onClick={() => go(`/leave/${l.id}/cancel`, { reason: "Cancelled by manager" })}>Cancel</button><button className="btn sm p" onClick={() => go(`/leave/${l.id}/decide`, { approve: true })}>Approve</button></div></td></tr>
        ))}{!leave.length && <tr><td className="empty">Nothing waiting</td></tr>}</tbody></table></div>}
      {tab === "eh" && <ClaimTable rows={f(open)} actions={(c: any) => (
        <div className="row">
          {c.status === "NEEDS_VERIFICATION" && <input className="input" style={{ width: 110 }} placeholder="Verified min" value={mins[c.id] || ""} onChange={(e) => setMins({ ...mins, [c.id]: e.target.value })} />}
          <button className="btn sm" onClick={() => go(`/extra-hours/${c.id}/decide`, { approve: false })}>Reject</button>
          <button className="btn sm p" onClick={() => go(`/extra-hours/${c.id}/decide`, { approve: true, verified_minutes: mins[c.id] })}>Approve</button>
        </div>)} />}
      {tab === "hist" && <ClaimTable rows={f(claims)} />}
      {tab === "approved" && <div className="card flush"><table className="t">
        <thead><tr><th>Staff</th><th>Type</th><th>Dates</th><th>Days</th><th>Approved by</th><th /></tr></thead>
        <tbody>{f(upcomingLeave).map((l: any) => (
          <tr key={l.id}><td className="b">{l.staff_name}</td><td><Badge tone={l.type_name.startsWith("Medical") ? "red" : "blue"}>{l.type_name}</Badge></td><td>{l.starts} → {l.ends}</td><td>{l.days}</td>
            <td className="small">{l.decided_by_name || "—"}</td>
            <td><button className="btn sm" onClick={() => confirm(`Cancel ${l.staff_name}'s ${l.type_name}? The roster days will be freed.`) && go(`/leave/${l.id}/cancel`, { reason: "Cancelled by manager" })}>Cancel leave</button></td></tr>
        ))}{!upcomingLeave.length && <tr><td className="empty">No upcoming leave</td></tr>}</tbody></table></div>}
      {tab === "team" && <TeamLeave />}
      {record && <RecordLeave onClose={() => setRecord(false)} />}
      {tab === "to" && <div className="card flush"><table className="t">
        <thead><tr><th>Staff</th><th>Use</th><th>Date</th><th>Hours</th><th>Status</th><th /></tr></thead>
        <tbody>{f(uses).map((u: any) => (
          <tr key={u.id}><td className="b">{u.staff_name}</td><td>{u.kind.replace("_", " ").toLowerCase()}</td><td>{u.date}</td><td>{u.hours}</td><td><Badge>{u.status.toLowerCase()}</Badge></td>
            <td>{u.status === "PENDING" && <div className="row"><button className="btn sm" onClick={() => go(`/time-off/${u.id}/decide`, { approve: false })}>Reject</button><button className="btn sm p" onClick={() => go(`/time-off/${u.id}/decide`, { approve: true })}>Approve</button></div>}</td></tr>
        ))}</tbody></table></div>}
    </Page>
  );
}

export function ClaimTable({ rows, actions }: { rows: any[]; actions?: (c: any) => any }) {
  const tone: Record<string, string> = { PENDING: "amber", NEEDS_VERIFICATION: "plum", APPROVED: "green", REJECTED: "red", INELIGIBLE: "grey" };
  return (
    <div className="card flush"><table className="t">
      <thead><tr><th>Staff</th><th>Appointment</th><th>Scheduled</th><th>Actual clock</th><th>Extra</th><th>Credit</th><th>Status</th>{actions && <th />}</tr></thead>
      <tbody>{rows.map((c: any) => (
        <tr key={c.id}><td className="b">{c.staff_name}</td><td className="small">{c.appointment_code}<br />{fmtDateTime(c.appointment_start)}–{fmtTime(c.appointment_end)}</td>
          <td className="small">{c.scheduled_start?.slice(0, 5)}–{c.scheduled_end?.slice(0, 5)}</td>
          <td className="small">{c.clock_in ? fmtTime(c.clock_in) : "—"}–{c.clock_out ? fmtTime(c.clock_out) : "—"}</td>
          <td>{c.extra_minutes} min</td><td className="b">{c.credit_hours} h</td>
          <td><Badge tone={tone[c.status]}>{c.status_label}</Badge>{c.reason && <div className="small muted">{c.reason}</div>}</td>
          {actions && <td>{actions(c)}</td>}</tr>
      ))}{!rows.length && <tr><td className="empty">Nothing here</td></tr>}</tbody></table></div>
  );
}

/* ---------------- HR settings (HR Admin only) ---------------- */
export function HrSettings() {
  const qc = useQueryClient();
  const { data: perms = [] } = useQuery({ queryKey: ["ehp"], queryFn: () => list("/hr/extra-hours-permissions?limit=500") });
  const { data: staff = [] } = useQuery({ queryKey: ["staff-all"], queryFn: () => list("/staff?limit=500") });
  const { data: types = [] } = useQuery({ queryKey: ["leave-types"], queryFn: () => list("/leave-types") });
  const [convert, setConvert] = useState<Record<number, string>>({});
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState<any>(null);
  const setMode = async (staffId: number, mode: string, rate?: string) => {
    setErr(null);
    const p = perms.find((x: any) => x.staff === staffId);
    try {
      if (p) await api(`/hr/extra-hours-permissions/${p.id}`, { method: "PATCH", body: { mode, ...(rate !== undefined ? { hourly_rate: rate || null } : {}) } });
      else await api("/hr/extra-hours-permissions", { body: { staff: staffId, mode } });
      qc.invalidateQueries({ queryKey: ["ehp"] });
    } catch (e) { setErr(e); }
  };
  const doConvert = async (staffId: number) => {
    setErr(null); setMsg("");
    try { await api("/hr/extra-hours-permissions/convert", { body: { staff: staffId, hours: convert[staffId] } }); setMsg("Converted — added to this month's payroll."); }
    catch (e) { setErr(e); }
  };
  return (
    <Page title="HR settings" sub="Extra-hours conversion is set per employee. It is never shown to employees, and they cannot see each other's settings.">
      <ErrorText error={err} />{msg && <div className="note small">{msg}</div>}
      <div className="card flush"><div className="card-head"><h3>Extra hours conversion permission</h3></div>
        <table className="t"><thead><tr><th>Employee</th><th>Allowed conversion</th><th>Hourly rate (if paid)</th><th>Convert credit to payment</th></tr></thead>
          <tbody>{staff.map((s: any) => {
            const p = perms.find((x: any) => x.staff === s.id);
            const mode = p?.mode || "TIME_OFF_ONLY";
            return (
              <tr key={s.id}><td className="b">{s.name}<div className="small muted">{s.outlet_name}</div></td>
                <td><select className="input" value={mode} onChange={(e) => setMode(s.id, e.target.value)}>
                  <option value="TIME_OFF_ONLY">Time-off credit only</option><option value="TIME_OFF_OR_PAY">Time-off credit or payment</option></select></td>
                <td><input className="input" style={{ width: 110 }} defaultValue={p?.hourly_rate || ""} disabled={mode !== "TIME_OFF_OR_PAY"} onBlur={(e) => setMode(s.id, mode, e.target.value)} placeholder={CURRENCY.symbol + " / h"} /></td>
                <td>{mode === "TIME_OFF_OR_PAY" && <div className="row"><input className="input" style={{ width: 90 }} placeholder="Hours" value={convert[s.id] || ""} onChange={(e) => setConvert({ ...convert, [s.id]: e.target.value })} /><button className="btn sm" onClick={() => doConvert(s.id)}>Convert</button></div>}</td></tr>
            );
          })}</tbody></table></div>
      <div className="card flush" style={{ marginTop: 16 }}><div className="card-head"><h3>Leave types</h3></div>
        <table className="t"><thead><tr><th>Code</th><th>Type</th><th>Paid</th><th>Document</th><th>Default days</th><th>Reduces commission & SP</th>
          <th title="Staff must apply at least this many days before the leave starts. 0 = any time (e.g. MC, emergency leave). Managers recording leave for staff aren't limited.">Minimum notice (days)</th></tr></thead>
          <tbody>{types.map((t: any) => <tr key={t.id}><td className="b">{t.code}</td><td>{t.name}</td><td>{t.paid ? "Yes" : "No"}</td><td>{t.needs_document ? "Required" : "—"}</td><td>{t.default_days}</td><td>{t.prorates_commission ? <Badge tone="amber">Yes (prorated)</Badge> : "No"}</td>
            <td><div className="row" style={{ gap: 6 }}><input className="input" type="number" min={0} max={365} style={{ width: 70 }} defaultValue={t.notice_days} key={`${t.id}-${t.notice_days}`}
              onBlur={async (e) => { const v = Number(e.target.value); if (v === Number(t.notice_days)) return; setErr(null); setMsg("");
                try { await api(`/leave-types/${t.id}`, { method: "PATCH", body: { notice_days: v } }); qc.invalidateQueries({ queryKey: ["leave-types"] }); setMsg(`${t.name}: staff must now apply ${v ? `at least ${v} days ahead` : "any time"}.`); } catch (x) { setErr(x); } }} />
              <span className="small muted">{Number(t.notice_days) ? (Number(t.notice_days) % 7 === 0 ? `${Number(t.notice_days) / 7} wk` : "") : "any time"}</span></div></td></tr>)}</tbody></table>
        <div className="small muted" style={{ padding: "8px 12px" }}>Minimum notice: staff applying themselves must pick a start date at least this many days away. MC and emergency leave are normally 0. Managers and HR recording leave for someone aren't limited (it's noted in the audit log).</div></div>
    </Page>
  );
}


/* What lateness does to pay (payroll managers change it). Only unexcused late / early days count. */
function PenaltyRules({ p, edit, onChange }: { p: any; edit: boolean; onChange: (p: any) => void }) {
  const set = (k: string, v: any) => onChange({ ...p, [k]: v });
  return (
    <div className="card" style={{ background: "var(--blush)", border: "none" }}>
      <b>In payroll</b>
      <Field label="What happens"><select className="input" disabled={!edit} value={p.mode} onChange={(e) => set("mode", e.target.value)}>
        {Object.entries(p.modes).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></Field>
      {p.mode === "DEDUCT" && <><Field label="Working hours per day"><input className="input" type="number" min={1} max={24} disabled={!edit} value={p.hours_per_day} onChange={(e) => set("hours_per_day", e.target.value)} /></Field>
        <span className="small muted">Minutes late × (basic + fixed allowance) ÷ 26 ÷ hours per day. E.g. RM 2,600, 8 hours: RM 0.21 a minute, 35 minutes = RM 7.29.</span></>}
      {p.mode === "FIXED" && <><Field label="Amount per late day (RM)"><input className="input" type="number" min={0} step="0.01" disabled={!edit} value={p.fixed_amount} onChange={(e) => set("fixed_amount", e.target.value)} /></Field>
        <span className="small" style={{ color: "#A4452C" }}>Note: the Employment Act only allows fixed fines with the Labour Department's approval. Deducting the time missed, or an attendance allowance, is the usual safe choice.</span></>}
      {p.mode === "ALLOWANCE" && <div className="grid g2">
        <Field label="Attendance allowance (RM / month)"><input className="input" type="number" min={0} step="0.01" disabled={!edit} value={p.allowance_amount} onChange={(e) => set("allowance_amount", e.target.value)} /></Field>
        <Field label="Not paid from this many lates"><input className="input" type="number" min={1} disabled={!edit} value={p.allowance_max_lates} onChange={(e) => set("allowance_max_lates", e.target.value)} /></Field></div>}
      {p.mode !== "NONE" && <label className="row small"><input type="checkbox" disabled={!edit} checked={!!p.count_early} onChange={(e) => set("count_early", e.target.checked)} /> Leaving early counts too</label>}
      <span className="small muted">{p.mode === "NONE" ? "Lates are listed on each draft payslip for HR to see; pay doesn't change." : "Shown as its own line on the draft payslip, so you can check it before publishing."}
        {!edit && " Only payroll can change this."}</span>
    </div>
  );
}
