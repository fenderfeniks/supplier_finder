$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
docker compose up --build -d
if ($LASTEXITCODE -ne 0) { throw 'Docker Compose startup failed' }
Write-Output 'App: http://localhost:8501'

