/* Error monitoring (Sentry). On only when VITE_SENTRY_DSN is set at build time (Render → Environment).
   Sends the error, the page path and the user's internal id — no names, phones, emails, form contents or IPs. */
export function startMonitoring(app: string) {
  const dsn = (import.meta as any).env?.VITE_SENTRY_DSN;
  if (!dsn) return;
  import("@sentry/react").then((S) => {
    S.init({
      dsn, environment: (import.meta as any).env?.VITE_SENTRY_ENVIRONMENT || "production", sendDefaultPii: false,
      initialScope: { tags: { app } },
      beforeSend(event) {
        if (event.request) { delete event.request.cookies; delete event.request.data; delete (event.request as any).query_string;
          if (event.request.url) event.request.url = event.request.url.split("?")[0]; }
        if (event.user) event.user = event.user.id ? { id: event.user.id } : undefined;
        return event;
      },
      beforeBreadcrumb(b) {
        if (b.category === "ui.input") return null;                       // never what was typed
        if (b.data?.url) b.data.url = String(b.data.url).split("?")[0];
        return b;
      },
    });
    try { const raw = localStorage.getItem("me_id"); if (raw) S.setUser({ id: raw }); } catch { /* ignore */ }
  }).catch(() => {});
}
