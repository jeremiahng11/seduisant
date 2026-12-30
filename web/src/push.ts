/* Push notifications for the staff app: Android browsers; iPhone / iPad (iOS 16.4+) once added to the Home Screen. */
import { api } from "./api";

export type PushState = "on" | "off" | "blocked" | "unsupported" | "ios-install";

export const isIOS = () => /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
export const isAndroid = () => /Android/.test(navigator.userAgent);
export const standalone = () => window.matchMedia?.("(display-mode: standalone)").matches || (navigator as any).standalone === true;

export function deviceName() {
  const ua = navigator.userAgent;
  if (/iPhone/.test(ua)) return "iPhone";
  if (/iPad/.test(ua)) return "iPad";
  if (/Android/.test(ua)) return (ua.match(/;\s*([^;)]+)\s+Build/)?.[1] || "Android phone").slice(0, 60);
  if (/Mac/.test(ua)) return "Mac";
  if (/Windows/.test(ua)) return "Windows PC";
  return "This device";
}

const toKey = (s: string) => {
  const b = atob(s.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(s.length / 4) * 4, "="));
  return Uint8Array.from(b, (c) => c.charCodeAt(0));
};

export async function pushState(): Promise<PushState> {
  if (isIOS() && !standalone()) return "ios-install";
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) return "unsupported";
  if (Notification.permission === "denied") return "blocked";
  if (Notification.permission !== "granted") return "off";
  const reg = await navigator.serviceWorker.getRegistration();
  return (await reg?.pushManager.getSubscription()) ? "on" : "off";
}

/* Must be called from a tap (iOS only asks for permission after a user gesture). */
export async function enablePush(): Promise<PushState> {
  const st = await pushState();
  if (st === "ios-install" || st === "unsupported" || st === "blocked") return st;
  const perm = await Notification.requestPermission();
  if (perm !== "granted") return perm === "denied" ? "blocked" : "off";
  const reg = await navigator.serviceWorker.register("/sw.js");
  await navigator.serviceWorker.ready;
  const { public_key } = await api("/push/key");
  let sub = await reg.pushManager.getSubscription();
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: toKey(public_key) });
  await api("/me/push/subscribe", { body: { subscription: sub.toJSON(), device: deviceName() } });
  return "on";
}

export async function disablePush() {
  const reg = await navigator.serviceWorker.getRegistration();
  const sub = await reg?.pushManager.getSubscription();
  if (sub) { await api("/me/push/unsubscribe", { body: { endpoint: sub.endpoint } }).catch(() => {}); await sub.unsubscribe(); }
}

/* After sign-in on a phone that already allowed notifications: link it to this account. */
export async function resyncPush() {
  try {
    if ((await pushState()) !== "on") return;
    const reg = await navigator.serviceWorker.getRegistration();
    const sub = await reg?.pushManager.getSubscription();
    if (sub) await api("/me/push/subscribe", { body: { subscription: sub.toJSON(), device: deviceName() } });
  } catch { /* best effort */ }
}
