# Lane 1 handoff — Lane 4A trade-completion durability

This packet is specialist evidence. It is not integration approval.

## Identities

- Canonical main: `f081791705498fff14bf064e9ef2357307f83ad4` /
  `017fc4cd055a7b53346f41f92aa599fe75b07010`
- Preserved certified predecessor: `df3e0ce6daa51229966f947c6c06534ae04089b2` /
  `d8822d45c20be91f24d5623c34eb0dcbec90f80b`
- Branch: `cursor/db-lane4a-trade-completion-durability`
- Successor SHA/tree: attested after this commit; this file cannot embed its
  own hash
- Lane 3A PR #185 remains unmerged:
  `c214937ca5225047dc1733cf5b2dd95bd4834023` /
  `468281e60b023d669cdd7c9c18133c9392a32dfb`

## Schema and contract

- Contract: `docs/lane4a/CONTRACT.md` (`lane4a.trade_completion.2`)
- Additive SQL: `src/swingtrade/lane4a/schema.sql`
- Canonical Alembic chain is unchanged (`0001`–`0004`)
- Guarded entry point `migrations/env.py` is unchanged
- Proposed review artifact: `docs/lane4a/PROPOSED_MIGRATION.md`

## Confirmed corrections

- UNKNOWN and SUBMISSION_NOTED cannot be reclaimed as executable claims
- Lease fencing requires owner, generation, bounded duration, and expiration
- Consume derives approval identity from the persisted receipt
- Caller grant dataclasses are not operational proof
- Required protection remains non-executable and is not downgraded

## Migration governance implications

Lane 4A prepared disposable upgrade evidence and a proposed 0005 review stub.
Guarded-chain acceptance remains a Lane 1 decision. Do not run
`alembic upgrade head` against operational PostgreSQL from this branch.

## Shared documentation reconciliation

`docs/CURRENT_STATE.md` and `docs/ENGINEERING_JOURNAL.md` record this
candidate. `docs/WORKSTREAM_*.md` remain Lane 1 owned.

## Remaining integration decisions

1. Independent exact-tree verification of the successor
2. Lane 1 guarded-allowlist change if 0005 is accepted
3. Operator grant before any operational migration
4. Lane 2A consumer update to contract v2

## Recommended integration sequence

1. Integrate Lane 3A PR #185 only after its own independent verification and
   Operator decision. Lane 4A does not merge it.
2. Integrate Lane 4A persistence after independent verification of the
   successor, not the predecessor.
3. Lane 2A consumes `tests/fixtures/lane4a/contract_v2.json`.
4. Operational schema application is a separate attended grant.
