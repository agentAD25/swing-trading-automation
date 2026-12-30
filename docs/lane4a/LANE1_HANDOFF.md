# Lane 1 handoff — Lane 4A v6 protected lifecycle schema

This packet is specialist evidence. It is not integration approval.

## Identities

- Canonical main at this assignment: `ad6dbe21e2b662d0dd8abad447e434eeb7d752d4` /
  `ef794d28922c0e1687999025f82d31b99466e616`
- Preserved Lane 4A v6 predecessor: `e40a09eb7fc4d133173ca43126865e6e8060cc4e` /
  `09399ddd0a2b8af0ad4f56de147392cea8ba9469`
- Integrated Lane 4A v5: `d047a300a5b57b27b9e8938143351689a4d3ddb8` /
  `06c5d3589273dd74dc02645e480759ad34552528`
- Certified Lane 2A inspected read-only:
  `1291924b1f35b48b803bd5bc40527ba1f3a64fd6` /
  `7dfcb44798bcec218d7ac4d87a432064ac8f9813`
- Lane 2 PR #196: `d117144cf44e9b46cc2fd7bcfa3cc497367c3cd7` /
  `d9d3c951afe83a8720d1c78af1169d4a3d075ef5`
- Branch: `cursor/db-lane4a-trade-completion-durability`
- Successor SHA/tree: attested after this commit
- Shared `docs/CURRENT_STATE.md` and `docs/ENGINEERING_JOURNAL.md` conflicts
  were isolated by keeping both unique records. Lane 1 owns later
  coordinator reconciliation.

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
2. Coordinator reconciliation of shared current-state and journal records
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
