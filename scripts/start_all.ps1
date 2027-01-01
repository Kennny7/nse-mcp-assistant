<#
.SYNOPSIS
  One-command startup script for NSE MCP Assistant (Docker, observability, Angular UI, browser tabs).
.DESCRIPTION
  1. Ensures data volume directories and .env exist.
  2. Starts Docker Desktop automatically if not running and waits for engine readiness.
  3. Audits every host port against running processes AND Windows excluded/firewall ranges;
     auto-reassigns free host ports when occupied (ignoring ports already held by nse-* containers).
  4. Starts postgres, redis, qdrant -> waits healthy -> runs Alembic migrations -> starts api, worker, caddy.
  5. Starts observability stack (tempo, prometheus, loki, grafana) unless -SkipObs is passed.
  6. Writes desktop/public/runtime-config.json with actual resolved ports and starts the Angular UI.
  7. Opens browser tabs for visual interfaces (UI, OpenAPI Docs, Grafana, Prometheus).
#>
param(
    [switch]$SkipObs,
    [switch]$SkipUi,
    [switch]$NoBrowser,
    [switch]$ReplayMode,
    [int]$DockerWaitSeconds = 150
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

function Write-Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "  [OK] $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "  [WARN] $msg" -ForegroundColor Yellow }

# 1. Create host-mounted volume directories
Write-Step "Ensuring volume directories and .env"
$dataDirs = @(
    "data/postgres", "data/redis", "data/qdrant", "data/eval/runs",
    "data/caddy", "data/tempo", "data/prometheus", "data/loki", "data/grafana"
)
foreach ($d in $dataDirs) {
    if (-not (Test-Path $d)) { New-Item -ItemType Directory -Path $d -Force | Out-Null }
}
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Warn "Created .env from .env.example. Add API keys (GROQ_API_KEY / HF_TOKEN) if needed."
}
Write-Ok "Volume directories and .env ready"

# 2. Ensure Docker Desktop daemon is running
Write-Step "Checking Docker Engine"
function Test-DockerReady {
    try {
        $null = docker info --format '{{.ServerVersion}}' 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

if (-not (Test-DockerReady)) {
    $dockerExe = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    if (-not (Test-Path $dockerExe)) {
        throw "Docker Desktop not found at '$dockerExe'. Please install or start Docker first."
    }
    Write-Warn "Docker Engine not running. Launching Docker Desktop..."
    Start-Process $dockerExe
    $deadline = (Get-Date).AddSeconds($DockerWaitSeconds)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 3
        if (Test-DockerReady) { break }
        Write-Host "." -NoNewline
    }
    Write-Host ""
    if (-not (Test-DockerReady)) {
        throw "Docker Engine did not become ready within $DockerWaitSeconds seconds."
    }
}
$dockerVer = docker info --format '{{.ServerVersion}}'
Write-Ok "Docker Engine ready (v$dockerVer)"

# 3. Inspect Windows excluded TCP port ranges (Hyper-V / WinNAT / firewall reservations)
function Get-ExcludedPortRanges {
    $ranges = @()
    try {
        $out = netsh interface ipv4 show excludedportrange protocol=tcp 2>$null
        foreach ($line in $out) {
            if ($line -match '^\s*(\d+)\s+(\d+)\s*') {
                $ranges += [pscustomobject]@{ Start = [int]$matches[1]; End = [int]$matches[2] }
            }
        }
    } catch {}
    return $ranges
}

function Test-PortExcluded([int]$port, $ranges) {
    foreach ($r in $ranges) {
        if ($port -ge $r.Start -and $port -le $r.End) { return $true }
    }
    return $false
}

function Get-ContainerPortMap([string]$containerName) {
    $ports = @()
    try {
        $json = docker inspect -f '{{json .NetworkSettings.Ports}}' $containerName 2>$null
        if ($LASTEXITCODE -eq 0 -and $json -and $json -ne "null") {
            $obj = $json | ConvertFrom-Json
            foreach ($prop in $obj.PSObject.Properties) {
                if ($prop.Value) {
                    foreach ($binding in $prop.Value) {
                        if ($binding.HostPort) { $ports += [int]$binding.HostPort }
                    }
                }
            }
        }
    } catch {}
    return $ports
}

function Test-PortFree([int]$port, $excludedRanges) {
    if (Test-PortExcluded $port $excludedRanges) { return $false }
    $listeners = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue
    if ($listeners) { return $false }
    try {
        $tcp = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $port)
        $tcp.Start()
        $tcp.Stop()
        return $true
    } catch { return $false }
}

function Get-PortOwnerDesc([int]$port) {
    $conn = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $conn) { return "reserved/excluded range" }
    $proc = Get-Process -Id $conn.OwningProcess -ErrorAction SilentlyContinue
    if ($proc) { return "$($proc.ProcessName) (PID $($conn.OwningProcess))" }
    return "PID $($conn.OwningProcess)"
}

Write-Step "Auditing host ports and firewall/excluded ranges"
$excluded = Get-ExcludedPortRanges
$portSpecs = @(
    @{ Env = "POSTGRES_HOST_PORT";       Default = 5432; Container = "nse-postgres";   Label = "PostgreSQL 16" },
    @{ Env = "REDIS_HOST_PORT";          Default = 6379; Container = "nse-redis";      Label = "Redis 7" },
    @{ Env = "QDRANT_HTTP_HOST_PORT";    Default = 6333; Container = "nse-qdrant";     Label = "Qdrant HTTP" },
    @{ Env = "QDRANT_GRPC_HOST_PORT";    Default = 6334; Container = "nse-qdrant";     Label = "Qdrant gRPC" },
    @{ Env = "API_HOST_PORT";            Default = 8000; Container = "nse-api";        Label = "FastAPI API" },
    @{ Env = "CADDY_HOST_PORT";          Default = 8080; Container = "nse-caddy";      Label = "Caddy Proxy" }
)
if (-not $SkipObs) {
    $portSpecs += @(
        @{ Env = "TEMPO_HTTP_HOST_PORT";      Default = 3200; Container = "nse-tempo";      Label = "Tempo HTTP" },
        @{ Env = "TEMPO_OTLP_GRPC_HOST_PORT"; Default = 4317; Container = "nse-tempo";      Label = "Tempo OTLP gRPC" },
        @{ Env = "TEMPO_OTLP_HTTP_HOST_PORT"; Default = 4318; Container = "nse-tempo";      Label = "Tempo OTLP HTTP" },
        @{ Env = "PROMETHEUS_HOST_PORT";      Default = 9090; Container = "nse-prometheus"; Label = "Prometheus" },
        @{ Env = "LOKI_HOST_PORT";            Default = 3100; Container = "nse-loki";       Label = "Loki" },
        @{ Env = "GRAFANA_HOST_PORT";         Default = 3000; Container = "nse-grafana";    Label = "Grafana" }
    )
}
if (-not $SkipUi) {
    $portSpecs += @(@{ Env = "UI_HOST_PORT"; Default = 4200; Container = ""; Label = "Angular UI" })
}

$resolved = @{}
$usedByUs = [System.Collections.Generic.HashSet[int]]::new()
$portRows = @()

foreach ($spec in $portSpecs) {
    $existing = if ($spec.Container) { Get-ContainerPortMap $spec.Container } else { @() }
    $chosen = $null
    $note = "free"

    if ($existing -contains $spec.Default) {
        $chosen = $spec.Default
        $note = "reused ($($spec.Container))"
    } elseif ((Test-PortFree $spec.Default $excluded) -and (-not $usedByUs.Contains($spec.Default))) {
        $chosen = $spec.Default
    } else {
        $owner = Get-PortOwnerDesc $spec.Default
        $candidate = $spec.Default + 1
        while ($candidate -lt ($spec.Default + 100)) {
            if ((Test-PortFree $candidate $excluded) -and (-not $usedByUs.Contains($candidate))) {
                $chosen = $candidate
                $note = "reassigned ($($spec.Default) busy: $owner)"
                break
            }
            $candidate++
        }
        if (-not $chosen) { throw "Could not find free port near $($spec.Default) for $($spec.Label)." }
    }
    [void]$usedByUs.Add($chosen)
    $resolved[$spec.Env] = $chosen
    Set-Item -Path "Env:$($spec.Env)" -Value "$chosen"
    $portRows += [pscustomobject]@{ Service = $spec.Label; Default = $spec.Default; Assigned = $chosen; Status = $note }
}
$portRows | Format-Table -AutoSize

# Optional replay mode override for offline demos
if ($ReplayMode) {
    $env:NSE_MCP_REPLAY_MODE = "true"
    Write-Warn "NSE_MCP_REPLAY_MODE=true (using captured fixture payloads)"
}

# 4. Start stateful infra
Write-Step "Starting PostgreSQL, Redis, and Qdrant"
docker compose up -d postgres redis qdrant
if ($LASTEXITCODE -ne 0) { throw "Failed to start stateful services." }

function Wait-ContainerHealthy([string]$name, [int]$timeoutSec = 90) {
    $end = (Get-Date).AddSeconds($timeoutSec)
    while ((Get-Date) -lt $end) {
        $status = docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' $name 2>$null
        if ($status -eq "healthy" -or $status -eq "running") {
            if ($status -eq "healthy") { Write-Ok "$name is healthy"; return }
        }
        Start-Sleep -Seconds 2
    }
    Write-Warn "$name did not report healthy within ${timeoutSec}s (continuing)"
}

Wait-ContainerHealthy "nse-postgres" 90
Wait-ContainerHealthy "nse-redis" 60
Wait-ContainerHealthy "nse-qdrant" 60

# 5. Run Alembic migrations
Write-Step "Running PostgreSQL migrations (Alembic)"
docker compose run --rm api alembic upgrade head
if ($LASTEXITCODE -ne 0) { throw "Alembic migrations failed." }
Write-Ok "Database schema up to date"

# 6. Start core application services
Write-Step "Starting API, Redis Streams worker, and Caddy reverse proxy"
docker compose up -d api worker caddy
if ($LASTEXITCODE -ne 0) { throw "Failed to start api/worker/caddy." }

# 7. Start observability stack
if (-not $SkipObs) {
    Write-Step "Starting observability stack (Tempo, Prometheus, Loki, Grafana)"
    docker compose -f docker-compose.yml -f docker-compose.observability.yml up -d tempo prometheus loki grafana
    if ($LASTEXITCODE -ne 0) { throw "Failed to start observability stack." }
    Write-Ok "Observability stack started"
}

# 8. Wait for API readiness
$apiUrl = "http://localhost:$($resolved['API_HOST_PORT'])"
$caddyUrl = "http://localhost:$($resolved['CADDY_HOST_PORT'])"
Write-Step "Waiting for $apiUrl/readyz"
$ready = $false
$end = (Get-Date).AddSeconds(90)
while ((Get-Date) -lt $end) {
    try {
        $r = Invoke-WebRequest -Uri "$apiUrl/readyz" -TimeoutSec 4 -UseBasicParsing -ErrorAction Stop
        if ($r.StatusCode -eq 200) { $ready = $true; break }
    } catch {}
    Start-Sleep -Seconds 2
}
if ($ready) { Write-Ok "API ready at $apiUrl" } else { Write-Warn "API /readyz not ready yet; inspect: docker compose logs api" }

# 9. Write dynamic runtime config for Angular/Tauri UI & optionally start UI dev server
$uiUrl = ""
if (-not $SkipUi) {
    Write-Step "Preparing Angular workbench UI"
    $cfgDir = Join-Path $RepoRoot "desktop\public"
    if (-not (Test-Path $cfgDir)) { New-Item -ItemType Directory -Path $cfgDir -Force | Out-Null }
    $runtimeCfg = @{
        apiBaseUrl = $apiUrl
        proxyUrl   = $caddyUrl
        grafanaUrl = if (-not $SkipObs) { "http://localhost:$($resolved['GRAFANA_HOST_PORT'])/d/nse-mcp-assistant-overview" } else { "" }
        lokiUrl    = if (-not $SkipObs) { "http://localhost:$($resolved['GRAFANA_HOST_PORT'])/explore" } else { "" }
        promUrl    = if (-not $SkipObs) { "http://localhost:$($resolved['PROMETHEUS_HOST_PORT'])" } else { "" }
        tempoUrl   = if (-not $SkipObs) { "http://localhost:$($resolved['TEMPO_HTTP_HOST_PORT'])/ready" } else { "" }
    } | ConvertTo-Json -Depth 3
    Set-Content -Path (Join-Path $cfgDir "runtime-config.json") -Value $runtimeCfg -Encoding UTF8

    $uiPort = $resolved['UI_HOST_PORT']
    $uiUrl = "http://localhost:$uiPort"
    Push-Location (Join-Path $RepoRoot "desktop")
    try {
        if (-not (Test-Path "node_modules")) {
            Write-Host "  Installing Angular dependencies (npm install)..."
            npm install
        }
        $cmd = "Set-Location '$RepoRoot\desktop'; npx ng serve --host 127.0.0.1 --port $uiPort"
        Start-Process powershell -ArgumentList "-NoExit", "-Command", $cmd
        Write-Ok "Angular UI launching on $uiUrl"
    } finally {
        Pop-Location
    }

    # Brief wait for dev server
    $endUi = (Get-Date).AddSeconds(45)
    while ((Get-Date) -lt $endUi) {
        try {
            $ru = Invoke-WebRequest -Uri $uiUrl -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
            if ($ru.StatusCode -eq 200) { break }
        } catch {}
        Start-Sleep -Seconds 2
    }
}

# 10. Open browser tabs for visual interfaces
if (-not $NoBrowser) {
    Write-Step "Opening browser tabs for visual services"
    $urls = @()
    if ($uiUrl) { $urls += $uiUrl }
    $urls += "$apiUrl/docs"
    if (-not $SkipObs) {
        $urls += "http://localhost:$($resolved['GRAFANA_HOST_PORT'])/d/nse-mcp-assistant-overview"
        $urls += "http://localhost:$($resolved['PROMETHEUS_HOST_PORT'])"
    }
    foreach ($u in $urls) {
        Write-Host "  Opening $u"
        Start-Process $u
    }
}

Write-Step "All requested services started"
Write-Host "  API (direct):     $apiUrl"
Write-Host "  OpenAPI docs:     $apiUrl/docs"
Write-Host "  Caddy proxy:      $caddyUrl"
if ($uiUrl) { Write-Host "  Angular UI:       $uiUrl" }
if (-not $SkipObs) {
    Write-Host "  Grafana:          http://localhost:$($resolved['GRAFANA_HOST_PORT']) (admin / admin)"
    Write-Host "  Prometheus:       http://localhost:$($resolved['PROMETHEUS_HOST_PORT'])"
    Write-Host "  Tempo / Loki:     queried via Grafana Explore"
}
Write-Host "`nStop everything cleanly with: .\scripts\stop_all.ps1"
