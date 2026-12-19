# PAPER runtime persistence consumer contract

This is the Lane 4 caller contract for durable PAPER recording. It is not
broker submission authority, not a migration procedure, and not a Lane 2
implementation assignment.

R2 certified the earlier test-runner sitting on
`swingtrade_receipt_test` as `swingtrade_test_runner`. That evidence stays
historical. It is not `swingtrade_app` certification.

## Callable interfaces

Module: `swingtrade.execution_ledger_paper`.

- `record_paper_intent(connection, intent, *, event_id, admission_ceiling=None)`
- `confirm_paper_intent(connection, intent_id, digest)`
- `claim_paper_attempt(connection, intent_id, *, event_id)`
- `record_paper_submission(connection, intent_id, *, event_id)`
- `record_paper_outcome(connection, intent_id, outcome, *, event_id, fill_quantity=None, broker_order_id=None, broker_status=None, observed_at=None)`
- `recover_paper_lifecycle(connection, intent_id, digest)`
- `paper_counters(connection, campaign_id, session_id, daily_risk_id)`

The caller opens the connection and owns the outer transaction. The writer
does not commit, open a socket, or submit an order.
`authorizes_submission` stays false. `inserted is True` is not durability.
Durability is a later read on a new connection after the caller commits.
A lost commit acknowledgement is reconciled by that later read. Do not
resubmit.

## PaperIntent fields Lane 2 must supply

- Campaign identity and 64-hex `campaign_binding`
- Account namespace and 64-hex `account_binding` (not a credential)
- Symbol, side, quantity, limit price
- `order_type` `limit` and `time_in_force` `day`
- Stable `client_order_id`
- Optional 64-hex `source_fingerprint` from Lane 3; empty means absent
- Environment exactly `alpaca_paper`
- Session and daily-risk identities used by the counters

Lane 2 `build_paper_order_plan` currently builds a DRY_RUN `OrderIntent`
and a broker body with `type=limit` and `time_in_force=day`. Mapping that
plan onto `PaperIntent` is Lane 2 work. The generic repository still
rejects `ExecutionMode.PAPER`.

## Outcome rules

Accepted outcomes: `UNKNOWN`, `ACKNOWLEDGED`, `REJECTED`, `FILL`.
`UNKNOWN` is not resent. `REJECTED` is terminal. `FILL` quantity is
cumulative and may increase from a partial fill to a complete fill. A
smaller later fill conflicts. A changed `broker_order_id` conflicts.
`observed_at` is a caller-supplied UTC timestamp `YYYY-MM-DDTHH:MM:SSZ`.

## Correlation ledger

`swingtrade.execution_ledger_correlation` remains DRY_RUN-only. It is not
the PAPER economic ledger. Broker order identity for PAPER is stored on
the PAPER outcome observation.

## Two independent PAPER lifecycles

The same writer and the same revision-0004 tables record both Monday
acceptance tracks. There is no second database and no StatsEdge ledger.

Each lifecycle needs its own `intent_id`, `client_order_id`, economic
digest, campaign/session/daily-risk identities, attempt, submission note,
and outcome observations. `paper_counters` reads only the requested
campaign, session, and daily-risk identity. A fill or UNKNOWN outcome on
one intent does not change the other intent.

A reused `client_order_id` in the same account namespace conflicts, even
when the second instruction is otherwise distinct. Replay of the same
economics remains idempotent and does not increment counters.

Lane 4 stores the supplied symbol. It does not decide whether that symbol
is inside the accepted AAPL campaign. Campaign eligibility, including any
StatsEdge symbol outside current authority, stays with Lane 2 and the
Operator.

Direct AAPL admission may leave `source_fingerprint` empty. A StatsEdge
admission should carry the Lane 3 privacy-safe fingerprint when Lane 3
supplies one. Persistence of that fingerprint is not Gmail authenticity
and is not order authority.

## Runtime target, not yet certified

Application-role certification, when later authorized, uses
`127.0.0.1:5433/swingtrade_receipt_dev` as `swingtrade_app`.
`swingtrade_app` stays denied on `swingtrade_receipt_test`.
The reviewed application matrix includes `UPDATE` on `outbox_items`
because `transition_outbox` updates that table. The PAPER writer itself
inserts and selects only.
