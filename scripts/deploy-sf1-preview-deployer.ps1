# Deploy sf1-zappora-preview-deployer (Python finalize + S3 upload) — uses unified lambda.zip
$ErrorActionPreference = "Stop"
$Profile = if ($env:AWS_PROFILE) { $env:AWS_PROFILE } else { "zappora" }
$Region = "us-east-1"
$FunctionName = "sf1-zappora-preview-deployer"
$Root = Split-Path -Parent $PSScriptRoot
$Zip = Join-Path $Root "zappora-backend\lambda.zip"

if (-not (Test-Path $Zip)) {
    Write-Host "Building lambda.zip via deploy-lambda-umb7hbo965.ps1 ..."
    & (Join-Path $Root "scripts\deploy-lambda-umb7hbo965.ps1")
}

Write-Host "Updating $FunctionName code ..."
aws lambda update-function-code `
    --function-name $FunctionName `
    --zip-file "fileb://$Zip" `
    --region $Region `
    --profile $Profile | Out-Null

aws lambda wait function-updated --function-name $FunctionName --region $Region --profile $Profile

$PreviewEnv = @{
    PREVIEW_HOSTING_BUCKET = "zappora-previews-prod-sf1"
    PREVIEW_CLOUDFRONT_DOMAIN = "d1a9ighcp3dlyg.cloudfront.net"
    PREVIEW_JOBS_TABLE = "SF1-Preview-ZapporaJobs-completed-Previews"
}
$envJson = @{ Variables = $PreviewEnv } | ConvertTo-Json -Compress
$envFile = Join-Path $env:TEMP "sf1-preview-deployer-env.json"
[System.IO.File]::WriteAllText($envFile, $envJson)

Write-Host "Updating $FunctionName configuration (python3.10 + sf1.preview_deploy_handler.handler) ..."
aws lambda update-function-configuration `
    --function-name $FunctionName `
    --runtime "python3.10" `
    --handler "sf1.preview_deploy_handler.handler" `
    --timeout 120 `
    --memory-size 1024 `
    --environment "file://$envFile" `
    --region $Region `
    --profile $Profile | Out-Null

aws lambda wait function-updated --function-name $FunctionName --region $Region --profile $Profile

$cfg = aws lambda get-function-configuration --function-name $FunctionName --region $Region --profile $Profile --output json | ConvertFrom-Json
if ($cfg.Runtime -ne "python3.10") {
    throw "Deployer runtime is $($cfg.Runtime), expected python3.10"
}
if ($cfg.Handler -ne "sf1.preview_deploy_handler.handler") {
    throw "Deployer handler is $($cfg.Handler), expected sf1.preview_deploy_handler.handler"
}

Write-Host "Done. Preview deployer verified: $($cfg.Runtime) / $($cfg.Handler)"
