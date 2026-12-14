# Production Web App Generation Plan

Status: approved to start M0. First deploy is held until M0 to M2 pass local tests.

## Decisions

- Scope: Beauty and Fitness first, both on the Appointment engine.
- Pages: deterministic Next.js templates. Bedrock supplies copy, theme and seed data only.
- Payments: each tenant uses its own Razorpay keys (stored in Secrets Manager, never in DynamoDB items or code).

## Problem

The production site matched the SF1 preview (about 95% word and CSS-class overlap in deployment `pay-y_UBXVklbHQUc9SK`).
Cause: the production stage asks the model for the same single marketing page as the preview, and the Next.js app
(`sf2/monorepo_codegen.py`) is one `page.tsx` that embeds that HTML. Login, booking, portal and admin depend on
injected browser scripts (`data-zp-action`), not on real routes.

## Web build decision: prebuilt app shell (Option A)

Finding: the generated Next.js source was never built. Amplify served only `index.html`, and the generated
`lib/api.ts` put the tenant `apiKey` in the browser bundle.

Decision: one Next.js app (`tenant-web/`) lives in the repo and is built once (`next build`, static export).
Each tenant deploy zips the prebuilt `out/` plus a per-tenant `config.json` (domain pack, theme, copy, API URL,
Cognito IDs). No per-tenant build, no CodeBuild, no new AWS resources. Per-domain differences come from config.

## Engines

| Engine | Flow | Domains |
|---|---|---|
| Appointment | service, staff, slot, pay, confirm | Beauty, Fitness, Education (trial), Real Estate (visits), Business |
| Commerce | catalog, cart, pay, fulfil | Retail, Food |
| Job / Dispatch | request, quote, assign, track, invoice | Field Services |

## Target routes (per tenant)

| Route | Purpose | Access |
|---|---|---|
| `/` | Marketing home from template and copy slots | Public |
| `/services`, `/book` | Service, staff, slot, pay wizard | Public (pay needs login) |
| `/packages` | Memberships and packages, Razorpay checkout | Browse public, buy needs login |
| `/auth` | Sign-in, customer sign-up, Google OAuth | Public |
| `/account` | Bookings, profile, photo, settings | Customer |
| `/admin` | Bookings, customers, staff, services, analytics, payments | Owner and staff (RBAC) |

All routes call the tenant API with Bearer tokens. No `apiKey` in the browser.

## Milestones

- M0 Shared foundation (Beauty as test case): `packages/ui` components, typed API client in `packages/domain`,
  route templates in `monorepo_codegen.py`, domain config object driving labels, nav and roles.
- M1 Appointment engine, Beauty: staff, hours, slots, reschedule, add-ons, patch-test consent, packages.
- M2 Per-tenant payments: Secrets Manager keys, per-tenant webhook secret and HMAC, block `rzp_test_*` in strict mode,
  GST invoice, refunds.
- M3 Fitness on the same engine: class capacity and waitlist, recurring memberships, session credits, QR check-in.
- M4 Notifications and gates: real WhatsApp and SES, extend `production_e2e_gate.py`, fail stage on preview-copy output.
- M5 Web wrap-up, then Commerce engine and mobile reuse of `packages/domain`.

## Bedrock scope

Copy slots, theme tokens and schema-validated seed data only. Pages, auth, booking and payments are fixed code.

## Approvals and cost

- No deploy, Lambda, Secrets Manager, IAM or Step Functions change without explicit approval (`change-management`).
- Secrets Manager: about $0.40 per secret per month plus $0.05 per 10k API calls. At 100 tenants about $40 a month,
  reducible by caching keys in the Lambda. Requires approval before creation.
- `package-distributed/` holds copies of stage code; sync changes there before any stage Lambda redeploy.

## Reusable modules and per-tenant design

- **Modules** (`sf2/web_modules.py` `MODULES`): services, booking, packages, team, location, account,
  admin_bookings, admin_customers, admin_analytics, admin_website. Each maps to a plan feature (or none).
  `resolve_modules(features)` switches them on; the shell hides nav, pages, sections and admin tabs for off modules.
  The tenant API still enforces plan gates and RBAC.
- **Sub-vertical profiles** (`PROFILES`): beauty = barber, bridal, nail, salon, spa; fitness = yoga, crossfit,
  dance, gym; other verticals use `general`. A profile sets labels (staff, booking, catalog, packages),
  home section order, design defaults and fallback copy. Detected from the owner's prompt/name, not the category.
- **Design** (`tenant_runtime/site_design.py` `DESIGN_OPTIONS`): layout, typography, shape, tone, density, cards,
  section order, brand colour. Order of precedence: profile defaults, then a per-tenant seeded pick for unset
  dimensions, then the validated Bedrock brief, then live owner edits.
- **Copy**: Bedrock brief (`generate_web_brief`, ~1.8k output tokens, JSON only) with a stock-phrase filter;
  each rejected field falls back to profile copy. No invented reviews, ratings, years or counts. Sections with
  no real data (team, gallery, FAQ, about, packages) are not rendered.
- **Live, not static**: the shell merges `site` from public `GET {apiUrl}/config` over the deployed
  `config.json`. Owners edit copy and design in `/admin` → Website (`PATCH /branding`, owner/admin only).
  Content (services, staff, packages, bookings) always comes from the tenant API.

## Website editing, images and reviews

- **`SITE` entity** (`zappora-tenant-data`, `entity_sk = SITE#site`): design, copy, `heroImageUrl`, `logoUrl`,
  `galleryImages`. Written by `PATCH /site` (owner/admin, core module, not plan-gated). Kept separate from
  `BRANDING` because `PATCH /branding` is white-label gated and rewrites its whole entity. Images fall back to
  `BRANDING` until `SITE` sets them. Owner edits are saved as written; a field sent empty is cleared.
- **Images**: the editor uploads through `POST /media/upload-url` (presigned S3 PUT, JPEG/PNG/WebP), then saves the
  public URL with `PATCH /site`. URLs must be `https` with no quotes, parens or whitespace. Size (5 MB) is
  checked in the browser only.
- **`REVIEW` entity** (`REVIEW#rev_{bookingId}`): verified reviews only. A signed-in customer may review their own
  past, non-cancelled booking once. Reviews start `pending`; the owner publishes, hides or replies, and cannot
  change rating or text. Routes: `GET /reviews` (public: published only, no emails, with count/average; owner
  token: whole queue), `GET /reviews/mine`, `POST /reviews` (customer), `PATCH /reviews/{id}` (owner/admin).
  Module `reviews`/`admin_reviews` requires the `booking` feature.

## M0 status (implemented locally, not deployed)

- `tenant-web/`: Next.js 14.2.35 static export. Routes `/`, `/services/`, `/book/`, `/packages/`, `/auth/`,
  `/account/`, `/admin/`. Reads `/config.json` at runtime. Bearer tokens only. Plain CSS (no Tailwind CDN).
- `sf2/monorepo_codegen.py`: `build_tenant_web_config()`; `generate_monorepo()` returns `webConfig`.
- `services/nextjs_deploy_service.py`: deploys prebuilt `out/` + tenant `config.json`; falls back to legacy HTML
  and reports `webShell`.
- `scripts/deploy-sf2-distributed.ps1`: builds `tenant-web` and packages `out/` as `tenant_web_dist/`.
- Tests: `tests/test_tenant_web_shell.py` (config contents, no secrets, TS/Python shape drift, zip, deploy path),
  `tests/test_web_modules.py` (sub-verticals, module gating, design variation and validation, copy filter,
  owner site round-trip, Bedrock brief parsing and failure).

Known gaps carried into M1/M4:
- Booking has no payment step; Google/Apple OAuth is not wired in the shell.
- `production_e2e_gate.py` runtime-asset checks target the old injected runtime and will need updating for the shell.
- `build_client_runtime_config()` puts `adminOnboarding.defaultPassword` in public HTML on the legacy path.
  The new `config.json` excludes it.

## Risks

- Bad or missing tenant Razorpay keys break that tenant's payments. Add a key check at setup.
- Static export has no server session. Use client-side Bearer tokens and review token storage.
- M0 and M1 carry most of the risk.
