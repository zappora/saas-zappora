// Per-tenant config, written to /config.json at deploy time by build_tenant_web_config() in
// zappora-backend/sf2/monorepo_codegen.py. Keep both shapes in sync. Never holds secrets.
// At runtime, the owner-editable `site` block from GET {apiUrl}/config is merged on top (mergeSite).

export type RoleDef = { label: string; nav: string[] };
export type Section = "highlights" | "services" | "packages" | "team" | "reviews" | "gallery" | "about" | "faq" | "location";
export type ModuleId =
  | "services" | "booking" | "packages" | "team" | "reviews" | "location" | "account"
  | "admin_bookings" | "admin_customers" | "admin_analytics" | "admin_reviews" | "admin_website";

export type Design = {
  layout: "split" | "centered" | "editorial" | "banner";
  typography: "modern" | "elegant" | "bold" | "friendly";
  shape: "sharp" | "soft" | "round";
  tone: "light" | "warm" | "dark";
  density: "airy" | "compact";
  cards: "outline" | "elevated" | "filled";
  sectionOrder: Section[];
  primary: string;
};

export type Copy = {
  heroTitle: string;
  heroSubtitle: string;
  tagline: string;
  about: string;
  highlights: string[];
  faq: { q: string; a: string }[];
};

export type TenantConfig = {
  configVersion: number;
  appName: string;
  tenantId: string;
  apiUrl: string;
  vertical: string;
  subvertical: string;
  modules: ModuleId[];
  domainPack: { roles: Record<string, RoleDef>; publicNav: string[] };
  roleAliases: Record<string, string>;
  labels: { staffSingular: string; staffPlural: string; bookingSingular: string; catalogTitle: string; packagesTitle: string };
  design: Design;
  theme: { accent: string };
  copy: Copy;
  business: { phone: string; email: string; address: string; city: string; whatsapp: string };
  auth: { oauthProviders: string[]; cognitoDomain: string; cognitoClientId: string; cognitoRegion: string };
  payments: { razorpayKeyId: string; currency: string };
  features: string[];
  media?: { heroImageUrl: string; logoUrl: string; galleryImages: string[] };
};

export type Site = {
  design?: Partial<Design>;
  copy?: Partial<Copy>;
  heroImageUrl?: string;
  logoUrl?: string;
  galleryImages?: string[];
};

export async function loadConfig(): Promise<TenantConfig> {
  const res = await fetch("/config.json", { cache: "no-store" });
  if (!res.ok) throw new Error("App configuration could not be loaded.");
  const config = (await res.json()) as TenantConfig;
  if (!config.apiUrl || !config.tenantId) throw new Error("App configuration is incomplete.");
  return config;
}

/** Live owner edits. The API validates values (tenant_runtime/site_design.py); failure keeps the deployed config. */
export async function loadSite(apiUrl: string): Promise<Site> {
  try {
    const res = await fetch(`${apiUrl.replace(/\/+$/, "")}/config`, { cache: "no-store" });
    if (!res.ok) return {};
    return ((await res.json()) as { site?: Site }).site || {};
  } catch {
    return {};
  }
}

export function mergeSite(config: TenantConfig, site: Site): TenantConfig {
  return {
    ...config,
    design: { ...config.design, ...(site.design || {}) },
    copy: { ...config.copy, ...(site.copy || {}) },
    media: {
      heroImageUrl: site.heroImageUrl || "",
      logoUrl: site.logoUrl || "",
      galleryImages: site.galleryImages || [],
    },
  };
}

export function hasModule(config: TenantConfig, id: ModuleId): boolean {
  return config.modules.includes(id);
}

/** Domain label for an API role (the API normalizes roles to admin/trainer/customer). */
export function roleLabel(config: TenantConfig, role: string): string {
  const key = config.roleAliases[role] || role;
  return config.domainPack.roles[key]?.label || role;
}
