import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Plus } from "lucide-react";
import { api, fmtDateTime, fmtTime, isoDate, list, rm, STATUS } from "../api";
import { useAuth } from "../auth";
import { SelectOutlet, useProtected } from "../components/Layout";
import { Avatar, Drawer, ErrorText, Field, Page, SearchBox, Status } from "../components/ui";

const H = 64; // px per hour
const OPEN = 9, CLOSE = 21;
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
  const colW = Math.max(180, Math.floor(1000 / Math.max(staff.length, 1)));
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
          <div className="row wrap small">{Object.entries(COLORS).map(([k]) => <Status key={k} s={k} />)}</div>
        </div>
        <div className="cal">
          <div className="cal-head" style={{ paddingLeft: 56 }}>
            {staff.map((s: any) => (
              <div key={s.id} style={{ width: colW, padding: "10px 12px", borderLeft: "1px solid var(--line)" }} className="row">
                <Avatar name={s.name} /><div><div className="b">{s.name}</div><div className="small muted">{s.group_name || s.position}</div></div>
              </div>
            ))}
          </div>
          <div style={{ position: "relative", height: (CLOSE - OPEN) * H, display: "flex", paddingLeft: 56 }}>
            {Array.from({ length: CLOSE - OPEN }, (_, i) => (
              <div key={i} className="hour" style={{ top: i * H }}><span>{String(OPEN + i).padStart(2, "0")}:00</span></div>
            ))}
            {staff.map((s: any) => (
              <div key={s.id} className="cal-col" style={{ width: colW }}>
                {visible.filter((a: any) => (a.performer || a.therapist) === s.id).map((a: any) => {
                  const st = new Date(a.start), en = new Date(a.end);
                  const top = (st.getHours() + st.getMinutes() / 60 - OPEN) * H;
                  const h = Math.max(28, ((en.getTime() - st.getTime()) / 3600000) * H - 4);
                  const [bg, fg] = COLORS[a.status] || ["#F0EEEC", "#8A9399"];
                  return (
                    <button key={a.id} className="ev" style={{ top: top + 2, height: h, background: bg }} onClick={() => setOpen(a)}>
                      <div className="n">{a.client_name}</div>
                      <div className="small" style={{ color: "#5A6770" }}>{a.items.map((i: any) => i.service_name).join(" + ")}</div>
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
      {params.get("new") && outlet && <NewBooking outlet={outlet} onClose={() => { setParams({}); refresh(); }} />}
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
      <table className="t"><tbody>
        {a.items.map((i: any) => (
          <tr key={i.id}><td>{i.service_name}</td><td className="small">{i.package_balance ? `Package · ${i.sessions_left} left` : rm(i.price)}</td>
            <td><span className={`badge ${i.sp_status === "ELIGIBLE" ? "s-green" : i.sp_status === "REJECTED" ? "s-red" : "s-grey"}`}>SP {i.sp_status.toLowerCase()}</span></td></tr>
        ))}
      </tbody></table>
      <div className="small">Beautician: <b>{a.therapist_name}</b>{a.performer_name && <> · Stand-in: <b>{a.performer_name}</b></>}{a.standin_requested && <span className="badge s-plum" style={{ marginLeft: 6 }}>Client asked for a stand-in</span>}</div>
      {a.status === "AWAITING_PAYMENT" && <div className="note warn small">Awaiting payment of <b>{rm(a.amount_due)}</b>. {a.payment_due_at && <>Released if unpaid by {fmtDateTime(a.payment_due_at)}.</>}</div>}
      {a.confirmation && (
        <div className="note small">
          <div>Beautician confirmed {fmtDateTime(a.confirmation.beautician_confirmed_at)}<br />
            Client: {a.confirmation.client_confirmed_at ? `confirmed ${fmtDateTime(a.confirmation.client_confirmed_at)}` : a.confirmation.status.replace("_", " ").toLowerCase()}
            {a.confirmation.dispute_reason && <><br />Dispute: “{a.confirmation.dispute_reason}”</>}</div>
        </div>
      )}
      <ErrorText error={err} />
      <div className="col">
        {a.status === "CONFIRMED" && isToday && <button className="btn" onClick={() => act("Check in", () => api(`/appointments/${a.id}/checkin`, { body: {} }))}>Check in client</button>}
        {(a.status === "AWAITING_PAYMENT" || (!a.paid_at && Number(a.amount_due) > 0 && !["CANCELLED", "RELEASED", "NO_SHOW"].includes(a.status))) && <>
          <span className="small b" style={{ color: "#A4452C" }}>Unpaid · {rm(a.amount_due)} to pay at the outlet</span>
          <button className="btn" onClick={() => act("Mark paid", () => api(`/appointments/${a.id}/pay`, { body: { method: "CARD" } }))}>Mark paid (card terminal)</button>
          <button className="btn" onClick={() => act("Mark paid", () => api(`/appointments/${a.id}/pay`, { body: { method: "CASH" } }))}>Paid in cash</button></>}
        {["AWAITING_PAYMENT", "CONFIRMED"].includes(a.status) && (
          <>
            <Field label="Move to"><input type="datetime-local" className="input" value={newStart} onChange={(e) => setNewStart(e.target.value)} /></Field>
            <button className="btn" disabled={!newStart} onClick={() => act("Rescheduling", (pin) => api(`/appointments/${a.id}/reschedule`, { body: { start: new Date(newStart).toISOString(), pin } }))}>Reschedule (PIN)</button>
            <Field label="Assign stand-in">
              <select className="input" value={standin} onChange={(e) => setStandin(e.target.value)}>
                <option value="">Choose beautician…</option>
                {staff.filter((s) => s.id !== a.therapist).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
              </select>
            </Field>
            <button className="btn" disabled={!standin} onClick={() => act("Assigning a stand-in", (pin) => api(`/appointments/${a.id}/standin`, { body: { staff: Number(standin), pin } }))}>Assign stand-in (PIN) — commission moves to the stand-in</button>
            <Field label="Cancellation reason"><input className="input" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
            <button className="btn danger" disabled={!reason} onClick={() => act("Cancelling a booking", (pin) => api(`/appointments/${a.id}/cancel`, { body: { reason, pin } }))}>Cancel booking (PIN)</button>
          </>
        )}
      </div>
    </Drawer>
  );
}

function NewBooking({ outlet, onClose }: { outlet: string; onClose: () => void }) {
  const run = useProtected();
  const [q, setQ] = useState("");
  const [client, setClient] = useState<any>(null);
  const [service, setService] = useState("");
  const [balance, setBalance] = useState("");
  const [day, setDay] = useState(() => { const d = new Date(); d.setDate(d.getDate() + 1); return isoDate(d); });
  const [slot, setSlot] = useState<any>(null);
  const [therapist, setTherapist] = useState("");
  const [err, setErr] = useState<any>(null);
  const { data: clients = [] } = useQuery({ queryKey: ["clients", q], enabled: q.length > 1, queryFn: () => list(`/clients?q=${encodeURIComponent(q)}&limit=8`) });
  const { data: services = [] } = useQuery({ queryKey: ["services", outlet], queryFn: () => list(`/services?outlet=${outlet}&limit=200`) });
  const { data: pkgs = [] } = useQuery({ queryKey: ["pkgs", client?.id], enabled: !!client, queryFn: () => api(`/clients/${client.id}/packages`) });
  const { data: av } = useQuery({
    queryKey: ["avail", outlet, service, day], enabled: !!service && !!day,
    queryFn: () => api(`/availability?outlet=${outlet}&service=${service}&date=${day}`),
  });
  const sameDay = day === isoDate(new Date());
  const usable = useMemo(() => pkgs.filter((p: any) => String(p.service) === service && p.sessions_left > 0), [pkgs, service]);
  const svc = services.find((s: any) => String(s.id) === service);
  const submit = async () => {
    setErr(null);
    const body = { client: client.id, outlet: Number(outlet), therapist: Number(therapist), start: slot.start,
      items: [{ service_id: Number(service), ...(balance ? { package_balance_id: Number(balance) } : {}) }] };
    try {
      const r = sameDay ? await run("Same-day booking", (pin) => api("/appointments", { body: { ...body, pin } })) : await api("/appointments", { body });
      if (r) onClose();
    } catch (e) { setErr(e); }
  };
  return (
    <Drawer title="New booking" onClose={onClose}>
      {!client ? (
        <Field label="Find client">
          <input className="input" placeholder="Name, phone or client code" value={q} onChange={(e) => setQ(e.target.value)} autoFocus />
          <div className="col" style={{ gap: 4 }}>{clients.map((c: any) => (
            <button key={c.id} className="btn" style={{ justifyContent: "flex-start" }} onClick={() => setClient(c)}><Avatar name={c.name} size={24} />{c.name} <span className="muted small">{c.code} · {c.phone}</span></button>
          ))}</div>
        </Field>
      ) : (
        <div className="card row" style={{ background: "var(--blush)", border: "none" }}><Avatar name={client.name} size={38} /><div className="grow"><b>{client.name}</b><div className="small muted">{client.code} · {client.tier}</div></div><button className="btn sm" onClick={() => setClient(null)}>Change</button></div>
      )}
      <Field label="Treatment">
        <select className="input" value={service} onChange={(e) => { setService(e.target.value); setSlot(null); setBalance(""); }}>
          <option value="">Choose…</option>
          {services.map((s: any) => <option key={s.id} value={s.id}>{s.name} · {s.duration_min} min{s.normal_price ? ` · ${rm(s.normal_price)}` : ""}</option>)}
        </select>
      </Field>
      {usable.length > 0 && (
        <Field label="Use package session">
          <select className="input" value={balance} onChange={(e) => setBalance(e.target.value)}>
            <option value="">No — new purchase {svc?.normal_price && `(${rm(svc.normal_price)})`}</option>
            {usable.map((p: any) => <option key={p.id} value={p.id}>{p.service_name} · {p.sessions_left} of {p.sessions_total} left</option>)}
          </select>
        </Field>
      )}
      <Field label="Date"><input type="date" className="input" value={day} min={isoDate(new Date())} onChange={(e) => { setDay(e.target.value); setSlot(null); }} /></Field>
      {sameDay && <div className="note warn small">Same-day booking — you'll need today's outlet PIN.</div>}
      {service && (
        <div className="row wrap" style={{ gap: 6 }}>
          {(av?.slots || []).map((s: any) => (
            <button key={s.start} className={`btn sm ${slot?.start === s.start ? "d" : ""}`} onClick={() => { setSlot(s); setTherapist(String(s.staff[0])); }}>{s.time}</button>
          ))}
          {av && !av.slots.length && <div className="muted small">No free slots that day</div>}
        </div>
      )}
      {slot && (
        <Field label="Beautician">
          <select className="input" value={therapist} onChange={(e) => setTherapist(e.target.value)}>
            {slot.staff.map((id: number) => <option key={id} value={id}>{av.staff[id]}</option>)}
          </select>
        </Field>
      )}
      {slot && !balance && <div className="note small">The booking is held as <b>Awaiting payment</b>. The client gets a payment request in her app now and a reminder 3 days before. It is confirmed only once paid.</div>}
      <ErrorText error={err} />
      <button className="btn p" style={{ justifyContent: "center", marginTop: "auto" }} disabled={!client || !slot || !therapist} onClick={submit}>
        {balance ? "Book with package session" : "Hold slot & send payment request"}
      </button>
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
