// What the account badge shows. Everything domain-specific comes from the app's config (labels, enabled modules,
// role labels), so the same badge serves salons, gyms, clinics, shops and so on without per-domain code.
import { hasModule, type TenantConfig } from "./config";
import { isStaff, type Session } from "./session";

export type MenuItem = { href: string; label: string };

/** "Rohan Payghan" -> "RP", "owner@shop.com" -> "OS". */
export function initials(session: Pick<Session, "name" | "email">): string {
  const parts = (session.name || session.email || "?").trim().split(/[\s@._-]+/).filter(Boolean);
  return ((parts[0]?.[0] || "?") + (parts.length > 1 ? parts[1][0] : "")).toUpperCase();
}

/** Links for the signed-in person. Staff get their dashboard first; labels follow the domain's wording. */
export function buildAccountMenu(config: TenantConfig, session: Session): MenuItem[] {
  const items: MenuItem[] = [];
  if (isStaff(session)) items.push({ href: "/admin/", label: "Dashboard" });
  if (hasModule(config, "booking")) items.push({ href: "/account/", label: `My ${config.labels.bookingSingular.toLowerCase()}s` });
  if (hasModule(config, "packages")) items.push({ href: "/packages/", label: config.labels.packagesTitle });
  if (hasModule(config, "account")) items.push({ href: "/account/settings/", label: "Settings" });
  return items;
}
