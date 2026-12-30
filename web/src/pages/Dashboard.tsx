import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, rm, LOC } from "../api";
import { useAuth } from "../auth";
import { Kpi, Page } from "../components/ui";
import { ComingUp } from "./Extra";

export default function Dashboard() {
  const { me, can } = useAuth();
  const { data: d } = useQuery({ queryKey: ["dash"], queryFn: () => api("/dashboard"), refetchInterval: 30000 });
  const max = Math.max(1, ...(d?.sales_by_outlet_month || []).map((r: any) => Number(r.net)));
  return (
    <Page title={`Good ${new Date().getHours() < 12 ? "morning" : "afternoon"}, ${me?.name.split(" ")[0]}`}
      sub={me?.role === "OUTLET_MANAGER" ? `Outlet Manager · ${me.outlet_name} — salaries, commission amounts, prices and the daily PIN stay with HQ` : new Date().toLocaleDateString(LOC, { weekday: "long", day: "numeric", month: "long", year: "numeric" })}
      actions={can("bookings.all", "bookings.outlet") && <Link className="btn p" to="/appointments?new=1">New booking</Link>}>
      <div className="grid g4">
        <Kpi label="Sales today (net of refunds)" value={rm(d?.sales_today)} />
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
        {can("bookings.all", "bookings.outlet") ? <ComingUp title="Coming up · next 24 hours" /> : <div />}
      </div>
      {d?.pending_pin_requests > 0 && (
        <div className="note warn" style={{ marginTop: 16 }}>
          <b>{d.pending_pin_requests} PIN request(s)</b> from outlets are waiting. <Link to="/pins">Review →</Link>
        </div>
      )}
    </Page>
  );
}
