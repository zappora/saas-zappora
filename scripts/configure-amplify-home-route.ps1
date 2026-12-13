# Apply Amplify Hosting redirects so /home serves index.html (file name unchanged in repo).
# Account: 343665659284 | Region: us-east-1 | Profile: zappora

param(
    [string]$Profile = "zappora",
    [string]$Region = "us-east-1",
    [string]$AppId = "d3iz5vdnddoo6u"
)

$ErrorActionPreference = "Stop"
$rulesPath = Join-Path $PSScriptRoot "..\config\amplify-hosting-redirects.json"
$rulesPath = (Resolve-Path $rulesPath).Path

Write-Host "Applying Amplify custom rules from $rulesPath to app $AppId ..."

aws amplify update-app `
    --app-id $AppId `
    --custom-rules "file://$($rulesPath -replace '\\','/')" `
    --profile $Profile `
    --region $Region `
    --output json

Write-Host "Done. /home -> index.html (200); /login -> auth/login.html (200); / -> /home (301)."
