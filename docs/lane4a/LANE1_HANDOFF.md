# Lane 1 handoff — Lane 4A v5 accounting schema

This packet is specialist evidence. It is not integration approval.

## Identities

- Canonical main at this assignment: `e95fe0c45b6ca0c50e298322372c4c835e277d49` /
  `77f005fce92215c6b4ec2c9e1a7680f3f70dff0f`
- Preserved Lane 4A predecessor: `db46b61add7ce10d4ba93defef5538335cdcc925` /
  `421181c826295240199438d02c8a6ba14540b0e3`
- Lane 2A certified consumer: PR #188
  `765a347452a8cad6004fb8aff66ddf966f3c4922` /
  `65f3b4f3a7312ff302dbc4f70baee29bfd4d597f`
- Branch: `cursor/db-lane4a-trade-completion-durability`
- Existing draft PR: `#189`
- Successor SHA/tree: attested after this commit
- Lane 3A PR #185 remains unmerged

## Contract

- `lane4a.trade_completion.5`
- Consumer interface: `docs/lane4a/CONSUMER.md`
- Guarded Alembic chain unchanged (`0001`–`0004`)
- Proposed 0005 remains review-only

## Changes relative to `db46b61`

- Deny unverified coverage-group over-reservation
- Require persisted native OCO evidence before coverage de-duplication
- Freeze reservation-quantity overfill while preserving the observed fill
- Preserve delayed fills after terminal reservation release
- Add `lane4a_native_oco_evidence`

## Final proposed 0005 schema

The review stub `docs/lane4a/proposed/0005_trade_completion_approval.py`
applies `src/swingtrade/lane4a/schema.sql` only after later authorization.
That schema now includes:

- `lane4a_broker_order_accounting`
- `lane4a_exit_observations`
- `lane4a_native_oco_evidence`
- `lane4a_accounting_discrepancies`

Do not integrate a stale v2, v3, or v4 proposed 0005 artifact as the final
accounting schema.

## Remaining integration decisions

1. Independent exact-tree verification of the successor
2. Reconcile this branch with current canonical main `e95fe0c`
3. Guarded-allowlist change if 0005 is accepted
4. Operator grant before operational migration
5. Lane 2A adapter wiring to contract v5 after Lane 4A integration

## Recommended sequence

1. Integrate Lane 3A PR #185 only after its own verification and Operator
   decision
2. Integrate this Lane 4A successor after independent verification
3. Lane 2A replaces `SyntheticDurabilityPort` with
   `swingtrade.lane4a.consumer` v5
4. Operational schema application remains a separate attended grant
