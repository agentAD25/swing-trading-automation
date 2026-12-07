# Consolidated Lane 4 database release package

Status: proposed. This file does not amend ADR-0009 or ADR-0010, does not
change `migrations/env.py`, and does not authorize executing revision 0004.

The execution-ledger implementation on pull request 117 is the integration
candidate. Its exact commit and tree are the pull-request head after the
hardening commit that adds this package. That head is not an execution source
for revision 0004.

## 1. Source-authority exception

ADR-0009 currently says:

> Allowed revisions stay `0001_offline_foundation`, `0002_canonical_order_intents`, and `0003_durable_dry_run_observation`. Revision `0004` stays refused.

Proposed replacement of only those two sentences:

> Allowed revisions stay `0001_offline_foundation`, `0002_canonical_order_intents`, `0003_durable_dry_run_observation`, and `0004_instruction_receipts`. `0004_instruction_receipts` is allowed only as the successor of `0003_durable_dry_run_observation`. Every other identifier that starts with `0004` stays refused.

ADR-0010 currently says: "The guard stays fail-closed."

Proposed replacement of only that sentence:

> The guard stays fail-closed except that one offline source commit may allow exactly `0004_instruction_receipts` to follow `0003_durable_dry_run_observation`. Every other identifier that starts with `0004` stays refused. That source change does not authorize executing the revision.

That source commit may edit only `migrations/env.py` and
`tests/unit/test_alembic_target_guard.py`.

## 2. Source-path expansion

No additional path expansion is required. `execution_ledger.py` and its tests
are inside the ADR-0010 `execution_ledger` name. The receipt store, revision
`0004_instruction_receipts`, and the receipt tests are already in the Lane 4
package. No other lane's source is changed.

## 3. Ledger integration

Pull request 117 is ready for canonical integration after its head is
independently verified. Integration is a fast-forward or a normal merge onto
the then-current main. It does not enable revision 0004 and does not authorize
broker execution.

## 4. Guard change to author only after the exception is effective

Do not apply this section while ADR-0009 still refuses revision 0004.

In `migrations/env.py`:

- Extend `ALLOWED_REVISIONS` with exactly `0004_instruction_receipts` as the
  fourth and final entry.
- Replace the blanket `_is_0004` rejection with a refusal of every identifier
  that starts with `0004` except the exact string `0004_instruction_receipts`.
- In `_assert_revision_files`, accept the four-file chain whose last pair is
  `0004_instruction_receipts` down to `0003_durable_dry_run_observation`.
  Reject a directory that contains any other `0004` revision.
- `_normalize_destination("head")` resolves to `0004_instruction_receipts`.
- Downgrade, `base`, an empty destination, and a destination earlier than the
  current revision stay refused.
- A database version of any other `0004*` identifier still rolls back and does
  not migrate.
- Host `127.0.0.1`, port `5433`, database `swingtrade_receipt_test`, role
  `swingtrade_migrator`, system identifier `7707684291752896980`, one
  connection, the owned transaction, commit only after success, rollback on
  failure, credential redaction, the port 5432 refusal, and the bootstrap-role
  refusal stay as they are.

In `tests/unit/test_alembic_target_guard.py`, add regression coverage that:

- `0004_instruction_receipts` is accepted only from `0003_durable_dry_run_observation`.
- `0004_other`, `0004`, and `00040_instruction_receipts` are rejected before
  `create_engine` when named as the destination.
- A revision directory containing an extra `0004*` file is rejected.
- Destination `head` is the single allowed 0004 revision.
- A downgrade from that revision to `0003_durable_dry_run_observation` is rejected.
- Port 5432, a bootstrap role, a wrong system identifier, and a second
  connection still fail closed.
- The owned transaction still commits once after success and rolls back with
  no commit when identity or migration fails.

Those tests are not added in the current tree. Adding them before the
exception would either fail against the effective guard or weaken it.

## 5. Future execution authorization

Leave these blank until the guard commit exists and has an independent
exact-tree pass:

- Guard commit: `<not authored>`
- Guard tree: `<not authored>`
- Parent: the main commit that contains the integrated ledger candidate
- Cluster: `127.0.0.1:5433` / `swingtrade_receipt_test` / `swingtrade_migrator`
- System identifier: `7707684291752896980`
- Revision: `0004_instruction_receipts` only, from `0003_durable_dry_run_observation`

The Operator may then issue one attended execution decision directly in Lane 4,
using the existing name `LANE1_POSTGRES_REVISION_0004_EXECUTION_AUTHORIZED`,
and only by filling those exact values. Lane 4 does not issue that decision
here. A decision that does not name the verified commit and tree is not
usable.

Receipt restart and restricted-role tests are not covered by the standing
cluster grant or by the migration execution decision. They stay skipped unless
the same Operator decision explicitly includes
`SWINGTRADE_RECEIPT_RESTART_GRANT` for the attended restart and, separately,
names a non-migrator non-superuser role URL for
`SWINGTRADE_RECEIPT_ROLE_GRANT`. This package does not create that role and
does not change privileges.

## 6. Attended 0004 procedure

Use this only after the guard commit above is the checkout and the execution
decision names it.

A. Read `alembic_version.version_num` on a new connection. Continue only when
   it is `0003_durable_dry_run_observation`.
B. Confirm the checkout commit and tree equal the named guard source, and
   that `0004_instruction_receipts` is the only `0004*` revision file.
C. Confirm `postgresql-x64-16` is Running/Automatic and its listener is port
   5432. Do not connect to it or change it.
D. Start `postgresql-swingtrade-16` and confirm the only listener is
   `127.0.0.1:5433`.
E. Authenticate as `swingtrade_migrator` with the password held only in that
   process. Confirm the same-connection user, database, loopback address,
   port 5433, and system identifier `7707684291752896980`.
F. Run one Alembic upgrade from 0003 to `0004_instruction_receipts` through
   the guarded `env.py`. Do not stamp, do not edit the version row, and do
   not apply any other revision.
G. Open a new connection and read `alembic_version`. The committed value must
   be `0004_instruction_receipts`.
H. Confirm `instruction_receipts` exists with the model columns and that
   `domain_events`, `idempotency_records`, `outbox_items`, and `order_intents`
   still exist. Do not truncate them.
I. Run `tests/integration/test_postgres_receipt_durability.py` with the
   standing target. A skip remains NOT_RUN.
J. Run the restart test only if the decision includes the restart grant:
   phase `write`, restart only `postgresql-swingtrade-16`, phase `read`.
   Run the restricted-role test only if the decision names that role. Do not
   grant privileges in order to make the test run.
K. Stop `postgresql-swingtrade-16` and leave it Manual. Confirm port 5433 is
   closed and `postgresql-x64-16` is still Running/Automatic.
L. Report the new-connection version, the receipt test totals, and any
   failure. Clear the password from the process environment.

## 7. Continuing prohibitions

No port 5432 connection or configuration change. No new database, role, or
cluster. No privilege grant. No broker, TradeStation, Alpaca, SIM, PAPER, or
LIVE order path. No Gmail or mailbox access. No use of the historical
order-intent row except to prove it is still present. Revision 0004 is not
executed by publishing or merging this package.
