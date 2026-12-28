# Lane 4A handoff — Lane 2A durability requirements

Lane 2A does not author migrations. Lane 4A owns schema.

Observed published Lane 4A source inspected read-only:

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Observed commit: `db46b61add7ce10d4ba93defef5538335cdcc925`
- Observed tree: `421181c826295240199438d02c8a6ba14540b0e3`
- Contract: `lane4a.trade_completion.4`
- Consumer module: `swingtrade.lane4a.consumer`
- Certified v3 predecessor: `c38601e14101dc4c23cdbec6c80c214c2a3c591d` /
  `0249fe58cb8eee23079890d441f570d6231d49ce`
- Historical v2 identity, not the current accounting contract:
  `b5e8edc6f8d4a9fcb8af9f4beead1a897975015b` /
  `fb592f4980b5aec561af0d1b571eba49c2ca7e61`
- Trust boundary: `LANE4A_CALLER_BINDINGS_NOT_OPERATIONAL_GRANT`
- Independent exact-tree certification of the observed v4 head: pending.
  Lane 4A `docs/CURRENT_STATE.md` does not claim that verification.

Do not treat v2 or v3 as the final accounting contract. Do not invent a
finalized certified v4 source identity. Do not import Lane 4A runtime until
Lane 1 integrates a certified successor.

## Compatible published v4 interfaces

Lane 2A maps `DurabilityPort` onto these typed consumer functions after
certification and Lane 1 integration. The caller owns the PostgreSQL
transaction. `authorizes_submission` remains false.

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

## Remaining dependency

The observed v4 consumer publishes the accounting fields that v2 lacked.
Lane 2A still keeps `SyntheticDurabilityPort` for offline tests and does
not open operational PostgreSQL. Production adapter wiring remains false.

Exact remaining v4 dependency:

1. Independent exact-tree certification of
   `db46b61add7ce10d4ba93defef5538335cdcc925` /
   `421181c826295240199438d02c8a6ba14540b0e3`
2. Lane 1 integration of that certified successor
3. Guarded operational migration of the accepted 0005 schema
4. Later specific economic authority before any protected SELL path

Until those gates pass, source compatibility is not operational
authorization.

## Consumer contract

Lane 2A consumes an already admitted outbox item. Duplicate delivery must
replay, not resubmit. UNKNOWN submission requires reconciliation by stable
`client_order_id`. Crash after POST must not mint a second broker identity.
Stale lease generation must fail closed. Unfilled entry is not an open
position. Oversell reservation is refused.
