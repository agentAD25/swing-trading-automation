# Attended development bootstrap and bounded testing procedure

- Recorded: 2026-12-19
- Status: source prepared. Not execution authority.
- Policy: `OPERATOR_LANE4_ATTENDED_BOOTSTRAP_AND_BOUNDED_TEST_POLICY_ACCEPTED`

This path is separate from signed Approach A and Approach B. Those
implementations stay unchanged. This path does not provide cryptographic
or principal-level proof of human identity. The Operator and Cursor share
one Windows identity. Attendance is an interactive checkpoint, not a
simulated agent confirmation.

Publication of this source does not authorize a PostgreSQL connection,
migration, grant, revoke, synthetic write, or broker submission.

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
Dedicated service `postgresql-swingtrade-16` is restored to Stopped/Manual.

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

```powershell
powershell -NoProfile -File tests\unit\attended_bootstrap_operator.ps1 preflight
powershell -NoProfile -File tests\unit\attended_bootstrap_operator.ps1 initialize-state
powershell -NoProfile -File tests\unit\attended_bootstrap_operator.ps1 bootstrap
powershell -NoProfile -File tests\unit\attended_bootstrap_operator.ps1 activate-tests
powershell -NoProfile -File tests\unit\attended_bootstrap_operator.ps1 run-suite --entry paper_writer_regression --invocation-id run-0001
```

The bootstrap command displays the fixed target and source identity,
requires typed decisions and the attendance confirmation, prompts for
the administrative and migrator passwords without echoing or storing
them, starts only `postgresql-swingtrade-16`, grants temporary migrator
CONNECT/CREATE, migrates once, verifies on a fresh connection, revokes
the temporary privileges, and restores the dedicated service to
Stopped/Manual. A failed command returns a nonzero exit code.

Allowlisted suites:

- `lane4_app_role_certification`
- `lane2_lane4_combined_persistence`
- `paper_writer_regression`

Each suite invocation consumes one run, including failure, interruption,
or a crash after reservation. The launcher refuses a new invocation after
72 hours or 50 reserved runs.

## Recovery

- `FAILED_RECONCILIATION_REQUIRED`: do not retry automatically. Inspect
  the dedicated database and campaign state.
- `CAMPAIGN_STATE_REJECTED`: stop. Do not recreate or reset the counter.
- `TEST_CAMPAIGN_EXPIRED` or `TEST_RUN_LIMIT_REJECTED`: stop. There is no
  renewal.
- `UNATTENDED_BOOTSTRAP_REJECTED`: rerun only in an attended Operator
  console.

Same-Windows-identity limitation: the Operator account can modify
campaign files. This controller is crash-safe and fail-closed against
ordinary test-runner mutation. It is not a separate tamper-resistant
security boundary.
