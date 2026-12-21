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
$ExpectedTests = 7
$script:FinalExit = 1

if ($MyInvocation.InvocationName -eq ".") {
    Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL"
    exit 1
}

function Clear-ProcessSecrets {
    Remove-Item Env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_PASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:SWINGTRADE_TEST_POSTGRES_URL -ErrorAction SilentlyContinue
    Remove-Item Env:SWINGTRADE_LANE2_ACCEPTANCE_INVOCATION -ErrorAction SilentlyContinue
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}

function Set-AppPassword {
    if (-not [string]::IsNullOrEmpty($env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_PASSWORD)) {
        return $true
    }
    if (-not [Environment]::UserInteractive) {
        return $false
    }
    $secure = Read-Host -AsSecureString -Prompt "PostgreSQL swingtrade_app password (127.0.0.1:5433 / swingtrade_receipt_dev)"
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    $plain = $null
    try {
        $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
        $env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_PASSWORD = $plain
    } finally {
        $plain = $null
        if ($pointer -ne [IntPtr]::Zero) {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
        }
        $secure.Dispose()
    }
    return $true
}

function Invoke-Acceptance {
    if (
        $env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_GRANT -ne "1" -or
        $AuthorizationName -ne $Authorization
    ) {
        Write-Output "LANE2_RUNTIME_APP_ROLE_NOT_RUN"
        $script:FinalExit = 2
        return
    }
    if (-not [string]::IsNullOrEmpty($env:SWINGTRADE_TEST_POSTGRES_URL)) {
        Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL migrator URL is not application-role authority"
        $script:FinalExit = 1
        return
    }
    $head = ((& git -C $Root rev-parse HEAD) | Out-String).Trim()
    $tree = ((& git -C $Root rev-parse "HEAD^{tree}") | Out-String).Trim()
    if ($head -ne $ExpectedCommit -or $tree -ne $ExpectedTree) {
        Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL checkout is not the approved commit"
        $script:FinalExit = 1
        return
    }
    $env:PYTHONDONTWRITEBYTECODE = "1"
    $env:PYTHONNOUSERSITE = "1"
    $env:PYTHONPATH = Join-Path $Root "src"
    $probe = & py -3 -c "from swingtrade.alpaca_paper_import_integrity import require_checkout_imports; from swingtrade.alpaca_paper_lifecycle import application_runtime_target, installed_writer_blob; require_checkout_imports(); target = application_runtime_target(); print('IMPORT_INTEGRITY_OK'); print(installed_writer_blob()); print(target['database']); print(target['role'])"
    $probeLines = @($probe | ForEach-Object { "$_".Trim() } | Where-Object { $_ -ne "" })
    if (
        $probeLines.Count -lt 4 -or
        $probeLines[0] -ne "IMPORT_INTEGRITY_OK" -or
        $probeLines[1] -ne "b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48" -or
        $probeLines[2] -ne "swingtrade_receipt_dev" -or
        $probeLines[3] -ne "swingtrade_app"
    ) {
        Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL import integrity"
        $script:FinalExit = 1
        return
    }
    $porcelain = @(& git -C $Root status --porcelain)
    if ($porcelain.Count -gt 0) {
        Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL relevant worktree is not clean"
        $script:FinalExit = 1
        return
    }
    if (-not (Set-AppPassword)) {
        Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL"
        $script:FinalExit = 1
        return
    }
    $env:SWINGTRADE_LANE2_ACCEPTANCE_INVOCATION = [guid]::NewGuid().ToString("N")
    $Helper = Join-Path $Root "tests\integration\alpaca_paper_attempt_postgres.py"
    $preflight = ((& py -3 $Helper runtime-preflight) | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $preflight -ne "AUTH_PREFLIGHT_OK") {
        Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL authentication preflight"
        $script:FinalExit = 1
        return
    }
    Write-Output "AUTH_PREFLIGHT_OK"
    $junit = Join-Path $env:TEMP ("lane2-runtime-app-junit-" + [guid]::NewGuid().ToString("N") + ".xml")
    $script:FinalJunit = $junit
    $pytestLog = Join-Path $env:TEMP ("lane2-runtime-app-pytest-" + [guid]::NewGuid().ToString("N") + ".txt")
    & py -3 -m pytest --override-ini=addopts= -p no:cacheprovider --junitxml=$junit -q `
        (Join-Path $Root "tests\integration\test_alpaca_paper_runtime_app_role.py") *> $pytestLog
    $pytestCode = $LASTEXITCODE
    $redacted = & py -3 $Helper redact-file $pytestLog
    foreach ($line in @($redacted)) {
        if ("$line".Trim() -ne "") { Write-Output "$line" }
    }
    Remove-Item -LiteralPath $pytestLog -Force -ErrorAction SilentlyContinue
    $counts = ((& py -3 $Helper junit $junit) | Out-String).Trim()
    $pattern = "^tests=(\d+) failures=(\d+) errors=(\d+) skipped=(\d+)$"
    $match = [regex]::Match((""+$counts).Trim(), $pattern)
    if (-not $match.Success) {
        Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL test counts were not established"
        $script:FinalExit = 1
        return
    }
    $tests = [int]$match.Groups[1].Value
    $failures = [int]$match.Groups[2].Value
    $errors = [int]$match.Groups[3].Value
    $skipped = [int]$match.Groups[4].Value
    if ($skipped -ne 0) {
        Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL authorized run skipped tests"
        $script:FinalExit = 1
        return
    }
    if ($tests -ne $ExpectedTests -or $pytestCode -ne 0 -or $failures -ne 0 -or $errors -ne 0) {
        $report = & py -3 $Helper junit-failures $junit
        foreach ($line in @($report)) {
            if ("$line".Trim() -ne "") { Write-Output "$line" }
        }
        Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL"
        $script:FinalExit = 1
        return
    }
    $persist = @(& py -3 -c "from swingtrade.alpaca_paper_evidence import persist_sitting_evidence; print(persist_sitting_evidence('runtime_app_role', result='LANE2_RUNTIME_APP_ROLE_PASS', tests=7, database='swingtrade_receipt_dev', role='swingtrade_app'))")
    if (($persist | Out-String).Trim() -ne "EVIDENCE_PERSISTED") {
        Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL evidence persist"
        $script:FinalExit = 1
        return
    }
    Write-Output "LANE2_RUNTIME_APP_ROLE_PASS"
    Write-Output "EXPECTED_TESTS=$ExpectedTests"
    Write-Output "APPLICATION_ROLE_CANNOT_DELETE"
    $script:FinalExit = 0
}

try {
    Set-Location -LiteralPath $Root
    Invoke-Acceptance
} catch {
    Write-Output "LANE2_RUNTIME_APP_ROLE_FAIL"
    $script:FinalExit = 1
} finally {
    if ($script:FinalExit -eq 0 -and $script:FinalJunit -and (Test-Path -LiteralPath $script:FinalJunit)) {
        Remove-Item -LiteralPath $script:FinalJunit -Force
    }
    Clear-ProcessSecrets
}
exit $script:FinalExit
