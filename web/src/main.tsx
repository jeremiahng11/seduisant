import { StaffBook, StaffClock, StaffMore, StaffSell, StaffShell, StaffTeam } from "./pages/StaffApp";
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "./styles.css";
import { loadConfig } from "./api";
import { AuthProvider, useAuth } from "./auth";
import Layout from "./components/Layout";
import Login from "./pages/Login";
import Dashboard from "./pages/Dashboard";
import { DataImport, Settings, Transactions } from "./pages/Extra";
import Appointments from "./pages/Appointments";
import { Audit, Outlets, Pins, Reviews, Users } from "./pages/Ops";
import { Reports, REPORT_CAPS } from "./pages/Reports";
import { Stock } from "./pages/Stock";
import { Board } from "./pages/Board";
import { Scan } from "./pages/Scan";
import { ClientHistoryPage, Clients, Pos, Pricing } from "./pages/Sales";
import { PaymentSetup } from "./pages/PaymentSetup";
import Access from "./pages/Access";
import { Approvals, Attendance, ClockDisplay, HrSettings, Kiosk, Roster } from "./pages/People";
import { Commission, Payroll } from "./pages/Money";
import { EInvoices } from "./pages/EInvoice";
import { Clock, ExtraHours, MyClients, MyCommission, MyDay, MyLeave, MyPayslips } from "./pages/Mine";
import { PrivacyNotice } from "./privacy";
import { startMonitoring } from "./monitoring";
startI18n();
import { startI18n } from "./i18n";
startMonitoring(location.pathname.startsWith("/staff") ? "staff-app" : "console");

const qc = new QueryClient({ defaultOptions: { queries: { staleTime: 15000, retry: 1, refetchOnWindowFocus: false } } });

function Guard({ children, login = "/login" }: { children: React.ReactNode; login?: string }) {
  const { me, loading } = useAuth();
  if (loading) return <div className="empty">Loading…</div>;
  if (!me) return <Navigate to={login} replace />;
  return <>{children}</>;
}

/** Route-level permission check — the API enforces the same rules; this just shows a clear message. */
function Need({ caps, children }: { caps: string[]; children: React.ReactNode }) {
  const { can } = useAuth();
  if (!can(...caps)) return <div className="card empty" style={{ marginTop: 40 }}><h2>Not available for your role</h2><p className="muted" style={{ marginTop: 8 }}>Ask HQ if you think you need access.</p></div>;
  return <>{children}</>;
}

function Home() {
  const { me } = useAuth();
  return me?.role === "STAFF" ? <Navigate to={window.innerWidth < 760 ? "/staff" : "/me/day"} replace /> : <Dashboard />;
}

// the staff app (/staff) installs as its own app, opening straight on Clock in / out
if (location.pathname.startsWith("/staff")) document.querySelector('link[rel="manifest"]')?.setAttribute("href", "/staff.webmanifest");
if ("serviceWorker" in navigator) window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
loadConfig().then(() => ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route path="/privacy" element={<div style={{ background: "#fff", minHeight: "100vh" }}><PrivacyNotice /></div>} />
            <Route path="/staff/login" element={<Login home="/staff" />} />
            <Route path="/staff" element={<Guard login="/staff/login"><StaffShell /></Guard>}>
              <Route index element={<StaffClock />} />
              <Route path="day" element={<MyDay />} />
              <Route path="today" element={<Board />} />
              <Route path="book" element={<StaffBook />} />
              <Route path="sell" element={<StaffSell />} />
              <Route path="more" element={<StaffMore />} />
              <Route path="team" element={<StaffTeam />} />
              <Route path="leave" element={<MyLeave />} />
              <Route path="payslips" element={<MyPayslips />} />
            </Route>
            <Route path="/kiosk" element={<Guard><Kiosk /></Guard>} />
            <Route path="/clock-display" element={<ClockDisplay />} />
            <Route element={<Guard><Layout /></Guard>}>
              <Route index element={<Home />} />
              <Route path="appointments" element={<Need caps={["bookings.all", "bookings.outlet"]}><Appointments /></Need>} />
              <Route path="reviews" element={<Need caps={["confirmations.review"]}><Reviews /></Need>} />
              <Route path="pos" element={<Need caps={["sales.pos", "reports.group", "invoices.create"]}><Pos /></Need>} />
              <Route path="clients" element={<Need caps={["bookings.all", "bookings.outlet", "reports.group"]}><Clients /></Need>} />
              <Route path="clients/:id/history" element={<Need caps={["bookings.all", "bookings.outlet", "reports.group"]}><ClientHistoryPage /></Need>} />
              <Route path="payment-types" element={<Need caps={["payments.setup"]}><PaymentSetup /></Need>} />
              <Route path="pricing" element={<Need caps={["catalog.manage", "pricing.approve"]}><Pricing /></Need>} />
              <Route path="roster" element={<Need caps={["staff.manage", "staff.outlet", "roster.view"]}><Roster /></Need>} />
              <Route path="attendance" element={<Need caps={["attendance.all", "attendance.outlet"]}><Attendance /></Need>} />
              <Route path="approvals" element={<Need caps={["hr.approve_all", "hr.approve_outlet"]}><Approvals /></Need>} />
              <Route path="hr" element={<Need caps={["hr.manage"]}><HrSettings /></Need>} />
              <Route path="commission" element={<Need caps={["commission.rules"]}><Commission /></Need>} />
              <Route path="payroll" element={<Need caps={["payroll.view"]}><Payroll /></Need>} />
              <Route path="einvoice" element={<Need caps={["einvoice.manage"]}><EInvoices /></Need>} />
              <Route path="pins" element={<Need caps={["pins.hold", "pins.request"]}><Pins /></Need>} />
              <Route path="outlets" element={<Need caps={["outlets.manage", "outlet.settings"]}><Outlets /></Need>} />
              <Route path="users" element={<Need caps={["users.manage"]}><Users /></Need>} />
              <Route path="access" element={<Need caps={["users.manage"]}><Access /></Need>} />
              <Route path="scan" element={<Need caps={["attendance.outlet", "attendance.all"]}><Scan /></Need>} />
              <Route path="board" element={<Need caps={["bookings.all", "bookings.outlet", "bookings.own", "roster.view"]}><Board /></Need>} />
              <Route path="stock" element={<Need caps={["stock.manage", "reports.outlet", "reports.group", "catalog.manage"]}><Stock /></Need>} />
              <Route path="reports" element={<Need caps={REPORT_CAPS}><Reports /></Need>} />
              <Route path="audit" element={<Need caps={["audit.all", "audit.outlet"]}><Audit /></Need>} />
              <Route path="transactions" element={<Need caps={["bookings.all", "bookings.outlet", "reports.group"]}><Transactions /></Need>} />
              <Route path="import" element={<Need caps={["settings.manage"]}><DataImport /></Need>} />
              <Route path="settings" element={<Need caps={["settings.manage"]}><Settings /></Need>} />
              <Route path="me/day" element={<MyDay />} />
              <Route path="me/clock" element={<Clock />} />
              <Route path="me/clients" element={<MyClients />} />
              <Route path="me/commission" element={<MyCommission />} />
              <Route path="me/extra-hours" element={<ExtraHours />} />
              <Route path="me/leave" element={<MyLeave />} />
              <Route path="me/payslips" element={<MyPayslips />} />
            </Route>
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </BrowserRouter>
      </AuthProvider>
    </QueryClientProvider>
  </React.StrictMode>,
));
