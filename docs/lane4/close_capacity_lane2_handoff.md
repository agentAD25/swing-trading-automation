# Lane 4 close-capacity handoff to Lane 2A and Lane 2

Lane 2 and Lane 2A consume these interfaces after Lane 1 integration.
This handoff is not submission authority.

- Close contract: `lane4.close_capacity.3`
- Economics contract: `lane4.execution_economics.2`
- Schema: revision `0004_instruction_receipts`; Lane 4A v5 unchanged
- Proposed policy, not accepted:
  `OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A`
- `CLOSE_CAPACITY_POLICY_ACCEPTED` remains false
- `authorizes_submission` remains false

Lane 2 owns authenticated broker-payload parsing, including
`inspect_child_orders`. Lane 4 stores the typed nested identities Lane 2
supplies. Lane 4 does not parse Alpaca payloads.

## New exposure admission

```text
record_paper_intent(
    connection, intent, *, event_id, admission_ceiling=3, campaign_ceiling=8
) -> PaperAdmission
```

Counts every admission, including unverified SELL.

## Nested broker observation

```text
record_nested_broker_observation(
    connection, observation: NestedBrokerObservation
) -> NestedBrokerObservation
```

`NestedBrokerObservation` fields: `observation_id`, `parent_intent_id`,
`parent_digest`, `account_binding`, `parent_broker_order_id`,
`order_class`, `coverage_group`, `child_broker_order_ids`,
`child_client_order_ids`, `observed_at`, `provenance`.

`order_class=oco` requires exactly two distinct child broker ids and a
coverage group. Parent broker identity must match the stored parent fill
observation. Provenance is `BROKER_OBSERVATION` or
`DISPOSABLE_TEST_OBSERVATION`. A coverage-group string is not native OCO
proof. Caller `coverage_verified=True` is not proof. Nested and terminal
observation writes remain `LedgerRejected` until Option A is accepted.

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
and open position quantity equal to filled minus closed. UNKNOWN parent
or child executions stay frozen. Default denied until Option A is accepted.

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
```

`CloseReservation` fields: `reservation_id`, `parent_intent_id`,
`quantity`, `coverage_group`, `coverage_verified`, `broker_order_id`,
`account_binding`. Grouped de-dupe occurs only after durable nested OCO
proof whose child broker ids include the reservation `broker_order_id`.

`BrokerChildTerminalObservation` fields: `observation_id`,
`parent_intent_id`, `reservation_id`, `broker_order_id`, `broker_status`,
`observed_at`, `account_binding`, `provenance`, `frozen_fill_quantity`.

Release requires a stored terminal observation whose identity, broker
order, account, and status match the reservation. Terminal status is
`filled`, `canceled`, `expired`, or `rejected`. A cancellation request
does not release quantity. Unrelated, stale, or contradictory observations
are rejected. A late fill after cancellation cannot increase closed
quantity.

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

## Terminal close accounting

`recover_close_capacity` reports parent filled, closed, reserved,
unresolved, remaining close quantity, and unchanged new-exposure counts.
`recover_terminal_economics` reconstructs cumulative fill, average,
status, conflict, incremental notional, and realized P&L when both
entry and exit cumulative averages exist. Unknown historical cost leaves
realized P&L empty.

Lane 2 must pass broker-observed parent and child identities from
`observe_client_order` / `inspect_child_orders`. Lane 2A nested-OCO rules
remain: a caller coverage group is not native OCO proof.
