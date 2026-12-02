$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
# Persistent database volume is intentionally kept.
docker compose down
exit $LASTEXITCODE

