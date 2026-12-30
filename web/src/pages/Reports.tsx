import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { FileSpreadsheet } from "lucide-react";
import { api, download, isoDate, list, rm } from "../api";
import { useAuth } from "../auth";
import { ErrorText, Field, matches, Page } from "../components/ui";
import { REGIONS } from "./Ops";

const REPORT_CAPS = ["reports.group", "reports.outlet", "stock.manage", "attendance.all", "attendance.outlet", "hr.approve_all",
  "hr.approve_outlet", "payroll.view", "audit.all", "audit.outlet", "einvoice.manage"];
export { REPORT_CAPS };

function presets() {
  const t = new Date();
  const d = (y: number, m: number, day: number) => isoDate(new Date(y, m, day));
  const y = t.getFullYear(), m = t.getMonth();
  const yest = new Date(t); yest.setDate(t.getDate() - 1);
  return [
    ["Today", isoDate(t), isoDate(t)], ["Yesterday", isoDate(yest), isoDate(yest)],
    ["This month", d(y, m, 1), isoDate(t)], ["Last month", d(y, m - 1, 1), d(y, m, 0)],
    ["This year", d(y, 0, 1), isoDate(t)], ["Last year", d(y - 1, 0, 1), d(y - 1, 11, 31)],
  ] as [string, string, string][];
}

function cell(v: any, type: string) {
  if (v === null || v === undefined || v === "") return "";
  if (type === "money") return rm(v);
  if (type === "pct") return `${Number(v).toFixed(1)}%`;
  if (type === "int") return Number(v).toLocaleString("en-MY");
  if (type === "num") return Number(v).toLocaleString("en-MY", { maximumFractionDigits: 2 });
  if (type === "date") return new Date(v + (String(v).length === 10 ? "T00:00:00" : "")).toLocaleDateString("en-MY", { day: "2-digit", month: "short", year: "numeric" });
  if (type === "datetime") return new Date(v).toLocaleString("en-MY", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
  return String(v);
}
const NUM = new Set(["money", "int", "num", "pct"]);

export function Reports() {
  const { me } = useAuth();
  const { data: cat } = useQuery({ queryKey: ["report-list"], queryFn: () => api("/reports") });
  const [key, setKey] = useState<string>(() => { try { return localStorage.getItem("report") || ""; } catch { return ""; } });
  const reports: any[] = cat?.reports || [];
  const rep = reports.find((r) => r.key === key) || reports[0];
  useEffect(() => { if (rep) { try { localStorage.setItem("report", rep.key); } catch { /* ignore */ } } }, [rep?.key]);
  const pre = presets();
  const [from, setFrom] = useState(pre[2][1]);
  const [to, setTo] = useState(pre[2][2]);
  const [region, setRegion] = useState("");
  const [outlet, setOutlet] = useState("");
  const [staff, setStaff] = useState("");
  const [byOutlet, setByOutlet] = useState(false);
  const [q, setQ] = useState("");
  const [qLive, setQLive] = useState("");
  const [days, setDays] = useState(90);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { const t = setTimeout(() => setQLive(q), 400); return () => clearTimeout(t); }, [q]);
  const f = rep?.filters || "";
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets") });
  const { data: staffList = [] } = useQuery({ queryKey: ["staff-all-reports", outlet], enabled: f.includes("s"),
    queryFn: () => list(`/staff?limit=500${outlet ? `&outlet=${outlet}` : ""}`).catch(() => []) });
  const params = useMemo(() => {
    const p: Record<string, string> = {};
    if (f.includes("d")) { p.from = from; p.to = to; }
    if (f.includes("r") && region) p.region = region;
    if (f.includes("o") && outlet) p.outlet = outlet;
    if (f.includes("s") && staff) p.staff = staff;
    if (f.includes("b") && byOutlet) p.by_outlet = "1";
    if (f.includes("c") && qLive.trim()) p.q = qLive.trim();
    if (f.includes("n")) p.days = String(days);
    return new URLSearchParams(p).toString();
  }, [f, from, to, region, outlet, staff, byOutlet, qLive, days]);
  const { data, isFetching, error } = useQuery({ queryKey: ["report", rep?.key, params], enabled: !!rep,
    queryFn: () => api(`/reports/${rep.key}?${params}`), staleTime: 30000 });
  const exportXlsx = async () => {
    setErr(null); setBusy(true);
    try { await download(`/reports/${rep.key}/export?${params}`, `Seduisant_${rep.title.replace(/[^A-Za-z0-9]+/g, "_")}_${from}_${to}.xlsx`); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const groups: string[] = cat?.groups || [];
  const [rq, setRq] = useState("");
  const shownReports = reports.filter((r) => matches({ t: r.title, g: r.group, d: r.desc }, rq));
  const shownOutlets = rep?.all_outlets ? outlets.filter((o: any) => !region || o.region === region) : outlets.filter((o: any) => o.id === me?.outlet);
  return (
    <Page title="Reports" sub="Choose a report, set the dates and filters, and export to Excel.">
      <div className="row" style={{ alignItems: "flex-start", gap: 16 }}>
        <div className="card col" style={{ width: 280, flex: "none", gap: 2, maxHeight: "calc(100vh - 140px)", overflow: "auto", padding: 10 }}>
          {!reports.length && <span className="small muted">No reports for your role.</span>}
          {reports.length > 0 && <input className="input" type="search" placeholder="Find a report" value={rq} onChange={(e) => setRq(e.target.value)} style={{ marginBottom: 6 }} />}
          {rq && !shownReports.length && <span className="small muted">No report matches.</span>}
          {groups.filter((g) => shownReports.some((r) => r.group === g)).map((g) => <div key={g} className="col" style={{ gap: 2, marginBottom: 8 }}>
            <div className="small b muted" style={{ padding: "6px 8px", textTransform: "uppercase", letterSpacing: 0.4 }}>{g}</div>
            {shownReports.filter((r) => r.group === g).map((r) => (
              <button key={r.key} className={`btn sm ${rep?.key === r.key ? "p" : ""}`} style={{ justifyContent: "flex-start", textAlign: "left", border: "none" }}
                onClick={() => setKey(r.key)}>{r.title}</button>))}
          </div>)}
        </div>
        <div className="col grow" style={{ minWidth: 0 }}>
          {rep && <>
            <div className="card col" style={{ gap: 10 }}>
              <div className="row"><h3 className="grow" style={{ margin: 0 }}>{rep.title}</h3>
                <button className="btn" disabled={busy || !data} onClick={exportXlsx}>{busy ? "Preparing…" : <><FileSpreadsheet size={16} /> Export to Excel</>}</button></div>
              {rep.desc && <span className="small muted">{rep.desc}</span>}
              <div className="row wrap" style={{ alignItems: "flex-end" }}>
                {f.includes("d") && <>
                  <Field label="From"><input type="date" className="input" value={from} onChange={(e) => setFrom(e.target.value)} /></Field>
                  <Field label="To"><input type="date" className="input" value={to} onChange={(e) => setTo(e.target.value)} /></Field>
                  <div className="row wrap" style={{ gap: 4 }}>{pre.map(([l, a, b]) => <button key={l} className={`btn sm ${from === a && to === b ? "p" : ""}`} onClick={() => { setFrom(a); setTo(b); }}>{l}</button>)}</div>
                </>}
              </div>
              <div className="row wrap" style={{ alignItems: "flex-end" }}>
                {f.includes("r") && rep.all_outlets && <Field label="Region"><select className="input" value={region} onChange={(e) => { setRegion(e.target.value); setOutlet(""); }}>
                  <option value="">All regions</option>{Object.entries(REGIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>}
                {f.includes("o") && <Field label="Outlet"><select className="input" value={outlet} disabled={!rep.all_outlets} onChange={(e) => setOutlet(e.target.value)}>
                  {rep.all_outlets && <option value="">{region ? "All outlets in region" : "All outlets (group)"}</option>}
                  {shownOutlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>}
                {f.includes("s") && <Field label="Staff"><select className="input" value={staff} onChange={(e) => setStaff(e.target.value)}>
                  <option value="">Everyone</option>{staffList.map((s: any) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>}
                {f.includes("c") && <Field label="Search"><input className="input" placeholder="Client name, code, mobile…" value={q} onChange={(e) => setQ(e.target.value)} /></Field>}
                {f.includes("n") && <Field label="No visit for (days)"><input className="input" type="number" min={1} style={{ width: 100 }} value={days} onChange={(e) => setDays(Number(e.target.value) || 90)} /></Field>}
                {f.includes("b") && <label className="row small" style={{ paddingBottom: 8 }}><input type="checkbox" checked={byOutlet} onChange={(e) => setByOutlet(e.target.checked)} /> One line per outlet</label>}
              </div>
              <ErrorText error={err || error} />
            </div>
            <div className="small muted" style={{ margin: "8px 2px" }}>
              {isFetching ? "Loading…" : data ? `${data.filters} · ${data.count.toLocaleString("en-MY")} lines${data.truncated ? " (first 5,000 shown — export to Excel for all)" : ""}` : ""}
            </div>
            {data && <div className="card flush" style={{ overflow: "auto", maxHeight: "calc(100vh - 330px)" }}>
              <table className="t">
                <thead style={{ position: "sticky", top: 0, zIndex: 1 }}><tr>{data.columns.map((c: any) => <th key={c.key} className={NUM.has(c.type) ? "num" : ""}>{c.label}</th>)}</tr></thead>
                <tbody>
                  {!data.rows.length && <tr><td className="empty" colSpan={data.columns.length}>Nothing for these dates and filters.</td></tr>}
                  {data.rows.map((r: any, i: number) => <tr key={i}>{data.columns.map((c: any) => <td key={c.key} className={NUM.has(c.type) ? "num" : ""}
                    style={NUM.has(c.type) || c.type === "date" || c.type === "datetime" || c.key === "period" || c.key === "month" ? { whiteSpace: "nowrap" } : undefined}>{cell(r[c.key], c.type)}</td>)}</tr>)}
                  {data.totals && data.rows.length > 0 && <tr className="b" style={{ background: "var(--soft, #F6F1EC)" }}>
                    {data.columns.map((c: any, i: number) => <td key={c.key} className={NUM.has(c.type) ? "num b" : "b"}>{i === 0 && !(c.key in data.totals) ? "Total" : c.key in data.totals ? cell(data.totals[c.key], c.type) : ""}</td>)}</tr>}
                </tbody>
              </table>
            </div>}
            {data?.notes?.map((n: string) => <p key={n} className="small muted" style={{ margin: "8px 2px" }}>{n}</p>)}
          </>}
        </div>
      </div>
    </Page>
  );
}
