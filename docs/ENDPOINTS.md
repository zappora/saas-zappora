# Endpoints

Quick-reference table of all API endpoints.

## Deployed (Amplify)

| Method | Path | Auth | Handler | Status |
|--------|------|------|---------|--------|
| POST | `/signup` | None | Amplify Lambda | Deployed |

## Lambda Handlers (Code Exists)

| Method | Path | Auth | File | Status |
|--------|------|------|------|--------|
| POST | `/generate` | Body user_id | `api/entry.py` | Code ready, routing TBD |
| POST | `/payments/create-order` | Cognito JWT | `api/create_order.py` | Code ready, routing TBD |

## Deploy API (`/api/v1`) — Planned

| Method | Path | Auth | Backend Module | Frontend Client |
|--------|------|------|---------------|-----------------|
| POST | `/api/v1/onboarding` | JWT | `projects.create_workspace` | `deploy-api.saveOnboarding` |
| POST | `/api/v1/billing/trial` | JWT | `billing.activate_trial` | `deploy-api.startTrial` |
| POST | `/api/v1/billing/contact-sales` | None | `billing.contact_sales` | `deploy-api.contactSales` |
| POST | `/api/v1/domains/validate` | JWT | Planned | `deploy-api.validateDomain` |
| POST | `/api/v1/deploy` | JWT | `projects.create_deployment` | `deploy-api.createDeployment` |
| GET | `/api/v1/deploy/{id}` | JWT | `projects.get_deployment_status` | `deploy-api.getDeploymentStatus` |

## Cognito Endpoints (External)

| Method | URL | Purpose |
|--------|-----|---------|
| POST | `cognito-idp.{region}.amazonaws.com/` | SignUp, InitiateAuth, ConfirmSignUp, ForgotPassword |
| GET | `{domain}/oauth2/authorize` | Google OAuth PKCE redirect |
| POST | `{domain}/oauth2/token` | Authorization code exchange |

### Cognito Actions Used

- `SignUp`, `ConfirmSignUp`, `ResendConfirmationCode`
- `InitiateAuth` (USER_PASSWORD_AUTH)
- `ForgotPassword`, `ConfirmForgotPassword`

## Razorpay (External)

| Method | URL | Purpose |
|--------|-----|---------|
| POST | `api.razorpay.com/v1/orders` | Create payment order |

## Bedrock (Internal AWS)

| Action | Service | Purpose |
|--------|---------|---------|
| `InvokeAgent` | `bedrock-agent-runtime` | AI app generation |

## Webhook Endpoints (Planned)

| Method | Path | Provider | Purpose |
|--------|------|----------|---------|
| POST | `/webhooks/razorpay` | Razorpay | Payment confirmation |
| POST | `/webhooks/stripe` | Stripe | Payment confirmation (planned) |

## Generated-App Auth (tenant API, `/api/v1/apps/{tenantId}`)

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| POST | `/auth/google/start` | None (Origin must be the app's own) | Returns the Google authorize URL |
| POST | `/auth/google/complete` | None (signed state) | Called by the zappora.co relay; returns the app redirect with a one-time ticket |
| POST | `/auth/google/redeem` | None (ticket + browser secret) | Returns the app session token |
| POST | `/auth/logout` | Bearer `sess_...` | Ends the session |
| POST | `/auth/signin`, `/auth/signup`, `/auth/oauth/*` | None | Legacy Cognito path; returns 400 unless `APP_AUTH_COGNITO_ENABLED=true` |

| Method | Path | Auth | Purpose |
|--------|------|------|---------|
| GET | `/api/v1/apps/{tenantId}/auth/me` | Bearer `sess_...` | Current name, email, role, `userRef`, provider (used by the account badge) |
