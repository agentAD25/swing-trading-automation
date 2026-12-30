# Lane 4A handoff — Lane 2A durability requirements

Lane 2A does not author migrations. Lane 4A owns schema.

Certified published Lane 4A source inspected read-only:

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Certified commit: `d047a300a5b57b27b9e8938143351689a4d3ddb8`
- Certified tree: `06c5d3589273dd74dc02645e480759ad34552528`
- Contract: `lane4a.trade_completion.5`
- Consumer module: `swingtrade.lane4a.consumer`
- Independent verifier: `9e881e90-d400-4190-adf3-473030a61003`
- Independent verdict: `INDEPENDENT_EXACT_TREE_PASS`
- Assignment-time v4 identity, now historical:
  `db46b61add7ce10d4ba93defef5538335cdcc925` /
  `421181c826295240199438d02c8a6ba14540b0e3`
  (`lane4a.trade_completion.4`)
- Historical v2 identity, not the current accounting contract:
  `b5e8edc6f8d4a9fcb8af9f4beead1a897975015b` /
  `fb592f4980b5aec561af0d1b571eba49c2ca7e61`
- Trust boundary: `LANE4A_CALLER_BINDINGS_NOT_OPERATIONAL_GRANT`

Do not treat v2, v3, or v4 as the final accounting contract. Do not import
Lane 4A into the installed runtime until Lane 1 integrates the certified
successor. Isolated combined tests may load the certified Lane 4A source
beside Lane 2A.

## Compatible published interfaces

Lane 2A `Lane4ADurabilityAdapter` consumes these typed functions. The caller
owns the PostgreSQL transaction. `authorizes_submission` remains false.

- Authenticated durable approval: `require_authenticated_approval`
- Durable admitted handoff: `require_admitted_handoff` then
  `read_position_accounting`
- Exclusive submission claim: `claim_exclusive_attempt`
- Reconciliation after uncertainty: `claim_reconciliation_attempt`,
  `persist_unknown`, `reconcile_handoff_view`
- Claim-generation fencing: `lease_owner` and `claim_generation` on every
  mutation
- Pre-dispatch persistence: `persist_pre_dispatch` using the admitted
  `client_order_id`
- Entry fill accounting: `persist_fill_event` with per-order cumulative
  quantity
- Exit reservation tied to client and broker order: `reserve_exit_quantity`
  then `bind_exit_order`
- Per-order cumulative EXIT fills: `FillEvent.reservation_id` bound to the
  same `client_order_id` and `broker_order_id`
- Durable exit observation before reservation release:
  `persist_exit_observation` then `release_exit(..., observation_id=)`
- Unknown exit freeze: `hold_unknown_exit`
- Competing exit arbitration: `arbitrate_competing_exit` with
  `client_order_id`
- Native OCO evidence: `persist_native_oco_evidence` before coverage
  de-duplication
- Remaining-position reconstruction: `read_position_accounting`
- Restart and duplicate-event handling: `reconcile_handoff_view` and
  fill-event identity `broker_order_id|broker_fill_id|role`

Lane 2A `fill_event_id` maps to `FillEvent.broker_fill_id`. Lane 2A
`account_id` maps only after conversion to the stored `account_binding`
digest. A raw caller account identifier is not authentication.

Approval is not admission. Intended protection is not broker-accepted
protection. Caller `OperationalGrant` bindings are not an operational grant.
Protected plans may be stored with `PROTECTION_UNSUPPORTED` and
`operationally_executable=false`.

If the certified API reports an accounting conflict after writing freeze or
discrepancy evidence, the adapter commits that safety evidence only when
this operation wrote new evidence for the same handoff, then re-raises.
Unrelated frozen handoffs do not authorize a failed transaction to commit.
Genuine broker-native OCO evidence cannot be originated in this
isolated scope. The adapter persists native OCO evidence only from a nested
broker observation with distinct client and broker identities. A
caller-supplied coverage group is not proof. Synthetic nested observations
may exercise accounting and are not real broker protection. Missing
observation fails closed with `BROKER_NATIVE_OCO_UNSUPPORTED`. Isolated
persistence refuses `genuine_broker_native_oco=true`.

Approval binding compares the caller envelope with the stored receipt
digest, approved economics revision, and admitted account/campaign
identities. `persist_ack` records broker acknowledgment through
`record_broker_observation` and does not treat acknowledgment as a fill.
Restart recovery loads committed rows by `source_instruction_id` and does
not copy private process caches.

## Remaining dependency

The certified published consumer includes the v4 accounting fields and the
v5 native OCO evidence requirement. The isolated lifecycle consumes
`DurabilityPort`. `SyntheticDurabilityPort` remains the certified
unprotected production-path fixture store. `Lane4ADurabilityAdapter` is
the isolated v5 persistence consumer. Production adapter wiring remains
false. Isolated disposable PostgreSQL tests are not operational migration.
Lane 4A admission of protected instructions remains
`PROTECTION_UNSUPPORTED`. Durable protected autonomous lifecycle
persistence on v5 remains blocked by that admission result.

Exact remaining dependency:

1. Lane 1 integration of certified Lane 4A v5
   `d047a300a5b57b27b9e8938143351689a4d3ddb8` /
   `06c5d3589273dd74dc02645e480759ad34552528`
2. Guarded operational migration of the accepted 0005 schema
3. Later specific economic authority before any protected SELL path
4. Production runtime wiring, which remains unauthorized
5. v5 contract gaps recorded in `V5_CONTRACT_DEPENDENCY.md`: no separate
   Lane 2A receipt-digest column, no raw `account_id` on approval, no
   stored `max_notional` / authorization ref / idempotency identity, no
   `EXPIRED` paper outcome, and `REJECTED` mapped to `CANCELLED`

Assignment-time v4 `db46b61` / `421181c8` is historical. Source
compatibility is not operational authorization.

## Consumer contract

Lane 2A consumes an already admitted outbox item. Duplicate delivery must
replay, not resubmit. UNKNOWN submission requires reconciliation by stable
`client_order_id`. Crash after POST must not mint a second broker identity.
Stale lease generation must fail closed. Unfilled entry is not an open
position. Oversell reservation is refused. The execution consumer rejects a
missing durable admission and does not call Lane 4A admission.
