# Attended failed-campaign reconciliation

- Recorded: 2026-12-20
- Status: file and service evidence. Live PostgreSQL inspection by this
  assignment is `NOT_RUN`.
- This note is not a recovery transition, migration, grant, or sitting
  authorization.

## File evidence

Campaign directory:
`D:\SwingTrade\stage-f-session\dev-schema-bootstrap\attended`

Current `bootstrap-state.txt`:

```
campaign_id=LANE4ATTBOOT
status=FAILED_RECONCILIATION_REQUIRED
```

`bootstrap-evidence.jsonl` currently contains four records, preserved in
order:

1. Original sitting on `b0b843fac6aafeaee8f35ea16201c07812a2341b` /
   `f272eb1415c7f95ab3f8cd343678d9d4728be73b`:
   `outcome=ATTENDANCE_CONFIRMATION_REJECTED`
2. Operator `execute` on `4aa89294ee99ece6b8bb8e9baa5eb0d7145e7c68` /
   `5ae0d992fdc3d74f13e34b3af942b590afae4f96`:
   `inspection=DATABASE_UNCHANGED`, `outcome=RECONCILIATION_DISPLAYED`
3. Same sitting: `outcome=CAMPAIGN_RECOVERED`,
   `prior_status=FAILED_RECONCILIATION_REQUIRED`
4. Same sitting: `outcome=FAILED_RECONCILIATION_REQUIRED`,
   `outcome_class=commit_uncertainty`

`test-campaign\` is absent. The 72-hour / 50-run window has not started.

These files were read. They were not edited or deleted.

## What the 4aa8929 sitting proved

The recovery inspection succeeded far enough to record
`DATABASE_UNCHANGED`. That means the Operator administrative credential
authenticated, database identity was accepted, schema inventory
completed, and temporary migrator privileges were absent at inspection
time. Campaign state was then recovered to `NOT_STARTED`.

The later bootstrap on that same sitting returned
`FAILED_RECONCILIATION_REQUIRED` with no failure stage. The published
`4aa8929` source mapped unclassified bootstrap exceptions to that
catch-all. The exact bootstrap stage therefore remains unknown from the
durable record. Authentication failure, migrator connection failure,
migration failure, and true commit uncertainty were not distinguished.

## Service evidence

Read-only `Get-Service` observation on 2026-12-20 after that sitting:

- `postgresql-swingtrade-16`: Stopped / Manual
- `postgresql-x64-16`: Running / Automatic

## Live PostgreSQL inspection

`NOT_RUN` by this assignment. The dedicated service is stopped. This
assignment did not start `postgresql-swingtrade-16`, prompt for
credentials, or connect to `127.0.0.1:5433`. Source-code tests are not
live database proof.

## Recovery rule

Do not reset state or retry blindly. Do not edit or delete campaign
files.

The Operator `execute` command first inspects schema inventory and
temporary migrator CONNECT/CREATE. Recovery from
`FAILED_RECONCILIATION_REQUIRED` to `NOT_STARTED` is allowed only when
that inspection returns `DATABASE_UNCHANGED`. Original failure evidence
is preserved by append.

If inspection or bootstrap returns a specific classification such as
`AUTHENTICATION_FAILED`, `TEMPORARY_PRIVILEGES_REMAIN`,
`SCHEMA_ALREADY_PRESENT`, `UNEXPECTED_OBJECTS`, `REVISION_MISMATCH`, or
`MIGRATION_FAILED`, the command stops and prints `next_action`.
