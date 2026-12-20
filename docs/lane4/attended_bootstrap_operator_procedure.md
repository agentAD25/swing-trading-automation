# Attended development bootstrap and bounded testing procedure

- Recorded: 2026-12-20
- Status: source prepared. Not execution authority.
- Policy: `OPERATOR_LANE4_ATTENDED_BOOTSTRAP_AND_BOUNDED_TEST_POLICY_ACCEPTED`

This path is separate from signed Approach A and Approach B. Those
implementations stay unchanged. This path does not provide cryptographic
or principal-level proof of human identity. The Operator and Cursor share
one Windows identity. Attendance is an interactive checkpoint, not a
simulated agent confirmation.

Publication of this source does not authorize a PostgreSQL connection,
migration, grant, revoke, synthetic write, service mutation, or broker
submission.

Bind every typed decision to the commit and tree printed by preflight.
Do not approve a source version that is no longer current.

## Fixed target

- Host `127.0.0.1`
- Port `5433`
- Database `swingtrade_receipt_dev`
- System identifier `7707684291752896980`
- Administrative actor `swingtrade_cluster_admin`
- Migration role `swingtrade_migrator`
- Application role `swingtrade_app`
- Revision ceiling `0004_instruction_receipts`

Protected service `postgresql-x64-16` stays Running/Automatic.
Dedicated service `postgresql-swingtrade-16` is restored to Stopped/Manual
after bootstrap and after each real database suite.

Campaign evidence files:

- `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended\bootstrap-state.txt`
- `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended\bootstrap-evidence.jsonl`
- `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended\test-campaign\`

## One reviewed Operator sitting

The next sitting, after independent exact-tree verification, covers three
separate decisions:

1. `OPERATOR_LANE4_ATTENDED_DEV_SCHEMA_BOOTSTRAP_AUTHORIZED`
2. `OPERATOR_LANE4_TEMPORARY_MIGRATOR_PRIVILEGE_AUTHORIZED`
3. `OPERATOR_LANE4_BOUNDED_DEV_TEST_CAMPAIGN_AUTHORIZED`

A later reviewed source update during the 72-hour window uses
`OPERATOR_LANE4_BOUNDED_TEST_SOURCE_UPDATE_AUTHORIZED`. That update
cannot reset the clock or the 50-run allowance and cannot expand the
allowlist.

## Windows procedure

Use Windows PowerShell 5.1 from the verified checkout. Do not run this
procedure from a Cursor agent session.

### A-C. Read-only preflight

The launcher resolves the repository root from its own location. Do not
set `PYTHONPATH`. The calling console may start in any directory,
including `C:\WINDOWS\system32`. This block performs no database
changes and does not initialize state, bootstrap, or activate tests.

```powershell
$Checkout = "D:\SwingTrade\lane4-attended-bootstrap"
$ExpectedCommit = "<verified-commit>"
$ExpectedTree = "<verified-tree>"
Set-Location $Checkout
$Commit = git rev-parse HEAD
$Tree = git rev-parse "HEAD^{tree}"
$Dirty = git status --porcelain
Write-Host "commit=$Commit"
Write-Host "tree=$Tree"
if ($Commit -ne $ExpectedCommit -or $Tree -ne $ExpectedTree) {
    Write-Host "SOURCE_MISMATCH"
    exit 2
}
if ($Dirty) {
    Write-Host "SOURCE_DIRTY"
    exit 2
}
powershell -NoProfile -File (Join-Path $Checkout "tests\unit\attended_bootstrap_operator.ps1") preflight
Write-Host "preflight_exit=$LASTEXITCODE"
if ($LASTEXITCODE -ne 0) {
    Write-Host "PREFLIGHT_FAILED_STOP"
    exit $LASTEXITCODE
}
```

Replace the two expected identity values with the independently verified
commit and tree for the sitting. Expected preflight includes
`PREFLIGHT_DISPLAYED`, host `127.0.0.1`, port `5433`, database
`swingtrade_receipt_dev`, system identifier `7707684291752896980`,
revision ceiling `0004_instruction_receipts`, dedicated service
`postgresql-swingtrade-16`, protected service `postgresql-x64-16`, and
the current `git_commit` / `git_tree`.

Read-only service-permission inspection:

```powershell
powershell -NoProfile -File D:\SwingTrade\lane4-attended-bootstrap\tests\unit\prepare_attended_test_service.ps1
```

Expected: `operator_sid` equals
`S-1-5-21-3743536133-2908991368-2530198406-1001`. Stop if the script
prints `OPERATOR_IDENTITY_ABSENT`, `OPERATOR_IDENTITY_AMBIGUOUS`,
`OPERATOR_IDENTITY_CHANGED`, or `OPERATOR_IDENTITY_UNEXPECTED`.

Windows may store the Operator ACE as `(A;;LCRPWP;;;SID)`. That is the
canonical form of start, stop, and query. If `operator_ace_present=True`,
do not rerun `-Apply`. If `operator_ace_present=False`, run the same
script once from an elevated PowerShell with `-Apply`. The grant targets
the verified AlphaDrip Operator SID even if elevation uses another
administrator account. That grant is limited to start, stop, and query
on `postgresql-swingtrade-16`. It is not per-run approval and it does
not create a new campaign. Do this before bootstrap, because bootstrap
starts the dedicated service.

```powershell
powershell -NoProfile -File D:\SwingTrade\lane4-attended-bootstrap\tests\unit\prepare_attended_test_service.ps1 -Apply
```

Then, from the non-elevated Operator console:

```powershell
powershell -NoProfile -File D:\SwingTrade\lane4-attended-bootstrap\tests\unit\prepare_attended_test_service.ps1 -Validate
```

Expected: `OPERATOR_SERVICE_RIGHTS_PRESENT`. This check does not start
or stop either PostgreSQL service.

### D. Three bundled Operator decisions

Type these only after confirming the printed commit and tree:

1. `OPERATOR_LANE4_ATTENDED_DEV_SCHEMA_BOOTSTRAP_AUTHORIZED`
2. `OPERATOR_LANE4_TEMPORARY_MIGRATOR_PRIVILEGE_AUTHORIZED`
3. `OPERATOR_LANE4_BOUNDED_DEV_TEST_CAMPAIGN_AUTHORIZED`

### E. Safe state initialization

```powershell
powershell -NoProfile -File tests\unit\attended_bootstrap_operator.ps1 initialize-state
```

Expected: `STATE_INITIALIZED`.

### F-H. Privileged attended bootstrap

```powershell
powershell -NoProfile -File tests\unit\attended_bootstrap_operator.ps1 bootstrap
```

The command prompts for the two typed decisions, the attendance
confirmation printed from the current commit and tree, the
administrative password for `swingtrade_cluster_admin`, and the migrator
password for `swingtrade_migrator`. Passwords are not echoed or stored.
Expected success: `TRANSACTION_CLOSED` and exit code `0`.

### I-L. Read-only post-bootstrap verification

Independent schema/grant verification, temporary privilege
reconciliation, protected-service verification, and dedicated-service
restoration are performed by the bootstrap path. After success, confirm:

```powershell
Get-Service -Name postgresql-swingtrade-16
Get-Service -Name postgresql-x64-16
Get-Content D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended\bootstrap-state.txt
Get-Content D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended\bootstrap-evidence.jsonl
```

Expected: dedicated Stopped, protected Running, `status=COMMITTED_VERIFIED`,
and a final evidence record whose `outcome` is `TRANSACTION_CLOSED`.

### M. Test-campaign activation

```powershell
powershell -NoProfile -File tests\unit\attended_bootstrap_operator.ps1 activate-tests
powershell -NoProfile -File tests\unit\attended_bootstrap_operator.ps1 prepare-test-service
```

Expected: `TEST_CAMPAIGN_ACTIVATED` then `TEST_SERVICE_READY`.
After activation, allowlisted suite runs use the existing 72-hour /
50-run allowance. They do not need a new Operator decision, a new
administrative password, or a bootstrap retry.

### N-P. First real suites and recorded usage

```powershell
powershell -NoProfile -File tests\unit\attended_bootstrap_operator.ps1 run-suite --entry lane4_app_role_certification --invocation-id run-0001
powershell -NoProfile -File tests\unit\attended_bootstrap_operator.ps1 run-suite --entry lane2_lane4_combined_persistence --invocation-id run-0002
powershell -NoProfile -File tests\unit\attended_bootstrap_operator.ps1 status
```

Each real suite starts only the dedicated service if needed, checks
application-role identity and system identifier, reads the application
password from a prompt, passes that password to the child on stdin,
restores the dedicated service to Stopped/Manual, and records the
invocation. Expected success: `PASSED`.

Allowlisted suites:

- `lane4_app_role_certification`
- `lane2_lane4_combined_persistence`
- `paper_writer_regression`

Each suite invocation consumes one run, including failure, interruption,
or a crash after reservation. The launcher refuses a new invocation after
72 hours or 50 reserved runs. Restarting the dedicated service does not
create a new campaign.

## Q. Recovery

- `FAILED_RECONCILIATION_REQUIRED`: do not retry automatically. Inspect
  the dedicated database and campaign state.
- `PRIVILEGE_SETUP_FAILED` or `PRIVILEGE_CLEANUP_FAILED`: do not retry.
  Inspect temporary migrator CONNECT/CREATE and campaign state.
- `SERVICE_START_FAILED` or `SERVICE_RESTORATION_FAILED`: do not retry
  bootstrap. Restore `postgresql-swingtrade-16` to Stopped/Manual if it
  is still running. Do not touch `postgresql-x64-16`.
- `SYSTEM_IDENTIFIER_UNAVAILABLE` or `SYSTEM_IDENTIFIER_REJECTED`: stop.
  Do not grant function `EXECUTE` in this sitting.
- `DATABASE_OFFLINE` or `NOT_RUN`: the real suite did not certify.
  Inspect service state and campaign history. A reserved run is consumed.
- `CAMPAIGN_STATE_REJECTED`: stop. Do not recreate or reset the counter.
- `TEST_CAMPAIGN_EXPIRED` or `TEST_RUN_LIMIT_REJECTED`: stop. There is no
  renewal.
- `UNATTENDED_BOOTSTRAP_REJECTED`: rerun only in an attended Operator
  console.
- `PROTECTED_SERVICE_MODIFIED`: stop. Do not start, stop, or reconfigure
  `postgresql-x64-16`.
- `OPERATOR_IDENTITY_CHANGED` or `OPERATOR_IDENTITY_UNEXPECTED`: stop.
  Do not grant dedicated-service rights to a different SID.
- `ELEVATION_REQUIRED`: rerun `-Apply` from an elevated PowerShell, then
  return to the non-elevated Operator console.
- `OPERATOR_SERVICE_RIGHTS_ABSENT`: do not start bootstrap. Complete the
  one-time elevated `-Apply` first.

Same-Windows-identity limitation: the Operator account can modify
campaign files. This controller is crash-safe and fail-closed against
ordinary test-runner mutation. It is not a separate tamper-resistant
security boundary.
