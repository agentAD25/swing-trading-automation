# Read-only failed-sitting reconciliation. Windows PowerShell 5.1.
# Invoke with -File. Does not delete, insert, or update rows.
# Distinguishes sitting-owned identifiers from unrelated records.
# Aggregate table counts alone are not preservation proof.

[CmdletBinding()]
param(
    [string]$ExpectedCommit = "",
    [string]$ExpectedTree = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Psql = "C:\Program Files\PostgreSQL\16\bin\psql.exe"

if ($MyInvocation.InvocationName -eq ".") {
    Write-Output "LANE2_FAILED_SITTING_RECONCILIATION_FAIL"
    exit 1
}

$head = ((& git -C $Root rev-parse HEAD) | Out-String).Trim()
$tree = ((& git -C $Root rev-parse "HEAD^{tree}") | Out-String).Trim()
if ($ExpectedCommit -eq "" -or $ExpectedTree -eq "" -or $head -ne $ExpectedCommit -or $tree -ne $ExpectedTree) {
    Write-Output "LANE2_FAILED_SITTING_RECONCILIATION_FAIL checkout is not the approved commit"
    exit 1
}

if (-not (Test-Path $Psql)) {
    Write-Output "LANE2_FAILED_SITTING_RECONCILIATION_FAIL psql absent"
    exit 1
}

$secure = Read-Host -Prompt "PostgreSQL swingtrade_migrator password (127.0.0.1:5433 / swingtrade_receipt_test)" -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try {
    $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    $env:PGPASSWORD = $plain
} finally {
    if ($bstr -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
    $plain = $null
}

try {
    $identity = & $Psql -h 127.0.0.1 -p 5433 -U swingtrade_migrator -d swingtrade_receipt_test -v ON_ERROR_STOP=1 -t -A -c "SELECT current_user || '|' || current_database() || '|' || inet_server_port() || '|' || (SELECT system_identifier FROM pg_control_system()) || '|' || (SELECT version_num FROM alembic_version);"
    if ($LASTEXITCODE -ne 0) {
        Write-Output "LANE2_FAILED_SITTING_RECONCILIATION_FAIL identity query"
        exit 1
    }
    $identityText = (($identity | Out-String).Trim())
    if ($identityText -ne "swingtrade_migrator|swingtrade_receipt_test|5433|7707684291752896980|0004_instruction_receipts") {
        Write-Output "LANE2_FAILED_SITTING_RECONCILIATION_FAIL identity mismatch"
        Write-Output $identityText
        exit 1
    }
    Write-Output "IDENTITY_OK"
    Write-Output "SITTING_OWNED_INTENTS"
    & $Psql -h 127.0.0.1 -p 5433 -U swingtrade_migrator -d swingtrade_receipt_test -v ON_ERROR_STOP=1 -c "SELECT intent_id, idempotency_key, canonical_intent->>'campaign_id' AS campaign_id, canonical_intent->>'account_namespace' AS account_namespace, canonical_intent->>'session_id' AS session_id FROM order_intents WHERE intent_id LIKE 'intent_%' ORDER BY intent_id;"
    Write-Output "UNRELATED_INTENTS"
    & $Psql -h 127.0.0.1 -p 5433 -U swingtrade_migrator -d swingtrade_receipt_test -v ON_ERROR_STOP=1 -c "SELECT intent_id, idempotency_key FROM order_intents WHERE intent_id NOT LIKE 'intent_%' ORDER BY intent_id;"
    Write-Output "SITTING_OWNED_IDEMPOTENCY"
    & $Psql -h 127.0.0.1 -p 5433 -U swingtrade_migrator -d swingtrade_receipt_test -v ON_ERROR_STOP=1 -c "SELECT idempotency_key FROM idempotency_records WHERE idempotency_key LIKE 'v1:paper_%' OR idempotency_key LIKE 'v1:paper_release:%' ORDER BY idempotency_key;"
    Write-Output "UNRELATED_IDEMPOTENCY"
    & $Psql -h 127.0.0.1 -p 5433 -U swingtrade_migrator -d swingtrade_receipt_test -v ON_ERROR_STOP=1 -c "SELECT idempotency_key FROM idempotency_records WHERE idempotency_key NOT LIKE 'v1:paper_%' AND idempotency_key NOT LIKE 'v1:paper_release:%' ORDER BY idempotency_key;"
    Write-Output "INSTRUCTION_RECEIPTS"
    & $Psql -h 127.0.0.1 -p 5433 -U swingtrade_migrator -d swingtrade_receipt_test -v ON_ERROR_STOP=1 -c "SELECT receipt_key, disposition, message_type FROM instruction_receipts ORDER BY receipt_key;"
    Write-Output "LANE2_FAILED_SITTING_RECONCILIATION_READ_ONLY_COMPLETE"
    exit 0
} finally {
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}
