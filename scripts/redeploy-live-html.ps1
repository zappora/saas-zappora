# Redeploy live production HTML with MNC finalization + full runtime loader
param(
    [Parameter(Mandatory = $true)][string]$ProjectId,
    [string]$TenantId = "",
    [string]$Profile = $(if ($env:AWS_PROFILE) { $env:AWS_PROFILE } else { "zappora" }),
    [string]$Region = "us-east-1"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root "zappora-backend"
$Bucket = "zappora-previews-prod-sf1"
$CfDomain = "d1a9ighcp3dlyg.cloudfront.net"

Write-Host "Redeploying live HTML for $ProjectId ..."

$env:PYTHONPATH = $Backend
$py = @"
import json, os, sys
sys.path.insert(0, r'$Backend')
from services.web_deploy_service import deploy_production_web

project_id = '$ProjectId'
tenant_id = '$TenantId' or f'tenant_{project_id.replace("app_", "")[:16]}'
tenant_config = {
    'tenantId': tenant_id,
    'apiUrl': f'https://umb7hbo965.execute-api.us-east-1.amazonaws.com/api/v1/apps/{tenant_id}',
    'vertical': 'beauty',
    'planId': 'growth',
    'features': ['booking', 'payments'],
    'brandColor': '#7c3aed',
    'businessConfiguration': {},
}
project = {
    'projectId': project_id,
    'appName': project_id.replace('app_', '').title(),
    'organization': {},
}
preview_url = f'https://$CfDomain/previews/{project_id}/index.html'
live = deploy_production_web(
    preview_url=preview_url,
    project_id=project_id,
    tenant_config=tenant_config,
    app_name=project.get('appName', 'App'),
    project=project,
)
print(json.dumps({'liveUrl': live}))
"@

$result = python -c $py 2>&1
if ($LASTEXITCODE -ne 0) { throw $result }
$obj = $result | ConvertFrom-Json
Write-Host "Live URL: $($obj.liveUrl)"
