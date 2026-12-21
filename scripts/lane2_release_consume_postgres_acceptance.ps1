# Durable PAPER release consume-once PostgreSQL acceptance. Windows PowerShell 5.1.
# Invoke with -File. Do not dot-source. A URL is not authorization.
# Target: 127.0.0.1:5433 / swingtrade_receipt_test / swingtrade_migrator.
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
$Helper = Join-Path $Root "tests\integration\alpaca_paper_attempt_postgres.py"
$ExpectedTests = 4
$script:FinalExit = 1

if ($MyInvocation.InvocationName -eq ".") {
    Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_FAIL"
    exit 1
}

function Clear-ProcessSecrets {
    Remove-Item Env:SWINGTRADE_TEST_POSTGRES_URL -ErrorAction SilentlyContinue
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:SWINGTRADE_LANE2_RELEASE_CONSUME_POSTGRES_PASSWORD -ErrorAction SilentlyContinue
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
        $env:SWINGTRADE_LANE2_RELEASE_CONSUME_POSTGRES_GRANT -ne "1" -or
        $AuthorizationName -ne $Authorization
    ) {
        Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_NOT_RUN"
        $script:FinalExit = 2
        return
    }
    if ($env:SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT -eq "1" -and $env:SWINGTRADE_LANE2_RELEASE_CONSUME_POSTGRES_GRANT -ne "1") {
        Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_NOT_RUN"
        $script:FinalExit = 2
        return
    }
    $head = ((& git -C $Root rev-parse HEAD) | Out-String).Trim()
    $tree = ((& git -C $Root rev-parse "HEAD^{tree}") | Out-String).Trim()
    if ($head -ne $ExpectedCommit -or $tree -ne $ExpectedTree) {
        Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_FAIL checkout is not the approved commit"
        $script:FinalExit = 1
        return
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
        Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_FAIL import integrity"
        $script:FinalExit = 1
        return
    }
    $porcelain = @(& git -C $Root status --porcelain)
    if ($porcelain.Count -gt 0) {
        Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_FAIL relevant worktree is not clean"
        $script:FinalExit = 1
        return
    }
    if (-not (Set-RuntimePassword)) {
        Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_FAIL"
        $script:FinalExit = 1
        return
    }
    $target = ((& py -3 $Helper target-check) | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $target -ne "M11_POSTGRES_TARGET_ACCEPTED") {
        Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_IDENTITY_REFUSED"
        $script:FinalExit = 1
        return
    }
    $stamp = [guid]::NewGuid().ToString("N")
    $snap = Join-Path $env:TEMP ("lane2-release-consume-snap-" + $stamp + ".json")
    $junit = Join-Path $env:TEMP ("lane2-release-consume-junit-" + $stamp + ".xml")
    $script:FinalSnap = $snap
    $script:FinalJunit = $junit
    $before = ((& py -3 $Helper verify-before $snap) | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $before -ne "M11_POSTGRES_IDENTITY_OK") {
        Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_IDENTITY_REFUSED"
        $script:FinalExit = 1
        return
    }
    & py -3 -m pytest --override-ini=addopts= -p no:cacheprovider --junitxml=$junit -q `
        (Join-Path $Root "tests\integration\test_alpaca_paper_release_consume_postgres.py")
    $pytestCode = $LASTEXITCODE
    $after = ((& py -3 $Helper verify-after $snap) | Out-String).Trim()
    if ($after -eq "M11_POSTGRES_PRESERVATION_FAILED") {
        Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_PRESERVATION_FAILED"
        $script:FinalExit = 1
        return
    }
    if ($LASTEXITCODE -ne 0 -or $after -ne "M11_POSTGRES_PRESERVED") {
        Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_IDENTITY_REFUSED"
        $script:FinalExit = 1
        return
    }
    $counts = ((& py -3 $Helper junit $junit) | Out-String).Trim()
    $pattern = "^tests=(\d+) failures=(\d+) errors=(\d+) skipped=(\d+)$"
    $match = [regex]::Match($counts, $pattern)
    if (-not $match.Success) {
        Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_FAIL test counts were not established"
        $script:FinalExit = 1
        return
    }
    $tests = [int]$match.Groups[1].Value
    $failures = [int]$match.Groups[2].Value
    $errors = [int]$match.Groups[3].Value
    $skipped = [int]$match.Groups[4].Value
    if ($skipped -ne 0 -or $tests -ne $ExpectedTests -or $pytestCode -ne 0 -or $failures -ne 0 -or $errors -ne 0) {
        $report = & py -3 $Helper junit-failures $junit
        foreach ($line in @($report)) {
            if ("$line".Trim() -ne "") { Write-Output "$line" }
        }
        Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_FAIL"
        $script:FinalExit = 1
        return
    }
    $persist = @(& py -3 -c "from swingtrade.alpaca_paper_evidence import persist_sitting_evidence; print(persist_sitting_evidence('release_consume', result='LANE2_RELEASE_CONSUME_POSTGRES_PASS', tests=4, database='swingtrade_receipt_test', role='swingtrade_migrator'))")
    if (($persist | Out-String).Trim() -ne "EVIDENCE_PERSISTED") {
        Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_FAIL evidence persist"
        $script:FinalExit = 1
        return
    }
    Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_PASS"
    Write-Output "EXPECTED_TESTS=$ExpectedTests"
    $script:FinalExit = 0
}

try {
    Set-Location -LiteralPath $Root
    Invoke-Acceptance
} catch {
    Write-Output "LANE2_RELEASE_CONSUME_POSTGRES_FAIL"
    $script:FinalExit = 1
} finally {
    if ($script:FinalSnap -and (Test-Path -LiteralPath $script:FinalSnap)) {
        Remove-Item -LiteralPath $script:FinalSnap -Force
    }
    if ($script:FinalExit -eq 0 -and $script:FinalJunit -and (Test-Path -LiteralPath $script:FinalJunit)) {
        Remove-Item -LiteralPath $script:FinalJunit -Force
    }
    Clear-ProcessSecrets
}
exit $script:FinalExit
