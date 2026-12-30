# ADR-0021: Attended MARKET close-only PAPER SELL

- Status: Proposed
- Date: 2026-12-30
- Sole Phase 1 decider: Human Operator
- Scope: Narrow attended AAPL PAPER close-only MARKET DAY exception
- Supersedes: None
- Superseded by: None

## Context

Canonical `1505d594` / `c9d17976` permits AAPL LIMIT DAY only. Track C
requires `LANE2_LIMIT_PRICE`. The accepted writer rejects any
`order_type` other than `limit`. The Operator superseded the earlier
LIMIT-only close request with
`OPERATOR_LANE2_ATTENDED_CLOSE_ONLY_SELL_AUTHORIZED` for one attended
AAPL PAPER MARKET SELL DAY of one share.

A MARKET close cannot satisfy a limit-price notional precondition
without fabricating a price. Standing authorization remains LIMIT DAY
for BUY and unattended paths.

## Safety impact

This proposal does not authorize LIVE, MARKET BUY, unattended MARKET,
unattended SELL, short sale, cancellation, replacement, or a dummy
limit price. Quantity remains one whole share. Close-only inventory,
duplicate suppression, UNKNOWN freeze, PAPER host equality, and
regular-session gates remain in force. A Proposed ADR is not
operational permission.

## Options considered

### Option A

Allow MARKET DAY only for the separately authorized attended Track C
close-only SELL. Bind MARKET in the attended grant and close-only
envelope. Persist MARKET with a null limit. Serialize Alpaca MARKET
without a `limit_price` field. Keep LIMIT DAY BUY and SELL unchanged.
Keep the `$500` notional gate for LIMIT orders. MARKET close uses
quantity and inventory gates instead of a fabricated price.

### Option B

Keep LIMIT-only contracts and refuse the Operator MARKET close.

## Decision

Leave blank while status is `Proposed`.

## Consequences

The accepted writer blob changes because MARKET persistence is
indispensable. LIMIT writer behavior remains. Unattended MARKET stays
denied. Independent exact-tree verification and Lane 1 integration are
required before deployment.

## Validation and rollback

Require MARKET Track C synthetic submission once, MARKET payload
without `limit_price`, mixed-history recovery, duplicate replay zero,
MARKET BUY denial, unattended MARKET denial, LIVE denial, and preserved
LIMIT tests. Rollback is the predecessor LIMIT-only source.

## Unresolved questions

Operator acceptance of this Proposed ADR is not recorded here.
Lane 4 historical `ATOMIC_WRITER_AUTHORIZED_BLOB` remains
`b84e99908dd4cc3261fe6b5a4cbe49830a5b4c48`. Rebinding that pin is a Lane 4
owner decision after this writer-contract change.

## Evidence

- Repository: `src/swingtrade/execution_ledger_paper.py` previously rejected
  any `order_type` other than `limit`. MARKET persistence requires that
  writer-contract change.
- Repository: canonical `1505d594` Track C CLI required `LANE2_LIMIT_PRICE`.
- Operator decision `OPERATOR_LANE2_ATTENDED_CLOSE_ONLY_SELL_AUTHORIZED`
  dated 2026-12-30 authorizes one attended AAPL PAPER MARKET SELL DAY.
