# Read-only failed-sitting reconciliation. Windows PowerShell 5.1.
# Invoke with -File. Does not delete, insert, or update rows.
# Distinguishes sitting-owned identifiers from unrelated records.
# Aggregate table counts alone are not preservation proof.
# Any SQL failure is a failed reconciliation.

[CmdletBinding()]
param(
    [string]$ExpectedCommit = "",
    [string]$ExpectedTree = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Psql = "C:\Program Files\PostgreSQL\16\bin\psql.exe"
$EvidenceDir = "C:\ProgramData\swing-trading\lane2-paper-acceptance"

if ($MyInvocation.InvocationName -eq ".") {
    Write-Output "LANE2_FAILED_SITTING_RECONCILIATION_FAIL"
    exit 1
}

function Invoke-ReadOnlySql([string]$Sql, [string]$Label) {
    $output = & $Psql -h 127.0.0.1 -p 5433 -U swingtrade_migrator -d swingtrade_receipt_test -v ON_ERROR_STOP=1 -c $Sql
    if ($LASTEXITCODE -ne 0) {
        Write-Output ("LANE2_FAILED_SITTING_RECONCILIATION_FAIL " + $Label)
        exit 1
    }
    return $output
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

$bindings = New-Object System.Collections.Generic.List[string]
foreach ($name in @("final-writer-consumer.json", "release-consume.json", "runtime-app-role.json")) {
    $path = Join-Path $EvidenceDir $name
    if (-not (Test-Path -LiteralPath $path)) {
        continue
    }
    $payload = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
    $invocation = [string]$payload.invocation_id
    if ($invocation -eq "") {
        continue
    }
    $campaign = "lane2t_" + $invocation
    $sha = [System.BitConverter]::ToString(
        [System.Security.Cryptography.SHA256]::Create().ComputeHash(
            [System.Text.Encoding]::UTF8.GetBytes($campaign)
        )
    ).Replace("-", "").ToLower()
    if (-not $bindings.Contains($sha)) {
        $bindings.Add($sha)
    }
}

if ([string]::IsNullOrEmpty($env:PGPASSWORD)) {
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
    if ($bindings.Count -eq 0) {
        Write-Output "SITTING_OWNED_INTENTS"
        Write-Output "SITTING_OWNERSHIP_UNESTABLISHED"
        Invoke-ReadOnlySql "SELECT intent_id, idempotency_key, canonical_intent->>'campaign_binding' AS campaign_binding FROM order_intents ORDER BY intent_id;" "unowned intent inventory" | Out-Null
    } else {
        $inList = ($bindings | ForEach-Object { "'" + $_ + "'" }) -join ","
        Write-Output "SITTING_OWNED_INTENTS"
        Invoke-ReadOnlySql ("SELECT intent_id, idempotency_key, canonical_intent->>'campaign_id' AS campaign_id, canonical_intent->>'campaign_binding' AS campaign_binding, canonical_intent->>'account_namespace' AS account_namespace, canonical_intent->>'session_id' AS session_id FROM order_intents WHERE canonical_intent->>'campaign_binding' IN (" + $inList + ") ORDER BY intent_id;") "sitting-owned intents" | Out-Null
        Write-Output "UNRELATED_INTENTS"
        Invoke-ReadOnlySql ("SELECT intent_id, idempotency_key FROM order_intents WHERE canonical_intent->>'campaign_binding' NOT IN (" + $inList + ") ORDER BY intent_id;") "unrelated intents" | Out-Null
        Write-Output "SITTING_OWNED_IDEMPOTENCY"
        Invoke-ReadOnlySql ("SELECT key FROM idempotency_records WHERE key LIKE 'v1:paper_%' AND EXISTS (SELECT 1 FROM order_intents WHERE canonical_intent->>'campaign_binding' IN (" + $inList + ") AND (idempotency_records.key LIKE '%' || order_intents.intent_id || '%' OR idempotency_records.key LIKE 'v1:paper_release:%')) ORDER BY key;") "sitting-owned idempotency" | Out-Null
        Write-Output "UNRELATED_IDEMPOTENCY"
        Invoke-ReadOnlySql "SELECT key FROM idempotency_records WHERE key NOT LIKE 'v1:paper_%' ORDER BY key;" "unrelated idempotency" | Out-Null
    }
    Write-Output "INSTRUCTION_RECEIPTS"
    Invoke-ReadOnlySql "SELECT receipt_key, disposition, message_type FROM instruction_receipts ORDER BY receipt_key;" "instruction receipts" | Out-Null
    Write-Output "LANE2_FAILED_SITTING_RECONCILIATION_READ_ONLY_COMPLETE"
    exit 0
} finally {
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}
