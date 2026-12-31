"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError, createApi, type Api } from "@/lib/api";
import { loadConfig, loadSite, mergeSite, type TenantConfig } from "@/lib/config";
import { clearSession, getSession, setSession, type Session } from "@/lib/session";

type AppState = {
  config: TenantConfig;
  api: Api;
  session: Session | null;
  signIn: (session: Session) => void;
  signOut: () => void;
  /** Re-read owner edits after the Website editor saves. */
  refreshSite: () => Promise<void>;
};

const AppContext = createContext<AppState | null>(null);

export function useApp(): AppState {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp must be used inside AppProvider");
  return ctx;
}

function applyDesign(config: TenantConfig): void {
  const root = document.documentElement;
  const d = config.design;
  root.dataset.layout = d.layout;
  root.dataset.type = d.typography;
  root.dataset.shape = d.shape;
  root.dataset.tone = d.tone;
  root.dataset.density = d.density;
  root.dataset.cards = d.cards;
  root.style.setProperty("--brand", d.primary);
  root.style.setProperty("--accent", config.theme.accent);
  document.title = config.copy.tagline || config.appName;
}

export function AppProvider({ children }: { children: ReactNode }) {
  const [base, setBase] = useState<TenantConfig | null>(null);
  const [config, setConfig] = useState<TenantConfig | null>(null);
  const [error, setError] = useState("");
  const [session, setSessionState] = useState<Session | null>(null);

  useEffect(() => {
    setSessionState(getSession());
    loadConfig()
      .then(async (c) => {
        setBase(c);
        setConfig(mergeSite(c, await loadSite(c.apiUrl)));
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    if (config) applyDesign(config);
  }, [config]);
  // Once per page load, ask the server who this is: keeps the badge's name/role current and ends dead sessions.
  const checked = useRef(false);
  useEffect(() => {
    if (!config || !session || checked.current) return;
    checked.current = true;
    createApi(config.apiUrl).me().then((me) => {
      const next = { ...session, name: me.name || session.name, email: me.email, role: me.role, userRef: me.userRef, provider: me.provider };
      if (JSON.stringify(next) !== JSON.stringify(session)) {
        setSession(next);
        setSessionState(next);
      }
    }).catch((err: unknown) => {
      if (err instanceof ApiError && err.status === 401) {
        clearSession();
        setSessionState(null);
      }
    });
  }, [config, session]);

  const signIn = useCallback((s: Session) => {
    setSession(s);
    setSessionState(s);
  }, []);
  const signOut = useCallback(() => {
    // Ends the server session first: the request reads the token before it is cleared below.
    if (config) void createApi(config.apiUrl).logout().catch(() => undefined);
    clearSession();
    setSessionState(null);
  }, [config]);
  const refreshSite = useCallback(async () => {
    if (base) setConfig(mergeSite(base, await loadSite(base.apiUrl)));
  }, [base]);

  const value = useMemo(
    () => (config ? { config, api: createApi(config.apiUrl), session, signIn, signOut, refreshSite } : null),
    [config, session, signIn, signOut, refreshSite],
  );

  if (error) return <main className="container notice" role="alert">{error}</main>;
  if (!value) return <main className="container notice" aria-busy="true">Loading…</main>;
  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}
