# Attended failed-campaign reconciliation

- Recorded: 2026-12-20
- Status: file, service, Windows event-log, and disposable-cluster
  evidence. Real workstation PostgreSQL catalog inspection after the
  `ff8fbc0` sitting remains Operator-required. This assignment did not
  start `postgresql-swingtrade-16`.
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

`bootstrap-evidence.jsonl` records, preserved in order, include:

1. Original sitting on `b0b843f` / `f272eb14`:
   `ATTENDANCE_CONFIRMATION_REJECTED`
2. `4aa8929` sitting: `DATABASE_UNCHANGED`, `CAMPAIGN_RECOVERED`, then
   `FAILED_RECONCILIATION_REQUIRED`
3. `272a200` sitting: `DATABASE_UNCHANGED`, `CAMPAIGN_RECOVERED`, then
   `MIGRATION_FAILED` with `postgresql_authentication=true`,
   `temporary_privileges_remain=false`, and `service_restoration=true`
4. `ff8fbc0` sitting: `DATABASE_UNCHANGED`, `CAMPAIGN_RECOVERED`, then
   `UNEXPECTED_OBJECTS` at `alembic_upgrade` with `sqlstate=3F000` and
   `exception_type=InvalidSchemaName`. Application-role and combined
   suites did not run.

`test-campaign\` is absent. The 72-hour / 50-run window has not started.

These files were read. They were not edited or deleted.

## Confirmed root cause

SQLAlchemy 2.1.8 autobegin is confirmed. After an identity `SELECT`,
`connection.begin()` raises `InvalidRequestError`. The `272a200`
production path verified migrator identity before `_migrate()` called
`begin_owned()`, then classified that exception as `MIGRATION_FAILED`.

Hypothesis B is not confirmed as the `272a200` cause. The grant helper
already called `commit()`. The sitting recorded
`temporary_privileges_remain=false` after cleanup. A disposable cluster
later showed committed `GRANT CONNECT` and `GRANT CREATE` visible to a
fresh migrator connection.

## Disposable PostgreSQL reproduction

A throwaway cluster on `127.0.0.1:55433` was created, exercised, stopped,
and deleted. It did not use port `5432` or `5433`, and it did not start
or stop `postgresql-swingtrade-16` or `postgresql-x64-16`.

Observed on that cluster:

- identity `SELECT` then `begin()`: `InvalidRequestError`
- committed temporary migrator `CONNECT`/`CREATE`: visible to a fresh
  migrator connection
- Alembic revisions through `0004_instruction_receipts`: present
- canonical tables: present
- application grants: `SELECT`/`INSERT`, plus `UPDATE` on `outbox_items`
- application `DELETE`: absent
- after revoke: migrator `CONNECT` and `CREATE` absent

This disposable result is not certification of the real workstation
database.

## Service evidence

- `postgresql-swingtrade-16`: Stopped / Manual
- `postgresql-x64-16`: Running / Automatic

## SQLSTATE 3F000 evidence

Windows Application log, provider `PostgreSQL`, 2026-12-20 12:29:42 EST:

```
ERROR:  no schema has been selected to create in at character 15
STATEMENT: CREATE TABLE alembic_version (...)
```

That is the first Alembic DDL. The statement failed. The dedicated
service then shut down and aborted remaining transactions.

The `ff8fbc0` runner granted temporary `CONNECT` and `CREATE` on
`public`, and the privilege probe required only those two rights.
Workstation Stage E evidence recorded that `PUBLIC` schema privileges
were none. A disposable cluster reproduced the same error when
`PUBLIC` usage was revoked and the migrator received `CREATE` without
`USAGE`: `current_schema()` was null, `USAGE` was false, `CREATE` was
true, and Alembic failed with SQLSTATE `3F000`. Granting `USAGE` and
`CREATE` made `current_schema()` `public` and Alembic succeed.

`3F000` was previously classified as `UNEXPECTED_OBJECTS`. That mapping
was inaccurate. Missing schema selection is now `SCHEMA_NOT_SELECTED`.

`identity_verified=unknown` and `inventory_completed=unknown` on the
failure record were diagnostic defaults. The recovery inspection before
that attempt had already recorded both fields as `true`. The Alembic
failure path did not carry those completed checks forward.

This disposable and log evidence does not replace a current catalog
inspection of `127.0.0.1:5433`.

## Third sitting `PRIVILEGE_ABSENT`

The `c7fe547` sitting recovered after `DATABASE_UNCHANGED`, then failed
with `classification=PRIVILEGE_ABSENT` at `failure_stage=bootstrap`.
PostgreSQL authentication succeeded. Temporary migrator privileges were
absent after cleanup. Windows Application log for that sitting recorded
no PostgreSQL `ERROR`. The 12:56:45 EST session wrote 63 buffers and
290 kB of WAL, unlike the preceding read-only inspections.

`PRIVILEGE_ABSENT` is produced by
`observed_application_grant_problem()` during post-commit verification.
It is not `TEMPORARY_PRIVILEGE_ABSENT`. A hardened disposable cluster
reproduced the same classification on `c7fe547`: Alembic reached
`0004_instruction_receipts`, ledger grants were present, and
`swingtrade_app` lacked `SELECT` on `alembic_version` because
`GRANT_SQL` never issued that grant. The same fixture also showed
`swingtrade_app` lacked `USAGE` on schema `public` after
`REVOKE ALL ON SCHEMA public FROM PUBLIC`, so `current_schema()` was
null and unqualified table access failed.

The real `127.0.0.1:5433` catalog after the third sitting remains
uninspected by this agent. Windows Application log evidence is not a
catalog inspection.

## Recovery rule

Do not reset state or retry blindly. Do not edit or delete campaign
files.

The Operator `sit` command first inspects schema inventory, temporary
migrator CONNECT/USAGE/CREATE, and the committed application grant
matrix. Recovery from `FAILED_RECONCILIATION_REQUIRED` to `NOT_STARTED`
and a new migration occur only when that inspection returns
`DATABASE_UNCHANGED`. If revision `0004` is already present, `sit`
repairs only `VERSION_SELECT_ABSENT`, `APP_USAGE_ABSENT`, or a complete
grant matrix, and does not remigrate. Any other inspection result stops
the sitting. Original failure evidence is preserved by append.
