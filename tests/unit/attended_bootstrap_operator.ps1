# Windows PowerShell 5.1 attended Lane 4 runner. Do not store passwords.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $Root) { $Root = (Get-Location).Path }
$Python = "C:\Users\AlphaDrip\AppData\Local\Programs\Python\Python313\python.exe"
$Runner = Join-Path $PSScriptRoot "attended_dev_bootstrap_windows.py"

function Show-Target {
    Write-Host "Lane 4 attended development bootstrap"
    Write-Host "Host 127.0.0.1"
    Write-Host "Port 5433"
    Write-Host "Database swingtrade_receipt_dev"
    Write-Host "System identifier 7707684291752896980"
    Write-Host "Administrative actor swingtrade_cluster_admin"
    Write-Host "Migration role swingtrade_migrator"
    Write-Host "Application role swingtrade_app"
    Write-Host "Revision ceiling 0004_instruction_receipts"
    Write-Host "Reduced assurance: shared Windows identity; no cryptographic human proof"
}

Show-Target
if ($args.Count -lt 1) {
    Write-Host "Commands: preflight initialize-state bootstrap activate-tests prepare-test-service run-suite update-source status"
    exit 2
}

& $Python $Runner @args
exit $LASTEXITCODE
