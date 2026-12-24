# Lane 4A trade-completion durability contract

- Contract version: `lane4a.trade_completion.2`
- Previous version: `lane4a.trade_completion.1` remains as historical fixture
  `tests/fixtures/lane4a/contract_v1.json`
- Upstream schema consulted: `lane3a.completion.1` from unmerged PR #185
  `c214937ca5225047dc1733cf5b2dd95bd4834023` /
  `468281e60b023d669cdd7c9c18133c9392a32dfb`
- Canonical baseline: `f081791705498fff14bf064e9ef2357307f83ad4` /
  `017fc4cd055a7b53346f41f92aa599fe75b07010`
- Status: branch-local. Not integrated. Not operational migration authority.
- `authorizes_submission` remains false.
- Trust boundary: `LANE4A_CALLER_BINDINGS_NOT_OPERATIONAL_GRANT`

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

A caller-constructed `OperationalGrant` dataclass is a binding record. It is
not proof of an effective operational grant. Operational verification remains
Lane 2A / Lane 1. Missing bindings fail closed. `authorizes_submission` stays
false.

## Economics

Lane 3A `lane3a.completion.1` fields may be stored, including stop, targets,
and time rules. Missing values stay missing. They are not defaulted.

Current campaign envelope for executable admission remains AAPL BUY 1 LIMIT
DAY on `paper-api.alpaca.markets` with no required stop, target, expiration,
or conditional exit. If required protection is present, the instruction is
persisted for audit and eligibility is `PROTECTION_UNSUPPORTED`. It is not
admitted as an unprotected entry.

Intended protection is not broker-accepted protection.

## Handoff

The canonical writer creates the executable `outbox_items` row in the same
admission transaction. Lane 2A claims `lane4a_execution_handoffs` with:

- exact handoff identity
- exact lease owner
- exact claim generation
- lease duration from 1 to 300 seconds
- unexpired lease for execution mutations

Legal execution claim states are `ADMITTED` and unsubmitted `CLAIMED`.
`UNKNOWN`, `SUBMISSION_NOTED`, acknowledged, filled, and terminal states are
reconciliation-only. Expired leases do not authorize another submission.

`consume_handoff` derives the approval request from the persisted receipt.
A caller-supplied request identity, if present, must match that binding.

`note_submission` is the durable submission marker. Claim or consume is not
broker acknowledgment. After the marker, recovery is reconciliation-only.

## Retired v1 behavior

Consumers must not rely on:

- reclaiming `UNKNOWN` or `SUBMISSION_NOTED` as a fresh executable claim
- `consume_handoff(..., approval_request_id=...)` without receipt binding
- lease checks that ignore generation or expiration
- treating protected instructions as `ELIGIBLE`

## Fixtures

- Historical: `tests/fixtures/lane4a/contract_v1.json`
- Current: `tests/fixtures/lane4a/contract_v2.json`
