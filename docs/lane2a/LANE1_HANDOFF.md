# Lane 1 handoff — Lane 2A approved-trade lifecycle

Status: specialist packet. Not integration approval.

## Implementation scope

Lane 2A adds `src/swingtrade/lane2a/` and offline tests. It reuses the
certified Lane 2 entry lifecycle for currently authorized unprotected
AAPL BUY 1 LIMIT DAY instructions. Protective, multi-target, and timed
exits are implemented as fail-closed engineering support.

This branch does not change Lane 3A, Lane 4A, Lane 1, or the installed
Lane 2 runtime. PR #185 is not merged or imported.

## Economic authorization still required

Current grant remains PAPER AAPL BUY 1 LIMIT DAY, max notional 500.
Required later Operator decisions before operational use:

- Protective stop authorization
- Take-profit / bracket / OCO authorization
- Close-exit / SELL authorization for protection and timed liquidation
- Multi-target authorization
- Any quantity, instrument, or MARKET expansion

## Runtime dependencies

- Lane 4A durable approval, admission, outbox, ack, and exit-intent storage
- Existing operational release, writer, and campaign gates
- No scheduled task is installed by this branch

## Integration sequencing

1. Independent exact-tree verification of this Lane 2A candidate
2. Lane 1 review against PR #185 and Lane 4A contracts
3. Do not integrate before Lane 4A durability exists for production use
4. Economic grants remain a separate Operator decision
