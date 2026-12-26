# Lane 2A handoff — multi-order accounting and reservation safety

Consume contract `lane4a.trade_completion.4`. Do not import this runtime
until Lane 1 integrates the certified successor. Do not consume the
historical v3 fixture as the final accounting contract.

## Source identity

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Contract: `docs/lane4a/CONTRACT.md`
- Consumer API: `src/swingtrade/lane4a/consumer.py`
- Mapping: `docs/lane4a/CONSUMER.md`
- Fixture: `tests/fixtures/lane4a/contract_v4.json`
- Predecessor: `c38601e14101dc4c23cdbec6c80c214c2a3c591d` /
  `0249fe58cb8eee23079890d441f570d6231d49ce`
- Successor SHA/tree: attested after this commit

## Replace SyntheticDurabilityPort

Use the typed consumer functions. The caller owns the transaction.

| Lane 2A need | Lane 4A function |
| --- | --- |
| Authenticated approval | `require_authenticated_approval` |
| Admitted handoff | `require_admitted_handoff` |
| Exclusive outbox claim | `claim_exclusive_attempt` |
| Pre-dispatch persistence | `persist_pre_dispatch` |
| Crash or lease-expiry accounting | `claim_reconciliation_attempt` |
| UNKNOWN submission | `persist_unknown` / `reconcile_handoff_view` |
| Fill replay | `persist_fill_event` with per-order cumulative quantity |
| Position quantities | `read_position_accounting` |
| Exit reservation | `reserve_exit_quantity` then `bind_exit_order` |
| Broker exit evidence | `persist_exit_observation` |
| OCO coverage | `persist_coverage_evidence` after both legs are bound |
| Cancel/replace | `start_cancel_replace` then confirmed `release_exit` |
| UNKNOWN exit | `hold_unknown_exit` |
| Confirmed release | `release_exit` with `observation_id` |
| Competing exits | `arbitrate_competing_exit` |
| Restart view | `reconcile_handoff_view` |
| Protected storage | `store_protected_plan` |

Map Lane 2A `fill_event_id` to `FillEvent.broker_fill_id`. Pass cumulative
quantities scoped to the exact broker order. EXIT fills must include the
bound `reservation_id`. Compare Lane 2A `account_id` only after converting
it to the stored Lane 4A `account_binding` digest. Do not treat a raw caller
account identifier as authentication.

## Required consumer regressions

- Independent exit orders apply per-order cumulative deltas
- Duplicate fill-event replay has no additional economic effect
- A fill consumes only the reservation bound to that broker order
- Unfilled entry is not an open position
- UNKNOWN exit does not release reservation
- OCO sibling cancellation requires broker evidence
- Caller-provided release reason alone is refused
- Concurrent stop/target arbitration cannot reserve more than the open
  position
- Account mismatch fails closed
- Stale lease generation and expired lease fail closed
- After crash, reconciliation claim can persist fills and cannot resubmit
- Protected instructions remain non-executable
- `authorizes_submission=false`
- `may_resubmit=false`

## Operational denial

This interface is not an operational grant. Protected, multi-target, timed,
and conditional SELL exits remain economically unauthorized until a later
Operator decision. `authorizes_submission` remains false.
