import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, list, rm } from "../api";
import { useAuth } from "../auth";
import { Kpi, Page, Status } from "../components/ui";
import { fmtTime } from "../api";

export default function Dashboard() {
  const { me, can } = useAuth();
  const { data: d } = useQuery({ queryKey: ["dash"], queryFn: () => api("/dashboard"), refetchInterval: 30000 });
  const today = new Date().toISOString().slice(0, 10);
  const { data: appts = [] } = useQuery({
    queryKey: ["appts-today"], enabled: can("bookings.all", "bookings.outlet"),
    queryFn: () => list(`/appointments?start__date=${today}&limit=12`),
  });
  const max = Math.max(1, ...(d?.sales_by_outlet_month || []).map((r: any) => Number(r.net)));
  return (
    <Page title={`Good ${new Date().getHours() < 12 ? "morning" : "afternoon"}, ${me?.name.split(" ")[0]}`}
      sub={me?.role === "OUTLET_MANAGER" ? `Outlet Manager · ${me.outlet_name} — salaries, commission amounts, prices and the daily PIN stay with HQ` : new Date().toDateString()}
      actions={can("bookings.all", "bookings.outlet") && <Link className="btn p" to="/appointments?new=1">New booking</Link>}>
      <div className="grid g4">
        <Kpi label="Sales today" value={rm(d?.sales_today)} />
        <Kpi label="Appointments today" value={d?.appointments_today ?? "–"} />
        <Kpi label="Awaiting payment" value={d?.awaiting_payment ?? "–"} hint={rm(d?.awaiting_payment_amount)} tone="#C8861C" />
        <Kpi label="Treatments flagged" value={d?.flagged_treatments ?? "–"} hint="Disputed or not confirmed" tone="#C2514A" />
      </div>
      <div className="grid g2" style={{ marginTop: 16 }}>
        <div className="card">
          <h3>Sales by outlet · this month (net of refunds)</h3>
          <div className="col" style={{ marginTop: 14 }}>
            {(d?.sales_by_outlet_month || []).map((r: any) => (
              <div key={r.outlet} className="row">
                <div style={{ width: 150 }} className="small b">{r.outlet}</div>
                <div className="bar grow"><div style={{ width: `${(Number(r.net) / max) * 100}%` }} /></div>
                <div style={{ width: 110, textAlign: "right" }} className="b">{rm(r.net)}</div>
              </div>
            ))}
            {!d?.sales_by_outlet_month?.length && <div className="empty">No sales yet this month</div>}
          </div>
        </div>
        <div className="card flush">
          <div className="card-head"><h3>Today's appointments</h3><Link to="/appointments" className="small b">Calendar →</Link></div>
          <table className="t">
            <tbody>
              {appts.map((a: any) => (
                <tr key={a.id}><td className="b">{fmtTime(a.start)}</td><td>{a.client_name}</td><td className="small">{a.items.map((i: any) => i.service_name).join(", ")}</td>
                  <td className="small">{a.performer_name || a.therapist_name}</td><td><Status s={a.status} /></td></tr>
              ))}
              {!appts.length && <tr><td className="empty">No appointments today</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
      {d?.pending_pin_requests > 0 && (
        <div className="note warn" style={{ marginTop: 16 }}>
          <b>{d.pending_pin_requests} PIN request(s)</b> from outlets are waiting. <Link to="/pins">Review →</Link>
        </div>
      )}
    </Page>
  );
}
