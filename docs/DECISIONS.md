# Architecture Decision Records

## ADR-001: Static HTML Frontend (No Framework)

**Status:** Accepted  
**Date:** Project inception

### Context
Need a fast-to-iterate frontend for landing, preview, deploy onboarding, and dashboard.

### Decision
Use vanilla HTML/CSS/JS with ES modules. No React, Vue, or build tooling for frontend pages.

### Consequences
- (+) Zero build step, instant local development
- (+) Small bundle size, fast page loads
- (-) Manual DOM management for complex UIs (onboarding wizard)
- (-) No component reusability framework

---

## ADR-002: AWS Amplify Gen 2 for Infrastructure

**Status:** Accepted  
**Date:** Project inception

### Context
Need managed AWS deployment with IaC for Lambda, DynamoDB, API Gateway.

### Decision
Use Amplify Gen 2 with CDK constructs in `amplify/backend.ts`.

### Consequences
- (+) Integrated deploy workflow (`ampx sandbox`, `ampx pipeline-deploy`)
- (+) TypeScript IaC with CDK
- (-) Custom CDK in `backend.ts` bypasses Amplify auth/data scaffolds
- (-) Amplify Gen 2 is relatively new; fewer community examples

---

## ADR-003: DynamoDB for Runtime, SQL for Reference

**Status:** Accepted  
**Date:** Project inception

### Context
Need data persistence for projects, plans, payments, and early access. Full relational model defined for workspaces/subscriptions.

### Decision
Use DynamoDB for current runtime data. Maintain PostgreSQL schema as reference/target model in `database_schema.sql`.

### Consequences
- (+) Fast iteration with serverless DynamoDB
- (+) Clear migration path documented
- (-) Two data models to maintain until migration
- (-) No relational queries or joins in current runtime

---

## ADR-004: Frontend API Simulation Fallback

**Status:** Accepted  
**Date:** Deploy onboarding implementation

### Context
Deploy API backend (`/api/v1`) not fully wired. Frontend needs to work for demos and development.

### Decision
`deploy-api.js` catches network errors and falls back to local simulation using sessionStorage/localStorage.

### Consequences
- (+) Full onboarding flow works without backend
- (+) Graceful degradation for demos
- (-) Simulation logic duplicates backend business rules
- (-) Risk of divergence between simulation and real API

---

## ADR-005: Cognito with Google OAuth (PKCE)

**Status:** Accepted  
**Date:** Auth implementation

### Context
Need user authentication with social login and email/password support.

### Decision
Amazon Cognito user pool with Google as federated identity provider. PKCE flow for public client (no client secret).

### Consequences
- (+) Managed auth, OAuth, token refresh
- (+) No client secret in frontend
- (-) Cognito config hardcoded in `cognito-config.js`
- (-) Vendor lock-in to AWS Cognito

---

## ADR-006: Razorpay for Payment Orders

**Status:** Accepted  
**Date:** Payment implementation

### Context
Need payment processing for Indian market (INR) with UPI/cards support.

### Decision
Razorpay for order creation. Server-side plan lookup and amount validation. Cognito JWT required.

### Consequences
- (+) Production-grade payment handler with structured logging
- (+) Auto-capture, multiple payment methods
- (-) Webhook handling not yet implemented
- (-) Stripe integration still planned for international

---

## ADR-007: Bedrock Agents for AI Generation

**Status:** Accepted  
**Date:** AI implementation

### Context
Need AI-powered app code generation from user prompts.

### Decision
Amazon Bedrock Agents with supervisor pattern. Policy engine blocks restricted domains before invocation.

### Consequences
- (+) Managed AI infrastructure, agent orchestration
- (+) Content policy enforcement before generation
- (-) Bedrock agent ID hardcoded (`SUPERVISOR_AGENT`)
- (-) Cost scales with token usage

---

## ADR-008: Step Functions for Deployment Orchestration (Planned)

**Status:** Proposed  
**Date:** Architecture design

### Context
Customer app deployment requires multi-step AWS resource provisioning (Amplify, Lambda, DynamoDB, Route53, ACM, etc.).

### Decision
EventBridge triggers Step Functions state machine for deployment jobs. Frontend polls status.

### Consequences
- (+) Reliable multi-step orchestration with retry/error handling
- (+) Visible execution history for debugging
- (-) Not yet implemented; current deployment is simulated
- (-) Additional AWS cost per state transition

---

## ADR-009: Enterprise Documentation as Infrastructure

**Status:** Accepted  
**Date:** 2026-08-03

### Context
AI agents and developers need structured, accurate project knowledge without full repository scans.

### Decision
Maintain `/docs` directory with 27 standardized documents. `AI_CONTEXT.md` as primary knowledge base. Incremental updates only.

### Consequences
- (+) Reduced token usage for AI-assisted development
- (+) Onboarding documentation for new contributors
- (-) Documentation must be kept in sync with code changes
- (-) Initial bootstrap effort

## ADR-010: Google Sign-In for Generated Apps Without Cognito

### Context
Each generated app needs customer and owner sign-in. One shared Cognito client mixed apps together (shared client, one callback list capped at 100, a single `custom:tenant_id` attribute overwritten per login) and Cognito bills per monthly active user.

### Decision
Generated apps use Google sign-in directly, with server-side sessions stored per app in `zappora-tenant-data`. Cognito stays only for platform users. A Cognito path for app customers remains behind `APP_AUTH_COGNITO_ENABLED` (off).

### Consequences
- (+) Nothing to provision per app; no callback limits; no per-user fee.
- (+) Session and role are per app, so admins and users of one app have no access to another.
- (-) Google account required; no password or MFA for app customers until Cognito (or another provider) is enabled.
- (-) One shared Google OAuth client: if Google restricts it, all app logins stop.
- (-) We maintain the OAuth, state and session code ourselves.
