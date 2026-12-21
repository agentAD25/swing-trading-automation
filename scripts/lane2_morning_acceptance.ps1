# Consolidated Lane 2 morning acceptance. Windows PowerShell 5.1.
# Invoke with -File. Do not dot-source.
# Stops on any failed or uncertain protected operation.
# Does not submit a LIVE order. Track B runs only when independently eligible.

[CmdletBinding()]
param(
    [string]$ExpectedCommit = "",
    [string]$ExpectedTree = "",
    [string]$LimitPrice = "",
    [string]$InstructionId = "direct_aapl_test_a",
    [string]$TrackBInstructionId = "",
    [string]$TrackBLimitPrice = "",
    [string]$PrivateKeyPath = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$script:FinalExit = 1

if ($MyInvocation.InvocationName -eq ".") {
    Write-Output "LANE2_MORNING_ACCEPTANCE_FAIL"
    exit 1
}

function Stop-Morning([string]$Reason) {
    Write-Output ("LANE2_MORNING_ACCEPTANCE_STOP " + $Reason)
    exit 1
}

$head = ((& git -C $Root rev-parse HEAD) | Out-String).Trim()
$tree = ((& git -C $Root rev-parse "HEAD^{tree}") | Out-String).Trim()
if ($ExpectedCommit -eq "" -or $ExpectedTree -eq "" -or $head -ne $ExpectedCommit -or $tree -ne $ExpectedTree) {
    Stop-Morning "checkout is not the approved commit"
}
Write-Output "SOURCE_COMMIT=$head"
Write-Output "SOURCE_TREE=$tree"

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
    Stop-Morning "import integrity"
}

$service = Get-Service -Name "postgresql-swingtrade-16" -ErrorAction SilentlyContinue
if ($null -eq $service) {
    Stop-Morning "postgresql-swingtrade-16 absent"
}
Write-Output ("POSTGRES_SERVICE=" + $service.Status)
if ($service.Status -ne "Running") {
    Stop-Morning "postgresql-swingtrade-16 is not running"
}

& powershell -NoProfile -File (Join-Path $Root "scripts\lane2_failed_sitting_reconciliation.ps1") `
    -ExpectedCommit $ExpectedCommit `
    -ExpectedTree $ExpectedTree
if ($LASTEXITCODE -ne 0) {
    Stop-Morning "failed-sitting reconciliation"
}

$env:SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT = "1"
& powershell -NoProfile -File (Join-Path $Root "scripts\lane2_final_writer_postgres_acceptance.ps1") `
    -ExpectedCommit $ExpectedCommit `
    -ExpectedTree $ExpectedTree `
    -AuthorizationName "OPERATOR_LANE2_FINAL_PAPER_WRITER_CONSUMER_TEST_ONLY_AUTHORIZED"
if ($LASTEXITCODE -ne 0) {
    Stop-Morning "final writer sitting"
}
Remove-Item Env:SWINGTRADE_LANE2_FINAL_WRITER_POSTGRES_GRANT -ErrorAction SilentlyContinue

$env:SWINGTRADE_LANE2_RELEASE_CONSUME_POSTGRES_GRANT = "1"
& powershell -NoProfile -File (Join-Path $Root "scripts\lane2_release_consume_postgres_acceptance.ps1") `
    -ExpectedCommit $ExpectedCommit `
    -ExpectedTree $ExpectedTree `
    -AuthorizationName "OPERATOR_LANE2_RELEASE_CONSUME_POSTGRES_TEST_ONLY_AUTHORIZED"
if ($LASTEXITCODE -ne 0) {
    Stop-Morning "release consume sitting"
}
Remove-Item Env:SWINGTRADE_LANE2_RELEASE_CONSUME_POSTGRES_GRANT -ErrorAction SilentlyContinue

$env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_GRANT = "1"
& powershell -NoProfile -File (Join-Path $Root "scripts\lane2_runtime_app_role_acceptance.ps1") `
    -ExpectedCommit $ExpectedCommit `
    -ExpectedTree $ExpectedTree `
    -AuthorizationName "OPERATOR_LANE2_RUNTIME_APP_ROLE_TEST_ONLY_AUTHORIZED"
if ($LASTEXITCODE -ne 0) {
    Stop-Morning "runtime application-role sitting"
}
Remove-Item Env:SWINGTRADE_LANE2_RUNTIME_APP_ROLE_GRANT -ErrorAction SilentlyContinue

$evidence = & py -3 -c "from swingtrade.alpaca_paper_evidence import classify_final_writer_evidence, classify_release_consume_evidence, classify_runtime_evidence; from swingtrade.alpaca_paper_acceptance_cli import promote_trusted_acceptance; print(classify_final_writer_evidence()); print(classify_release_consume_evidence()); print(classify_runtime_evidence()); print(promote_trusted_acceptance())"
$evidenceLines = @($evidence | ForEach-Object { "$_".Trim() } | Where-Object { $_ -ne "" })
if (
    $evidenceLines.Count -lt 4 -or
    $evidenceLines[0] -ne "EVIDENCE_BOUND" -or
    $evidenceLines[1] -ne "EVIDENCE_BOUND" -or
    $evidenceLines[2] -ne "EVIDENCE_BOUND" -or
    $evidenceLines[3] -ne "TRUSTED_EVIDENCE_PROMOTION_READY"
) {
    Stop-Morning "evidence receipts incomplete"
}
Write-Output "TRUSTED_EVIDENCE_PROMOTION_READY"

if ($LimitPrice -eq "") {
    Stop-Morning "LIMIT_PRICE_REQUIRED"
}
if ($PrivateKeyPath -eq "" -or -not (Test-Path $PrivateKeyPath)) {
    Stop-Morning "SIGNING_KEY_REQUIRED"
}

Write-Output "BEGIN_ATTENDED_SESSION_REQUIRED"
& py -3 -c "from swingtrade.alpaca_paper_campaign import begin_attended_session; print(begin_attended_session())"
if ($LASTEXITCODE -ne 0) {
    Stop-Morning "attended session"
}

$fields = Join-Path $env:TEMP "lane2-operational-release-fields.json"
$signed = Join-Path $env:TEMP "lane2-operational-release-signed"
New-Item -ItemType Directory -Force -Path $signed | Out-Null
& py -3 -m swingtrade.alpaca_paper_operational_release prepare --limit-price $LimitPrice --instruction-id $InstructionId --track A --output $fields
if ($LASTEXITCODE -ne 0) {
    Stop-Morning "release field preparation"
}
& py -3 -m swingtrade.alpaca_paper_operational_release sign --private-key $PrivateKeyPath --fields $fields --output $signed
if ($LASTEXITCODE -ne 0) {
    Stop-Morning "release signing"
}
$published = Join-Path $env:ProgramData "swing-trading\lane2-paper-release"
New-Item -ItemType Directory -Force -Path $published | Out-Null
Copy-Item -Force (Join-Path $signed "operational-release.bundle") (Join-Path $published "operational-release.bundle")
& py -3 -m swingtrade.alpaca_paper_operational_release verify
if ($LASTEXITCODE -ne 0) {
    Stop-Morning "release verification"
}

$env:LANE2_TRACK = "A"
$env:LANE2_INSTRUCTION_ID = $InstructionId
$env:LANE2_LIMIT_PRICE = $LimitPrice
& py -3 -m swingtrade.alpaca_paper_acceptance_cli
$trackA = $LASTEXITCODE
Write-Output ("TRACK_A_EXIT=" + $trackA)
if ($trackA -ne 0) {
    Stop-Morning "Track A execution"
}

if ($TrackBInstructionId -ne "" -and $TrackBLimitPrice -ne "") {
    $env:LANE2_TRACK = "B"
    $env:LANE2_INSTRUCTION_ID = $TrackBInstructionId
    $env:LANE2_LIMIT_PRICE = $TrackBLimitPrice
    & py -3 -m swingtrade.alpaca_paper_acceptance_cli
    $trackB = $LASTEXITCODE
    Write-Output ("TRACK_B_EXIT=" + $trackB)
    if ($trackB -ne 0) {
        Stop-Morning "Track B execution"
    }
} else {
    Write-Output "TRACK_B_BLOCKED AUTHENTIC_STATSEDGE_INSTRUCTION_UNAVAILABLE"
}

Write-Output "LANE2_MORNING_ACCEPTANCE_COMPLETE"
$script:FinalExit = 0
Remove-Item Env:LANE2_TRACK -ErrorAction SilentlyContinue
Remove-Item Env:LANE2_INSTRUCTION_ID -ErrorAction SilentlyContinue
Remove-Item Env:LANE2_LIMIT_PRICE -ErrorAction SilentlyContinue
Remove-Item Env:SWINGTRADE_TEST_POSTGRES_URL -ErrorAction SilentlyContinue
Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
exit $script:FinalExit
