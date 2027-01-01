import { ReactNode, useRef, useState } from "react";
import { X } from "lucide-react";
import { initials, STATUS } from "../api";

export const Avatar = ({ name, size = 30 }: { name: string; size?: number }) => {
  const palette = [["#F2E3DD", "#9A5B54"], ["#E9E3F3", "#6D5592"], ["#E1EEE8", "#3E7A5E"], ["#F6ECD9", "#9A6A1E"], ["#E2EBF4", "#466F96"]];
  const [bg, fg] = palette[(name || "").length % palette.length];
  return <span className="av" style={{ background: bg, color: fg, width: size, height: size, fontSize: size * 0.37 }}>{initials(name)}</span>;
};

export const Status = ({ s }: { s: string }) => {
  const [label, cls] = STATUS[s] || [s, "s-grey"];
  return <span className={`badge ${cls}`}>{label}</span>;
};

export const Badge = ({ tone = "grey", children }: { tone?: string; children: ReactNode }) => <span className={`badge s-${tone}`}>{children}</span>;

export function Page({ title, sub, actions, children }: { title: string; sub?: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <>
      <div className="page-head">
        <div><h1>{title}</h1>{sub && <p>{sub}</p>}</div>
        <div className="row wrap">{actions}</div>
      </div>
      {children}
    </>
  );
}

export function Kpi({ label, value, hint, tone }: { label: string; value: ReactNode; hint?: string; tone?: string }) {
  return (
    <div className="card kpi">
      <div className="l">{label}</div>
      <div className="v">{value}</div>
      {hint && <div className="d" style={{ color: tone }}>{hint}</div>}
    </div>
  );
}

export function Drawer({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="drawer">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h2 style={{ fontSize: 20 }}>{title}</h2>
          <button className="btn sm" onClick={onClose} aria-label="Close"><X size={16} /></button>
        </div>
        {children}
      </div>
    </div>
  );
}

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" style={wide ? { maxWidth: "min(1100px, 96vw)", width: "min(1100px, 96vw)" } : undefined}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h2 style={{ fontSize: 20 }}>{title}</h2>
          <button className="btn sm" onClick={onClose} aria-label="Close"><X size={16} /></button>
        </div>
        {children}
      </div>
    </div>
  );
}

export const Toggle = ({ on, onChange, disabled }: { on: boolean; onChange?: (v: boolean) => void; disabled?: boolean }) => (
  <button type="button" disabled={disabled} className={`toggle ${on ? "on" : ""}`} onClick={() => onChange?.(!on)} aria-pressed={on} />
);

export const Field = ({ label, children }: { label: string; children: ReactNode }) => (
  <label className="field"><span>{label}</span>{children}</label>
);

/** 4-digit PIN entry. Calls onSubmit(pin). */
export function PinInput({ onChange }: { onChange: (pin: string) => void }) {
  const [d, setD] = useState(["", "", "", ""]);
  const refs = [useRef<HTMLInputElement>(null), useRef<HTMLInputElement>(null), useRef<HTMLInputElement>(null), useRef<HTMLInputElement>(null)];
  const set = (i: number, v: string) => {
    const n = [...d];
    n[i] = v.replace(/\D/g, "").slice(-1);
    setD(n);
    onChange(n.join(""));
    if (n[i] && i < 3) refs[i + 1].current?.focus();
  };
  return (
    <div className="pinbox">
      {d.map((v, i) => (
        <input key={i} ref={refs[i]} value={v} inputMode="numeric" type="password" autoComplete="off" aria-label={`PIN digit ${i + 1}`}
          onChange={(e) => set(i, e.target.value)}
          onKeyDown={(e) => e.key === "Backspace" && !d[i] && i > 0 && refs[i - 1].current?.focus()} />
      ))}
    </div>
  );
}

export const ErrorText = ({ error }: { error: any }) => (error ? <div className="error">{error.message || String(error)}</div> : null);

/** Does any text in this record (nested too) contain every word of the search? Case-insensitive. */
export function matches(o: any, q: string): boolean {
  const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return true;
  const parts: string[] = [];
  const walk = (v: any, depth: number) => {
    if (v == null || depth > 3) return;
    if (typeof v === "string" || typeof v === "number") parts.push(String(v).toLowerCase());
    else if (Array.isArray(v)) v.forEach((x) => walk(x, depth + 1));
    else if (typeof v === "object") Object.values(v).forEach((x) => walk(x, depth + 1));
  };
  walk(o, 0);
  const hay = parts.join(" ");
  return words.every((w) => hay.includes(w));
}

export function SearchBox({ value, onChange, placeholder = "Search", width = 260 }: { value: string; onChange: (v: string) => void; placeholder?: string; width?: number | string }) {
  return (
    <div className="row" style={{ gap: 6 }}>
      <input className="input" type="search" style={{ width }} placeholder={placeholder} value={value} onChange={(e) => onChange(e.target.value)} />
      {value && <button className="btn sm" onClick={() => onChange("")}>Clear</button>}
    </div>
  );
}
