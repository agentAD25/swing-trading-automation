# Lane 4 close-capacity handoff to Lane 2A and Lane 2

Lane 2 and Lane 2A consume these interfaces after Lane 1 integration.
This handoff is not submission authority.

- Close contract: `lane4.close_capacity.2`
- Economics contract: `lane4.execution_economics.2`
- Schema: revision `0004_instruction_receipts`; Lane 4A v5 unchanged
- Proposed policy, not accepted:
  `OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A`
- `authorizes_submission` remains false

## New exposure admission

```text
record_paper_intent(
    connection, intent, *, event_id, admission_ceiling=3, campaign_ceiling=8
) -> PaperAdmission
```

Counts every admission, including unverified SELL.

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
release_close_reservation(
    connection, reservation, *, broker_status, observation_id
) -> CloseReservation
recover_close_capacity(connection, parent_intent_id, parent_digest) -> CloseCapacityView
```

`CloseReservation` fields: `reservation_id`, `parent_intent_id`,
`quantity`, `coverage_group`, `coverage_verified`, `broker_order_id`,
`account_binding`. Native OCO legs with the same verified `coverage_group`
count once. Release requires broker-authoritative terminal status
`filled`, `canceled`, `expired`, or `rejected`. A cancellation request
does not release quantity.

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
