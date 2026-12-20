# Atomic campaign writer workstation acceptance packet

- Recorded: 2026-12-20
- Owner: LANE-4
- Status: prepared. Not authorized. Not executed.
- Existing campaign `LANE4ATTND01` is pinned to
  `27c3320a82fcdfe55a42ba1f6e564ce9283efda9` /
  `34ac2d432ed566e1f47f1f745ed9842288831153` and does not cover this
  writer.
- `docs/lane1/postgres_test_grant_boundaries.md` requires a later
  Operator decision naming the exact successor SHA/tree.
- Do not remigrate `0004`. Do not reuse a prior invocation ID.

## Target

- Host: `127.0.0.1`
- Port: `5433`
- Database: `swingtrade_receipt_dev`
- System identifier: `7707684291752896980`
- Role: `swingtrade_app`
- Revision: `0004_instruction_receipts`

## Permitted SQL

- `SELECT` and `INSERT` on `order_intents`, `domain_events`,
  `idempotency_records`, and `outbox_items`
- `UPDATE` only on `outbox_items`
- `SELECT` on `alembic_version`

## Denied SQL

- `DELETE`, `TRUNCATE`, DDL, `CREATE`, superuser
- Port `5432`
- `swingtrade_app` CONNECT to `swingtrade_receipt_test`

## Proposed nodes

These nodes currently refuse the operational cluster. A later grant must
name the exact SHA/tree and an attended adapter or equivalent bounded
entry.

- `tests/integration/test_paper_writer_campaign_postgres.py::test_eight_admissions_commit_and_ninth_is_refused`
- `tests/integration/test_paper_writer_campaign_postgres.py::test_same_day_session_change_cannot_bypass_on_postgres`
- `tests/integration/test_paper_writer_campaign_postgres.py::test_rollback_does_not_consume_capacity`
- `tests/integration/test_paper_writer_campaign_postgres.py::test_unknown_and_rejected_keep_capacity_on_postgres`
- `tests/integration/test_paper_writer_campaign_postgres.py::test_account_isolation_on_postgres`
- `tests/integration/test_paper_writer_campaign_postgres.py::test_concurrent_final_slot_has_one_winner`
- `tests/integration/test_paper_writer_campaign_postgres.py::test_multiple_contenders_cannot_exceed_campaign_limit`
- `tests/integration/test_paper_writer_campaign_postgres.py::test_concurrent_exact_replay_stays_idempotent`
- `tests/integration/test_paper_writer_campaign_postgres.py::test_application_role_cannot_delete_or_create`
- `tests/integration/test_paper_writer_campaign_postgres.py::test_unrelated_row_survives_campaign_admission`

## Sitting constraints

- Maximum attempts: 1 unless a later decision names more
- Preserve unrelated rows
- Stop and reconcile after an uncertain commit
- Restore the dedicated service to Stopped/Manual
- Evidence must be secret-free
- Success: all named nodes PASS on the exact authorized SHA/tree
- Failure: any node FAIL, identity mismatch, privilege excess, or
  service restoration failure

## Operator entry

No Operator action is requested by this packet. A later authorized
sitting should use normal Windows PowerShell 5.1, not Administrator.
The entry must pin the exact source SHA/tree, stop on the first
failure, avoid retries, and keep the parent window open.

Required later decision name, not issued here:

`OPERATOR_LANE4_ATOMIC_CAMPAIGN_WRITER_TEST_ONLY_AUTHORIZED`
