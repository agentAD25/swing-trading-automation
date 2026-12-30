# Lane 4 close-capacity handoff to Lane 2A and Lane 2

Lane 2 and Lane 2A consume these interfaces after Lane 1 integration.
This handoff is not submission authority.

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
`reserved_close_quantity`, `unresolved_exit_quantity`, `broker_identity`,
`source_authorization`, `coverage_group`, `coverage_verified`.

Default denied until
`OPERATOR_LANE4_NEW_EXPOSURE_ADMISSION_CEILING_OPTION_A`.

## Durable reservation

```text
record_close_reservation(connection, reservation: CloseReservation) -> CloseReservation
recover_close_capacity(connection, parent_intent_id, parent_digest) -> CloseCapacityView
```

Native OCO legs with the same verified `coverage_group` count once.

## Fill-average observations

```text
record_fill_price_observation(connection, observation: FillPriceObservation) -> FillPriceApplyResult
recover_terminal_economics(connection, intent_id, digest) -> TerminalEconomics
```

`FillPriceObservation` fields: `intent_id`, `digest`, `broker_order_id`,
`client_order_id`, `role`, `side`, `quantity`, `order_type`,
`cumulative_fill_quantity`, `filled_avg_price`, `observed_at`,
`broker_status`, `account_binding`.

## Terminal close accounting

`recover_close_capacity` reports parent filled, closed, reserved,
unresolved, and remaining close quantity. `recover_terminal_economics`
reconstructs cumulative fill, average, status, conflict, and realized
P&L when both averages exist.
