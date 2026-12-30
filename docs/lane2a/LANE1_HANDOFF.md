# Lane 1 handoff — Lane 2A approved-trade lifecycle

Status: specialist packet. Not integration approval.

## Implementation scope

Lane 2A adds `src/swingtrade/lane2a/` and offline tests. It reuses the
certified Lane 2 entry lifecycle for currently authorized unprotected
AAPL BUY 1 LIMIT DAY instructions. Protective, multi-target, and timed
exits are implemented as fail-closed engineering support. The isolated
lifecycle consumes `DurabilityPort`. The v5 adapter persists native OCO
evidence only from a nested broker observation. Isolated DRY_RUN cannot
originate genuine Alpaca native OCO.

This branch does not change Lane 3A, Lane 4A, Lane 1, PR #187, or the
installed Lane 2 runtime. PR #185 is not merged or imported. The isolated
v5 consumer requires an existing durable admission and cannot create one.

## Economic authorization still required

Current grant remains PAPER AAPL BUY 1 LIMIT DAY, max notional 500.
Required later Operator decisions before operational use:

- Protective stop authorization
- Take-profit / bracket / OCO authorization
- Close-exit / SELL authorization for protection and timed liquidation
- Multi-target authorization
- Any quantity, instrument, or MARKET expansion

## Runtime dependencies

- Independently certified Lane 4A durable approval, admission, outbox,
  fill, reservation, and position-accounting storage listed in
  `LANE4A_HANDOFF.md`. Certified published head
  `d047a300a5b57b27b9e8938143351689a4d3ddb8` /
  `06c5d3589273dd74dc02645e480759ad34552528`
  (`lane4a.trade_completion.5`) received
  `INDEPENDENT_EXACT_TREE_PASS` from verifier
  `9e881e90-d400-4190-adf3-473030a61003`.
  Assignment-time v4 `db46b61add7ce10d4ba93defef5538335cdcc925` /
  `421181c826295240199438d02c8a6ba14540b0e3` is historical.
  Lane 1 integration, guarded operational migration, and production
  runtime wiring remain outstanding.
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

Assignment-time canonical main was `e95fe0c45b6ca0c50e298322372c4c835e277d49` /
`77f005fce92215c6b4ec2c9e1a7680f3f70dff0f`. Current `origin/main` is
`1505d594f5f69aeca5740378d5a149ab40cb089d` /
`c9d179769a94fe021a553632ed3461e218a28db2`. Lane 2A remains based on
`f081791705498fff14bf064e9ef2357307f83ad4` and was not rebased. Lane 1 must
reconcile shared current-state and journal records before integration.
Lane 2A remains a consumer of the certified Lane 2 entry path. Combined
sessions that already imported Lane 3A must not use a process-global
`sys.modules` assertion as the Lane 2A isolation proof.

## Integration sequencing

1. Independent exact-tree verification of this Lane 2A candidate
2. Lane 1 review against PR #185, PR #187, and Lane 4A contracts
3. Do not integrate before Lane 4A durability exists for production use
4. Economic grants remain a separate Operator decision
5. Do not promote Proposed ADR-0020
