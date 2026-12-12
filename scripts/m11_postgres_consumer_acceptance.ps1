# Monday M11 PostgreSQL consumer acceptance. Windows PowerShell 5.1.
# Invoke with -File. Do not dot-source. Do not run from Cursor Cloud.
# A PostgreSQL URL is not authorization. Exit 0 is PASS, exit 2 is NOT_RUN,
# and every other exit is FAIL. Real execution requires the named operator grant.
#
#   $env:SWINGTRADE_M11_POSTGRES_GRANT = "1"
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\m11_postgres_consumer_acceptance.ps1 `
#     -ExpectedCommit "<verified sha>" `
#     -ExpectedTree "<verified tree>" `
#     -AuthorizationName "OPERATOR_LANE2_M11_POSTGRES_CONSUMER_TEST_ONLY_AUTHORIZED"
#
# The password is read with -AsSecureString only when the URL is absent.
# This script never prints or stores it, and it never uses port 5432.

[CmdletBinding()]
param(
    [string]$ExpectedCommit = "",
    [string]$ExpectedTree = "",
    [string]$AuthorizationName = ""
)

$ErrorActionPreference = "Stop"
$Authorization = "OPERATOR_LANE2_M11_POSTGRES_CONSUMER_TEST_ONLY_AUTHORIZED"
$Root = Split-Path -Parent $PSScriptRoot
$Helper = Join-Path $Root "tests\integration\alpaca_paper_attempt_postgres.py"
$script:M11Exit = 1

if ($MyInvocation.InvocationName -eq ".") {
    Write-Output "M11_POSTGRES_FAIL"
    exit 1
}

function Clear-ProcessSecrets {
    Remove-Item Env:SWINGTRADE_TEST_POSTGRES_URL -ErrorAction SilentlyContinue
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:SWINGTRADE_M11_POSTGRES_PASSWORD -ErrorAction SilentlyContinue
}

function Show-Redacted([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) {
        return
    }
    $shown = 0
    foreach ($line in (Get-Content -LiteralPath $Path)) {
        if ($shown -ge 80) {
            break
        }
        $secretLine = $line -match "://" -or $line -match "(?i)password"
        if ($secretLine -or $line -match "SWINGTRADE_TEST_POSTGRES") {
            Write-Output "[redacted]"
        } else {
            Write-Output $line
        }
        $shown = $shown + 1
    }
}

function Set-RuntimePassword {
    if (-not [string]::IsNullOrEmpty($env:SWINGTRADE_TEST_POSTGRES_URL)) {
        return $true
    }
    if (-not [Environment]::UserInteractive) {
        return $false
    }
    $secure = Read-Host -AsSecureString -Prompt "Password"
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
    if ($env:SWINGTRADE_M11_POSTGRES_GRANT -ne "1" -or $AuthorizationName -ne $Authorization) {
        Write-Output "M11_POSTGRES_NOT_RUN"
        $script:M11Exit = 2
        return
    }
    $head = ((& git -C $Root rev-parse HEAD) | Out-String).Trim()
    $tree = ((& git -C $Root rev-parse "HEAD^{tree}") | Out-String).Trim()
    if ($head -ne $ExpectedCommit -or $tree -ne $ExpectedTree) {
        Write-Output "M11_POSTGRES_FAIL checkout is not the approved commit"
        $script:M11Exit = 1
        return
    }
    $porcelain = @(& git -C $Root status --porcelain)
    if ($porcelain.Count -gt 0) {
        Write-Output "M11_POSTGRES_FAIL relevant worktree is not clean"
        $script:M11Exit = 1
        return
    }
    if (-not (Set-RuntimePassword)) {
        Write-Output "M11_POSTGRES_FAIL"
        $script:M11Exit = 1
        return
    }
    $target = ((& py -3 $Helper target-check) | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $target -ne "M11_POSTGRES_TARGET_ACCEPTED") {
        Write-Output "M11_POSTGRES_IDENTITY_REFUSED"
        $script:M11Exit = 1
        return
    }
    $stamp = [guid]::NewGuid().ToString("N")
    $snap = Join-Path $env:TEMP ("m11-snap-" + $stamp + ".json")
    $junit = Join-Path $env:TEMP ("m11-junit-" + $stamp + ".xml")
    $log = Join-Path $env:TEMP ("m11-log-" + $stamp + ".txt")
    $script:M11Snap = $snap
    $script:M11Junit = $junit
    $script:M11Log = $log
    $before = ((& py -3 $Helper verify-before $snap) | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $before -ne "M11_POSTGRES_IDENTITY_OK") {
        Write-Output "M11_POSTGRES_IDENTITY_REFUSED"
        $script:M11Exit = 1
        return
    }
    $env:PYTHONPATH = "src"
    $pytestArgs = @(
        "-3", "-m", "pytest",
        "tests/integration/test_alpaca_paper_attempt_postgres.py",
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
        Show-Redacted $log
        Write-Output "M11_POSTGRES_PRESERVATION_FAILED"
        $script:M11Exit = 1
        return
    }
    if ($LASTEXITCODE -ne 0 -or $after -ne "M11_POSTGRES_PRESERVED") {
        Show-Redacted $log
        Write-Output "M11_POSTGRES_IDENTITY_REFUSED"
        $script:M11Exit = 1
        return
    }
    $counts = ((& py -3 $Helper junit $junit) | Out-String).Trim()
    $pattern = "^tests=(\d+) failures=(\d+) errors=(\d+) skipped=(\d+)$"
    $match = [regex]::Match($counts, $pattern)
    if (-not $match.Success) {
        Write-Output "M11_POSTGRES_FAIL test counts were not established"
        $script:M11Exit = 1
        return
    }
    $tests = [int]$match.Groups[1].Value
    $failures = [int]$match.Groups[2].Value
    $errors = [int]$match.Groups[3].Value
    $skipped = [int]$match.Groups[4].Value
    if ($skipped -ne 0) {
        Write-Output "M11_POSTGRES_FAIL authorized run skipped tests"
        $script:M11Exit = 1
        return
    }
    if ($pytestCode -ne 0 -or $failures -ne 0 -or $errors -ne 0 -or $tests -eq 0) {
        Show-Redacted $log
        Write-Output "M11_POSTGRES_FAIL"
        $script:M11Exit = 1
        return
    }
    Write-Output "M11_POSTGRES_PASS"
    $script:M11Exit = 0
}

try {
    Set-Location -LiteralPath $Root
    Invoke-Acceptance
} catch {
    Write-Output "M11_POSTGRES_FAIL"
    $script:M11Exit = 1
} finally {
    if ($script:M11Snap -and (Test-Path -LiteralPath $script:M11Snap)) {
        Remove-Item -LiteralPath $script:M11Snap -Force
    }
    if ($script:M11Junit -and (Test-Path -LiteralPath $script:M11Junit)) {
        Remove-Item -LiteralPath $script:M11Junit -Force
    }
    if ($script:M11Log -and (Test-Path -LiteralPath $script:M11Log)) {
        Remove-Item -LiteralPath $script:M11Log -Force
    }
    Clear-ProcessSecrets
}
exit $script:M11Exit
