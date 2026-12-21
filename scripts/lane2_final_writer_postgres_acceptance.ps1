# Final PAPER writer PostgreSQL consumer acceptance. Windows PowerShell 5.1.
# Invoke with -File. Do not dot-source. Do not run from Cursor Cloud.
# A PostgreSQL URL is not authorization. The M11 grant is not authorization.
# Exit 0 is PASS, exit 2 is NOT_RUN, and every other exit is FAIL.
# Real execution requires the named operator grant and a successor writer
# that atomically enforces the campaign ceiling of eight.
#
#   $env:SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT = "1"
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\lane2_final_writer_postgres_acceptance.ps1 `
#     -ExpectedCommit "<verified sha>" `
#     -ExpectedTree "<verified tree>" `
#     -AuthorizationName "OPERATOR_LANE2_FINAL_PAPER_WRITER_CONSUMER_TEST_ONLY_AUTHORIZED"
#
# The password is read with -AsSecureString only when the URL is absent.
# This script never prints or stores it, and it never uses port 5432.
# It runs only tests/integration/test_alpaca_paper_final_writer_postgres.py.

[CmdletBinding()]
param(
    [string]$ExpectedCommit = "",
    [string]$ExpectedTree = "",
    [string]$AuthorizationName = ""
)

$ErrorActionPreference = "Stop"
$Authorization = "OPERATOR_LANE2_FINAL_PAPER_WRITER_CONSUMER_TEST_ONLY_AUTHORIZED"
$Root = Split-Path -Parent $PSScriptRoot
$Helper = Join-Path $Root "tests\integration\alpaca_paper_attempt_postgres.py"
$ExpectedTests = 10
$script:FinalExit = 1

if ($MyInvocation.InvocationName -eq ".") {
    Write-Output "LANE2_FINAL_WRITER_POSTGRES_FAIL"
    exit 1
}

function Clear-ProcessSecrets {
    Remove-Item Env:SWINGTRADE_TEST_POSTGRES_URL -ErrorAction SilentlyContinue
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_PASSWORD -ErrorAction SilentlyContinue
}

function Show-Redacted([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) {
        return
    }
    foreach ($line in (Get-Content -LiteralPath $Path)) {
        $secretLine = $line -match "://" -or $line -match "(?i)password"
        if ($secretLine -or $line -match "SWINGTRADE_TEST_POSTGRES") {
            Write-Output "[redacted]"
        } else {
            Write-Output $line
        }
    }
}

function Show-FailedTests([string]$JunitPath) {
    if (-not (Test-Path -LiteralPath $JunitPath)) {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_FAIL diagnostics unavailable"
        return
    }
    $report = & py -3 $Helper junit-failures $JunitPath
    foreach ($line in @($report)) {
        $text = "$line"
        if ($text -match "://" -or $text -match "(?i)password" -or $text -match "SWINGTRADE_TEST_POSTGRES") {
            Write-Output "[redacted]"
        } elseif ($text.Trim() -ne "") {
            Write-Output $text
        }
    }
}

function Save-FailureDiagnostics([string]$JunitPath, [string]$LogPath) {
    $dir = Join-Path $env:TEMP "lane2-sitting-diagnostics"
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $stamp = [guid]::NewGuid().ToString("N")
    if (Test-Path -LiteralPath $JunitPath) {
        Copy-Item -LiteralPath $JunitPath -Destination (Join-Path $dir ("final-writer-" + $stamp + ".xml"))
    }
    if (Test-Path -LiteralPath $LogPath) {
        $safe = Join-Path $dir ("final-writer-" + $stamp + ".txt")
        $kept = @()
        foreach ($line in (Get-Content -LiteralPath $LogPath)) {
            if ($line -match "://" -or $line -match "(?i)password" -or $line -match "SWINGTRADE_TEST_POSTGRES") {
                $kept += "[redacted]"
            } else {
                $kept += $line
            }
        }
        Set-Content -LiteralPath $safe -Value $kept -Encoding ascii
    }
    Write-Output "LANE2_FINAL_WRITER_DIAGNOSTICS_RETAINED"
}

function Set-RuntimePassword {
    if (-not [string]::IsNullOrEmpty($env:SWINGTRADE_TEST_POSTGRES_URL)) {
        return $true
    }
    if (-not [Environment]::UserInteractive) {
        return $false
    }
    $secure = Read-Host -AsSecureString -Prompt "PostgreSQL swingtrade_migrator password (127.0.0.1:5433 / swingtrade_receipt_test)"
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    $plain = $null
    try {
        $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
        $encoded = [Uri]::EscapeDataString($plain)
        $prefix = "postgresql+psycopg://swingtrade_migrator:"
        $suffix = "@127.0.0.1:5433/swingtrade_receipt_test"
        $env:SWINGTRADE_TEST_POSTGRES_URL = $prefix + $encoded + $suffix
    } finally {
        $plain = $null
        $encoded = $null
        if ($pointer -ne [IntPtr]::Zero) {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
        }
        $secure.Dispose()
    }
    return $true
}

function Invoke-Acceptance {
    if (
        $env:SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT -ne "1" -or
        $AuthorizationName -ne $Authorization
    ) {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_NOT_RUN"
        $script:FinalExit = 2
        return
    }
    if ($env:SWINGTRADE_M11_POSTGRES_GRANT -eq "1" -and $env:SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT -ne "1") {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_NOT_RUN"
        $script:FinalExit = 2
        return
    }
    $head = ((& git -C $Root rev-parse HEAD) | Out-String).Trim()
    $tree = ((& git -C $Root rev-parse "HEAD^{tree}") | Out-String).Trim()
    if ($head -ne $ExpectedCommit -or $tree -ne $ExpectedTree) {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_FAIL checkout is not the approved commit"
        $script:FinalExit = 1
        return
    }
    $writerProbe = @'
from swingtrade.alpaca_paper_import_integrity import require_checkout_imports
from swingtrade.alpaca_paper_lifecycle import (
    ACCEPTED_WRITER_BLOB,
    consumer_acceptance_target,
    installed_writer_blob,
    writer_supports_campaign_ceiling,
)
require_checkout_imports()
target = consumer_acceptance_target()
print(installed_writer_blob())
print("CAMPAIGN_CEILING_PRESENT" if writer_supports_campaign_ceiling() else "CAMPAIGN_CEILING_ABSENT")
print("IMPORT_INTEGRITY_OK")
print(target["database"])
print(target["role"])
print(ACCEPTED_WRITER_BLOB)
'@
    $env:PYTHONDONTWRITEBYTECODE = "1"
    $env:PYTHONNOUSERSITE = "1"
    $env:PYTHONPATH = Join-Path $Root "src"
    $probeFile = Join-Path $env:TEMP ("lane2-final-writer-ceiling-probe-" + [guid]::NewGuid().ToString("N") + ".py")
    Set-Content -Path $probeFile -Value $writerProbe -Encoding ascii
    try {
        $writerOut = & py -3 $probeFile
    } finally {
        Remove-Item $probeFile -ErrorAction SilentlyContinue
    }
    $writerLines = @($writerOut | ForEach-Object { "$_".Trim() } | Where-Object { $_ -ne "" })
    if (
        $writerLines.Count -lt 6 -or
        $writerLines[0] -ne "b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48" -or
        $writerLines[1] -ne "CAMPAIGN_CEILING_PRESENT" -or
        $writerLines[2] -ne "IMPORT_INTEGRITY_OK" -or
        $writerLines[3] -ne "swingtrade_receipt_test" -or
        $writerLines[4] -ne "swingtrade_migrator" -or
        $writerLines[5] -ne "b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48"
    ) {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_NOT_RUN ATOMIC_WRITER_REQUIRED"
        $script:FinalExit = 2
        return
    }
    $porcelain = @(& git -C $Root status --porcelain)
    if ($porcelain.Count -gt 0) {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_FAIL relevant worktree is not clean"
        $script:FinalExit = 1
        return
    }
    if (-not (Set-RuntimePassword)) {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_FAIL authentication prompt unavailable"
        $script:FinalExit = 1
        return
    }
    $target = ((& py -3 $Helper target-check) | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $target -ne "M11_POSTGRES_TARGET_ACCEPTED") {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_IDENTITY_REFUSED"
        $script:FinalExit = 1
        return
    }
    $stamp = [guid]::NewGuid().ToString("N")
    $snap = Join-Path $env:TEMP ("lane2-final-writer-snap-" + $stamp + ".json")
    $junit = Join-Path $env:TEMP ("lane2-final-writer-junit-" + $stamp + ".xml")
    $log = Join-Path $env:TEMP ("lane2-final-writer-log-" + $stamp + ".txt")
    $script:FinalSnap = $snap
    $script:FinalJunit = $junit
    $script:FinalLog = $log
    $before = ((& py -3 $Helper verify-before $snap) | Out-String).Trim()
    if ($before -eq "M11_POSTGRES_AUTHENTICATION_FAILED") {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_AUTHENTICATION_FAILED"
        $script:FinalExit = 1
        return
    }
    if ($before -eq "M11_POSTGRES_CONNECTIVITY_FAILED") {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_CONNECTIVITY_FAILED"
        $script:FinalExit = 1
        return
    }
    if ($LASTEXITCODE -ne 0 -or $before -ne "M11_POSTGRES_IDENTITY_OK") {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_PRETEST_VERIFICATION_FAILED"
        $script:FinalExit = 1
        return
    }
    $env:PYTHONPATH = Join-Path $Root "src"
    $env:PYTHONNOUSERSITE = "1"
    $pytestArgs = @(
        "-3", "-m", "pytest",
        "tests/integration/test_alpaca_paper_final_writer_postgres.py",
        "-p", "no:cacheprovider",
        "--override-ini=addopts=",
        "--strict-markers",
        "--disable-warnings",
        "--junitxml=$junit"
    )
    & py @pytestArgs > $log 2>&1
    $pytestCode = $LASTEXITCODE
    $after = ((& py -3 $Helper verify-after $snap) | Out-String).Trim()
    if ($after -eq "M11_POSTGRES_PRESERVATION_FAILED") {
        Show-FailedTests $junit
        Show-Redacted $log
        Save-FailureDiagnostics $junit $log
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_PRESERVATION_FAILED"
        $script:FinalExit = 1
        return
    }
    if ($after -eq "M11_POSTGRES_AUTHENTICATION_FAILED") {
        Show-FailedTests $junit
        Show-Redacted $log
        Save-FailureDiagnostics $junit $log
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_AUTHENTICATION_FAILED"
        $script:FinalExit = 1
        return
    }
    if ($after -eq "M11_POSTGRES_CONNECTIVITY_FAILED") {
        Show-FailedTests $junit
        Show-Redacted $log
        Save-FailureDiagnostics $junit $log
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_CONNECTIVITY_FAILED"
        $script:FinalExit = 1
        return
    }
    if ($LASTEXITCODE -ne 0 -or $after -ne "M11_POSTGRES_PRESERVED") {
        Show-FailedTests $junit
        Show-Redacted $log
        Save-FailureDiagnostics $junit $log
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_POSTTEST_VERIFICATION_FAILED"
        $script:FinalExit = 1
        return
    }
    $counts = ((& py -3 $Helper junit $junit) | Out-String).Trim()
    $pattern = "^tests=(\d+) failures=(\d+) errors=(\d+) skipped=(\d+)$"
    $match = [regex]::Match($counts, $pattern)
    if (-not $match.Success) {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_FAIL test counts were not established"
        $script:FinalExit = 1
        return
    }
    $tests = [int]$match.Groups[1].Value
    $failures = [int]$match.Groups[2].Value
    $errors = [int]$match.Groups[3].Value
    $skipped = [int]$match.Groups[4].Value
    if ($skipped -ne 0) {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_FAIL authorized run skipped tests"
        $script:FinalExit = 1
        return
    }
    if ($tests -ne $ExpectedTests) {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_FAIL unexpected test count"
        $script:FinalExit = 1
        return
    }
    if ($pytestCode -ne 0 -or $failures -ne 0 -or $errors -ne 0) {
        Show-FailedTests $junit
        Show-Redacted $log
        Save-FailureDiagnostics $junit $log
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_FAIL"
        $script:FinalExit = 1
        return
    }
    $persist = @(& py -3 -c "from swingtrade.alpaca_paper_evidence import persist_sitting_evidence; print(persist_sitting_evidence('final_writer_consumer', result='LANE2_FINAL_WRITER_POSTGRES_PASS', tests=10, database='swingtrade_receipt_test', role='swingtrade_migrator'))")
    if (($persist | Out-String).Trim() -ne "EVIDENCE_PERSISTED") {
        Write-Output "LANE2_FINAL_WRITER_POSTGRES_FAIL evidence persist"
        $script:FinalExit = 1
        return
    }
    Write-Output "LANE2_FINAL_WRITER_POSTGRES_PASS"
    $script:FinalExit = 0
}

try {
    Set-Location -LiteralPath $Root
    Invoke-Acceptance
} catch {
    Write-Output "LANE2_FINAL_WRITER_POSTGRES_FAIL"
    $script:FinalExit = 1
} finally {
    if ($script:FinalSnap -and (Test-Path -LiteralPath $script:FinalSnap)) {
        Remove-Item -LiteralPath $script:FinalSnap -Force
    }
    if ($script:FinalExit -eq 0) {
        if ($script:FinalJunit -and (Test-Path -LiteralPath $script:FinalJunit)) {
            Remove-Item -LiteralPath $script:FinalJunit -Force
        }
        if ($script:FinalLog -and (Test-Path -LiteralPath $script:FinalLog)) {
            Remove-Item -LiteralPath $script:FinalLog -Force
        }
    }
    Clear-ProcessSecrets
}
exit $script:FinalExit
