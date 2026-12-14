# Deploy sf1-zappora-static-preview-generator Lambda (Layer 1 generator)
$ErrorActionPreference = "Stop"
$Profile = if ($env:AWS_PROFILE) { $env:AWS_PROFILE } else { "zappora" }
$Region = "us-east-1"
$FunctionName = "sf1-zappora-static-preview-generator"
$Root = Split-Path -Parent $PSScriptRoot
$Src = Join-Path $Root "sf1-lambdas\preview-generator"
$Zip = Join-Path $env:TEMP "sf1-preview-generator.zip"

if (-not (Test-Path $Src)) {
    throw "Source not found: $Src"
}

Write-Host "Packaging $FunctionName from $Src ..."
if (Test-Path $Zip) { Remove-Item $Zip -Force }
Get-ChildItem -Path $Src -Filter "*.mjs" | Compress-Archive -DestinationPath $Zip -Force

Write-Host "Updating Lambda $FunctionName ..."
aws lambda update-function-code `
    --function-name $FunctionName `
    --zip-file "fileb://$Zip" `
    --region $Region `
    --profile $Profile | Out-Null

aws lambda update-function-configuration `
    --function-name $FunctionName `
    --environment "Variables={PREVIEW_BUCKET=zappora-previews-prod-sf1,modelId=global.anthropic.claude-opus-4-6-v1,ZAPPORA_RUNTIME_LOADER_URL=https://d1a9ighcp3dlyg.cloudfront.net/runtime/preview-runtime-loader.js?v=8}" `
    --region $Region `
    --profile $Profile | Out-Null

Write-Host "Done. SF1 PreviewGenerator deployed with Layer 2 hybrid shell v4."
