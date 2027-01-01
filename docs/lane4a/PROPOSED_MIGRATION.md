# Proposed guarded migration for Lane 1 review

Status: proposal only. Not an accepted Alembic revision. Not operational
authority.

This proposal is the v6 protected-lifecycle schema, reused by
`lane4a.trade_completion.8`. A stale v2, v3, v4, v5, v6, or v7 0005 review
artifact is not the final Lane 4A migration proposal. Identity binding
stores the broker `client_order_id` in the existing handoff column. No new
column is required. Historical `client_<24 hex>` and v7 `lane2` plus 32-hex
rows are not rewritten.

## Why a proposal is required

`migrations/env.py` currently allows only `0001`–`0003`, or an explicit
`0004_instruction_receipts` path. Adding `0005` to `migrations/versions/`
without a Lane 1 allowlist change would make the guarded entry point refuse
the chain. Lane 4A therefore did not modify `migrations/env.py` or
`migrations/versions/`.

## Exact proposed change

1. Keep revisions `0001`–`0004` unchanged.
2. After Lane 1 acceptance, add
   `migrations/versions/0005_trade_completion_approval.py` whose `upgrade()`
   applies `src/swingtrade/lane4a/schema.sql` and whose `downgrade()` is
   refused unless a later Operator grant authorizes destructive rollback.
3. Extend the guarded allowlist so an explicit 0005 path is recognized the
   same way 0004 is recognized today. Do not make `alembic upgrade head`
   silently include 0005.
4. Keep application-role grants at `SELECT`, `INSERT`, and `UPDATE`. Do not
   grant `DELETE`, `TRUNCATE`, or DDL.

The review stub is `docs/lane4a/proposed/0005_trade_completion_approval.py`.
Its `upgrade()` raises `PROPOSED_REVISION_NOT_AUTHORIZED`.

## v6 schema contents

Additive Lane 4A tables include the v5 set plus:

- `lane4a_protected_lifecycles`
- `lane4a_protection_events`
- `lane4a_closing_economics`
- `lane4a_fill_economics`
- `lane4a_broker_position_observations`

Additive columns include receipt digest, max notional, authorization
reference, broker idempotency identity, last broker outcome, and optional
fill price/value.

Additive columns include `execution_frozen`, fill `account_binding` and
`reservation_id`, reservation broker-order binding, and arbitration
`payload_digest`. Disposable verification applies this schema to a populated
revision-0004 database.

## Deployment prerequisites

- Independent exact-tree verification of the Lane 4A successor
- Lane 1 acceptance of the guarded-chain change
- Operator grant for the operational target
- Backup of the revision-0004 database
- Application-role certification after grants
- Post-migration reconciliation of receipt, intent, event, outbox, and
  idempotency rows

## Disposable evidence versus operational acceptance

Disposable PostgreSQL on `127.0.0.1:55434` can show clean install, populated
0004 upgrade, repeated application, partial-schema rejection, injected
rollback, and least-privilege grants. That evidence is not operational
acceptance.

## Uncertain migration recovery

If an operational apply is later authorized and the result is unknown:

1. Do not retry blindly.
2. Read `alembic_version` and `schema_inventory`.
3. If canonical 0004 rows exist and Lane 4A tables are absent, the apply did
   not commit.
4. If some but not all Lane 4A tables exist, stop and escalate
   `PARTIAL_SCHEMA_REJECTED`.
5. If all Lane 4A tables exist and canonical rows match the backup inventory,
   record reconciliation evidence. Do not open the durability gate from that
   fact alone.
