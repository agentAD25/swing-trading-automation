# Monday M13 attended PAPER procedure. Windows PowerShell 5.1.
# Invoke with -File from the checkout. Dot-sourcing is refused.
# Stages A, B, and D call the Python runner. Stages C and E do not connect.
# Stages F and G stay blocked. An earlier stage does not enable a later one.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\m13_paper_read_acceptance.ps1 -Stage A

[CmdletBinding()]
param(
    [string]$Stage = ""
)

$ErrorActionPreference = "Stop"

if ($MyInvocation.InvocationName -eq ".") {
    Write-Output "M13_STAGE_DENIED"
    exit 1
}

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root
$env:PYTHONPATH = "src"

function Invoke-Runner {
    param([string]$Command)
    & py -3 -m swingtrade.alpaca_paper_m13_acceptance $Command
    exit $LASTEXITCODE
}

if ($Stage -eq "A") {
    Invoke-Runner "preflight"
}
if ($Stage -eq "B") {
    Invoke-Runner "reads"
}
if ($Stage -eq "C") {
    Invoke-Runner "postgres-rehearsal"
}
if ($Stage -eq "D") {
    Invoke-Runner "rehearsal"
}
if ($Stage -eq "E") {
    Invoke-Runner "app-database"
}
if ($Stage -eq "F") {
    Invoke-Runner "order"
}
if ($Stage -eq "G") {
    Write-Output "M13_STAGE_G_BLOCKED ORDER_DURABILITY_UNAVAILABLE"
    exit 1
}
Write-Output "M13_STAGE_DENIED"
exit 1
