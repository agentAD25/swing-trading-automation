# Lane 1 handoff — Lane 4A v6 protected lifecycle schema

This packet is specialist evidence. It is not integration approval.

## Identities

- Canonical main at this assignment: `6120472969dde17c161b148927d5038d29c9a6f2` /
  `1c87390c89827d9e58fe6f889901942a8649c9ce`
- Assignment canonical ancestor: `fd568a2bd1b05aaa00cd7bece67442c2326747c0` /
  `200e1e78ee2522234e21b93e41b6d3809d0b2c87`
- Preserved Lane 4A predecessor: `d047a300a5b57b27b9e8938143351689a4d3ddb8` /
  `06c5d3589273dd74dc02645e480759ad34552528`
- Lane 2A assignment identity: `d580dd71d0081977b1c9f0082d843ac1ba60ec45` /
  `49d4dcc06ab5b8e97db2d01a29f0e70e3f34ef08`
- Branch: `cursor/db-lane4a-trade-completion-durability`
- Existing draft PR: `#189`
- Successor SHA/tree: attested after this commit
- Lane 3A PR #185 remains unmerged

## Contract

- `lane4a.trade_completion.6`
- Consumer interface: `docs/lane4a/CONSUMER.md`
- Guarded Alembic chain unchanged (`0001`–`0004`)
- Proposed 0005 remains review-only

## Changes relative to `d047a30`

- Isolated protected developmental admission
- Existing-admission-only retrieval
- Durable protected lifecycle reconstruction
- Separate receipt digest, max notional, authorization reference, and
  idempotency identity
- Distinct EXPIRED, REJECTED, and CANCELLED observations
- Optional observed fill prices and realized PAPER P&L
- Closing-capacity inspection without changing 3/8 counters

## Remaining integration decisions

1. Independent exact-tree verification of the successor
2. Reconcile this branch with current canonical main `6120472`
3. Guarded-allowlist change if 0005 is accepted
4. Operator grant before operational migration
5. Lane 2A adapter wiring to contract v6 after Lane 4A integration
6. `OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A` remains unissued

## Recommended sequence

1. Integrate Lane 3A PR #185 only after its own verification and Operator
   decision
2. Integrate this Lane 4A successor after independent verification
3. Lane 2A replaces `SyntheticDurabilityPort` with
   `swingtrade.lane4a.consumer` v6 for isolated protected lifecycle tests
4. Operational schema application remains a separate attended grant
