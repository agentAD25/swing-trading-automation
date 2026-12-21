# Runtime application-role PAPER sitting. Windows PowerShell 5.1.
# Target: 127.0.0.1:5433 / swingtrade_receipt_dev / swingtrade_app.
# The application role cannot DELETE. This script never grants DELETE.
# Exit 0 is PASS, exit 2 is NOT_RUN, and every other exit is FAIL.
# Migrator consumer evidence does not transfer to this sitting.

[CmdletBinding()]
param(
    [string]$ExpectedCommit = "",
    [string]$ExpectedTree = "",
    [string]$AuthorizationName = ""
)

$ErrorActionPreference = "Stop"
$Authorization = "OPERATOR_LANE2_RUNTIME_APP_ROLE_TEST_ONLY_AUTHORIZED"
$Root = Split-Path -Parent $PSScriptRoot

if ($MyInvocation.InvocationName -eq ".") {
    Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL"
    exit 1
}

if (
    $env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_GRANT -ne "1" -or
    $AuthorizationName -ne $Authorization
) {
    Write-Output "LANE2_RUNTIME_APP_ROLE_NOT_RUN"
    exit 2
}

$head = ((& git -C $Root rev-parse HEAD) | Out-String).Trim()
$tree = ((& git -C $Root rev-parse "HEAD^{tree}") | Out-String).Trim()
if ($head -ne $ExpectedCommit -or $tree -ne $ExpectedTree) {
    Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL checkout is not the approved commit"
    exit 1
}

$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONNOUSERSITE = "1"
$env:PYTHONPATH = Join-Path $Root "src"
$probe = & py -3 -c @"
from swingtrade.alpaca_paper_import_integrity import require_checkout_imports
from swingtrade.alpaca_paper_lifecycle import application_runtime_target, installed_writer_blob
require_checkout_imports()
target = application_runtime_target()
assert target['database'] == 'swingtrade_receipt_dev'
assert target['role'] == 'swingtrade_app'
print('IMPORT_INTEGRITY_OK')
print(installed_writer_blob())
"@
if ($probe -notcontains "IMPORT_INTEGRITY_OK") {
    Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL import integrity"
    exit 1
}
Write-Output "LANE2_RUNTIME_APP_ROLE_PREPARED"
Write-Output "REAL_POSTGRESQL_EXECUTION=NOT_RUN"
Write-Output "APPLICATION_ROLE_CANNOT_DELETE"
exit 2
