# Security

## Threat Model

| Threat | Mitigation | Status |
|--------|-----------|--------|
| Unauthorized API access | Cognito JWT validation | Implemented (payments) |
| Token theft (XSS) | HttpOnly cookies (planned), CSP headers | Partial |
| CSRF | State parameter in OAuth, CSRF tokens (planned) | Partial |
| Injection | Input validation, parameterized DynamoDB | Partial |
| Secret exposure | Env vars, .gitignore, no frontend secrets | Implemented |
| DDoS | API Gateway throttling, rate limiting (planned) | Partial |
| Content abuse | Policy engine domain classification | Implemented |
| Payment fraud | Server-side amount validation, webhook signatures (planned) | Partial |

## IAM

### Lambda Execution Roles

| Function | Permissions |
|----------|------------|
| Signup Lambda | `dynamodb:PutItem`, `dynamodb:GetItem` on EarlyAccess |
| Generate Lambda | `bedrock:InvokeAgent`, `dynamodb:PutItem` on zappora-projects |
| Payment Lambda | `dynamodb:GetItem`, `dynamodb:PutItem` on plans/payments |

**Principle:** Least privilege — grant only required actions on specific resources.

### Planned: Step Functions Role

Per-service policies for Amplify, Lambda, DynamoDB, Route53, ACM, SES, SNS.

## Secrets Management

| Secret | Storage | Access |
|--------|---------|--------|
| `RAZORPAY_KEY_SECRET` | Lambda env var / Secrets Manager | Lambda only |
| `JWT_SECRET` (mock) | Lambda env var | Lambda only (dev) |
| Cognito client ID | Frontend config (public) | Browser |
| Cognito client secret | N/A (PKCE public client) | — |

**Never commit:** `.env`, `amplify_outputs.json`, API keys, private keys.

## Encryption

| Layer | Method |
|-------|--------|
| Data in transit | HTTPS (TLS 1.2+) |
| DynamoDB at rest | AWS-managed encryption (default) |
| Cognito tokens | Signed JWTs (RS256) |
| Mock auth tokens | HMAC-SHA256 (HS256) |

## Input Validation

| Endpoint | Validation |
|----------|-----------|
| `entry.py` | Prompt required; policy classification |
| `create_order.py` | JSON body, planId required, JWT validated |
| `billing.py` | Required fields per function |
| `projects.py` | Workspace/org/preview required fields |
| Frontend forms | Client-side validation in onboarding.js |

## Rate Limiting

| Layer | Status |
|-------|--------|
| API Gateway | Account default (10K RPS) |
| Lambda | Concurrency limits |
| Per-user rate limiting | Planned |
| Cognito | Built-in brute-force protection |

## Abuse Prevention

- Content policy engine blocks finance/government/gaming apps
- Email verification required for email signup
- PKCE prevents authorization code interception
- Nonce validation on OAuth callback

## OWASP Considerations

| Category | Mitigation |
|----------|-----------|
| A01 Broken Access Control | JWT validation, RBAC (planned) |
| A02 Cryptographic Failures | TLS, RS256 JWT, no plaintext secrets |
| A03 Injection | JSON parsing, no SQL (DynamoDB) |
| A04 Insecure Design | Policy engine, server-side amount validation |
| A05 Security Misconfiguration | Env var validation at Lambda cold start |
| A06 Vulnerable Components | Pin dependencies in requirements.txt |
| A07 Auth Failures | Cognito managed auth, PKCE |
| A08 Data Integrity | Webhook signature verification (planned) |
| A09 Logging Failures | Structured JSON logging in create_order.py |
| A10 SSRF | No user-controlled URLs in backend |

## Compliance Notes

- GST number collection for Indian tax compliance
- Audit logging planned for auth, billing, domain, deployment events
- Data residency: us-east-1 (review for GDPR if EU users)

## Security Headers (Amplify + CloudFront)

Configured via `customHttp.yml` (Amplify Hosting) and `scripts/configure-cloudfront-security-headers.ps1` (preview distributions).

```
Strict-Transport-Security: max-age=63072000; includeSubDomains; preload
X-Content-Type-Options: nosniff
X-Frame-Options: SAMEORIGIN
Content-Security-Policy: default-src 'self'; ...
Referrer-Policy: strict-origin-when-cross-origin
Permissions-Policy: camera=(), microphone=(), geolocation=()
```

Apply to production:

```powershell
.\scripts\configure-production-hosting.ps1
```

## Security Review Checklist

- [ ] No secrets in source code or git history
- [ ] JWT validation on all protected endpoints
- [ ] CORS restricted to known origins in production
- [ ] Input validation on all POST bodies
- [ ] IAM least privilege
- [ ] Dependencies up to date
- [ ] Webhook signature verification
- [ ] Rate limiting on public endpoints

## Generated-App Sign-In (Google)

- Login state is HMAC-signed, single use and expires in 10 minutes; Google PKCE (S256) and an ID-token nonce are enforced.
- The return origin comes from the tenant record, never from the request. The one-time ticket is bound to a secret that never leaves the browser tab.
- Session tokens are random and stored hashed; roles are read from the member row on every request; sessions are looked up only in the app named by the URL.
- Only verified Google email addresses are accepted.
- Tenant ids are made unique per project at provisioning (`_unique_tenant_id`) so two apps can never share an owner or data partition.
- The Google client secret and state key belong in Secrets Manager (`*_ARN`) or Lambda env, never in browser code or the repo.
