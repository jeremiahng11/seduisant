import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, XCircle } from "lucide-react";
import { api, fmtTime, list } from "../api";
import { useAuth } from "../auth";
import { Page } from "../components/ui";
import { QrScanner } from "../components/QrScanner";

const KINDS: [string, string][] = [["", "Auto"], ["IN", "Clock in"], ["OUT", "Clock out"], ["BREAK_START", "Break start"], ["BREAK_END", "Break end"]];
const LABEL: Record<string, string> = { IN: "clocked in", OUT: "clocked out", BREAK_START: "started a break", BREAK_END: "is back from break" };

/** Outlet manager's phone: scan the QR on a staff member's phone to clock her in / out. */
export function Scan() {
  const { me, can } = useAuth();
  const all = can("attendance.all");
  const { data: outlets = [] } = useQuery({ queryKey: ["outlets"], queryFn: () => list("/outlets"), enabled: all });
  const [outlet, setOutlet] = useState<string>(String(me?.outlet || ""));
  const [kind, setKind] = useState("");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<{ ok: boolean; text: string; at?: string } | null>(null);
  const [log, setLog] = useState<any[]>([]);
  const onCode = async (token: string) => {
    if (busy) return;
    setBusy(true);
    try {
      const r: any = await api("/attendance/scan", { body: { token, kind: kind || undefined, outlet: all ? outlet : undefined } });
      setRes({ ok: true, text: `${r.staff} ${LABEL[r.kind] || r.kind}${r.note ? ` — ${r.note}` : ""}`, at: r.at });
      setLog((l) => [{ ...r, id: Date.now() }, ...l].slice(0, 20));
      try { navigator.vibrate?.(120); } catch { /* */ }
    } catch (e: any) {
      setRes({ ok: false, text: e?.message || "Couldn't clock in" });
      try { navigator.vibrate?.([60, 60, 60]); } catch { /* */ }
    } finally {
      setTimeout(() => { setBusy(false); setRes(null); }, 2600);
    }
  };
  return (
    <Page title="Scan staff clock-in" sub="Point the camera at the QR on the staff member's phone (My Work → Clock In / Out). Her code changes every 30 seconds and works once.">
      <div className="row wrap" style={{ marginBottom: 12, gap: 8 }}>
        {all && <select className="input" style={{ width: 220 }} value={outlet} onChange={(e) => setOutlet(e.target.value)}>
          <option value="">Choose outlet…</option>{outlets.map((o: any) => <option key={o.id} value={o.id}>{o.name}</option>)}</select>}
        <div className="tabs">{KINDS.map(([k, l]) => <button key={k} className={kind === k ? "on" : ""} onClick={() => setKind(k)}>{l}</button>)}</div>
      </div>
      {all && !outlet ? <div className="card muted">Choose the outlet you're at first.</div> : <>
        <div style={{ position: "relative" }}>
          <QrScanner onCode={onCode} paused={busy} />
          {res && <div style={{ position: "absolute", left: 0, right: 0, bottom: 16, margin: "0 auto", maxWidth: 480, padding: 16, borderRadius: 14,
            background: res.ok ? "#E3F2EA" : "#F8E1DF", color: res.ok ? "#1F5E43" : "#8E2C25", display: "flex", gap: 10, alignItems: "center", fontWeight: 600 }}>
            {res.ok ? <CheckCircle2 /> : <XCircle />}<span>{res.text}{res.at ? ` · ${fmtTime(res.at)}` : ""}</span></div>}
        </div>
        <p className="small muted" style={{ textAlign: "center", marginTop: 8 }}>{kind ? `Every scan records: ${KINDS.find((k) => k[0] === kind)?.[1]}` : "Auto: the first scan clocks her in, the next clocks her out. Clocked out by mistake? Scan again to clock her back in."}</p>
        {log.length > 0 && <div className="card flush" style={{ marginTop: 12 }}><table className="t"><tbody>{log.map((r) => (
          <tr key={r.id}><td className="b">{r.staff}</td><td>{LABEL[r.kind] || r.kind}</td><td className="small muted">{fmtTime(r.at)}</td><td className="small" style={{ color: "#A4452C" }}>{r.note}</td></tr>))}</tbody></table></div>}
      </>}
    </Page>
  );
}
