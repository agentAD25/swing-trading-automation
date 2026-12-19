# Lane 2 PAPER writer handoff

- Recorded: 2026-12-19
- From: LANE-4
- To: LANE-2
- Status: offline consumer contract. Not execution permission.
- Combined Lane 2/Lane 4 acceptance: `NOT_RUN`
- Supersedes: PR #161 commit `7a0ec2b0f3d61e3f9a6d80b319a03eb31917a070`

This corrected handoff replaces the earlier PR #161 text. That earlier
text denied writer capabilities that exist on the accepted source.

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
writer. Do not change the writer to match any earlier handoff text.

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
    order_type: str = "limit",
    time_in_force: str = "day",
    source_fingerprint: str = "",
)
```

Validation, all fail-closed as `LedgerRejected`:

- Token fields must match `^[a-z][a-z0-9_]{7,63}$`:
  `intent_id`, `decision_id`, `instrument_id`, `client_order_id`,
  `campaign_id`, `account_namespace`, `session_id`, `daily_risk_id`,
  `correlation_id`, and every `event_id`.
- `campaign_binding` and `account_binding` must be 64 lowercase hex.
- `environment` must be exactly `alpaca_paper`. Tokens `paper`,
  `dry_run`, `live`, `sim`, `live_shadow`, `production`, `DRY_RUN`,
  `LIVE`, and `SIM` are rejected.
- `side` must be `BUY` or `SELL`.
- `symbol` must match `^[A-Z][A-Z0-9.]{0,8}$`.
- `quantity` must be a positive canonical Decimal.
- `limit_price`, when present, must be a positive canonical Decimal.
- `order_type` must be exactly `limit`.
- `time_in_force` must be exactly `day`.
- `source_fingerprint` may be the empty string. Any other value must
  match `^[0-9a-f]{64}$`.
- The connection must already be inside a transaction.

Hyphens, uppercase letters, and a leading digit are rejected on token
fields. Length must be 8 to 64.

`order_type`, `time_in_force`, and `source_fingerprint` are economic
fields. They enter the admission digest. Replaying the same `intent_id`
with a different fingerprint is `LedgerConflict`.

Lane 4 stores `source_fingerprint`. It does not authenticate StatsEdge
or any other issuer. An empty fingerprint is permitted. A matching
digest is not broker authenticity and not submission permission.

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
    broker_order_id: str | None = None,
    broker_status: str | None = None,
    observed_at: str | None = None,
) -> PaperAdmission

recover_paper_lifecycle(
    connection: object,
    intent_id: str,
    digest: str,
) -> PaperLifecycle

paper_counters(
    connection: object,
    campaign_id: str,
    session_id: str,
    daily_risk_id: str,
) -> dict[str, int]
```

`PaperAdmission` fields: `intent_id`, `idempotency_key`,
`client_order_id`, `digest`, `inserted`, `attempt_state`, `outcome`,
`admissions`, `exclusive_attempts`, `authorizes_submission`.

`PaperLifecycle` fields: `intent_id`, `digest`, `client_order_id`,
`attempt_state`, `outcome`, `fill_quantity`, `broker_order_id`,
`broker_status`, `observed_at`, `restart_class`,
`authorizes_submission`.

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
- `confirm_paper_intent` or `recover_paper_lifecycle`.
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

`record_paper_outcome` accepts `UNKNOWN`, `ACKNOWLEDGED`, `REJECTED`,
and `FILL`.

Allowed transitions:

- `NONE` -> `UNKNOWN` | `ACKNOWLEDGED` | `REJECTED` | `FILL`
- `UNKNOWN` -> `UNKNOWN` | `ACKNOWLEDGED` | `REJECTED` | `FILL`
- `ACKNOWLEDGED` -> `ACKNOWLEDGED` | `FILL`
- `FILL` -> `FILL`
- `REJECTED` -> `REJECTED`

`ACKNOWLEDGED` cannot move to `REJECTED`. `REJECTED` cannot move to
`FILL`. `FILL` cannot move to `REJECTED`.

`UNKNOWN` does not mint another order. Replay of the same observation
returns `inserted is False`.

`REJECTED` is a stored terminal outcome. Replay of the same rejection
returns `inserted is False`. A later `FILL` after `REJECTED` raises
`LedgerConflict`.

Optional broker observation fields:

- `broker_order_id`: empty, or `^[A-Za-z0-9._:-]{1,64}$`
- `broker_status`: empty, or one of `new`, `accepted`, `pending_new`,
  `partially_filled`, `filled`, `rejected`, `canceled`, `expired`,
  `unknown`
- `observed_at`: empty, or `YYYY-MM-DDTHH:MM:SSZ`

A later non-empty `broker_order_id` that differs from the stored
non-empty value raises `LedgerConflict`.

`FILL` requires a positive Decimal `fill_quantity` not greater than the
authorized quantity. `fill_quantity` is the cumulative filled quantity,
not an increment.

- Partial fill: `FILL` with cumulative quantity less than authorized
  quantity.
- Complete fill: `FILL` with cumulative quantity equal to authorized
  quantity.
- A greater cumulative quantity may be inserted after a partial fill.
- A decrease conflicts.
- An identical cumulative observation is an idempotent replay only when
  the recorded contents match, including broker fields.
- The fill counter increments once per intent. Later cumulative fills
  do not increment `paper_counters(...)["fills"]` again.

`fill_quantity` is rejected on any outcome other than `FILL`.

## K. Restart recovery

`recover_paper_lifecycle(connection, intent_id, digest)` reads committed
state. It does not write and does not resubmit.

Required restart sequence:

1. Open a fresh connection and transaction.
2. `recover_paper_lifecycle(connection, intent_id, digest)`.
3. Use `restart_class` to decide the next Lane 2 action.
4. Do not mint a new `intent_id` or `client_order_id`.
5. Do not resubmit because a previous commit acknowledgement was lost.

`restart_class` values:

| `restart_class` | Meaning |
| --- | --- |
| `TERMINAL` | `REJECTED`, or `FILL` whose cumulative quantity equals the authorized quantity |
| `RECONCILE` | `UNKNOWN`, `ACKNOWLEDGED`, partial `FILL`, or an exclusive attempt with no terminal outcome |
| `LOCAL_REPLAY` | Admitted unit with no exclusive attempt and outcome `NONE` |

`LOCAL_REPLAY` is not submission permission. `RECONCILE` means Lane 2
must observe broker state before any further economic action.
`TERMINAL` means the stored lifecycle is closed.

## L. Client-order identity compatibility

These identities are distinct and must stay distinct:

| Identity | Owner | Syntax |
| --- | --- | --- |
| Canonical dispatch key | Lane 4 / persistence | `canonical_dispatch_key(OrderIntent)` |
| PAPER `client_order_id` | Lane 4 writer | `^[a-z][a-z0-9_]{7,63}$` |
| Broker `client_order_id` | Lane 2 | `lane2` plus the order-builder key; hyphens allowed |
| Broker order id | Broker observation | `broker_order_id` on `record_paper_outcome` |

Lane 2 `broker_client_order_id()` returns values such as
`lane2...` that contain a hyphen-capable broker key. Those values fail
the PAPER token regex. Lane 2 must store a separate PAPER
`client_order_id` that satisfies the token regex, and must keep a
durable mapping to the broker-facing `lane2...` id. Passing the broker
id into `PaperIntent.client_order_id` is `LedgerRejected`.

## M. Source provenance

Lane 2 supplies `campaign_binding` and `account_binding` as 64-hex
values. Lane 4 stores them and rejects a conflicting identity. Lane 4
does not verify the issuer. StatsEdge authenticity remains Lane 3.

## N. Risk-counter scoping and isolation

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

## O. Negative tests Lane 2 must pass

Use the fixtures in section P. The cumulative-fill assertion uses the
Fill fixture, whose authorized quantity is `Decimal("2")`. Each
assertion is required.

1. `OrderIntent` into `record_paper_intent` raises `LedgerRejected` and
   performs no SQL.
2. `environment="paper"` raises `LedgerRejected`.
3. Broker id `lane2-aapl-001` as `client_order_id` raises
   `LedgerRejected`.
4. `order_type="market"` or `time_in_force="gtc"` raises
   `LedgerRejected`.
5. A non-empty `source_fingerprint` that is not 64 lowercase hex raises
   `LedgerRejected`.
6. Replay of identical Test A economics returns `inserted is False` and
   `admissions == 1`.
7. Same `intent_id` with `quantity=Decimal("2")` raises `LedgerConflict`.
8. Same `client_order_id` with a new `intent_id` raises `LedgerConflict`.
9. `confirm_paper_intent` on a second connection before commit raises
   `LedgerConflict`.
10. After commit, a fresh connection confirms the same digest.
11. `record_paper_submission` before `claim_paper_attempt` raises
    `LedgerConflict`.
12. Two concurrent `claim_paper_attempt` calls produce one owner.
13. `UNKNOWN` then a second admission attempt does not create a second
    intent row.
14. `record_paper_outcome(..., "REJECTED")` stores `REJECTED`. Replay
    returns `inserted is False`. A later `FILL` raises `LedgerConflict`.
15. On the Fill fixture, partial cumulative fill `Decimal("1")` then
    complete cumulative fill `Decimal("2")` both insert. Replay of the
    complete fill returns `inserted is False`. A later decrease
    conflicts. `fills` stays `1`. A fill of `Decimal("2")` against
    Test A or Test B is `LedgerConflict` because those fixtures
    authorize quantity `Decimal("1")`.
16. After commit, `recover_paper_lifecycle` returns the stored outcome
    and `authorizes_submission is False`.
17. `authorizes_submission` is false after admit, claim, submit, and
    outcome.
18. `PaperOrderPlan.persist` currently raises
    `PAPER_PERSISTENCE_UNAVAILABLE`. Lane 2 must replace that refusal
    with a `PaperIntent` adapter. Lane 4 will not edit Lane 2 source.
19. Campaign counters for Test A do not include Test B.

## P. Two-order fixtures

These fixtures are synthetic offline adapter tests. They are not broker
orders. The prices are synthetic test values and are not Operator-approved.
Test B is a synthetic second identity. It is not an authenticated StatsEdge instruction.

Test A, synthetic direct AAPL one-share LIMIT DAY:

```python
PaperIntent(
    intent_id="intent_paper_001",
    decision_id="decision_paper_001",
    instrument_id="instrument_equity",
    symbol="AAPL",
    side="BUY",
    quantity=Decimal("1"),
    limit_price=Decimal("10"),
    client_order_id="client_paper_001",
    campaign_id="campaign_paper_001",
    campaign_binding="ab" * 32,
    account_namespace="account_synthetic",
    account_binding="cd" * 32,
    session_id="session_paper_001",
    daily_risk_id="risk_paper_000001",
    correlation_id="corr_paper_000001",
    environment="alpaca_paper",
    order_type="limit",
    time_in_force="day",
    source_fingerprint="",
)
```

Event ids: `event_paper_001` admit, `event_claim_a0001` claim,
`event_submit_a001` submission note.

Test B, synthetic independent identity:

```python
PaperIntent(
    intent_id="intent_paper_b001",
    decision_id="decision_paper_b001",
    instrument_id="instrument_test_b",
    symbol="TESTB",
    side="BUY",
    quantity=Decimal("1"),
    limit_price=Decimal("11"),
    client_order_id="client_paper_b001",
    campaign_id="campaign_paper_b001",
    campaign_binding="12" * 32,
    account_namespace="account_synthetic",
    account_binding="cd" * 32,
    session_id="session_paper_b001",
    daily_risk_id="risk_paper_b00001",
    correlation_id="corr_paper_b00001",
    environment="alpaca_paper",
    order_type="limit",
    time_in_force="day",
    source_fingerprint="34" * 32,
)
```

Required assertions after both admissions:

- two intent rows
- two distinct `client_order_id` values
- Test A and Test B counters stay isolated
- replay of Test A does not change Test B
- neither admission sets `authorizes_submission`

Fill fixture, synthetic quantity `Decimal("2")` for cumulative-fill
tests only:

```python
PaperIntent(
    intent_id="intent_paper_f001",
    decision_id="decision_paper_f001",
    instrument_id="instrument_equity",
    symbol="AAPL",
    side="BUY",
    quantity=Decimal("2"),
    limit_price=Decimal("10"),
    client_order_id="client_paper_f001",
    campaign_id="campaign_paper_001",
    campaign_binding="ab" * 32,
    account_namespace="account_synthetic",
    account_binding="cd" * 32,
    session_id="session_paper_001",
    daily_risk_id="risk_paper_000001",
    correlation_id="corr_paper_f00001",
    environment="alpaca_paper",
    order_type="limit",
    time_in_force="day",
    source_fingerprint="",
)
```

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

## Lane 2 acceptance checklist

- [ ] Import `swingtrade.execution_ledger_paper` from commit
      `9708acde9824343bbc823d28dc12fe40854e49d6`.
- [ ] Build Test A and Test B `PaperIntent` fixtures with token-legal
      ids, including `order_type`, `time_in_force`, and
      `source_fingerprint`.
- [ ] Keep broker `lane2...` ids off `PaperIntent.client_order_id`.
- [ ] Own the connection, transaction, commit, and rollback.
- [ ] Confirm durability on a fresh connection after commit.
- [ ] Replay identical economics without a second admission.
- [ ] Claim one exclusive attempt before noting submission.
- [ ] Record `UNKNOWN`, `ACKNOWLEDGED`, `REJECTED`, and cumulative
      `FILL` observations with the optional broker fields.
- [ ] Recover with `recover_paper_lifecycle` and honor `restart_class`.
- [ ] Treat `UNKNOWN` as reconcile-before-resubmit.
- [ ] Do not treat writer success as submit permission.
- [ ] Enforce Lane 2 campaign and account limits independently.
- [ ] Run the negative tests in section O.
- [ ] Do not declare combined acceptance until a combined test exists.

Lane 4 will not modify Lane 2-owned source. Combined acceptance remains
`NOT_RUN`.
