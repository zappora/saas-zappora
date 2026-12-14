# Upload Layer 2 preview runtime assets to SF1 preview CloudFront bucket.
# Usage: $env:AWS_PROFILE = "zappora"; powershell -File scripts\deploy-preview-runtime-s3.ps1

$ErrorActionPreference = "Stop"
$Profile = if ($env:AWS_PROFILE) { $env:AWS_PROFILE } else { "zappora" }
$Region = "us-east-1"
$Bucket = if ($env:ZAPPORA_PREVIEW_BUCKET) { $env:ZAPPORA_PREVIEW_BUCKET } else { "zappora-previews-prod-sf1" }
$Prefix = if ($env:ZAPPORA_PREVIEW_ASSETS_PREFIX) { $env:ZAPPORA_PREVIEW_ASSETS_PREFIX } else { "runtime" }
$Root = Split-Path -Parent $PSScriptRoot
$PreviewDir = Join-Path $Root "frontend\preview"
$AssetsBase = "https://d1a9ighcp3dlyg.cloudfront.net/$Prefix"

if (-not (Test-Path $PreviewDir)) {
    throw "Preview directory not found: $PreviewDir"
}

Write-Host "Syncing $PreviewDir -> s3://$Bucket/$Prefix/ ..."
aws s3 sync $PreviewDir "s3://$Bucket/$Prefix/" `
    --exclude "*.html" `
    --exclude "s.html" `
    --cache-control "public,max-age=300" `
    --profile $Profile --region $Region

Write-Host "Invalidating CloudFront cache for /$Prefix/* ..."
$distId = "E3HXZ25EHIYOJP"
aws cloudfront create-invalidation `
    --distribution-id $distId `
    --paths "/$Prefix/*" `
    --profile $Profile --region $Region | Out-Null

Write-Host "Setting ZAPPORA_PREVIEW_ASSETS_URL on zappora-preview-api ..."
$envFile = Join-Path $env:TEMP "zappora-preview-api-env.json"
$current = aws lambda get-function-configuration --function-name zappora-preview-api --region $Region --profile $Profile --output json | ConvertFrom-Json
$vars = @{}
if ($current.Environment.Variables) {
    $current.Environment.Variables.PSObject.Properties | ForEach-Object { $vars[$_.Name] = $_.Value }
}
$vars["ZAPPORA_PREVIEW_ASSETS_URL"] = $AssetsBase
@{ Variables = $vars } | ConvertTo-Json -Depth 5 | Set-Content -Path $envFile -Encoding ascii -NoNewline
$envUri = "file://" + ($envFile -replace '\\', '/')
aws lambda update-function-configuration --function-name zappora-preview-api --environment $envUri --region $Region --profile $Profile | Out-Null
aws lambda wait function-updated --function-name zappora-preview-api --region $Region --profile $Profile

Write-Host "Done. Assets base: $AssetsBase"
Write-Host "Verify: https://d1a9ighcp3dlyg.cloudfront.net/$Prefix/preview-site-bridge.js?v=5"
