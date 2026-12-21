# Durable PAPER release consume-once PostgreSQL acceptance. Windows PowerShell 5.1.
# Invoke with -File. Do not dot-source. A URL is not authorization.
# Exit 0 is PASS, exit 2 is NOT_RUN, and every other exit is FAIL.
# This sitting does not certify RELEASE_REPLAY_CERTIFIED by itself.

[CmdletBinding()]
param(
    [string]$ExpectedCommit = "",
    [string]$ExpectedTree = "",
    [string]$AuthorizationName = ""
)

$ErrorActionPreference = "Stop"
$Authorization = "OPERATOR_LANE2_RELEASE_CONSUME_POSTGRES_TEST_ONLY_AUTHORIZED"
$Root = Split-Path -Parent $PSScriptRoot
$ExpectedTests = 4

if ($MyInvocation.InvocationName -eq ".") {
    Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_FAIL"
    exit 1
}

if (
    $env:SWINGTRADE_LANE2_RELEASE_CONSUME_POSTGRES_GRANT -ne "1" -or
    $AuthorizationName -ne $Authorization
) {
    Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_NOT_RUN"
    exit 2
}

$head = ((& git -C $Root rev-parse HEAD) | Out-String).Trim()
$tree = ((& git -C $Root rev-parse "HEAD^{tree}") | Out-String).Trim()
if ($head -ne $ExpectedCommit -or $tree -ne $ExpectedTree) {
    Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_FAIL checkout is not the approved commit"
    exit 1
}

$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONNOUSERSITE = "1"
$env:PYTHONPATH = Join-Path $Root "src"
$probe = & py -3 -c "from swingtrade.alpaca_paper_import_integrity import require_checkout_imports; require_checkout_imports(); print('IMPORT_INTEGRITY_OK')"
if ($probe -notcontains "IMPORT_INTEGRITY_OK") {
    Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_FAIL import integrity"
    exit 1
}

& py -3 -m pytest --override-ini=addopts= -p no:cacheprovider -q `
    (Join-Path $Root "tests\integration\test_alpaca_paper_release_consume_postgres.py")
if ($LASTEXITCODE -ne 0) {
    Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_FAIL"
    exit 1
}
Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_PASS"
Write-Output "EXPECTED_TESTS=$ExpectedTests"
exit 0
