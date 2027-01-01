# Lane 4A v8 consumer interface

Contract: `lane4a.trade_completion.8`

Module: `swingtrade.lane4a.consumer`

The caller opens the PostgreSQL connection and owns commit. Every mutation
requires an open transaction. `authorizes_submission` remains false.
Operational submission still requires a later effective grant. This interface
does not replace Lane 2A economic authorization.

Lane 2A certified consumer inspected read-only:
`765a347452a8cad6004fb8aff66ddf966f3c4922` /
`65f3b4f3a7312ff302dbc4f70baee29bfd4d597f`.

v7 remains a historical fixture. Lane 2A must consume v8 after Lane 1
integrates this successor. Do not integrate a stale v2, v3, v4, v5, v6, or
v7 consumer as the final accounting contract.

v8 keeps the v6 lifecycle interfaces and binds new admissions to
`lane2.broker_client_order_id.1` of the original instruction identity.
Historical `client_<24 hex>` rows and historical v7 `lane2` plus 32-hex
rows remain stored evidence. The PAPER writer token stays distinct and is
not submitted to Alpaca. A `lane2` prefix alone is not proof.

v6 adds isolated protected developmental admission, existing-admission
retrieval, protected-lifecycle reconstruction, optional observed fill
prices, and distinct `EXPIRED` / `REJECTED` / `CANCELLED` observations.
v5 native OCO signatures remain.

## Transaction boundary

1. Open one connection and begin a transaction.
2. Call the consumer function.
3. Commit only after the function returns.
4. Treat any exception as no durable success.
5. After commit, recover from a new connection.

Lock order for accounting mutations is handoff, then position accounting,
then reservation rows.

## Required types

| Type | Fields |
| --- | --- |
| `OperationalGrant` | `campaign_id`, `campaign_binding`, `account_namespace`, `account_binding`, `environment`, `host`, `session_id`, `daily_risk_id` |
| `ApprovalSnapshot` | durable approval identity, receipt, revision, campaign, states |
| `AdmittedHandoffView` | `approval`, `admission`, `economics_digest`, stored `account_binding`, `campaign_id`, `authorizes_submission=false` |
| `HandoffClaim` | `handoff_id`, `intent_id`, `client_order_id`, `lease_owner`, `claim_generation`, `broker_state`, `consumed`, `admission_digest`, `approval_request_id`, `authorizes_submission=false` |
| `FillEvent` | `broker_fill_id`, `broker_order_id`, `client_order_id`, `role` (`ENTRY`/`EXIT`), `cumulative_qty`, `observed_at`, `account_binding`, `reservation_id` required for `EXIT`, optional `fill_price` |
| `FillApplyResult` | `fill_event_id`, `inserted`, `applied_delta`, `replay`, `frozen` |
| `PositionSnapshot` | requested, filled, unfilled, reserved, open, remaining available, revision, stored account and campaign, `execution_frozen` |
| `ExitReservation` | `reservation_id`, `handoff_id`, `exit_kind`, remaining `quantity`, `state`, `coverage_group`, `client_order_id`, `broker_order_id`, `original_quantity`, `filled_quantity` |
| `ExitObservation` | `observation_id`, `reservation_id`, `broker_order_id`, `client_order_id`, `kind`, `observed_at`, `account_binding` |
| `NativeOcoEvidence` | `evidence_id`, `handoff_id`, `coverage_group`, `account_binding`, `reservation_id_a`, `reservation_id_b`, `client_order_id_a`, `client_order_id_b`, `broker_order_id_a`, `broker_order_id_b`, `observed_at` |
| `ArbitrationResult` | `arbitration_id`, `winner_reservation_id`, `outcome` (`WON`/`LOST`), `replay` |
| `ProtectedPlanResult` | `plan_id`, `eligibility=PROTECTION_UNSUPPORTED`, `operationally_executable=false`, `authorizes_submission=false` |

`account_binding` and `campaign_binding` must be 64 lowercase hex characters.
The durable broker identity is the value stored on the execution handoff.
For new admissions that value is `lane2` plus the 64-character original
instruction identity. The PAPER intent keeps a distinct writer token. A
later caller value is accepted only when it matches the stored broker
identity. Historical rows keep their stored `client_` or v7 identity.
Consumers retrieve `AdmissionResult.original_instruction_id` and
`AdmissionResult.original_instruction_identity` with the stored broker
identity. They do not independently mint a second submission identity.

## Exact method signatures

```text
consumer_contract() -> ConsumerContract

require_authenticated_approval(connection, approval_request_id) -> ApprovalSnapshot

require_admitted_handoff(
    connection, approval_request_id, *, grant, recorded_at, event_id
) -> AdmittedHandoffView

require_existing_admission(
    connection, approval_request_id, *, grant
) -> AdmittedHandoffView

admit_protected_developmental_handoff(
    connection, approval_request_id, *, grant, recorded_at, event_id,
    max_notional=None, authorization_ref=None
) -> AdmittedHandoffView

claim_exclusive_attempt(
    connection, handoff_id, *, lease_owner, now, lease_seconds=30
) -> HandoffClaim

claim_reconciliation_attempt(
    connection, handoff_id, *, lease_owner, now, lease_seconds=30
) -> HandoffClaim

persist_pre_dispatch(
    connection, handoff_id, *, lease_owner, claim_generation, now
) -> HandoffClaim

persist_unknown(
    connection, handoff_id, *, lease_owner, claim_generation, now
) -> HandoffClaim

persist_fill_event(
    connection, handoff_id, event: FillEvent, *, lease_owner, claim_generation, now
) -> FillApplyResult

reserve_exit_quantity(
    connection, handoff_id, *, reservation_id, exit_kind, quantity,
    coverage_group, account_binding, client_order_id, lease_owner,
    claim_generation, recorded_at, now
) -> ExitReservation

bind_exit_order(
    connection, reservation_id, *, broker_order_id, client_order_id,
    account_binding, lease_owner, claim_generation, now
) -> ExitReservation

persist_exit_observation(
    connection, observation: ExitObservation, *, lease_owner, claim_generation, now
) -> ExitObservation

persist_native_oco_evidence(
    connection, evidence: NativeOcoEvidence, *, lease_owner, claim_generation, now
) -> NativeOcoEvidence

persist_coverage_evidence(
    connection, handoff_id, *, coverage_group, reservation_ids, account_binding,
    lease_owner, claim_generation, now
) -> None

start_cancel_replace(
    connection, reservation_id, *, replacement_reservation_id,
    replacement_client_order_id, account_binding, lease_owner,
    claim_generation, recorded_at, now
) -> ExitReservation

hold_unknown_exit(
    connection, reservation_id, *, account_binding, lease_owner,
    claim_generation, now
) -> ExitReservation

release_exit(
    connection, reservation_id, *, account_binding, lease_owner,
    claim_generation, reason, now, observation_id
) -> ExitReservation

arbitrate_competing_exit(
    connection, handoff_id, *, trigger_kind, reservation_id, exit_kind,
    quantity, coverage_group, account_binding, client_order_id, lease_owner,
    claim_generation, recorded_at, now
) -> ArbitrationResult

read_position_accounting(connection, handoff_id) -> PositionSnapshot

reconcile_handoff_view(connection, handoff_id) -> dict

consume_admitted_handoff(
    connection, handoff_id, *, lease_owner, claim_generation, now
) -> HandoffClaim

store_protected_plan(
    connection, approval_request_id, *, grant, recorded_at
) -> ProtectedPlanResult

reconstruct_protected_lifecycle_view(connection, handoff_id) -> ProtectedLifecycleView

persist_parent_broker_identity(
    connection, handoff_id, *, broker_order_id, recorded_at
) -> None

persist_protection_event(
    connection, handoff_id, *, kind, payload, recorded_at
) -> str

read_observed_fill_economics(connection, handoff_id) -> dict

inspect_admission_capacity(
    connection, *, campaign_id, account_namespace, daily_risk_id,
    parent_intent_id=None, parent_digest=None
) -> ClosingCapacityView

reconstruct_fresh_process_lifecycle_view(
    connection, handoff_id, *, now=None
) -> FreshProcessLifecycleView

read_per_order_accounting(
    connection, handoff_id
) -> tuple[BrokerOrderAccountingView, ...]

persist_broker_position_observation(
    connection, handoff_id, *, observation_id, account_binding,
    evidence_kind, broker_position_qty, observed_at
) -> FreshProcessLifecycleView

confirm_broker_ledger_terminal_agreement(
    connection, handoff_id, *, recorded_at
) -> FreshProcessLifecycleView
```

`FreshProcessLifecycleView` is the accepted typed reconstruction interface.
Lane 2A must not read `lane4a_broker_order_accounting` through private SQL.
Reconstruction never restores an expired lease. After restart the consumer
must take a fresh `claim_reconciliation_attempt` where the broker state is
reconciliation-only.

## Lane 2A field mapping

| Lane 2A consumer need | Lane 4A v6 |
| --- | --- |
| `DurabilityPort.require_authenticated_approval` | `require_authenticated_approval(connection, approval_request_id)` |
| `DurabilityPort.require_admitted_handoff` | `require_admitted_handoff(...)` then `read_position_accounting` |
| `DurabilityPort.claim_outbox` | `claim_exclusive_attempt` before dispatch; `claim_reconciliation_attempt` after `SUBMISSION_NOTED` |
| `DurabilityPort.persist_pre_dispatch` | `persist_pre_dispatch` using the admitted `client_order_id` |
| `DurabilityPort.persist_ack` | `reconcile_handoff_view`; broker ack is not a second identity |
| `DurabilityPort.persist_state` / fill quantities | `persist_fill_event` then `read_position_accounting` |
| `DurabilityPort.record_exit_intent` | `reserve_exit_quantity` then `bind_exit_order`; UNKNOWN uses `hold_unknown_exit`; release uses `persist_exit_observation` then `release_exit` |
| `DurabilityPort.restart_view` | `reconstruct_fresh_process_lifecycle_view` |
| Lane 2A `fill_event_id` | `FillEvent.broker_fill_id` |
| Lane 2A cumulative fill quantity | per-order `FillEvent.cumulative_qty` for that exact `broker_order_id` |
| Lane 2A exit reservation identity | `FillEvent.reservation_id` bound to the same `client_order_id` and `broker_order_id` |
| Lane 2A `account_id` | stored `account_binding` digest, not a raw caller account id |
| Lane 2A `PositionAccounting` snapshot | `PositionSnapshot` fields of the same names, plus `execution_frozen` |

Lane 2A currently converts some incremental exit observations to a cumulative
quantity before `apply_exit_fill`. The Lane 4A consumer requires that
cumulative quantity to be scoped to the exact broker order.

## Native OCO evidence

Lane 2A owns broker normalization. Lane 4A accepts only the typed
`NativeOcoEvidence` record. Persist that evidence before reserving a second
full-size OCO leg. `persist_coverage_evidence` de-duplicates coverage only
when the persisted evidence matches account, group membership, distinct
client-order identities, and distinct bound broker-order identities.

A caller-supplied coverage group without native evidence is accounted as
independent exposure. Two bound broker orders with the same caller group
do not establish native OCO semantics.

## Individual reservation overfill

If a broker fill exceeds the bound reservation quantity, Lane 4A stores the
observed fill, leaves accepted accounting unchanged, records
`RESERVATION_OVERFILL`, and freezes further execution.

## Terminal observations and delayed fills

A delayed fill after confirmed cancellation is persisted. Accepted position
accounting may update, and execution freezes with
`LATE_FILL_AFTER_TERMINAL`. Conflicting `CANCELLED` and `FILLED`
observations freeze with `CONFLICTING_TERMINAL_OBSERVATION`. Reconciliation
remains possible. `may_resubmit` remains false.

## v3 to v4 consumer changes

These v3 methods gained required fields:

- `reserve_exit_quantity` requires `client_order_id`
- `arbitrate_competing_exit` requires `client_order_id`
- `release_exit` requires `observation_id` of a durable bound observation
- `FillEvent.reservation_id` is required for `EXIT`

New methods: `bind_exit_order`, `persist_exit_observation`,
`persist_coverage_evidence`, `start_cancel_replace`.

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
The same identity against another handoff raises `FILL_EVENT_HANDOFF_CONFLICT`.
A later lower cumulative quantity is stored and does not reduce accounting.
The incremental economic effect is computed from that broker order's previous
accepted cumulative quantity, then aggregated into the handoff position.
EXIT fills consume only the bound reservation. They do not consume
reservations by creation order.
Fills before pre-dispatch raise `FILL_BEFORE_DISPATCH`.
If a broker observation would overfill the entry or open position, the
discrepancy is persisted, `execution_frozen` is set, and further reservation
eligibility is refused with `EXECUTION_FROZEN`.

## Position accounting

`read_position_accounting(connection, handoff_id)` returns:

- requested entry quantity
- cumulative entry fills
- unfilled entry quantity
- cumulative exit fills
- open position
- outstanding exit reservations
- remaining available exit quantity
- `execution_frozen`

Unfilled entry is not an open position.

## Exit reservations

- `reserve_exit_quantity(..., client_order_id=, now=)`
- `bind_exit_order(..., broker_order_id=, client_order_id=, now=)`
- `hold_unknown_exit(..., now=)` keeps the reservation
- `persist_exit_observation(...)` records broker-derived evidence
- `release_exit(..., reason=, observation_id=, now=)` requires matching
  durable evidence. A caller reason alone raises `RELEASE_EVIDENCE_REQUIRED`.
  UNKNOWN may be released only after confirmed evidence.
- `start_cancel_replace(...)` keeps the original reservation
  `REPLACE_PENDING` until confirmed replacement evidence arrives.
- Allowed kinds: `STOP`, `TARGET`, `TIMED`, `CONDITIONAL`, `OCO`,
  `CANCEL_REPLACE`
- Native OCO/bracket coverage uses one `coverage_group`. Coverage is
  de-duplicated only after `persist_coverage_evidence` verifies bound broker
  orders. A fill on one OCO leg does not cancel the sibling.

## Concurrent arbitration

`arbitrate_competing_exit(..., client_order_id=, now=)` locks the handoff and
accounting rows. The first successful reservation wins. A later competing
full-size exit returns `LOST`. Replay of the same trigger with the same
payload returns the original outcome. A changed payload raises
`ARBITRATION_CONFLICT`.

## Reconciliation

`reconcile_handoff_view` returns recovery state, stored account binding, and
the position snapshot. `may_resubmit` remains false. UNKNOWN stays UNKNOWN
until confirmed broker evidence is persisted.

## State transitions

1. Authenticated approval
2. Admission stores account/campaign bindings and requested quantity
3. Exclusive execution claim
4. Pre-dispatch persistence (`SUBMISSION_NOTED`)
5. Optional UNKNOWN, still reconciliation-only
6. Reconciliation claim after crash or lease expiry
7. Fill events update monotonic per-order and position accounting
8. Exit reservation, bind, or arbitration
9. UNKNOWN exit holds the reservation
10. Confirmed cancel/replace/fill evidence releases or consumes the reservation
11. Protected plans may be stored. Operational `admit_handoff` remains
    `PROTECTION_UNSUPPORTED`. Isolated developmental admission uses
    `admit_protected_developmental_handoff` and still sets
    `authorizes_submission=false`.

## Protected instructions

`store_protected_plan` persists intended stop, targets, and time rules.
`operationally_executable` is false. Operational `admit_handoff` still
returns or raises `PROTECTION_UNSUPPORTED` / `ADMISSION_NOT_ELIGIBLE`.
`admit_protected_developmental_handoff` persists a reconstructable
lifecycle without granting submission authority.

Distinguish stored intended protection from approved entry intent, economic
authorization, broker submission, broker-accepted protection, actual
coverage, protection gaps, and final closure.

Protected, timed, multi-target, and conditional exits remain operationally
denied.

## Operational permission

Disposable PostgreSQL success is not operational acceptance. Production use
still requires Lane 1 integration, guarded migration acceptance, and a later
Operator grant.
