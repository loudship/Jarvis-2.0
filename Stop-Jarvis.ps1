[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

$JarvisRoot = "C:\Jarvis"
$StatePath = Join-Path $JarvisRoot "run\matrix-runtime.json"

function Read-RuntimeState {
    if (-not (Test-Path $StatePath)) {
        return $null
    }
    try {
        return Get-Content -Path $StatePath -Raw | ConvertFrom-Json
    } catch {
        return $null
    }
}

function Invoke-ShutdownRequest {
    param([string]$Url)
    try {
        Invoke-RestMethod -Uri "$Url/__shutdown__" -Method Post -TimeoutSec 3 | Out-Null
        return $true
    } catch {
        return $false
    }
}

function Get-ProcessTree {
    param([int[]]$RootPids)
    $targets = [System.Collections.Generic.HashSet[int]]::new()
    $queue = [System.Collections.Generic.Queue[int]]::new()
    foreach ($processId in $RootPids) {
        if ($processId -gt 0 -and $targets.Add($processId)) {
            $queue.Enqueue($processId)
        }
    }
    while ($queue.Count -gt 0) {
        $current = $queue.Dequeue()
        $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId = $current" -ErrorAction SilentlyContinue)
        foreach ($child in $children) {
            $childPid = [int]$child.ProcessId
            if ($targets.Add($childPid)) {
                $queue.Enqueue($childPid)
            }
        }
    }
    return @($targets)
}

function Stop-ProcessSet {
    param([int[]]$Pids, [switch]$Force)
    foreach ($processId in ($Pids | Sort-Object -Unique)) {
        if ($processId -le 0) {
            continue
        }
        try {
            Stop-Process -Id $processId -Force:$Force.IsPresent -ErrorAction Stop
        } catch {
        }
    }
}

Write-Host ""
Write-Host "===============================================" -ForegroundColor Magenta
Write-Host " JARVIS MATRIX V1 :: GRACEFUL TEARDOWN" -ForegroundColor Magenta
Write-Host "===============================================" -ForegroundColor Magenta

$state = Read-RuntimeState
$backendPid = 0
$httpUrl = "http://127.0.0.1:8000"
$workerPids = @()

if ($state) {
    $backendPid = [int]($state.runtime_pid | ForEach-Object { $_ } | Select-Object -First 1)
    $httpUrl = [string]($state.http_url | ForEach-Object { $_ } | Select-Object -First 1)
    if (-not $httpUrl) {
        $httpUrl = "http://127.0.0.1:8000"
    }
    $workerPids = @($state.worker_pool.workers | ForEach-Object { [int]($_.pid) })
}

Write-Host ("[STOP] Backend PID : {0}" -f $backendPid) -ForegroundColor DarkGray
Write-Host ("[STOP] HTTP URL    : {0}" -f $httpUrl) -ForegroundColor DarkGray

$shutdownAccepted = Invoke-ShutdownRequest -Url $httpUrl
if ($shutdownAccepted) {
    Write-Host "[STOP] Shutdown signal delivered." -ForegroundColor Cyan
} else {
    Write-Host "[STOP] Control endpoint unavailable, falling back to process termination." -ForegroundColor Yellow
}

$deadline = (Get-Date).AddSeconds(15)
while ($backendPid -gt 0 -and (Get-Date) -lt $deadline) {
    if (-not (Get-Process -Id $backendPid -ErrorAction SilentlyContinue)) {
        break
    }
    Start-Sleep -Milliseconds 500
}

$treePids = @()
if ($backendPid -gt 0) {
    $treePids = Get-ProcessTree -RootPids @($backendPid)
}
$targetPids = @((@($treePids) + @($workerPids)) | Where-Object { $_ -gt 0 } | Sort-Object -Unique)

if ($backendPid -gt 0 -and (Get-Process -Id $backendPid -ErrorAction SilentlyContinue)) {
    Write-Host "[STOP] Backend still alive, escalating termination." -ForegroundColor Yellow
    Stop-ProcessSet -Pids @($backendPid) 
    Start-Sleep -Seconds 2
}

$stillRunning = @($targetPids | Where-Object { Get-Process -Id $_ -ErrorAction SilentlyContinue })
if ($stillRunning.Count -gt 0) {
    Write-Host "[STOP] Clearing worker pool descendants and orphans..." -ForegroundColor Yellow
    Stop-ProcessSet -Pids $stillRunning -Force
}

if (Test-Path $StatePath) {
    Remove-Item -Path $StatePath -Force -ErrorAction SilentlyContinue
}

Write-Host "[DONE] Matrix runtime and worker pool teardown complete." -ForegroundColor Green
