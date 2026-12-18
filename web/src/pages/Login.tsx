import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { useAuth } from "../auth";
import { ErrorText, Field } from "../components/ui";

export default function Login() {
  const { setMe } = useAuth();
  const nav = useNavigate();
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [step, setStep] = useState<"phone" | "code">("phone");
  const [devCode, setDevCode] = useState<string | null>(null);
  const [err, setErr] = useState<any>(null);
  const [busy, setBusy] = useState(false);

  const send = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null); setBusy(true);
    try {
      const r = await api("/auth/otp/request", { body: { phone } });
      setDevCode(r.dev_code || null);
      setStep("code");
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const verify = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null); setBusy(true);
    try {
      const r = await api("/auth/otp/verify", { body: { phone, code, password, console: true } });
      if (r.user.role === "CLIENT") throw new Error("This is the staff console. Clients please use the Séduisant app.");
      localStorage.setItem("access", r.access);
      localStorage.setItem("refresh", r.refresh);
      setMe(r.user);
      nav(r.user.role === "STAFF" ? "/me/day" : "/");
    } catch (e) { setErr(e); } finally { setBusy(false); }
  };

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
        <form className="card" style={{ width: 420, padding: 32, display: "flex", flexDirection: "column", gap: 16 }} onSubmit={step === "phone" ? send : verify}>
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
                <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
              </Field>
              <Field label="One-time code sent to your phone">
                <input className="input" value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" maxLength={6} required />
              </Field>
              {devCode && <div className="note warn small">Development mode code: <b>{devCode}</b></div>}
            </>
          )}
          <ErrorText error={err} />
          <button className="btn p" style={{ justifyContent: "center", padding: 12 }} disabled={busy}>
            {step === "phone" ? "Send code" : "Sign in securely"}
          </button>
          {step === "code" && <button type="button" className="btn" style={{ justifyContent: "center" }} onClick={() => setStep("phone")}>Use a different number</button>}
        </form>
      </div>
    </div>
  );
}
