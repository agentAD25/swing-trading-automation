# Lane 4A handoff — Lane 2A durability requirements

Lane 2A does not author migrations. Lane 4A owns schema.

## Required durable fields

- Source identity and content digest
- Completion / economics revision and digest
- Operator approval receipt identity
- Campaign and account identity
- Durable admission identity
- Outbox delivery identity
- Broker idempotency / `client_order_id`
- Entry state: PREPARED, SUBMITTED, ACKNOWLEDGED, PARTIALLY_FILLED,
  FILLED, REJECTED, CANCELED, EXPIRED, UNKNOWN
- Protection state: UNPROTECTED, PROTECTION_PENDING, PROTECTED,
  PROTECTION_GAP, CLOSED
- Filled quantity and remaining open quantity
- Broker acknowledgment payload
- Exit-intent identity, once-only key, and terminal state
- Partial-fill persistence
- Timed/conditional exit due state and deferred market-closed state

## Consumer contract

Lane 2A consumes an already admitted outbox item. Duplicate delivery must
replay, not resubmit. UNKNOWN submission requires reconciliation by stable
`client_order_id`. Crash after POST must not mint a second broker identity.

## Provisional interface

Until Lane 4A publishes a production store, Lane 2A uses
`SyntheticDurabilityPort` fixtures labeled synthetic. That port is not
PostgreSQL proof.
