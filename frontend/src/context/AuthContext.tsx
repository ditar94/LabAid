/**
 * Who is signed in, their lab's settings, and the sign-in, sign-out, lab-switching and
 * support-impersonation actions.
 */

import {
  createContext,
  useContext,
  useState,
  useEffect,
  useCallback,
  useMemo,
  type ReactNode,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import api from "../api/client";
import type { User, LabSettings, LabSeat } from "../api/types";

interface ImpersonatingLab {
  id: string;
  name: string;
}

interface AuthContextType {
  user: User | null;
  labSettings: LabSettings;
  labName: string | null;
  myLabs: LabSeat[];
  impersonatingLab: ImpersonatingLab | null;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
  startImpersonation: (labId: string) => Promise<void>;
  endImpersonation: () => Promise<void>;
  switchLab: (labId: string) => Promise<void>;
  loading: boolean;
}

const AuthContext = createContext<AuthContextType | null>(null);

/**
 * Loads the signed-in user and lab settings on start and provides the auth actions.
 *
 * Switching labs clears every cached query first, so one lab's data never shows while the
 * next loads. The lab the super admin is supporting (impersonating) is remembered in this
 * browser so a refresh keeps it.
 */
export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [labSettings, setLabSettings] = useState<LabSettings>({});
  const [labName, setLabName] = useState<string | null>(null);
  const [myLabs, setMyLabs] = useState<LabSeat[]>([]);
  const [impersonatingLab, setImpersonatingLab] = useState<ImpersonatingLab | null>(() => {
    try {
      const stored = localStorage.getItem("impersonatingLab");
      return stored ? JSON.parse(stored) : null;
    } catch {
      return null;
    }
  });
  const [loading, setLoading] = useState(true);
  const queryClient = useQueryClient();

  const fetchUser = async () => {
    const res = await api.get("/bootstrap");
    const { user: u, lab_settings, lab_name, fluorochromes, storage_units, labs, my_labs } = res.data;
    setUser(u);
    setLabSettings(lab_settings || {});
    setLabName(lab_name || null);
    setMyLabs(my_labs || []);

    // Seed TanStack Query cache so SharedDataContext and pages show data instantly
    const labId = u.lab_id || "";
    if (fluorochromes) {
      queryClient.setQueryData(["fluorochromes", labId], fluorochromes);
    }
    const storageDisabled = lab_settings?.storage_enabled === false;
    if (storage_units) {
      queryClient.setQueryData(["storage-units", labId, storageDisabled], storage_units);
    }
    if (labs) {
      queryClient.setQueryData(["labs"], labs);
    }
  };

  useEffect(() => {
    fetchUser()
      .catch(() => {
        localStorage.removeItem("impersonatingLab");
        setImpersonatingLab(null);
        setUser(null);
        setLabSettings({});
      })
      .finally(() => setLoading(false));
  }, []);

  const login = useCallback(async (email: string, password: string) => {
    await api.post("/auth/login", { email, password });
    localStorage.removeItem("impersonatingLab");
    setImpersonatingLab(null);
    await fetchUser();
  }, []);

  const logout = useCallback(async () => {
    try {
      await api.post("/auth/logout");
    } catch {
      // Even if the call fails, clear local state
    }
    localStorage.removeItem("impersonatingLab");
    setUser(null);
    setLabSettings({});
    setMyLabs([]);
    setImpersonatingLab(null);
  }, []);

  const refreshUser = useCallback(async () => {
    await fetchUser();
  }, []);

  // Entering or leaving support mode changes which lab every query reads, so
  // the cache is dropped first, as in switchLab below; otherwise the previous
  // lab's (or the admin view's) data shows until each query refetches.
  const startImpersonation = useCallback(async (labId: string) => {
    const res = await api.post("/auth/impersonate", { lab_id: labId });
    const { lab_name } = res.data;
    const labInfo = { id: labId, name: lab_name };
    localStorage.setItem("impersonatingLab", JSON.stringify(labInfo));
    setImpersonatingLab(labInfo);
    queryClient.clear();
    await fetchUser();
  }, [queryClient]);

  const endImpersonation = useCallback(async () => {
    await api.post("/auth/end-impersonate");
    localStorage.removeItem("impersonatingLab");
    setImpersonatingLab(null);
    queryClient.clear();
    await fetchUser();
  }, [queryClient]);

  // Every cached query belongs to the lab it was fetched in, so drop them all
  // before loading the next lab rather than showing the old lab's data.
  // A lab that only accepts SSO is entered by signing in through its identity
  // provider, which lands back on its dashboard, so the promise never settles.
  const switchLab = useCallback(async (labId: string) => {
    const seat = myLabs.find((l) => l.lab_id === labId);
    if (seat?.sso_provider && user) {
      const params = new URLSearchParams({
        email_domain: user.email.split("@")[1] ?? "",
        login_hint: user.email,
        lab_id: labId,
      });
      window.location.href = `/api/auth/sso/${seat.sso_provider}/authorize?${params}`;
      return new Promise<void>(() => {});
    }
    await api.post("/auth/switch-lab", { lab_id: labId });
    queryClient.clear();
    await refreshUser();
  }, [myLabs, user, queryClient, refreshUser]);

  const value = useMemo(() => ({
    user, labSettings, labName, myLabs, impersonatingLab,
    login, logout, refreshUser, startImpersonation, endImpersonation, switchLab, loading,
  }), [user, labSettings, labName, myLabs, impersonatingLab, login, logout, refreshUser, startImpersonation, endImpersonation, switchLab, loading]);

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
}

/** The signed-in user, lab settings and auth actions; only usable inside `AuthProvider`. */
export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
