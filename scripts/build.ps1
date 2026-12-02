$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
docker compose build
if ($LASTEXITCODE -ne 0) { throw 'Docker build failed; check Docker Engine and POSTGRES_PASSWORD in .env' }

