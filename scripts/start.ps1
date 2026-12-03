[CmdletBinding()]
param(
    [switch]$NoBrowser
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Write-Info([string]$Message) {
    Write-Host "[virtual-society] $Message" -ForegroundColor Cyan
}

function Write-Ok([string]$Message) {
    Write-Host "[ok] $Message" -ForegroundColor Green
}

function Write-Warn([string]$Message) {
    Write-Host "[warn] $Message" -ForegroundColor Yellow
}

function Write-Fail([string]$Message) {
    Write-Host "[error] $Message" -ForegroundColor Red
}

function Test-LocalModelInstalled {
    param(
        [string]$ConfiguredModel,
        [string[]]$InstalledModels
    )
    $target = $ConfiguredModel.Trim()
    if (-not $target) {
        return $false
    }
    if ($InstalledModels -contains $target) {
        return $true
    }
    $lastSegment = ($target -split "/")[-1]
    if (-not $lastSegment.Contains(":")) {
        return ($InstalledModels -contains "${target}:latest")
    }
    return $false
}

function Test-TcpPortOpen {
    param(
        [string]$HostName,
        [int]$PortNumber,
        [int]$TimeoutMs = 400
    )
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect($HostName, $PortNumber, $null, $null)
        $connected = $async.AsyncWaitHandle.WaitOne($TimeoutMs, $false)
        if (-not $connected) {
            return $false
        }
        $client.EndConnect($async) | Out-Null
        return $true
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Test-BackendHealthy {
    param(
        [string]$HealthUrl
    )
    try {
        $resp = Invoke-RestMethod -Uri $HealthUrl -Method Get -TimeoutSec 2
        return ($null -ne $resp -and $resp.status -eq "ok" -and $resp.service -eq "virtual-society-backend")
    } catch {
        return $false
    }
}

function Show-LogTail {
    param(
        [string]$Label,
        [string]$Path
    )
    if (Test-Path $Path) {
        Write-Host "--- $Label ($Path) ---" -ForegroundColor DarkGray
        Get-Content -Path $Path -Tail 30 | ForEach-Object { Write-Host $_ }
    }
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..")).Path
$BackendDir = Join-Path $RepoRoot "apps\backend"
$WebDir = Join-Path $RepoRoot "apps\web"
$DistDir = Join-Path $WebDir "dist"
$IndexHtml = Join-Path $DistDir "index.html"

Write-Info "Repository root: $RepoRoot"

# 1. Check required CLI prerequisites.
$UvCmd = Get-Command uv -ErrorAction SilentlyContinue
if ($null -eq $UvCmd) {
    Write-Fail "'uv' is not installed or not on PATH."
    Write-Host "Install uv cleanly on Windows: powershell -ExecutionPolicy ByPass -c `"irm https://astral.sh/uv/install.ps1 | iex`""
    exit 1
}

$PnpmCmd = Get-Command pnpm -ErrorAction SilentlyContinue
if ($null -eq $PnpmCmd) {
    Write-Fail "'pnpm' is not installed or not on PATH."
    Write-Host "Install Node.js 22+ and pnpm (e.g. 'corepack enable pnpm' or 'npm install -g pnpm')."
    exit 1
}

# 2. Verify Python 3.12+ & backend environment via uv and read effective backend settings.
$VenvDir = Join-Path $BackendDir ".venv"
if (-not (Test-Path $VenvDir)) {
    Write-Info "Backend virtual environment missing; running 'uv sync --frozen'..."
    & $UvCmd.Source --directory $BackendDir sync --frozen
    if ($LASTEXITCODE -ne 0) {
        Write-Fail "Failed to install backend dependencies via 'uv sync --frozen'."
        exit 1
    }
}

$ProbeScript = @"
import json, os, sys
if sys.version_info < (3, 12):
    raise SystemExit(f"Python 3.12+ required, found {sys.version}")
from virtual_society.api.main import app as _app  # noqa: F401
from virtual_society.gateway.router import ModelRouterConfig
cfg = ModelRouterConfig.from_env()
print(json.dumps({
    "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
    "python_executable": sys.executable,
    "ollama_base_url": cfg.ollama_base_url,
    "ollama_model": cfg.ollama_model,
    "api_host": (os.getenv("API_HOST") or "127.0.0.1").strip() or "127.0.0.1",
    "api_port": int((os.getenv("API_PORT") or "8000").strip() or "8000"),
}))
"@

$PrevErrorAction = $ErrorActionPreference
$ErrorActionPreference = "Continue"
$ProbeRaw = ($ProbeScript | & $UvCmd.Source --directory $BackendDir run python - 2>&1)
$ProbeExit = $LASTEXITCODE
$ErrorActionPreference = $PrevErrorAction
if ($ProbeExit -ne 0) {
    Write-Fail "Python 3.12+ / backend dependency check failed."
    $ProbeRaw | ForEach-Object { Write-Host $_ }
    Write-Host "Try running: uv --directory `"$BackendDir`" sync"
    exit 1
}

try {
    $ProbeJsonLine = ($ProbeRaw | Select-Object -Last 1)
    $RuntimeCfg = $ProbeJsonLine | ConvertFrom-Json
} catch {
    Write-Fail "Could not parse backend configuration output."
    $ProbeRaw | ForEach-Object { Write-Host $_ }
    exit 1
}

$BindHost = [string]$RuntimeCfg.api_host
$BindPort = [int]$RuntimeCfg.api_port
$PythonExe = [string]$RuntimeCfg.python_executable
$OllamaBaseUrl = ([string]$RuntimeCfg.ollama_base_url).TrimEnd("/")
$OllamaModel = [string]$RuntimeCfg.ollama_model
$AppUrl = "http://${BindHost}:${BindPort}"
$HealthUrl = "${AppUrl}/health"

Write-Ok "Python $($RuntimeCfg.python) via uv ready."

# 3. Ensure frontend dependencies and an up-to-date production build.
$NodeModulesDir = Join-Path $WebDir "node_modules"
if (-not (Test-Path $NodeModulesDir)) {
    Write-Info "Installing frontend dependencies with 'pnpm install --frozen-lockfile'..."
    & $PnpmCmd.Source --dir $WebDir install --frozen-lockfile
    if ($LASTEXITCODE -ne 0) {
        Write-Fail "Frontend dependency installation failed."
        exit 1
    }
}

$NeedsBuild = $false
$BuildReason = ""
if (-not (Test-Path $IndexHtml)) {
    $NeedsBuild = $true
    $BuildReason = "production build not found"
} else {
    $DistTime = (Get-Item $IndexHtml).LastWriteTimeUtc
    $WatchInputs = @()
    foreach ($RelPath in @("index.html", "package.json", "pnpm-lock.yaml", "tsconfig.json", "vite.config.ts")) {
        $Candidate = Join-Path $WebDir $RelPath
        if (Test-Path $Candidate) {
            $WatchInputs += (Get-Item $Candidate)
        }
    }
    $SrcDir = Join-Path $WebDir "src"
    if (Test-Path $SrcDir) {
        $WatchInputs += Get-ChildItem -Path $SrcDir -Recurse -File
    }
    $NewerFile = $WatchInputs | Where-Object { $_.LastWriteTimeUtc -gt $DistTime } | Select-Object -First 1
    if ($null -ne $NewerFile) {
        $NeedsBuild = $true
        $BuildReason = "frontend sources modified after last build"
    }
}

if ($NeedsBuild) {
    Write-Info "Building frontend bundle ($BuildReason)..."
    & $PnpmCmd.Source --dir $WebDir build
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $IndexHtml)) {
        Write-Fail "Frontend production build failed; '$IndexHtml' was not produced."
        exit 1
    }
    Write-Ok "Frontend bundle built at apps/web/dist."
} else {
    Write-Ok "Frontend bundle is up to date (reusing apps/web/dist)."
}

# 4. Check Ollama HTTP API readiness without invoking inference or spawning duplicate servers.
try {
    $TagsResponse = Invoke-RestMethod -Uri "${OllamaBaseUrl}/api/tags" -Method Get -TimeoutSec 3
    $InstalledModels = @()
    if ($null -ne $TagsResponse -and $null -ne $TagsResponse.models) {
        foreach ($M in $TagsResponse.models) {
            if ($M.name) { $InstalledModels += [string]$M.name }
            if ($M.model -and ($InstalledModels -notcontains [string]$M.model)) {
                $InstalledModels += [string]$M.model
            }
        }
    }

    if (Test-LocalModelInstalled -ConfiguredModel $OllamaModel -InstalledModels $InstalledModels) {
        Write-Ok "Ollama ready at $OllamaBaseUrl (model '$OllamaModel' installed)."
    } else {
        Write-Warn "Ollama is reachable at $OllamaBaseUrl, but configured model '$OllamaModel' is not installed."
        Write-Host "  Existing discussions can still be browsed. To enable local AI responses, run:"
        Write-Host "    ollama pull $OllamaModel"
    }
} catch {
    Write-Warn "Ollama is not reachable at $OllamaBaseUrl."
    Write-Host "  Existing discussions can still be browsed, and new discussions will pause cleanly until Ollama is running."
    Write-Host "  To enable local AI responses, start Ollama and pull the model:"
    Write-Host "    ollama serve"
    Write-Host "    ollama pull $OllamaModel"
}

# 5. Prevent duplicate backend instances or silent port hijacking.
if (Test-BackendHealthy -HealthUrl $HealthUrl) {
    Write-Ok "Virtual Society is already running at $AppUrl."
    if (-not $NoBrowser) {
        Start-Process $AppUrl | Out-Null
    }
    exit 0
}

if (Test-TcpPortOpen -HostName $BindHost -PortNumber $BindPort) {
    Write-Fail "Port $BindPort on $BindHost is already in use by another process (and is not Virtual Society /health)."
    Write-Host "Free port $BindPort or set API_PORT=<port> before launching."
    Write-Host "Inspect the owning PID with: netstat -ano | findstr :$BindPort"
    exit 1
}

# 6. Prepare local runtime logs outside tracked source directories.
$LogRoot = if ($env:LOCALAPPDATA) {
    Join-Path $env:LOCALAPPDATA "VirtualSociety\logs"
} else {
    Join-Path $RepoRoot ".local\logs"
}
New-Item -ItemType Directory -Path $LogRoot -Force | Out-Null
$RunStamp = Get-Date -Format "yyyyMMdd-HHmmss"
$StdoutLog = Join-Path $LogRoot "backend-$RunStamp.out.log"
$StderrLog = Join-Path $LogRoot "backend-$RunStamp.err.log"

$env:VIRTUAL_SOCIETY_SERVE_FRONTEND = "true"
$env:VIRTUAL_SOCIETY_FRONTEND_DIST = $DistDir

Write-Info "Starting Virtual Society on $AppUrl..."
$UvicornArgs = @(
    "-m", "uvicorn",
    "virtual_society.api.main:app",
    "--host", $BindHost,
    "--port", "$BindPort"
)

$ServerProcess = Start-Process `
    -FilePath $PythonExe `
    -ArgumentList $UvicornArgs `
    -WorkingDirectory $BackendDir `
    -RedirectStandardOutput $StdoutLog `
    -RedirectStandardError $StderrLog `
    -WindowStyle Hidden `
    -PassThru

$MaxWaitSeconds = 25
$Deadline = (Get-Date).AddSeconds($MaxWaitSeconds)
$Healthy = $false

while ((Get-Date) -lt $Deadline) {
    if ($ServerProcess.HasExited) {
        break
    }
    if (Test-BackendHealthy -HealthUrl $HealthUrl) {
        $Healthy = $true
        break
    }
    Start-Sleep -Milliseconds 250
}

if (-not $Healthy) {
    if (-not $ServerProcess.HasExited) {
        Write-Fail "Virtual Society did not become healthy at $HealthUrl within $MaxWaitSeconds seconds."
        Stop-Process -Id $ServerProcess.Id -ErrorAction SilentlyContinue
    } else {
        Write-Fail "Virtual Society server exited early with code $($ServerProcess.ExitCode)."
    }
    Show-LogTail -Label "stdout" -Path $StdoutLog
    Show-LogTail -Label "stderr" -Path $StderrLog
    exit 1
}

$PidFile = Join-Path $LogRoot "server.pid"
Set-Content -Path $PidFile -Value "$($ServerProcess.Id)" -Encoding ASCII

Write-Ok "Virtual Society is running at $AppUrl (PID: $($ServerProcess.Id))."
Write-Info "Logs: $StdoutLog"
Write-Info "Stop the server anytime with: Stop-Process -Id $($ServerProcess.Id)"

if (-not $NoBrowser) {
    Start-Process $AppUrl | Out-Null
}
