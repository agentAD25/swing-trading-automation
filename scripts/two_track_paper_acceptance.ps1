# Two-track PAPER acceptance procedure. Windows PowerShell 5.1.
# Invoke with -File. This script performs no broker request and no database
# connection. Provider-dispatch source remains operationally denied.
# Test A and Test B are selected separately. This script never continues
# from Test A to Test B.
#
# Offline fixture verification:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\two_track_paper_acceptance.ps1 `
#     -Mode Offline -Track A -ExpectedCommit <sha> -ExpectedTree <tree>
#
# Operational sitting, only after canonical integration and later release:
#   bind ExpectedCommit/ExpectedTree/CanonicalCommit/CanonicalTree to the
#   integrated canonical identity. A specialist candidate SHA is not an
#   executable canonical release command.
#
# Nonempty evidence strings are not authorization. Parameters are passed to
# Python through the process environment, not interpolated into source.

[CmdletBinding()]
param(
    [string]$Mode = "Operational",
    [string]$Track = "",
    [string]$ExpectedCommit = "",
    [string]$ExpectedTree = "",
    [string]$CanonicalCommit = "",
    [string]$CanonicalTree = "",
    [string]$InstructionId = "",
    [string]$LimitPrice = "",
    [string]$AuditId = "",
    [string]$SessionId = "",
    [string]$ObservedAt = "",
    [string]$PostgresEvidence = "",
    [string]$ApplicationRoleEvidence = "",
    [string]$OperationalRelease = "",
    [string]$EvidenceCommit = "",
    [string]$EvidenceTree = "",
    [string]$Database = "",
    [string]$CampaignId = "",
    [string]$ExpectedCampaignId = "",
    [string]$AccountId = "",
    [string]$ExpectedAccountId = "",
    [string]$EvidenceExpiresAt = "",
    [string]$ReleaseId = "",
    [string]$ClockOpen = "",
    [string]$AssetTradable = "",
    [string]$Position = "",
    [string]$OpenOrders = "",
    [string]$DayCount = "",
    [string]$CampaignCount = "",
    [string]$ExpectedWriterBlob = ""
)

$ErrorActionPreference = "Stop"

function Write-Result([string]$Text) {
    Write-Output $Text
}

if ($MyInvocation.InvocationName -eq ".") {
    Write-Result "TWO_TRACK_DENIED DOT_SOURCE_REFUSED"
    exit 1
}

$repo = Split-Path -Parent $PSScriptRoot
$commit = (git -C $repo rev-parse HEAD).Trim()
$tree = (git -C $repo rev-parse "HEAD^{tree}").Trim()
$dirty = git -C $repo status --porcelain
if ($ExpectedCommit -eq "" -or $ExpectedTree -eq "") {
    Write-Result "TWO_TRACK_DENIED EXPECTED_IDENTITY_REQUIRED"
    exit 1
}
if ($commit -ne $ExpectedCommit -or $tree -ne $ExpectedTree) {
    Write-Result "TWO_TRACK_DENIED SOURCE_IDENTITY_MISMATCH"
    exit 1
}
if ($dirty) {
    Write-Result "TWO_TRACK_DENIED WORKING_TREE_DIRTY"
    exit 1
}

$owned = @(
    "src/swingtrade/alpaca_paper_lifecycle.py",
    "src/swingtrade/alpaca_paper_acceptance_cli.py",
    "src/swingtrade/alpaca_paper_dispatch.py",
    "src/swingtrade/alpaca_paper_import_integrity.py",
    "src/swingtrade/execution_ledger_paper.py",
    "scripts/two_track_paper_acceptance.ps1"
)
foreach ($relative in $owned) {
    $workBlob = (git -C $repo hash-object $relative).Trim()
    $headBlob = (git -C $repo rev-parse "HEAD:$relative").Trim()
    if ($workBlob -eq "" -or $workBlob -ne $headBlob) {
        Write-Result "TWO_TRACK_DENIED SOURCE_CONTENT_MISMATCH"
        exit 1
    }
}

$writer = (git -C $repo hash-object "src/swingtrade/execution_ledger_paper.py").Trim()
if ($writer -eq "") {
    Write-Result "TWO_TRACK_DENIED WRITER_IDENTITY_UNAVAILABLE"
    exit 1
}
if ($ExpectedWriterBlob -ne "" -and $writer -ne $ExpectedWriterBlob) {
    Write-Result "TWO_TRACK_DENIED WRITER_IDENTITY_MISMATCH"
    exit 1
}
$windowsIdentity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
if ([string]::IsNullOrWhiteSpace($windowsIdentity)) {
    Write-Result "TWO_TRACK_DENIED WINDOWS_IDENTITY_MISMATCH"
    exit 1
}
$python = & py -3 -c "import sys; print(sys.version_info[0])"
if ($LASTEXITCODE -ne 0 -or "$python".Trim() -ne "3") {
    Write-Result "TWO_TRACK_DENIED PYTHON_RUNTIME_REJECTED"
    exit 1
}

$probe = @'
import sys
from swingtrade.alpaca_paper_attempt import submit_paper_order
from swingtrade.alpaca_paper_dispatch import dispatch_paper_order
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import (
    application_role_certified,
    approved_test_order,
    campaign_atomic_ceiling_certified,
    invoke_operational_lifecycle,
    operational_order_gate,
    run_lifecycle,
)
from decimal import Decimal
from datetime import UTC, datetime

try:
    operational_order_gate()
except GrantError as error:
    if error.reason != "ORDER_DURABILITY_UNAVAILABLE":
        print("DENIAL_PROBE_UNEXPECTED_REASON")
        sys.exit(3)
except Exception:
    print("DENIAL_PROBE_UNEXPECTED_EXCEPTION")
    sys.exit(3)
else:
    print("DENIAL_PROBE_GATE_OPEN")
    sys.exit(3)

try:
    submit_paper_order()
except GrantError as error:
    if error.reason != "ORDER_DURABILITY_UNAVAILABLE":
        print("DENIAL_PROBE_UNEXPECTED_REASON")
        sys.exit(3)
except Exception:
    print("DENIAL_PROBE_UNEXPECTED_EXCEPTION")
    sys.exit(3)
else:
    print("DENIAL_PROBE_GATE_OPEN")
    sys.exit(3)

if application_role_certified():
    print("DENIAL_PROBE_ROLE_FABRICATED")
    sys.exit(3)

if campaign_atomic_ceiling_certified():
    print("DENIAL_PROBE_CAMPAIGN_FABRICATED")
    sys.exit(3)

if invoke_operational_lifecycle.__name__ != "invoke_operational_lifecycle":
    print("DENIAL_PROBE_UNEXPECTED_EXCEPTION")
    sys.exit(3)

order = approved_test_order(
    limit_price=Decimal("10"),
    campaign_id="camp",
    account_id="acct",
    session_id="sess",
)
try:
    dispatch_paper_order(order, broker_client_order_id="lane2probe")
except GrantError as error:
    if error.reason != "ORDER_DURABILITY_UNAVAILABLE":
        print("DENIAL_PROBE_UNEXPECTED_REASON")
        sys.exit(3)
except Exception:
    print("DENIAL_PROBE_UNEXPECTED_EXCEPTION")
    sys.exit(3)
else:
    print("DENIAL_PROBE_GATE_OPEN")
    sys.exit(3)

if run_lifecycle.__name__ != "run_lifecycle":
    print("DENIAL_PROBE_UNEXPECTED_EXCEPTION")
    sys.exit(3)
print("ORDER_DURABILITY_UNAVAILABLE")
'@

$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONNOUSERSITE = "1"
$env:PYTHONPATH = Join-Path $repo "src"
$importProbe = @'
from swingtrade.alpaca_paper_import_integrity import require_checkout_imports
require_checkout_imports()
print("IMPORT_INTEGRITY_OK")
'@
$importFile = Join-Path $env:TEMP ("lane2-two-track-import-probe-" + [guid]::NewGuid().ToString("N") + ".py")
$previousImport = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    Set-Content -Path $importFile -Value $importProbe -Encoding ascii
    $importOut = & py -3 $importFile 2>&1
    $importCode = $LASTEXITCODE
}
finally {
    $ErrorActionPreference = $previousImport
    Remove-Item $importFile -ErrorAction SilentlyContinue
}
$importText = ($importOut | Out-String).Trim()
if ($importCode -ne 0 -or $importText -ne "IMPORT_INTEGRITY_OK") {
    Write-Result "TWO_TRACK_DENIED STALE_IMPORT_REJECTED"
    Write-Result $importText
    exit 1
}
$probeFile = Join-Path $env:TEMP ("lane2-two-track-denial-probe-" + [guid]::NewGuid().ToString("N") + ".py")
$previous = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    Set-Content -Path $probeFile -Value $probe -Encoding ascii
    $probeOut = & py -3 $probeFile 2>&1
    $probeCode = $LASTEXITCODE
}
finally {
    $ErrorActionPreference = $previous
    Remove-Item $probeFile -ErrorAction SilentlyContinue
}
$probeText = ($probeOut | Out-String).Trim()
if ($probeText -match "DENIAL_PROBE_UNEXPECTED_EXCEPTION") {
    Write-Result "TWO_TRACK_DENIED UNEXPECTED_PYTHON_EXCEPTION"
    Write-Result $probeText
    exit 1
}
if ($probeCode -ne 0 -or $probeText -ne "ORDER_DURABILITY_UNAVAILABLE") {
    Write-Result "TWO_TRACK_DENIED DENIAL_PROBE_FAILED"
    Write-Result $probeText
    exit 1
}

if ($Track -ne "A" -and $Track -ne "B") {
    Write-Result "TWO_TRACK_DENIED TRACK_SELECTION_REQUIRED"
    exit 1
}

if ($Mode -eq "Offline") {
    Write-Result "AUDIT_ID=offline-$Track"
    Write-Result "TRACK=$Track"
    Write-Result "MODE=OFFLINE_FIXTURE"
    Write-Result "SOURCE_COMMIT=$commit"
    Write-Result "SOURCE_TREE=$tree"
    Write-Result "WRITER_BLOB=$writer"
    Write-Result "PROVIDER_DISPATCH_SOURCE_IMPLEMENTED_OPERATIONAL_INVOCATION_DENIED"
    Write-Result "ORDER_DURABILITY_UNAVAILABLE"
    $env:LANE2_OFFLINE_MATRIX = "1"
    $env:LANE2_TRACK = $Track
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $matrixOut = & py -3 -m swingtrade.alpaca_paper_acceptance_cli 2>&1
        $matrixCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
        Remove-Item Env:LANE2_OFFLINE_MATRIX -ErrorAction SilentlyContinue
        Remove-Item Env:LANE2_TRACK -ErrorAction SilentlyContinue
        Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
    }
    $matrixText = ($matrixOut | Out-String).Trim()
    if ($matrixText -ne "") {
        Write-Result $matrixText
    }
    if ($matrixCode -ne 2) {
        Write-Result "TWO_TRACK_DENIED OFFLINE_MATRIX_FAILED"
        exit 1
    }
    if ($Track -eq "B") {
        Write-Result "TEST_B_TECHNICAL_READY_WAITING_AUTHENTIC_INSTRUCTION"
    } else {
        Write-Result "TEST_A_OFFLINE_SOURCE_READY"
    }
    exit 2
}

if ($Mode -ne "Operational") {
    Write-Result "TWO_TRACK_DENIED MODE_REJECTED"
    exit 1
}
if ($CanonicalCommit -eq "" -or $CanonicalTree -eq "") {
    Write-Result "TWO_TRACK_DENIED CANONICAL_INTEGRATION_REQUIRED"
    exit 1
}
$canonicalHead = (git -C $repo rev-parse origin/main).Trim()
$canonicalTree = (git -C $repo rev-parse "origin/main^{tree}").Trim()
if ($CanonicalCommit -ne $canonicalHead -or $CanonicalTree -ne $canonicalTree) {
    Write-Result "TWO_TRACK_DENIED CANONICAL_IDENTITY_MISMATCH"
    exit 1
}
if ($commit -ne $CanonicalCommit -or $tree -ne $CanonicalTree) {
    Write-Result "TWO_TRACK_DENIED CANDIDATE_IS_NOT_CANONICAL_RELEASE"
    exit 1
}
if ($AuditId -eq "") {
    Write-Result "TWO_TRACK_DENIED AUDIT_IDENTITY_REQUIRED"
    exit 1
}
if ($SessionId -eq "" -or $ObservedAt -eq "") {
    Write-Result "TWO_TRACK_DENIED ATTENDED_SESSION_AND_OBSERVATIONS_REQUIRED"
    exit 1
}
if (
    $ClockOpen -eq "" -or $AssetTradable -eq "" -or $Position -eq "" -or
    $OpenOrders -eq "" -or $DayCount -eq "" -or $CampaignCount -eq ""
) {
    Write-Result "TWO_TRACK_DENIED FRESH_OBSERVATIONS_REQUIRED"
    exit 1
}

$env:LANE2_TRACK = $Track
$env:LANE2_INSTRUCTION_ID = $InstructionId
$env:LANE2_LIMIT_PRICE = $LimitPrice
$env:LANE2_SESSION_ID = $SessionId
$env:LANE2_OBSERVED_AT = $ObservedAt
$env:LANE2_POSTGRES_EVIDENCE = $PostgresEvidence
$env:LANE2_APPLICATION_ROLE_EVIDENCE = $ApplicationRoleEvidence
$env:LANE2_OPERATIONAL_RELEASE = $OperationalRelease
$env:LANE2_EVIDENCE_COMMIT = $EvidenceCommit
$env:LANE2_EVIDENCE_TREE = $EvidenceTree
$env:LANE2_DATABASE = $Database
$env:LANE2_CAMPAIGN_ID = $CampaignId
$env:LANE2_EXPECTED_CAMPAIGN_ID = $ExpectedCampaignId
$env:LANE2_ACCOUNT_ID = $AccountId
$env:LANE2_EXPECTED_ACCOUNT_ID = $ExpectedAccountId
$env:LANE2_EVIDENCE_EXPIRES_AT = $EvidenceExpiresAt
$env:LANE2_RELEASE_ID = $ReleaseId
$env:LANE2_CLOCK_OPEN = $ClockOpen
$env:LANE2_ASSET_TRADABLE = $AssetTradable
$env:LANE2_POSITION = $Position
$env:LANE2_OPEN_ORDERS = $OpenOrders
$env:LANE2_DAY_COUNT = $DayCount
$env:LANE2_CAMPAIGN_COUNT = $CampaignCount

$previous = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    $authOut = & py -3 -m swingtrade.alpaca_paper_acceptance_cli 2>&1
    $authCode = $LASTEXITCODE
}
finally {
    $ErrorActionPreference = $previous
    Remove-Item Env:LANE2_TRACK -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_INSTRUCTION_ID -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_LIMIT_PRICE -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_SESSION_ID -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_OBSERVED_AT -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_POSTGRES_EVIDENCE -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_APPLICATION_ROLE_EVIDENCE -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_OPERATIONAL_RELEASE -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_EVIDENCE_COMMIT -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_EVIDENCE_TREE -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_DATABASE -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_CAMPAIGN_ID -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_EXPECTED_CAMPAIGN_ID -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_ACCOUNT_ID -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_EXPECTED_ACCOUNT_ID -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_EVIDENCE_EXPIRES_AT -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_RELEASE_ID -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_CLOCK_OPEN -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_ASSET_TRADABLE -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_POSITION -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_OPEN_ORDERS -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_DAY_COUNT -ErrorAction SilentlyContinue
    Remove-Item Env:LANE2_CAMPAIGN_COUNT -ErrorAction SilentlyContinue
    Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
}
$authText = ($authOut | Out-String).Trim()
if ($authText -match "TWO_TRACK_DENIED UNEXPECTED_PYTHON_EXCEPTION" -or $authCode -eq 1) {
    Write-Result "AUDIT_ID=$AuditId"
    Write-Result "TRACK=$Track"
    Write-Result "SOURCE_COMMIT=$commit"
    Write-Result "SOURCE_TREE=$tree"
    if ($authText -ne "") {
        Write-Result $authText
    } else {
        Write-Result "TWO_TRACK_DENIED UNEXPECTED_PYTHON_EXCEPTION"
    }
    if ($authText -match "RECONCILE_REQUIRED") {
        Write-Result "TWO_TRACK_RECONCILE_REQUIRED"
        exit 3
    }
    exit 1
}

Write-Result "AUDIT_ID=$AuditId"
Write-Result "TRACK=$Track"
Write-Result "SOURCE_COMMIT=$commit"
Write-Result "SOURCE_TREE=$tree"
Write-Result "CANONICAL_COMMIT=$CanonicalCommit"
Write-Result "CANONICAL_TREE=$CanonicalTree"
Write-Result "WRITER_BLOB=$writer"
Write-Result "SESSION_ID=$SessionId"
Write-Result "OBSERVED_AT=$ObservedAt"
Write-Result $authText
exit $authCode
