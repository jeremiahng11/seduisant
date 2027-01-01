import { useState } from "react";
import QRCode from "qrcode";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { ErrorText, Field } from "../components/ui";
import { LangToggle, syncLang } from "../i18n";

type Method = "sms" | "totp" | "password";

export default function Login({ home }: { home?: string }) {
  const [signout] = useState(() => { const r = sessionStorage.getItem("signout_reason"); sessionStorage.removeItem("signout_reason"); return r; });
  const { setMe } = useAuth();
  const nav = useNavigate();
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [step, setStep] = useState<"phone" | "code" | "newpw" | "setup">("phone");
  const [change, setChange] = useState<any>(null);
  const [newPw, setNewPw] = useState("");
  const [newPw2, setNewPw2] = useState("");
  const [method, setMethod] = useState<Method>("sms");
  const [devCode, setDevCode] = useState<string | null>(null);
  const [setup, setSetup] = useState<any>(null);
  const [qr, setQr] = useState("");
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);

  const finish = (r: any) => {
    if (r.user.role === "CLIENT") throw new Error("This is the staff console. Clients please use the Séduisant app.");
    localStorage.setItem("access", r.access);
    localStorage.setItem("refresh", r.refresh);
    setMe(r.user); syncLang(r.user);
    nav(home || (r.user.role === "STAFF" ? (window.innerWidth < 760 ? "/staff" : "/me/day") : "/"));
  };
  const send = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null); setBusy(true);
    try {
      const r = await api("/auth/otp/request", { body: { phone, console: true } });
      setMethod(r.method || "sms"); setDevCode(r.dev_code || null); setCode("");
      setStep("code");
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const verify = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null); setBusy(true);
    try {
      const r = await api("/auth/otp/verify", { body: { phone, code, password, console: true } });
      await next(r);
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  // after each step: choose your own password, then set up the authenticator, then you're in
  const next = async (r: any) => {
    if (r.password_change_required) { setChange(r); setNewPw(""); setNewPw2(""); setStep("newpw"); return; }
    if (r.mfa_setup_required) {
      setSetup(r); setCode(""); setStep("setup");
      setQr(await QRCode.toDataURL(r.otpauth, { margin: 1, width: 220 }));
      return;
    }
    finish(r);
  };
  const choose = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    if (newPw !== newPw2) { setErr(new Error("The two passwords don't match.")); return; }
    setBusy(true);
    try { await next(await api("/auth/staff/new-password", { body: { change_token: change.change_token, new_password: newPw } })); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const confirm = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null); setBusy(true);
    try { finish(await api("/auth/mfa/confirm", { body: { setup_token: setup.setup_token, code } })); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const submit = step === "phone" ? send : step === "code" ? verify : step === "newpw" ? choose : confirm;

  return (
    <div className="login">
      <div className="art">
        <img src="/logo-white.png" alt="Séduisant" style={{ height: 64, alignSelf: "flex-start" }} />
        <div style={{ marginTop: "auto" }}>
          <h1 style={{ fontSize: 40, lineHeight: 1.15, fontWeight: 500 }}>Every outlet.<br />Every beautician.<br />One calm console.</h1>
          <p style={{ marginTop: 16, color: "#d3c3b2", maxWidth: 420, lineHeight: 1.6 }}>
            Appointments, commission, roster, attendance and audit trail for all Séduisant outlets.
          </p>
        </div>
      </div>
      <div className="form">
        <form className="card" style={{ width: "100%", maxWidth: 420, boxSizing: "border-box", padding: 32, display: "flex", flexDirection: "column", gap: 16 }} onSubmit={submit}>
          <div style={{ alignSelf: "flex-end" }}><LangToggle /></div>
          {signout && <div className="note warn small">{signout === "account_disabled" ? "This account has been disabled. Ask your manager or HQ." : "You were signed out by an admin. Please sign in again."}</div>}
          {home === "/staff" && <div className="staff-head">
            <img src="/logo-white.png" alt="Séduisant" style={{ height: 30 }} /><div style={{ color: "#D8B48A", fontSize: 13, marginTop: 6, letterSpacing: ".08em" }}>STAFF APP · CLOCK IN / OUT</div></div>}
          {step === "newpw" ? (
            <>
              <div>
                <h2 style={{ fontSize: 24 }}>Choose your own password</h2>
                <p className="muted" style={{ marginTop: 4 }}>Welcome{change?.name ? `, ${change.name}` : ""}. The password you were given only works once. Choose one only you know: at least 8 characters, letters and numbers.</p>
              </div>
              <Field label="New password">
                <input className="input" type="password" value={newPw} onChange={(e) => setNewPw(e.target.value)} autoComplete="new-password" minLength={8} required autoFocus />
              </Field>
              <Field label="Type it again">
                <input className="input" type="password" value={newPw2} onChange={(e) => setNewPw2(e.target.value)} autoComplete="new-password" minLength={8} required />
              </Field>
              <div className="small muted">Next you'll set up an authenticator app on your phone.</div>
            </>
          ) : step === "setup" ? (
            <>
              <div>
                <h2 style={{ fontSize: 24 }}>Set up your authenticator</h2>
                <p className="muted" style={{ marginTop: 4 }}>One-time step. From now on you'll sign in with your password and a code from this app.</p>
              </div>
              <ol className="small" style={{ paddingLeft: 18, lineHeight: 1.7, margin: 0 }}>
                <li>Open Google Authenticator, Microsoft Authenticator, 1Password or Authy on your phone.</li>
                <li>Add an account and scan this code.</li>
                <li>Type the 6-digit code it shows.</li>
              </ol>
              {qr && <img src={qr} alt="QR code for your authenticator app" style={{ width: 200, height: 200, alignSelf: "center", border: "1px solid var(--line)", borderRadius: 12 }} />}
              <div className="small muted" style={{ textAlign: "center" }}>Can't scan? Enter this key: <b style={{ fontFamily: "monospace", letterSpacing: 1 }}>{setup?.secret?.match(/.{1,4}/g)?.join(" ")}</b></div>
              <Field label="6-digit code from the app">
                <input className="input" value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" autoComplete="one-time-code" maxLength={6} required autoFocus />
              </Field>
            </>
          ) : (
            <>
              <div>
                <h2 style={{ fontSize: 24 }}>Welcome back</h2>
                <p className="muted" style={{ marginTop: 4 }}>Sign in with your mobile number. All sign-ins are recorded.</p>
              </div>
              <Field label="Mobile number">
                <input className="input" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="012-345 6789" autoFocus required disabled={step === "code"} />
              </Field>
              {step === "code" && (
                <>
                  <Field label="Password">
                    <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required autoFocus />
                  </Field>
                  {method !== "password" && (
                    <Field label={method === "totp" ? "6-digit code from your authenticator app" : "One-time code sent to your phone"}>
                      <input className="input" value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" autoComplete="one-time-code" maxLength={6} required />
                    </Field>
                  )}
                  {devCode && <div className="note warn small">Development mode code: <b>{devCode}</b></div>}
                </>
              )}
            </>
          )}
          <ErrorText error={err} />
          <button className="btn p" style={{ justifyContent: "center", padding: 12 }} disabled={busy}>
            {step === "phone" ? "Continue" : step === "setup" ? "Turn on & sign in" : step === "newpw" ? "Save password" : "Sign in securely"}
          </button>
          {step !== "phone" && <button type="button" className="btn" style={{ justifyContent: "center" }} onClick={() => { setStep("phone"); setErr(null); }}>Use a different number</button>}
        </form>
        <a className="small muted" style={{ display: "block", textAlign: "center", marginTop: 14 }} href="/privacy">Privacy Notice · Notis Privasi</a>
      </div>
    </div>
  );
}
