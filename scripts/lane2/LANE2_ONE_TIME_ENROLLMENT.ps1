#Requires -Version 5.1
# One-time Lane 2 enrollment launcher. Secrets are never stored in this file.
# Launching this reviewed source-bound script is operator attendance for
# replacement-root creation, custody enrollment, and public-key attestation.
# It does not submit orders. LIVE is denied.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path (Join-Path $Root "src\swingtrade\alpaca_paper_one_time_enrollment.py"))) {
    $Root = (Get-Location).Path
}
$env:PYTHONPATH = Join-Path $Root "src"
Write-Output "LANE2_ONE_TIME_ENROLLMENT"
Write-Output "LIVE=DENIED"
Write-Output "SUBMIT_CALLS=0"
py -3 -m swingtrade.alpaca_paper_one_time_enrollment
exit $LASTEXITCODE
