# Lane 1 handoff — Lane 4A multi-order accounting schema

This packet is specialist evidence. It is not integration approval.

## Identities

- Canonical main at this assignment: `e95fe0c45b6ca0c50e298322372c4c835e277d49` /
  `77f005fce92215c6b4ec2c9e1a7680f3f70dff0f`
- Preserved Lane 4A predecessor: `c38601e14101dc4c23cdbec6c80c214c2a3c591d` /
  `0249fe58cb8eee23079890d441f570d6231d49ce`
- Lane 2A certified consumer: PR #188
  `765a347452a8cad6004fb8aff66ddf966f3c4922` /
  `65f3b4f3a7312ff302dbc4f70baee29bfd4d597f`
- Branch: `cursor/db-lane4a-trade-completion-durability`
- Existing draft PR: `#189`
- Successor SHA/tree: attested after this commit
- Lane 3A PR #185 remains unmerged

## Contract

- `lane4a.trade_completion.4`
- Consumer interface: `docs/lane4a/CONSUMER.md`
- Guarded Alembic chain unchanged (`0001`–`0004`)
- Proposed 0005 remains review-only

## Final proposed 0005 schema

The review stub `docs/lane4a/proposed/0005_trade_completion_approval.py`
applies `src/swingtrade/lane4a/schema.sql` only after later authorization.
That schema now includes the v4 accounting tables:

- `lane4a_broker_order_accounting`
- `lane4a_exit_observations`
- `lane4a_accounting_discrepancies`

and additive columns on fill, reservation, arbitration, and handoff rows,
including `execution_frozen`.

Do not integrate a stale v2 or v3 proposed 0005 artifact as the final
accounting schema. The v3 proposal lacked per-order accounting, exit
observations, discrepancy freeze, and reservation-to-broker-order binding.

## Remaining integration decisions

1. Independent exact-tree verification of the successor
2. Reconcile this branch with current canonical main `e95fe0c`
3. Guarded-allowlist change if 0005 is accepted
4. Operator grant before operational migration
5. Lane 2A adapter wiring to contract v4 after Lane 4A integration

## Recommended sequence

1. Integrate Lane 3A PR #185 only after its own verification and Operator
   decision
2. Integrate this Lane 4A successor after independent verification
3. Lane 2A replaces `SyntheticDurabilityPort` with
   `swingtrade.lane4a.consumer` v4
4. Operational schema application remains a separate attended grant
