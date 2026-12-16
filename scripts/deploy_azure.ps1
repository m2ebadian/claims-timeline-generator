# Deploys the API and the UI to Azure Container Apps (issue #11), behind a password (issue #12).
# Safe to run again: it reuses what already exists and deploys the current code.
#
#   powershell -ExecutionPolicy Bypass -File scripts\deploy_azure.ps1 -AppPassword "<pick one>"
#   Add -Theme editorial or -Theme autoowners to deploy a light look (default: dark).
#   Change the look later without rebuilding with the command in AGENTS.md ("Deployed app"); quote the
#   # colours, because a bare # starts a PowerShell comment.
#
# NOT RUN YET. Read it before the first run. It creates, in resource group $ResourceGroup:
#   - a container registry (Basic: about $5 a month from Azure credit) that builds the Dockerfile in Azure
#   - a storage account with two file shares: storage/ (cases) and .cache/ (model and OCR answers)
#   - a Container Apps environment with two apps, one replica each (the API keeps its locks in memory):
#       api: internal only, port 8000;  ui: public HTTPS, port 8501
# Consumption plan: the first 180,000 vCPU-seconds and 2 million requests a month are free.
# Keys come from .env and are stored as Container Apps secrets, never in the image.
#
# Delete everything with:  az group delete -n ao-project3   (this also deletes the OCR resource if it is in the same group)

param(
    [Parameter(Mandatory = $true)][string]$AppPassword,
    [string]$ResourceGroup = "ao-project3",
    # Azure for Students only allows some regions; the OCR setup uses westus2 too
    [string]$Location = "westus2",
    [string]$Prefix = "aotimeline",
    [string]$EnvFile = "",
    # the UI look: .env.<Theme> holds the six variables (UI_THEME + the light palette); dark is the default
    [ValidateSet("dark", "editorial", "autoowners")][string]$Theme = "dark",
    # copy the local .cache/ (about 2,800 small files) to Azure, so cached documents cost nothing there too
    [switch]$UploadCache,
    # Build with Docker Desktop when the subscription does not allow ACR Tasks.
    [switch]$LocalBuild
)

$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
if ([string]::IsNullOrWhiteSpace($EnvFile)) {
    $EnvFile = Join-Path $Root ".env"
}

function Invoke-Az {
    # run az and stop on failure (exit code, not stderr: PS 5.1 turns any stderr line into an error)
    $ErrorActionPreference = "Continue"
    $errFile = [IO.Path]::GetTempFileName()
    $out = & az @args 2>$errFile
    $code = $LASTEXITCODE
    $err = (Get-Content $errFile -Raw); Remove-Item $errFile
    if ($code -ne 0) { throw "Azure CLI command failed (exit $code):`n$err" }
    return $out
}

function Invoke-Docker {
    $ErrorActionPreference = "Continue"
    & docker @args
    if ($LASTEXITCODE -ne 0) { throw "docker $($args -join ' ') failed (exit $LASTEXITCODE)" }
}

function Read-EnvFile([string]$path) {
    $values = @{}
    foreach ($line in Get-Content $path) {
        if ($line -match '^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$') { $values[$Matches[1]] = $Matches[2] }
    }
    return $values
}

# 1. Login, extension and providers
Invoke-Az account show | Out-Null
Invoke-Az extension add --name containerapp --upgrade --yes | Out-Null
foreach ($ns in "Microsoft.App", "Microsoft.OperationalInsights", "Microsoft.ContainerRegistry", "Microsoft.Storage") {
    Invoke-Az provider register --namespace $ns | Out-Null
}

# 2. Keys from .env (only the ones the apps need)
$envValues = Read-EnvFile $EnvFile
foreach ($required in "OPENROUTER_API_KEY", "TIMELINE_EXTRACTION_MODEL") {
    if (-not $envValues[$required]) { throw "$required is empty in $EnvFile" }
}
$ApiToken = $envValues["API_TOKEN"]
if (-not $ApiToken) { $ApiToken = [guid]::NewGuid().ToString("N") }  # the UI and API share it; nobody types it

# 3. Resource group, registry, image (built in Azure from the Dockerfile; .dockerignore keeps .env out)
Invoke-Az group create -n $ResourceGroup -l $Location | Out-Null
$suffix = (Invoke-Az account show --query id -o tsv).Substring(0, 6)
$Registry = "$Prefix$suffix"
if (-not (Invoke-Az acr list -g $ResourceGroup --query "[?name=='$Registry'].name" -o tsv)) {
    Invoke-Az acr create -n $Registry -g $ResourceGroup --sku Basic --admin-enabled true | Out-Null
}
$Image = "$Registry.azurecr.io/claims-timeline-generator:latest"
if ($LocalBuild) {
    Write-Host "Building the image with Docker Desktop, then pushing it to Azure..."
    Invoke-Docker info --format '{{.ServerVersion}}' | Out-Null
    Invoke-Az acr login --name $Registry | Out-Null
    Invoke-Docker build --platform linux/amd64 --tag $Image $Root
    Invoke-Docker push $Image
} else {
    Write-Host "Building the image in Azure (a few minutes)..."
    Invoke-Az acr build --registry $Registry --image "claims-timeline-generator:latest" $Root | Out-Null
}
$RegistryPassword = Invoke-Az acr credential show -n $Registry --query "passwords[0].value" -o tsv

# 4. Storage: one share for cases, one for the caches
$Storage = "$Prefix$suffix"
if (-not (Invoke-Az storage account list -g $ResourceGroup --query "[?name=='$Storage'].name" -o tsv)) {
    Invoke-Az storage account create -n $Storage -g $ResourceGroup -l $Location --sku Standard_LRS --kind StorageV2 | Out-Null
}
$StorageKey = Invoke-Az storage account keys list -n $Storage -g $ResourceGroup --query "[0].value" -o tsv
foreach ($share in "cases", "cache") {
    Invoke-Az storage share-rm create --storage-account $Storage -g $ResourceGroup -n $share --quota 5 | Out-Null
}
if ($UploadCache) {
    Write-Host "Copying .cache/extraction and .cache/ocr to Azure..."
    foreach ($dir in "extraction", "ocr") {
        Invoke-Az storage file upload-batch --account-name $Storage --account-key $StorageKey `
            --destination cache --destination-path $dir --source (Join-Path $Root ".cache\$dir") | Out-Null
    }
}

# 5. Container Apps environment with the two shares attached
$Env = "$Prefix-env-standard"
if (-not (Invoke-Az containerapp env list -g $ResourceGroup --query "[?name=='$Env'].name" -o tsv)) {
    Invoke-Az containerapp env create -n $Env -g $ResourceGroup -l $Location --environment-mode WorkloadProfiles | Out-Null
}
foreach ($share in "cases", "cache") {
    Invoke-Az containerapp env storage set -n $Env -g $ResourceGroup --storage-name $share `
        --azure-file-account-name $Storage --azure-file-account-key $StorageKey `
        --azure-file-share-name $share --access-mode ReadWrite | Out-Null
}
$EnvId = Invoke-Az containerapp env show -n $Env -g $ResourceGroup --query id -o tsv

# 6. Use JSON and the stable API for app deployment, including persistent volumes.
function Write-AppJson([string]$name, [bool]$external, [int]$port, [string[]]$command,
                       [hashtable]$secrets, [hashtable]$plainEnv, [string[]]$mounts) {
    $secretValues = @(@{ name = "registry-password"; value = $RegistryPassword })
    $variables = @()
    foreach ($key in ($secrets.Keys | Sort-Object)) {
        $secretName = $key.ToLower().Replace("_", "-")
        $secretValues += @{ name = $secretName; value = $secrets[$key] }
        $variables += @{ name = $key; secretRef = $secretName }
    }
    foreach ($key in ($plainEnv.Keys | Sort-Object)) {
        $variables += @{ name = $key; value = [string]$plainEnv[$key] }
    }
    $volumeMounts = @()
    $volumes = @()
    foreach ($mount in $mounts) {
        $parts = $mount.Split("=")
        $volumeMounts += @{ volumeName = $parts[0]; mountPath = $parts[1] }
        $volumes += @{ name = $parts[0]; storageType = "AzureFile"; storageName = $parts[0] }
    }
    $definition = @{
        location = $Location
        properties = @{
            managedEnvironmentId = $EnvId
            configuration = @{
                activeRevisionsMode = "Single"
                ingress = @{ external = $external; targetPort = $port; transport = "auto" }
                registries = @(@{
                    server = "$Registry.azurecr.io"
                    username = $Registry
                    passwordSecretRef = "registry-password"
                })
                secrets = $secretValues
            }
            template = @{
                containers = @(@{
                    name = $name
                    image = $Image
                    command = $command
                    resources = @{ cpu = 0.5; memory = "1Gi" }
                    env = $variables
                    volumeMounts = $volumeMounts
                })
                scale = @{ minReplicas = 1; maxReplicas = 1 }
                volumes = $volumes
            }
        }
    }
    $path = Join-Path ([IO.Path]::GetTempPath()) "$name.json"
    $definition | ConvertTo-Json -Depth 20 | Set-Content -Path $path -Encoding utf8
    return $path
}

$apiSecrets = @{ OPENROUTER_API_KEY = $envValues["OPENROUTER_API_KEY"]; API_TOKEN = $ApiToken }
foreach ($optional in "PINECONE_API_KEY", "AZURE_DOCINTEL_KEY") {
    if ($envValues[$optional]) { $apiSecrets[$optional] = $envValues[$optional] }
}
$apiEnv = @{ CASES_DIR = "/app/storage"; TIMELINE_OCR = "1"; TIMELINE_EXTRACTION_MODEL = $envValues["TIMELINE_EXTRACTION_MODEL"] }
foreach ($optional in "PINECONE_INDEX_NAME", "TIMELINE_EMBEDDING_MODEL", "AZURE_DOCINTEL_ENDPOINT") {
    if ($envValues[$optional]) { $apiEnv[$optional] = $envValues[$optional] }
}
$apiJson = Write-AppJson "$Prefix-api" $false 8000 `
    @("uvicorn", "backend.api:app", "--host", "0.0.0.0", "--port", "8000") `
    $apiSecrets $apiEnv @("cases=/app/storage", "cache=/app/.cache")
$uiEnv = @{ API_URL = "http://$Prefix-api" }
if ($Theme -ne "dark") {
    # the six variables in .env.<Theme> (UI_THEME and the light palette), the same file the local runs use
    # Trim the quotes the file needs around the # colours: the YAML below adds its own
    foreach ($entry in (Read-EnvFile (Join-Path $Root ".env.$Theme")).GetEnumerator()) {
        $uiEnv[$entry.Name] = $entry.Value.Trim('"')
    }
}
$uiJson = Write-AppJson "$Prefix-ui" $true 8501 `
    @("streamlit", "run", "frontend/frontend.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true") `
    @{ APP_PASSWORD = $AppPassword; API_TOKEN = $ApiToken } $uiEnv @()

$subscription = Invoke-Az account show --query id -o tsv
$apiVersion = "2025-07-01"
foreach ($app in @(@("$Prefix-api", $apiJson), @("$Prefix-ui", $uiJson))) {
    $url = "https://management.azure.com/subscriptions/$subscription/resourceGroups/$ResourceGroup/providers/Microsoft.App/containerApps/$($app[0])?api-version=$apiVersion"
    try {
        Write-Host "Deploying $($app[0])..."
        Invoke-Az rest --method put --url $url --body "@$($app[1])" --output none | Out-Null
        $state = ""
        for ($attempt = 0; $attempt -lt 60; $attempt++) {
            $state = Invoke-Az rest --method get --url $url --query properties.provisioningState -o tsv
            if ($state -eq "Succeeded") { break }
            if ($state -in @("Failed", "Canceled")) { throw "$($app[0]) deployment $state" }
            Start-Sleep -Seconds 5
        }
        if ($state -ne "Succeeded") { throw "$($app[0]) is still provisioning; check Azure before retrying" }
    } finally {
        Remove-Item -LiteralPath $app[1] -ErrorAction SilentlyContinue
    }
}

$url = Invoke-Az containerapp show -n "$Prefix-ui" -g $ResourceGroup --query properties.configuration.ingress.fqdn -o tsv
Write-Host ""
Write-Host "Deployed. Open https://$url and enter the password you passed as -AppPassword."
Write-Host "The API has no public address; only the UI can reach it, with the API token."
