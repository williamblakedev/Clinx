# Start the Clinx stack with Docker Compose.
# Usage (from repo root):
#   .\scripts\start-docker.ps1
#   .\scripts\start-docker.ps1 -Detached

param(
    [switch]$Detached
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "Checking Docker..." -ForegroundColor Cyan
try {
    docker info *> $null
} catch {
    Write-Host "Docker is not running. Start Docker Desktop, wait until it is ready, then run this script again." -ForegroundColor Red
    exit 1
}

if (-not (Test-Path ".env")) {
    Write-Host "Creating .env from .env.example..." -ForegroundColor Yellow
    Copy-Item ".env.example" ".env"
    Write-Host "Edit .env to set ANTHROPIC_API_KEY, or keep LLM_STUB=true for a credential-free demo." -ForegroundColor Yellow
}

$args = @("compose", "up", "--build")
if ($Detached) { $args += "-d" }

Write-Host "Starting Clinx (docker compose up --build)..." -ForegroundColor Cyan
docker @args

if ($LASTEXITCODE -eq 0 -and $Detached) {
    Write-Host ""
    Write-Host "Clinx is running:" -ForegroundColor Green
    Write-Host "  Frontend  http://localhost:3000"
    Write-Host "  API docs  http://localhost:8000/docs"
    Write-Host "  MinIO UI  http://localhost:9001  (user/pass from .env)"
}
