# Lane 4A handoff — Lane 2A durability requirements

Lane 2A does not author migrations. Lane 4A owns schema.

Published Lane 4A source inspected read-only:

- Branch: `cursor/db-lane4a-trade-completion-durability`
- Published commit: `b63e6981834bf96cbd8f38b5e9c8aff73ae3fb20`
- Published tree: `bae54a0839b13f21490ebf4f4bdec9c87aaa22ae`
- Contract: `lane4a.trade_completion.8`
- Identity construction: `lane2.broker_client_order_id.1`
- Consumer module: `swingtrade.lane4a.consumer`
- Packet-claimed independent verifier: `4eb5b6e1-0e7e-456d-b46d-2fe046928aca`
- Packet-claimed verdict: `INDEPENDENT_EXACT_TREE_PASS`
- Independent verification markdown for that verifier ID was not found
  on disk during this sitting
- Remote publication: `origin/cursor/db-lane4a-trade-completion-durability`
  equals that commit and tree
- Historical certified v7:
  `b1785bfc851c13638013af5d8aac5573b48398d0` /
  `a2afbf4fc17d930f05028082a5253b474e59628d`
  verifier `82b3c1b9-9617-49af-a465-b3d7ec89b15b` does not transfer
- Trust boundary: `LANE4A_CALLER_BINDINGS_NOT_OPERATIONAL_GRANT`

New admissions persist a distinct writer token `client_<24 hex>` and a
stored broker `client_order_id` of the form `lane2` plus the 64-character
original STATSEDGE instruction identity. Lane 2A consumes the stored
broker identity and supplies the original instruction id, STATSEDGE
track, and source content digest. Historical `client_<24 hex>` and v7
`lane2` plus 32-hex rows remain intact. A `lane2` prefix is not proof.

Do not treat v2 through v7 as the current accounting contract. Isolated
combined tests may load the published Lane 4A source beside Lane 2A.

## Compatible published interfaces

Lane 2A `Lane4ADurabilityAdapter` consumes these typed functions. The caller
owns the PostgreSQL transaction. `authorizes_submission` remains false.

- Authenticated durable approval: `require_authenticated_approval`
- Existing durable admission: `require_existing_admission`
- Isolated protected fixture admission:
  `admit_protected_developmental_handoff`
- Exclusive submission claim: `claim_exclusive_attempt`
- Reconciliation after uncertainty: `claim_reconciliation_attempt`,
  `persist_unknown`, `reconcile_handoff_view`
- Fresh-process reconstruction:
  `reconstruct_fresh_process_lifecycle_view`,
  `read_per_order_accounting`
- Canonical Lane 4 inspection consumed beside those views:
  `lane4.close_capacity.5`, `lane4.execution_economics.2`
- Fill persistence: `persist_fill_event` with optional `fill_price`
- Exit reservation, bind, observation, native OCO, and coverage
- Protection events, parent identity, fill economics, and capacity
  inspection
- Broker/ledger terminal agreement:
  `persist_broker_position_observation`,
  `confirm_broker_ledger_terminal_agreement`

Operational `admit_handoff` still returns `PROTECTION_UNSUPPORTED` for
protected instructions. The execution consumer never calls admission-capable
APIs.

## Remaining Lane 4A / Lane 1 work

- Lane 1 integration of the published v8 successor
- Guarded operational migration
- Application-role grants
- Option A remains unissued
- Production runtime wiring remains unauthorized
