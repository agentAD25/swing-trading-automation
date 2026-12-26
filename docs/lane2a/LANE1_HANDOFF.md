# Lane 1 handoff — Lane 2A approved-trade lifecycle

Status: specialist packet. Not integration approval.

## Implementation scope

Lane 2A adds `src/swingtrade/lane2a/` and offline tests. It reuses the
certified Lane 2 entry lifecycle for currently authorized unprotected
AAPL BUY 1 LIMIT DAY instructions. Protective, multi-target, and timed
exits are implemented as fail-closed engineering support.

This branch does not change Lane 3A, Lane 4A, Lane 1, PR #187, or the
installed Lane 2 runtime. PR #185 is not merged or imported.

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
- Lane 4A fill-event, reservation, and position-accounting fields listed in
  `LANE4A_HANDOFF.md`
- Existing operational release, writer, and campaign gates
- Production CLI/runtime wiring. Current classification:
  `PRODUCTION_ENTRYPOINT_NOT_WIRED`
- No scheduled task is installed by this branch

## PR #187 compatibility

Lane 2A does not modify:

- `src/swingtrade/alpaca_paper_historical_recovery.py`
- `src/swingtrade/alpaca_paper_production_runtime.py`
- mixed DRY_RUN/PAPER history classification
- cross-day reconciliation
- unattended StatsEdge dispatch
- durable campaign admission
- production release authorization

PR #187 is now canonical main `7f27241e181f0ccbbd8941330faa7c3a24d6dbd2` /
`35598d2f9c89116e441311f7db7a1082244a7616`. Lane 2A remains based on
`f081791705498fff14bf064e9ef2357307f83ad4` and was not rebased. Lane 1 must
reconcile shared current-state and journal records before integration.
Lane 2A remains a consumer of the certified Lane 2 entry path.

## Integration sequencing

1. Independent exact-tree verification of this Lane 2A candidate
2. Lane 1 review against PR #185, PR #187, and Lane 4A contracts
3. Do not integrate before Lane 4A durability exists for production use
4. Economic grants remain a separate Operator decision
5. Do not promote Proposed ADR-0020
