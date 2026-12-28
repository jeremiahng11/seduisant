/* Face ID / fingerprint sign-in (WebAuthn passkeys). The phone keeps the key; we only ever see a signature. */
import { api } from "./api";

const toBuf = (s: string) => { const b = atob(s.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(s.length / 4) * 4, "=")); return Uint8Array.from(b, (c) => c.charCodeAt(0)).buffer; };
const toB64 = (b: ArrayBuffer | null) => b ? btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "") : null;

export const passkeySupported = () => typeof window !== "undefined" && !!window.PublicKeyCredential && !!navigator.credentials;

export async function platformAuthenticator(): Promise<boolean> {
  try { return passkeySupported() && await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable(); } catch { return false; }
}

export function deviceName() {
  const ua = navigator.userAgent;
  if (/iPhone/.test(ua)) return "iPhone";
  if (/iPad/.test(ua)) return "iPad";
  if (/Android/.test(ua)) return (ua.match(/;\s*([^;)]+)\s+Build/)?.[1] || "Android phone").slice(0, 60);
  if (/Mac/.test(ua)) return "Mac";
  if (/Windows/.test(ua)) return "Windows PC";
  return "This device";
}

export async function addPasskey() {
  const { options: o } = await api("/auth/passkey/register/options", { body: {} });
  const cred: any = await navigator.credentials.create({ publicKey: {
    ...o, challenge: toBuf(o.challenge), user: { ...o.user, id: toBuf(o.user.id) },
    excludeCredentials: (o.excludeCredentials || []).map((c: any) => ({ ...c, id: toBuf(c.id) })),
  } });
  if (!cred) throw new Error("Cancelled");
  const r = cred.response;
  return api("/auth/passkey/register/verify", { body: { name: deviceName(), credential: {
    id: cred.id, rawId: toB64(cred.rawId), type: cred.type,
    response: { clientDataJSON: toB64(r.clientDataJSON), attestationObject: toB64(r.attestationObject),
      transports: typeof r.getTransports === "function" ? r.getTransports() : [] },
  } } });
}

export async function signInWithPasskey() {
  const { flow, options: o } = await api("/auth/passkey/login/options", { body: {} });
  const cred: any = await navigator.credentials.get({ publicKey: {
    ...o, challenge: toBuf(o.challenge), allowCredentials: (o.allowCredentials || []).map((c: any) => ({ ...c, id: toBuf(c.id) })),
  } });
  if (!cred) throw new Error("Cancelled");
  const r = cred.response;
  return api("/auth/passkey/login/verify", { body: { flow, credential: {
    id: cred.id, rawId: toB64(cred.rawId), type: cred.type,
    response: { clientDataJSON: toB64(r.clientDataJSON), authenticatorData: toB64(r.authenticatorData),
      signature: toB64(r.signature), userHandle: toB64(r.userHandle) },
  } } });
}
