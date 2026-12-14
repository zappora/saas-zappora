# Deploy SF2 Distributed Pipeline v2 — stage Lambdas + Step Functions ASL
param(
    [string]$Profile = "zappora",
    [string]$Region = "us-east-1",
    [switch]$SkipLambdas,
    [switch]$SkipStateMachine
)

$ErrorActionPreference = "Stop"
$AccountId = "343665659284"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Backend = Join-Path $Root "zappora-backend"
$AslPath = Join-Path $Root "infra\step-functions\sf2-production-deployment-v2.asl.json"
$CfnPath = Join-Path $Root "infra\cdk\sf2-distributed-platform.yaml"
$BuildRoot = Join-Path $env:TEMP "zappora-sf2-v2-build"
$Package = Join-Path $BuildRoot "package"
$ZipPath = Join-Path $BuildRoot "lambda-distributed.zip"
$SfV2Arn = "arn:aws:states:${Region}:${AccountId}:stateMachine:sf2-production-deployment-v2"
$SfRoleName = "StepFunctions-sf2-production-deployment-role-ipjj5itya"
$python = "C:\Users\paygh\AppData\Local\Python\bin\python.exe"
if (-not (Test-Path $python)) { $python = "python" }

Write-Host "=== SF2 Distributed Pipeline v2 Deploy ===" -ForegroundColor Cyan
Write-Host "Account:" (aws sts get-caller-identity --profile $Profile --query Account --output text)

Write-Host "Ensuring SF2 artifact bucket exists..." -ForegroundColor Yellow
& (Join-Path $PSScriptRoot "create-sf2-artifact-bucket.ps1") -Profile $Profile -Region $Region

if (-not $SkipLambdas) {
    Write-Host "Building Lambda package with dependencies..." -ForegroundColor Yellow
    if (Test-Path $BuildRoot) { Remove-Item $BuildRoot -Recurse -Force }
    New-Item -ItemType Directory -Path $Package -Force | Out-Null
    & $python -m pip install -r (Join-Path $Backend "requirements.txt") -t $Package -q

    $dirsToCopy = @("api", "services", "agents", "handlers", "sf2", "tenant_runtime", "compliance", "identity", "store", "provisioning", "compilers", "schema")
    foreach ($dir in $dirsToCopy) {
        $src = Join-Path $Backend $dir
        if (Test-Path $src) { Copy-Item -Recurse -Force $src -Destination $Package }
    }

    # Prebuilt tenant web shell (docs/specs/web-app-generation.md). Read by services/nextjs_deploy_service.py.
    $tenantWeb = Join-Path $Root "tenant-web"
    Push-Location $tenantWeb
    try {
        npm ci --no-fund --no-audit
        if ($LASTEXITCODE -ne 0) { throw "tenant-web npm ci failed" }
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "tenant-web build failed" }
    } finally { Pop-Location }
    Copy-Item -Recurse -Force (Join-Path $tenantWeb "out") (Join-Path $Package "tenant_web_dist")
    # Runtime sources for the ProductionQA static asset check (sf2/production_e2e_gate.py).
    New-Item -ItemType Directory -Force -Path (Join-Path $Package "frontend") | Out-Null
    Copy-Item -Recurse -Force (Join-Path $Root "frontend\runtime") (Join-Path $Package "frontend\runtime")

    $configDst = Join-Path $Package "config"
    New-Item -ItemType Directory -Path $configDst -Force | Out-Null
    Copy-Item -Force (Join-Path $Root "config\plan-architecture.json") (Join-Path $configDst "plan-architecture.json")

    if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
    Compress-Archive -Path (Join-Path $Package "*") -DestinationPath $ZipPath -Force

    Write-Host "Deploying CloudFormation stack sf2-distributed-platform..." -ForegroundColor Yellow
    aws cloudformation deploy `
        --profile $Profile --region $Region `
        --template-file $CfnPath `
        --stack-name sf2-distributed-platform `
        --capabilities CAPABILITY_NAMED_IAM `
        --no-fail-on-empty-changeset

    $functions = @(
        "sf2-stage-planning", "sf2-qa-spec", "sf2-stage-ir", "sf2-stage-backend", "sf2-qa-backend",
        "sf2-stage-frontend", "sf2-qa-frontend", "sf2-stage-infra", "sf2-stage-deploy-web",
        "sf2-stage-deploy-mobile", "sf2-qa-production", "sf2-stage-finalize"
    )
    $deployKey = "sf2/_deploy/lambda-distributed-$(Get-Date -Format yyyyMMddHHmmss).zip"
    Write-Host "Uploading Lambda package to s3://zappora-tenant-artifacts-prod/$deployKey ..." -ForegroundColor Gray
    aws s3 cp $ZipPath "s3://zappora-tenant-artifacts-prod/$deployKey" --profile $Profile --region $Region | Out-Null

    foreach ($fn in $functions) {
        Write-Host "Updating Lambda $fn..." -ForegroundColor Gray
        aws lambda update-function-code --profile $Profile --region $Region `
            --function-name $fn `
            --s3-bucket "zappora-tenant-artifacts-prod" `
            --s3-key $deployKey | Out-Null
        aws lambda wait function-updated --function-name $fn --region $Region --profile $Profile
    }

    $AwsConfig = Get-Content (Join-Path $Root "config\aws-production.json") -Raw | ConvertFrom-Json
    $cognitoDomainRaw = [string]$AwsConfig.cognito.domain
    if ($cognitoDomainRaw -match 'https?://([^.]+)\.auth\.') {
        $cognitoDomainPrefix = $Matches[1]
    } else {
        $cognitoDomainPrefix = $cognitoDomainRaw.Replace("https://", "").Split("/")[0].Split(".auth.")[0]
    }
    $commonEnv = @{
        SF2_PIPELINE_VERSION = "v2"
        SF2_ARCHITECTURE_VERSION = "2"
        SF2_CLIENT_STACK = "typescript-nextjs-expo"
        SF2_ARTIFACT_BUCKET = "zappora-tenant-artifacts-prod"
        DEPLOYMENTS_TABLE = "zappora-deployments"
        SF2_QUALITY_GATE_STRICT = "true"
        ZAPPORA_PRODUCTION_AUTH = "true"
        SF2_BEDROCK_AGENTS_ENABLED = "true"
        SF2_BEDROCK_ENABLED = "true"
        SF2_BYPASS_WHATSAPP_GATE = "true"
        SF2_DEDICATED_AMPLIFY_APPS = "true"
        SF2_AMPLIFY_PRODUCTION_BRANCH = "main"
        TENANTS_TABLE_NAME = "zappora-tenants"
        TENANT_DATA_TABLE_NAME = "zappora-tenant-data"
        COGNITO_USER_POOL_ID = $AwsConfig.cognito.userPoolId
        COGNITO_APP_CLIENT_ID = $AwsConfig.cognito.appClientId
        COGNITO_REGION = $AwsConfig.cognito.region
        COGNITO_DOMAIN = $cognitoDomainPrefix
        COGNITO_GOOGLE_ENABLED = "true"
        COGNITO_APPLE_ENABLED = "true"
        MOBILE_ANDROID_RELEASE_PROJECT = "zappora-mobile-android-release"
        ANDROID_KEYSTORE_SECRET = "zappora/android-signing/platform"
        TENANT_API_BASE_URL = "https://umb7hbo965.execute-api.us-east-1.amazonaws.com/api/v1/apps"
        GROWTH_TENANT_API_BASE_URL = "https://unqwouw33f.execute-api.us-east-1.amazonaws.com/api/v1/apps"
        PREVIEW_HOSTING_BUCKET = "zappora-previews-prod-sf1"
        PREVIEW_CLOUDFRONT_DOMAIN = "d1a9ighcp3dlyg.cloudfront.net"
        MOBILE_CODEBUILD_PROJECT = "zappora-mobile-apk-build"
        PROJECTS_TABLE_NAME = "zappora-projects"
        SES_FROM_EMAIL = "noreply@zappora.co"
        SES_REGION = "us-east-1"
        AMAZON_LOCATION_PLACE_INDEX = "zappora-tenant-places"
        LOCATION_REGION = "us-east-1"
        LOCATION_BIAS_COUNTRY = "IND"
        RAZORPAY_MODE = "test"
        ROUTE53_HOSTED_ZONE_ID = $AwsConfig.route53.hostedZoneId
        ZAPPORA_PLATFORM_DOMAIN = "zappora.co"
    }
    if ($AwsConfig.razorpay.keyId) { $commonEnv["RAZORPAY_KEY_ID"] = $AwsConfig.razorpay.keyId }

    Write-Host "Ensuring Cognito provisioning IAM on sf2-distributed-pipeline-role..." -ForegroundColor Yellow
    & (Join-Path $PSScriptRoot "setup-sf2-distributed-cognito-iam.ps1") -Profile $Profile
    Write-Host "Ensuring CodeBuild mobile IAM on sf2-distributed-pipeline-role..." -ForegroundColor Yellow
    & (Join-Path $PSScriptRoot "setup-sf2-distributed-codebuild-iam.ps1") -Profile $Profile

    foreach ($fn in $functions) {
        $cfg = aws lambda get-function-configuration --function-name $fn --region $Region --profile $Profile --output json | ConvertFrom-Json
        $vars = @{}
        if ($cfg.Environment.Variables) {
            $cfg.Environment.Variables.PSObject.Properties | ForEach-Object { $vars[$_.Name] = $_.Value }
        }
        foreach ($key in $commonEnv.Keys) { $vars[$key] = $commonEnv[$key] }
        $envPath = Join-Path $env:TEMP "sf2-v2-$fn-env.json"
        $payload = @{ FunctionName = $fn; Environment = @{ Variables = $vars } }
        [System.IO.File]::WriteAllText($envPath, ($payload | ConvertTo-Json -Depth 5 -Compress))
        aws lambda update-function-configuration --cli-input-json "file://$($envPath.Replace('\','/'))" --region $Region --profile $Profile | Out-Null
    }

    $lambdaResources = $functions | ForEach-Object { "arn:aws:lambda:${Region}:${AccountId}:function:$_" }
    $policyDoc = @{
        Version = "2012-10-17"
        Statement = @(@{
            Effect = "Allow"
            Action = @("lambda:InvokeFunction")
            Resource = $lambdaResources
        })
    } | ConvertTo-Json -Depth 5 -Compress
    $policyFile = Join-Path $env:TEMP "sf2-v2-sfn-lambda-policy.json"
    [System.IO.File]::WriteAllText($policyFile, $policyDoc)
    aws iam put-role-policy --role-name $SfRoleName --policy-name InvokeSf2DistributedV2 --policy-document "file://$policyFile" --profile $Profile | Out-Null

    foreach ($fn in $functions) {
        try {
            aws lambda add-permission --function-name $fn `
                --statement-id "sf2-v2-stepfunctions" `
                --action lambda:InvokeFunction `
                --principal states.amazonaws.com `
                --source-arn $SfV2Arn `
                --region $Region --profile $Profile 2>$null | Out-Null
        } catch {
            # Permission may already exist
        }
    }

    Write-Host "Stage Lambdas updated." -ForegroundColor Green
}

if (-not $SkipStateMachine) {
    Write-Host "Registering state machine sf2-production-deployment-v2..." -ForegroundColor Yellow
    $existing = aws stepfunctions list-state-machines --profile $Profile --region $Region --output json | ConvertFrom-Json
    $found = $existing.stateMachines | Where-Object { $_.name -eq "sf2-production-deployment-v2" }
    if ($found) {
        aws stepfunctions update-state-machine `
            --profile $Profile --region $Region `
            --state-machine-arn $SfV2Arn `
            --definition "file://$AslPath" | Out-Null
    } else {
        aws stepfunctions create-state-machine `
            --profile $Profile --region $Region `
            --name sf2-production-deployment-v2 `
            --definition "file://$AslPath" `
            --role-arn "arn:aws:iam::${AccountId}:role/service-role/${SfRoleName}" `
            --type STANDARD | Out-Null
    }
    Write-Host "State machine sf2-production-deployment-v2 ready." -ForegroundColor Green
}

# Wire v2 routing on trigger + API Lambdas
$triggerTargets = @("Order-Creation-Lambda", "sf2-trigger", "zappora-sf2-sqs-consumer")
foreach ($target in $triggerTargets) {
    try {
        $cfg = aws lambda get-function-configuration --function-name $target --region $Region --profile $Profile --output json 2>$null | ConvertFrom-Json
        if (-not $cfg) { continue }
        $vars = @{}
        if ($cfg.Environment.Variables) {
            $cfg.Environment.Variables.PSObject.Properties | ForEach-Object { $vars[$_.Name] = $_.Value }
        }
        $vars["SF2_PIPELINE_VERSION"] = "v2"
        $vars["SF2_STATE_MACHINE_ARN_V2"] = $SfV2Arn
        $vars["PRODUCTION_STATE_MACHINE_ARN"] = $SfV2Arn
        $vars["DEPLOYMENTS_TABLE"] = "zappora-deployments"
        $vars["SF2_ARTIFACT_BUCKET"] = "zappora-tenant-artifacts-prod"
        $envPath = Join-Path $env:TEMP "sf2-v2-route-$target.json"
        $payload = @{ FunctionName = $target; Environment = @{ Variables = $vars } }
        [System.IO.File]::WriteAllText($envPath, ($payload | ConvertTo-Json -Depth 5 -Compress))
        aws lambda update-function-configuration --cli-input-json "file://$($envPath.Replace('\','/'))" --region $Region --profile $Profile | Out-Null
        Write-Host "Set SF2_PIPELINE_VERSION=v2 on $target" -ForegroundColor Green
    } catch {
        Write-Host "Skipped env update for $target (not found or no access)" -ForegroundColor Yellow
    }
}

Write-Host "Done. Production triggers route to sf2-production-deployment-v2." -ForegroundColor Cyan
