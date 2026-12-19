# Approach B Operator execution handoff

- Recorded: 2026-12-19
- Status: prepared. No stage below is authorized by this file.

Each stage has its own authorization boundary. Completing one stage
does not open the next.

## Fixed target

- `127.0.0.1:5433/swingtrade_receipt_dev`
- System identifier `7707684291752896980`
- Executor `swingtrade_migrator`
- Administrative actor `swingtrade_cluster_admin`
- Application role `swingtrade_app`
- Revision ceiling `0004_instruction_receipts`

Application grants after a later authorized sitting:

- `domain_events`: SELECT, INSERT
- `idempotency_records`: SELECT, INSERT
- `order_intents`: SELECT, INSERT
- `outbox_items`: SELECT, INSERT, UPDATE
- `instruction_receipts`: SELECT, INSERT

`swingtrade_app` CONNECT on `swingtrade_receipt_test` stays denied.
Protected service `postgresql-x64-16` stays Running/Automatic.

## Stages

### A. Operator-local production key provisioning

Authorization: `OPERATOR_LANE4_PG_SIGNING_KEY_PROVISIONING_AUTHORIZED`

Requires a separate Operator Windows principal. Current shared
`AlphaDrip` identity fails closed. Follow
`docs/lane4/approach_b_signing_key_operator_procedure.md`.

### B. Operator review of public modulus and fingerprint

Review only the public packet. Do not transmit the private key or
passphrase.

### C. Public-key source pin and independent verification

Follow `docs/lane4/approach_b_public_pin_procedure.md`. Pin only the
two Approach B public constants. Obtain independent exact-tree
verification of the pin commit.

### D. Temporary migrator privileges

Separate administrative authorization for temporary
`swingtrade_migrator` CONNECT and schema CREATE. This is not Decision 3.

### E. Exact signed one-time bootstrap authorization

Decision text: `OPERATOR_LANE4_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_AUTHORIZED`

Sign only the pin commit, tree, and runtime hashes. Do not sign an
unpinned implementation commit. Use
`docs/lane4/approach_b_decision3_execution_procedure.md`.

Campaign and evidence paths, after a later initialization
authorization:

- `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\approach-b\campaign-state.txt`
- `D:\SwingTrade\stage-f-session\dev-schema-bootstrap\approach-b\evidence.jsonl`

Their existence is not execution authority.

### F. Attended bootstrap execution

Attended entry: `tests/unit/dev_schema_one_time_windows.py`

The path remains closed without the verified pin and a valid signed
authorization. Ambiguous commit returns
`FAILED_RECONCILIATION_REQUIRED`. No automatic retry.

### G. Independent schema and grant verification

Verify revision `0004_instruction_receipts`, the five tables, the grant
matrix, denied test-database CONNECT, and unrelated-row preservation.

### H. Two-lifecycle application-role certification

Authorization: `OPERATOR_LANE4_APP_SYNTHETIC_WRITE_AUTHORIZED`

Use the PR #157 writer. No broker submission.

## Not authorized now

No production key generation in Cursor. No PostgreSQL connection,
migration, grant, or synthetic write. No Decision 3 signature against
the current unpinned commit.
