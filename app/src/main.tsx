import React, { createContext, useContext, useEffect, useState } from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Navigate, NavLink, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { CalendarCheck, CalendarPlus, House, ShoppingBag, UserRound } from "lucide-react";
import "./styles.css";
import { resyncPush } from "./push";
import { api, loadConfig } from "./api";
import { Book, Bookings, BookingDetail, ChangePassword, ConfirmTreatment, Home, Invoices, Login, Me, Packages, Payments, Shop } from "./screens";
import { PrivacyNotice } from "./privacy";
import { startMonitoring } from "./monitoring";
startI18n();
import { startI18n, syncLang } from "./i18n";
startMonitoring("client-app");

const qc = new QueryClient({ defaultOptions: { queries: { staleTime: 15000, retry: 1, refetchOnWindowFocus: true } } });

type User = { id: number; name: string; role: string; client_id: number; must_change_password?: boolean };
const Ctx = createContext<{ me: User | null; setMe: (u: User | null) => void }>(null as any);
export const useMe = () => useContext(Ctx);

function Shell({ children }: { children: React.ReactNode }) {
  const tabs: [string, any, string][] = [["/", House, "Home"], ["/book", CalendarPlus, "Book"], ["/bookings", CalendarCheck, "Bookings"], ["/shop", ShoppingBag, "Shop"], ["/me", UserRound, "Me"]];
  return (
    <div className="app">
      <div className="screen">{children}</div>
      <nav className="tabbar">
        {tabs.map(([to, Icon, label]) => <NavLink key={to} to={to} end={to === "/"}><Icon size={22} />{label}</NavLink>)}
      </nav>
    </div>
  );
}

function App() {
  const [me, setMe] = useState<User | null>(null);
  const [loading, setLoading] = useState(!!localStorage.getItem("access"));
  useEffect(() => {
    if (localStorage.getItem("access")) api("/me").then((m: any) => { setMe(m); syncLang(m); }).catch(() => setMe(null)).finally(() => setLoading(false));
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  }, []);
  useEffect(() => { if (me) resyncPush(); }, [me?.id]);
  if (loading) return <div className="app" />;
  return (
    <Ctx.Provider value={{ me, setMe }}>
      <BrowserRouter>
        {location.pathname === "/privacy" ? <Routes><Route path="/privacy" element={<div className="app" style={{ background: "#fff" }}><PrivacyNotice show="clients" /></div>} /></Routes>
        : !me ? (
          <Routes><Route path="*" element={<Login />} /></Routes>
        ) : me.must_change_password ? (
          <ChangePassword forced />
        ) : (
          <Shell>
            <Routes>
              <Route path="/" element={<Home />} />
              <Route path="/book" element={<Book />} />
              <Route path="/bookings" element={<Bookings />} />
              <Route path="/bookings/:id" element={<BookingDetail />} />
              <Route path="/confirm/:id" element={<ConfirmTreatment />} />
              <Route path="/packages" element={<Packages />} />
              <Route path="/shop" element={<Shop />} />
              <Route path="/me" element={<Me />} />
              <Route path="/payments" element={<Payments />} />
              <Route path="/invoices" element={<Invoices />} />
              <Route path="*" element={<Navigate to="/" />} />
            </Routes>
          </Shell>
        )}
      </BrowserRouter>
    </Ctx.Provider>
  );
}

loadConfig().then(() => ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode><QueryClientProvider client={qc}><App /></QueryClientProvider></React.StrictMode>,
));
