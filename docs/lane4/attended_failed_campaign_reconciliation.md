# Attended failed-campaign reconciliation

- Recorded: 2026-12-20
- Status: file, service, and disposable-cluster evidence. Real
  workstation PostgreSQL on `127.0.0.1:5433` remains `NOT_RUN` by this
  assignment.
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

## Recovery rule

Do not reset state or retry blindly. Do not edit or delete campaign
files.

The Operator `execute` command first inspects schema inventory and
temporary migrator CONNECT/CREATE. Recovery from
`FAILED_RECONCILIATION_REQUIRED` to `NOT_STARTED` is allowed only when
that inspection returns `DATABASE_UNCHANGED`. Original failure evidence
is preserved by append. The command stops immediately on any later
failure.
