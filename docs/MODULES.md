# Modules

## Frontend Modules

### `frontend/components/auth/`

| Attribute | Detail |
|-----------|--------|
| **Purpose** | Cognito authentication (Google OAuth PKCE, email/password) |
| **Responsibilities** | Login, signup, token refresh, callback handling, route guarding |
| **Dependencies** | `cognito-config.js`, Cognito Hosted UI, browser storage |
| **Public interfaces** | `AuthService`, `TokenManager`, `StorageService`, `RouteGuard` |
| **Related APIs** | Cognito IDP, Cognito OAuth2 token endpoint |

**Files:** `auth-service.js`, `token-manager.js`, `storage.js`, `pkce.js`, `cognito-config.js`, `route-guard.js`

---

### `frontend/deploy/api/deploy-api.js`

| Attribute | Detail |
|-----------|--------|
| **Purpose** | Onboarding and deployment API client |
| **Responsibilities** | HTTP calls to `/api/v1/*`, local simulation fallback, session persistence |
| **Dependencies** | `fetch`, sessionStorage, localStorage |
| **Public interfaces** | `validateDomain`, `saveOnboarding`, `startTrial`, `createDeployment`, `getDeploymentStatus`, `contactSales` |
| **Related APIs** | `/api/v1/onboarding`, `/api/v1/billing/trial`, `/api/v1/deploy` |

---

### `frontend/deploy/components/onboarding.js`

| Attribute | Detail |
|-----------|--------|
| **Purpose** | Multi-step deploy onboarding wizard |
| **Responsibilities** | Step navigation, form validation, state management, deployment trigger |
| **Dependencies** | `deploy-api.js`, `AuthService`, DOM |
| **Public interfaces** | Wizard init/open/close functions (IIFE global) |
| **Related APIs** | All deploy-api endpoints |

---

### `frontend/dashboard/`

| Attribute | Detail |
|-----------|--------|
| **Purpose** | Post-deployment workspace dashboard |
| **Responsibilities** | Display workspace state, auth guard |
| **Dependencies** | `dashboard-auth-guard.js`, localStorage `zappora_dashboard_state` |
| **Public interfaces** | `dashboard.js` init functions |
| **Related APIs** | Planned workspace APIs |

---

## Backend Modules

### `zappora-backend/api/entry.py`

| Attribute | Detail |
|-----------|--------|
| **Purpose** | AI app generation Lambda handler |
| **Responsibilities** | Input validation, policy check, supervisor invocation, project save |
| **Dependencies** | `agents.supervisor`, `services.dynamodb_service`, `services.policy_engine` |
| **Public interfaces** | `lambda_handler(event, context)` |
| **Related APIs** | Bedrock agent runtime |

---

### `zappora-backend/api/create_order.py`

| Attribute | Detail |
|-----------|--------|
| **Purpose** | Razorpay payment order creation |
| **Responsibilities** | Cognito JWT validation, plan lookup, Razorpay order, payment record |
| **Dependencies** | boto3, razorpay, python-jose, env vars |
| **Public interfaces** | `lambda_handler(event, context)` → `POST /payments/create-order` |
| **Related APIs** | Cognito JWKS, Razorpay Orders API, DynamoDB plans/payments |

---

### `zappora-backend/api/auth.py`

| Attribute | Detail |
|-----------|--------|
| **Purpose** | Mock session management for onboarding simulation |
| **Responsibilities** | JWT encode (HS256), session create/refresh, email verification stub |
| **Dependencies** | `os`, `hmac`, `hashlib` |
| **Public interfaces** | `create_session`, `verify_email`, `refresh_session` |
| **Related APIs** | Used by frontend simulation, not production Cognito |

---

### `zappora-backend/api/billing.py`

| Attribute | Detail |
|-----------|--------|
| **Purpose** | Subscription trial and sales lead handling |
| **Responsibilities** | Trial activation, payment URL generation, contact sales |
| **Dependencies** | None (stdlib only) |
| **Public interfaces** | `activate_trial`, `create_payment`, `contact_sales` |
| **Related APIs** | `/api/v1/billing/trial`, `/api/v1/billing/contact-sales` |

---

### `zappora-backend/api/projects.py`

| Attribute | Detail |
|-----------|--------|
| **Purpose** | Workspace and deployment lifecycle |
| **Responsibilities** | Workspace creation, deployment job creation, status polling |
| **Dependencies** | stdlib (uuid, datetime) |
| **Public interfaces** | `create_workspace`, `create_deployment`, `get_deployment_status` |
| **Related APIs** | `/api/v1/onboarding`, `/api/v1/deploy` |

---

### `zappora-backend/agents/`

| Module | Purpose |
|--------|---------|
| `supervisor.py` | Orchestrates Bedrock agent for app generation |
| `deploy_agent.py` | Triggers Amplify frontend deployment |
| `validation_agent.py` | Input/output validation (agent) |

---

### `zappora-backend/services/`

| Module | Purpose | External Deps |
|--------|---------|---------------|
| `bedrock_service.py` | Invoke Bedrock agent runtime | `bedrock-agent-runtime` |
| `dynamodb_service.py` | Save/retrieve generated projects | DynamoDB `zappora-projects` |
| `amplify_service.py` | Deploy frontend to Amplify (stub) | Amplify API (planned) |
| `policy_engine.py` | Classify prompt domain for policy enforcement | None |

---

## Infrastructure Modules

### `amplify/backend.ts`

| Attribute | Detail |
|-----------|--------|
| **Purpose** | AWS CDK stack for Zappora backend |
| **Responsibilities** | DynamoDB EarlyAccess table, Lambda function, API Gateway signup route |
| **Dependencies** | `@aws-amplify/backend`, `aws-cdk-lib` |
| **Public interfaces** | `backend` export, `signupUrl` output |
| **Related APIs** | `POST /signup` |

### `amplify/auth/resource.ts`

Cognito email login definition (Amplify scaffold — not wired to main stack).

### `amplify/data/resource.ts`

Amplify Data Todo model (scaffold — not in active use).

## Account Badge (tenant-web, every domain)

`tenant-web/components/AccountBadge.tsx` is the round avatar in the header of every generated web app. Signed out it shows **Sign in**. Signed in it opens a menu with name, email, role label, a per-app **User ID** (copyable), links, and **Sign out**.

It is domain-neutral. `tenant-web/lib/accountMenu.ts` builds the links from the app's own `/config.json`: staff get **Dashboard**; **My {bookingSingular}s** (booking module); the packages title (packages module); **Settings** (account module). Role names come from `domainPack.roles` via `roleLabel()`. A fitness, clinic or shop app reuses it by changing config, not code.

`/account/settings/` shows the account details, sign out, and (customers only) delete account. Owners and staff manage access from the dashboard.

The User ID is `app_auth.member_ref(tenant_id, sub)`: short, one-way and different in every app, so the Google id is never shown or shared. `GET /auth/me` is the source of truth for name and role and is called once per page load.
