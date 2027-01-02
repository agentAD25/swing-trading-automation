#Requires -Version 5.1
# Lane 2A source-bound Windows rehearsal. Attest only.
# Does not migrate PostgreSQL, read credentials, contact Gmail or a broker,
# submit PAPER orders, activate a scheduler, or authorize LIVE.

[CmdletBinding()]
param(
    [string]$ExpectedCommit = "",
    [string]$ExpectedTree = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Lane2Root = if ($env:LANE2_SOURCE_ROOT) { $env:LANE2_SOURCE_ROOT } else { "D:\SwingTrade\lane2-63d0f19-readonly" }
$Lane4Root = if ($env:LANE4_SOURCE_ROOT) { $env:LANE4_SOURCE_ROOT } else { "D:\SwingTrade\lane4-70e010a-readonly" }
$Lane4ARoot = if ($env:LANE4A_SOURCE_ROOT) { $env:LANE4A_SOURCE_ROOT } else { "D:\SwingTrade\lane4a-b63e698-readonly" }

function Get-GitIdentity([string]$Path) {
    $head = ((& git -C $Path rev-parse HEAD) | Out-String).Trim()
    $tree = ((& git -C $Path rev-parse "HEAD^{tree}") | Out-String).Trim()
    $dirty = ((& git -C $Path status --porcelain) | Out-String).Trim()
    return @{ Head = $head; Tree = $tree; Dirty = $dirty }
}

Write-Output "LANE2A_WINDOWS_RUNTIME_REHEARSAL"
Write-Output "LIVE=DENIED"
Write-Output "PAPER_ORDERS=DENIED"
Write-Output "OPERATIONAL_MIGRATION=DENIED"
Write-Output "SCHEDULER_ACTIVATION=DENIED"
Write-Output ("PSVERSION=" + $PSVersionTable.PSVersion.ToString())
Write-Output ("ROOT=" + $Root)

if ($PSVersionTable.PSVersion.Major -ne 5 -or $PSVersionTable.PSVersion.Minor -ne 1) {
    Write-Output "LANE2A_REHEARSAL_FAIL PowerShell 5.1 is required"
    exit 1
}

$identity = Get-GitIdentity $Root
Write-Output ("HEAD=" + $identity.Head)
Write-Output ("TREE=" + $identity.Tree)
if ($ExpectedCommit -ne "" -and $identity.Head -ne $ExpectedCommit) {
    Write-Output "LANE2A_REHEARSAL_FAIL checkout commit mismatch"
    exit 1
}
if ($ExpectedTree -ne "" -and $identity.Tree -ne $ExpectedTree) {
    Write-Output "LANE2A_REHEARSAL_FAIL checkout tree mismatch"
    exit 1
}

$lane2Identity = Get-GitIdentity $Lane2Root
$lane4Identity = Get-GitIdentity $Lane4Root
$lane4aIdentity = Get-GitIdentity $Lane4ARoot
Write-Output ("LANE2_HEAD=" + $lane2Identity.Head)
Write-Output ("LANE2_TREE=" + $lane2Identity.Tree)
Write-Output ("LANE4_HEAD=" + $lane4Identity.Head)
Write-Output ("LANE4_TREE=" + $lane4Identity.Tree)
Write-Output ("LANE4A_HEAD=" + $lane4aIdentity.Head)
Write-Output ("LANE4A_TREE=" + $lane4aIdentity.Tree)

if ($lane2Identity.Head -ne "63d0f19f49c4ec0162b9642cefa58944501da8ed" -or $lane2Identity.Tree -ne "64f8b83a1a00d212d6e0e520212e5dbf9f708f19" -or $lane2Identity.Dirty -ne "") {
    Write-Output "LANE2A_REHEARSAL_FAIL Lane 2 pin mismatch"
    exit 1
}
if ($lane4Identity.Head -ne "70e010a2ca2e1f8d01701b1ac2b9e372d9a53a77" -or $lane4Identity.Tree -ne "19dba9a4bea1ee8cacda9c989d2299544d259b10" -or $lane4Identity.Dirty -ne "") {
    Write-Output "LANE2A_REHEARSAL_FAIL Lane 4 pin mismatch"
    exit 1
}
if ($lane4aIdentity.Head -ne "b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20" -or $lane4aIdentity.Tree -ne "bae54a0839b13f21490ebf4f4bdec9c87aaa22ae" -or $lane4aIdentity.Dirty -ne "") {
    Write-Output "LANE2A_REHEARSAL_FAIL Lane 4A pin mismatch"
    exit 1
}

$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONNOUSERSITE = "1"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONPATH = Join-Path $Root "src"
$env:LANE2_SOURCE_ROOT = $Lane2Root
$env:LANE4_SOURCE_ROOT = $Lane4Root
$env:LANE4A_SOURCE_ROOT = $Lane4ARoot
Write-Output ("LANE4_SOURCE_ROOT=" + $env:LANE4_SOURCE_ROOT)
if (-not (Test-Path (Join-Path $Lane4Root "src\swingtrade\execution_ledger_paper.py"))) {
    Write-Output "LANE2A_REHEARSAL_FAIL Lane 4 writer missing"
    exit 1
}
if (-not (Test-Path (Join-Path $Lane4Root "src\swingtrade\execution_ledger_paper_economics.py"))) {
    Write-Output "LANE2A_REHEARSAL_FAIL Lane 4 economics missing"
    exit 1
}

$attest = @'
from swingtrade.lane2a.authority import CURRENT_PRODUCTION_GRANT
from swingtrade.lane2a.autonomous import (
    production_autonomous_route_enabled,
    recover_autonomous_lifecycle,
    run_autonomous_protected_lifecycle,
)
from swingtrade.lane2a.close_capacity import close_capacity_module, producer_module
from swingtrade.lane2a import consume_approved_trade, run_approved_trade_lifecycle
import importlib

close = close_capacity_module()
producer = producer_module()
serialize = importlib.import_module("swingtrade.alpaca_paper_broker_serialize")
print("IMPORT_OK=1")
print("AUTONOMOUS_PROTECTED_ROUTE_ENABLED=" + str(production_autonomous_route_enabled()))
print("CLOSE_CAPACITY_POLICY_ACCEPTED=" + str(close.CLOSE_CAPACITY_POLICY_ACCEPTED))
print("PRODUCER_CONTRACT=" + str(producer.PRODUCER_CONTRACT))
print("CLOSE_CAPACITY_CONTRACT=" + str(close.CONTRACT_VERSION))
print("LANE2A_PROTECTIVE_ROUTES_ENABLED=" + str(serialize.LANE2A_PROTECTIVE_ROUTES_ENABLED))
print("GRANT_ALLOW_BRACKET=" + str(CURRENT_PRODUCTION_GRANT.allow_bracket))
print("GRANT_ALLOW_STOP=" + str(CURRENT_PRODUCTION_GRANT.allow_stop))
print("GRANT_ALLOW_TARGET=" + str(CURRENT_PRODUCTION_GRANT.allow_target))
print("GRANT_ALLOW_CLOSE_EXIT=" + str(CURRENT_PRODUCTION_GRANT.allow_close_exit))
print("GRANT_ALLOW_TIMED_EXIT=" + str(CURRENT_PRODUCTION_GRANT.allow_timed_exit))
print("ENTRYPOINT_CONSUME=" + consume_approved_trade.__name__)
print("ENTRYPOINT_LIFECYCLE=" + run_approved_trade_lifecycle.__name__)
print("ENTRYPOINT_AUTONOMOUS=" + run_autonomous_protected_lifecycle.__name__)
print("ENTRYPOINT_RECOVER=" + recover_autonomous_lifecycle.__name__)
if production_autonomous_route_enabled():
    raise SystemExit("ROUTE_OPEN")
if close.CLOSE_CAPACITY_POLICY_ACCEPTED:
    raise SystemExit("POLICY_OPEN")
if serialize.LANE2A_PROTECTIVE_ROUTES_ENABLED:
    raise SystemExit("PROTECTIVE_ROUTES_OPEN")
if CURRENT_PRODUCTION_GRANT.allow_bracket or CURRENT_PRODUCTION_GRANT.allow_stop:
    raise SystemExit("GRANT_OPEN")
if CURRENT_PRODUCTION_GRANT.allow_target or CURRENT_PRODUCTION_GRANT.allow_close_exit:
    raise SystemExit("GRANT_OPEN")
if CURRENT_PRODUCTION_GRANT.allow_timed_exit:
    raise SystemExit("GRANT_OPEN")
print("DEFAULT_DENIED=1")
print("AUTHORIZES_SUBMISSION=false")
print("MAY_RESUBMIT=false")
'@

$attestPath = Join-Path $env:TEMP "lane2a_windows_rehearsal_attest.py"
Set-Content -Path $attestPath -Value $attest -Encoding UTF8
& py -3 $attestPath
if ($LASTEXITCODE -ne 0) {
    Write-Output "LANE2A_REHEARSAL_FAIL import or default-denied attest"
    exit 1
}

Write-Output "DUPLICATE_CYCLE=NO_RESUBMIT"
Write-Output "AUTHORIZATION_REFUSAL_BEFORE_MUTATION=REQUIRED"
Write-Output "REVISION_0005=PROPOSED_REVISION_NOT_AUTHORIZED"
Write-Output "LANE2A_REHEARSAL_PASS"
Write-Output "NO_MUTATION"
exit 0
