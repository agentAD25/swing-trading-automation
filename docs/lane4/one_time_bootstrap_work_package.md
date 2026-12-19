# One-time bootstrap work package

- Recorded: 2026-12-19
- Lane: LANE-4
- Status: offline preparation only. Not execution authority.
- Approach A remains unchanged.

This package reuses existing verified components instead of creating a
second migration chain, database, or ledger.

## Reused components

- Revision chain and SHA-256 pins: `migrations_dev.plan`
- Target, identity, inventory, and grant SQL: `migrations_dev.plan` and
  `migrations_dev.env`
- Campaign replay and journal rules: `campaign_status_problem`,
  `next_campaign_status`, `claim_campaign_attempt`
- Application grant matrix checks: PR #157 `privilege_problem`
- Two-lifecycle application harness: PR #157
  `tests/integration/test_paper_writer_postgres_app.py`
- Credential attempt limit 3: existing attended collectors

R2 test-runner certification and the Operator inventory are not repeated.

## Authorization payload schema

Approach B domain: `SWINGTRADE_PG_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_V1`

Required payload keys:

- `administrative_actor`
- `campaign_id`
- `database`
- `decision`
- `domain`
- `executor`
- `expires_at`
- `git_commit`
- `git_tree`
- `grants`
- `host`
- `issued_at`
- `maximum_attempts`
- `migration_sha256`
- `not_before`
- `policy`
- `port`
- `public_key_fingerprint`
- `replay_policy`
- `revision_ceiling`
- `revisions`
- `runtime_sha256`
- `system_identifier`
- `windows_identity`

The document is `{payload, signature}`. The signature is verified only
against a pinned PostgreSQL modulus. The Alpaca key is not that root.

## Deterministic identity manifest

`source_identity_manifest()` hashes the four runtime files and the four
accepted revision files. A changed migration hash is
`MIGRATION_CONTENT_MISMATCH`.

Accepted revision SHA-256 values remain:

- `0001` `9d246b4f9293095fc0ccf9e57fcde9cfa7219aa43fe1cc8b4a00fb742176f47a`
- `0002` `59d9e475e91eb3c85decff378e46e2ded166801cab72d47be57240b342aff519`
- `0003` `613cc1bac24a434632191be5dacaef22ae77d73fd43fb16099138f7d0786513e`
- `0004` `b7393dc3b914c5542482743078ec5bec7e18953f6366f06b28c0bc0a55c3220a`

## One-shot state, rollback, and reconciliation

Reuse the existing campaign machine:

- `NOT_STARTED` -> `STARTED` before mutation
- `STARTED` -> `COMMITTED_VERIFIED` only after independent confirmation
- `STARTED` -> `FAILED_RECONCILIATION_REQUIRED` on ambiguous commit
- no return to `NOT_STARTED`
- no automatic retry

Rollback of a failed uncommitted attempt is transaction rollback only.
A committed or ambiguous outcome is reconciled by a fresh read. It is
not repaired by stamp, drop, or a second upgrade.

## Privilege contract

Application matrix:

- `domain_events`: SELECT, INSERT
- `idempotency_records`: SELECT, INSERT
- `order_intents`: SELECT, INSERT
- `outbox_items`: SELECT, INSERT, UPDATE
- `instruction_receipts`: SELECT, INSERT

No UPDATE on the other ledger tables. No DELETE, TRUNCATE, CREATE,
DROP, ALTER, or ALL. `swingtrade_app` stays denied on
`swingtrade_receipt_test`. Temporary migrator CONNECT and schema CREATE
are a separate administrative authorization.

## Independent post-migration verification

A fresh connection that is not the migration connection verifies
revision `0004_instruction_receipts`, the five tables, the exact grant
matrix, test-database denial, and preservation of unrelated rows.

## Windows services

Dedicated service: `postgresql-swingtrade-16`. Before and after the
sitting it must be Stopped / Manual. Protected service
`postgresql-x64-16` stays Running / Automatic and is not modified.

## Credential collection

Secrets are collected only by attended `getpass` in an Operator
terminal. Environment variables, command-line arguments, chat, and
agent sessions are rejected. At most three attended attempts.

## Negative-security fixtures

Implemented offline in
`tests/unit/test_dev_schema_one_time_offline.py` and
`tests/unit/test_dev_schema_bootstrap_prep.py`.

## Operator execution-package layout

Later, after Decisions 1-3 and a pinned key:

1. Verify exact integrated SHA/tree and migration hashes.
2. Verify signed Approach B authorization.
3. Verify dedicated service identity.
4. Start only `postgresql-swingtrade-16`.
5. Verify target, executor, and system identifier.
6. Verify temporary migrator privileges.
7. Claim one-shot campaign state.
8. Execute revisions `0001` through `0004` and the reviewed grants.
9. Stop on ambiguous commit.
10. Independently verify schema and grants.
11. Restore `postgresql-swingtrade-16` to Stopped / Manual.
12. Leave `postgresql-x64-16` untouched.

Do not run this package in the current assignment.

## Independent verifier acceptance

A distinct verifier must recompute commit, tree, LF blobs, protected
path identity, Approach A constants, focused tests, Ruff, and mypy.
The author does not self-certify. Passing offline tests are not
PostgreSQL certification.

## Work-package phases

- PHASE A source and identity validation: offline preparation complete
- PHASE B temporary privileges: designed, not executed
- PHASE C revisions `0001` through `0004`: designed, not executed
- PHASE D application grants: designed, not executed
- PHASE E independent schema verification: designed, not executed
- PHASE F application-role certification: harness exists on PR #157,
  sitting `NOT_RUN`

Protected five-path implementation remains closed until recorded
effectiveness of Decisions 1 and 2.
