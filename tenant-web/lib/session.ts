// shortcut: tokens live in sessionStorage (cleared when the tab closes), so XSS on this origin could read them.
// Upgrade to a refresh flow with short-lived tokens when M4 hardening lands.

export type Session = { accessToken: string; email: string; name: string; role: string; userRef?: string; provider?: string };

const KEY = "zp_session";

export function getSession(): Session | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage.getItem(KEY);
    const session = raw ? (JSON.parse(raw) as Session) : null;
    return session && session.accessToken ? session : null;
  } catch {
    return null;
  }
}

export function setSession(session: Session): void {
  window.sessionStorage.setItem(KEY, JSON.stringify(session));
}

export function clearSession(): void {
  window.sessionStorage.removeItem(KEY);
}

const STAFF_ROLES = ["owner", "admin", "staff", "trainer", "stylist"];

export function isStaff(session: Session | null): boolean {
  return !!session && STAFF_ROLES.includes(session.role.toLowerCase());
}
