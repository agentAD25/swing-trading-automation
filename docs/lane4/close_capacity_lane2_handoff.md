# Lane 4 close-capacity handoff to Lane 2A and Lane 2

Lane 2 and Lane 2A consume these interfaces after Lane 1 integration.
This handoff is not submission authority.

- Close contract: `lane4.close_capacity.6`
- Economics contract: `lane4.execution_economics.2`
- Schema: revision `0004_instruction_receipts`; Lane 4A v6 remains a separate
  guarded 0005 proposal and is not required for these 0004 receipts
- Proposed policy, not accepted:
  `OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A`
- `CLOSE_CAPACITY_POLICY_ACCEPTED` remains false
- `CLOSE_CAPACITY_DISPOSABLE_TEST_CONTEXT` remains false
- `authorizes_submission` remains false

## Trust boundary

Lane 2 owns authenticated broker-payload parsing, including
`observe_client_order` and `inspect_child_orders`. Lane 4 stores typed
receipts that Lane 2 supplies after that parse. Lane 4 does not parse
Alpaca payloads and does not treat caller labels, booleans, hashes of
untrusted data, or newly constructed dataclasses as independent
authentication.

Operational provenance is `BROKER_OBSERVATION`. That label is structural
validation only. Lane 4 accepts operational child, nested, and terminal
receipts only while `authenticated_close_capacity_producer()` is active.
Lane 2 must enter that context after an authenticated broker read and
`inspect_child_orders` / `observe_client_order`. Ordinary application
callers that construct `ChildBrokerObservation` without that producer
context are `LedgerRejected`. Disposable provenance
`DISPOSABLE_TEST_OBSERVATION` is accepted only when
`CLOSE_CAPACITY_DISPOSABLE_TEST_CONTEXT` is true in an isolated test
process. Production and canonical configuration keep that flag false.

Trusted-producer authorization is not broker-origin authenticity. Lane 2
remains responsible for refusing to persist receipts that did not come
from an authenticated broker payload. Lane 4 does not re-parse Alpaca
payloads. Observed timestamps must be normalized to
`YYYY-MM-DDTHH:MM:SSZ`. Protective children are bound only after the
parent broker status is `filled`.

## Persistence ordering

1. Parent BUY admitted and filled through `record_paper_outcome`.
2. Lane 2 parses nested children, enters
   `authenticated_close_capacity_producer()`, and calls
   `record_child_broker_observation` for each child.
3. `record_nested_broker_observation` binds those durable child receipts.
4. `record_close_reservation` may group native OCO or bracket quantity only
   after that nested proof.
5. Verified close admission, child execution, fill-price observation.
6. Child receipt updated to broker-authoritative terminal status.
7. `record_broker_child_terminal_observation`.
8. `release_close_reservation`.
9. Fresh-process `recover_close_capacity` / `recover_terminal_economics`.

## New exposure admission

```text
record_paper_intent(
    connection, intent, *, event_id, admission_ceiling=3, campaign_ceiling=8
) -> PaperAdmission
```

Counts every admission, including unverified SELL.

## Durable child receipt

```text
record_child_broker_observation(
    connection, observation: ChildBrokerObservation
) -> ChildBrokerObservation
```

`ChildBrokerObservation` fields: `observation_id`, `parent_intent_id`,
`parent_digest`, `account_binding`, `environment`, `symbol`,
`instrument_id`, `parent_broker_order_id`, `broker_order_id`,
`client_order_id`, `side`, `quantity`, `fill_quantity`, `broker_status`,
`observed_at`, `provenance`.

The parent must already have a durable FILL whose broker identity matches
`parent_broker_order_id`. Child side is `SELL`. An initial child quantity
equals the parent filled quantity. After an authenticated sibling fill,
Alpaca may reduce the remaining protective sibling to the open quantity;
Lane 4 accepts that reduced live quantity when it equals parent filled
quantity minus sibling filled quantity. A later canceled, expired, or
rejected sibling may retain its last positive quantity after the other leg
has filled. Nested activation proof still uses the full parent filled
quantity. After nested OCO proof exists, a new child broker identity is
`LedgerConflict` until Lane 2 supplies authenticated replacement lineage.
`replaced` is not a stored child status. `inspect_child_orders` currently
omits child quantity; Lane 2 must supply authenticated broker `qty` on
`ChildBrokerObservation`. A late fill after `canceled`/`expired`/`rejected`
is retained and freezes close-capacity mutations on a NullPool connection
that does not borrow the caller's pool or campaign lock. Outer rollback does
not erase that freeze. `LedgerUnavailable` is not freeze evidence. Call
`require_close_capacity_reconciled` and retry the broker observation before
any further close admission.

## Nested broker observation

```text
record_nested_broker_observation(
    connection, observation: NestedBrokerObservation
) -> NestedBrokerObservation
```

`NestedBrokerObservation` fields: `observation_id`, `parent_intent_id`,
`parent_digest`, `account_binding`, `environment`, `symbol`,
`instrument_id`, `parent_side`, `child_side`, `quantity`,
`parent_broker_order_id`, `parent_broker_status`, `parent_observed_at`,
`order_class`, `coverage_group`, `child_broker_order_ids`,
`child_client_order_ids`, `observed_at`, `provenance`.

`order_class=oco` requires exactly two distinct child broker ids, matching
durable child receipts, and `coverage_group` equal to the parent broker
order identity. `order_class=bracket` requires exactly two distinct child
broker ids and an empty nested `coverage_group`, matching the certified
Lane 2 producer. A reservation may share coverage for that bracket only
when `coverage_group` equals the parent broker order id, both child
receipts are durable, and the nested receipt binds those children to the
same parent, account, and environment. A coverage-group string alone is
not native OCO or bracket proof. Caller `coverage_verified=True` is not
proof. Nested, child, and terminal observation writes remain
`LedgerRejected` until Option A is accepted.

## Verified risk-reducing close

```text
record_verified_close_intent(
    connection, request: VerifiedCloseRequest, *, event_id
) -> PaperAdmission
```

`VerifiedCloseRequest` fields: `intent`, `parent_intent_id`,
`parent_digest`, `parent_broker_order_id`, `filled_quantity`,
`open_position_quantity`, `reserved_close_quantity`,
`unresolved_exit_quantity`, `broker_identity`, `source_authorization`,
`coverage_group`, `coverage_verified`, `outstanding_broker_child_ids`.

Parent proof requires a stored BUY, matching account/campaign bindings,
broker identity from the parent fill observation, actual filled quantity,
and open position quantity equal to filled minus closed verified-close
fills minus authenticated protective child fills. UNKNOWN parent or child
executions stay frozen. Default denied until Option A is accepted.

## Durable reservation

```text
record_close_reservation(connection, reservation: CloseReservation) -> CloseReservation
record_broker_child_terminal_observation(
    connection, observation: BrokerChildTerminalObservation
) -> BrokerChildTerminalObservation
release_close_reservation(
    connection, reservation, *, broker_status, observation_id
) -> CloseReservation
recover_close_capacity(connection, parent_intent_id, parent_digest) -> CloseCapacityView
require_close_capacity_reconciled(
    connection, parent_intent_id, parent_digest
) -> CloseCapacityView
```

`require_close_capacity_reconciled` is the mandatory consumer step after
`LedgerUnavailable` on a late-fill observation. Absence of a freeze row is
not safety. The caller must re-observe broker children and retry the late
observation until the freeze is durable or authoritative reconciliation
shows no late fill.

`CloseReservation` fields: `reservation_id`, `parent_intent_id`,
`quantity`, `coverage_group`, `coverage_verified`, `broker_order_id`,
`account_binding`. Grouped de-dupe occurs only after durable nested OCO
or bracket proof whose child broker ids include the reservation
`broker_order_id` and whose child receipts exist. Independent full-size
SELL reservations still add and cannot share coverage.

`BrokerChildTerminalObservation` fields: `observation_id`,
`parent_intent_id`, `parent_digest`, `reservation_id`, `broker_order_id`,
`parent_broker_order_id`, `broker_status`, `observed_at`,
`account_binding`, `environment`, `symbol`, `instrument_id`, `side`,
`quantity`, `provenance`, `frozen_fill_quantity`.

Release requires a stored terminal observation whose identity, broker
order, account, and status match the reservation and the durable child
receipt. If a close intent already carries that child broker identity,
its durable `record_paper_outcome` status and fill must agree. Terminal
status is `filled`, `canceled`, `expired`, or `rejected`. A cancellation
request, `pending_cancel`, caller-declared cancellation, unrelated
observation, wrong account or instrument, mismatched parent or child,
stale observation, or contradictory fill is rejected. A late fill after
cancellation cannot increase closed quantity and freezes the parent.

## Fill-average observations

```text
record_fill_price_observation(connection, observation: FillPriceObservation) -> FillPriceApplyResult
recover_terminal_economics(connection, intent_id, digest) -> TerminalEconomics
```

`FillPriceObservation` fields: `intent_id`, `digest`, `broker_order_id`,
`client_order_id`, `role`, `side`, `quantity`, `order_type`,
`cumulative_fill_quantity`, `filled_avg_price`, `observed_at`,
`broker_status`, `account_binding`, `observation_kind`, `provenance`,
`individual_fill_price`.

`observation_kind` is `CUMULATIVE_AVERAGE` or `INDIVIDUAL_FILL`.
Cumulative averages and individual fill prices are stored separately.
Missing averages stay empty. Incremental notional, when computed, is
`(new_avg * new_qty) - (old_avg * old_qty)`. A canceled status cannot
increase cumulative fill quantity. Out-of-order or conflicting
observations freeze later writes.

Lane 2 fill-economics wiring remains Lane 2-owned:
`persist_authenticated_fill_economics` must invoke
`record_fill_price_observation` after an authenticated broker observation.

## Terminal close accounting

`recover_close_capacity` reports parent filled, closed, reserved,
unresolved, remaining close quantity, and unchanged new-exposure counts.
`recover_terminal_economics` reconstructs cumulative fill, average,
status, conflict, incremental notional, and realized P&L when both
entry and exit cumulative averages exist. Unknown historical cost leaves
realized P&L empty.

Lane 2 must pass broker-observed parent and child identities from
`observe_client_order` / `inspect_child_orders`. Current canonical main
`alpaca_paper_verified_close` still consumes `lane4.close_capacity.2`
and `ChildOrderView` still omits quantity. That wiring remains Lane 2
work. Combined-path execution against `.6` is incomplete until Lane 2
and Lane 2A pin this contract. Lane 2A must request shared coverage from
durable nested `bracket` receipts; rewriting `bracket` to `oco` is not
required. A caller coverage group is not native bracket or OCO proof.
Replacement after `replaced` or a new child broker identity remains
unsupported until Lane 2 supplies authenticated replacement lineage.
