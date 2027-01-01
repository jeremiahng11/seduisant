import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Plus } from "lucide-react";
import { api, fmtDateTime, fmtTime, isoDate, list, LOC, rm, STATUS } from "../api";
import { useAuth } from "../auth";
import { SelectOutlet, useProtected } from "../components/Layout";
import { Avatar, Drawer, ErrorText, Field, Page, SearchBox, Status } from "../components/ui";
import { NewSale, PayModal } from "./Sales";

const H = 64; // px per hour
const OPEN = 7, CLOSE = 23;      // booking times offered (early morning and late slots too)
const COLORS: Record<string, [string, string]> = {
  AWAITING_PAYMENT: ["#FBF0DC", "#C8861C"], CONFIRMED: ["#E3F2EA", "#3E8E6A"], CHECKED_IN: ["#E2EBF4", "#466F96"],
  AWAITING_CLIENT: ["#EEE7F6", "#7A5C9E"], COMPLETED: ["#F0EEEC", "#8A9399"], FLAGGED: ["#F8E1DF", "#C2514A"],
};

export default function Appointments() {
  const { me } = useAuth();
  const [params, setParams] = useSearchParams();
  const [day, setDay] = useState(isoDate(new Date()));
  const [outlet, setOutlet] = useState(String(me?.outlet || ""));
  const [open, setOpen] = useState<any>(null);
  const qc = useQueryClient();
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  useEffect(() => { if (!outlet && outlets.length) setOutlet(String(outlets[0].id)); }, [outlets, outlet]);
  // Deep link from a notification: /appointments?date=YYYY-MM-DD&open=<id>
  useEffect(() => {
    const id = params.get("open");
    if (!id) return;
    api(`/appointments/${id}`).then((a: any) => {
      setOutlet(String(a.outlet)); setDay(a.start.slice(0, 10)); setOpen(a);
      const next = new URLSearchParams(params); next.delete("open"); next.delete("date"); setParams(next, { replace: true });
    }).catch(() => {});
  }, [params]);
  const { data: staff = [] } = useQuery({
    queryKey: ["staff", outlet], enabled: !!outlet, queryFn: () => list(`/staff?outlet=${outlet}&is_beautician=true&limit=100`),
  });
  const { data: appts = [] } = useQuery({
    queryKey: ["appts", outlet, day], enabled: !!outlet, refetchInterval: 20000,
    queryFn: () => list(`/appointments?outlet=${outlet}&start__date=${day}&limit=500`),
  });
  const shift = (n: number) => { const d = new Date(day); d.setDate(d.getDate() + n); setDay(isoDate(d)); };
  const refresh = () => qc.invalidateQueries({ queryKey: ["appts"] });
  const visible = appts.filter((a: any) => !["CANCELLED", "RELEASED"].includes(a.status));
  // Bookings with the beautician still pending get their own column, first.
  const cols = useMemo(() => [...(visible.some((a: any) => !(a.performer || a.therapist)) ? [{ id: PENDING, name: "Beautician pending" }] : []), ...staff],
    [visible, staff]);
  const colW = Math.max(180, Math.floor(1000 / Math.max(cols.length, 1)));
  // drag on a beautician's column to pick a time range (15-minute steps); a single click books an hour
  const [sel, setSel] = useState<{ staff: number; a: number; b: number } | null>(null);
  const [prefill, setPrefill] = useState<any>(null);
  const minsAt = (e: any) => { const r = e.currentTarget.getBoundingClientRect(); return Math.max(0, Math.min((CLOSE - OPEN) * 60 - 15, Math.floor(((e.clientY - r.top) / H) * 4) * 15)); };
  const finishSel = () => {
    if (!sel) return;
    const a = Math.min(sel.a, sel.b), b = Math.max(sel.a, sel.b) + 15;
    const end = b - a <= 15 ? a + 60 : b;
    const at = (m: number) => `${String(OPEN + Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
    setPrefill({ staff: sel.staff === PENDING ? "pending" : sel.staff, date: day, from: at(a), to: at(Math.min(end, (CLOSE - OPEN) * 60)) });
    setSel(null);
  };
  const [find, setFind] = useState("");
  const [findLive, setFindLive] = useState("");
  useEffect(() => { const t = setTimeout(() => setFindLive(find.trim()), 350); return () => clearTimeout(t); }, [find]);
  const { data: found = [], isFetching: finding } = useQuery({ queryKey: ["appt-find", findLive, outlet], enabled: findLive.length >= 2,
    queryFn: () => list(`/appointments?q=${encodeURIComponent(findLive)}${outlet ? `&outlet=${outlet}` : ""}&limit=30&ordering=-start`) });

  return (
    <Page title="Appointments" sub="Calendar by beautician · colours show payment and confirmation status"
      actions={<>
        <SelectOutlet value={outlet} onChange={setOutlet} />
        <button className="btn p" onClick={() => setParams({ new: "1" })}><Plus size={15} />New booking</button>
      </>}>
      <div className="card" style={{ marginBottom: 12 }}>
        <SearchBox value={find} onChange={setFind} placeholder="Find a booking: client name, code, mobile, treatment, beautician or ref" width={460} />
        {findLive.length >= 2 && <div style={{ marginTop: 8 }}>
          {finding ? <span className="small muted">Searching…</span> : !found.length ? <span className="small muted">No bookings match.</span> :
            <table className="t"><tbody>{[...found].sort((a: any, b: any) => b.start.localeCompare(a.start)).map((a: any) => (
              <tr key={a.id} style={{ cursor: "pointer" }} onClick={() => { setDay(isoDate(new Date(a.start))); setOpen(a); setFind(""); }}>
                <td className="small" style={{ whiteSpace: "nowrap" }}>{fmtDateTime(a.start)}–{fmtTime(a.end)}</td><td><b>{a.client_name}</b></td>
                <td className="small">{a.items.map((i: any) => i.service_name).join(", ")}</td><td className="small">{a.performer_name || a.therapist_name}</td>
                <td><Status s={a.status} /></td></tr>))}</tbody></table>}
        </div>}
      </div>
      <div className="card flush">
        <div className="card-head">
          <div className="row">
            <button className="btn sm" onClick={() => shift(-1)} aria-label="Previous day"><ChevronLeft size={15} /></button>
            <input type="date" className="input" style={{ width: 170 }} value={day} onChange={(e) => setDay(e.target.value)} />
            <button className="btn sm" onClick={() => shift(1)} aria-label="Next day"><ChevronRight size={15} /></button>
            <button className="btn sm" onClick={() => setDay(isoDate(new Date()))}>Today</button>
          </div>
          <div className="row wrap small">{Object.entries(COLORS).map(([k]) => <Status key={k} s={k} />)}<span className="muted">Tip: click or drag on a beautician's column to book that time.</span></div>
        </div>
        <div className="cal">
          <div className="cal-head" style={{ paddingLeft: 56 }}>
            {cols.map((s: any) => (
              <div key={s.id} style={{ width: colW, padding: "10px 12px", borderLeft: "1px solid var(--line)" }} className="row">
                <Avatar name={s.name} /><div><div className="b">{s.name}</div><div className="small muted">{s.id === PENDING ? "Assign from the booking" : s.group_name || s.position}</div></div>
              </div>
            ))}
          </div>
          <div style={{ position: "relative", height: (CLOSE - OPEN) * H, display: "flex", paddingLeft: 56 }}>
            {Array.from({ length: CLOSE - OPEN }, (_, i) => (
              <div key={i} className="hour" style={{ top: i * H }}><span>{String(OPEN + i).padStart(2, "0")}:00</span></div>
            ))}
            {cols.map((s: any) => (
              <div key={s.id} className="cal-col" style={{ width: colW, cursor: "cell", userSelect: "none" }} title="Click or drag to book"
                onMouseDown={(e) => { if (e.button === 0) { const m = minsAt(e); setSel({ staff: s.id, a: m, b: m }); } }}
                onMouseMove={(e) => { if (sel && sel.staff === s.id) { const m = minsAt(e); if (m !== sel.b) setSel({ ...sel, b: m }); } }}
                onMouseUp={finishSel} onMouseLeave={() => sel && sel.staff === s.id && finishSel()}>
                {sel && sel.staff === s.id && <div style={{ position: "absolute", left: 4, right: 4, top: Math.min(sel.a, sel.b) / 60 * H,
                  height: (Math.abs(sel.b - sel.a) + 15) / 60 * H, background: "rgba(139,90,43,.18)", border: "1px dashed #8B5A2B", borderRadius: 6, pointerEvents: "none" }} />}
                {visible.filter((a: any) => s.id === PENDING ? !(a.performer || a.therapist) : (a.performer || a.therapist) === s.id).map((a: any) => {
                  const st = new Date(a.start), en = new Date(a.end);
                  const top = (st.getHours() + st.getMinutes() / 60 - OPEN) * H;
                  const h = Math.max(28, ((en.getTime() - st.getTime()) / 3600000) * H - 4);
                  const [bg, fg] = COLORS[a.status] || ["#F0EEEC", "#8A9399"];
                  return (
                    <button key={a.id} className="ev" style={{ top: top + 2, height: h, background: bg }} onMouseDown={(e) => e.stopPropagation()} onClick={() => setOpen(a)}>
                      <div className="n">{a.client_name}</div>
                      <div className="small" style={{ color: "#5A6770" }}>{a.items.length ? a.items.map((i: any) => i.service_name).join(" + ") : <i>Treatment to be decided</i>}</div>
                      <div className="small b" style={{ color: fg }}>{a.performer ? `Stand-in for ${a.therapist_name}` : STATUS[a.status]?.[0]}</div>
                    </button>
                  );
                })}
              </div>
            ))}
          </div>
          {!staff.length && <div className="empty">No beauticians at this outlet</div>}
        </div>
      </div>
      {open && <Detail a={open} onClose={() => { setOpen(null); refresh(); }} staff={staff} />}
      {(params.get("new") || prefill) && outlet && <NewBooking outlet={outlet} staff={staff} prefill={prefill} onClose={() => { setParams({}); setPrefill(null); refresh(); }} />}
      <OldBookings outletCode={outlets.find((o: any) => String(o.id) === outlet)?.code} />
    </Page>
  );
}

function Detail({ a, onClose, staff }: { a: any; onClose: () => void; staff: any[] }) {
  const run = useProtected();
  const [err, setErr] = useState<any>(null);
  const [reason, setReason] = useState("");
  const [standin, setStandin] = useState("");
  const [newStart, setNewStart] = useState("");
  const [invFor, setInvFor] = useState(false);
  const [paying, setPaying] = useState(false);
  const act = async (label: string, fn: (pin?: string) => Promise<any>) => {
    setErr(null);
    try { const r = await run(label, fn); if (r) onClose(); } catch (e) { setErr(e); }
  };
  const isToday = new Date(a.start).toDateString() === new Date().toDateString();
  return (
    <Drawer title={a.code} onClose={onClose}>
      <div className="card" style={{ background: "var(--blush)", border: "none" }}>
        <div className="row"><Avatar name={a.client_name} size={40} /><div className="grow"><div className="b">{a.client_name}</div>
          <div className="small muted">{fmtDateTime(a.start)} – {fmtTime(a.end)} · {a.outlet_name}</div></div><Status s={a.status} /></div>
      </div>
      {!a.items.length && <div className="note small row" style={{ gap: 8 }}><span className="grow"><b>Treatment to be decided.</b> Choose from treatments she has already bought below, or add a new one with an invoice.</span>
        {!["CANCELLED", "RELEASED", "NO_SHOW"].includes(a.status) && <button className="btn sm p" onClick={() => setInvFor(true)}>New treatment &amp; invoice</button>}</div>}
      {!a.items.length && ["AWAITING_PAYMENT", "CONFIRMED", "CHECKED_IN"].includes(a.status) && <HerTreatments a={a} onDone={onClose} />}
      {invFor && <NewSale mode="invoice" forBooking={{ id: a.id, code: a.code, outlet: a.outlet, client: { id: a.client, name: a.client_name, code: a.client_code || "" } }} onClose={() => { setInvFor(false); onClose(); }} />}
      <table className="t"><tbody>
        {a.items.map((i: any) => (
          <tr key={i.id}><td>{i.service_name}</td><td className="small">{i.package_balance ? `Package · ${i.sessions_left} left` : rm(i.price)}</td>
            <td><span className={`badge ${i.sp_status === "ELIGIBLE" ? "s-green" : i.sp_status === "REJECTED" ? "s-red" : "s-grey"}`}>SP {i.sp_status.toLowerCase()}</span></td></tr>
        ))}
      </tbody></table>
      {!a.therapist && !["CANCELLED", "RELEASED", "NO_SHOW", "COMPLETED"].includes(a.status) && (
        <div className="note warn small col" style={{ gap: 6 }}><b>Beautician pending</b>
          <div className="row" style={{ gap: 6 }}><select className="input grow" value={standin} onChange={(e) => setStandin(e.target.value)}>
            <option value="">Choose beautician…</option>{staff.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
            <button className="btn p" disabled={!standin} onClick={async () => { setErr(null); try { await api(`/appointments/${a.id}/assign-beautician`, { body: { therapist: Number(standin) } }); onClose(); } catch (e) { setErr(e); } }}>Assign</button></div>
        </div>)}
      <div className="small">Beautician: <b>{a.therapist ? a.therapist_name : "Pending"}</b>{a.performer_name && <> · Stand-in: <b>{a.performer_name}</b></>}{a.standin_requested && <span className="badge s-plum" style={{ marginLeft: 6 }}>Client asked for a stand-in</span>}</div>
      {a.status === "AWAITING_PAYMENT" && <div className="note warn small">Awaiting payment of <b>{rm(a.amount_due)}</b>. {a.payment_due_at && <>Released if unpaid by {fmtDateTime(a.payment_due_at)}.</>}</div>}
      {a.confirmation && (
        <div className="note small">
          <div>Beautician confirmed {fmtDateTime(a.confirmation.beautician_confirmed_at)}<br />
            Client: {a.confirmation.client_confirmed_at ? `confirmed ${fmtDateTime(a.confirmation.client_confirmed_at)}` : a.confirmation.status.replace("_", " ").toLowerCase()}
            {a.confirmation.dispute_reason && <><br />Dispute: “{a.confirmation.dispute_reason}”</>}</div>
        </div>
      )}
      {a.status === "AWAITING_CLIENT" && <DeskConfirm a={a} onDone={onClose} />}
      <ErrorText error={err} />
      <div className="col">
        {a.status === "CONFIRMED" && isToday && <button className="btn" onClick={() => act("Check in", () => api(`/appointments/${a.id}/checkin`, { body: {} }))}>Check in client</button>}
        {a.status === "CONFIRMED" && new Date(a.start) <= new Date() && <button className="btn" onClick={() => { if (confirm("Mark this client as a no-show? Her package sessions are kept for another booking.")) act("Marking no-show", () => api(`/appointments/${a.id}/no-show`, { body: {} })); }}>Mark no-show (sessions kept)</button>}
        {(a.status === "AWAITING_PAYMENT" || (!a.paid_at && Number(a.amount_due) > 0 && !["CANCELLED", "RELEASED", "NO_SHOW"].includes(a.status))) && <>
          <span className="small b" style={{ color: "#A4452C" }}>Unpaid · {rm(a.amount_due)} to pay at the outlet</span>
          <button className="btn p" onClick={() => setPaying(true)}>Take payment</button></>}
        {paying && <PayModal path={`/appointments/${a.id}/pay`} onClose={() => { setPaying(false); onClose(); }}
          inv={{ id: 0, code: a.code, total: a.amount_due, balance: a.amount_due, client_name: a.client_name, rounding: 0, client_wallet: a.client_wallet, client_deposit: a.client_deposit }} />}
        {["AWAITING_PAYMENT", "CONFIRMED"].includes(a.status) && (
          <>
            <Field label="Move to"><input type="datetime-local" className="input" value={newStart} onChange={(e) => setNewStart(e.target.value)} /></Field>
            <button className="btn" disabled={!newStart} onClick={() => act("Rescheduling", (pin) => api(`/appointments/${a.id}/reschedule`, { body: { start: new Date(newStart).toISOString(), pin } }))}>Reschedule</button>
            {a.therapist && <><Field label="Assign stand-in">
              <select className="input" value={standin} onChange={(e) => setStandin(e.target.value)}>
                <option value="">Choose beautician…</option>
                {staff.filter((s) => s.id !== a.therapist).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
              </select>
            </Field>
            <button className="btn" disabled={!standin} onClick={() => act("Assigning a stand-in", (pin) => api(`/appointments/${a.id}/standin`, { body: { staff: Number(standin), pin } }))}>Assign stand-in — commission moves to the stand-in</button></>}
          </>
        )}
        {["AWAITING_PAYMENT", "CONFIRMED", "CHECKED_IN"].includes(a.status) && <>
          <Field label="Cancellation reason"><input className="input" value={reason} placeholder="e.g. client called to cancel, left before treatment" onChange={(e) => setReason(e.target.value)} /></Field>
          <button className="btn danger" disabled={!reason.trim()} onClick={() => { if (confirm(`Cancel ${a.client_name}'s booking? She'll be told in her app.`)) act("Cancelling a booking", (pin) => api(`/appointments/${a.id}/cancel`, { body: { reason, pin } })); }}>Cancel booking</button>
          <span className="small muted">The client gets a notification and sees the booking as Cancelled in her app. Package sessions aren't used.</span>
        </>}
      </div>
    </Drawer>
  );
}

/* The client confirms her treatment at the counter (no app yet, e.g. a first trial): she keys in the last 4 digits of
   her mobile number. Recorded by the front desk or manager, never the beautician who did it. */
function DeskConfirm({ a, onDone }: { a: any; onDone: () => void }) {
  const { can, me } = useAuth();
  const [d, setD] = useState("");
  const [err, setErr] = useState<any>(null);
  const mine = a.therapist && me?.staff_id && (a.performer || a.therapist) === me.staff_id;
  if (!can("bookings.outlet", "bookings.all") || mine) return null;
  return (
    <div className="note small col" style={{ gap: 6 }}>
      <b>Waiting for the client to confirm{a.client_has_app ? " in her app" : ""}</b>
      <span>{a.client_has_app ? "If she's still here, she can confirm at the counter instead:" : "She has no app yet (e.g. a first trial). If she's here, she can confirm at the counter:"} hand her the screen and ask her to key in the last 4 digits of her mobile number. The beautician's service points then count.</span>
      <div className="row" style={{ gap: 6 }}><input className="input" inputMode="numeric" maxLength={4} style={{ width: 90, letterSpacing: 4 }} placeholder="••••" value={d} onChange={(e) => setD(e.target.value.replace(/\D/g, ""))} />
        <button className="btn p" disabled={d.length !== 4} onClick={async () => { setErr(null); try { await api(`/appointments/${a.id}/client-confirm-desk`, { body: { phone_last4: d } }); onDone(); } catch (e) { setErr(e); } }}>Client confirms</button></div>
      <ErrorText error={err} />
    </div>
  );
}

const TIMES = Array.from({ length: (CLOSE - OPEN) * 12 + 1 }, (_, i) => `${String(OPEN + Math.floor(i / 12)).padStart(2, "0")}:${String((i % 12) * 5).padStart(2, "0")}`);
const addMin = (t: string, m: number) => { const [h, mm] = t.split(":").map(Number); const x = Math.min(h * 60 + mm + m, CLOSE * 60); return `${String(Math.floor(x / 60)).padStart(2, "0")}:${String(x % 60).padStart(2, "0")}`; };

const PENDING = -1;

/** 'Decide later' booking: pick sessions from treatments she has already bought (no new invoice). */
function HerTreatments({ a, onDone }: { a: any; onDone: () => void }) {
  const qc = useQueryClient();
  const { data: pkgs = [], isLoading } = useQuery({ queryKey: ["pkgs", a.client], queryFn: () => api(`/clients/${a.client}/packages`) });
  const [pick, setPick] = useState<Record<string, number>>({});
  const [q, setQ] = useState("");
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const owned = pkgs.filter((p: any) => (p.sessions_free ?? p.sessions_left) > 0 && (!p.expires || p.expires >= String(a.start).slice(0, 10)));
  const chosen = Object.values(pick).reduce((x, n) => x + n, 0);
  const save = async () => {
    setBusy(true); setErr(null);
    try {
      await api(`/appointments/${a.id}/add-sessions`, { body: { balances: Object.entries(pick).flatMap(([id, n]) => Array(n).fill(Number(id))) } });
      qc.invalidateQueries({ queryKey: ["board"] }); qc.invalidateQueries({ queryKey: ["pkgs", a.client] }); qc.invalidateQueries({ queryKey: ["appointments"] });
      onDone();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  if (isLoading) return null;
  if (!owned.length) return <div className="small muted" style={{ marginBottom: 10 }}>She has no bought treatments with sessions left to book.</div>;
  return (
    <div className="card" style={{ padding: 10 }}>
      <div className="row" style={{ marginBottom: 6 }}><b className="grow">Her purchased treatments</b>
        {owned.length > 5 && <input className="input" style={{ width: 150 }} placeholder="Search…" value={q} onChange={(e) => setQ(e.target.value)} />}</div>
      <div style={{ maxHeight: 260, overflow: "auto" }}>
        <table className="table small"><thead><tr><th>Treatment</th><th>Expiry</th><th style={{ textAlign: "right" }}>Can book</th><th style={{ textAlign: "right" }}>This visit</th></tr></thead>
          <tbody>{owned.filter((p: any) => !q || `${p.service_name} ${p.service_code} ${p.package_name} ${p.reference}`.toLowerCase().includes(q.toLowerCase())).map((p: any) => {
            const free = p.sessions_free ?? p.sessions_left, n = pick[p.id] || 0;
            const set = (v: number) => setPick({ ...pick, [p.id]: Math.max(0, Math.min(free, v)) });
            return (
              <tr key={p.id} style={{ background: n ? "var(--blush)" : undefined }}>
                <td onClick={() => set(n ? 0 : 1)} style={{ cursor: "pointer" }}><b>{p.service_name}</b><div className="muted">{[p.service_code, p.package_name || p.note, p.reference].filter(Boolean).join(" · ")}</div></td>
                <td>{p.expires || "No expiry"}</td>
                <td style={{ textAlign: "right" }}>{free - n}</td>
                <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                  <button className="btn sm" disabled={!n} onClick={() => set(n - 1)}>−</button> <b>{n}</b> <button className="btn sm" disabled={n >= free} onClick={() => set(n + 1)}>+</button></td>
              </tr>);
          })}</tbody></table>
      </div>
      <ErrorText error={err} />
      <button className="btn p" style={{ marginTop: 8 }} disabled={!chosen || busy} onClick={save}>Book {chosen || ""} session{chosen === 1 ? "" : "s"} for this visit</button>
      <div className="small muted">Nothing to pay — the sessions come off her package once the treatment is confirmed.</div>
    </div>);
}

export function NewBooking({ outlet, staff, prefill, onClose }: { outlet: string; staff: any[]; prefill?: any; onClose: () => void }) {
  const run = useProtected();
  const [q, setQ] = useState("");
  const [client, setClient] = useState<any>(null);
  // a new client: her profile is created together with the booking
  const [isNew, setIsNew] = useState(false);
  const [nc, setNc] = useState<any>({ name: "", phone: "", gender: "Female", source: "Walk-in", customer_code: "", email: "", marketing_consent: false, app_password: false });
  const [codeTouched, setCodeTouched] = useState(false);
  const [newPw, setNewPw] = useState<any>(null);
  useEffect(() => {   // suggest her customer code in this outlet's pattern
    if (!isNew || codeTouched || !nc.name.trim() || !outlet) return;
    const t = setTimeout(() => api(`/clients/suggest-code?outlet=${outlet}&name=${encodeURIComponent(nc.name.trim())}`)
      .then((r: any) => setNc((x: any) => ({ ...x, customer_code: r.code || "" }))).catch(() => {}), 400);
    return () => clearTimeout(t);
  }, [isNew, nc.name, outlet, codeTouched]); // eslint-disable-line react-hooks/exhaustive-deps
  const newOk = isNew && nc.name.trim().length > 1 && nc.phone.replace(/\D/g, "").length >= 8;
  const [mode, setMode] = useState<"time" | "slot">("time");
  // several treatments in one visit; each can use a package session she owns
  const [picks, setPicks] = useState<{ service: string; balance: string }[]>([]);
  const service = picks[0]?.service || "";
  const [day, setDay] = useState(() => prefill?.date || (() => { const d = new Date(); d.setDate(d.getDate() + 1); return isoDate(d); })());
  const [from, setFrom] = useState(prefill?.from || "10:00");
  const [to, setTo] = useState(prefill?.to || "11:00");
  const [slot, setSlot] = useState<any>(null);
  const [therapist, setTherapist] = useState(prefill?.staff ? String(prefill.staff) : "");
  const [notes, setNotes] = useState("");
  const [err, setErr] = useState<any>(null);
  const { data: clients = [] } = useQuery({ queryKey: ["clients", q], enabled: q.length > 1, queryFn: () => list(`/clients?q=${encodeURIComponent(q)}&limit=8`) });
  const { data: services = [] } = useQuery({ queryKey: ["services", outlet], queryFn: () => list(`/services?outlet=${outlet}&limit=500`) });
  const { data: pkgs = [] } = useQuery({ queryKey: ["pkgs", client?.id], enabled: !!client, queryFn: () => api(`/clients/${client.id}/packages`) });
  const { data: av } = useQuery({
    queryKey: ["avail", outlet, service, day, picks.length], enabled: mode === "slot" && !!service && !!day,
    queryFn: () => api(`/availability?outlet=${outlet}&service=${service}&date=${day}&minutes=${totalMin}`),
  });
  const sameDay = day === isoDate(new Date());
  const usableFor = (sid: string) => pkgs.filter((p: any) => String(p.service) === sid && (p.sessions_free ?? p.sessions_left) > 0);
  const takenFrom = (bid: string) => picks.filter((x) => x.balance === bid).length;
  const durOf = (sid: string) => Number(services.find((s: any) => String(s.id) === sid)?.duration_min
    || pkgs.find((p: any) => String(p.service) === sid)?.duration_min || 60);
  const totalMin = picks.reduce((a, x) => a + durOf(x.service), 0);
  // Treatments she has already bought, with sessions still to book: shown first, like the old system's "Purchased services".
  const owned = useMemo(() => pkgs.filter((p: any) => p.sessions_left + p.sessions_locked > 0)
    .sort((a: any, b: any) => (b.sessions_free > 0 ? 1 : 0) - (a.sessions_free > 0 ? 1 : 0)), [pkgs]);
  const [ownedQ, setOwnedQ] = useState("");
  const fitTo = (list: { service: string }[]) => {
    const m = list.reduce((a, x) => a + durOf(x.service), 0);
    if (m && mode === "time" && !prefill?.to) setTo(addMin(from, m));
  };
  const setList = (list: { service: string; balance: string }[]) => { setPicks(list); setSlot(null); fitTo(list); };
  const pickOwned = (p: any) => {    // tap again to take it off; tap twice-booked rows to add another session
    const free = (p.sessions_free ?? p.sessions_left) - takenFrom(String(p.id));
    if (free > 0) setList([...picks, { service: String(p.service), balance: String(p.id) }]);
  };
  const addService = (v: string) => {
    if (!v) return;
    const bal = usableFor(v).find((b: any) => (b.sessions_free ?? b.sessions_left) - takenFrom(String(b.id)) > 0);
    setList([...picks, { service: v, balance: bal ? String(bal.id) : "" }]);
  };
  const svc = services.find((s: any) => String(s.id) === service);
  const iso = (t: string) => new Date(`${day}T${t}:00`).toISOString();
  const badRange = mode === "time" && to <= from;
  const ready = (!!client || newOk) && !!therapist && (mode === "time" ? !badRange : !!slot && picks.length > 0);
  const th = therapist === "pending" ? null : Number(therapist);
  const submit = async () => {
    setErr(null);
    let who = client;
    let gavePw = false;
    if (!who && isNew) {
      // create her profile first; if the booking then fails she stays selected, so she isn't added twice
      try {
        who = await api("/clients", { body: { ...nc, home_outlet: Number(outlet) || null, consultant: null, referred_by: null } });
        setClient(who); setIsNew(false);
        if (who.temporary_password) { setNewPw({ phone: who.phone, pw: who.temporary_password }); gavePw = true; }
      } catch (e) { setErr(e); return; }
    }
    const items = picks.map((x) => ({ service_id: Number(x.service), ...(x.balance ? { package_balance_id: Number(x.balance) } : {}) }));
    const body = mode === "time"
      ? { client: who.id, outlet: Number(outlet), therapist: th, start: iso(from), end: iso(to), items, notes }
      : { client: who.id, outlet: Number(outlet), therapist: th, start: slot.start, items, notes };
    try {
      const past = new Date(body.start) < new Date();
      const r = past ? await run("Back-dated booking", (pin) => api("/appointments", { body: { ...body, backdate: true, pin } }))
        : sameDay ? await run("Same-day booking", (pin) => api("/appointments", { body: { ...body, pin } })) : await api("/appointments", { body });
      if (r) { if (gavePw || newPw) setBooked(true); else onClose(); }
    } catch (e) { setErr(e); }
  };
  const [booked, setBooked] = useState(false);
  return (
    <Drawer title="New booking" onClose={onClose}>
      {booked && newPw ? <div className="col">
        <div className="note">Booked, and her profile was created.</div>
        <div className="note small">App sign-in: username <b>{newPw.phone}</b>, temporary password <b style={{ fontSize: 16, letterSpacing: 1 }}>{newPw.pw}</b><br />Give it to her now; it isn't shown again.</div>
        <button className="btn p" onClick={onClose}>Done</button></div> : <>
      {!client && <label className="row small" style={{ gap: 8 }}><input type="checkbox" checked={isNew} onChange={(e) => setIsNew(e.target.checked)} /> <b>New client</b> — not in the system yet; add her profile with this booking</label>}
      {!client && isNew ? (
        <div className="card col" style={{ padding: 12, gap: 8 }}>
          <Field label="Name"><input className="input" value={nc.name} onChange={(e) => setNc({ ...nc, name: e.target.value })} autoFocus /></Field>
          <Field label="Mobile number (her app username)"><input className="input" value={nc.phone} placeholder="012-345 6789" onChange={(e) => setNc({ ...nc, phone: e.target.value })} /></Field>
          <div className="grid g2">
            <Field label="Gender"><select className="input" value={nc.gender} onChange={(e) => setNc({ ...nc, gender: e.target.value })}><option>Female</option><option>Male</option><option value="">Not given</option></select></Field>
            <Field label="How she found us"><select className="input" value={nc.source} onChange={(e) => setNc({ ...nc, source: e.target.value })}>
              {["Walk-in", "Referral", "Facebook", "Instagram", "TikTok", "Google", "Roadshow", "Other"].map((x) => <option key={x}>{x}</option>)}</select></Field>
          </div>
          <div className="grid g2">
            <Field label="Customer code"><input className="input" value={nc.customer_code} placeholder="Suggested from the name" onChange={(e) => { setCodeTouched(true); setNc({ ...nc, customer_code: e.target.value.toUpperCase() }); }} /></Field>
            <Field label="Email (optional)"><input className="input" value={nc.email} onChange={(e) => setNc({ ...nc, email: e.target.value })} /></Field>
          </div>
          <label className="row small"><input type="checkbox" checked={nc.app_password} onChange={(e) => setNc({ ...nc, app_password: e.target.checked })} /> Give her an app password now</label>
          <label className="row small"><input type="checkbox" checked={nc.marketing_consent} onChange={(e) => setNc({ ...nc, marketing_consent: e.target.checked })} /> She agrees to receive promotions (PDPA)</label>
          <div className="small muted">Her home outlet is this outlet. Add IC, birthday and skin notes later on her profile.</div>
        </div>
      ) : !client ? (
        <Field label="Find client">
          <input className="input" placeholder="Name, phone or client code" value={q} onChange={(e) => setQ(e.target.value)} autoFocus />
          <div className="col" style={{ gap: 4 }}>{clients.map((c: any) => (
            <button key={c.id} className="btn" style={{ justifyContent: "flex-start" }} onClick={() => setClient(c)}><Avatar name={c.name} size={24} />{c.name} <span className="muted small">{c.code} · {c.phone}</span></button>
          ))}</div>
        </Field>
      ) : (
        <div className="card row" style={{ background: "var(--blush)", border: "none" }}><Avatar name={client.name} size={38} /><div className="grow"><b>{client.name}</b><div className="small muted">{client.code} · {client.tier}</div></div><button className="btn sm" onClick={() => setClient(null)}>Change</button></div>
      )}
      <div className="tabs"><button className={mode === "time" ? "on" : ""} onClick={() => setMode("time")}>Choose the time</button>
        <button className={mode === "slot" ? "on" : ""} onClick={() => setMode("slot")}>Find a free slot</button></div>
      {client && owned.length > 0 && (
        <div className="card" style={{ padding: 10 }}>
          <div className="row" style={{ marginBottom: 6 }}><b className="grow">Her purchased treatments</b>
            {owned.length > 5 && <input className="input" style={{ width: 170 }} placeholder="Search…" value={ownedQ} onChange={(e) => setOwnedQ(e.target.value)} />}</div>
          <div style={{ maxHeight: 260, overflow: "auto" }}>
            <table className="table small"><thead><tr><th>Bought</th><th>Treatment</th><th>Expiry</th><th style={{ textAlign: "right" }}>Can book</th><th style={{ textAlign: "right" }}>Booked</th><th style={{ textAlign: "right" }}>Used</th></tr></thead>
              <tbody>{owned.filter((p: any) => !ownedQ || `${p.service_name} ${p.service_code} ${p.package_name} ${p.reference}`.toLowerCase().includes(ownedQ.toLowerCase())).map((p: any) => {
                const n = takenFrom(String(p.id)), free = (p.sessions_free ?? p.sessions_left) - n, on = n > 0;
                const used = Math.max(p.sessions_total - p.sessions_left - p.sessions_locked, 0);
                return (
                  <tr key={p.id} onClick={() => free > 0 && pickOwned(p)} style={{ cursor: free > 0 ? "pointer" : "default", background: on ? "var(--blush)" : undefined, opacity: free > 0 ? 1 : 0.55 }}>
                    <td>{p.bought ? new Date(p.bought).toLocaleDateString(LOC, { day: "2-digit", month: "short", year: "numeric" }) : "—"}<div className="muted">{p.reference}</div></td>
                    <td><b>{p.service_name}</b><div className="muted">{[p.service_code, p.category, p.package_name || p.note].filter(Boolean).join(" · ")}</div></td>
                    <td>{p.expires || "No expiry"}</td>
                    <td style={{ textAlign: "right" }}><b>{free}</b>{n > 0 && <div style={{ color: "var(--accent, #8B5A2B)" }}>+{n} now</div>}{p.sessions_locked > 0 && <div className="muted">+{p.sessions_locked} locked</div>}</td>
                    <td style={{ textAlign: "right" }}>{p.sessions_booked || 0}</td>
                    <td style={{ textAlign: "right" }}>{used}</td>
                  </tr>);
              })}</tbody></table>
          </div>
          <div className="small muted" style={{ marginTop: 4 }}>Tap to add a session from it to this booking (tap more rows to book several treatments together). A session is only used up when the treatment is done and confirmed. Locked sessions unlock as she pays.</div>
        </div>
      )}
      {picks.length > 0 && <div className="card col" style={{ padding: 10, gap: 8 }}>
        <b className="small">Treatments in this booking ({picks.length}) · about {totalMin} min</b>
        {picks.map((x, i) => {
          const sv = services.find((s: any) => String(s.id) === x.service) || {};
          const owns = usableFor(x.service);
          return (
            <div key={i} className="row" style={{ gap: 8, alignItems: "center" }}>
              <div className="grow small"><b>{sv.name || pkgs.find((p: any) => String(p.service) === x.service)?.service_name}</b> <span className="muted">· {durOf(x.service)} min</span>
                {owns.length > 0 ? <select className="input" style={{ marginTop: 4 }} value={x.balance} onChange={(e) => setList(picks.map((y, j) => (j === i ? { ...y, balance: e.target.value } : y)))}>
                  <option value="">New purchase{sv.normal_price ? ` (${rm(sv.normal_price)})` : ""}</option>
                  {owns.map((p: any) => { const left = (p.sessions_free ?? p.sessions_left) - takenFrom(String(p.id)) + (x.balance === String(p.id) ? 1 : 0);
                    return <option key={p.id} value={p.id} disabled={left < 1}>Package session · {left} to book{p.reference ? ` · ${p.reference}` : ""}</option>; })}
                </select> : <div className="muted">New purchase{sv.normal_price ? ` · ${rm(sv.normal_price)}` : ""} · pay at the outlet</div>}</div>
              <button className="btn sm" aria-label="Remove" onClick={() => setList(picks.filter((_, j) => j !== i))}>✕</button>
            </div>);
        })}
      </div>}
      <Field label={picks.length ? "Add another treatment" : mode === "time" ? (client && owned.length ? "Treatment (or pick from above)" : "Treatment (optional)") : "Treatment"}>
        <select className="input" value="" onChange={(e) => addService(e.target.value)}>
          <option value="">{picks.length ? "Add a treatment…" : mode === "time" ? "Decide later (e.g. first trial) — choose at the outlet" : "Choose…"}</option>
          {services.filter((s: any) => !s.is_deposit).map((s: any) => <option key={s.id} value={s.id}>{s.name} · {s.duration_min} min{s.normal_price ? ` · ${rm(s.normal_price)}` : ""}</option>)}
        </select>
      </Field>
      <Field label="Date"><input type="date" className="input" value={day} onChange={(e) => { setDay(e.target.value); setSlot(null); if (e.target.value < isoDate(new Date())) setMode("time"); }} /></Field>
      {day < isoDate(new Date()) && <div className="note warn small">Back-dated booking (a visit that already happened) — needs today's outlet PIN (admins don't). The client isn't notified; the beautician can confirm the treatment straight away.</div>}
      {mode === "time" ? <>
        <div className="grid g2">
          <Field label="From"><select className="input" value={from} onChange={(e) => { const d = totalMin || Number(svc?.duration_min) || 60; setFrom(e.target.value); if (to <= e.target.value || (picks.length && !prefill?.to)) setTo(addMin(e.target.value, d)); }}>{TIMES.slice(0, -1).map((t) => <option key={t}>{t}</option>)}</select></Field>
          <Field label="To"><select className="input" value={to} onChange={(e) => setTo(e.target.value)}>{TIMES.filter((t) => t > from).map((t) => <option key={t}>{t}</option>)}</select></Field>
        </div>
        <Field label="Beautician"><select className="input" value={therapist} onChange={(e) => setTherapist(e.target.value)}>
          <option value="">Choose…</option><option value="pending">Pending — assign later</option>
          {staff.map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
        {therapist === "pending" && <div className="small muted" style={{ marginTop: -8 }}>The booking shows in the "Beautician pending" column. Assign her from the booking before the treatment.</div>}
      </> : service && (
        <div className="row wrap" style={{ gap: 6 }}>
          {(av?.slots || []).map((s: any) => (
            <button key={s.start} className={`btn sm ${slot?.start === s.start ? "d" : ""}`} onClick={() => { setSlot(s); setTherapist(String(s.staff[0])); }}>{s.time}</button>
          ))}
          {av && !av.slots.length && <div className="muted small">No free slots on the roster that day. Use <a href="#" onClick={(e) => { e.preventDefault(); setMode("time"); }}>Choose the time</a> to book any time.</div>}
        </div>
      )}
      {mode === "slot" && slot && (
        <Field label="Beautician">
          <select className="input" value={therapist} onChange={(e) => setTherapist(e.target.value)}>
            {slot.staff.map((id: number) => <option key={id} value={id}>{av.staff[id]}</option>)}
          </select>
        </Field>
      )}
      <Field label="Notes (optional)"><input className="input" value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="e.g. wants to try a facial, consult first" /></Field>
      {mode === "time" && !service && <div className="note small">Booked as <b>treatment to be decided</b>. The time is held for her; add the treatment later with <b>Add treatment &amp; invoice</b> on the booking.</div>}
      <ErrorText error={err} />
      <button className="btn p" style={{ justifyContent: "center", marginTop: "auto" }} disabled={!ready} onClick={submit}>{isNew && !client ? "Add client & " : ""}
        {!picks.length ? `${isNew && !client ? "book" : "Book"} ${from}–${to}` : picks.every((x) => x.balance) ? `Book ${picks.length > 1 ? `${picks.length} treatments ` : ""}with package session${picks.length > 1 ? "s" : ""}` : mode === "time" ? `Book ${from}–${to}${picks.length > 1 ? ` · ${picks.length} treatments` : ""} · pay at the outlet` : "Book · pay at the outlet"}
      </button>
      </>}
    </Drawer>
  );
}


/* Appointments booked in the previous system that are still to come: front desk re-books them here. */
function OldBookings({ outletCode }: { outletCode?: string }) {
  const { data = [] } = useQuery({ queryKey: ["legacy-bookings", outletCode], enabled: !!outletCode,
    queryFn: () => api(`/legacy-bookings?outlet=${outletCode}`).catch(() => []) });
  if (!data.length) return null;
  return (
    <div className="card flush" style={{ marginTop: 16 }}>
      <div className="card-head"><b>Bookings from the old system ({data.length})</b>
        <span className="small muted"> · still to come. Book each one in the calendar above so the beautician and room are held.</span></div>
      <table className="t"><thead><tr><th>When</th><th>Client</th><th>Treatment</th><th>Beautician (old system)</th><th>Status</th></tr></thead>
        <tbody>{data.map((r: any) => (
          <tr key={r.id}><td className="small" style={{ whiteSpace: "nowrap" }}>{fmtDateTime(r.at)}</td>
            <td><b>{r.client_name}</b><div className="small muted">{r.client_code}</div></td>
            <td className="small">{r.description}<div className="muted">{r.reference}{r.data?.Duration && ` · ${r.data.Duration}`}{r.data?.Room && ` · ${r.data.Room}`}</div></td>
            <td className="small">{r.staff || "—"}</td><td className="small">{r.status}</td></tr>))}
        </tbody></table>
    </div>
  );
}
