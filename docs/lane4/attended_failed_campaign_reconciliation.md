# Attended failed-campaign reconciliation

- Recorded: 2026-12-20
- Status: file and service evidence only. Live PostgreSQL inspection is `NOT_RUN`.
- This note is not a recovery transition, migration, grant, or sitting authorization.

## File evidence

Campaign directory:
`D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended`

`bootstrap-state.txt`:

```
campaign_id=LANE4ATTBOOT
status=FAILED_RECONCILIATION_REQUIRED
```

`bootstrap-evidence.jsonl` contains one original failure record:

- `git_commit=b0b843fac6aafeaee8f35ea16201c07812a2341b`
- `git_tree=f272eb1415c7f95ab3f8cd343678d9d4728be73b`
- `outcome=ATTENDANCE_CONFIRMATION_REJECTED`
- `outcome_class=refusal`
- `windows_identity=AlphaDrip`
- `reduced_assurance=SHARED_WINDOWS_IDENTITY_NO_CRYPTOGRAPHIC_HUMAN_PROOF`

`test-campaign\` is absent. The 72-hour / 50-run window has not started.

These files were read. They were not edited or deleted.

## Service evidence

Read-only `Get-Service` observation on 2026-12-20:

- `postgresql-swingtrade-16`: Stopped / Manual
- `postgresql-x64-16`: Running / Automatic

The dedicated service is currently restored. That observation does not
prove the earlier sitting left the database unchanged.

## Live PostgreSQL inspection

`NOT_RUN`. The dedicated service is stopped. This assignment did not
start `postgresql-swingtrade-16`, prompt for credentials, or connect to
`127.0.0.1:5433`.

The original sitting may have started the dedicated service and granted
or revoked temporary migrator privileges before rejecting the typed
attendance confirmation. Live schema and privilege proof therefore
requires the Operator-launched `execute` or `reconcile` command.

## Recovery rule

Do not reset state or retry blindly. Do not edit or delete campaign
files.

The Operator `execute` command first inspects schema inventory and
temporary migrator CONNECT/CREATE. Recovery from
`FAILED_RECONCILIATION_REQUIRED` to `NOT_STARTED` is allowed only when
that inspection returns `DATABASE_UNCHANGED`. Original
`ATTENDANCE_CONFIRMATION_REJECTED` evidence is preserved by append.

If inspection returns `TEMPORARY_PRIVILEGES_REMAIN`,
`SCHEMA_ALREADY_PRESENT`, `UNEXPECTED_OBJECTS`, `REVISION_MISMATCH`, or
another refusal, the command stops and leaves the failed state in place.
