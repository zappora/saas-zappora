# Authentication

## Overview

Zappora uses **Amazon Cognito** for production authentication with two login methods:

1. **Google OAuth** (PKCE flow via Cognito Hosted UI)
2. **Email/password** (Cognito USER_PASSWORD_AUTH)

A mock JWT system exists in `zappora-backend/api/auth.py` for onboarding simulation only.

## Cognito Configuration

Defined in `frontend/components/auth/cognito-config.js`:

| Setting | Value |
|---------|-------|
| Region | `us-east-1` |
| User Pool ID | `us-east-1_QV5rdAsN8` |
| App Client ID | `3g82kingkpkr5r3tiavl3ar6p6` |
| Domain | `us-east-1qv5rdasn8.auth.us-east-1.amazoncognito.com` |
| Scopes | `openid`, `email`, `profile` |
| Identity Provider | Google |
| Redirect URI | `{origin}/auth/callback.html` |

## Authentication Flows

### Google OAuth (PKCE)

```mermaid
sequenceDiagram
    participant User
    participant Frontend
    participant Cognito
    participant Google

    User->>Frontend: Click "Sign in with Google"
    Frontend->>Frontend: Generate PKCE challenge + state + nonce
    Frontend->>Cognito: Redirect to /oauth2/authorize
    Cognito->>Google: Federated login
    Google->>Cognito: Authorization
    Cognito->>Frontend: Redirect to /auth/callback.html?code=...
    Frontend->>Cognito: POST /oauth2/token (code + verifier)
    Cognito->>Frontend: access_token, id_token, refresh_token
    Frontend->>Frontend: TokenManager.save()
```

**Files:** `auth-service.js`, `pkce.js`, `callback.js`, `token-manager.js`

### Email/Password

1. `AuthService.signup(email, password, name)` → Cognito `SignUp`
2. `AuthService.confirmSignup(email, code)` → Cognito `ConfirmSignUp`
3. `AuthService.loginWithEmail(email, password)` → Cognito `InitiateAuth`
4. Tokens saved via `TokenManager.save()`

### Password Reset

1. `AuthService.forgotPassword(email)`
2. `AuthService.confirmForgotPassword(email, code, newPassword)`

## Token Management

`TokenManager` (`token-manager.js`):

| Token | Storage | TTL |
|-------|---------|-----|
| Access token | sessionStorage or localStorage | Cognito default (~1h) |
| ID token | sessionStorage or localStorage | Cognito default (~1h) |
| Refresh token | sessionStorage or localStorage | Cognito default (~30d) |

- `remember=true` → localStorage; `remember=false` → sessionStorage
- `TokenManager.refresh()` exchanges refresh token for new access/id tokens
- `TokenManager.logout()` clears all stored tokens

## Backend JWT Validation

`create_order.py` validates Cognito tokens:

1. Extract Bearer token from `Authorization` header
2. Fetch JWKS from Cognito (cached per Lambda container)
3. Verify RS256 signature, issuer, expiry
4. Validate `token_use` claim:
   - `id` → check `aud` matches client ID
   - `access` → check `client_id` matches client ID

## Mock Auth (Simulation Only)

`auth.py` provides HS256 JWT for local onboarding simulation:

| Function | Purpose |
|----------|---------|
| `create_session` | Issue access + refresh tokens |
| `verify_email` | Stub verification (hardcoded code `482731`) |
| `refresh_session` | Re-issue access token |

**Warning:** Uses `JWT_SECRET` env var (default: `zappora-dev-secret`). Not for production.

## Email Verification

- **Cognito:** Required for email signup via `ConfirmSignUp`
- **Onboarding simulation:** `auth.py` returns `requiresEmailVerification: true` for email provider
- **Google OAuth:** Pre-verified (`emailVerified: true`)

## Session Lifecycle

```
Login → Store tokens → API calls with Bearer token
  → Token near expiry → TokenManager.refresh()
  → Refresh fails → Redirect to login
  → Logout → Clear storage → Redirect to landing
```

## Route Protection

- `frontend/components/auth/route-guard.js` — checks `AuthService.isAuthenticated()`
- `frontend/dashboard/dashboard-auth-guard.js` — dashboard-specific guard

## Security Notes

- PKCE prevents authorization code interception
- Nonce validation prevents replay attacks on OAuth callback
- Pending PKCE state expires after 10 minutes
- Never expose Cognito client secret (public client, PKCE-only)

## Generated-App Authentication (Google)

This section covers customers, staff and owners of apps Zappora generates. The platform dashboard (above) is unchanged and still uses Cognito.

**Google sign-in, no Cognito.** Every generated app signs people in with Google. Sign-up and login are the same click. Code: `tenant_runtime/app_auth.py`.

1. The app calls `POST {apiUrl}/auth/google/start` with a challenge (SHA-256 of a secret held only in that browser tab). The API checks the request `Origin` against the app's own allowed origins (tenant record: `live_url`, `identity.webUrl`, `custom_domain`), stores a single-use state row, and returns the Google URL (PKCE S256, scopes `openid email profile`, `prompt=select_account`).
2. Google redirects to the fixed relay page `https://zappora.co/auth/app-callback.html` (`frontend/auth/app-callback.js`). The signed `state` carries the app's own API address; the relay posts `{code, state}` to `{apiUrl}/auth/google/complete`.
3. The API verifies the state signature and expiry, consumes the stored state, exchanges the code with Google using the client secret, verifies the ID token (signature via Google JWKS, `aud`, `iss`, `nonce`, `email_verified`), creates or updates the member, and returns a redirect to the app's `/auth/done/?ticket=...` (ticket valid 60 seconds, single use).
4. The app page calls `POST {apiUrl}/auth/google/redeem` with the ticket and its browser-held secret and receives an opaque `sess_...` session token.

**Isolation.** Every row (`USER#{google sub}`, `APP_SESSION#{sha256}`, `AUTH_STATE#`, `AUTH_TICKET#`) lives in that app's `tenant_id` partition of `zappora-tenant-data`. A session is looked up in the partition named by the request URL, so it is useless in any other app. The same Google account is a separate member (and separate role) in each app. Owners are the tenant `owner_email`/provisioned admin; everyone else is a `customer`. Roles are read from the member row on every request. Suspending a member (`status != active`) ends access immediately.

**Sessions.** Server-side only. Only the SHA-256 of the token is stored. Default lifetime 7 days (`APP_AUTH_SESSION_HOURS`). `POST /auth/logout` deletes the session.

**Cognito is an option, off by default.** `APP_AUTH_COGNITO_ENABLED=true` re-enables the legacy password and Cognito-hosted OAuth routes (`/auth/signin`, `/auth/signup`, `/auth/oauth/*`), Cognito token acceptance, Cognito user seeding at provisioning, and callback registration at deploy. Nothing else changes, because sessions are ours. Cost note: Cognito bills per monthly active user; Google sign-in has no per-user fee.

**Quality gates** do not use passwords. They mint short-lived in-process sessions (`app_auth.qa_session`) and check: Google sign-in starts from the live origin, an owner session reaches owner routes, a customer session is refused, and a session from another app is rejected.

**Known limits.** No per-IP rate limit on `/auth/google/*` beyond API Gateway plan throttling (add a WAF rate rule before wide public launch). Expired state/ticket/session rows are rejected in code but only removed if DynamoDB TTL is enabled on the `ttl` attribute of `zappora-tenant-data`. Previews (shared CloudFront origin) have no login. No MFA or email/password for app customers unless Cognito is enabled.

**Who is the app owner.** The owner is the verified platform user who deploys the app. `POST /api/v1/deploy` reads the Bearer ID token, and only when Cognito marks the email as verified does it set `verifiedOwnerEmail` on the deploy payload (`handlers/routes_deploy.py::_verified_identity`). The server overwrites any value the browser sends. `_owner_email_from_project` prefers it over every form field, and it becomes the tenant `owner_email` and the seeded admin. On Google login in a generated app, a member whose verified email equals `owner_email` gets `admin`; every other account is a `customer`. A tenant with an empty `owner_email` has no owner, so nobody can sign in as admin; fix by setting `owner_email` on the tenant record and signing in again. Google member rows are never treated as seeded accounts when deciding roles.
