# Lane 4A v3 consumer interface

Contract: `lane4a.trade_completion.3`

Module: `swingtrade.lane4a.consumer`

The caller opens the PostgreSQL connection and owns commit. Every mutation
requires an open transaction. `authorizes_submission` remains false.
Operational submission still requires a later effective grant. This interface
does not replace Lane 2A economic authorization.

Lane 2A certified consumer inspected read-only:
`765a347452a8cad6004fb8aff66ddf966f3c4922` /
`65f3b4f3a7312ff302dbc4f70baee29bfd4d597f`.

## Transaction boundary

1. Open one connection and begin a transaction.
2. Call the consumer function.
3. Commit only after the function returns.
4. Treat any exception as no durable success.
5. After commit, recover from a new connection.

## Required types

| Type | Fields |
| --- | --- |
| `OperationalGrant` | `campaign_id`, `campaign_binding`, `account_namespace`, `account_binding`, `environment`, `host`, `session_id`, `daily_risk_id` |
| `ApprovalSnapshot` | durable approval identity, receipt, revision, campaign, states |
| `AdmittedHandoffView` | `approval`, `admission`, `economics_digest`, stored `account_binding`, `campaign_id`, `authorizes_submission=false` |
| `HandoffClaim` | `handoff_id`, `intent_id`, `client_order_id`, `lease_owner`, `claim_generation`, `broker_state`, `consumed`, `admission_digest`, `approval_request_id`, `authorizes_submission=false` |
| `FillEvent` | `broker_fill_id`, `broker_order_id`, `client_order_id`, `role` (`ENTRY`/`EXIT`), `cumulative_qty`, `observed_at`, `account_binding` |
| `FillApplyResult` | `fill_event_id`, `inserted`, `applied_delta`, `replay` |
| `PositionSnapshot` | requested, filled, unfilled, reserved, open, remaining available, revision, stored account and campaign |
| `ExitReservation` | `reservation_id`, `handoff_id`, `exit_kind`, `quantity`, `state`, `coverage_group` |
| `ArbitrationResult` | `arbitration_id`, `winner_reservation_id`, `outcome` (`WON`/`LOST`), `replay` |
| `ProtectedPlanResult` | `plan_id`, `eligibility=PROTECTION_UNSUPPORTED`, `operationally_executable=false`, `authorizes_submission=false` |

`account_binding` and `campaign_binding` must be 64 lowercase hex characters.
The durable identity is the value stored on the execution handoff and PAPER
intent. A later caller value is accepted only when it matches that stored
binding.

## Lane 2A field mapping

| Lane 2A consumer need | Lane 4A v3 |
| --- | --- |
| `DurabilityPort.require_authenticated_approval` | `require_authenticated_approval(connection, approval_request_id)` |
| `DurabilityPort.require_admitted_handoff` | `require_admitted_handoff(...)` then `read_position_accounting` |
| `DurabilityPort.claim_outbox` | `claim_exclusive_attempt` before dispatch; `claim_reconciliation_attempt` after `SUBMISSION_NOTED` |
| `DurabilityPort.persist_pre_dispatch` | `persist_pre_dispatch` using the admitted `client_order_id` |
| `DurabilityPort.persist_ack` | `reconcile_handoff_view`; broker ack is not a second identity |
| `DurabilityPort.persist_state` / fill quantities | `persist_fill_event` then `read_position_accounting` |
| `DurabilityPort.record_exit_intent` | `reserve_exit_quantity` / `hold_unknown_exit` / `release_exit` / `arbitrate_competing_exit` |
| `DurabilityPort.restart_view` | `reconcile_handoff_view` |
| Lane 2A `fill_event_id` | `FillEvent.broker_fill_id` |
| Lane 2A cumulative fill quantity | `FillEvent.cumulative_qty` |
| Lane 2A `account_id` | stored `account_binding` digest, not a raw caller account id |
| Lane 2A `PositionAccounting` snapshot | `PositionSnapshot` fields of the same names |

Lane 2A currently converts some incremental exit observations to a cumulative
quantity before `apply_exit_fill`. The Lane 4A consumer requires that
cumulative quantity.

## Approval and admission

- `require_authenticated_approval(connection, approval_request_id)`
  returns `ApprovalSnapshot`. Requires a durable receipt and attended
  confirmation.
- `require_admitted_handoff(connection, approval_request_id, grant=,
  recorded_at=, event_id=)` reuses `admit_handoff`. Replay rechecks
  campaign and the stored account binding. The returned
  `account_binding` is the stored handoff value.

`OperationalGrant` remains caller bindings, not operational proof.
Admission freezes those bindings onto the handoff and PAPER intent.

## Exclusive attempt and reconciliation ownership

- `claim_exclusive_attempt(...)` wraps `claim_handoff`.
- Lease duration is 1–300 seconds.
- Duplicate delivery by the same unexpired owner replays the same generation.
- Stale generation raises `STALE_CLAIM_GENERATION`.
- Expired lease raises `LEASE_EXPIRED`.
- `persist_pre_dispatch(...)` wraps `note_submission` and is the durable
  pre-dispatch marker.
- After `SUBMISSION_NOTED` or later, `claim_handoff` returns
  `RECONCILIATION_ONLY`. Use `claim_reconciliation_attempt(...)` to take
  accounting ownership. That claim does not change broker state and does not
  authorize resubmission.

## Fill events

`persist_fill_event(connection, handoff_id, FillEvent, lease_owner=,
claim_generation=, now=)`

Identity is `broker_order_id|broker_fill_id|role`.
Duplicate identity with the same payload replays with `applied_delta=0`.
The same identity with a different payload raises `FILL_EVENT_CONFLICT`.
A later lower cumulative quantity is stored and does not reduce accounting.
Fills before pre-dispatch raise `FILL_BEFORE_DISPATCH`.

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

- `reserve_exit_quantity(..., now=)`
- `hold_unknown_exit(..., now=)` keeps the reservation
- `release_exit(..., reason=, now=)` refuses `UNKNOWN`
- Allowed kinds: `STOP`, `TARGET`, `TIMED`, `CONDITIONAL`, `OCO`,
  `CANCEL_REPLACE`
- Native OCO/bracket coverage uses one `coverage_group` and is not double
  counted. A fill on one OCO leg cancels the sibling reservation.

## Concurrent arbitration

`arbitrate_competing_exit(..., now=)` locks the handoff and accounting rows.
The first successful reservation wins. A later competing full-size exit
returns `LOST`. Replay of the same trigger returns the original outcome.

## Reconciliation

`reconcile_handoff_view` returns recovery state, stored account binding, and
the position snapshot. `may_resubmit` remains false. UNKNOWN stays UNKNOWN.

## State transitions

1. Authenticated approval
2. Admission stores account/campaign bindings and requested quantity
3. Exclusive execution claim
4. Pre-dispatch persistence (`SUBMISSION_NOTED`)
5. Optional UNKNOWN, still reconciliation-only
6. Reconciliation claim after crash or lease expiry
7. Fill events update monotonic position accounting
8. Exit reservation or arbitration
9. UNKNOWN exit holds the reservation
10. Confirmed cancel/replace/fill releases or consumes the reservation
11. Protected plans may be stored; admission remains `PROTECTION_UNSUPPORTED`

## Protected instructions

`store_protected_plan` persists intended stop, targets, and time rules.
`operationally_executable` is false. `admit_handoff` still returns or raises
`PROTECTION_UNSUPPORTED` / `ADMISSION_NOT_ELIGIBLE`.

Distinguish stored intended protection from approved entry intent, economic
authorization, broker submission, broker-accepted protection, actual
coverage, protection gaps, and final closure.

## Operational permission

Disposable PostgreSQL success is not operational acceptance. Production use
still requires Lane 1 integration, guarded migration acceptance, and a later
Operator grant.
