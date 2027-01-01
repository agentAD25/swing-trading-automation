# Lane 3A incomplete-trade completion handoff

Status: specialist publication. Not integration approval. Not operational
activation. Not actual Gmail proof.

## Parent

Canonical parent: `05a40c4e769464d89ac2b4b21f2641ec38328045` /
`509ee0ac6a40bec47c058cd01ebf5019baa84afb`.

Lane 3 parser `signal_candidate.py` is unchanged.

## Classification

Complete `COMPLETE_FOR_REVIEW` authenticated instructions remain on the
primary Lane 3 path and do not create a supplemental request.

Authenticated incomplete instructions with an identifiable instrument or
incomplete-plan evidence enter `TRADE_IDEA_NEEDS_COMPLETION`. Missing
economics stay missing. Historical reference prices are not source
instructions.

## Lane 4A

Consumed in-tree contract: `lane4a.trade_completion.5`.

APIs: `record_idea`, `prepare_request`, `record_send_intent`,
`record_send_outcome`, `record_reply`, `authenticate_reply`,
`bind_economics`, `accept_approval`, `reject_approval`, `load_request`.

Certified v6 `72b0470` / `069dbd52` is not on canonical main and is not
merged here. Independently certified v7 `b1785bf` / `a2afbf4f` was consumed
only in an isolated overlay and is not merged here.

Canonical v5 `admit_handoff` returns `PROTECTION_UNSUPPORTED` when stop,
targets, or time rules are present. Lane 3A does not invent admission or
broker identities to bypass that result.

## Lane 2A

Publisher: `swingtrade.lane3a.lane2a_handoff.publish_completed_instruction_handoff`.

Consumer interface inspected: `lane2a.consumer.1`
`validate_structure(ApprovedTradeHandoff)`.

Required durable fields that Lane 3A leaves empty until Lane 4A admission
succeeds:

- `durable_admission_id`
- `outbox_delivery_id`
- `broker_idempotency_identity`

`broker_authorization` remains false. `LIVE` remains denied. REJECT
publishes no handoff.

See `docs/lane3a/FINAL_COMPLETION_HANDOFF.md` for scheduled-acquisition,
conditional-economics, and remaining downstream blockers.

## Safety

`TRADE_COMPLETION_EMAIL_WORKFLOW_ENABLED=False`.

No Gmail poll, OAuth consent, credential enrollment, operational
PostgreSQL mutation, or broker order.
