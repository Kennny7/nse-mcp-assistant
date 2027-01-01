<#
.SYNOPSIS
  Stop all NSE MCP Assistant Docker containers (core + observability) and free ports.
#>
param(
    [switch]$RemoveVolumes
)

$ErrorActionPreference = "Continue"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

Write-Host "==> Stopping Docker Compose stacks (core + observability)" -ForegroundColor Cyan
if ($RemoveVolumes) {
    docker compose -f docker-compose.yml -f docker-compose.observability.yml down -v
} else {
    docker compose -f docker-compose.yml -f docker-compose.observability.yml down
}
Write-Host "  [OK] Containers stopped. Note: close the Angular dev server window manually if open." -ForegroundColor Green
