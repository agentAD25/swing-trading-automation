# Lane 4A v3 consumer interface

Contract: `lane4a.trade_completion.3`

Module: `swingtrade.lane4a.consumer`

The caller opens the PostgreSQL connection and owns commit. Every mutation
requires an open transaction. `authorizes_submission` remains false.
Operational submission still requires a later effective grant. This interface
does not replace Lane 2A economic authorization.

## Transaction boundary

1. Open one connection and begin a transaction.
2. Call the consumer function.
3. Commit only after the function returns.
4. Treat any exception as no durable success.
5. After commit, recover from a new connection.

## Approval and admission

- `require_authenticated_approval(connection, approval_request_id)`
  returns `ApprovalSnapshot`. Requires a durable receipt and attended
  confirmation.
- `require_admitted_handoff(connection, approval_request_id, grant=,
  recorded_at=, event_id=)` reuses `admit_handoff`. Replay rechecks
  campaign and stored account binding.

`OperationalGrant` remains caller bindings, not operational proof.

## Exclusive attempt

- `claim_exclusive_attempt(...)` wraps `claim_handoff`.
- Lease duration is 1–300 seconds.
- Stale generation raises `STALE_CLAIM_GENERATION`.
- `persist_pre_dispatch(...)` wraps `note_submission` and is the durable
  pre-dispatch marker.

## Fill events

`persist_fill_event(connection, handoff_id, FillEvent, lease_owner=,
claim_generation=)`

`FillEvent` fields: `broker_fill_id`, `broker_order_id`, `client_order_id`,
`role` (`ENTRY` or `EXIT`), `cumulative_qty`, `observed_at`,
`account_binding`.

Duplicate identity with the same payload replays with `applied_delta=0`.
The same identity with a different payload raises `FILL_EVENT_CONFLICT`.
A later lower cumulative quantity is stored and does not reduce accounting.

## Position accounting

`read_position_accounting(connection, handoff_id)` returns:

- requested entry quantity
- cumulative entry fills
- unfilled entry quantity
- cumulative exit fills
- open position
- outstanding exit reservations
- remaining available exit quantity

Unfilled entry is not an open position.

## Exit reservations

- `reserve_exit_quantity(...)`
- `hold_unknown_exit(...)` keeps the reservation
- `release_exit(..., reason=)` refuses `UNKNOWN`
- Native OCO/bracket coverage uses one `coverage_group` and is not double
  counted

## Concurrent arbitration

`arbitrate_competing_exit(...)` locks the handoff and accounting rows.
The first successful reservation wins. A later competing full-size exit
returns `LOST`. Replay of the same trigger returns the original outcome.

## Reconciliation

`reconcile_handoff_view` returns recovery state plus the position snapshot.
`may_resubmit` remains false. UNKNOWN stays UNKNOWN.

## Protected instructions

`store_protected_plan` persists intended stop, targets, and time rules.
`operationally_executable` is false. `admit_handoff` still returns or raises
`PROTECTION_UNSUPPORTED` / `ADMISSION_NOT_ELIGIBLE`.

## Operational permission

Disposable PostgreSQL success is not operational acceptance. Production use
still requires Lane 1 integration, guarded migration acceptance, and a later
Operator grant.
