# Attended `PRIVILEGE_ABSENT` offline rehearsal

- Recorded: 2026-12-20
- Status: disposable PostgreSQL evidence. Not workstation certification.
- This note is not a recovery transition, migration, grant, or sitting
  authorization.

## Demonstrated defect

The third attended sitting on `c7fe547` /
`be8e9a759e76a9deda4da227d9064706322ec3d7` returned
`PRIVILEGE_ABSENT`. The producer is
`migrations_dev.plan.observed_application_grant_problem()`, consumed by
`post_migration_problem()` after commit on a fresh migrator connection.

Required application privileges that `GRANT_SQL` omitted:

- `SELECT` on `alembic_version` for `swingtrade_app`

A second hardened-fixture defect blocked certification even after that
grant: `swingtrade_app` had no `USAGE` on schema `public`.

Temporary migrator `CONNECT`/`USAGE`/`CREATE` were not the failing
check. The disposable probe after committed administrative grants
returned `CONNECT=true`, `USAGE=true`, `CREATE=true`,
`current_schema()=public`.

A later independent review of `1a08f3a` /
`dcb7e7ad383b6cda847da82e254dab2d70cfd9e3` showed that
`open_application_connection()` pinned `search_path` and then rolled
back, which undoes `SET search_path TO public`. The application
connection now commits that pin.

## Correction

- `GRANT_SQL` now includes
  `GRANT SELECT ON alembic_version TO swingtrade_app`
- Administrative setup now also issues
  `GRANT USAGE ON SCHEMA public TO swingtrade_app`
- Post-commit verification requires application schema `USAGE`
- Application connections pin `search_path` to `public` and commit
- A committed `0004` schema missing only those application rights is
  repaired without remigration
- The Operator entry is `sit`, which stops on the first failure

## Disposable result

Cluster: PostgreSQL 16.11 on `127.0.0.1:55433`, hardened `PUBLIC` ACL,
roles `swingtrade_cluster_admin`, `swingtrade_migrator`,
`swingtrade_app`. Production identity checks used the disposable
fixture gate. Port `5433` was not used.

- Clean production bootstrap path: `TRANSACTION_CLOSED`
- Revision: `0004_instruction_receipts`
- Application grant matrix: complete, including `alembic_version`
  `SELECT` and schema `USAGE`
- Temporary migrator privileges after cleanup: absent
- Duplicate bootstrap: `CAMPAIGN_REPLAY_REJECTED`
- Application `search_path` after open and after a later read
  rollback: `public`
- Actual `test_real_application_role_certification` body on the
  disposable schema: passed
- Actual `test_combined_persistence_real_path` body: passed
- Application-role writes, replay, durability, and prohibited
  `DELETE`/`CREATE`/`UPDATE alembic_version`: passed
- Duplicate invocation ID: `INVOCATION_REPLAY_REJECTED`
- Repair after revoked `alembic_version` `SELECT`:
  `VERSION_SELECT_ABSENT` then `SCHEMA_REPAIRED`
- Service restoration failure: `SERVICE_RESTORATION_FAILED`

This is not certification of `127.0.0.1:5433`.
