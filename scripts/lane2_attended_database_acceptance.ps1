# Consolidated Lane 2 attended database acceptance. Windows PowerShell 5.1.
# Invoke with -File. Do not dot-source.
# Each sitting keeps its own grant. One grant does not cover another sitting.
# Exit 0 only if every authorized sitting PASSed. Exit 2 if none ran.
# Do not retry a failed or uncertain sitting.

[CmdletBinding()]
param(
    [string]$ExpectedCommit = "",
    [string]$ExpectedTree = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$script:FinalExit = 2
$ran = 0
$failed = 0

if ($MyInvocation.InvocationName -eq ".") {
    Write-Output "LANE2_ATTENDED_DATABASE_FAIL"
    exit 1
}

$head = ((& git -C $Root rev-parse HEAD) | Out-String).Trim()
$tree = ((& git -C $Root rev-parse "HEAD^{tree}") | Out-String).Trim()
if ($ExpectedCommit -eq "" -or $ExpectedTree -eq "" -or $head -ne $ExpectedCommit -or $tree -ne $ExpectedTree) {
    Write-Output "LANE2_ATTENDED_DATABASE_FAIL checkout is not the approved commit"
    exit 1
}

$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONNOUSERSITE = "1"
$env:PYTHONPATH = Join-Path $Root "src"
$probe = & py -3 -c "from swingtrade.alpaca_paper_import_integrity import require_checkout_imports; from swingtrade.alpaca_paper_lifecycle import installed_writer_blob; require_checkout_imports(); print('IMPORT_INTEGRITY_OK'); print(installed_writer_blob())"
$probeLines = @($probe | ForEach-Object { "$_".Trim() } | Where-Object { $_ -ne "" })
if (
    $probeLines.Count -lt 2 -or
    $probeLines[0] -ne "IMPORT_INTEGRITY_OK" -or
    $probeLines[1] -ne "b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48"
) {
    Write-Output "LANE2_ATTENDED_DATABASE_FAIL import integrity"
    exit 1
}

function Invoke-Sitting([string]$Script, [string]$GrantName, [string]$AuthorizationName, [string]$PassMarker) {
    $grant = [Environment]::GetEnvironmentVariable($GrantName)
    if ($grant -ne "1") {
        Write-Output ($PassMarker.Replace("_PASS", "_NOT_RUN"))
        return
    }
    $script:ran = $script:ran + 1
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root $Script) `
        -ExpectedCommit $ExpectedCommit `
        -ExpectedTree $ExpectedTree `
        -AuthorizationName $AuthorizationName
    if ($LASTEXITCODE -ne 0) {
        $script:failed = $script:failed + 1
        Write-Output "LANE2_ATTENDED_DATABASE_STOP sitting failed or uncertain"
        throw "SITTING_STOPPED"
    }
}

try {
    Invoke-Sitting "scripts\lane2_final_writer_postgres_acceptance.ps1" `
        "SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT" `
        "OPERATOR_LANE2_FINAL_PAPER_WRITER_CONSUMER_TEST_ONLY_AUTHORIZED" `
        "LANE2_FINAL_WRITER_POSTGRES_PASS"
    Invoke-Sitting "scripts\lane2_release_consume_postgres_acceptance.ps1" `
        "SWINGTRADE_LANE2_RELEASE_CONSUME_POSTGRES_GRANT" `
        "OPERATOR_LANE2_RELEASE_CONSUME_POSTGRES_TEST_ONLY_AUTHORIZED" `
        "LANE2_RELEASE_CONSUME_POSTGRES_PASS"
    Invoke-Sitting "scripts\lane2_runtime_app_role_acceptance.ps1" `
        "SWINGTRADE_LANE2_RUNTIME_APP_ROLE_GRANT" `
        "OPERATOR_LANE2_RUNTIME_APP_ROLE_TEST_ONLY_AUTHORIZED" `
        "LANE2_RUNTIME_APP_ROLE_PASS"
    if ($failed -ne 0) {
        $script:FinalExit = 1
    } elseif ($ran -eq 0) {
        Write-Output "LANE2_ATTENDED_DATABASE_NOT_RUN"
        $script:FinalExit = 2
    } elseif ($ran -ne 3) {
        Write-Output "LANE2_ATTENDED_DATABASE_FAIL all three sittings are required"
        $script:FinalExit = 1
    } else {
        $evidence = & py -3 -c "from swingtrade.alpaca_paper_evidence import classify_final_writer_evidence, classify_release_consume_evidence, classify_runtime_evidence; print(classify_final_writer_evidence()); print(classify_release_consume_evidence()); print(classify_runtime_evidence())"
        $evidenceLines = @($evidence | ForEach-Object { "$_".Trim() } | Where-Object { $_ -ne "" })
        if (
            $evidenceLines.Count -lt 3 -or
            $evidenceLines[0] -ne "EVIDENCE_BOUND" -or
            $evidenceLines[1] -ne "EVIDENCE_BOUND" -or
            $evidenceLines[2] -ne "EVIDENCE_BOUND"
        ) {
            Write-Output "LANE2_ATTENDED_DATABASE_FAIL evidence receipts incomplete"
            $script:FinalExit = 1
        } else {
            Write-Output "LANE2_ATTENDED_DATABASE_COMPLETE"
            $script:FinalExit = 0
        }
    }
} catch {
    Write-Output "LANE2_ATTENDED_DATABASE_FAIL"
    $script:FinalExit = 1
} finally {
    Remove-Item Env:SWINGTRADE_TEST_POSTGRES_URL -ErrorAction SilentlyContinue
    Remove-Item Env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_PASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}
exit $script:FinalExit
