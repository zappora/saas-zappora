# Sync production runtime JS to S3 for tenant CloudFront apps (Phase A week 3).
# Usage: $env:AWS_PROFILE = "zappora"; .\scripts\sync-production-runtime-s3.ps1

$ErrorActionPreference = "Stop"
$Profile = if ($env:AWS_PROFILE) { $env:AWS_PROFILE } else { "zappora" }
$Region = "us-east-1"
$Root = Split-Path -Parent $PSScriptRoot
$Bucket = "zappora-previews-prod-sf1"
$Prefix = "runtime"

$files = @(
    "frontend/runtime/production-domain-packs.js",
    "frontend/runtime/production-runtime.js",
    "frontend/runtime/production-app-shell.js",
    "frontend/runtime/production-site-bridge.js",
    "frontend/runtime/production-runtime-loader.js",
    "frontend/runtime/production-shell.css",
    "frontend/config/vertical-policy.js",
    "frontend/auth/tenant-oauth-callback.html",
    "frontend/auth/tenant-oauth-callback.js",
    "frontend/auth/callback.css"
)

Write-Host "Syncing production runtime to s3://$Bucket/$Prefix/ ..." -ForegroundColor Cyan
foreach ($rel in $files) {
    $local = Join-Path $Root $rel
    if (-not (Test-Path $local)) {
        Write-Warning "Skip missing $rel"
        continue
    }
    $name = Split-Path $local -Leaf
    aws s3 cp $local "s3://$Bucket/$Prefix/$name" --profile $Profile --region $Region
    Write-Host "  uploaded $name" -ForegroundColor Green
}

Write-Host "Invalidating CloudFront /runtime/* (E3HXZ25EHIYOJP) ..." -ForegroundColor Cyan
aws cloudfront create-invalidation --distribution-id E3HXZ25EHIYOJP --paths "/runtime/*" --profile $Profile --region $Region --output text --query Invalidation.Id
Write-Host "Done. Bump PRODUCTION_RUNTIME_VERSION in web_deploy_service.py + production-runtime-loader.js when runtime behavior changes." -ForegroundColor Gray
