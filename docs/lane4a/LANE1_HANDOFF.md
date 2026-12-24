# Lane 1 handoff — Lane 4A trade-completion durability

This packet is specialist evidence. It is not integration approval.

## Schema and contract

- Contract: `docs/lane4a/CONTRACT.md` (`lane4a.trade_completion.1`)
- Additive SQL: `src/swingtrade/lane4a/schema.sql`
- Canonical Alembic chain is unchanged (`0001`–`0004`)
- Guarded entry point `migrations/env.py` is unchanged

## Operational deployment prerequisites

1. Independent exact-tree verification of the Lane 4A candidate.
2. Lane 1 reconciliation of the additive schema against the guarded Alembic
   allowlist. Do not run `alembic upgrade head` against operational
   PostgreSQL from this branch.
3. A later Operator grant before any operational migration.
4. Application-role grants on the new tables, without DELETE.
5. Do not treat disposable PostgreSQL PASS as operational acceptance.
6. `ORDER_DURABILITY_UNAVAILABLE` remains the production stop until Lane 2A
   consumes a certified handoff under a later grant.

## Protected-path implications

- `migrations/versions/` unchanged
- `migrations/env.py` unchanged
- `src/swingtrade/execution_ledger_paper.py` reused, not rewritten
- Lane 3A and Lane 2 source unchanged
- `docs/WORKSTREAM_*.md` left for Lane 1

## Recommended integration sequencing

1. Integrate Lane 3A PR #185 only after its own independent verification and
   Operator decision. Lane 4A does not merge it.
2. Integrate Lane 4A persistence after independent verification.
3. Lane 2A consumes `tests/fixtures/lane4a/contract_v1.json` without importing
   PR #185.
4. Operational schema application is a separate attended grant.
