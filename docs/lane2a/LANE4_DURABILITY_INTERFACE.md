# Lane 4 durability handoff

Lane 2A publishes this interface. Lane 4 and Lane 4A own durable
accounting. Lane 2A does not modify their production modules.

Certified Lane 4A source inspected read-only:

- Commit: `d047a300a5b57b27b9e8938143351689a4d3ddb8`
- Tree: `06c5d3589273dd74dc02645e480759ad34552528`
- Contract: `lane4a.trade_completion.5`

## Required durable facts

Lane 4 must persist, without Lane 2A minting identities:

- existing admission and outbox identities
- parent and child broker order identities
- reservation, bind, and coverage evidence from nested broker observation
- cumulative entry and exit fills, including partial fills
- fill-average and realized PAPER P&L per leg
- freeze and discrepancy evidence
- restart class that never resubmits UNKNOWN

## Closing capacity

Current `_scoped_admission_counts` counts every admission, including a
later close-only SELL. A verified close can therefore be blocked at the
daily ceiling of 3 or the campaign ceiling of 8. Lane 4 must implement
`OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A` only after that
token is issued. Until then Lane 2A does not change operational counters.

## Partial-fill economics

Partial entry fill is not a full position and is not active protection.
Partial exit fill must remain durable and must not overfill the open
position. Unfilled entry quantity is not an open position.

## Price durability

The current writer does not persist broker fill-average. Lane 2A does not
manufacture a fill price. Lane 4 must persist observed fill-average and
realized PAPER P&L without deleting historical admissions.

## Protected admission

Lane 4A admission of a protected instruction remains
`PROTECTION_UNSUPPORTED`. The Lane 2A consumer therefore cannot persist a
durable protected autonomous lifecycle on v5. Isolated engineering tests
use `SyntheticDurabilityPort` and a synthetic broker. That store is not
operational proof.

Guarded 0005 remains uninstalled. This handoff does not authorize
operational migration.
