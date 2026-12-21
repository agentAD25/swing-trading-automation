#Requires -Version 5.1
# Canonical unattended PAPER runtime cycle. Never prints secrets. LIVE is denied.
# Does not retry uncertain execution. Does not submit historical Test A.

[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONNOUSERSITE = "1"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONPATH = Join-Path $Root "src"
$env:LANE2_UNATTENDED_RUNTIME = "1"

Write-Output "LANE2_UNATTENDED_RUNTIME_CYCLE"
Write-Output "LIVE=DENIED"
& py -3 -m swingtrade.alpaca_paper_production_runtime
exit $LASTEXITCODE
