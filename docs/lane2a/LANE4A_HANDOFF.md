# Lane 4A handoff — Lane 2A durability requirements

Lane 2A does not author migrations. Lane 4A owns schema.

Published Lane 4A source inspected read-only:

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Commit: `df3e0ce6daa51229966f947c6c06534ae04089b2`
- Tree: `d8822d45c20be91f24d5623c34eb0dcbec90f80b`
- Contract: `lane4a.trade_completion.1`
- Publication: branch-local. No GitHub PR was found for this branch.
- Merge-base with canonical main: `f081791705498fff14bf064e9ef2357307f83ad4`

## Compatible published interfaces

Lane 2A can consume these Lane 4A APIs after Lane 1 integration:

- `load_request` / `load_economics` for approval receipt and revision binding
- `admit_handoff` for atomic campaign admission (`authorizes_submission=false`)
- `claim_handoff` lease and delivery ownership
- `note_submission` pre-dispatch persistence
- `record_unknown_broker_outcome` / `recover_handoff` with `may_resubmit=false`
- `consume_handoff`

Approval is not admission. Intended protection is not broker-accepted
protection.

## Genuine remaining gaps

The published Lane 4A contract does not yet expose Lane 2A accounting fields
required for fill-replay safety:

- Stable broker fill-event identity for partial and cumulative fills
- Separate requested, filled, unfilled, reserved, and open-position quantities
- Exit reservation records
- Concurrent protective/timed exit arbitration records
- Account identity on the execution handoff row

Until those fields exist, Lane 2A keeps a synthetic testing store and does
not open operational PostgreSQL.

## Consumer contract

Lane 2A consumes an already admitted outbox item. Duplicate delivery must
replay, not resubmit. UNKNOWN submission requires reconciliation by stable
`client_order_id`. Crash after POST must not mint a second broker identity.
