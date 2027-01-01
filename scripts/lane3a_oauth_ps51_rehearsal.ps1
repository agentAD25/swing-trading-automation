# PowerShell 5.1 isolated Lane 3A OAuth callback and commissioning-chain rehearsal.
# Uses production application code and real loopback HTTP. No Google HTTPS,
# Credential Manager enrollment, Gmail send, or LIVE.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Write-Host "PS_VERSION=$($PSVersionTable.PSVersion.ToString())"
Write-Host "REHEARSAL_ROOT=$Root"
Set-Location $Root
$env:PYTHONPATH = Join-Path $Root "src"
$env:PYTHONUTF8 = "1"
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONNOUSERSITE = "1"

py -3 -m pytest tests/unit/test_lane3a_oauth_loopback.py tests/unit/test_lane3a_oauth_commissioning_chain.py tests/unit/test_lane3a_custody_oauth.py tests/unit/test_lane3a_commissioning_driver.py tests/unit/test_lane3a_gmail_live.py tests/unit/test_lane3a_gmail_transport.py -q --tb=short
if ($LASTEXITCODE -ne 0) { throw "LANE3A_OAUTH_REHEARSAL_FAILED" }

Write-Host "REHEARSAL_COMPLETE"
exit 0
