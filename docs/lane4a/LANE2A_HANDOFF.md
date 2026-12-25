# Lane 2A handoff — durable execution accounting

Consume contract `lane4a.trade_completion.3`. Do not import this runtime
until Lane 1 integrates the certified successor.

## Source identity

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Contract: `docs/lane4a/CONTRACT.md`
- Consumer API: `src/swingtrade/lane4a/consumer.py`
- Mapping: `docs/lane4a/CONSUMER.md`
- Fixture: `tests/fixtures/lane4a/contract_v3.json`
- Successor SHA/tree: attested after this commit

## Replace SyntheticDurabilityPort

Use the typed consumer functions. The caller owns the transaction.

| Lane 2A need | Lane 4A function |
| --- | --- |
| Authenticated approval | `require_authenticated_approval` |
| Admitted handoff | `require_admitted_handoff` |
| Exclusive outbox claim | `claim_exclusive_attempt` |
| Pre-dispatch persistence | `persist_pre_dispatch` |
| UNKNOWN submission | `persist_unknown` / `reconcile_handoff_view` |
| Fill replay | `persist_fill_event` |
| Position quantities | `read_position_accounting` |
| Exit reservation | `reserve_exit_quantity` |
| UNKNOWN exit | `hold_unknown_exit` |
| Confirmed release | `release_exit` |
| Competing exits | `arbitrate_competing_exit` |
| Protected storage | `store_protected_plan` |

## Required consumer regressions

- Duplicate fill-event replay has no additional economic effect
- Unfilled entry is not an open position
- UNKNOWN exit does not release reservation
- Concurrent stop/target arbitration cannot reserve more than the open
  position
- Account mismatch fails closed
- Stale lease generation fails closed
- Protected instructions remain non-executable
- `authorizes_submission=false`
- `may_resubmit=false`

## Operational denial

This interface is not an operational grant. Protected, multi-target, timed,
and SELL exits remain economically unauthorized until a later Operator
decision.
