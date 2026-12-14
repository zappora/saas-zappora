"""SF2 Architecture 2 — TypeScript monorepo codegen (Next.js web + Expo mobile).

Generates a Turborepo-style monorepo from Production IR:
  apps/web     — Next.js App Router (TypeScript, static export)
  apps/mobile  — Expo / React Native (TypeScript)
  packages/ui  — shared theme + components
  packages/domain — vertical role packs (fitness, beauty, business)
"""

from __future__ import annotations

import io
import json
import zipfile
from typing import Any, Dict, List, Optional, Tuple

# Vertical role labels aligned with production-domain-packs.js
_DOMAIN_PACKS: Dict[str, Dict[str, Any]] = {
    "fitness": {
        "roles": {
            "owner": {"label": "Gym Owner", "nav": ["dashboard", "members", "trainers", "analytics"]},
            "trainer": {"label": "Trainer", "nav": ["schedule", "clients", "workouts"]},
            "member": {"label": "Member", "nav": ["home", "book", "membership"]},
        },
        "publicNav": ["home", "classes", "pricing", "book", "contact"],
    },
    "beauty": {
        "roles": {
            "owner": {"label": "Salon Owner", "nav": ["dashboard", "stylists", "bookings", "analytics"]},
            "stylist": {"label": "Stylist", "nav": ["schedule", "clients", "services"]},
            "client": {"label": "Client", "nav": ["home", "book", "services"]},
        },
        "publicNav": ["home", "services", "pricing", "book", "contact"],
    },
    "food": {
        "roles": {
            "owner": {"label": "Restaurant Owner", "nav": ["dashboard", "menu", "orders", "analytics"]},
            "host": {"label": "Floor Staff", "nav": ["reservations", "orders", "kitchen"]},
            "guest": {"label": "Guest", "nav": ["menu", "reserve", "orders"]},
        },
        "publicNav": ["home", "menu", "pricing", "reserve", "contact"],
    },
    "retail": {
        "roles": {
            "owner": {"label": "Store Owner", "nav": ["dashboard", "catalog", "orders", "inventory"]},
            "associate": {"label": "Sales Associate", "nav": ["catalog", "orders", "customers"]},
            "shopper": {"label": "Customer", "nav": ["shop", "cart", "orders"]},
        },
        "publicNav": ["home", "shop", "pricing", "cart", "contact"],
    },
    "education": {
        "roles": {
            "owner": {"label": "Academy Owner", "nav": ["dashboard", "batches", "fees", "analytics"]},
            "instructor": {"label": "Instructor", "nav": ["classes", "students", "schedule"]},
            "student": {"label": "Student", "nav": ["courses", "enroll", "schedule"]},
        },
        "publicNav": ["home", "courses", "pricing", "enroll", "contact"],
    },
    "field": {
        "roles": {
            "owner": {"label": "Operations Manager", "nav": ["dashboard", "dispatch", "jobs", "analytics"]},
            "technician": {"label": "Technician", "nav": ["jobs", "route", "customers"]},
            "customer": {"label": "Customer", "nav": ["book", "track", "history"]},
        },
        "publicNav": ["home", "services", "pricing", "book", "contact"],
    },
    "real_estate": {
        "roles": {
            "owner": {"label": "Brokerage Owner", "nav": ["dashboard", "listings", "leads", "analytics"]},
            "agent": {"label": "Agent", "nav": ["listings", "visits", "leads"]},
            "buyer": {"label": "Buyer", "nav": ["search", "visits", "favourites"]},
        },
        "publicNav": ["home", "listings", "pricing", "visit", "contact"],
    },
    "business": {
        "roles": {
            "admin": {"label": "Admin", "nav": ["dashboard", "staff", "customers", "analytics"]},
            "staff": {"label": "Staff", "nav": ["schedule", "customers", "projects"]},
            "customer": {"label": "Client", "nav": ["portal", "book", "invoices"]},
        },
        "publicNav": ["home", "services", "pricing", "book", "contact"],
    },
    "default": {
        "roles": {
            "admin": {"label": "Admin", "nav": ["dashboard", "staff", "customers", "analytics"]},
            "staff": {"label": "Staff", "nav": ["schedule", "customers"]},
            "customer": {"label": "Customer", "nav": ["home", "book", "services"]},
        },
        "publicNav": ["home", "services", "pricing", "book", "contact"],
    },
}


def _vertical_key(vertical: str) -> str:
    v = (vertical or "default").lower()
    if "fitness" in v or "gym" in v or "yoga" in v:
        return "fitness"
    if "beauty" in v or "salon" in v or "spa" in v or "wellness" in v:
        return "beauty"
    if "food" in v or "restaurant" in v or "cafe" in v or "kitchen" in v:
        return "food"
    if "retail" in v or "shop" in v or "store" in v or "commerce" in v:
        return "retail"
    if "education" in v or "school" in v or "academy" in v or "coaching" in v:
        return "education"
    if "field" in v or "plumber" in v or "technician" in v or "hvac" in v:
        return "field"
    if "real" in v or "property" in v or "realtor" in v or "rera" in v:
        return "real_estate"
    if "business" in v or "consult" in v or "professional" in v or "agency" in v:
        return "business"
    return "default"


def business_text(project: Dict[str, Any]) -> str:
    """Text used to detect the sub-vertical: what the owner wrote, not the broad category label."""
    return " ".join(
        str(v or "")
        for v in (project.get("prompt"), project.get("appName"), project.get("subVertical"), project.get("selectedTemplate"))
    )


def _role_aliases(vertical_key: str) -> Dict[str, str]:
    """API roles are normalized (auth_rbac.normalize_role) to admin/trainer/customer; map back to domain roles."""
    keys = list(_DOMAIN_PACKS[vertical_key]["roles"])
    return dict(zip(("admin", "trainer", "customer"), keys))


def build_tenant_web_config(
    ir: Dict[str, Any],
    tenant_config: Dict[str, Any],
    project: Dict[str, Any],
) -> Dict[str, Any]:
    """Per-tenant /config.json for the prebuilt tenant-web shell. Must match tenant-web/lib/config.ts.

    Browser-public: never include API keys, passwords or secrets.
    """
    from services.html_completeness import _branding_context
    from services.runtime_config import build_client_runtime_config
    from sf2.web_modules import build_copy, build_design, detect_subvertical, get_profile, resolve_modules

    app_name = ir.get("appName") or project.get("appName") or "App"
    vertical_key = _vertical_key(ir.get("vertical") or tenant_config.get("vertical") or "default")
    runtime = build_client_runtime_config(tenant_config=tenant_config, app_name=app_name, project=project)
    branding = _branding_context(project, {**tenant_config, "appName": app_name})
    tenant_id = runtime.get("tenantId") or tenant_config.get("tenantId") or ""
    subvertical = detect_subvertical(vertical_key, business_text(project))
    profile = get_profile(vertical_key, subvertical)
    brief = ir.get("webBrief") or {}
    colors = (ir.get("designTokens") or {}).get("colors") or {}
    features = list(runtime.get("features") or [])
    return {
        "configVersion": 2,
        "appName": runtime.get("appName") or app_name,
        "tenantId": tenant_id,
        "apiUrl": runtime.get("apiUrl") or "",
        "vertical": vertical_key,
        "subvertical": subvertical,
        "modules": resolve_modules(features),
        "domainPack": _DOMAIN_PACKS[vertical_key],
        "roleAliases": _role_aliases(vertical_key),
        "labels": profile["labels"],
        "design": build_design(tenant_id or app_name, profile, brief.get("design"), _primary_color(ir, project)),
        "theme": {
            "accent": colors.get("accent", "#f59e0b"),
        },
        "copy": build_copy(app_name, str(branding.get("city") or ""), profile, brief.get("copy")),
        "business": {k: str(branding.get(k) or "") for k in ("phone", "email", "address", "city", "whatsapp")},
        "auth": {
            "oauthProviders": runtime.get("oauthProviders") or [],
            "cognitoDomain": runtime.get("cognitoDomain") or "",
            "cognitoClientId": runtime.get("cognitoClientId") or "",
            "cognitoRegion": runtime.get("cognitoRegion") or "us-east-1",
        },
        "payments": {"razorpayKeyId": runtime.get("razorpayKeyId") or "", "currency": "INR"},
        "features": features,
    }


def _primary_color(ir: Dict[str, Any], project: Dict[str, Any]) -> str:
    tokens = ir.get("designTokens") or {}
    colors = tokens.get("colors") or {}
    return (
        colors.get("primary")
        or project.get("color")
        or project.get("brandColor")
        or "#7c3aed"
    )


def _domain_pack_ts(vertical_key: str) -> str:
    pack = _DOMAIN_PACKS[vertical_key]
    return f"""// Auto-generated domain pack — vertical: {vertical_key}
export type RoleId = {json.dumps(list(pack["roles"].keys()))};

export const domainPack = {json.dumps(pack, indent=2)} as const;

export function roleNav(role: RoleId): string[] {{
  return domainPack.roles[role]?.nav ?? domainPack.roles[Object.keys(domainPack.roles)[0] as RoleId].nav;
}}

export const publicNav = domainPack.publicNav;
"""


def _theme_ts(primary: str, ir: Dict[str, Any]) -> str:
    tokens = ir.get("designTokens") or {}
    typography = tokens.get("typography") or {}
    return f"""// Auto-generated design tokens
export const theme = {{
  colors: {{
    primary: "{primary}",
    primaryLight: "{tokens.get('colors', {}).get('primaryLight', '#a78bfa')}",
    primaryDark: "{tokens.get('colors', {}).get('primaryDark', '#5b21b6')}",
    surface: "{tokens.get('colors', {}).get('surface', '#faf5ff')}",
    background: "{tokens.get('colors', {}).get('background', '#ffffff')}",
    accent: "{tokens.get('colors', {}).get('accent', '#f59e0b')}",
  }},
  typography: {json.dumps(typography, indent=2)},
  currency: "INR",
  locale: "en-IN",
}};
"""


def _api_client_ts(api_url: str, api_key: str) -> str:
    return f"""const API_URL = process.env.NEXT_PUBLIC_API_URL || "{api_url}";
const API_KEY = process.env.NEXT_PUBLIC_API_KEY || "{api_key}";

export async function fetchServices() {{
  const res = await fetch(`${{API_URL}}/services`);
  if (!res.ok) throw new Error("Failed to load services");
  const data = await res.json();
  return data.services || [];
}}

export async function fetchBookings(token?: string) {{
  const headers: Record<string, string> = {{ "X-Tenant-Api-Key": API_KEY }};
  if (token) headers["Authorization"] = `Bearer ${{token}}`;
  const res = await fetch(`${{API_URL}}/bookings`, {{ headers }});
  if (!res.ok) throw new Error("Failed to load bookings");
  const data = await res.json();
  return data.bookings || [];
}}

export {{ API_URL, API_KEY }};
"""


def _next_layout_tsx(app_name: str, primary: str) -> str:
    return f"""import type {{ Metadata }} from "next";
import "./globals.css";

export const metadata: Metadata = {{
  title: "{app_name}",
  description: "{app_name} — book services, view pricing, manage your account",
}};

export default function RootLayout({{ children }}: {{ children: React.ReactNode }}) {{
  return (
    <html lang="en">
      <body style={{{{ "--brand": "{primary}" }} as React.CSSProperties}}>{{children}}</body>
    </html>
  );
}}
"""


def _next_page_tsx(app_name: str, vertical_key: str, screens: List[str]) -> str:
    sections = ", ".join(f'"{s}"' for s in screens[:6])
    return f"""import {{ theme }} from "@zappora/ui";
import {{ publicNav }} from "@zappora/domain";
import {{ fetchServices }} from "../lib/api";

export default async function HomePage() {{
  let services: Array<{{ id?: string; name: string; price?: number }}> = [];
  try {{
    services = await fetchServices();
  }} catch {{
    services = [];
  }}

  return (
    <main className="page">
      <header className="header">
        <h1>{app_name}</h1>
        <nav>
          {{publicNav.map((item) => (
            <a key={{item}} href={{`#${{item}}`}}>{{item}}</a>
          ))}}
        </nav>
        <button type="button" data-zp-action="book">Book Now</button>
        <button type="button" data-zp-action="login">Staff Login</button>
      </header>

      <section id="hero" className="hero">
        <h2>Welcome to {app_name}</h2>
        <p>Book appointments, view services, and manage your membership — built for Indian SMBs.</p>
        <button type="button" data-zp-action="book" className="cta">Book Appointment</button>
      </section>

      <section id="services" className="section">
        <h2>Our Services</h2>
        <ul>
          {{services.slice(0, 8).map((svc) => (
            <li key={{svc.id || svc.name}}>
              {{svc.name}} — ₹{{svc.price ?? "—"}}
            </li>
          ))}}
        </ul>
      </section>

      <section id="pricing" className="section">
        <h2>Membership Plans</h2>
        <div className="plans">
          {{["starter", "pro", "enterprise"].map((plan) => (
            <article key={{plan}} className="plan">
              <h3>{{plan}}</h3>
              <button type="button" data-zp-plan-id={{plan}} data-zp-action="plan-select">
                Choose {{plan}}
              </button>
            </article>
          ))}}
        </div>
      </section>

      <footer id="contact" className="footer">
        <p>© {{new Date().getFullYear()}} {app_name}. GST applicable. UPI & Razorpay accepted.</p>
      </footer>

      <script
        type="application/json"
        id="zappora-screens"
        dangerouslySetInnerHTML={{{{ __html: JSON.stringify([{sections}]) }}}}
      />
    </main>
  );
}}
"""


def _next_globals_css(primary: str) -> str:
    return f""":root {{
  --brand: {primary};
  --surface: #faf5ff;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: system-ui, sans-serif; background: #fff; color: #0f172a; }}
.page {{ max-width: 960px; margin: 0 auto; padding: 1rem; }}
.header {{ display: flex; flex-wrap: wrap; gap: 0.75rem; align-items: center; margin-bottom: 2rem; }}
.header h1 {{ color: var(--brand); margin: 0; flex: 1; }}
.header nav a {{ margin-right: 0.75rem; color: #475569; text-decoration: none; }}
.cta, .header button {{ background: var(--brand); color: #fff; border: none; padding: 0.5rem 1rem; border-radius: 0.5rem; cursor: pointer; }}
.hero {{ padding: 2rem 0; }}
.section {{ margin: 2rem 0; }}
.plans {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 1rem; }}
.plan {{ border: 1px solid #e2e8f0; border-radius: 0.75rem; padding: 1rem; }}
.footer {{ margin-top: 3rem; padding-top: 1rem; border-top: 1px solid #e2e8f0; color: #64748b; font-size: 0.875rem; }}
"""


MOBILE_APP_TSX_TEMPLATE = """import { useEffect, useState, useCallback } from "react";
import {
  SafeAreaView, Text, FlatList, StyleSheet, RefreshControl,
  ActivityIndicator, TouchableOpacity, ScrollView,
} from "react-native";
import Constants from "expo-constants";
import { theme } from "@zappora/ui";
import { publicNav, domainPack } from "@zappora/domain";

const extra = Constants.expoConfig?.extra || {};
const API_URL = extra.apiUrl || "%(apiUrl)s";
const API_KEY = extra.apiKey || "%(apiKey)s";

export default function App() {
  const [services, setServices] = useState([]);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState("home");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetch(`${API_URL}/services`);
      const data = await res.json();
      setServices(data.services || []);
    } catch {
      setServices([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  return (
    <SafeAreaView style={styles.container}>
      <Text style={[styles.title, { color: theme.colors.primary }]}>%(name)s</Text>
      <Text style={styles.subtitle}>React Native · Expo · TypeScript</Text>
      <ScrollView horizontal style={styles.tabs}>
        {publicNav.map((item) => (
          <TouchableOpacity key={item} onPress={() => setTab(item)} style={styles.tab}>
            <Text style={tab === item ? styles.tabActive : undefined}>{item}</Text>
          </TouchableOpacity>
        ))}
      </ScrollView>
      {loading ? <ActivityIndicator color={theme.colors.primary} /> : null}
      <FlatList
        data={services}
        keyExtractor={(item) => String(item.id || item.name)}
        refreshControl={<RefreshControl refreshing={loading} onRefresh={load} />}
        renderItem={({ item }) => (
          <Text style={styles.row}>{item.name} — ₹{item.price ?? "—"}</Text>
        )}
      />
      <Text style={styles.meta}>Vertical: %(vertical)s · Roles: {Object.keys(domainPack.roles).join(", ")}</Text>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, padding: 16, backgroundColor: "#fff" },
  title: { fontSize: 24, fontWeight: "700" },
  subtitle: { color: "#64748b", marginBottom: 12 },
  tabs: { marginBottom: 12 },
  tab: { marginRight: 12, padding: 8 },
  tabActive: { fontWeight: "700", color: "%(primary)s" },
  row: { paddingVertical: 8, fontSize: 16 },
  meta: { marginTop: 12, color: "#94a3b8", fontSize: 12 },
});
"""


def _mobile_app_tsx(app_name: str, api_url: str, api_key: str, primary: str, vertical_key: str) -> str:
    return MOBILE_APP_TSX_TEMPLATE % {
        "name": app_name.replace("%", "%%"),
        "apiUrl": api_url.replace("%", "%%"),
        "apiKey": api_key.replace("%", "%%"),
        "primary": primary,
        "vertical": vertical_key,
    }


def _static_export_html(app_name: str, primary: str, screens: List[str], api_url: str) -> str:
    nav_items = "".join(f'<a href="#{s}">{s.title()}</a>' for s in screens[:6])
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>{app_name}</title>
  <style>
    :root {{ --brand: {primary}; }}
    body {{ font-family: system-ui, sans-serif; margin: 0; color: #0f172a; }}
    header, section, footer {{ max-width: 960px; margin: 0 auto; padding: 1rem; }}
    header {{ display: flex; flex-wrap: wrap; gap: 0.75rem; align-items: center; }}
    h1 {{ color: var(--brand); margin: 0; flex: 1; }}
    nav a {{ margin-right: 0.75rem; color: #475569; text-decoration: none; }}
    .cta {{ background: var(--brand); color: #fff; border: none; padding: 0.5rem 1rem; border-radius: 0.5rem; cursor: pointer; }}
    footer {{ color: #64748b; font-size: 0.875rem; border-top: 1px solid #e2e8f0; }}
  </style>
</head>
<body>
  <header>
    <h1>{app_name}</h1>
    <nav>{nav_items}</nav>
    <button type="button" class="cta" data-zp-action="book">Book Now</button>
    <button type="button" data-zp-action="login">Staff Login</button>
  </header>
  <section id="hero">
    <h2>Welcome to {app_name}</h2>
    <p>Next.js static export · TypeScript monorepo · API: {api_url}</p>
    <button type="button" class="cta" data-zp-action="book">Book Appointment</button>
  </section>
  <section id="services"><h2>Services</h2><p data-zp-bind="services">Loading…</p></section>
  <section id="pricing"><h2>Plans</h2>
    <button data-zp-plan-id="starter" data-zp-action="plan-select">Starter</button>
    <button data-zp-plan-id="pro" data-zp-action="plan-select">Pro</button>
    <button data-zp-plan-id="enterprise" data-zp-action="plan-select">Enterprise</button>
  </section>
  <footer id="contact"><p>© {app_name}. GST · UPI · Razorpay</p></footer>
</body>
</html>"""


def _monorepo_files(
    ir: Dict[str, Any],
    tenant_config: Dict[str, Any],
    project: Dict[str, Any],
) -> Dict[str, str]:
    """Return path → file content for the full monorepo."""
    app_name = ir.get("appName", "App")
    identity = ir.get("identity") or {}
    slug = identity.get("appSlug", "app")
    vertical_key = _vertical_key(ir.get("vertical", "default"))
    primary = _primary_color(ir, project)
    screens = ir.get("screens") or ["home", "services", "booking", "contact"]
    api_url = tenant_config.get("apiUrl", "")
    api_key = tenant_config.get("apiKey", "")

    root_pkg = {
        "name": f"@zappora/{slug}",
        "private": True,
        "workspaces": ["apps/*", "packages/*"],
        "scripts": {
            "dev": "turbo run dev",
            "build": "turbo run build",
            "lint": "turbo run lint",
        },
        "devDependencies": {"turbo": "^2.0.0", "typescript": "^5.4.0"},
    }

    web_pkg = {
        "name": "@zappora/web",
        "private": True,
        "scripts": {"dev": "next dev", "build": "next build", "start": "next start"},
        "dependencies": {
            "next": "^14.2.0",
            "react": "^18.3.0",
            "react-dom": "^18.3.0",
            "@zappora/ui": "*",
            "@zappora/domain": "*",
        },
        "devDependencies": {"typescript": "^5.4.0", "@types/react": "^18.3.0", "@types/node": "^20.0.0"},
    }

    mobile_pkg = {
        "name": "@zappora/mobile",
        "private": True,
        "main": "App.tsx",
        "scripts": {"start": "expo start", "android": "expo run:android", "ios": "expo run:ios"},
        "dependencies": {
            "expo": "~51.0.0",
            "react": "18.2.0",
            "react-native": "0.74.0",
            "expo-constants": "~16.0.0",
            "@zappora/ui": "*",
            "@zappora/domain": "*",
        },
        "devDependencies": {"typescript": "^5.4.0", "@types/react": "~18.2.0"},
    }

    files: Dict[str, str] = {
        "package.json": json.dumps(root_pkg, indent=2),
        "turbo.json": json.dumps(
            {
                "$schema": "https://turbo.build/schema.json",
                "pipeline": {
                    "build": {"dependsOn": ["^build"], "outputs": [".next/**", "!.next/cache/**", "out/**"]},
                    "dev": {"cache": False, "persistent": True},
                    "lint": {},
                },
            },
            indent=2,
        ),
        "tsconfig.base.json": json.dumps(
            {
                "compilerOptions": {
                    "target": "ES2020",
                    "module": "ESNext",
                    "moduleResolution": "bundler",
                    "strict": True,
                    "jsx": "preserve",
                    "esModuleInterop": True,
                    "skipLibCheck": True,
                },
            },
            indent=2,
        ),
        "packages/ui/package.json": json.dumps(
            {"name": "@zappora/ui", "version": "1.0.0", "main": "src/index.ts", "types": "src/index.ts"},
            indent=2,
        ),
        "packages/ui/src/index.ts": 'export { theme } from "./theme";\nexport { Button, Card, SectionHeader } from "./components";\n',
        "packages/ui/src/components.tsx": """import React from "react";
import { theme } from "./theme";

export function Button({ children, onClick, variant = "primary" }: {
  children: React.ReactNode;
  onClick?: () => void;
  variant?: "primary" | "secondary";
}) {
  const bg = variant === "primary" ? theme.colors.primary : "transparent";
  const color = variant === "primary" ? "#fff" : theme.colors.primary;
  return (
    <button
      type="button"
      onClick={onClick}
      style={{
        background: bg,
        color,
        border: "1px solid " + theme.colors.primary,
        borderRadius: 12,
        padding: "10px 18px",
        fontWeight: 600,
        cursor: "pointer",
      }}
    >
      {children}
    </button>
  );
}

export function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <article style={{ border: "1px solid #e2e8f0", borderRadius: 16, padding: 20, background: "#fff" }}>
      <h3 style={{ margin: "0 0 8px", color: theme.colors.primaryDark }}>{title}</h3>
      {children}
    </article>
  );
}

export function SectionHeader({ title, subtitle }: { title: string; subtitle?: string }) {
  return (
    <header style={{ marginBottom: 24 }}>
      <h2 style={{ fontSize: 28, margin: 0, color: "#0f172a" }}>{title}</h2>
      {subtitle ? <p style={{ color: "#64748b", marginTop: 8 }}>{subtitle}</p> : null}
    </header>
  );
}
""",
        "packages/ui/src/theme.ts": _theme_ts(primary, ir),
        "packages/domain/package.json": json.dumps(
            {"name": "@zappora/domain", "version": "1.0.0", "main": "src/index.ts", "types": "src/index.ts"},
            indent=2,
        ),
        "packages/domain/src/index.ts": 'export { domainPack, publicNav, roleNav } from "./pack";\nexport type { RoleId } from "./pack";\n',
        "packages/domain/src/pack.ts": _domain_pack_ts(vertical_key),
        "apps/web/package.json": json.dumps(web_pkg, indent=2),
        "apps/web/next.config.js": (
            "/** @type {import('next').NextConfig} */\n"
            "module.exports = { output: 'export', images: { unoptimized: true } };\n"
        ),
        "apps/web/tsconfig.json": json.dumps(
            {
                "extends": "../../tsconfig.base.json",
                "compilerOptions": {"plugins": [{"name": "next"}], "paths": {
                    "@zappora/ui": ["../../packages/ui/src"],
                    "@zappora/domain": ["../../packages/domain/src"],
                }},
                "include": ["**/*.ts", "**/*.tsx"],
            },
            indent=2,
        ),
        "apps/web/app/layout.tsx": _next_layout_tsx(app_name, primary),
        "apps/web/app/page.tsx": _next_page_tsx(app_name, vertical_key, screens),
        "apps/web/app/globals.css": _next_globals_css(primary),
        "apps/web/lib/api.ts": _api_client_ts(api_url, api_key),
        "apps/mobile/package.json": json.dumps(mobile_pkg, indent=2),
        "apps/mobile/App.tsx": _mobile_app_tsx(app_name, api_url, api_key, primary, vertical_key),
        "apps/mobile/tsconfig.json": json.dumps(
            {
                "extends": "../../tsconfig.base.json",
                "compilerOptions": {"jsx": "react-native", "paths": {
                    "@zappora/ui": ["../../packages/ui/src"],
                    "@zappora/domain": ["../../packages/domain/src"],
                }},
            },
            indent=2,
        ),
        "zappora-ir.json": json.dumps(
            {"irVersion": ir.get("irVersion"), "projectId": ir.get("projectId"), "vertical": vertical_key, "screens": screens},
            indent=2,
        ),
        "README.md": (
            f"# {app_name} — Zappora SF2 Architecture 2\n\n"
            "TypeScript monorepo: Next.js (web) + Expo (mobile).\n\n"
            "```bash\nnpm install\nnpm run build   # turbo build\n"
            "cd apps/web && npm run dev\n"
            "cd apps/mobile && npx expo start\n```\n"
        ),
    }
    return files


def _zip_files(files: Dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    return buffer.getvalue()


def build_static_web_zip(
    ir: Dict[str, Any],
    tenant_config: Dict[str, Any],
    project: Dict[str, Any],
    *,
    production_html: str = "",
) -> Tuple[bytes, str]:
    """Pre-rendered Next.js static export (out/) — prefer Bedrock creative HTML, template as fallback."""
    from services.html_completeness import _branding_context, finalize_production_html
    from services.production_vertical_templates import build_vertical_marketing_page, needs_industry_template

    branding = _branding_context(project, tenant_config)
    branding["vertical"] = ir.get("vertical") or tenant_config.get("vertical") or ""
    candidate = (production_html or project.get("production_html") or "").strip()
    use_template, _ = needs_industry_template(candidate)
    if candidate and not use_template:
        html = finalize_production_html(
            candidate,
            project=project,
            tenant_config=tenant_config,
            live_url=project.get("liveUrl") or "",
        )
    else:
        html = build_vertical_marketing_page(branding)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("index.html", html)
        archive.writestr(
            "_next/static/chunks/manifest.json",
            json.dumps({"framework": "nextjs", "export": True, "architecture": 2, "language": "typescript"}),
        )
        archive.writestr(
            "out/README.txt",
            "Next.js static export placeholder — source monorepo in monorepo/source.zip on S3.\n",
        )
    return buffer.getvalue(), html


def generate_monorepo(
    ir: Dict[str, Any],
    tenant_config: Dict[str, Any],
    project: Dict[str, Any],
    *,
    production_html: str = "",
) -> Dict[str, Any]:
    """
    Generate Architecture 2 monorepo artifacts.

    Returns:
        sourceZip: full Turborepo source
        staticWebZip: pre-built out/ for Amplify
        staticHtml: index.html for quality gate / S3 fallback
        mobileAppTsx: Expo App.tsx from monorepo
    """
    from sf2.native_mobile_codegen import build_kotlin_android_zip, build_swift_ios_zip

    files = _monorepo_files(ir, tenant_config, project)
    static_zip, static_html = build_static_web_zip(
        ir,
        tenant_config,
        project,
        production_html=production_html or project.get("production_html") or "",
    )
    kotlin_zip = build_kotlin_android_zip(ir, tenant_config, project)
    swift_zip = build_swift_ios_zip(ir, tenant_config, project)

    return {
        "architectureVersion": 2,
        "architectureName": "typescript-nextjs-expo",
        "sourceZip": _zip_files(files),
        "staticWebZip": static_zip,
        "staticHtml": static_html,
        "webConfig": build_tenant_web_config(ir, tenant_config, project),
        "mobileAppTsx": files["apps/mobile/App.tsx"],
        "kotlinAndroidZip": kotlin_zip,
        "swiftIosZip": swift_zip,
        "fileCount": len(files),
        "packages": [
            "packages/ui",
            "packages/domain",
            "apps/web",
            "apps/mobile",
            "apps/android-native",
            "apps/ios-native",
        ],
        "webFramework": "nextjs",
        "webLanguage": "typescript",
        "mobileFramework": "react-native",
        "mobileToolchain": "expo",
        "androidNative": "kotlin",
        "iosNative": "swift",
    }
