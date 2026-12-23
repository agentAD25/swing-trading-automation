# Lane 4A handoff — durable approval persistence

Lane 3A does not write migrations. This packet is implementation-ready for
Lane 4. New dependency IDs, if any, must be proposed to Lane 1.

## Existing reusable interfaces

- `instruction_receipts` / `InstructionReceipt` — source receipt identity
- `idempotency_records` — first-writer replay
- `domain_events` — aggregate versioned audit
- `outbox_items` — send/handoff publication state
- `order_intents` — later Lane 2 economic identity, not approval itself
- `InMemoryApprovalStore` — Lane 3A test double only; not durable proof
- `FileApprovalStore` — local restart-safe file port; not PostgreSQL proof

## Required logical records

1. Trade idea identity (`source_instruction_id`, content digest, fingerprint)
2. Completion-request identity (`approval_request_id`, revision)
3. Send attempt and outcome (`SENT` / `FAILED` / `UNKNOWN`)
4. Reply identity (provider message id)
5. Approval decision
6. Completion revision
7. Current approval state
8. Instruction expiration
9. Handoff-publication state
10. Replay/idempotency record
11. Audit events
12. Approved economic-field digest
13. Attended-confirmation flag
14. Send/receive outcome including `UNKNOWN`

## Atomicity and idempotency

- Duplicate reply id returns the original approval; it does not create a second instruction.
- Concurrent approvals: compare-and-set on `(request_id, expected_state)`; one winner.
- Crash before send: request remains `APPROVAL_REQUEST_PREPARED` or `COMPLETION_REQUIRED`.
- Crash after external send before ack: `SEND_UNKNOWN`; do not resend until reconciled by stable `outgoing_message_id`.
- Crash after approval before handoff: recover `APPROVED` and publish once.
- Expired instructions cannot be revived by a late reply.
- Revocation prevents future dispatch.
- Partial persistence failures fail closed.

## Proposed additions

Prefer mapping onto existing tables. If Lane 4 determines the accepted
receipt/outbox contracts cannot store approval lifecycle without colliding
with economic receipts, propose a Lane 4-owned additive revision. Lane 3A
does not author that migration.

Suggested logical tables if additive storage is unavoidable:

- `approval_requests`
- `approval_send_attempts`
- `approval_replies`

Do not reuse `instruction_receipts` as an approval ledger.

## Independent PostgreSQL acceptance tests

- Duplicate reply
- Concurrent CAS
- Crash before commit
- Unknown send
- Crash after approval
- Restart replay
- Late reply after expiry
- Revocation
- Partial commit fail-closed
- Existing economic receipt rows unchanged

## File ownership

Lane 4 owns migrations, PostgreSQL stores, and cluster execution.
Lane 3A owns `src/swingtrade/lane3a/` ports and the in-memory double.
