import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, isoDate } from "../api";
import { ErrorText, Field } from "./ui";

/** Staff leaving: her last working day (login stops the day after; still paid for her last month). */
export function Resignation({ user, onDone }: { user: any; onDone?: () => void }) {
  const qc = useQueryClient();
  const [day, setDay] = useState<string>(user.last_day || "");
  const [note, setNote] = useState("");
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const send = async (last_day: string | null) => {
    setBusy(true); setErr(null);
    try { const r = await api(`/accounts/${user.id}/resign`, { body: { last_day, note } }); setRes(r); qc.invalidateQueries({ queryKey: ["users"] }); onDone?.(); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  return (
    <div className="card" style={{ padding: 12 }}>
      <b>Resigning / leaving</b>
      <div className="small muted">Set her last working day. She keeps working and signing in until then; the day after, her login stops by itself. Roster days after it are removed. Her sales, commission, attendance and payslips stay, and she's still in payroll for the month she leaves.</div>
      <div className="row" style={{ gap: 8, alignItems: "flex-end", marginTop: 6 }}>
        <Field label="Last working day"><input className="input" type="date" value={day} onChange={(e) => setDay(e.target.value)} /></Field>
        <Field label="Note (optional)"><input className="input" value={note} placeholder="e.g. resigned, 1 month notice" onChange={(e) => setNote(e.target.value)} /></Field>
      </div>
      <div className="row" style={{ gap: 8 }}>
        <button type="button" className="btn" disabled={busy || !day} onClick={() => { if (confirm(`${user.name}'s last working day will be ${day}. Continue?`)) send(day); }}>{user.last_day ? "Change last day" : "Set last day"}</button>
        {user.last_day && <button type="button" className="btn ghost" disabled={busy} onClick={() => send(null)}>Withdraw resignation</button>}
      </div>
      {user.last_day && !res && <div className="small" style={{ color: "#9A5B13", marginTop: 4 }}>Leaving · last day {user.last_day}{user.is_active ? "" : " · login stopped"}</div>}
      {res && <div className="note small" style={{ marginTop: 6 }}>{res.last_day ? `Last day set to ${res.last_day}.${res.roster_days_removed ? ` ${res.roster_days_removed} roster day(s) after it removed.` : ""}${res.active ? "" : " Her login has stopped."}` : "Resignation withdrawn — she can sign in again."}
        {res.warnings?.map((w: string, i: number) => <div key={i} style={{ color: "#9A5B13", marginTop: 4 }}>{w}</div>)}</div>}
      <ErrorText error={err} />
    </div>
  );
}

/** Admin only: delete a client or staff account, after checking nothing is still open. */
export function DeleteAccount({ userId, name, kind, onDone }: { userId: number; name: string; kind: "client" | "staff"; onDone?: () => void }) {
  const qc = useQueryClient();
  const [chk, setChk] = useState<any>(null);
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<any>(null);
  const [done, setDone] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const check = async () => { setErr(null); setBusy(true); try { setChk(await api(`/accounts/${userId}/delete`)); } catch (e) { setErr(e); } finally { setBusy(false); } };
  const go = async () => {
    if (!confirm(`Delete ${name}? This can't be undone.`)) return;
    setErr(null); setBusy(true);
    try { const r = await api(`/accounts/${userId}/delete`, { body: { reason } }); setDone(r); qc.invalidateQueries({ queryKey: ["users"] }); qc.invalidateQueries({ queryKey: ["clients"] }); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  if (done) return <div className="note small">{done.result === "deleted" ? `${name} was deleted.` : `${name}'s account was closed: login removed, mobile number freed, personal details cleared, and hidden from every list. The name stays on past sales and records.`}
    {done.warnings?.map((w: string, i: number) => <div key={i} style={{ marginTop: 4 }}>{w}</div>)}
    {onDone && <div><button className="btn sm" style={{ marginTop: 6 }} onClick={onDone}>Close</button></div>}</div>;
  return (
    <div className="card" style={{ padding: 12, borderColor: "#E7C2B5" }}>
      <b style={{ color: "#A4452C" }}>Delete {kind === "client" ? "client" : "staff account"}</b>
      <div className="small muted">{kind === "staff" ? "For someone who resigned, set her last working day above instead; delete is for accounts created by mistake or duplicates. " : ""}First we check nothing is still open (appointments, unpaid invoices, money or treatments owed).</div>
      {!chk ? <button type="button" className="btn sm" style={{ marginTop: 6 }} disabled={busy} onClick={check}>Check before deleting</button> : <>
        {chk.blockers.length ? <><div className="small b" style={{ marginTop: 6, color: "#A4452C" }}>Can't delete yet:</div>
          <ul className="small" style={{ margin: "4px 0 0 18px" }}>{chk.blockers.map((b: string, i: number) => <li key={i}>{b}</li>)}</ul></>
          : <div className="small" style={{ marginTop: 6 }}>{chk.has_history ? "Nothing open. She has past records, so the account will be closed (login removed, number freed, personal details cleared, hidden) and her name kept on those records." : "Nothing open and no past records: the account will be deleted completely."}</div>}
        {chk.warnings.map((w: string, i: number) => <div key={i} className="small" style={{ color: "#9A5B13", marginTop: 4 }}>{w}</div>)}
        {!chk.blockers.length && <div className="row" style={{ gap: 8, alignItems: "flex-end", marginTop: 6 }}>
          <Field label="Reason"><input className="input" value={reason} placeholder="e.g. duplicate account" onChange={(e) => setReason(e.target.value)} /></Field>
          <button type="button" className="btn" style={{ color: "#A4452C" }} disabled={busy || !reason.trim()} onClick={go}>Delete</button></div>}
      </>}
      <ErrorText error={err} />
    </div>
  );
}

/** Sign someone out of every phone, tablet and computer (e.g. a lost phone). */
export function SignOutEverywhere({ userId, name }: { userId: number; name: string }) {
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState<any>(null);
  const go = async () => {
    if (!confirm(`Sign ${name} out of every phone, tablet and computer? They can sign in again with their password and authenticator.`)) return;
    setErr(null);
    try { await api(`/accounts/${userId}/sign-out`, { body: {} }); setMsg(`${name} has been signed out everywhere (within about 20 seconds on open screens).`); }
    catch (e) { setErr(e); }
  };
  return (
    <div className="card row" style={{ padding: 12 }}>
      <div className="grow"><b>Signed-in devices</b><div className="small muted">{msg || "Ends every sign-in, e.g. for a lost phone. Turning the account off does this too."}</div></div>
      {!msg && <button type="button" className="btn sm" onClick={go}>Sign out of all devices</button>}
      <ErrorText error={err} />
    </div>
  );
}

export const _unused = isoDate;
