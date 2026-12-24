# Lane 4A trade-completion durability contract

- Contract version: `lane4a.trade_completion.1`
- Upstream schema consulted: `lane3a.completion.1` from unmerged PR #185
  `c214937ca5225047dc1733cf5b2dd95bd4834023` /
  `468281e60b023d669cdd7c9c18133c9392a32dfb`
- Canonical baseline: `f081791705498fff14bf064e9ef2357307f83ad4` /
  `017fc4cd055a7b53346f41f92aa599fe75b07010`
- Status: branch-local. Not integrated. Not operational migration authority.
- `authorizes_submission` remains false.

Lane 4A does not import `swingtrade.lane3a`. PR #185 remains unmerged.

## Reused persistence

- `instruction_receipts` remains the source-receipt table. It is not the
  approval ledger.
- `order_intents`, `domain_events`, `idempotency_records`, and `outbox_items`
  remain the canonical writer tables.
- Atomic admission reuses `record_paper_intent(..., admission_ceiling=3,
  campaign_ceiling=8)`.
- Guarded Alembic revisions remain `0001`–`0004`. Lane 4A tables are additive
  and are not on that chain, because `migrations/env.py` refuses any revision
  set other than `0001`–`0003` or `0001`–`0004`.

## Separated state

Logical approval, email delivery, and broker execution are distinct columns
and distinct transition tables.

Admission occurs only after an accepted, unexpired, unrevoked approval and an
immutable economics revision. Email-request creation and an approval click do
not consume the daily or campaign allowance.

## Economics

Required fields follow `lane3a.completion.1`. Missing stop or target values
are rejected. They are not defaulted. Provenance labels remain
`STATSEDGE_SOURCE`, `OPERATOR_SUPPLIED`, `SYSTEM_DERIVED`, and `UNRESOLVED`.
A changed economic field after approval revokes the old authorization.

Current campaign envelope for admission remains AAPL BUY 1 LIMIT DAY on
`paper-api.alpaca.markets`. Stop and target fields may be stored as intended
protection. Intended protection is not broker-accepted protection.

## Handoff

The canonical writer creates the executable `outbox_items` row in the same
admission transaction. Lane 2A claims `lane4a_execution_handoffs` with a
lease. UNKNOWN broker outcomes are preserved and are not resubmitted.

## Fixtures

`tests/fixtures/lane4a/contract_v1.json`
