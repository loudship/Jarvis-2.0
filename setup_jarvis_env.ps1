$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$RepoRoot = $PSScriptRoot
if (-not $RepoRoot) {
    $RepoRoot = "C:\Jarvis"
}

Set-Location $RepoRoot

$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$VenvPip = Join-Path $RepoRoot ".venv\Scripts\pip.exe"
$HfModelRoot = Join-Path $RepoRoot "models\hf"

$script:Warnings = New-Object System.Collections.Generic.List[string]
$script:OllamaExe = $null
$script:OllamaServiceReady = $false
$script:OllamaModelIndex = @{}

function Write-Step {
    param([string]$Message)
    Write-Host ""
    Write-Host "=== $Message ===" -ForegroundColor Cyan
}

function Write-Info {
    param([string]$Message)
    Write-Host "[INFO] $Message" -ForegroundColor Gray
}

function Add-SetupWarning {
    param([string]$Message)
    $script:Warnings.Add($Message)
    Write-Warning $Message
}

function Assert-FileExists {
    param(
        [string]$Path,
        [string]$Label
    )

    if (-not (Test-Path -LiteralPath $Path)) {
        throw "$Label not found at '$Path'. Activate or create the C:\Jarvis virtual environment first."
    }
}

function Invoke-Python {
    param(
        [string[]]$Arguments,
        [string]$Description
    )

    Write-Info $Description
    & $VenvPython @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Description failed with exit code $LASTEXITCODE."
    }
}

function Invoke-PipInstall {
    param(
        [string[]]$Packages,
        [string]$Description,
        [switch]$AllowFailure
    )

    Write-Info $Description
    try {
        & $VenvPython -m pip install --upgrade @Packages
        if ($LASTEXITCODE -ne 0) {
            throw "pip exited with code $LASTEXITCODE"
        }
    }
    catch {
        if ($AllowFailure) {
            Add-SetupWarning("$Description failed. $($_.Exception.Message)")
            return $false
        }
        throw
    }

    return $true
}

function Install-TorchStack {
    Write-Step "Installing PyTorch Stack"

    $cudaIndexUrl = "https://download.pytorch.org/whl/cu126"
    $installed = $false

    try {
        Write-Info "Trying CUDA-enabled PyTorch wheels from $cudaIndexUrl"
        & $VenvPython -m pip install --upgrade torch torchvision torchaudio --index-url $cudaIndexUrl
        if ($LASTEXITCODE -eq 0) {
            $installed = $true
        }
    }
    catch {
        Write-Info "CUDA wheel install did not complete cleanly. Falling back to default PyPI wheels."
    }

    if (-not $installed) {
        & $VenvPython -m pip install --upgrade torch torchvision torchaudio
        if ($LASTEXITCODE -ne 0) {
            throw "PyTorch installation failed."
        }
    }
}

function Test-PythonImports {
    param(
        [string[]]$ImportNames,
        [string]$Label
    )

    $payload = $ImportNames | ConvertTo-Json -Compress
    $pythonSnippet = @"
import importlib
import json
import sys

names = json.loads(r'''$payload''')
missing = []

for name in names:
    try:
        importlib.import_module(name)
    except Exception as exc:
        missing.append("{}: {}".format(name, exc))

if missing:
    for item in missing:
        print(item)
    sys.exit(1)

print("{}_imports_ok".format(r'''$Label'''))
"@

    & $VenvPython -c $pythonSnippet | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function Get-OllamaExecutable {
    $command = Get-Command "ollama" -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Source
    }

    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"),
        (Join-Path $env:ProgramFiles "Ollama\ollama.exe"),
        "C:\Program Files\Ollama\ollama.exe"
    ) | Select-Object -Unique

    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) {
            return $candidate
        }
    }

    return $null
}

function Test-OllamaService {
    try {
        $null = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -Method Get -TimeoutSec 5
        return $true
    }
    catch {
        return $false
    }
}

function Refresh-OllamaModelIndex {
    $script:OllamaModelIndex = @{}

    if (-not $script:OllamaServiceReady) {
        return
    }

    try {
        $payload = Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -Method Get -TimeoutSec 10
        $models = @()
        if ($payload -and $payload.models) {
            $models = $payload.models
        }

        foreach ($model in $models) {
            $name = ""
            if ($model.name) {
                $name = [string]$model.name
            }
            elseif ($model.model) {
                $name = [string]$model.model
            }

            if ($name) {
                $script:OllamaModelIndex[$name] = $true
            }
        }
    }
    catch {
        Add-SetupWarning("Could not refresh the Ollama model index. $($_.Exception.Message)")
    }
}

function Ensure-OllamaService {
    Write-Step "Checking Ollama"

    $script:OllamaExe = Get-OllamaExecutable
    if ($script:OllamaExe) {
        Write-Info "Ollama executable: $script:OllamaExe"
    }
    else {
        Add-SetupWarning("Ollama CLI was not found on PATH or in the common Windows install locations.")
    }

    if (Test-OllamaService) {
        Write-Info "Ollama service is already responding on http://127.0.0.1:11434."
        $script:OllamaServiceReady = $true
        Refresh-OllamaModelIndex
        return
    }

    if (-not $script:OllamaExe) {
        Add-SetupWarning("Ollama is not running and no local executable was found. Install Ollama from https://ollama.com/download, then rerun this script.")
        return
    }

    Write-Info "Starting Ollama service with 'ollama serve'."
    try {
        Start-Process -FilePath $script:OllamaExe -ArgumentList "serve" -WindowStyle Hidden | Out-Null
    }
    catch {
        Add-SetupWarning("Failed to launch 'ollama serve'. $($_.Exception.Message)")
        return
    }

    for ($attempt = 1; $attempt -le 20; $attempt++) {
        Start-Sleep -Seconds 1
        if (Test-OllamaService) {
            Write-Info "Ollama service is now online."
            $script:OllamaServiceReady = $true
            Refresh-OllamaModelIndex
            return
        }
    }

    Add-SetupWarning("Ollama still did not respond after waiting 20 seconds. Model pulls will be skipped until the service is online.")
}

function Invoke-OllamaPullApi {
    param([string]$Model)

    $body = @{
        model  = $Model
        stream = $false
    } | ConvertTo-Json

    $null = Invoke-RestMethod `
        -Uri "http://127.0.0.1:11434/api/pull" `
        -Method Post `
        -ContentType "application/json" `
        -Body $body `
        -TimeoutSec 3600
}

function Sync-OllamaModel {
    param(
        [string]$Name,
        [string]$Reason,
        [switch]$Optional
    )

    if (-not $script:OllamaServiceReady) {
        Add-SetupWarning("Skipping Ollama model '$Name' because the Ollama service is not available.")
        return
    }

    if ($script:OllamaModelIndex.ContainsKey($Name)) {
        Write-Info "Ollama model already present: $Name"
        return
    }

    Write-Info "Pulling Ollama model '$Name' ($Reason)"

    try {
        if ($script:OllamaExe) {
            & $script:OllamaExe pull $Name
            if ($LASTEXITCODE -ne 0) {
                throw "ollama pull exited with code $LASTEXITCODE"
            }
        }
        else {
            Invoke-OllamaPullApi -Model $Name
        }

        $script:OllamaModelIndex[$Name] = $true
    }
    catch {
        $message = "Model pull failed for '$Name' ($Reason). $($_.Exception.Message)"
        if ($Optional) {
            Add-SetupWarning($message)
            return
        }

        Add-SetupWarning($message)
    }
}

function Sync-HuggingFaceModel {
    param(
        [string]$RepoId,
        [string]$LocalDir,
        [string]$Reason,
        [switch]$Optional
    )

    Write-Info "Caching Hugging Face repo '$RepoId' to '$LocalDir' ($Reason)"
    $targetDir = Split-Path -Parent $LocalDir
    if ($targetDir) {
        New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
    }

    $pythonSnippet = @"
from pathlib import Path
from huggingface_hub import snapshot_download

repo_id = r'''$RepoId'''
local_dir = Path(r'''$LocalDir''')
local_dir.mkdir(parents=True, exist_ok=True)
snapshot_download(repo_id=repo_id, local_dir=str(local_dir))
print(str(local_dir))
"@

    try {
        & $VenvPython -c $pythonSnippet
        if ($LASTEXITCODE -ne 0) {
            throw "huggingface_hub download exited with code $LASTEXITCODE"
        }
    }
    catch {
        $message = "Hugging Face download failed for '$RepoId' ($Reason). $($_.Exception.Message)"
        if ($Optional) {
            Add-SetupWarning($message)
            return
        }

        throw $message
    }
}

Write-Step "Validating Virtual Environment"
Assert-FileExists -Path $VenvPython -Label "Python executable"
Assert-FileExists -Path $VenvPip -Label "pip executable"
Write-Info "Using virtual environment Python: $VenvPython"

$requiredPackages = @(
    "PyQt6",
    "psutil",
    "requests",
    "numpy",
    "watchdog",
    "Pillow",
    "pywin32",
    "huggingface_hub"
)
$requiredImportNames = @(
    "PyQt6",
    "psutil",
    "requests",
    "numpy",
    "PIL",
    "watchdog",
    "huggingface_hub"
)
$recommendedPackages = @(
    "faiss-cpu",
    "transformers",
    "peft",
    "accelerate",
    "safetensors",
    "sentencepiece",
    "ctranslate2",
    "faster-whisper",
    "diffusers"
)
$recommendedImportNames = @(
    "faiss",
    "transformers",
    "peft",
    "accelerate",
    "safetensors",
    "sentencepiece",
    "ctranslate2",
    "faster_whisper",
    "diffusers"
)
$torchImportNames = @(
    "torch",
    "torchvision",
    "torchaudio"
)

$skipCoreInstall = Test-PythonImports -ImportNames $requiredImportNames -Label "core_runtime"
$skipRecommendedInstall = Test-PythonImports -ImportNames $recommendedImportNames -Label "ai_runtime"
$skipTorchInstall = Test-PythonImports -ImportNames $torchImportNames -Label "torch_runtime"

if ($skipCoreInstall -and $skipRecommendedInstall -and $skipTorchInstall) {
    Write-Step "Python Dependency Gate"
    Write-Info "Required Python imports are already present. Skipping pip installs and proceeding to model caching."
}
else {
    Write-Step "Upgrading pip Tooling"
    Invoke-Python -Arguments @("-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel") -Description "Upgrading pip/setuptools/wheel"

    Write-Step "Installing Core Python Dependencies"
    if ($skipCoreInstall) {
        Write-Info "Core runtime imports already present. Skipping core pip install."
    }
    else {
        Invoke-PipInstall -Packages $requiredPackages -Description "Installing core runtime packages"
    }

    Write-Step "Installing AI Runtime Packages"
    if ($skipRecommendedInstall) {
        Write-Info "AI runtime imports already present. Skipping recommended AI pip install."
    }
    else {
        Invoke-PipInstall -Packages $recommendedPackages -Description "Installing recommended AI/runtime packages" -AllowFailure | Out-Null
    }

    if ($skipTorchInstall) {
        Write-Step "Installing PyTorch Stack"
        Write-Info "Torch stack already present. Skipping PyTorch install."
    }
    else {
        Install-TorchStack
    }
}

Write-Step "Python Sanity Check"
$sanitySnippet = @"
import importlib

modules = [
    "PyQt6",
    "psutil",
    "requests",
    "numpy",
    "PIL",
    "watchdog",
    "huggingface_hub",
]

optional_modules = [
    "faiss",
    "torch",
    "transformers",
    "peft",
    "faster_whisper",
    "diffusers",
]

for name in modules:
    importlib.import_module(name)

optional_results = {}
for name in optional_modules:
    try:
        importlib.import_module(name)
        optional_results[name] = "ok"
    except Exception as exc:
        optional_results[name] = "missing: {}".format(exc)

print("python_sanity_ok")
for key, value in optional_results.items():
    print("{}: {}".format(key, value))
"@
& $VenvPython -c $sanitySnippet
if ($LASTEXITCODE -ne 0) {
    throw "Python sanity check failed."
}

Ensure-OllamaService

Write-Step "Caching Ollama Models"
$ollamaModels = @(
    @{ Name = "qwen2.5:7b"; Reason = "Phase 3 DAG nodes in node_registry.py" },
    @{ Name = "nomic-embed-text"; Reason = "Vector engine and semantic search embeddings" },
    @{ Name = "qwen2.5-coder:7b"; Reason = "Director/vector engine CPU summary fallback"; Optional = $true },
    @{ Name = "llama3.1:8b"; Reason = "Director/vector engine CPU summary fallback"; Optional = $true },
    @{ Name = "gemma2:9b"; Reason = "Director/vector engine CPU summary fallback"; Optional = $true },
    @{ Name = "qwen2.5:32b"; Reason = "Swarm agent default model"; Optional = $true },
    @{ Name = "qwen3.5:35b"; Reason = "Replacement for the legacy Elysium core router alias"; Optional = $true },
    @{ Name = "llava:7b"; Reason = "Replacement for the legacy vision lane"; Optional = $true }
)

foreach ($model in $ollamaModels) {
    $isOptional = $false
    if ($model.ContainsKey("Optional")) {
        $isOptional = [bool]$model.Optional
    }

    if ($isOptional) {
        Sync-OllamaModel -Name $model.Name -Reason $model.Reason -Optional
    }
    else {
        Sync-OllamaModel -Name $model.Name -Reason $model.Reason
    }
}

Write-Step "Caching Hugging Face Models"
New-Item -ItemType Directory -Force -Path $HfModelRoot | Out-Null

if (-not $env:HF_TOKEN -and -not $env:HUGGINGFACE_HUB_TOKEN) {
    Add-SetupWarning("No HF token was detected in HF_TOKEN or HUGGINGFACE_HUB_TOKEN. Gated repos such as FLUX.1-dev may fail to download until you authenticate.")
}

$hfModels = @(
    @{
        RepoId   = "black-forest-labs/FLUX.1-dev"
        LocalDir = (Join-Path $HfModelRoot "FLUX.1-dev")
        Reason   = "Legacy genesis_vision router target"
        Optional = $true
    },
    @{
        RepoId   = "dropbox-dash/faster-whisper-large-v3-turbo"
        LocalDir = (Join-Path $HfModelRoot "faster-whisper-large-v3-turbo")
        Reason   = "Legacy transcription router alias"
        Optional = $true
    },
    @{
        RepoId   = "openai/whisper-large-v3-turbo"
        LocalDir = (Join-Path $HfModelRoot "whisper-large-v3-turbo")
        Reason   = "Transformers-compatible Whisper turbo checkpoint"
        Optional = $true
    }
)

foreach ($model in $hfModels) {
    Sync-HuggingFaceModel `
        -RepoId $model.RepoId `
        -LocalDir $model.LocalDir `
        -Reason $model.Reason `
        -Optional:([bool]$model.Optional)
}

Write-Step "Setup Summary"
Write-Host "Workspace root : $RepoRoot"
Write-Host "Virtual env    : $VenvPython"
Write-Host "Ollama service : $($script:OllamaServiceReady)"
Write-Host "Warnings       : $($script:Warnings.Count)"

if ($script:Warnings.Count -gt 0) {
    Write-Host ""
    Write-Host "Warnings:" -ForegroundColor Yellow
    foreach ($warning in $script:Warnings) {
        Write-Host " - $warning" -ForegroundColor Yellow
    }
}
else {
    Write-Host "No warnings recorded." -ForegroundColor Green
}
