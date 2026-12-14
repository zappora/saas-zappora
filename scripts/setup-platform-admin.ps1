# Wire platform admin API routes and set allowlist on Order-Creation-Lambda
$ErrorActionPreference = "Stop"
$Profile = if ($env:AWS_PROFILE) { $env:AWS_PROFILE } else { "zappora" }
$Region = "us-east-1"
$AdminEmails = "payghanrohan@gmail.com,rohanpayghan@gmail.com,zappora.dev@gmail.com"

Write-Host "Wiring platform admin API routes..."
& (Join-Path $PSScriptRoot "wire-split-api-routes.ps1")

Write-Host "Setting ZAPPORA_ADMIN_EMAILS on Order-Creation-Lambda..."
$raw = aws lambda get-function-configuration --function-name Order-Creation-Lambda --region $Region --profile $Profile --query "Environment.Variables" --output json
$obj = $raw | ConvertFrom-Json
$merged = @{}
$obj.PSObject.Properties | ForEach-Object { $merged[$_.Name] = $_.Value }
$merged["ZAPPORA_ADMIN_EMAILS"] = $AdminEmails
$merged["ALLOWED_ORIGINS"] = "https://zappora.co,https://www.zappora.co,https://d1a9ighcp3dlyg.cloudfront.net,http://localhost:5500,http://127.0.0.1:5500"
$envFile = Join-Path $env:TEMP "lambda-env-platform-admin.json"
@{ Variables = $merged } | ConvertTo-Json -Depth 5 | Out-File -FilePath $envFile -Encoding ascii
aws lambda update-function-configuration --function-name Order-Creation-Lambda --region $Region --profile $Profile --environment "file://$envFile" --query "FunctionName" --output text
Remove-Item $envFile -ErrorAction SilentlyContinue

Write-Host "Deploying Lambda code..."
& (Join-Path $PSScriptRoot "deploy-lambda-umb7hbo965.ps1")

Write-Host "Platform admin setup complete."
Write-Host "Admin UI: frontend/admin/admin.html"
Write-Host "API: GET /api/v1/platform/admin/me"
