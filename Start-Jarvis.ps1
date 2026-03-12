[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

$JarvisRoot = "C:\Jarvis"
$BackendModule = "core.jarvis.ui.matrix.runtime"
$StatePath = Join-Path $JarvisRoot "run\matrix-runtime.json"
$StdOutLog = Join-Path $JarvisRoot "logs\matrix-runtime.stdout.log"
$StdErrLog = Join-Path $JarvisRoot "logs\matrix-runtime.stderr.log"

function Resolve-JarvisPython {
    $venvCandidates = @(
        (Join-Path $JarvisRoot ".venv\Scripts\python.exe"),
        (Join-Path $JarvisRoot "venv\Scripts\python.exe")
    )
    foreach ($candidate in $venvCandidates) {
        if (Test-Path $candidate) {
            return @{
                Path = $candidate
                PrefixArgs = @()
            }
        }
    }

    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) {
        return @{
            Path = $python.Source
            PrefixArgs = @()
        }
    }

    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        return @{
            Path = $py.Source
            PrefixArgs = @("-3")
        }
    }

    throw "No Python interpreter was found for Jarvis."
}

function Invoke-MatrixHealth {
    param([string]$Url)
    try {
        return Invoke-RestMethod -Uri $Url -Method Get -TimeoutSec 2
    } catch {
        return $null
    }
}

New-Item -ItemType Directory -Force -Path (Join-Path $JarvisRoot "run") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $JarvisRoot "logs") | Out-Null

$env:PYTHONPATH = $JarvisRoot
$env:JARVIS_WORKSPACE_ROOT = $JarvisRoot
$env:JARVIS_MATRIX_STATE_PATH = $StatePath
$env:JARVIS_MATRIX_HTTP_HOST = "127.0.0.1"
$env:JARVIS_MATRIX_HTTP_PORT = "8000"
$env:JARVIS_MATRIX_WS_HOST = "127.0.0.1"
$env:JARVIS_MATRIX_WS_PORT = "8765"

Write-Host ""
Write-Host "===============================================" -ForegroundColor Cyan
Write-Host " JARVIS MATRIX V1 :: ECOSYSTEM BOOT SEQUENCE" -ForegroundColor Cyan
Write-Host "===============================================" -ForegroundColor Cyan
Write-Host (" Root       : {0}" -f $JarvisRoot) -ForegroundColor DarkGray
Write-Host (" State File : {0}" -f $StatePath) -ForegroundColor DarkGray

$python = Resolve-JarvisPython
$launchArgs = @($python.PrefixArgs) + @("-m", $BackendModule)

$existing = Invoke-MatrixHealth -Url "http://127.0.0.1:8000/__health__"
if ($existing) {
    Write-Host ("[READY] Matrix runtime already online at {0}" -f $existing.http_url) -ForegroundColor Green
    Start-Process $existing.http_url | Out-Null
    return
}

Write-Host ("[BOOT] Python     : {0}" -f $python.Path) -ForegroundColor DarkGray
Write-Host ("[BOOT] Entrypoint : python {0}" -f ($launchArgs -join " ")) -ForegroundColor DarkGray
Write-Host "[BOOT] Starting Matrix runtime..." -ForegroundColor Cyan

$process = Start-Process `
    -FilePath $python.Path `
    -ArgumentList $launchArgs `
    -WorkingDirectory $JarvisRoot `
    -PassThru `
    -RedirectStandardOutput $StdOutLog `
    -RedirectStandardError $StdErrLog

$health = $null
$deadline = (Get-Date).AddSeconds(60)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 500
    $health = Invoke-MatrixHealth -Url "http://127.0.0.1:8000/__health__"
    if ($health) {
        break
    }
    if ($process.HasExited) {
        break
    }
}

if (-not $health) {
    if (-not $process.HasExited) {
        Stop-Process -Id $process.Id -ErrorAction SilentlyContinue
    }
    Write-Host "[FAULT] Matrix runtime failed to come online." -ForegroundColor Red
    Write-Host (" StdOut Log : {0}" -f $StdOutLog) -ForegroundColor Yellow
    Write-Host (" StdErr Log : {0}" -f $StdErrLog) -ForegroundColor Yellow
    exit 1
}

Write-Host ("[READY] HTTP  : {0}" -f $health.http_url) -ForegroundColor Green
Write-Host ("[READY] Bridge: {0}" -f $health.ws_url) -ForegroundColor Green
Write-Host ("[READY] PID   : {0}" -f $health.runtime_pid) -ForegroundColor Green

Start-Process $health.http_url | Out-Null
