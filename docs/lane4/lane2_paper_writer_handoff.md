# Lane 2 PAPER writer handoff

- Recorded: 2026-12-19
- From: LANE-4
- To: LANE-2
- Status: offline consumer contract. Not execution permission.
- Combined Lane 2/Lane 4 acceptance: `NOT_RUN`

Lane 2 may implement against this writer now. Development-database
bootstrap, signing-key provisioning, application-role certification,
and migration execution are not prerequisites to offline consumer
implementation. They remain prerequisites to real database execution.

This handoff does not authorize broker submission, PostgreSQL writes,
or `LIVE`. `authorizes_submission` stays false. Database admission is
not execution permission.

## A. Exact source

| Item | Value |
| --- | --- |
| PR | https://github.com/agentAD25/swing-trading-automation/pull/157 |
| Commit | `9708acde9824343bbc823d28dc12fe40854e49d6` |
| Tree | `68333f580d4f8a0861ccdc7eb5aed4290a36a3c7` |
| Writer blob | `3f416c3945e72d12334bb8827e6a4f5a36a61b41` |
| Module path | `src/swingtrade/execution_ledger_paper.py` |

Do not integrate against canonical `main`. `main` does not contain this
writer.

## B. Module

`swingtrade.execution_ledger_paper`

The module accepts `PaperIntent` only. It rejects `OrderIntent`. It does
not open a socket, create an engine, commit the caller transaction, or
submit an order.

## C. `PaperIntent` fields and validation

```python
PaperIntent(
    intent_id: str,
    decision_id: str,
    instrument_id: str,
    symbol: str,
    side: str,
    quantity: Decimal,
    limit_price: Decimal | None,
    client_order_id: str,
    campaign_id: str,
    campaign_binding: str,
    account_namespace: str,
    account_binding: str,
    session_id: str,
    daily_risk_id: str,
    correlation_id: str,
    environment: str,
)
```

Validation, all fail-closed as `LedgerRejected`:

- Token fields must match `^[a-z][a-z0-9_]{7,63}$`:
  `intent_id`, `decision_id`, `instrument_id`, `client_order_id`,
  `campaign_id`, `account_namespace`, `session_id`, `daily_risk_id`,
  `correlation_id`, and every `event_id`.
- `campaign_binding` and `account_binding` must be 64 lowercase hex.
- `environment` must be exactly `alpaca_paper`. Tokens `paper`,
  `dry_run`, `live`, `sim`, `DRY_RUN`, `LIVE`, and `SIM` are rejected.
- `side` must be `BUY` or `SELL`.
- `symbol` must match `^[A-Z][A-Z0-9.]{0,8}$`.
- `quantity` must be a positive canonical Decimal.
- `limit_price`, when present, must be a positive canonical Decimal.
- The connection must already be inside a transaction.

Hyphens, uppercase letters, and a leading digit are rejected. Length
must be 8 to 64.

## D. Callable interfaces

```python
record_paper_intent(
    connection: object,
    intent: object,
    *,
    event_id: str,
    admission_ceiling: int | None = None,
) -> PaperAdmission

confirm_paper_intent(
    connection: object,
    intent_id: str,
    digest: str,
) -> PaperAdmission

claim_paper_attempt(
    connection: object,
    intent_id: str,
    *,
    event_id: str,
) -> PaperAdmission

record_paper_submission(
    connection: object,
    intent_id: str,
    *,
    event_id: str,
) -> PaperAdmission

record_paper_outcome(
    connection: object,
    intent_id: str,
    outcome: str,
    *,
    event_id: str,
    fill_quantity: Decimal | None = None,
) -> PaperAdmission

paper_counters(
    connection: object,
    campaign_id: str,
    session_id: str,
    daily_risk_id: str,
) -> dict[str, int]
```

`recover_paper_lifecycle` is not a function on commit
`9708acde9824343bbc823d28dc12fe40854e49d6`. Restart recovery is:

1. Open a fresh connection and transaction.
2. `confirm_paper_intent(connection, intent_id, digest)`.
3. Read `attempt_state` and `outcome` from the returned admission.
4. Do not mint a new `intent_id` or `client_order_id`.
5. Do not resubmit because a previous commit acknowledgement was lost.

`PaperAdmission` fields: `intent_id`, `idempotency_key`,
`client_order_id`, `digest`, `inserted`, `attempt_state`, `outcome`,
`admissions`, `exclusive_attempts`, `authorizes_submission`.

`authorizes_submission` is always `False`.

## E. Caller-owned transaction and commit

Lane 2 opens the connection and begins the outer transaction before the
first writer call. The writer uses a savepoint. A returned
`PaperAdmission` means the statement finished inside the still-open
transaction. It is not durable commit confirmation.

On any exception, Lane 2 rolls back the outer transaction. On success,
Lane 2 commits only when that business step is finished.

Required sequence for one economic identity:

1. Begin transaction.
2. `record_paper_intent`.
3. Commit.
4. Fresh connection: `confirm_paper_intent`.
5. Only after that confirmation may Lane 2 consider broker submission,
   and only under Lane 2's own campaign and account gates.

## F. Fresh-connection durability confirmation

After `commit()` returns, open a new connection and call
`confirm_paper_intent` with the same `intent_id` and `digest`. The
uncommitted writer connection is not confirmation. A second connection
opened before commit must not see the unit.

## G. Unknown commit status

If commit acknowledgement is lost or raises:

- Do not retry `record_paper_intent`.
- Do not mint a replacement identity.
- Open a fresh connection.
- `confirm_paper_intent`.
- If the unit is present, continue from the stored identity.
- If the unit is absent, the write did not become durable. A later
  attended retry may reuse the same `PaperIntent` only after that read.
- `LedgerUnavailable` means the outcome is unknown. Do not infer
  success.

## H. Idempotent replay

Identical economics replay with `inserted is False` and the same
`digest` and `client_order_id`. Replay does not increment counters.

Different economics for the same `intent_id` raise `LedgerConflict`.
The same `client_order_id` cannot move to another `intent_id` or
campaign inside the same `account_namespace`.

## I. Exclusive submission-attempt claim

`claim_paper_attempt` inserts one exclusive attempt. The first caller
gets `inserted is True` and `attempt_state="EXCLUSIVE"`. A replay gets
`inserted is False`. Concurrent claimants have one owner.

`record_paper_submission` requires a prior exclusive attempt. It notes
submission. It does not send an order. Replay returns `inserted is False`.

## J. Outcome reconciliation

`record_paper_outcome` accepts only `UNKNOWN`, `ACKNOWLEDGED`, and
`FILL`.

Allowed transitions:

- `NONE` -> `UNKNOWN` | `ACKNOWLEDGED` | `FILL`
- `UNKNOWN` -> `UNKNOWN` | `ACKNOWLEDGED` | `FILL`
- `ACKNOWLEDGED` -> `ACKNOWLEDGED` | `FILL`
- `FILL` -> `FILL`

`UNKNOWN` does not mint another order. Replay of the same observation
returns `inserted is False`.

`FILL` requires a positive Decimal `fill_quantity` not greater than the
authorized quantity. Partial fill is stored as `FILL` with
`fill_quantity` less than authorized quantity. Full fill uses
`fill_quantity` equal to authorized quantity.

Writer limitation Lane 2 must not paper over: a later `FILL` with a
different `fill_quantity` raises `LedgerConflict`. The current writer
does not advance a partial fill to a later full fill. Combined
acceptance must treat that as an open reconciliation defect unless a
later Lane 4 writer change is independently verified.

`REJECTED` is not a stored PAPER outcome on this commit. Passing
`REJECTED` raises `LedgerRejected`. Lane 2 must not invent a stored
`REJECTED` row. Broker rejection remains a Lane 2 observation until a
later accepted writer mapping exists.

## K. Client-order identity compatibility

These identities are distinct and must stay distinct:

| Identity | Owner | Syntax |
| --- | --- | --- |
| Canonical dispatch key | Lane 4 / persistence | `canonical_dispatch_key(OrderIntent)` |
| PAPER `client_order_id` | Lane 4 writer | `^[a-z][a-z0-9_]{7,63}$` |
| Broker `client_order_id` | Lane 2 | `lane2` plus the order-builder key; hyphens allowed |

Lane 2 `broker_client_order_id()` returns values such as
`lane2...` that contain a hyphen-capable broker key. Those values fail
the PAPER token regex. Lane 2 must store a separate PAPER
`client_order_id` that satisfies the token regex, and must keep a
durable mapping to the broker-facing `lane2...` id. Passing the broker
id into `PaperIntent.client_order_id` is `LedgerRejected`.

## L. Source provenance

Lane 2 supplies `campaign_binding` and `account_binding` as 64-hex
values. Lane 4 stores them and rejects a conflicting identity. Lane 4
does not verify the issuer. StatsEdge authenticity remains Lane 3.
A matching digest is not broker authenticity and not submission
permission.

## M. Risk-counter scoping

`paper_counters(connection, campaign_id, session_id, daily_risk_id)`
returns `admissions`, `exclusive_attempts`, `submissions`, and `fills`.

Counters are scoped to campaign, session, and daily-risk id. They are
not an account-wide ledger. Account isolation for client-order identity
uses `account_namespace` in the binding key. The campaign lock is
`environment + account_namespace + campaign_id`.

Lane 2 must enforce campaign and account limits itself. Optional
`admission_ceiling` only refuses a new admission when the scoped
admission count is already at the ceiling. Replay of an existing unit
does not consume another admission. Database admission is not
execution permission.

Open-order count and notional exposure are not provided by this writer.

## N. Negative tests Lane 2 must pass

Use the fixtures in section O. Each assertion is required.

1. `OrderIntent` into `record_paper_intent` raises `LedgerRejected` and
   performs no SQL.
2. `environment="paper"` raises `LedgerRejected`.
3. Broker id `lane2-aapl-001` as `client_order_id` raises
   `LedgerRejected`.
4. Replay of identical Test A economics returns `inserted is False` and
   `admissions == 1`.
5. Same `intent_id` with `quantity=Decimal("2")` raises `LedgerConflict`.
6. Same `client_order_id` with a new `intent_id` raises `LedgerConflict`.
7. `confirm_paper_intent` on a second connection before commit raises
   `LedgerConflict`.
8. After commit, a fresh connection confirms the same digest.
9. `record_paper_submission` before `claim_paper_attempt` raises
   `LedgerConflict`.
10. Two concurrent `claim_paper_attempt` calls produce one owner.
11. `UNKNOWN` then a second admission attempt does not create a second
    intent row.
12. `record_paper_outcome(..., "REJECTED")` raises `LedgerRejected`.
13. `authorizes_submission` is false after admit, claim, submit, and
    outcome.
14. `PaperOrderPlan.persist` currently raises
    `PAPER_PERSISTENCE_UNAVAILABLE`. Lane 2 must replace that refusal
    with a `PaperIntent` adapter. Lane 4 will not edit Lane 2 source.
15. Campaign counters for Test A do not include Test B.

## O. Two-order fixtures

These fixtures are for offline adapter tests. They are not broker
orders.

Test A, direct AAPL one-share LIMIT DAY:

```python
PaperIntent(
    intent_id="intent_paper_a001",
    decision_id="decision_paper_a001",
    instrument_id="instrument_equity",
    symbol="AAPL",
    side="BUY",
    quantity=Decimal("1"),
    limit_price=Decimal("10"),
    client_order_id="client_paper_a001",
    campaign_id="campaign_paper_001",
    campaign_binding="ab" * 32,
    account_namespace="account_synthetic",
    account_binding="cd" * 32,
    session_id="session_paper_001",
    daily_risk_id="risk_paper_000001",
    correlation_id="corr_paper_a00001",
    environment="alpaca_paper",
)
```

Event ids: `event_paper_a001` admit, `event_claim_a0001` claim,
`event_submit_a001` submission note.

Test B, authenticated StatsEdge instruction, independent economics:

```python
PaperIntent(
    intent_id="intent_paper_b001",
    decision_id="decision_paper_b001",
    instrument_id="instrument_equity",
    symbol="AAPL",
    side="BUY",
    quantity=Decimal("1"),
    limit_price=Decimal("10"),
    client_order_id="client_paper_b001",
    campaign_id="campaign_paper_001",
    campaign_binding="ab" * 32,
    account_namespace="account_synthetic",
    account_binding="cd" * 32,
    session_id="session_paper_001",
    daily_risk_id="risk_paper_000001",
    correlation_id="corr_paper_b00001",
    environment="alpaca_paper",
)
```

Required assertions after both admissions in one campaign/session/risk
scope:

- two intent rows
- two distinct `client_order_id` values
- `paper_counters(...)["admissions"] == 2`
- replay of Test A does not change Test B
- neither admission sets `authorizes_submission`

Lane 2 must keep a separate broker id for each test, for example a
`lane2...` value that is never written into `PaperIntent.client_order_id`.

## Existing integration defects

1. `PaperOrderPlan.persist` raises `PAPER_PERSISTENCE_UNAVAILABLE`.
2. Lane 2 broker-facing `client_order_id` and canonical dispatch
   identities are distinct.
3. Lane 2 token syntax is not automatically compatible with
   `PaperIntent` token requirements.
4. Combined Lane 2/Lane 4 acceptance has not run.
5. Lane 2 must enforce campaign and account limits rather than treating
   database admission as execution permission.
6. `recover_paper_lifecycle` is absent; recovery is
   `confirm_paper_intent` on a fresh connection.
7. `REJECTED` is not a stored PAPER outcome.
8. A later `FILL` with a different quantity conflicts with the first
   stored fill.

## Lane 2 acceptance checklist

- [ ] Import `swingtrade.execution_ledger_paper` from commit
      `9708acde9824343bbc823d28dc12fe40854e49d6`.
- [ ] Build Test A and Test B `PaperIntent` fixtures with token-legal
      ids.
- [ ] Keep broker `lane2...` ids off `PaperIntent.client_order_id`.
- [ ] Own the connection, transaction, commit, and rollback.
- [ ] Confirm durability on a fresh connection after commit.
- [ ] Replay identical economics without a second admission.
- [ ] Claim one exclusive attempt before noting submission.
- [ ] Treat `UNKNOWN` as reconcile-before-resubmit.
- [ ] Do not treat writer success as submit permission.
- [ ] Enforce Lane 2 campaign and account limits independently.
- [ ] Run the negative tests in section N.
- [ ] Do not declare combined acceptance until a combined test exists.

Lane 4 will not modify Lane 2-owned source. Combined acceptance remains
`NOT_RUN`.
