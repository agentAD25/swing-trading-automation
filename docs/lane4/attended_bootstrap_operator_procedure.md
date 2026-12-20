# Attended development bootstrap and bounded testing procedure

- Recorded: 2026-12-20
- Status: source prepared. Not execution authority.
- Policy: `OPERATOR_LANE4_ATTENDED_BOOTSTRAP_AND_BOUNDED_TEST_POLICY_ACCEPTED`

This path is separate from signed Approach A and Approach B. Those
implementations stay unchanged. This path does not provide cryptographic
or principal-level proof of human identity. The Operator and Cursor share
one Windows identity. Attendance is the Operator launching the reviewed
command, not a typed confirmation string.

Publication of this source does not authorize a PostgreSQL connection,
migration, grant, revoke, synthetic write, service mutation, or broker
submission.

Inspect the script and the printed effects before executing it.
Knowingly launching the reviewed, source-bound PowerShell command
constitutes authorization for its documented, bounded operation.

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

## Dedicated-service rights

The Operator ACE on `postgresql-swingtrade-16` is already present as
`(A;;LCRPWP;;;S-1-5-21-3743536133-2908991368-2530198406-1001)`.
That is the canonical form of start, stop, and query. Do not rerun
`-Apply` while `operator_ace_present=True`.

Read-only inspection:

```powershell
powershell -NoProfile -File D:\SwingTrade\lane4-attended-bootstrap\tests\unit\prepare_attended_test_service.ps1
powershell -NoProfile -File D:\SwingTrade\lane4-attended-bootstrap\tests\unit\prepare_attended_test_service.ps1 -Validate
```

If a later inspection prints `operator_ace_present=False`, run `-Apply`
once from an elevated PowerShell, then `-Validate` from the
non-elevated Operator console:

```powershell
powershell -NoProfile -File D:\SwingTrade\lane4-attended-bootstrap\tests\unit\prepare_attended_test_service.ps1 -Apply
```

## One attended command

Open Windows PowerShell 5.1 normally. Administrator elevation is not
required. Do not run this procedure from a Cursor agent session. Do not
set `PYTHONPATH`.

The reviewed sitting command is `sit`. It verifies the exact independently
verified commit and tree, inspects a failed campaign, migrates only when
the schema is unchanged, repairs only a committed `0004` schema whose
remaining gap is application `alembic_version` `SELECT` and/or schema
`USAGE`, then runs the two certification suites. It stops on the first
failure and never prints a success token after a nonzero exit.

Replace the hashes only with the independently verified sitting identity
printed in the Lane 4 handoff:

```powershell
powershell -NoProfile -File D:\SwingTrade\lane4-attended-bootstrap\tests\unit\attended_bootstrap_operator.ps1 sit --expected-commit EXPECTED_COMMIT --expected-tree EXPECTED_TREE
```

The command verifies the exact source commit and tree, clean worktree,
approved migration hashes, Windows identity `AlphaDrip` /
`S-1-5-21-3743536133-2908991368-2530198406-1001`, and the fixed
database target before any mutation. It then prompts only for:

- Administrative password for `swingtrade_cluster_admin`
- Migrator password for `swingtrade_migrator`
- Application-role password for `swingtrade_app` before each real suite

If the durable state is `FAILED_RECONCILIATION_REQUIRED`, the same
command first inspects the database. Recovery to `NOT_STARTED` and a
new migration occur only when the schema is unchanged and temporary
migrator privileges are absent. If revision `0004` and the expected
tables are already present, the command does not remigrate. It repairs
only a missing application `SELECT` on `alembic_version` and/or missing
application `USAGE` on schema `public`, then verifies the reviewed
grant matrix. Any other committed or partial schema stops the sitting.
Original failure evidence is preserved.

On a clean schema the command applies revisions `0001`–`0004`, grants
the application matrix, verifies a fresh connection, revokes temporary
migrator privileges, restores the dedicated service, and initializes
the test campaign. It then runs `lane4_app_role_certification` and
`lane2_lane4_combined_persistence`. The 72-hour window starts only on
the first authorized test invocation.

Expected success: `SIT_COMPLETE` and exit code `0`. A nonzero exit
prints `SIT_FAILED` and `NATIVE_EXIT_CODE`.

Optional read-only reconciliation:

```powershell
powershell -NoProfile -File D:\SwingTrade\lane4-attended-bootstrap\tests\unit\attended_bootstrap_operator.ps1 reconcile
```

This prompts for the administrative password, inspects schema and
temporary privileges, restores the dedicated service, and does not
change campaign state.

## Bounded tests

After `ATTENDED_EXECUTION_COMPLETE`, allowlisted suites need no further
approval prompts. Each real database suite prompts only for the
`swingtrade_app` password.

```powershell
powershell -NoProfile -File D:\SwingTrade\lane4-attended-bootstrap\tests\unit\attended_bootstrap_operator.ps1 run-suite --entry lane4_app_role_certification --invocation-id run-0001
powershell -NoProfile -File D:\SwingTrade\lane4-attended-bootstrap\tests\unit\attended_bootstrap_operator.ps1 run-suite --entry lane2_lane4_combined_persistence --invocation-id run-0002
powershell -NoProfile -File D:\SwingTrade\lane4-attended-bootstrap\tests\unit\attended_bootstrap_operator.ps1 status
```

Allowlisted suites:

- `lane4_app_role_certification`
- `lane2_lane4_combined_persistence`
- `paper_writer_regression`

Each suite invocation consumes one run, including failure. The launcher
refuses a new invocation after 72 hours or 50 reserved runs. There is no
campaign renewal or counter reset.

## Recovery

- `FAILED_RECONCILIATION_REQUIRED`: do not retry blindly. Launch only
  the reviewed `sit` command. Read `classification` and `next_action`.
  Do not edit or delete campaign files.
- `AUTHENTICATION_FAILED` or `ROLE_MISSING`: stop. Re-enter credentials
  only after confirming the printed role.
- `DATABASE_OFFLINE` or `DATABASE_CONNECTION_FAILED`: stop. Confirm the
  dedicated service and local target.
- `INVENTORY_QUERY_FAILED` or `PRIVILEGE_INSPECTION_FAILED`: stop.
- `MIGRATION_FAILED`: stop. Inspect schema state before any recovery.
- `TEMPORARY_PRIVILEGES_REMAIN`: stop. Temporary migrator CONNECT/CREATE
  is still present.
- `SCHEMA_ALREADY_PRESENT`: stop. Do not remigrate.
- `UNEXPECTED_OBJECTS` or `REVISION_MISMATCH`: stop and inspect.
- `SCHEMA_NOT_SELECTED`: stop. The migrator session could not select
  schema `public`. Inspect `USAGE` and `search_path`. Do not remigrate.
- `PRIVILEGE_SETUP_FAILED` or `PRIVILEGE_CLEANUP_FAILED`: do not retry.
- `SERVICE_START_FAILED` or `SERVICE_RESTORATION_FAILED`: restore
  `postgresql-swingtrade-16` to Stopped/Manual if it is still running.
  Do not touch `postgresql-x64-16`.
- `CREDENTIAL_MISSING` or `CREDENTIAL_REJECTED`: stop before mutation.
- `WINDOWS_IDENTITY_REJECTED`: stop. The required identity is `AlphaDrip`.
- `UNATTENDED_BOOTSTRAP_REJECTED`: rerun only in an attended Operator
  console.
- `PROTECTED_SERVICE_MODIFIED`: stop. Do not start, stop, or reconfigure
  `postgresql-x64-16`.
- `TEST_CAMPAIGN_EXPIRED` or `TEST_RUN_LIMIT_REJECTED`: stop.

Same-Windows-identity limitation: the Operator account can modify
campaign files. This controller is crash-safe and fail-closed against
ordinary test-runner mutation. It is not a separate tamper-resistant
security boundary.
