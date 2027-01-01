import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2 } from "lucide-react";
import { api, fmtTime, isoDate, list, rm, LOC } from "../api";
import { useAuth } from "../auth";
import { Badge, ErrorText, matches, Page, SearchBox, Status } from "../components/ui";

const addDays = (d: Date, n: number) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };

export function Board() {
  const { me, can } = useAuth();
  const all = can("bookings.all", "reports.group");
  const today = new Date();
  const [range, setRange] = useState<[string, string]>([isoDate(today), isoDate(today)]);
  const [outlet, setOutlet] = useState<string>("");
  const [who, setWho] = useState("");
  const [find, setFind] = useState("");
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets"), enabled: all });
  const qs = new URLSearchParams({ from: range[0], to: range[1], ...(outlet ? { outlet } : {}) });
  const { data, error, isLoading } = useQuery({ queryKey: ["board", range, outlet], queryFn: () => api(`/appointments/board?${qs}`), refetchInterval: 60000 });
  const rows: any[] = (data?.rows || []).filter((r: any) => (!who || String(r.beautician_id) === who)
    && matches({ c: r.client, cc: r.client_code, p: r.phone, t: r.treatments, b: r.beautician, ref: r.code }, find));
  const people = Array.from(new Map((data?.rows || []).map((r: any) => [r.beautician_id, r.beautician])).entries());
  const days = Array.from(new Set(rows.map((r) => isoDate(new Date(r.start)))));
  const presets: [string, [string, string]][] = [["Today", [isoDate(today), isoDate(today)]], ["Tomorrow", [isoDate(addDays(today, 1)), isoDate(addDays(today, 1))]],
    ["Next 7 days", [isoDate(today), isoDate(addDays(today, 6))]], ["Next 30 days", [isoDate(today), isoDate(addDays(today, 30))]],
    ["Next 12 months", [isoDate(today), isoDate(addDays(today, 365))]]];
  const active = rows.filter((r) => !["CANCELLED", "NO_SHOW"].includes(r.status));
  // the beautician confirms her own treatment here too (same as My day), once it has started
  const qc = useQueryClient();
  const [confErr, setConfErr] = useState<any>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const mine = (r: any) => !!me?.staff_id && r.beautician_id === me.staff_id;
  const canConfirm = (r: any) => mine(r) && ["CONFIRMED", "CHECKED_IN"].includes(r.status) && new Date(r.start) <= new Date();
  const confirmDone = async (r: any) => {
    if (!window.confirm(`Confirm the treatment for ${r.client} is done? Her package sessions are deducted and she's asked to confirm.`)) return;
    setConfErr(null); setBusyId(r.id);
    try { await api(`/appointments/${r.id}/beautician-confirm`, { body: {} }); qc.invalidateQueries({ queryKey: ["board"] }); qc.invalidateQueries({ queryKey: ["my-appts"] }); }
    catch (e) { setConfErr(e); } finally { setBusyId(null); }
  };
  return (
    <Page title="Today & upcoming" sub={all ? "Who is booked, at every outlet or one." : `Who is booked at ${me?.outlet_name || "your outlet"}.`}>
      <div className="row wrap" style={{ marginBottom: 12, gap: 8 }}>
        <div className="tabs">{presets.map(([l, r]) => <button key={l} className={range[0] === r[0] && range[1] === r[1] ? "on" : ""} onClick={() => setRange(r)}>{l}</button>)}</div>
        <input className="input" type="date" style={{ width: 160 }} value={range[0]} title="From"
          onChange={(e) => e.target.value && setRange([e.target.value, e.target.value > range[1] ? e.target.value : range[1]])} />
        <span className="small muted">to</span>
        <input className="input" type="date" style={{ width: 160 }} value={range[1]} min={range[0]} max={isoDate(addDays(new Date(range[0] + "T00:00:00"), 366))} title="To"
          onChange={(e) => e.target.value && setRange([range[0], e.target.value < range[0] ? range[0] : e.target.value])} />
        {all && <select className="input" style={{ width: 220 }} value={outlet} onChange={(e) => setOutlet(e.target.value)}>
          <option value="">All outlets</option>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>}
        <select className="input" style={{ width: 200 }} value={who} onChange={(e) => setWho(e.target.value)}>
          <option value="">All beauticians</option>{people.map(([id, n]: any) => <option key={id} value={id}>{n}</option>)}</select>
        <SearchBox value={find} onChange={setFind} placeholder="Search client, treatment, ref" width={220} />
        <span className="small muted">{active.length} booking{active.length === 1 ? "" : "s"}</span>
      </div>
      <ErrorText error={error} />
      <ErrorText error={confErr} />
      {data?.truncated && <div className="note small">Showing the first 5,000 bookings. Choose a shorter range or one outlet to see the rest.</div>}
      {isLoading && <div className="small muted">Loading…</div>}
      {!isLoading && !rows.length && <div className="card muted">No appointments for these dates.</div>}
      {days.map((d) => (
        <div key={d} className="card flush" style={{ marginBottom: 14 }}>
          <div className="card-head"><h3>{new Date(d + "T00:00:00").toLocaleDateString(LOC, { weekday: "long", day: "numeric", month: "long" })}</h3></div>
          <table className="t"><thead><tr><th>Time</th><th>Client</th><th>Treatments</th><th>Beautician</th>{all && !outlet && <th>Outlet</th>}<th>Status</th><th>Payment</th></tr></thead>
            <tbody>{rows.filter((r) => isoDate(new Date(r.start)) === d).map((r) => (
              <tr key={r.id} style={{ opacity: ["CANCELLED", "NO_SHOW"].includes(r.status) ? 0.5 : 1 }}>
                <td className="b" style={{ whiteSpace: "nowrap" }}>{fmtTime(r.start)}–{fmtTime(r.end)}</td>
                <td>{r.client}<div className="small muted">{r.client_code}{r.phone && ` · ${r.phone}`}</div></td>
                <td className="small">{r.treatments.join(", ")}{r.notes && <div className="muted">{r.notes}</div>}</td>
                <td>{r.beautician}</td>{all && !outlet && <td className="small">{r.outlet}</td>}
                <td><Status s={r.status} />
                  {canConfirm(r) && <div style={{ marginTop: 6 }}><button className="btn sm p" disabled={busyId === r.id} onClick={() => confirmDone(r)}><CheckCircle2 size={14} />Treatment done — confirm</button></div>}
                  {mine(r) && r.status === "AWAITING_CLIENT" && <div className="small muted" style={{ marginTop: 4 }}>Waiting for client to confirm</div>}</td>
                <td>{r.unpaid ? <Badge tone="amber">Unpaid {rm(r.amount_due)}</Badge> : <span className="small muted">—</span>}</td>
              </tr>))}</tbody></table>
        </div>
      ))}
    </Page>
  );
}
