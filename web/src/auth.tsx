import { createContext, ReactNode, useContext, useEffect, useState } from "react";
import { api } from "./api";
import { syncLang } from "./i18n";

export type Me = {
  id: number; name: string; phone: string; role: string; outlet: number | null; outlet_name: string | null;
  caps: string[]; staff_id: number | null; is_beautician: boolean; client_access?: string | null; pricing_rule?: string | null;
  duty_locked?: boolean;
};

const Ctx = createContext<{ me: Me | null; loading: boolean; setMe: (m: Me | null) => void; can: (...c: string[]) => boolean; logout: () => void; reloadMe: () => void }>(
  null as any,
);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(!!localStorage.getItem("access"));
  useEffect(() => {
    if (!localStorage.getItem("access")) return;
    api<Me>("/me").then((m) => { setMe(m); syncLang(m); }).catch(() => setMe(null)).finally(() => setLoading(false));
  }, []);
  const can = (...c: string[]) => !!me && c.some((x) => me.caps.includes(x));
  // clocking in / out unlocks or locks client data, bookings and sales for outlet staff: keep "me" up to date
  const reloadMe = () => { if (localStorage.getItem("access")) api<Me>("/me").then(setMe).catch(() => {}); };
  useEffect(() => {
    const h = () => reloadMe();
    window.addEventListener("duty-changed", h);
    const t = setInterval(h, 60000);
    return () => { window.removeEventListener("duty-changed", h); clearInterval(t); };
  }, []);
  const logout = () => {
    localStorage.removeItem("access");
    localStorage.removeItem("refresh");
    setMe(null);
    location.href = "/login";
  };
  return <Ctx.Provider value={{ me, loading, setMe, can, logout, reloadMe }}>{children}</Ctx.Provider>;
}

export const useAuth = () => useContext(Ctx);

export const ROLE_LABEL: Record<string, string> = {
  OWNER: "Owner", HQ_ADMIN: "HQ Admin", HR_ADMIN: "HR Admin", OUTLET_MANAGER: "Outlet Manager",
  FRONT_DESK: "Front Desk", STAFF: "Beautician", ACCOUNTS: "Accounts / Finance",
};
