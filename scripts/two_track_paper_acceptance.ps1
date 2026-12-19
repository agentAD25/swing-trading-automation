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
# Nonempty evidence strings are not authorization.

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
    [string]$OperationalRelease = ""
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

$probe = @'
import sys
from swingtrade.alpaca_paper_attempt import submit_paper_order
from swingtrade.alpaca_paper_grant import GrantError
from swingtrade.alpaca_paper_lifecycle import application_role_certified, operational_order_gate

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
print("ORDER_DURABILITY_UNAVAILABLE")
'@

$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONPATH = Join-Path $repo "src"
$probeFile = Join-Path $env:TEMP "lane2-two-track-denial-probe.py"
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
    Write-Result "PROVIDER_DISPATCH_SOURCE_IMPLEMENTED_OPERATIONAL_INVOCATION_DENIED"
    Write-Result "ORDER_DURABILITY_UNAVAILABLE"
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

$auth = @"
from swingtrade.alpaca_paper_lifecycle import evaluate_acceptance_authority
print(evaluate_acceptance_authority(
    postgres_evidence='$PostgresEvidence',
    application_role_evidence='$ApplicationRoleEvidence',
    operational_release='$OperationalRelease',
    instruction_id='$InstructionId',
    expected_instruction_id='direct_aapl_test_a' if '$Track' == 'A' else '$InstructionId',
    session_fresh=True,
))
"@
$authFile = Join-Path $env:TEMP "lane2-two-track-authority-probe.py"
try {
    Set-Content -Path $authFile -Value $auth -Encoding ascii
    $authOut = & py -3 $authFile 2>&1
    $authCode = $LASTEXITCODE
}
finally {
    Remove-Item $authFile -ErrorAction SilentlyContinue
}
$authText = ($authOut | Out-String).Trim()
if ($authCode -ne 0) {
    Write-Result "TWO_TRACK_DENIED UNEXPECTED_PYTHON_EXCEPTION"
    Write-Result $authText
    exit 1
}
if ($authText -ne "ORDER_DURABILITY_UNAVAILABLE" -and $authText -ne "RUNTIME_ROLE_UNCERTIFIED") {
    Write-Result "TWO_TRACK_DENIED $authText"
    exit 1
}

try {
    Write-Result "AUDIT_ID=$AuditId"
    Write-Result "TRACK=$Track"
    Write-Result "SOURCE_COMMIT=$commit"
    Write-Result "SOURCE_TREE=$tree"
    Write-Result "CANONICAL_COMMIT=$CanonicalCommit"
    Write-Result "CANONICAL_TREE=$CanonicalTree"
    Write-Result "SESSION_ID=$SessionId"
    Write-Result "OBSERVED_AT=$ObservedAt"
    Write-Result "POSTGRES_EVIDENCE_CLASSIFIED"
    Write-Result "APPLICATION_ROLE_EVIDENCE_CLASSIFIED"
    Write-Result "OPERATIONAL_RELEASE_CLASSIFIED"
    if ($Track -eq "B") {
        Write-Result "TEST_B_BLOCKED STATSEDGE_EXECUTABLE_HANDOFF_ABSENT"
        Write-Result "PROVIDER_DISPATCH_SOURCE_IMPLEMENTED_OPERATIONAL_INVOCATION_DENIED"
        Write-Result "ORDER_DURABILITY_UNAVAILABLE"
        exit 2
    }
    if ($InstructionId -eq "" -or $LimitPrice -eq "") {
        Write-Result "TEST_A_DENIED INSTRUCTION_AND_PRICE_REQUIRED"
        exit 1
    }
    Write-Result "TEST_A_PREPARATION_ONLY"
    Write-Result "INSTRUCTION_ID=$InstructionId"
    Write-Result "LIMIT_PRICE=$LimitPrice"
    Write-Result "CANONICAL_INTEGRATION_REQUIRED"
    Write-Result "APPLICATION_ROLE_CERTIFICATION_NOT_RUN"
    Write-Result "REAL_POSTGRESQL_CONSUMER_ACCEPTANCE_NOT_RUN"
    Write-Result "PROVIDER_DISPATCH_SOURCE_IMPLEMENTED_OPERATIONAL_INVOCATION_DENIED"
    Write-Result "ORDER_DURABILITY_UNAVAILABLE"
    exit 2
}
finally {
    Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
}
