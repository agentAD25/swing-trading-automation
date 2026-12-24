# Lane 2A handoff — durable approved instruction

Lane 2A does not need to import PR #185. Consume this contract and
`tests/fixtures/lane4a/contract_v1.json`.

## Instruction representation

Schema `lane3a.completion.1` fields are stored on
`lane4a_economics_revisions.canonical_economics`, including instrument, side,
quantity, entry order type, limit, time in force, stop, targets, time rules,
source digest, completion revision, campaign, approval identity, expiration,
timezone, and calendar.

## Approval and admission

- Approval accepted is not admission.
- Admission calls `record_paper_intent` with ceilings 3 and 8.
- `authorizes_submission` stays false.
- Missing operational grant, expired approval, revoked approval, changed
  economics, and LIVE host fail closed.

## Outbox lease

1. Read admitted `lane4a_execution_handoffs`.
2. `claim_handoff` takes `FOR UPDATE` and a lease.
3. Expired leases may be reclaimed. Claim generation increases.
4. Dequeue is not broker acknowledgment.
5. `UNKNOWN` must be reconciled. Do not submit a second order automatically.

## Idempotency keys

- Source instruction identity
- Approval request identity
- Economics revision `(request_id, completion_revision)`
- Approval receipt identity
- Handoff identity
- `client_order_id` from the canonical PAPER writer
- Reconciliation identity

## Broker state

Persist broker-derived statuses only. A stop in the approval is `INTENDED`
until `record_protection_acceptance` stores a broker acceptance status.

## Restart and UNKNOWN

`recover_handoff` returns durable state with `may_resubmit=false`.
