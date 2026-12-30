# Environment

## Environments

| Environment | Purpose | Deploy Method |
|-------------|---------|--------------|
| Local | Development, simulation | Static server + `ampx sandbox` |
| Sandbox | AWS dev stack | `npx ampx sandbox` |
| Staging | Pre-production testing | `ampx pipeline-deploy --branch staging` |
| Production | Live users | `ampx pipeline-deploy --branch main` |

## Environment Variables

### Lambda — Signup (amplify/backend.ts)

| Variable | Required | Description |
|----------|----------|-------------|
| `TABLE_NAME` | Yes | DynamoDB EarlyAccess table name (set by CDK) |

### Lambda — Payment Order (create_order.py)

| Variable | Required | Description |
|----------|----------|-------------|
| `RAZORPAY_KEY_ID` | Yes | Razorpay API key ID |
| `RAZORPAY_KEY_SECRET` | Yes | Razorpay API secret |
| `PLANS_TABLE` | Yes | DynamoDB plans table name |
| `PAYMENTS_TABLE` | Yes | DynamoDB payments table name |
| `COGNITO_USER_POOL_ID` | Yes | Cognito user pool ID |
| `COGNITO_REGION` | Yes | AWS region for Cognito |
| `COGNITO_APP_CLIENT_ID` | Yes | Cognito app client ID |
| `ALLOWED_ORIGIN` | No | CORS origin (default: `*`) |

### Lambda — Mock Auth (auth.py)

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `JWT_SECRET` | No | `zappora-dev-secret` | HS256 signing secret (dev only) |

### Lambda — Bedrock (bedrock_service.py)

| Variable | Required | Description |
|----------|----------|-------------|
| `SUPERVISOR_AGENT_ID` | No | Bedrock agent ID (hardcoded: `SUPERVISOR_AGENT`) |

### Lambda — SF2 deploy web (nextjs_deploy_service.py)

| Variable | Required | Description |
|----------|----------|-------------|
| `TENANT_WEB_DIST_DIR` | No | Path to the prebuilt `tenant-web/out`. Default: `tenant_web_dist/` in the Lambda package (copied by `scripts/deploy-sf2-distributed.ps1`), then `tenant-web/out` locally. If none is found, deploy falls back to the legacy single-page HTML and reports `webShell: "legacy-html"`. |

### Frontend (cognito-config.js)

Hardcoded in source (not env vars):

| Setting | Value |
|---------|-------|
| `domain` | Cognito hosted UI domain |
| `clientId` | Cognito app client ID |
| `userPoolId` | Cognito user pool ID |
| `region` | `us-east-1` |

## Local Development Setup

```bash
# 1. Install Node dependencies
npm install

# 2. Start Amplify sandbox (creates AWS resources)
npx ampx sandbox

# 3. Serve frontend
npx serve frontend

# 4. (Optional) Set up Python venv for local Lambda testing
cd zappora-backend
pip install -r requirements.txt
```

## AWS Account Requirements

- IAM user/role with permissions for Amplify, Lambda, DynamoDB, API Gateway, Cognito, Bedrock
- Cognito user pool with Google identity provider configured
- Razorpay account with test API keys

## Environment-Specific Configuration

| Setting | Local | Production |
|---------|-------|------------|
| CORS origin | `*` | `https://zappora.app` |
| JWT secret | Dev default | Strong random secret |
| Razorpay keys | Test keys | Live keys |
| Cognito redirect | `localhost` origin | `https://zappora.app` |
| Log level | DEBUG | INFO |

## Secrets Management

- **Local:** `.env` file (gitignored)
- **AWS:** Lambda environment variables or AWS Secrets Manager
- **CI:** GitHub Actions secrets

Never commit `.env`, `amplify_outputs.json`, or API keys.

## Generated-App Google Sign-In

| Variable | Purpose | Secret |
|----------|---------|--------|
| `APP_AUTH_GOOGLE_CLIENT_ID` | Google OAuth web client ID (apps) | No |
| `APP_AUTH_GOOGLE_CLIENT_SECRET` or `APP_AUTH_GOOGLE_CLIENT_SECRET_ARN` | Google client secret; the `_ARN` form reads Secrets Manager | Yes |
| `APP_AUTH_STATE_KEY` or `APP_AUTH_STATE_KEY_ARN` | Random 32+ byte key that signs the login `state` | Yes |
| `APP_AUTH_REDIRECT_URI` | Google redirect URI (default `https://zappora.co/auth/app-callback.html`) | No |
| `APP_AUTH_SESSION_HOURS` | App session lifetime (default `168`) | No |
| `APP_AUTH_COGNITO_ENABLED` | `true` re-enables legacy Cognito password/OAuth for apps (default off) | No |

Set on the Lambda that serves the tenant API (`zappora-platform-api`). The SF2 deploy-web stage only reads `APP_AUTH_COGNITO_ENABLED`.
