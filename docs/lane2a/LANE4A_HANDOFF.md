# Lane 4A handoff — Lane 2A durability requirements

Lane 2A does not author migrations. Lane 4A owns schema.

Published Lane 4A source inspected read-only:

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Commit: `b5e8edc6f8d4a9fcb8af9f4beead1a897975015b`
- Tree: `fb592f4980b5aec561af0d1b571eba49c2ca7e61`
- Contract: `lane4a.trade_completion.2`
- Previous inspected identity: `df3e0ce6daa51229966f947c6c06534ae04089b2` /
  `d8822d45c20be91f24d5623c34eb0dcbec90f80b` (`lane4a.trade_completion.1`)
- Publication: branch-local. No GitHub PR was found for this branch.
- Merge-base with original Lane 2A baseline: `f081791705498fff14bf064e9ef2357307f83ad4`
- Trust boundary: `LANE4A_CALLER_BINDINGS_NOT_OPERATIONAL_GRANT`

## Compatible published interfaces

Lane 2A can consume these Lane 4A APIs after Lane 1 integration:

- `load_request` / `load_economics` for approval receipt and revision binding
- `admit_handoff` for atomic campaign admission (`authorizes_submission=false`)
- `claim_handoff` lease, owner, and generation
- `note_submission` pre-dispatch persistence
- `record_unknown_broker_outcome` / `recover_handoff` with `may_resubmit=false`
- `consume_handoff` with receipt-derived approval request identity

Approval is not admission. Intended protection is not broker-accepted
protection. Caller `OperationalGrant` bindings are not an operational grant.
Entry-only AAPL BUY 1 LIMIT DAY may be admitted. Required stop, targets,
multiple targets, expiration, or conditional exit currently return
`PROTECTION_UNSUPPORTED` and are not admitted as an unprotected entry.

## Genuine remaining gaps

The published Lane 4A v2 contract does not yet expose Lane 2A accounting
fields required for fill-replay safety:

- Stable broker fill-event identity for partial and cumulative fills
- Separate requested, filled, unfilled, reserved, and open-position quantities
- Exit reservation records
- Concurrent protective/timed exit arbitration records
- Account identity stored on the execution handoff row itself

Lane 4A v2 also refuses protected-instruction admission. Offline Lane 2A
protection modeling remains engineering-only and economically unauthorized.

Until those fields exist, Lane 2A keeps a synthetic testing store and does
not open operational PostgreSQL.

## Consumer contract

Lane 2A consumes an already admitted outbox item. Duplicate delivery must
replay, not resubmit. UNKNOWN submission requires reconciliation by stable
`client_order_id`. Crash after POST must not mint a second broker identity.
Stale lease generation must fail closed.
