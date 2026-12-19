# Approach B one-time development bootstrap design

- Recorded: 2026-12-19
- Lane: LANE-4
- Status: implementation-ready design. Not accepted policy. Not execution authority.
- Approach A remains the standing signed JSON bootstrap and is unchanged.

This design is a separately governed, attended, one-time bootstrap of
the isolated development database. It does not certify Stage E. It does
not set `DATABASE_EXECUTION_EFFECTIVE=True`. It does not change
`execution_attestation_problem()`.

## Fixed target

- Host `127.0.0.1`
- Port `5433`
- Database `swingtrade_receipt_dev`
- System identifier `7707684291752896980`
- Migration executor `swingtrade_migrator`
- Administrative actor `swingtrade_cluster_admin`
- Revision ceiling `0004_instruction_receipts`
- One attempt. No automatic retry.

Refuse port `5432`, `swingtrade_receipt_test`, incorrect roles, other
cluster identifiers, superuser migration execution, direct revision
stamping, and unapproved SQL.

## Why Approach A cannot execute under current conditions

Current source still has:

- `TRUST_ANCHOR_MODULUS = None`
- `STAGE_E_CERTIFIED = False`
- `DATABASE_EXECUTION_EFFECTIVE = False`
- `CAMPAIGN_STATE_PATH = ""`
- unsigned manifests stop at `TRUST_ANCHOR_ABSENT`
- a valid synthetic signature still stops at `SECURITY_PREREQUISITE_BLOCKED`
- environment overrides of those constants return `POLICY_OVERRIDE_REJECTED`

The deadlock is the authorization coupling between Stage E and the
migration entry. Approach B removes that coupling only for this one
named development bootstrap. It does not promote Stage E.

## 1. Authorization verifier and trust root

The verifier is repository code that accepts only a pinned RSA public
modulus of at least 3072 bits and exponent 65537. The signed document
cannot supply the verification key.

Reuse the existing PostgreSQL verification pattern in
`migrations_dev.plan`: canonical JSON, PKCS#1 v1.5 SHA-256, fingerprint
of modulus bytes plus exponent. Do not reuse the Alpaca campaign
verifier as the PostgreSQL trust root.

Approach B uses a distinct domain string:

`SWINGTRADE_PG_DEV_SCHEMA_ONE_TIME_BOOTSTRAP_V1`

Approach A keeps domain `SWINGTRADE_PG_DEV_SCHEMA_BOOTSTRAP_V1`.

## 2. Public-key pin

After Operator provisioning, a later security-sensitive source commit
pins only the public modulus and fingerprint. The pin is source, not an
environment variable, not a caller argument, and not a field inside the
authorization document.

Until that pin exists, Approach B verification returns
`TRUST_ANCHOR_ABSENT`.

## 3. Private-key custody

The accepted custody policy is
`OPERATOR_LANE4_PG_SIGNING_KEY_CUSTODY_AUTHORIZED` in
`docs/lane4/signing_key_custody_instruction.md`.

No production PostgreSQL key is provisioned. The agent must not
generate, read, export, decrypt, copy, or sign with the private key.

The Alpaca `PRODUCTION_PUBLIC_MODULUS`, fingerprint
`82f1929fc0a1d785aadb95b56b0b65698141e82dbd537b10b4d413f909e81a88`,
is a different purpose and is not a PostgreSQL trust anchor.

## 4. Exact source binding

The signed payload binds `git_commit` and `git_tree` of the
independently verified Approach B implementation commit. The running
checkout must match that identity. A dirty tree, a different commit, or
a caller-supplied identity fails closed.

## 5. Database and system-identifier binding

The signed payload binds host, port, database, and
`system_identifier=7707684291752896980`. Before mutation, the same
connection must prove `current_user`, `current_database()`,
`inet_server_addr()`, `inet_server_port()`, and
`pg_control_system().system_identifier`.

## 6. Executor and grant-matrix binding

The signed payload binds executor `swingtrade_migrator`,
administrative actor `swingtrade_cluster_admin`, revision list
`0001` through `0004_instruction_receipts`, and exactly:

- `GRANT SELECT, INSERT ON domain_events TO swingtrade_app`
- `GRANT SELECT, INSERT ON idempotency_records TO swingtrade_app`
- `GRANT SELECT, INSERT ON order_intents TO swingtrade_app`
- `GRANT SELECT, INSERT, UPDATE ON outbox_items TO swingtrade_app`
- `GRANT SELECT, INSERT ON instruction_receipts TO swingtrade_app`

Temporary migrator `CONNECT` and schema `CREATE` are a separate
administrative authorization. They are not application grants.

## 7. Single-use durable enforcement

Campaign state lives outside the source tree. Empty path means absent
and refuses execution. The attended entry writes `STARTED` before any
database-changing call. There is no transition back to `NOT_STARTED`.
A journal that has progressed makes a rewritten `NOT_STARTED` file
invalid.

## 8. Replay rejection

A second invocation after `STARTED`, `COMMITTED_VERIFIED`,
`FAILED_RECONCILIATION_REQUIRED`, or `REFUSED` returns
`CAMPAIGN_REPLAY_REJECTED`. `SWINGTRADE_DEV_SCHEMA_ATTEMPT` other than
absent or `1` returns `RETRY_REJECTED`. A lock file refuses concurrent
execution.

## 9. Ambiguous commit reconciliation

If commit acknowledgment is lost, the campaign becomes
`FAILED_RECONCILIATION_REQUIRED`. The entry stops. It does not retry.
A later attended reconciliation uses a fresh independent connection to
read revision, tables, and grants. It does not stamp, drop, or rerun
the migration automatically.

## 10. Temporary privileges

A separate Operator administrative decision authorizes
`swingtrade_cluster_admin` to grant temporary `CONNECT` on
`swingtrade_receipt_dev` and `CREATE` on schema `public` to
`swingtrade_migrator`. After verified bootstrap, those temporary
privileges are reconciled by a later attended administrative action.
This design does not assume they currently exist.

## 11. Independent verification of schema and grants

After the one-shot attempt, a fresh connection that is not the
migration connection verifies:

- revision `0004_instruction_receipts`
- the five required tables
- the exact application grant matrix
- absence of forbidden privileges
- denial of `swingtrade_app` on `swingtrade_receipt_test`

## 12. Dedicated service restore

Only `postgresql-swingtrade-16` is started for the attended sitting
and restored to Stopped / Manual afterward.

## 13. Protected PostgreSQL

`postgresql-x64-16` remains untouched. Port `5432` remains refused.

## Non-authority inputs

None of the following independently grant authority:

- an environment variable
- a command-line flag
- typed confirmation
- a local unsigned manifest
- an agent-created file
- a caller-built in-memory permit
- a matching digest without a pinned-key signature

## Existing facility reuse

Reusable without purpose-mixing:

- PostgreSQL PKCS#1 verification helpers already in `migrations_dev.plan`
- campaign-state, journal, identity, grant-matrix, and revision-hash checks
- accepted custody policy

Not reusable:

- Alpaca signing key or modulus
- Stage E certification
- `DATABASE_EXECUTION_EFFECTIVE`
- unsigned `BOUND` manifests
- R2 `swingtrade_test_runner` certification

## Minimum Operator-controlled signing setup

Because no PostgreSQL production key exists, the Operator must provision
one RSA-3072 key under the accepted custody instruction, in a terminal
that is not an agent session, and later approve the public fingerprint
before any source pin. Policy approval alone does not create that key.

## Implementation paths after Decisions 1 and 2

Protected until those decisions are recorded effective:

- `alembic.dev.ini`
- `migrations_dev/__init__.py`
- `migrations_dev/env.py`
- `migrations_dev/plan.py`
- `tests/unit/test_dev_schema_entry.py`

Approach B must add a separate attended entry. It must not weaken
Approach A, `migrations/env.py`, or revisions `0001` through `0004`.
