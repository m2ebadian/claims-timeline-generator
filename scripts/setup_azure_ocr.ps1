# Sets up a FREE (F0) Azure Document Intelligence resource for OCR and writes its
# endpoint and key into .env. Safe to run again: it reuses what already exists.
#
#   powershell -ExecutionPolicy Bypass -File scripts\setup_azure_ocr.ps1
#
# Needs an Azure account first (Azure for Students: azure.microsoft.com/free/students).
# The free tier allows ONE Document Intelligence F0 resource per subscription,
# 500 pages/month, only the first 2 pages of each document, files up to 4 MB.

param(
    [string]$ResourceGroup = "ao-project3",
    # Azure for Students only allows some regions (see: az policy assignment list); eastus is refused
    [string]$Location = "westus2",
    [string]$NamePrefix = "ao-timeline-ocr",
    [string]$EnvFile = (Join-Path $PSScriptRoot "..\.env")
)

$ErrorActionPreference = "Stop"

function Invoke-Az {
    # run az and stop on failure. Checks the exit code instead of stderr: in PS 5.1 any
    # stderr line (even a warning) becomes a terminating error under "Stop".
    $ErrorActionPreference = "Continue"
    $errFile = [IO.Path]::GetTempFileName()
    $out = & az @args 2>$errFile
    $code = $LASTEXITCODE
    $err = (Get-Content $errFile -Raw); Remove-Item $errFile
    if ($code -ne 0) { throw "az $($args -join ' ') failed (exit $code):`n$err" }
    return $out
}

# 1. Azure CLI (reload PATH first: a terminal opened before the install doesn't see az)
function Update-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
Update-Path
if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
    Write-Host "Installing Azure CLI with winget..."
    winget install -e --id Microsoft.AzureCLI --accept-source-agreements --accept-package-agreements
    Update-Path
    if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
        throw "Azure CLI not found after install; install it from https://aka.ms/installazurecliwindows, open a new terminal, and run this script again."
    }
}

# 2. Sign in (opens your browser)
$ErrorActionPreference = "Continue"
& az account show --output none 2>$null
$signedIn = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = "Stop"
if (-not $signedIn) {
    Write-Host "Signing in to Azure (a browser window will open)..."
    & az login --output none
    if ($LASTEXITCODE -ne 0) { throw "az login failed" }
}
$sub = Invoke-Az account show --query "{name:name, id:id}" --output json | ConvertFrom-Json
Write-Host "Using subscription: $($sub.name)"
Write-Host "  (switch with: az account set --subscription <name-or-id>, then re-run)"

# 3. Make sure the subscription can create Cognitive Services resources
$state = Invoke-Az provider show --namespace Microsoft.CognitiveServices --query registrationState --output tsv
if ($state -ne "Registered") {
    Write-Host "Registering Microsoft.CognitiveServices (one time, can take a minute)..."
    Invoke-Az provider register --namespace Microsoft.CognitiveServices --wait | Out-Null
}

# 4. Reuse an existing free Document Intelligence resource, or create one
$existing = Invoke-Az cognitiveservices account list `
    --query "[?kind=='FormRecognizer' && sku.name=='F0'].{name:name, rg:resourceGroup}" --output json | ConvertFrom-Json
if ($existing) {
    $name = $existing[0].name
    $ResourceGroup = $existing[0].rg
    Write-Host "Reusing free resource '$name' in resource group '$ResourceGroup'."
} else {
    # a group's own region is only where its metadata lives, so an existing group is fine
    if ((Invoke-Az group exists --name $ResourceGroup) -ne "true") {
        Invoke-Az group create --name $ResourceGroup --location $Location --output none | Out-Null
    }
    $suffix = -join ((97..122) + (48..57) | Get-Random -Count 5 | ForEach-Object { [char]$_ })
    $name = "$NamePrefix-$suffix"  # also the custom subdomain, which must be globally unique
    Write-Host "Creating free (F0) Document Intelligence resource '$name' in $Location..."
    Invoke-Az cognitiveservices account create --name $name --resource-group $ResourceGroup `
        --kind FormRecognizer --sku F0 --location $Location --custom-domain $name --yes --output none | Out-Null
}

$endpoint = Invoke-Az cognitiveservices account show --name $name --resource-group $ResourceGroup `
    --query properties.endpoint --output tsv
$key = Invoke-Az cognitiveservices account keys list --name $name --resource-group $ResourceGroup `
    --query key1 --output tsv

# 5. Check the key works (lists models; costs nothing)
$infoUrl = $endpoint.TrimEnd("/") + "/documentintelligence/info?api-version=2024-11-30"
try {
    Invoke-RestMethod -Uri $infoUrl -Headers @{ "Ocp-Apim-Subscription-Key" = $key } | Out-Null
    Write-Host "Endpoint answered with the key: OK"
} catch {
    Write-Warning "The endpoint didn't accept the key yet (new resources can take a minute or two). Details: $($_.Exception.Message)"
}

# 6. Write the two values into .env (replace old lines, keep everything else; UTF-8 without BOM)
$EnvFile = [IO.Path]::GetFullPath($EnvFile)
$lines = @()
if (Test-Path $EnvFile) { $lines = @(Get-Content $EnvFile) }
$lines = @($lines | Where-Object { $_ -notmatch '^\s*AZURE_DOCINTEL_(ENDPOINT|KEY)\s*=' })
$lines += "AZURE_DOCINTEL_ENDPOINT=$endpoint"
$lines += "AZURE_DOCINTEL_KEY=$key"
[IO.File]::WriteAllLines($EnvFile, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))

Write-Host ""
Write-Host "Done. Wrote AZURE_DOCINTEL_ENDPOINT and AZURE_DOCINTEL_KEY to $EnvFile"
Write-Host "Endpoint: $endpoint"
Write-Host "Delete everything later with: az group delete --name $ResourceGroup"
