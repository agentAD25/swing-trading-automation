# M13.1 attended PAPER read procedure. Windows PowerShell 5.1.
# Invoke with -File from an interactive console on the integrated checkout.
# Dot-sourcing is refused. Stage B starts a session only after the operator
# types the confirmation. Stage E initializes a missing broker-read ledger
# before Stage D checks budgets. Stage F is the only five-GET sequence.
# This script does not open PostgreSQL and does not submit an order.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\m13_1_attended_read_acceptance.ps1 -Stage A

[CmdletBinding()]
param(
    [string]$Stage = ""
)

$ErrorActionPreference = "Stop"

if ($MyInvocation.InvocationName -eq ".") {
    Write-Output "M13_1_STAGE_DENIED"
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
    Invoke-Runner "inspect"
}
if ($Stage -eq "B") {
    Invoke-Runner "begin-session"
}
if ($Stage -eq "C") {
    Invoke-Runner "preflight"
}
if ($Stage -eq "E") {
    Invoke-Runner "init-broker-ledger"
}
if ($Stage -eq "D") {
    Invoke-Runner "budget"
}
if ($Stage -eq "F") {
    Invoke-Runner "reads"
}
if ($Stage -eq "R") {
    Invoke-Runner "rehearsal"
}
Write-Output "M13_1_STAGE_DENIED"
exit 1
