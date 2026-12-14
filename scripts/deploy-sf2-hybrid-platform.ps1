# Deploy SF2 Hybrid Production Platform to AWS account 343665659284
# Usage: $env:AWS_PROFILE = "zappora"; powershell -File scripts\deploy-sf2-hybrid-platform.ps1

$ErrorActionPreference = "Stop"
$Profile = if ($env:AWS_PROFILE) { $env:AWS_PROFILE } else { "zappora" }
$Region = "us-east-1"
$AccountId = "343665659284"
$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root "zappora-backend"
$ApiId = "umb7hbo965"
$UnifiedLambda = "Order-Creation-Lambda"
$Sf2Lambda = "sf2-hybrid-pipeline"
$Sf2LambdaTimeout = 900
$Sf2V1Arn = "arn:aws:states:${Region}:${AccountId}:stateMachine:sf2-production-deployment"
$Sf2V2Arn = "arn:aws:states:${Region}:${AccountId}:stateMachine:sf2-production-deployment-v2"
# v1 hybrid monolith only — NEVER update sf2-production-deployment-v2 from this script.
$Sf2HybridStateMachineArn = $Sf2V1Arn
$Bucket = "cdk-hnb659fds-assets-343665659284-us-east-1"

Write-Host "=== SF2 Hybrid Platform Deploy ==="
Write-Host "Account:" (aws sts get-caller-identity --profile $Profile --query Account --output text)

# 0. Grant Step Functions role permission to invoke sf2-hybrid-pipeline
$SfRoleName = "StepFunctions-sf2-production-deployment-role-ipjj5itya"
$sfPolicyFile = Join-Path $env:TEMP "sf2-sfn-lambda-policy.json"
@'
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":"lambda:InvokeFunction","Resource":["arn:aws:lambda:us-east-1:343665659284:function:sf2-hybrid-pipeline","arn:aws:lambda:us-east-1:343665659284:function:sf2-stage-planning","arn:aws:lambda:us-east-1:343665659284:function:sf2-qa-spec","arn:aws:lambda:us-east-1:343665659284:function:sf2-stage-ir","arn:aws:lambda:us-east-1:343665659284:function:sf2-stage-backend","arn:aws:lambda:us-east-1:343665659284:function:sf2-qa-backend","arn:aws:lambda:us-east-1:343665659284:function:sf2-stage-frontend","arn:aws:lambda:us-east-1:343665659284:function:sf2-qa-frontend","arn:aws:lambda:us-east-1:343665659284:function:sf2-stage-infra","arn:aws:lambda:us-east-1:343665659284:function:sf2-stage-deploy-web","arn:aws:lambda:us-east-1:343665659284:function:sf2-stage-deploy-mobile","arn:aws:lambda:us-east-1:343665659284:function:sf2-qa-production","arn:aws:lambda:us-east-1:343665659284:function:sf2-stage-finalize"]}]}
'@ | Set-Content -Encoding ascii $sfPolicyFile
aws iam put-role-policy --role-name $SfRoleName --policy-name InvokeSf2HybridPipeline --policy-document "file://$sfPolicyFile" --profile $Profile 2>$null

# CodeBuild permissions for mobile APK builds on sf2-hybrid-pipeline role
$codebuildPolicyFile = Join-Path $env:TEMP "sf2-codebuild-policy.json"
@'
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["codebuild:StartBuild", "codebuild:BatchGetBuilds"],
      "Resource": "arn:aws:codebuild:us-east-1:343665659284:project/zappora-mobile-apk-build"
    }
  ]
}
'@ | Set-Content -Encoding ascii $codebuildPolicyFile
aws iam put-role-policy --role-name sf2-hybrid-pipeline --policy-name Sf2MobileCodeBuildAccess --policy-document "file://$codebuildPolicyFile" --profile $Profile 2>$null

# Delete failed stack if in ROLLBACK_COMPLETE
$stackStatus = aws cloudformation describe-stacks --stack-name zappora-sf2-hybrid --profile $Profile --region $Region --query "Stacks[0].StackStatus" --output text 2>$null
if ($stackStatus -eq "ROLLBACK_COMPLETE") {
    Write-Host "Deleting failed stack zappora-sf2-hybrid ..."
    aws cloudformation delete-stack --stack-name zappora-sf2-hybrid --profile $Profile --region $Region
    aws cloudformation wait stack-delete-complete --stack-name zappora-sf2-hybrid --profile $Profile --region $Region
}

# 1. CloudFormation — Projects table + IAM
Write-Host "`n[1/5] Deploying CloudFormation stack zappora-sf2-hybrid ..."
aws cloudformation deploy `
    --template-file (Join-Path $Root "infra\cdk\sf2-hybrid-platform.yaml") `
    --stack-name zappora-sf2-hybrid `
    --capabilities CAPABILITY_NAMED_IAM `
    --parameter-overrides ProjectsTableName=zappora-projects Sf2StateMachineArn=$Sf2HybridStateMachineArn `
    --profile $Profile --region $Region --no-fail-on-empty-changeset

# 2. Update v1 hybrid Step Function ASL (v2 distributed ASL is deployed by deploy-sf2-distributed.ps1)
Write-Host "`n[2/5] Updating sf2-production-deployment (v1 hybrid fallback) ..."
$aslFile = Join-Path $Root "infra\step-functions\sf2-production-deployment.asl.json"
aws stepfunctions update-state-machine `
    --state-machine-arn $Sf2HybridStateMachineArn `
    --definition "file://$aslFile" `
    --profile $Profile --region $Region

# 3. Build Lambda package (shared for both Lambdas)
Write-Host "`n[3/5] Building Lambda package ..."
$Package = Join-Path $Backend "package"
$Zip = Join-Path $Backend "lambda.zip"
$python = "C:\Users\paygh\AppData\Local\Python\bin\python.exe"
if (-not (Test-Path $python)) { $python = "python" }

if (Test-Path $Package) { Remove-Item $Package -Recurse -Force }
New-Item -ItemType Directory -Path $Package | Out-Null
& $python -m pip install -r (Join-Path $Backend "requirements.txt") -t $Package -q

$dirsToCopy = @("api", "services", "agents", "handlers", "sf2", "tenant_runtime", "compliance", "identity", "store", "provisioning", "compilers", "schema")
foreach ($dir in $dirsToCopy) {
    $src = Join-Path $Backend $dir
    if (Test-Path $src) { Copy-Item -Recurse -Force $src -Destination $Package }
}
Copy-Item -Force (Join-Path $Backend "index.py"), (Join-Path $Backend "router.py"), (Join-Path $Backend "sf2_trigger.py"), (Join-Path $Backend "sf2_sqs_consumer.py") -Destination $Package

$configDstDir = Join-Path $Package "config"
if (Test-Path $configDstDir -PathType Leaf) { Remove-Item $configDstDir -Force }
New-Item -ItemType Directory -Path $configDstDir -Force | Out-Null
foreach ($cfgFile in @("plan-architecture.json", "aws-production.json")) {
    $configSrc = Join-Path $Root "config\$cfgFile"
    if (Test-Path $configSrc) {
        Copy-Item -Force $configSrc -Destination (Join-Path $configDstDir $cfgFile)
        Write-Host "  Bundled config/$cfgFile"
    }
}

if (Test-Path $Zip) { Remove-Item $Zip -Force }
Compress-Archive -Path (Join-Path $Package "*") -DestinationPath $Zip -Force
$Key = "lambda/sf2-hybrid-$(Get-Date -Format 'yyyyMMddHHmmss').zip"
aws s3 cp $Zip "s3://$Bucket/$Key" --profile $Profile --region $Region

# 4. Deploy sf2-hybrid-pipeline Lambda (create if missing)
Write-Host "`n[4/5] Deploying $Sf2Lambda Lambda ..."
$sf2Exists = $false
try {
    aws lambda get-function --function-name $Sf2Lambda --region $Region --profile $Profile 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { $sf2Exists = $true }
} catch { }

if ($sf2Exists) {
    aws lambda update-function-code --function-name $Sf2Lambda --s3-bucket $Bucket --s3-key $Key --region $Region --profile $Profile
    aws lambda wait function-updated --function-name $Sf2Lambda --region $Region --profile $Profile
    $sf2CurrentEnv = aws lambda get-function-configuration --function-name $Sf2Lambda --region $Region --profile $Profile --output json | ConvertFrom-Json
    $sf2Vars = @{}
    if ($sf2CurrentEnv.Environment.Variables) {
        $sf2CurrentEnv.Environment.Variables.PSObject.Properties | ForEach-Object { $sf2Vars[$_.Name] = $_.Value }
    }
    $sf2Vars["PROJECTS_TABLE_NAME"] = "zappora-projects"
    $sf2Vars["SF2_PIPELINE_VERSION"] = "v2"
    $sf2Vars["SF2_STATE_MACHINE_ARN"] = $Sf2V2Arn
    $sf2Vars["SF2_STATE_MACHINE_ARN_V2"] = $Sf2V2Arn
    $sf2Vars["SF2_STATE_MACHINE_ARN_V1"] = $Sf2V1Arn
    $sf2Vars["TENANTS_TABLE_NAME"] = "zappora-tenants"
    $sf2Vars["TENANT_DATA_TABLE_NAME"] = "zappora-tenant-data"
    $sf2Vars["COGNITO_USER_POOL_ID"] = "us-east-1_QV5rdAsN8"
    $sf2Vars["COGNITO_APP_CLIENT_ID"] = "3g82kingkpkr5r3tiavl3ar6p6"
    $sf2Vars["TENANT_API_BASE_URL"] = "https://umb7hbo965.execute-api.us-east-1.amazonaws.com/api/v1/apps"
    $sf2Vars["PREVIEW_HOSTING_BUCKET"] = "zappora-previews-prod-sf1"
    $sf2Vars["PREVIEW_CLOUDFRONT_DOMAIN"] = "d1a9ighcp3dlyg.cloudfront.net"
    $sf2Vars["MOBILE_CODEBUILD_PROJECT"] = "zappora-mobile-apk-build"
    $sf2Vars["MOBILE_CODEBUILD_TIMEOUT"] = "240"
    $sf2Vars["MOBILE_CODEBUILD_MIN_WAIT"] = "60"
    $sf2Vars["SF2_BEDROCK_ENABLED"] = "true"
    $sf2Vars["SF2_BEDROCK_AGENTS_ENABLED"] = "true"
    $sf2Vars["SF2_QUALITY_GATE_STRICT"] = "true"
    $sf2Vars["ZAPPORA_PRODUCTION_AUTH"] = "true"
    $sf2EnvPath = Join-Path $env:TEMP "zappora-sf2-lambda-env-update.json"
    $sf2Payload = @{
        FunctionName = $Sf2Lambda
        Handler = "sf2.handler.lambda_handler"
        Timeout = $Sf2LambdaTimeout
        MemorySize = 1024
        Environment = @{ Variables = $sf2Vars }
    }
    [System.IO.File]::WriteAllText($sf2EnvPath, ($sf2Payload | ConvertTo-Json -Depth 5 -Compress))
    aws lambda update-function-configuration --cli-input-json "file://$($sf2EnvPath.Replace('\','/'))" --region $Region --profile $Profile
    aws lambda wait function-updated --function-name $Sf2Lambda --region $Region --profile $Profile
} else {
    Write-Host "Creating $Sf2Lambda (first deploy) ..."
    $roleArn = "arn:aws:iam::${AccountId}:role/sf2-hybrid-pipeline"
    aws lambda create-function --function-name $Sf2Lambda `
        --runtime python3.12 --handler sf2.handler.lambda_handler `
        --role $roleArn --timeout $Sf2LambdaTimeout --memory-size 1024 `
        --code S3Bucket=$Bucket,S3Key=$Key `
        --environment "Variables={PROJECTS_TABLE_NAME=zappora-projects,SF2_STATE_MACHINE_ARN=$Sf2V1Arn}" `
        --region $Region --profile $Profile
    aws lambda wait function-active --function-name $Sf2Lambda --region $Region --profile $Profile
}

# Grant Step Functions permission to invoke sf2-hybrid-pipeline (v1 fallback only)
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
aws lambda add-permission --function-name $Sf2Lambda `
    --statement-id "sf2-stepfunctions-invoke" `
    --action lambda:InvokeFunction `
    --principal states.amazonaws.com `
    --source-arn $Sf2V1Arn `
    --region $Region --profile $Profile 2>&1 | Out-Null
$ErrorActionPreference = $prevEap

# Deploy unified API Lambda
Write-Host "Updating $UnifiedLambda ..."
aws lambda update-function-code --function-name $UnifiedLambda --s3-bucket $Bucket --s3-key $Key --region $Region --profile $Profile
aws lambda wait function-updated --function-name $UnifiedLambda --region $Region --profile $Profile

# Merge env vars (preserve existing Razorpay etc.) via cli-input-json
$currentEnv = aws lambda get-function-configuration --function-name $UnifiedLambda --region $Region --profile $Profile --output json | ConvertFrom-Json
$vars = @{}
$currentEnv.Environment.Variables.PSObject.Properties | ForEach-Object { $vars[$_.Name] = $_.Value }
$vars["PROJECTS_TABLE_NAME"] = "zappora-projects"
$vars["SF2_PIPELINE_VERSION"] = "v2"
$vars["PRODUCTION_STATE_MACHINE_ARN"] = $Sf2V2Arn
$vars["PRODUCTION_STATE_MACHINE_NAME"] = "sf2-production-deployment-v2"
$vars["PRODUCTION_STATE_MACHINE_NAME_V2"] = "sf2-production-deployment-v2"
$vars["PRODUCTION_STATE_MACHINE_NAME_V1"] = "sf2-production-deployment"
$vars["SF2_STATE_MACHINE_ARN"] = $Sf2V2Arn
$vars["SF2_STATE_MACHINE_ARN_V2"] = $Sf2V2Arn
$vars["SF2_STATE_MACHINE_ARN_V1"] = $Sf2V1Arn
$vars["PAYMENTS_TABLE"] = "zappora-payments"
$vars["TENANTS_TABLE_NAME"] = "zappora-tenants"
$vars["TENANT_DATA_TABLE_NAME"] = "zappora-tenant-data"
$vars["COGNITO_USER_POOL_ID"] = "us-east-1_QV5rdAsN8"
$vars["COGNITO_APP_CLIENT_ID"] = "3g82kingkpkr5r3tiavl3ar6p6"
$vars["TENANT_API_BASE_URL"] = "https://umb7hbo965.execute-api.us-east-1.amazonaws.com/api/v1/apps"
$vars["PREVIEW_HOSTING_BUCKET"] = "zappora-previews-prod-sf1"
$vars["PREVIEW_CLOUDFRONT_DOMAIN"] = "d1a9ighcp3dlyg.cloudfront.net"
$envUpdatePath = Join-Path $env:TEMP "zappora-lambda-env-update.json"
$payload = @{ FunctionName = $UnifiedLambda; Timeout = 300; Environment = @{ Variables = $vars } }
[System.IO.File]::WriteAllText($envUpdatePath, ($payload | ConvertTo-Json -Depth 5 -Compress))
aws lambda update-function-configuration --cli-input-json "file://$($envUpdatePath.Replace('\','/'))" --region $Region --profile $Profile

# Deploy SF2 trigger + SQS consumer (actual Step Functions starters after payment capture)
$sf2Starters = @(
    @{ Name = "sf2-trigger"; Handler = "sf2_trigger.handler" },
    @{ Name = "zappora-sf2-sqs-consumer"; Handler = "sf2_sqs_consumer.handler" }
)
foreach ($starter in $sf2Starters) {
    $fn = $starter.Name
    try {
        aws lambda get-function --function-name $fn --region $Region --profile $Profile --output text 2>$null | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Host "Skip $fn (not found)"
            continue
        }
        Write-Host "Updating $fn ..."
        aws lambda update-function-code --function-name $fn --s3-bucket $Bucket --s3-key $Key --region $Region --profile $Profile | Out-Null
        aws lambda wait function-updated --function-name $fn --region $Region --profile $Profile
        $cfg = aws lambda get-function-configuration --function-name $fn --region $Region --profile $Profile --output json | ConvertFrom-Json
        $svars = @{}
        if ($cfg.Environment.Variables) {
            $cfg.Environment.Variables.PSObject.Properties | ForEach-Object { $svars[$_.Name] = $_.Value }
        }
        $svars["SF2_PIPELINE_VERSION"] = "v2"
        $svars["PRODUCTION_STATE_MACHINE_ARN"] = $Sf2V2Arn
        $svars["PRODUCTION_STATE_MACHINE_ARN_V2"] = $Sf2V2Arn
        $svars["PRODUCTION_STATE_MACHINE_NAME"] = "sf2-production-deployment-v2"
        $svars["PRODUCTION_STATE_MACHINE_NAME_V2"] = "sf2-production-deployment-v2"
        $svars["PRODUCTION_STATE_MACHINE_NAME_V1"] = "sf2-production-deployment"
        $svars["SF2_STATE_MACHINE_ARN"] = $Sf2V2Arn
        $svars["SF2_STATE_MACHINE_ARN_V2"] = $Sf2V2Arn
        $svars["SF2_STATE_MACHINE_ARN_V1"] = $Sf2V1Arn
        $svars["PAYMENTS_TABLE"] = "zappora-payments"
        $svars["DEPLOYMENTS_TABLE"] = "zappora-deployments"
        $svars["SF2_ARTIFACT_BUCKET"] = "zappora-tenant-artifacts-prod"
        $senvPath = Join-Path $env:TEMP "zappora-sf2-starter-$fn-env.json"
        $spayload = @{ FunctionName = $fn; Handler = $starter.Handler; Environment = @{ Variables = $svars } }
        [System.IO.File]::WriteAllText($senvPath, ($spayload | ConvertTo-Json -Depth 5 -Compress))
        aws lambda update-function-configuration --cli-input-json "file://$($senvPath.Replace('\','/'))" --region $Region --profile $Profile | Out-Null
        aws lambda wait function-updated --function-name $fn --region $Region --profile $Profile
    } catch {
        Write-Host "Failed to update $fn : $_" -ForegroundColor Yellow
    }
}

# 5. Wire API Gateway routes for SF2 endpoints
Write-Host "`n[5/5] Wiring API Gateway routes ..."
$integrationId = (aws apigatewayv2 get-integrations --api-id $ApiId --region $Region --profile $Profile --output json | ConvertFrom-Json).Items |
    Where-Object { $_.IntegrationUri -like "*$UnifiedLambda*" } |
    Select-Object -First 1 -ExpandProperty IntegrationId

if (-not $integrationId) {
    $integrationId = (aws apigatewayv2 get-integrations --api-id $ApiId --region $Region --profile $Profile --output json | ConvertFrom-Json).Items[0].IntegrationId
}

$newRoutes = @(
    "POST /generate",
    "POST /billing/checkout",
    "POST /billing/webhook",
    "POST /sf2/run",
    "GET /sf2/status"
)
$existing = aws apigatewayv2 get-routes --api-id $ApiId --region $Region --profile $Profile --output json | ConvertFrom-Json
foreach ($routeKey in $newRoutes) {
    $found = $existing.Items | Where-Object { $_.RouteKey -eq $routeKey }
    if ($found) {
        Write-Host "  Route exists: $routeKey"
    } else {
        Write-Host "  Creating route: $routeKey"
        aws apigatewayv2 create-route --api-id $ApiId --route-key $routeKey `
            --target "integrations/$integrationId" --region $Region --profile $Profile | Out-Null
    }
}

Write-Host "`n[6/6] Tenant integrations IAM + Location place index ..."
& (Join-Path $PSScriptRoot "setup-tenant-integrations-iam.ps1")

Write-Host "`n=== Deploy complete ==="
Write-Host "API: https://umb7hbo965.execute-api.us-east-1.amazonaws.com"
Write-Host "Endpoints: POST /generate, POST /billing/checkout, POST /billing/webhook, POST /sf2/run, GET /sf2/status"
Write-Host "SF2 v2 production ARN (triggers): $Sf2V2Arn"
Write-Host "SF2 v1 hybrid fallback ARN: $Sf2HybridStateMachineArn"
